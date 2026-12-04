# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from poe2brain.http import Poe2HttpClient
from poe2brain.models.trade import CurrencyQuote
from poe2brain.trade import economy, economy_bosses, economy_sources


@pytest.mark.parametrize(
    "module_name",
    [
        "poe2brain.trade.economy",
        "poe2brain.trade.economy_sources",
        "poe2brain.trade.economy_bosses",
        "poe2brain.trade",
    ],
)
def test_cold_import_submodules(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Failed cold import of {module_name}: {proc.stderr}"


@pytest.mark.parametrize(
    "leaf_filename",
    [
        "economy_sources.py",
        "economy_bosses.py",
    ],
)
def test_submodules_have_zero_circular_import_on_economy(leaf_filename: str) -> None:
    import ast

    src_path = Path(economy.__file__).resolve().parent / leaf_filename
    tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "poe2brain.trade.economy", (
                    f"{leaf_filename} must not import poe2brain.trade.economy"
                )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod not in ("economy", "poe2brain.trade.economy"), (
                f"{leaf_filename} must not import from {mod}"
            )
            if mod == "poe2brain.trade" or (node.level > 0 and mod == ""):
                imported = {a.name for a in node.names}
                assert "economy" not in imported, f"{leaf_filename} must not import economy"

    # Also verify standalone load without poe2brain.trade.economy in sys.modules
    code = (
        "import importlib.util, sys; "
        f"spec = importlib.util.spec_from_file_location('_leaf', {str(src_path)!r}); "
        "mod = importlib.util.module_from_spec(spec); "
        "sys.modules['_leaf'] = mod; "
        "spec.loader.exec_module(mod); "
        "assert 'poe2brain.trade.economy' not in sys.modules"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_economy_public_and_private_symbol_parity() -> None:
    expected_from_sources = (
        "DEFAULT_ECONOMY_TTL_SECONDS",
        "POENINJA_EXCHANGE_TYPES",
        "POENINJA_STASH_ITEM_TYPES",
        "_NINJA_ITEM_TYPE_TO_CATEGORY",
        "POE2SCOUT_UNIQUE_CATEGORIES",
        "CRAFTING_CATEGORIES",
        "REQUIRED_CRAFTING_SLUGS",
        "DIRECT_SLUG_ALIASES",
        "_NINJA_TYPE_TO_CATEGORY",
        "_TIERED_ORB_SLUG_CHAINS",
        "_SHARD_PARENT_ORBS",
        "_APOSTROPHE_RE",
        "_NON_ALNUM_RE",
        "_is_placeholder_item_name",
        "normalize_market_slug",
        "_candidate_alias_slugs",
        "LeagueEconomySummary",
        "ReferenceRates",
        "UniqueMarketQuote",
        "PriceHistoryPoint",
        "MarketOpportunity",
        "_MergedMarketEntry",
        "_LeagueSnapshot",
        "_positive_float",
        "_normalize_category_filter",
        "_matches_category",
        "_compute_7d_change_from_logs",
        "_build_quote",
        "_extract_ninja_exalted_price",
        "_build_league_snapshot",
        "export_snapshot_dict",
        "load_snapshot_from_dict",
    )
    for name in expected_from_sources:
        assert hasattr(economy, name), f"Missing re-export on economy.py: {name}"
        assert getattr(economy, name) is getattr(economy_sources, name)

    expected_from_bosses = (
        "ENDGAME_BOSS_SPECS",
        "calculate_boss_ev",
        "drop_pricing_note",
    )
    for name in expected_from_bosses:
        assert hasattr(economy, name), f"Missing re-export on economy.py: {name}"
        assert getattr(economy, name) is getattr(economy_bosses, name)

    expected_service_methods = (
        "close",
        "list_leagues",
        "get_exchange_overview",
        "get_item_overview",
        "get_reference_rates",
        "convert_to_exalted",
        "get_price",
        "search_prices",
        "get_bulk_crafting_prices",
        "get_currencies_by_category",
        "get_uniques_by_category",
        "get_item_history",
        "get_pair_history",
        "scan_market_opportunities",
        "compare_boss_ev",
        "get_category_market_summary",
        "_scout_url",
        "_ninja_url",
        "_cached_get",
        "_resolve_scout_currency_item_id",
        "_resolve_scout_item_id",
        "_try_load_remote_snapshot",
        "_ensure_snapshot",
    )
    for method_name in expected_service_methods:
        assert callable(getattr(economy.EconomyService, method_name, None)), (
            f"Missing EconomyService.{method_name}"
        )


def test_economy_bosses_drop_tables_warnings_and_ev_math() -> None:
    assert len(economy_bosses.ENDGAME_BOSS_SPECS) == 7
    assert (
        economy_bosses.drop_pricing_note("Prism of Belief", is_variable_roll=True)
        == economy_bosses.VARIABLE_ROLL_FLOOR_WARNING
    )
    assert (
        economy_bosses.drop_pricing_note("Temporalis", is_variable_roll=False)
        == economy_bosses.TEMPORALIS_NO_HIT_NOTE
    )
    assert (
        economy_bosses.drop_pricing_note("Sacred Flame", is_variable_roll=False)
        == economy_bosses.STANDARD_UNIQUE_QUOTE_NOTE
    )

    prices_ex: dict[str, float] = {
        "Djinn Barya": 50.0,
        "Against the Darkness": 1000.0,
        "Temporalis": 250000.0,
        "Breachstone": 200.0,
        "Controlled Metamorphosis": 900.0,
        "Hand of Wisdom and Action": 1800.0,
    }

    def _fake_price(name: str) -> CurrencyQuote | None:
        val = prices_ex.get(name)
        if val is None:
            return None
        return CurrencyQuote(
            id=economy_sources.normalize_market_slug(name),
            name=name,
            category="unique",
            league="Forbidden Rites",
            exalted=val,
            divine=val / 450.0,
            source="test",
        )

    rep = economy_bosses.calculate_boss_ev(
        "Forbidden Rites",
        divine_exalted=450.0,
        get_price_fn=_fake_price,
    )
    assert rep["league"] == "Forbidden Rites"
    assert rep["divine_exalted"] == 450.0
    by_id = {e["id"]: e for e in rep["encounters"]}

    # Temporalis is excluded from top_standard_drop; Sekhema uses Against the Darkness (1000/50=20)
    sekhema = by_id["sekhema_zarokh"]
    assert sekhema["top_standard_drop"] == "Against the Darkness"
    assert sekhema["jackpot_to_ticket_ratio"] == 20.0
    notes = {d["name"]: d["pricing_note"] for d in sekhema["chase_drops"]}
    assert notes["Against the Darkness"] == economy_bosses.VARIABLE_ROLL_FLOOR_WARNING
    assert notes["Temporalis"] == economy_bosses.TEMPORALIS_NO_HIT_NOTE

    # Encounter filter returns matching encounter only
    filtered = economy_bosses.calculate_boss_ev(
        "Forbidden Rites",
        divine_exalted=450.0,
        get_price_fn=_fake_price,
        encounter="breach",
    )
    assert [e["id"] for e in filtered["encounters"]] == ["xesht_breach"]
    assert filtered["encounters"][0]["jackpot_to_ticket_ratio"] == 9.0


def test_economy_sources_reliquary_disambiguation_and_sanitization() -> None:
    with pytest.raises(ValueError, match="stash"):
        economy_sources.build_ninja_url(
            "https://poe.ninja/poe2/api", "/economy/stash/current/currency/overview"
        )

    snap = economy_sources._build_league_snapshot(
        league="Forbidden Rites",
        fetched_at=1000.0,
        scout_refs=[
            {"ApiId": "exalted", "RelativePrice": 1.0},
            {"ApiId": "chaos", "RelativePrice": 36.0},
            {"ApiId": "divine", "RelativePrice": 450.0},
        ],
        scout_items=[
            {
                "ItemId": 1,
                "CategoryApiId": "jewel",
                "ApiId": None,
                "Name": "Against the Darkness",
                "Type": "Time-Lost Diamond",
                "Text": "Against the Darkness Time-Lost Diamond",
                "CurrentPrice": 1800.0,
            },
            {
                "ItemId": 2,
                "CategoryApiId": "vaultkeys",
                "ApiId": "against-the-darkness",
                "Name": None,
                "Text": "Zarokh's Reliquary Key: Against the Darkness",
                "CurrentPrice": 90000.0,
            },
            {
                "ItemId": 3,
                "CategoryApiId": "currency",
                "ApiId": "transmutation-shard",
                "Text": "Transmutation Shard",
                "CurrentPrice": 500.0,
            },
        ],
        ninja_payloads={
            "Currency": {
                "core": {"primary": "divine", "rates": {"exalted": 450.0, "chaos": 12.5}},
                "lines": [
                    {"id": "divine", "primaryValue": 1.0, "volumePrimaryValue": 1000.0},
                    {"id": "chaos", "primaryValue": 0.08, "volumePrimaryValue": 500.0},
                    {
                        "id": "prismatic-alloy",
                        "primaryValue": 0.02 / 450.0,
                        "volumePrimaryValue": 0.01,
                    },
                ],
                "items": [
                    {"id": "divine", "name": "Divine Orb"},
                    {"id": "chaos", "name": "Chaos Orb"},
                    {"id": "prismatic-alloy", "name": "Prismatic Alloy"},
                ],
            }
        },
    )

    assert snap.entries_by_id["against-the-darkness"].category == "jewel"
    assert snap.entries_by_id["against-the-darkness"].quote is not None
    assert snap.entries_by_id["against-the-darkness"].quote.exalted == pytest.approx(1800.0)
    assert snap.entries_by_id["transmutation-shard"].quote is None

    bulk = economy_sources.sanitize_bulk_crafting_prices(snap)
    assert bulk["prismatic-alloy"] is not None
    assert bulk["prismatic-alloy"].exalted == pytest.approx(25.0)
    assert bulk["recombinator"] is None

    # Canonical sanitize_crafting_quotes supports reference_prices lowball/spike guards + anomalies
    anomalies: list[str] = []
    sanitized = economy_sources.sanitize_crafting_quotes(
        {
            "omen-of-whittling": CurrencyQuote(
                id="omen-of-whittling",
                name="Omen of Whittling",
                category="ritual",
                exalted=0.5,
                volume_primary=0.01,
            ),
            "aug": CurrencyQuote(
                id="aug",
                name="Orb of Augmentation",
                category="currency",
                exalted=20.0,
                volume_primary=0.02,
            ),
        },
        reference_prices={"Omen of Whittling": 180.0, "Orb of Augmentation": 0.2},
        anomalies=anomalies,
        include_required_slugs=False,
    )
    assert sanitized["omen-of-whittling"] is not None
    assert sanitized["omen-of-whittling"].exalted == pytest.approx(180.0)
    assert sanitized["aug"] is not None
    assert sanitized["aug"].exalted == pytest.approx(0.2)
    assert len(anomalies) == 2

    # Round-trip snapshot serialization
    exported = economy_sources.export_snapshot_dict(snap, updated_at="2026-12-03T00:00:00Z")
    restored = economy_sources.load_snapshot_from_dict(exported, fetched_at=2000.0)
    assert restored.rates.divine_exalted == pytest.approx(450.0)
    assert restored.entries_by_id["against-the-darkness"].quote is not None


def test_monkeypatch_compatibility_on_economy_module_and_service(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[str] = []

    def fake_get_cached_json(url: str, **_: Any) -> Any:
        calls.append(url)
        if url.endswith("/poe2/Leagues"):
            return [
                {
                    "Value": "Forbidden Rites",
                    "ShortName": "forbiddenrites",
                    "IsCurrent": True,
                    "DivinePrice": 420.0,
                    "ChaosDivinePrice": 12.0,
                }
            ]
        return []

    monkeypatch.setattr(economy, "get_cached_json", fake_get_cached_json)

    http = Poe2HttpClient(sync_transport=httpx.MockTransport(lambda req: httpx.Response(500)))
    with economy.EconomyService(
        http_client=http,
        cache_dir=tmp_path,
        ninja_exchange_types=(),
    ) as econ:
        leagues = econ.list_leagues()
        assert len(leagues) == 1
        assert leagues[0].divine_exalted == pytest.approx(420.0)
        assert any(u.endswith("/poe2/Leagues") for u in calls)

        # Instance-level monkeypatch of get_reference_rates + get_price flows into compare_boss_ev
        monkeypatch.setattr(
            econ,
            "get_reference_rates",
            lambda league, force_refresh=False: economy.ReferenceRates(
                league=league,
                chaos_exalted=40.0,
                divine_exalted=500.0,
                chaos_per_divine=12.5,
                rates_in_exalted={"exalted": 1.0, "chaos": 40.0, "divine": 500.0},
            ),
        )
        monkeypatch.setattr(
            econ,
            "get_price",
            lambda q, league="Forbidden Rites", force_refresh=False: CurrencyQuote(
                id=economy.normalize_market_slug(q),
                name=q,
                category="currency",
                league=league,
                exalted=100.0 if "Breachstone" in q else 2500.0,
                divine=0.2 if "Breachstone" in q else 5.0,
                source="monkeypatch",
            ),
        )
        boss_rep = econ.compare_boss_ev("Forbidden Rites", encounter="xesht_breach")
        assert boss_rep["divine_exalted"] == 500.0
        assert boss_rep["encounters"][0]["entry_cost_exalted"] == 100.0
        assert boss_rep["encounters"][0]["jackpot_to_ticket_ratio"] == 25.0

        # Module-level monkeypatch of _build_league_snapshot is honored by _ensure_snapshot
        sentinel_snap = economy._LeagueSnapshot(
            fetched_at=123.0,
            rates=economy.ReferenceRates(
                league="Forbidden Rites",
                chaos_exalted=30.0,
                divine_exalted=300.0,
                chaos_per_divine=10.0,
                rates_in_exalted={"exalted": 1.0, "chaos": 30.0, "divine": 300.0},
            ),
            entries_by_id={},
            alias_to_id={},
        )
        monkeypatch.setattr(economy, "_build_league_snapshot", lambda **_: sentinel_snap)
        monkeypatch.setattr(
            economy,
            "fetch_live_source_payloads",
            lambda **_: ([], [], {}, {}),
        )
        assert econ._ensure_snapshot("Forbidden Rites", force_refresh=True) is sentinel_snap
    http.close()
