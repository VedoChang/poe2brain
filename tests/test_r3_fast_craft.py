# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.crafting.hypergraph import (
    HypergraphSspSolver,
    JackpotSpec,
    _solve_multi_rhs_linear,
    parse_flex_expression,
    parse_jackpot_expression,
    plan_craft_v2,
)
from poe2brain.crafting.next_step import _parse_item_for_crafting, recommend_craft_next
from poe2brain.crafting.planner import CraftingPlanner, PriceBook
from poe2brain.crafting.pool import CraftingState, ModPoolEngine
from poe2brain.models.items import ItemRarity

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

MAGIC_AFFIXED_RING = """Item Class: Rings
Rarity: Magic
Healthy Prismatic Ring of the Volcano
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


@pytest.fixture(scope="module")
def engine() -> ModPoolEngine:
    eng = ModPoolEngine()
    yield eng
    eng.close()


@pytest.fixture(scope="module")
def planner(engine: ModPoolEngine) -> CraftingPlanner:
    return CraftingPlanner(engine)


def test_sparse_linear_solver_matches_dense_multi_rhs() -> None:
    """Sparse-dict elimination (n > 10) must match exact M-matrix solution to <1e-11."""
    n = 18
    rows: list[list[tuple[int, float]]] = []
    rhs1 = [float(i + 1) for i in range(n)]
    rhs2 = [0.25 if i % 3 == 0 else 0.0 for i in range(n)]
    for i in range(n):
        row = [(i, 1.0)]
        if i + 1 < n:
            row.append((i + 1, -0.35))
        if i > 0:
            row.append((i - 1, -0.25))
        if (i + 4) < n:
            row.append((i + 4, -0.15))
        rows.append(row)

    sols = _solve_multi_rhs_linear(n, rows, [rhs1, rhs2])
    assert len(sols) == 2
    # Verify A * x == b for both RHS vectors
    for rhs, x in ((rhs1, sols[0]), (rhs2, sols[1])):
        for i, row in enumerate(rows):
            lhs = sum(val * x[j] for j, val in row)
            assert lhs == pytest.approx(rhs[i], abs=1e-11, rel=1e-11)


def test_lazy_fracture_and_factored_chaos_exact_parity_vs_full_graph(
    engine: ModPoolEngine,
) -> None:
    """Deferred fracture expansion + factored Chaos must match full graph to 0.00% on Howard EVs."""
    base = engine.resolve_base("Prismatic Ring")
    slug = base.poe2db_slug
    ilvl = 82
    pb = PriceBook.build(None, use_fallback_prices=True)
    wants = [engine.resolve_target(slug, "T2 maximum Life", ilvl)]
    req_cnt, alts = parse_flex_expression(
        "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"
    )
    flex_raw = [
        (
            req_cnt,
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            [engine.resolve_target(slug, a, ilvl) for a in alts],
        )
    ]
    jp_q, jp_ex = parse_jackpot_expression("T1 Chaos Resistance:150")
    assert jp_ex is not None
    jps = [JackpotSpec(spec=engine.resolve_target(slug, jp_q, ilvl), resale_ex=jp_ex)]
    init_state = CraftingState(base=base, ilvl=ilvl, rarity=ItemRarity.NORMAL)

    # Full graph solve (allow_fracture=True)
    full_solver = HypergraphSspSolver(
        engine,
        base,
        ilvl,
        want_specs=wants,
        flex_raw_groups=flex_raw,
        jackpots=jps,
        price_book=pb,
        base_cost_ex=2.0,
        can_restart=True,
        use_fallback_prices=True,
        init_state=init_state,
    )
    f_states, _, f_trs, f_nid, _ = full_solver.build_graph(allow_fracture=True)
    full_solver._normal_id_ref = f_nid
    f_base = full_solver._build_proper_initial_policy(len(f_states), f_trs, f_nid)
    f_pol = full_solver._solve_policy_iteration(f_states, f_trs, f_nid, f_base)
    f_met = full_solver.evaluate_policy_exact(f_states, f_trs, f_nid, f_pol)

    # Fast solve_all_profiles (uses lazy fracture + factored Chaos)
    fast_res = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        jackpot_exprs=["T1 Chaos Resistance:150"],
        base_cost_ex=2.0,
        n_sims=3000,
    )
    assert fast_res.state_count < len(f_states)
    opt = fast_res.profiles["optimal_ev"]
    assert opt.expected_cost_ex == pytest.approx(round(f_met.restart_net_ex, 2), abs=1e-6)
    assert opt.gross_expected_cost_ex == pytest.approx(round(f_met.restart_gross_ex, 2), abs=1e-6)
    assert opt.expected_jackpot_credit_ex == pytest.approx(
        round(f_met.restart_credit_ex, 2), abs=1e-6
    )
    assert opt.expected_clicks == pytest.approx(round(f_met.restart_clicks, 2), abs=1e-6)
    assert opt.expected_restarts == pytest.approx(round(f_met.restart_restarts, 2), abs=1e-6)
    assert opt.p50_ex <= opt.p80_ex <= opt.p95_ex


def test_lazy_fracture_auto_expands_when_fracturing_is_beneficial(
    engine: ModPoolEngine,
) -> None:
    """When Fracturing Orb is cheap enough to improve EV, _may_fracture_improve expands S_f."""
    base = engine.resolve_base("Prismatic Ring")
    slug = base.poe2db_slug
    ilvl = 82
    # Override Fracturing Orb to 5 Ex so fracturing becomes strongly optimal
    pb = PriceBook.build({"Fracturing Orb": 5.0}, use_fallback_prices=True)
    wants = [
        engine.resolve_target(slug, "T1 maximum Life", ilvl),
        engine.resolve_target(slug, "T1 Fire Resistance", ilvl),
    ]
    init_state = CraftingState(base=base, ilvl=ilvl, rarity=ItemRarity.NORMAL)

    # Full graph reference
    ref_solver = HypergraphSspSolver(
        engine,
        base,
        ilvl,
        want_specs=wants,
        flex_raw_groups=[],
        jackpots=[],
        price_book=pb,
        base_cost_ex=2.0,
        can_restart=True,
        use_fallback_prices=True,
        init_state=init_state,
    )
    r_states, _, r_trs, r_nid, _ = ref_solver.build_graph(allow_fracture=True)
    ref_solver._normal_id_ref = r_nid
    r_base = ref_solver._build_proper_initial_policy(len(r_states), r_trs, r_nid)
    r_pol = ref_solver._solve_policy_iteration(r_states, r_trs, r_nid, r_base)
    r_met = ref_solver.evaluate_policy_exact(r_states, r_trs, r_nid, r_pol)

    # solve_all_profiles must detect fracturing benefit, expand S_f, and match exact EV
    auto_res = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T1 maximum Life", "T1 Fire Resistance"],
        currency_prices_ex={"Fracturing Orb": 5.0},
        base_cost_ex=2.0,
        n_sims=1000,
    )
    assert auto_res.state_count == len(r_states)
    assert auto_res.expected_cost_exalted == pytest.approx(round(r_met.restart_net_ex, 2), abs=1e-6)


def test_fast_clipboard_parser_rare_and_magic_fallback(
    engine: ModPoolEngine, planner: CraftingPlanner
) -> None:
    """Fast crafting item parser skips EE2 bundle on Rare items and handles Magic affixed items."""
    parsed_rare, st_rare = _parse_item_for_crafting(HALF_CRAFTED_RING, engine)
    assert parsed_rare.rarity == ItemRarity.RARE
    assert st_rare.base.name == "Prismatic Ring"
    assert len(st_rare.mods) == 2

    parsed_magic, st_magic = _parse_item_for_crafting(MAGIC_AFFIXED_RING, engine)
    assert parsed_magic.rarity == ItemRarity.MAGIC
    assert st_magic.base.name == "Prismatic Ring"
    assert len(st_magic.mods) == 2

    rep = recommend_craft_next(
        engine,
        planner,
        item_text=HALF_CRAFTED_RING,
        target_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        jackpot_exprs=["T1 Chaos Resistance:150"],
        use_v2=True,
        base_cost_ex=2.0,
        offline_prices=True,
    )
    assert rep.solver_mode == "hypergraph_v2"
    assert rep.stop_loss_verdict == "continue"
    assert rep.price_source == "fallback_reference_0.5.5"
    assert rep.continue_ev_ex is not None and rep.restart_ev_ex is not None
    assert rep.continue_ev_ex < rep.restart_ev_ex


def test_craft_cmds_lazy_imports_exclude_mcp_server_and_rich_table() -> None:
    """Importing craft_cmds must not eagerly import mcp_server, rich.table, or httpx."""
    probe = (
        "import json, sys, poe2brain.cli.craft_cmds; "
        "heavy = ['poe2brain.mcp_server', 'poe2brain.mcp.common', 'rich.table', 'httpx']; "
        "print(json.dumps([m for m in heavy if m in sys.modules]))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(proc.stdout) == []


def test_cli_craft_commands_offline_isolation_without_mcp_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All core craft CLI subcommands succeed offline without calling EconomyService."""

    def _forbid_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Live network economy call attempted under --offline-prices!")

    monkeypatch.setattr(
        "poe2brain.trade.economy.EconomyService.get_bulk_crafting_prices", _forbid_network
    )
    monkeypatch.setattr(
        "poe2brain.trade.economy.EconomyService.get_reference_rates", _forbid_network
    )

    runner = CliRunner()

    r_odds = runner.invoke(
        app,
        [
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T2 maximum Life",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_odds.exit_code == 0, r_odds.output
    odds_data = json.loads(r_odds.stdout)
    assert odds_data["price_source"] == "fallback_reference_0.5.5"
    assert odds_data["hit_probability"] > 0

    r_sweet = runner.invoke(
        app,
        [
            "craft",
            "sweetspot",
            "--base",
            "Prismatic Ring",
            "--target",
            "T2 maximum Life",
            "--json",
        ],
    )
    assert r_sweet.exit_code == 0, r_sweet.output
    sweet_data = json.loads(r_sweet.stdout)
    assert sweet_data["optimal_ilvl"] >= 1

    ring_file = tmp_path / "half_ring.txt"
    ring_file.write_text(HALF_CRAFTED_RING, encoding="utf-8")
    r_next = runner.invoke(
        app,
        [
            "craft",
            "next",
            "--file",
            str(ring_file),
            "--want",
            "T2 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--jackpot",
            "T1 Chaos Resistance:150",
            "--base-cost",
            "2",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_next.exit_code == 0, r_next.output
    next_data = json.loads(r_next.stdout)
    assert next_data["price_source"] == "fallback_reference_0.5.5"
    assert next_data["stop_loss_verdict"] == "continue"
