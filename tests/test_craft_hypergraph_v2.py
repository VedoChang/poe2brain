# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server
from poe2brain.cli import app
from poe2brain.crafting import (
    CraftingPlanner,
    ModPoolEngine,
    RemovedLeverError,
    parse_flex_expression,
    parse_jackpot_expression,
    plan_craft_v2,
    recommend_craft_next,
)

HALF_CRAFTED_RING = """Item Class: Rings
Rarity: Rare
Foe Loop
Prismatic Ring
--------
Requires: Level 60
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+105 to maximum Life
+42% to Fire Resistance
"""

JACKPOT_RING = """Item Class: Rings
Rarity: Rare
Blight Band
Prismatic Ring
--------
Requires: Level 81
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+26% to Chaos Resistance
+12 to Accuracy Rating
"""

COMPLETE_FLEX_RING = """Item Class: Rings
Rarity: Rare
Storm Knot
Prismatic Ring
--------
Requires: Level 82
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+108 to maximum Life
+43% to Fire Resistance
+44% to Cold Resistance
"""


@pytest.fixture(scope="module")
def engine() -> ModPoolEngine:
    eng = ModPoolEngine()
    yield eng
    eng.close()


@pytest.fixture(scope="module")
def planner(engine: ModPoolEngine) -> CraftingPlanner:
    return CraftingPlanner(engine)


def test_flex_and_jackpot_expression_parsing() -> None:
    req, alts = parse_flex_expression(
        "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"
    )
    assert req == 2
    assert alts == ["T1 Fire Resistance", "T1 Cold Resistance", "T1 Lightning Resistance"]

    req_default, alts_default = parse_flex_expression("T1 Fire Resistance|T1 Cold Resistance")
    assert req_default == 1
    assert len(alts_default) == 2

    with pytest.raises(ValueError, match="1 <= M <= N"):
        parse_flex_expression("3:T1 Fire Resistance|T1 Cold Resistance")
    with pytest.raises(ValueError, match="1 <= M <= N"):
        parse_flex_expression("0:T1 Fire Resistance|T1 Cold Resistance")
    with pytest.raises(ValueError, match="cannot be empty"):
        parse_flex_expression("   ")

    mod_q, px = parse_jackpot_expression("T1 Chaos Resistance:150")
    assert mod_q == "T1 Chaos Resistance"
    assert px == pytest.approx(150.0)

    mod_q2, px2 = parse_jackpot_expression("T1 Chaos Resistance:2d", divine_rate_ex=450.0)
    assert mod_q2 == "T1 Chaos Resistance"
    assert px2 == pytest.approx(900.0)

    mod_q3, px3 = parse_jackpot_expression("T1 Chaos Resistance")
    assert mod_q3 == "T1 Chaos Resistance"
    assert px3 is None

    with pytest.raises(ValueError, match="positive"):
        parse_jackpot_expression("T1 Chaos Resistance:0")


def test_removed_lever_and_slot_feasibility_guards(engine: ModPoolEngine) -> None:
    with pytest.raises(RemovedLeverError):
        plan_craft_v2(
            engine,
            base="Prismatic Ring",
            ilvl=82,
            flex_exprs=["1:Omen of Homogenising Exaltation|T1 Fire Resistance"],
        )

    with pytest.raises(ValueError, match="exceeding"):
        plan_craft_v2(
            engine,
            base="Prismatic Ring",
            ilvl=82,
            want_mods=["T1 Fire Resistance", "T1 Cold Resistance"],
            flex_exprs=["2:T1 Lightning Resistance|T1 Chaos Resistance"],
        )


def test_hypergraph_v2_conjunctive_parity_and_flex_advantage(
    engine: ModPoolEngine, planner: CraftingPlanner
) -> None:
    v1 = planner.plan_craft(
        "Prismatic Ring",
        82,
        ["T1 maximum Life", "T1 Fire Resistance"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    v2_conj = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T1 maximum Life", "T1 Fire Resistance"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    assert v2_conj.solver == "hypergraph_ssp_v2"
    assert v2_conj.expected_cost_exalted == pytest.approx(v1.expected_cost_exalted, rel=0.03)

    # Disjunctive 2-of-3 res + T2 Life must be cheaper than 2 specific T1 res + T2 Life
    v2_flex = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        base_cost_ex=2.0,
        n_sims=1500,
    )
    v2_strict = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life", "T1 Fire Resistance", "T1 Cold Resistance"],
        base_cost_ex=2.0,
        n_sims=1500,
    )
    assert len(v2_flex.flex_groups) == 1
    assert v2_flex.flex_groups[0].required_count == 2
    assert v2_flex.flex_groups[0].total_alternatives == 3
    assert v2_flex.expected_cost_exalted < v2_strict.expected_cost_exalted

    # Verify all 3 profiles exist with exact metrics and valid ordering
    assert set(v2_flex.profiles.keys()) == {"optimal_ev", "safe_steady", "low_click"}
    opt = v2_flex.profiles["optimal_ev"]
    safe = v2_flex.profiles["safe_steady"]
    low = v2_flex.profiles["low_click"]

    for prof in (opt, safe, low):
        assert prof.expected_cost_ex > 0
        assert prof.p50_ex <= prof.p80_ex + 1e-6 <= prof.p95_ex + 1e-6
        assert prof.expected_clicks > 0
        assert prof.expected_restarts >= 0
        assert 0.0 < prof.success_probability_per_base <= 1.0
        assert len(prof.policy_steps) >= 1

    assert opt.expected_cost_ex <= safe.expected_cost_ex + 0.05
    assert low.expected_clicks <= opt.expected_clicks + 0.05
    assert low.expected_restarts <= opt.expected_restarts + 0.05


def test_hypergraph_v2_jackpot_lowers_net_expected_cost(engine: ModPoolEngine) -> None:
    no_jp = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    with_jp = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        jackpot_exprs=["T1 Chaos Resistance:150"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    assert len(with_jp.jackpots) == 1
    assert with_jp.jackpots[0].pricing_source == "explicit"
    assert with_jp.jackpots[0].resale_ex == pytest.approx(150.0)
    assert with_jp.expected_jackpot_credit_exalted > 0.0
    assert with_jp.expected_cost_exalted < no_jp.expected_cost_exalted
    assert with_jp.expected_cost_exalted == pytest.approx(
        with_jp.gross_expected_cost_exalted - with_jp.expected_jackpot_credit_exalted, abs=0.05
    )

    # Auto-estimated jackpot pricing without `:price` suffix also works cleanly
    auto_jp = plan_craft_v2(
        engine,
        base="Zealot Bow",
        ilvl=82,
        want_mods=["T2 Physical Damage"],
        jackpot_exprs=["T1 Elemental Damage with Attacks"],
        base_cost_ex=2.0,
        n_sims=800,
    )
    assert len(auto_jp.jackpots) == 1
    assert auto_jp.jackpots[0].pricing_source == "auto_estimated"
    assert auto_jp.jackpots[0].resale_ex > 0.0


def test_craft_next_v2_flex_jackpot_and_stop_loss(
    engine: ModPoolEngine, planner: CraftingPlanner
) -> None:
    # Half-crafted ring already has T1 Life + T1 Fire Res; wants T1 Life + 2-of-3 Ele Res
    rep = recommend_craft_next(
        engine,
        planner,
        item_text=HALF_CRAFTED_RING,
        target_mods=["T1 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        base_cost_ex=2.0,
        offline_prices=True,
    )
    assert rep.solver_mode == "hypergraph_v2"
    assert rep.stop_loss_verdict == "continue"
    assert rep.continue_ev_ex is not None
    assert rep.restart_ev_ex is not None
    assert rep.continue_ev_ex < rep.restart_ev_ex
    assert rep.ev_savings_continuing_ex is not None and rep.ev_savings_continuing_ex > 0
    assert len(rep.flex_groups) == 1
    assert rep.flex_groups[0]["matched_count"] == 1
    assert rep.flex_groups[0]["satisfied"] is False
    assert rep.recommended_option is not None
    assert rep.recommended_option.collateral_brick_prob == 0.0

    # Complete ring -> already_complete
    done_rep = recommend_craft_next(
        engine,
        planner,
        item_text=COMPLETE_FLEX_RING,
        target_mods=["T1 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        offline_prices=True,
    )
    assert done_rep.stop_loss_verdict == "already_complete"
    assert done_rep.continue_ev_ex == 0.0

    # Jackpot ring (0 target hits, T1 Chaos Resistance valued at 300 Ex) -> sell jackpot!
    jp_rep = recommend_craft_next(
        engine,
        planner,
        item_text=JACKPOT_RING,
        target_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        jackpot_exprs=["T1 Chaos Resistance:300"],
        base_cost_ex=2.0,
        offline_prices=True,
    )
    assert jp_rep.stop_loss_verdict == "sell_or_restart"
    assert jp_rep.sell_jackpot_recommended is True
    assert len(jp_rep.jackpot_hits) == 1
    assert jp_rep.sell_jackpot_ev_ex is not None
    assert jp_rep.restart_ev_ex is not None
    assert jp_rep.sell_jackpot_ev_ex < jp_rep.restart_ev_ex


def test_craft_profit_slim_default_and_full_mode_cli_and_mcp() -> None:
    runner = CliRunner()

    # Slim default CLI payload must be < 15 KB
    slim_res = runner.invoke(
        app, ["craft", "profit", "--offline-prices", "--sims", "400", "--json"]
    )
    assert slim_res.exit_code == 0, slim_res.output
    slim_bytes = len(slim_res.stdout.encode("utf-8"))
    assert slim_bytes < 15_000, f"Expected slim craft profit < 15 KB, got {slim_bytes} bytes"
    slim_data = json.loads(slim_res.stdout)
    assert slim_data["_payload_mode"] == "slim"
    assert slim_data["total_recipes_evaluated"] == 15
    assert slim_data["profitable_count"] >= 1
    assert len(slim_data["evaluations"]) == 15
    assert "execution_steps" not in slim_data["evaluations"][0]
    assert "confidence" in slim_data["evaluations"][0]
    assert "top_overall" not in slim_data

    # Full CLI payload with --full returns complete execution_steps & quotes
    full_res = runner.invoke(
        app, ["craft", "profit", "--offline-prices", "--sims", "400", "--full", "--json"]
    )
    assert full_res.exit_code == 0, full_res.output
    full_data = json.loads(full_res.stdout)
    assert full_data["_payload_mode"] == "full"
    assert len(full_data["evaluations"][0]["execution_steps"]) >= 1
    assert "base_market_quote" in full_data["evaluations"][0]
    assert "top_overall" in full_data

    # MCP slim default vs full=True
    mcp_slim = mcp_server.poe2_scan_craft_profit(offline_prices=True, sims=300)
    assert mcp_slim["_payload_mode"] == "slim"
    assert len(json.dumps(mcp_slim).encode("utf-8")) < 15_000

    mcp_full = mcp_server.poe2_scan_craft_profit(offline_prices=True, sims=300, full=True)
    assert mcp_full["_payload_mode"] == "full"
    assert "execution_steps" in mcp_full["evaluations"][0]


def test_cli_plan_v2_and_next_v2_strict_offline_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ensure --offline-prices NEVER invokes live network EconomyService
    def _forbid_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Live network economy call attempted under --offline-prices!")

    monkeypatch.setattr(
        "poe2brain.trade.economy.EconomyService.get_bulk_crafting_prices", _forbid_network
    )
    monkeypatch.setattr(
        "poe2brain.trade.economy.EconomyService.get_reference_rates", _forbid_network
    )

    runner = CliRunner()

    # 1. `poe2 craft plan` auto-activates v2 when --flex is passed
    r_plan = runner.invoke(
        app,
        [
            "craft",
            "plan",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--want",
            "T2 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--base-cost",
            "2",
            "--sims",
            "800",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_plan.exit_code == 0, r_plan.output
    p_data = json.loads(r_plan.stdout)
    assert p_data["solver"] == "hypergraph_ssp_v2"
    assert p_data["price_source"] == "fallback_reference_0.5.5"
    assert set(p_data["profiles"].keys()) == {"optimal_ev", "safe_steady", "low_click"}

    # 2. `poe2 craft plan-v2` subcommand works identically with --jackpot
    r_v2 = runner.invoke(
        app,
        [
            "craft",
            "plan-v2",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--want",
            "T2 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--jackpot",
            "T1 Chaos Resistance:150",
            "--base-cost",
            "2",
            "--sims",
            "800",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_v2.exit_code == 0, r_v2.output
    v2_data = json.loads(r_v2.stdout)
    assert v2_data["solver"] == "hypergraph_ssp_v2"
    assert v2_data["price_source"] == "fallback_reference_0.5.5"
    assert v2_data["expected_jackpot_credit_exalted"] > 0
    assert v2_data["expected_cost_exalted"] < p_data["expected_cost_exalted"]

    # 3. `poe2 craft next` with --item-file, --want, --flex, --offline-prices
    ring_file = tmp_path / "half_ring.txt"
    ring_file.write_text(HALF_CRAFTED_RING, encoding="utf-8")
    r_next = runner.invoke(
        app,
        [
            "craft",
            "next",
            "--item-file",
            str(ring_file),
            "--want",
            "T1 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--base-cost",
            "2",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_next.exit_code == 0, r_next.output
    n_data = json.loads(r_next.stdout)
    assert n_data["solver_mode"] == "hypergraph_v2"
    assert n_data["stop_loss_verdict"] == "continue"
    assert n_data["continue_ev_ex"] < n_data["restart_ev_ex"]
    assert n_data["price_source"] == "fallback_reference_0.5.5"

    # 4. All 6 crafting MCP tools are registered cleanly (no duplicate crafting tools added)
    craft_tools = [fn.__name__ for fn in mcp_server._MCP_TOOL_REGISTRY if "craft" in fn.__name__]
    assert craft_tools == [
        "poe2_craft_odds",
        "poe2_craft_plan",
        "poe2_scan_craft_profit",
        "poe2_craft_next",
        "poe2_craft_sweetspot",
        "poe2_craft_omens",
    ]
