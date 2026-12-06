# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Track 3 (pob-solvers-ux): P1-3 compare --attribute, P1-4 steiner & dynamic WS cap,
P1-5 30-step undo/redo, what-if --level, NO-OP guard, spirit/fix-gaps --apply, P2-3 affix ablate.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.knowledge.tree import PassiveTree
from poe2brain.pob.ablate import _extract_ablatable_affixes
from poe2brain.pob.bridge import MAX_UNDO_HISTORY, Pob2Bridge, SlotHistoryStore
from poe2brain.pob.daemon import Pob2SocketDaemon
from poe2brain.pob.service import BuildService
from poe2brain.pob.tree_ops import (
    _resolve_max_weapon_set_points,
    _solve_steiner_subgraph,
    analyze_weapon_set_tree,
    run_tree_tool,
    solve_steiner_tree,
)
from poe2brain.pob.what_if import (
    WhatIfSimulationReport,
    _build_domain_swapped_xml,
    attribute_compare_slots,
)

BENCH_DIR = Path(os.environ.get("POE2_BENCH_INPUTS_DIR", ""))
BUILD_A_XML = BENCH_DIR / "builds" / "build_a_amazon_ice_shot.xml"
BUILD_C_XML = BENCH_DIR / "builds" / "build_c_flawed_witchhunter.xml"
BUILD_D_XML = BENCH_DIR / "builds" / "build_d_oracle_resist_gap.xml"
BUILD_E_XML = BENCH_DIR / "builds" / "build_e_oracle_baseline.xml"
ITEM_ZH_BOW = BENCH_DIR / "items" / "item_zh_bow_0_5_5.txt"


def _has_bench_inputs() -> bool:
    return bool(os.environ.get("POE2_BENCH_INPUTS_DIR")) and all(
        p.is_file() for p in (BUILD_A_XML, BUILD_C_XML, BUILD_D_XML, BUILD_E_XML)
    )


# ---------------------------------------------------------------------------
# Pure unit tests (fast, zero Lua startup)
# ---------------------------------------------------------------------------


def test_slot_history_store_30_step_cap_undo_redo_and_branch_clear() -> None:
    store = SlotHistoryStore(max_depth=MAX_UNDO_HISTORY)
    assert MAX_UNDO_HISTORY == 30

    for i in range(35):
        u_depth, r_depth = store.push("slot_x", f"<Build rev='{i}'/>")
        assert r_depth == 0
        assert u_depth == min(i + 1, 30)

    assert store.status("slot_x") == {"undoDepth": 30, "redoDepth": 0, "maxDepth": 30}

    cur = "<Build rev='35'/>"
    popped_seq: list[str] = []
    for _ in range(30):
        res = store.pop_undo("slot_x", cur)
        assert res is not None
        cur, _, _ = res
        popped_seq.append(cur)

    # Oldest 5 (0..4) were evicted; remaining 30 pop in LIFO order 34..5.
    assert popped_seq[0] == "<Build rev='34'/>"
    assert popped_seq[-1] == "<Build rev='5'/>"
    assert store.pop_undo("slot_x", cur) is None
    assert store.status("slot_x") == {"undoDepth": 0, "redoDepth": 30, "maxDepth": 30}

    # Redo 3 steps then push a new mutation -> redo stack clears.
    for _ in range(3):
        res = store.pop_redo("slot_x", cur)
        assert res is not None
        cur, _, _ = res
    assert cur == "<Build rev='8'/>"
    assert store.status("slot_x")["redoDepth"] == 27

    u_depth, r_depth = store.push("slot_x", cur)
    assert u_depth == 4
    assert r_depth == 0


def test_steiner_subgraph_shared_travel_savings_and_pruning() -> None:
    # Build a small undirected graph:
    #   alloc={1} -- 2 -- 3 -- 4 (target A)
    #                     \-- 5 (target B)
    #   plus an alternate longer path 1 -- 10 -- 11 -- 4 and 1 -- 20 -- 21 -- 5.
    # Naive distances: dist(1,4)=3, dist(1,5)=3 => naive sum = 6.
    # Optimal Steiner tree: {2, 3, 4, 5} => 4 points (saves 2 shared travel points!).
    adj = {
        1: frozenset({2, 10, 20}),
        2: frozenset({1, 3}),
        3: frozenset({2, 4, 5}),
        4: frozenset({3, 11}),
        5: frozenset({3, 21}),
        10: frozenset({1, 11}),
        11: frozenset({10, 4}),
        20: frozenset({1, 21}),
        21: frozenset({20, 5}),
    }
    allowed = set(adj.keys())
    alloc = {1}
    dist_root = {1: 0, 2: 1, 10: 1, 20: 1, 3: 2, 11: 2, 21: 2, 4: 3, 5: 3}
    parent_root = {1: None, 2: 1, 10: 1, 20: 1, 3: 2, 11: 10, 21: 20, 4: 3, 5: 3}

    added = _solve_steiner_subgraph(alloc, [4, 5], allowed, adj, dist_root, parent_root)
    assert added == {2, 3, 4, 5}


def test_solve_steiner_tree_with_mock_service_and_synthetic_tree() -> None:
    raw_tree: dict[str, Any] = {
        "classes": [{"name": "Ranger", "integerId": 2, "ascendancies": []}],
        "nodes": {
            "1": {"skill": 1, "name": "Ranger", "classesStart": ["Ranger"], "out": ["2"]},
            "2": {"skill": 2, "name": "Travel A", "stats": ["+5 to Dexterity"], "out": ["3"]},
            "3": {"skill": 3, "name": "Junction", "stats": ["+5 to Dexterity"], "out": ["4", "5"]},
            "4": {
                "skill": 4,
                "name": "Alpha Notable",
                "isNotable": True,
                "stats": ["20% increased Damage"],
                "out": [],
            },
            "5": {
                "skill": 5,
                "name": "Beta Notable",
                "isNotable": True,
                "stats": ["15% increased Attack Speed"],
                "out": [],
            },
        },
    }
    tree = PassiveTree.from_raw_dict(raw_tree, tree_version="0_5")

    class _FakeBridge:
        def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            assert method == "get_build_summary"
            return {
                "character": {"level": 80, "className": "Ranger"},
                "stats": {"EffectiveDPS": 10000.0, "TotalEHP": 5000.0},
                "tree": {"allocatedNodeIds": [1]},
                "skills": {},
            }

    class _FakeService:
        bridge = _FakeBridge()

        def diff_passive_nodes(
            self, *, add_node_ids: list[int], slot: str = "main"
        ) -> dict[str, Any]:
            assert set(add_node_ids) == {2, 3, 4, 5}
            return {
                "before": {"EffectiveDPS": 10000.0, "TotalEHP": 5000.0},
                "after": {"EffectiveDPS": 12500.0, "TotalEHP": 5500.0},
                "delta": {"EffectiveDPS": 2500.0, "TotalEHP": 500.0},
                "pctChange": {"EffectiveDPS": 25.0, "TotalEHP": 10.0},
            }

    import poe2brain.pob.tree_ops as tree_ops

    orig_loader = tree_ops.load_passive_tree_graph
    tree_ops.load_passive_tree_graph = lambda _p=None: tree  # type: ignore[assignment]
    try:
        rep = solve_steiner_tree(_FakeService(), "Alpha Notable, Beta Notable", slot="main")  # type: ignore[arg-type]
    finally:
        tree_ops.load_passive_tree_graph = orig_loader  # type: ignore[assignment]

    assert rep.feasible is True
    assert rep.total_points_needed == 4
    assert rep.naive_sum_points == 6
    assert rep.shared_travel_points_saved == 2
    assert rep.added_node_ids == [2, 3, 4, 5]
    assert rep.dps_pct == 25.0
    assert rep.ehp_pct == 10.0


def test_dynamic_weapon_set_cap_fallback_parses_witchhunter_weapon_master() -> None:
    class _MockBridge:
        def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            raise RuntimeError("not implemented in mock")

    class _MockService:
        bridge = _MockBridge()

    summary = {
        "stats": {},
        "tree": {
            "ascendancyNodes": [
                {
                    "id": 8272,
                    "name": "Weapon Master",
                    "stats": ["100 Passive Skill Points become Weapon Set Skill Points"],
                }
            ]
        },
    }
    cap = _resolve_max_weapon_set_points(_MockService(), "main", summary, None)  # type: ignore[arg-type]
    assert cap == 124


def test_extract_ablatable_affixes_handles_implicits_runes_explicits_and_footer() -> None:
    raw = "\n".join(
        [
            "Rarity: RARE",
            "Sol Claw",
            "Vaal Wraps",
            "Quality: 20",
            "Implicits: 2",
            "{enchant}{rune}8% increased Attack Speed",
            "{enchant}Allocates Something",
            "38% increased Projectile Damage",
            "+2 to Level of all Projectile Skills",
            "+37% to Fire Resistance",
            "Corrupted",
        ]
    )
    affixes = _extract_ablatable_affixes(raw)
    assert len(affixes) == 5
    groups = [g for _, g, _, _ in affixes]
    assert groups == ["rune", "enchant", "explicit", "explicit", "explicit"]

    # Removing an implicit/rune line MUST decrement `Implicits: 2` -> `Implicits: 1`.
    first_variant = affixes[0][3]
    assert "Implicits: 1" in first_variant
    assert "8% increased Attack Speed" not in first_variant
    assert "Allocates Something" in first_variant

    # Removing an explicit line keeps `Implicits: 2` intact and preserves Corrupted footer.
    exp_variant = affixes[2][3]
    assert "Implicits: 2" in exp_variant
    assert "38% increased Projectile Damage" not in exp_variant
    assert exp_variant.endswith("Corrupted")


def test_compare_domain_xml_swaps_preserve_isolation() -> None:
    xml_a = (
        "<PathOfBuilding>"
        "<Build level='90' className='Druid' ascendClassName='Oracle' mainSocketGroup='1'/>"
        "<Items><Item id='1'>Rarity: RARE\nA Ring\nGold Ring\nImplicits: 0\n"
        "+10 to Life</Item></Items>"
        "<Tree><Spec nodes='1,2'><Sockets><Socket nodeId='2' itemId='1'/></Sockets></Spec></Tree>"
        "<Skills activeSkillSet='1'><SkillSet id='1'><Skill enabled='true'>"
        "<Gem nameSpec='Lightning Bolt' skillId='LightningBoltPlayer' level='20' enabled='true'/>"
        "<Gem nameSpec='Concentrated Area' skillId='SupportConcentratedAreaPlayer' "
        "level='1' enabled='true'/>"
        "</Skill></SkillSet></Skills>"
        "<Config><ConfigSet id='1'>"
        "<Input name='enemyIsBoss' string='Pinnacle'/>"
        "</ConfigSet></Config>"
        "</PathOfBuilding>"
    )
    xml_b = (
        "<PathOfBuilding>"
        "<Build level='95' className='Druid' ascendClassName='Oracle' mainSocketGroup='1'/>"
        "<Items><Item id='1'>Rarity: RARE\nB Ring\nGold Ring\nImplicits: 0\n"
        "+90 to Life</Item></Items>"
        "<Tree><Spec nodes='1,2,3'>"
        "<Sockets><Socket nodeId='2' itemId='1'/></Sockets></Spec></Tree>"
        "<Skills activeSkillSet='1'><SkillSet id='1'><Skill enabled='true'>"
        "<Gem nameSpec='Lightning Bolt' skillId='LightningBoltPlayer' level='20' enabled='true'/>"
        "<Gem nameSpec='Cooldown Recovery II' skillId='SupportCooldownRecoveryPlayerTwo' "
        "level='1' enabled='true'/>"
        "</Skill></SkillSet></Skills>"
        "<Config><ConfigSet id='1'><Input name='enemyIsBoss' string='None'/></ConfigSet></Config>"
        "</PathOfBuilding>"
    )
    insp = {
        "skills": {
            "mainSocketGroup": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "gems": [
                        {"name": "Lightning Bolt", "isSupport": False},
                        {"name": "Concentrated Area", "isSupport": True},
                        {"name": "Cooldown Recovery II", "isSupport": True},
                    ],
                }
            ],
        }
    }
    sw_items, ch_items, _ = _build_domain_swapped_xml("items", xml_a, xml_b, insp, insp)
    assert ch_items and "B Ring" in sw_items and "Concentrated Area" in sw_items

    sw_tree, ch_tree, _ = _build_domain_swapped_xml("passive_tree", xml_a, xml_b, insp, insp)
    assert ch_tree and "nodes=\"1,2,3\"" in sw_tree and "A Ring" in sw_tree

    sw_main, ch_main, _ = _build_domain_swapped_xml("main_skill", xml_a, xml_b, insp, insp)
    assert ch_main is False

    sw_sup, ch_sup, _ = _build_domain_swapped_xml("support_gems", xml_a, xml_b, insp, insp)
    assert ch_sup and "Cooldown Recovery II" in sw_sup and "Concentrated Area" not in sw_sup

    sw_cfg, ch_cfg, _ = _build_domain_swapped_xml("config", xml_a, xml_b, insp, insp)
    assert ch_cfg and 'string="None"' in sw_cfg


def test_cli_help_exposes_all_new_flags_and_commands() -> None:
    runner = CliRunner()
    checks = [
        (["pob", "compare", "--help"], "--attribute"),
        (["pob", "tree", "--help"], "--targets"),
        (["pob", "what-if", "--help"], "--level"),
        (["pob", "spirit", "--help"], "--apply"),
        (["pob", "fix-gaps", "--help"], "--apply"),
        (["pob", "ablate", "--help"], "--equip-slot"),
        (["pob", "audit", "--help"], "--overcap"),
        (["pob", "undo", "--help"], "--slot"),
        (["pob", "redo", "--help"], "--slot"),
    ]
    for argv, expected in checks:
        res = runner.invoke(app, argv)
        assert res.exit_code == 0, f"{argv} failed: {res.output}"
        assert expected in res.output, f"Expected {expected!r} in `poe2 {' '.join(argv)}`"


# ---------------------------------------------------------------------------
# Live PoB2 engine integration tests (Builds A, C, D, E)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def live_service() -> BuildService:
    bridge = Pob2Bridge(use_daemon=False)
    svc = BuildService(bridge=bridge, owns_bridge=True)
    yield svc
    svc.close()


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_live_compare_5dim_attribution_build_d_vs_e(live_service: BuildService) -> None:
    stats_d_before = live_service.load_build(BUILD_D_XML, slot="cmp_d")
    stats_e_before = live_service.load_build(BUILD_E_XML, slot="cmp_e")

    attr = attribute_compare_slots(live_service, "cmp_d", "cmp_e", dewater=False)
    assert len(attr.domains) == 5
    assert {d.domain for d in attr.domains} == {
        "items",
        "passive_tree",
        "main_skill",
        "support_gems",
        "config",
    }
    assert attr.top_bottleneck == "items"
    by_dom = {d.domain: d for d in attr.domains}
    assert by_dom["items"].dps_pct > 50.0
    assert by_dom["items"].rank == 1

    # Zero CoW drift on either compared slot!
    assert live_service.get_stats("cmp_d").effective_dps == pytest.approx(
        stats_d_before.effective_dps, rel=1e-6
    )
    assert live_service.get_stats("cmp_e").effective_dps == pytest.approx(
        stats_e_before.effective_dps, rel=1e-6
    )
    live_service.delete_slot("cmp_d")
    live_service.delete_slot("cmp_e")


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_live_steiner_and_dynamic_ws_cap_on_build_c(live_service: BuildService) -> None:
    live_service.load_build(BUILD_C_XML, slot="ws_c")
    ws_rep = analyze_weapon_set_tree(live_service, slot="ws_c")
    assert ws_rep.ascendancy_name == "Witchhunter"
    assert ws_rep.max_weapon_set_points == 124
    assert ws_rep.ws1_points_used >= 26
    assert ws_rep.ws2_points_used >= 26
    assert ws_rep.unused_weapon_set_capacity == ws_rep.max_weapon_set_points - max(
        ws_rep.ws1_points_used, ws_rep.ws2_points_used
    )
    live_service.delete_slot("ws_c")

    # Live Steiner tree on Build A connecting two real notables
    base_a = live_service.load_build(BUILD_A_XML, slot="st_a")
    steiner = run_tree_tool(
        live_service,
        mode="steiner",
        slot="st_a",
        targets="Stand and Deliver,Tenfold Attacks",
    )
    assert steiner.feasible is True
    assert steiner.total_points_needed > 0
    assert steiner.total_points_needed <= steiner.naive_sum_points
    assert len(steiner.added_node_ids) == steiner.total_points_needed
    assert any(step.is_target for step in steiner.added_nodes)
    assert steiner.dps_delta != 0.0
    # Zero CoW drift
    assert live_service.get_stats("st_a").effective_dps == pytest.approx(
        base_a.effective_dps, rel=1e-6
    )
    live_service.delete_slot("st_a")


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_live_what_if_level_noop_guard_and_undo_redo_30_step(live_service: BuildService) -> None:
    base = live_service.load_build(BUILD_A_XML, slot="wi_a")
    assert base.level == 97

    # 1. Preview --level 100 produces clean level-up delta & 0% CoW drift
    preview = live_service.what_if(slot="wi_a", level=100, apply=False)
    assert isinstance(preview, WhatIfSimulationReport)
    assert preview.no_op is False
    assert preview.applied is False
    assert preview.level_before == 97
    assert preview.level_after == 100
    assert preview.after_stats.life > base.life
    assert live_service.get_stats("wi_a").level == 97
    assert live_service.get_stats("wi_a").effective_dps == pytest.approx(
        base.effective_dps, rel=1e-6
    )

    # 2. NO-OP guard on unchanged level & unknown config key
    noop_lvl = live_service.what_if(slot="wi_a", level=97, apply=True)
    assert noop_lvl.no_op is True
    assert noop_lvl.applied is False
    assert any("NO-OP" in w for w in noop_lvl.warnings)

    noop_cfg = live_service.what_if(
        slot="wi_a", set_config={"totallyFakeNonExistentFlag": True}, apply=True
    )
    assert noop_cfg.no_op is True
    assert noop_cfg.applied is False
    assert any("NO-OP" in w for w in noop_cfg.warnings)

    # 3. Apply --level 100, then undo back to 97, then redo back to 100
    applied = live_service.what_if(slot="wi_a", level=100, apply=True)
    assert applied.applied is True
    assert applied.no_op is False
    assert live_service.get_stats("wi_a").level == 100

    undone = live_service._undo_with_history("wi_a")
    assert undone["stats"].level == 97
    assert undone["stats"].effective_dps == pytest.approx(base.effective_dps, rel=1e-6)
    assert undone["redo_depth"] == 1

    redone = live_service._redo_with_history("wi_a")
    assert redone["stats"].level == 100
    assert redone["undo_depth"] == 1

    # 4. Chinese item text works in what-if --equip
    if ITEM_ZH_BOW.is_file():
        zh_text = ITEM_ZH_BOW.read_text(encoding="utf-8")
        zh_wi = live_service.what_if(slot="wi_a", equip_items={"Weapon 1": zh_text}, apply=False)
        assert zh_wi.no_op is False
        assert zh_wi.effective_dps_delta != 0.0

    live_service.delete_slot("wi_a")


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_live_spirit_apply_and_undo_on_build_a(live_service: BuildService) -> None:
    base = live_service.load_build(BUILD_A_XML, slot="sp_a")
    assert base.spirit_unreserved < 0

    rep = live_service.optimize_spirit(slot="sp_a", apply=True)
    assert rep.applied is True
    assert rep.applied_changes
    assert rep.pob_verified_unreserved_after is not None
    assert rep.pob_verified_unreserved_after >= 0
    assert live_service.get_stats("sp_a").spirit_unreserved >= 0

    undone = live_service._undo_with_history("sp_a")
    assert undone["stats"].spirit_unreserved == base.spirit_unreserved
    live_service.delete_slot("sp_a")


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_live_affix_ablation_on_build_a(live_service: BuildService) -> None:
    base = live_service.load_build(BUILD_A_XML, slot="ab_a")
    rep = live_service.ablate_build(
        slot="ab_a",
        kind="affix",
        equip_slot="Gloves",
        top_k=12,
        max_candidates_per_kind=12,
    )
    assert rep.kind == "affix"
    assert rep.equip_slot == "Gloves"
    assert rep.complete is True
    assert rep.evaluated_candidates >= 5
    assert all(e.kind == "affix" for e in rep.entries)
    assert any(e.dps_delta_pct < -1.0 for e in rep.entries)
    # Zero CoW drift
    assert live_service.get_stats("ab_a").effective_dps == pytest.approx(
        base.effective_dps, rel=1e-6
    )
    live_service.delete_slot("ab_a")


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_daemon_socket_30_step_undo_redo_across_connections() -> None:
    with Pob2SocketDaemon(lazy=True) as daemon:
        with Pob2Bridge(socket_path=daemon.socket_path, use_daemon=True) as bridge:
            svc = BuildService(bridge=bridge)
            svc.load_build(BUILD_A_XML, slot="d_slot")
            for target_lvl in (98, 99, 100, 96, 95, 94):
                svc.what_if(slot="d_slot", level=target_lvl, apply=True)
            status = svc._history_status("d_slot")
            assert status["undoDepth"] == 6
            assert status["maxDepth"] == 30

        # New client connection to the same warm daemon preserves full 6-step stack (>5 Lua cap!)
        with Pob2Bridge(socket_path=daemon.socket_path, use_daemon=True) as bridge2:
            svc2 = BuildService(bridge=bridge2)
            assert svc2.get_stats("d_slot").level == 94
            levels: list[int] = []
            for _ in range(6):
                levels.append(svc2._undo_with_history("d_slot")["stats"].level)
            assert levels == [95, 96, 100, 99, 98, 97]
            assert svc2._redo_with_history("d_slot")["stats"].level == 98
