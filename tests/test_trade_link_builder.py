# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server
from poe2brain.cli import app
from poe2brain.config import CN_MARKET_URL, GameRealm
from poe2brain.http import GGGRateLimiter, Poe2HttpClient
from poe2brain.trade.link_builder import (
    TRADE_LINK_PRESETS,
    build_trade_link,
    list_trade_presets,
    search_trade_stats,
)
from poe2brain.trade.stat_matcher import resolve_natural_stat
from poe2brain.trade.trade2_client import Trade2Client


def _decode_prefilled_q(url: str) -> dict:
    parsed = urlparse(url)
    q_raw = parse_qs(parsed.query)["q"][0]
    return json.loads(q_raw)


def test_stat_resolution_flat_damage_slot_awareness_and_shorthands() -> None:
    ring_fire = resolve_natural_stat("flat fire", category="ring", limit=2)
    assert ring_fire[0].ref == "Adds # to # Fire damage to Attacks"
    assert ring_fire[0].trade_ids == ["explicit.stat_1573130764"]

    bow_fire = resolve_natural_stat("flat fire", category="bow", limit=2)
    assert bow_fire[0].ref == "Adds # to # Fire Damage"
    assert bow_fire[0].trade_ids == ["explicit.stat_709508406"]

    zh_fire = resolve_natural_stat("火点伤", category="戒指", limit=2)
    assert zh_fire[0].trade_ids == ["explicit.stat_1573130764"]

    spell_lvl = resolve_natural_stat("+3 spell skills", category="amulet", limit=2)
    assert spell_lvl[0].ref == "# to Level of all Spell Skills"
    assert spell_lvl[0].trade_ids == ["explicit.stat_124131830"]

    frac_light = resolve_natural_stat("fractured:flat lightning", category="ring", limit=2)
    assert frac_light[0].domain == "fractured"
    assert frac_light[0].trade_ids == ["fractured.stat_1754445556"]

    anoint_amulet = resolve_natural_stat("anoint Void", category="amulet", limit=2)
    assert anoint_amulet[0].domain == "enchant"
    assert anoint_amulet[0].option_value == 3492

    anoint_jewel = resolve_natural_stat("Allocates Void", category="jewel", limit=2)
    assert anoint_jewel[0].domain == "explicit"
    assert anoint_jewel[0].option_value == 3492

    for alias, expected_ref in [
        ("str", "# to Strength"),
        ("dex", "# to Dexterity"),
        ("int", "# to Intelligence"),
        ("open prefix", "# Empty Prefix Modifiers"),
        ("total ele res", "+#% total Elemental Resistance"),
        ("total life", "+# total maximum Life"),
    ]:
        hits = resolve_natural_stat(alias, category="ring", limit=2)
        assert hits and hits[0].ref == expected_ref


def test_all_presets_offline_and_composable_overrides() -> None:
    summaries = list_trade_presets()
    assert len(summaries) == len(TRADE_LINK_PRESETS) >= 14

    for summary in summaries:
        res = build_trade_link(preset=summary.name, live=False)
        assert res.preset == summary.name
        assert res.verified is False
        assert res.trade_url == res.prefilled_url
        assert _decode_prefilled_q(res.prefilled_url) == res.trade2_query

    # Compose triple_flat_ring preset with base_type, extra AND stats, and Divine price cap
    composed = build_trade_link(
        preset="3_flat_ring",
        base_type="Breach Ring",
        stats=["chaos res >= 20", "all attributes >= 10"],
        max_price="5d",
        live=False,
    )
    q = composed.trade2_query["query"]
    assert q["type"] == "Breach Ring"
    assert q["filters"]["type_filters"]["filters"]["category"] == {"option": "accessory.ring"}
    assert q["filters"]["trade_filters"]["filters"]["price"] == {"option": "divine", "max": 5}
    count_grps = [g for g in q["stats"] if g["type"] == "count"]
    flat_grp = next(g for g in count_grps if g["value"] == {"min": 3})
    assert len(flat_grp["filters"]) == 4
    assert sum(1 for g in q["stats"] if g.get("filters")) <= 3


def test_composable_groups_tier_floors_and_auto_category_inference() -> None:
    # Auto-infer accessory.ring from base_type="Breach Ring" for both flat damage AND SQLite tiers
    tier_ring = build_trade_link(
        base_type="Breach Ring",
        any_stats=[
            "t1-t2 flat phys",
            "t1-t2 flat fire",
            "t1-t2 flat cold",
            "t1-t2 flat lightning",
        ],
        min_any_match=3,
        exclude_stats=["light radius"],
        live=False,
    )
    by_label = {f.label: f for f in tier_ring.resolved_filters}
    assert by_label["Adds # to # Physical Damage to Attacks"].min == 14.0
    assert by_label["Adds # to # Fire damage to Attacks"].min == 26.5
    assert by_label["Adds # to # Cold damage to Attacks"].min == 20.5
    assert by_label["Adds # to # Lightning damage to Attacks"].min == 24.5
    assert by_label["Adds # to # Fire damage to Attacks"].resolved_tier == "T1-T2 (>=26.5)"

    groups = tier_ring.trade2_query["query"]["stats"]
    assert any(g["type"] == "count" and g["value"] == {"min": 3} for g in groups)
    assert any(g["type"] == "not" and g["filters"] for g in groups)

    # Auto-infer jewel from unique_name="Megalomaniac" so Allocates uses explicit + value.option
    mega = build_trade_link(
        unique_name="Megalomaniac",
        any_stats=["Allocates Void", "Allocates Ruin"],
        min_any_match=2,
        live=False,
    )
    mega_count = next(g for g in mega.trade2_query["query"]["stats"] if g["type"] == "count")
    assert mega_count["value"] == {"min": 2}
    assert mega_count["filters"] == [
        {"id": "explicit.stat_2954116742", "value": {"option": 3492}},
        {"id": "explicit.stat_2954116742", "value": {"option": 8483}},
    ]


def test_full_filter_coverage_and_weighted_and_exchange() -> None:
    full = build_trade_link(
        category="bow",
        rarity="rare",
        min_ilvl=81,
        max_ilvl=84,
        min_quality=20,
        min_dps=600,
        min_pdps=450,
        min_edps=100,
        min_aps=1.4,
        min_crit=7.5,
        min_sockets=2,
        min_empty_sockets=1,
        max_level=80,
        max_dex=200,
        corrupted=False,
        fractured=True,
        sanctified=False,
        mirrored=False,
        min_price="1d",
        max_price="15d",
        max_gold_fee=25000,
        indexed="3days",
        collapse_by_account=True,
        sale_type="priced_with_info",
        seller_account="ExampleSeller",
        sort="pdps_desc",
        live=False,
    )
    flts = full.trade2_query["query"]["filters"]
    assert flts["type_filters"]["filters"]["ilvl"] == {"min": 81, "max": 84}
    assert flts["type_filters"]["filters"]["quality"] == {"min": 20}
    assert flts["equipment_filters"]["filters"]["pdps"] == {"min": 450}
    assert flts["equipment_filters"]["filters"]["edps"] == {"min": 100}
    assert flts["equipment_filters"]["filters"]["total_augment_sockets"] == {"min": 2}
    assert flts["equipment_filters"]["filters"]["rune_sockets"] == {"min": 1}
    assert flts["req_filters"]["filters"] == {"lvl": {"max": 80}, "dex": {"max": 200}}
    assert flts["misc_filters"]["filters"]["fractured_item"] == {"option": "true"}
    assert flts["misc_filters"]["filters"]["corrupted"] == {"option": "false"}
    assert flts["trade_filters"]["filters"]["price"] == {"option": "divine", "min": 1, "max": 15}
    assert flts["trade_filters"]["filters"]["fee"] == {"max": 25000}
    assert flts["trade_filters"]["filters"]["indexed"] == {"option": "3days"}
    assert flts["trade_filters"]["filters"]["collapse"] == {"option": "true"}
    assert flts["trade_filters"]["filters"]["account"] == {"input": "ExampleSeller"}
    assert full.trade2_query["sort"] == {"pdps": "desc"}

    weighted = build_trade_link(
        category="gloves",
        weighted_stats={"flat phys": 1.5, "flat fire": 1.0},
        min_weight=40,
        live=False,
    )
    assert weighted.trade2_query["query"]["stats"][0]["type"] == "weight"
    assert weighted.trade2_query["query"]["stats"][0]["value"] == {"min": 40}
    assert weighted.trade2_query["sort"] == {"statgroup.0": "desc"}

    ex = build_trade_link(
        exchange_want="Divine Orb",
        exchange_have="Exalted Orb",
        min_stock=5,
        live=False,
    )
    assert ex.mode == "exchange"
    assert "/trade2/exchange/poe2/" in ex.trade_url
    assert ex.trade2_query == {
        "exchange": {
            "status": {"option": "online"},
            "have": ["exalted"],
            "want": ["divine"],
            "minimum": 5,
        }
    }


def test_mocked_live_verification_complexity_fallback_and_errors() -> None:
    def _mock_complexity(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 2,
                    "message": "Query is too complex. Logging in will increase this limit.",
                }
            },
        )

    http = Poe2HttpClient(
        sync_transport=httpx.MockTransport(_mock_complexity), rate_limiter=GGGRateLimiter()
    )
    try:
        with Trade2Client(http_client=http) as t2:
            res = build_trade_link(
                category="gloves",
                weighted_stats={"flat phys": 1.5, "flat fire": 1.0},
                min_weight=30,
                live=True,
                trade2_client=t2,
            )
            assert res.verified is False
            assert res.trade_url == res.prefilled_url
            assert any("complexity" in w.lower() for w in res.warnings)
    finally:
        http.close()

    def _mock_bad_filter(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": 0, "message": "Invalid query filter"}})

    http2 = Poe2HttpClient(
        sync_transport=httpx.MockTransport(_mock_bad_filter), rate_limiter=GGGRateLimiter()
    )
    try:
        with Trade2Client(http_client=http2) as t2:
            with pytest.raises(ValueError, match="GGG Trade2 rejected query"):
                build_trade_link(category="ring", live=True, trade2_client=t2)
    finally:
        http2.close()

    def _mock_zero_matches(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "abc123", "result": [], "total": 0})

    http3 = Poe2HttpClient(
        sync_transport=httpx.MockTransport(_mock_zero_matches), rate_limiter=GGGRateLimiter()
    )
    try:
        with Trade2Client(http_client=http3) as t2:
            res = build_trade_link(preset="triple_flat_ring", live=True, trade2_client=t2)
            assert res.verified is True
            assert res.total_matches == 0
            assert res.trade_url.endswith("/abc123")
            assert any("0 matches" in w for w in res.warnings)
    finally:
        http3.close()


def test_cn_realm_returns_cn_guide_without_international_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    mcp_server.poe2_init(GameRealm.CN)

    def _boom(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("CN realm must never POST to international Trade2 API")

    http = Poe2HttpClient(sync_transport=httpx.MockTransport(_boom), rate_limiter=GGGRateLimiter())
    try:
        with Trade2Client(http_client=http) as t2:
            res = build_trade_link(
                preset="triple_flat_ring",
                max_price="5d",
                live=True,
                trade2_client=t2,
            )
            assert res.realm == "cn"
            assert res.verified is False
            assert res.trade_url == CN_MARKET_URL
            assert res.cn_market_url == CN_MARKET_URL
            assert any("accessory.ring" in line for line in res.cn_filter_guide)
    finally:
        http.close()


def test_cli_and_mcp_trade_link_offline_and_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    mcp_server.poe2_init(GameRealm.INTERNATIONAL)
    runner = CliRunner()

    # CLI --list-presets
    presets_cli = runner.invoke(app, ["trade", "link", "--list-presets", "--json"])
    assert presets_cli.exit_code == 0, presets_cli.output
    presets_json = json.loads(presets_cli.stdout)
    assert presets_json["count"] >= 14

    # CLI --search-stats
    search_cli = runner.invoke(
        app, ["trade", "link", "--search-stats", "flat fire", "--category", "ring", "--json"]
    )
    assert search_cli.exit_code == 0, search_cli.output
    search_json = json.loads(search_cli.stdout)
    assert search_json["stats"][0]["trade_ids"] == ["explicit.stat_1573130764"]

    # CLI custom 3-flat ring offline (both JSON and Rich human render)
    ring_cli = runner.invoke(
        app,
        [
            "trade",
            "link",
            "--category",
            "ring",
            "--any-stat",
            "flat phys",
            "--any-stat",
            "flat fire",
            "--any-stat",
            "flat cold",
            "--any-stat",
            "flat lightning",
            "--min-any",
            "3",
            "--max-price",
            "5d",
            "--offline",
            "--json",
        ],
    )
    assert ring_cli.exit_code == 0, ring_cli.output
    ring_json = json.loads(ring_cli.stdout)
    assert ring_json["category"] == "accessory.ring"
    assert "?q=" in ring_json["trade_url"]

    rich_cli = runner.invoke(app, ["trade", "link", "--preset", "triple_flat_ring", "--offline"])
    assert rich_cli.exit_code == 0, rich_cli.output
    assert "https://www.pathofexile.com/trade2/search/poe2/" in rich_cli.stdout

    # MCP poe2_trade_link
    mcp_presets = mcp_server.poe2_trade_link(list_presets=True)
    assert mcp_presets["count"] >= 14

    mcp_stats = mcp_server.poe2_trade_link(search_stats="flat cold", category="ring")
    assert mcp_stats["stats"][0]["trade_ids"] == ["explicit.stat_4067062424"]

    mcp_link = mcp_server.poe2_trade_link(
        preset="triple_flat_ring",
        base_type="Breach Ring",
        max_price="10d",
        live=False,
    )
    assert mcp_link["base_type"] == "Breach Ring"
    assert mcp_link["trade2_query"]["query"]["filters"]["trade_filters"]["filters"]["price"] == {
        "option": "divine",
        "max": 10,
    }


def test_live_trade2_link_builder_end_to_end() -> None:
    ring = build_trade_link(
        preset="triple_flat_ring",
        max_price="10d",
        live=True,
        fetch_sample=2,
    )
    assert ring.verified is True
    assert ring.total_matches is not None and ring.total_matches > 0
    assert ring.query_id
    assert "Forbidden%20Rites" in ring.trade_url
    assert len(ring.sample_listings) >= 1
    first_mods = " ".join(ring.sample_listings[0].mods).lower()
    assert "damage to attacks" in first_mods

    # Live weighted query gracefully falls back to prefilled ?q= URL on unauth complexity cap
    weighted = build_trade_link(
        category="gloves",
        weighted_stats={"flat phys": 1.5, "flat fire": 1.0, "flat cold": 1.0},
        min_weight=30,
        live=True,
    )
    assert "?q=" in weighted.prefilled_url
    if not weighted.verified:
        assert weighted.trade_url == weighted.prefilled_url
        assert weighted.warnings

    # Live search_trade_stats helper sanity
    hits = search_trade_stats("open prefix", category="ring", limit=3)
    assert hits and hits[0].trade_ids == ["pseudo.pseudo_number_of_empty_prefix_mods"]
