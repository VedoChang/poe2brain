# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Deterministic tests for universal securable defaults and smart price-check relaxation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from poe2brain.http import GGGRateLimiter, Poe2HttpClient
from poe2brain.models.common import SaleType
from poe2brain.models.trade import CurrencyQuote, TradeListing
from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.economy_sources import ReferenceRates
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.price_plan import USES_REMAINING_TRADE_ID, build_price_check_plan
from poe2brain.trade.stat_matcher import build_item_trade_query, build_natural_trade_query
from poe2brain.trade.trade2_client import Trade2Client, summarize_price_check

BREACH_TABLET_4MOD = """Item Class: Tablet
Rarity: Rare
Planar Command
Breach Tablet
--------
Item Level: 82
--------
Adds an Otherworldy Breach to a Map (implicit)
10 uses remaining (implicit)
--------
42% increased Quantity of Wombgifts found in Map
Map has 15% increased Monster Rarity
26% increased Gold found in Map
Map contains 3 additional Rare Chests
"""

RITUAL_TABLET_4MOD = """Item Class: Tablet
Rarity: Rare
Occult Seal
Ritual Tablet
--------
Item Level: 82
--------
Adds Ritual Altars to a Map (implicit)
10 uses remaining (implicit)
--------
10% increased Rarity of Items found in Map
Ritual Favours in Map have 58% increased chance to be Omens
Ritual Altars in Map allow rerolling Favours 2 additional times
28% increased Gold found in Map
"""

DEPLETED_TABLET = """Item Class: Tablet
Rarity: Rare
Spent Seal
Breach Tablet
--------
Item Level: 82
--------
Adds an Otherworldy Breach to a Map (implicit)
2 uses remaining (implicit)
--------
42% increased Quantity of Wombgifts found in Map
Map has 15% increased Monster Rarity
26% increased Gold found in Map
"""

PURE_JUNK_TABLET = """Item Class: Tablet
Rarity: Rare
Dull Stone
Irradiated Tablet
--------
Item Level: 82
--------
Irradiates a Map (implicit)
10 uses remaining (implicit)
--------
26% increased Gold found in Map
Map contains 2 additional Rare Chests
Map has 85% increased chance to contain Shrines
Map has 85% increased chance to contain Strongboxes
"""

RARE_RING_6MOD = """Item Class: Rings
Rarity: Rare
Storm Coil
Breach Ring
--------
Item Level: 82
--------
+82 to maximum Life
+38% to Chaos Resistance
+34% to Fire Resistance
Adds 12 to 24 Cold Damage to Attacks
15% increased Light Radius
12% reduced Attribute Requirements
"""

FRACTURED_BOOTS = """Item Class: Boots
Rarity: Rare
Gale Stride
Sekhema Sandals
--------
Item Level: 82
--------
35% increased Movement Speed (fractured)
+42% to Lightning Resistance
+35% to Cold Resistance
15% increased Light Radius
"""


def _collect_stat_ids(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for grp in payload.get("query", {}).get("stats", []):
        for flt in grp.get("filters", []):
            fid = str(flt.get("id") or "")
            if fid:
                out[fid] = dict(flt.get("value") or {})
    return out


class _StubEconomy:
    def get_reference_rates(self, league: str = "Forbidden Rites") -> ReferenceRates:
        return ReferenceRates(
            league=league,
            divine_exalted=450.0,
            chaos_exalted=12.0,
            chaos_per_divine=37.5,
            rates_in_exalted={"exalted": 1.0, "divine": 450.0, "chaos": 12.0},
            sources_used=["stub"],
        )

    def get_price(self, name: str, league: str = "Forbidden Rites") -> CurrencyQuote | None:
        return None


def _make_listing_row(
    listing_id: str, account: str, amount: float, fee: int = 120
) -> dict[str, Any]:
    return {
        "id": listing_id,
        "listing": {
            "account": {"name": account, "online": {"league": "Forbidden Rites"}},
            "price": {"type": "~b/o", "amount": amount, "currency": "exalted"},
            "fee": fee,
            "indexed": "2026-12-04T12:00:00Z",
        },
        "item": {
            "baseType": "Breach Tablet",
            "name": "Sample",
            "rarity": "Rare",
            "ilvl": 82,
            "explicitMods": ["42% increased Quantity of Wombgifts found in Map"],
        },
    }


def test_universal_securable_defaults_across_trade_layers() -> None:
    parsed = parse_clipboard_item(BREACH_TABLET_4MOD)
    item_q = build_item_trade_query(parsed)
    assert item_q["query"]["status"] == {"option": "securable"}

    nat_q = build_natural_trade_query(
        category="Boots", stat_constraints=[("movement speed", 30, None)]
    )
    assert nat_q["query"]["status"] == {"option": "securable"}

    tclient = Trade2Client(economy=_StubEconomy())  # type: ignore[arg-type]
    # Bare query defaults to securable
    body_default = tclient._prepare_search_body(
        {"type": "Breach Tablet"}, status_option=None, securable_only=None, sort=None
    )
    assert body_default["query"]["status"] == {"option": "securable"}

    # Explicit securable_only=False switches to available even if inner query had securable
    body_opt_out = tclient._prepare_search_body(
        item_q, status_option=None, securable_only=False, sort=None
    )
    assert body_opt_out["query"]["status"] == {"option": "available"}

    # Explicit status_option="online" is honored when securable_only is not forced True
    body_online = tclient._prepare_search_body(
        {"type": "Breach Tablet"}, status_option="online", securable_only=None, sort=None
    )
    assert body_online["query"]["status"] == {"option": "online"}

    # Explicit securable_only=True overrides available in query
    body_forced = tclient._prepare_search_body(
        {"query": {"status": {"option": "available"}, "type": "Breach Tablet"}},
        status_option=None,
        securable_only=True,
        sort=None,
    )
    assert body_forced["query"]["status"] == {"option": "securable"}

    # Lua optimizer fallback also defaults to securable (index 1)
    lua_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "poe2brain"
        / "pob"
        / "lua"
        / "modules"
        / "optimizers.lua"
    )
    lua_src = lua_path.read_text(encoding="utf-8")
    assert 'params.statusOption or "securable"' in lua_src


def test_securable_outlier_warning_omits_redundant_buyout_prompt() -> None:
    listings = [
        TradeListing(
            listing_id=f"l{i}",
            base_type="Breach Tablet",
            price_amount=amt,
            price_currency="exalted",
            price_exalted=amt,
            sale_type=SaleType.SECURABLE,
            fee=120,
            account_name=f"acct_{i}",
        )
        for i, amt in enumerate([10.0, 100.0, 105.0, 110.0, 115.0, 120.0])
    ]
    res = summarize_price_check(listings, league="Forbidden Rites")
    assert res.fixer_warnings
    assert "anchor to median" in res.fixer_warnings[0]
    assert "verify Instant Buyout" not in res.fixer_warnings[0]


def test_tablet_price_plan_prunes_fillers_and_caps_depleted_uses() -> None:
    breach = parse_clipboard_item(BREACH_TABLET_4MOD)
    plan = build_price_check_plan(breach)
    assert len(plan.steps) >= 2
    s0 = plan.steps[0]
    assert s0.strategy == "smart_core"
    assert s0.payload["query"]["status"] == {"option": "securable"}
    assert any("Wombgifts" in f for f in s0.matched_filters)
    assert any("Monster Rarity" in f for f in s0.matched_filters)
    assert any("uses remaining" in f for f in s0.matched_filters)
    assert any("Gold" in f for f in s0.dropped_filters)
    assert any("Rare Chests" in f for f in s0.dropped_filters)
    ids0 = _collect_stat_ids(s0.payload)
    assert ids0[USES_REMAINING_TRADE_ID] == {"min": 9}

    # Ritual Tablet: 3 top-tier mods kept, Gold pruned, top_synergy picks prefix + suffix pair
    ritual = parse_clipboard_item(RITUAL_TABLET_4MOD)
    rplan = build_price_check_plan(ritual)
    assert rplan.steps[0].strategy == "smart_core"
    assert any("Gold" in f for f in rplan.steps[0].dropped_filters)
    synergy = next(st for st in rplan.steps if st.strategy == "top_synergy")
    non_uses = [f for f in synergy.matched_filters if "uses remaining" not in f]
    assert len(non_uses) == 2
    assert any("Rarity of Items" in f for f in non_uses)  # prefix
    assert any("Omens" in f or "rerolling" in f for f in non_uses)  # suffix

    # Depleted tablet (2 uses) caps uses with max<=2 / max<=3 so it never compares vs 10-use
    dep = parse_clipboard_item(DEPLETED_TABLET)
    dplan = build_price_check_plan(dep)
    assert any("Depleted tablet" in w for w in dplan.extra_warnings)
    dep_ids0 = _collect_stat_ids(dplan.steps[0].payload)
    assert dep_ids0[USES_REMAINING_TRADE_ID] == {"max": 2}
    assert "<=2 uses remaining" in dplan.steps[0].matched_filters

    # Pure-filler tablet provides a base_floor step with 0 explicit mods so it quotes real floor
    junk = parse_clipboard_item(PURE_JUNK_TABLET)
    jplan = build_price_check_plan(junk)
    floor_step = jplan.steps[-1]
    assert floor_step.strategy == "base_floor"
    floor_ids = _collect_stat_ids(floor_step.payload)
    assert set(floor_ids.keys()) <= {USES_REMAINING_TRADE_ID}


def test_rare_gear_plan_prunes_filler_and_preserves_fractured_core() -> None:
    ring = parse_clipboard_item(RARE_RING_6MOD)
    plan = build_price_check_plan(ring)
    assert plan.steps[0].strategy == "smart_core"
    assert any("Light Radius" in f for f in plan.steps[0].dropped_filters)
    assert any("maximum Life" in f for f in plan.steps[0].matched_filters)
    assert any("Chaos Resistance" in f for f in plan.steps[0].matched_filters)

    boots = parse_clipboard_item(FRACTURED_BOOTS)
    bplan = build_price_check_plan(boots)
    for st in bplan.steps:
        assert any("Movement Speed" in f for f in st.matched_filters)
    assert any("Light Radius" in f for f in bplan.steps[0].dropped_filters)


def test_unmatched_explicit_mod_emits_warning() -> None:
    weird_tablet = """Item Class: Tablet
Rarity: Rare
Mystery Seal
Breach Tablet
--------
Item Level: 82
--------
10 uses remaining (implicit)
--------
42% increased Quantity of Wombgifts found in Map
99% increased Totally Invented Mod Text That Does Not Exist
"""
    parsed = parse_clipboard_item(weird_tablet)
    plan = build_price_check_plan(parsed)
    assert any("could not be matched to trade2 stats" in w for w in plan.extra_warnings)


def test_advisor_progressive_relaxation_stops_early_or_relaxes_until_3_comps() -> None:
    calls: list[dict[str, Any]] = []

    def transport(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/search/" in path:
            body = json.loads(request.content.decode("utf-8"))
            calls.append(body)
            # Fail Step 0 (too narrow), return 4 securable comparables on Step 1
            if len(calls) == 1:
                return httpx.Response(200, json={"id": "q_empty", "total": 0, "result": []})
            return httpx.Response(
                200,
                json={"id": "q_relaxed", "total": 12, "result": ["id1", "id2", "id3", "id4"]},
            )
        return httpx.Response(
            200,
            json={
                "result": [
                    _make_listing_row("id1", "acct_1", 100.0),
                    _make_listing_row("id2", "acct_2", 120.0),
                    _make_listing_row("id3", "acct_3", 140.0),
                    _make_listing_row("id4", "acct_4", 160.0),
                ]
            },
        )

    econ = _StubEconomy()
    http_client = Poe2HttpClient(
        sync_transport=httpx.MockTransport(transport), rate_limiter=GGGRateLimiter()
    )
    t2 = Trade2Client(http_client=http_client, economy=econ)  # type: ignore[arg-type]
    adv = TradeAdvisor(economy=econ, trade2=t2)  # type: ignore[arg-type]
    try:
        res = adv.price_check_item(BREACH_TABLET_4MOD)
        assert len(calls) == 2  # stopped immediately once Step 1 found >=3 securable comps
        assert all(c["query"]["status"] == {"option": "securable"} for c in calls)
        assert res.query_strategy == "relaxed_core"
        assert res.relaxation_steps == 1
        assert res.distribution.count_securable == 4
        assert res.recommended_market_value_exalted == 130.0
        assert any("Wombgifts" in f for f in res.matched_filters)
        assert any("Gold" in f for f in res.dropped_filters)
    finally:
        http_client.close()
