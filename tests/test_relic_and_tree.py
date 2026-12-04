# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from poe2brain.knowledge.relic import (
    ALL_RELIC_SLUGS,
    POE2_HONOUR_RESISTANCE_CAP,
    POE2_ZAROKH_DOUBLE_UNIQUE_QUANT_BREAKPOINT,
    RelicInspectReport,
    RelicPackReport,
    RelicPlanReport,
    get_relic_catalog,
    inspect_relic,
    list_relic_bases,
    pack_relics,
    plan_relics,
    resolve_relic_goal,
    resolve_relic_slug,
    run_relic_tool,
    split_multi_item_clipboard,
)
from poe2brain.pob.service import BuildService
from poe2brain.pob.tree_ops import (
    MAX_WEAPON_SET_POINTS,
    PassivePruneReport,
    PassiveWheelReport,
    WeaponSetTreeReport,
    analyze_weapon_set_tree,
    load_passive_tree_graph,
    prune_passive_nodes,
    rank_passive_wheels,
    run_tree_tool,
)
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

EXPECTED_RELIC_DIMS: dict[str, tuple[int, int, str]] = {
    "Urn_Relic": (1, 2, "small"),
    "Seal_Relic": (2, 1, "small"),
    "Amphora_Relic": (1, 3, "medium"),
    "Tapestry_Relic": (3, 1, "medium"),
    "Vase_Relic": (1, 4, "large"),
    "Coffer_Relic": (2, 2, "large"),
    "Incense_Relic": (4, 1, "large"),
}

MULTI_RELIC_CLIPBOARD = """Item Class: Relics
Rarity: Magic
Plentiful Tapestry Relic of Merit
--------
Item Level: 80
--------
The Merchant has 1 additional Choices
+38(36-40)% to Honour Resistance
--------
Place this item on the Relic Altar at the start of the Trial of the Sekhemas.

Item Class: Relics
Rarity: Magic
Venerable Tapestry Relic of Merit
--------
Item Level: 79
--------
40% increased maximum Honour
+39% to Honour Resistance
--------
Place this item on the Relic Altar at the start of the Trial of the Sekhemas.

Rarity: Magic
Hasted Urn Relic of Investigation
--------
Item Level: 81
--------
9% increased Movement Speed
19% increased quantity of Relics dropped by Monsters

Rarity: Magic
Hasted Seal Relic of Investigation
--------
Item Level: 81
--------
8% increased Movement Speed
18% increased quantity of Relics dropped by Monsters
"""


def _assert_valid_2d_placement(report: RelicPackReport) -> None:
    blocked = set(report.blocked_cells)
    occupied: set[tuple[int, int]] = set()
    for placed in report.placed:
        assert placed.x >= 0 and placed.y >= 0
        assert placed.x + placed.width <= report.cols
        assert placed.y + placed.height <= report.rows
        expected_cells = [
            (placed.x + dx, placed.y + dy)
            for dy in range(placed.height)
            for dx in range(placed.width)
        ]
        assert placed.cells == expected_cells
        for cell in placed.cells:
            assert cell not in blocked, f"Relic {placed.name} overlaps blocked cell {cell}"
            assert cell not in occupied, f"Overlapping placement at cell {cell}"
            occupied.add(cell)

    assert report.cells_used == len(occupied)
    assert report.cells_used + report.cells_free + len(blocked) == report.total_cells
    assert len(report.grid_preview) == report.rows
    for y, row_str in enumerate(report.grid_preview):
        tokens = row_str.split()
        assert len(tokens) == report.cols
        for x, tok in enumerate(tokens):
            if (x, y) in blocked:
                assert tok == "#"
            elif (x, y) in occupied:
                assert tok not in (".", "#")
            else:
                assert tok == "."


# ---------------------------------------------------------------------------
# Sekhema Relic SQLite, Inspector, 2D Placer & Planner Tests
# ---------------------------------------------------------------------------


def test_all_7_relic_shapes_and_sqlite_mod_pools() -> None:
    bases = list_relic_bases()
    assert len(bases) == 7
    assert tuple(b.base_group_slug for b in bases) == ALL_RELIC_SLUGS

    for b in bases:
        exp_w, exp_h, exp_size = EXPECTED_RELIC_DIMS[b.base_group_slug]
        assert (b.width, b.height) == (exp_w, exp_h)
        assert b.size_class == exp_size
        assert b.cell_area == exp_w * exp_h
        assert b.can_rotate is False
        assert f"RelicBase{exp_w}x{exp_h}.dds" in b.dds_file

        rep = inspect_relic(b.base_group_slug)
        assert rep.width == exp_w and rep.height == exp_h
        assert rep.prefix_family_count > 0
        assert rep.suffix_family_count > 0
        assert rep.excluded_corrupted_mod_count > 0
        assert sum(f.any_tier_probability_pct for f in rep.prefixes) == pytest.approx(
            100.0, abs=0.1
        )
        assert sum(f.any_tier_probability_pct for f in rep.suffixes) == pytest.approx(
            100.0, abs=0.1
        )

    # Verify verified SQLite mod-pool exclusivity across Small / Medium / Large
    urn = inspect_relic("Urn Relic")
    tapestry = inspect_relic("Tapestry Relic")
    coffer = inspect_relic("Coffer Relic")
    assert "SanctumMovementSpeed" in {f.mod_type for f in urn.prefixes}
    assert "SanctumRelicQuantity" in {f.mod_type for f in urn.suffixes}
    assert "SanctumMerchantExtraOptions" in {f.mod_type for f in tapestry.prefixes}
    assert "SanctumBossIncreasedDamageTaken" in {f.mod_type for f in tapestry.prefixes}
    assert "SanctumMaximumHonourResistance" in {f.mod_type for f in coffer.suffixes}
    assert "SanctumAvoidAfflictionChance" in {f.mod_type for f in coffer.suffixes}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("urn", "Urn_Relic"),
        ("古瓮圣物", "Urn_Relic"),
        ("1x2", "Urn_Relic"),
        ("seal", "Seal_Relic"),
        ("草纸圣物", "Seal_Relic"),
        ("2x1", "Seal_Relic"),
        ("amphora", "Amphora_Relic"),
        ("陶罐圣物", "Amphora_Relic"),
        ("1x3", "Amphora_Relic"),
        ("tapestry", "Tapestry_Relic"),
        ("圣经圣物", "Tapestry_Relic"),
        ("3x1", "Tapestry_Relic"),
        ("vase", "Vase_Relic"),
        ("器皿圣物", "Vase_Relic"),
        ("1x4", "Vase_Relic"),
        ("coffer", "Coffer_Relic"),
        ("宝箱圣物", "Coffer_Relic"),
        ("2x2", "Coffer_Relic"),
        ("incense", "Incense_Relic"),
        ("香炉圣物", "Incense_Relic"),
        ("4x1", "Incense_Relic"),
        ("Plentiful Tapestry Relic of Merit", "Tapestry_Relic"),
    ],
)
def test_relic_en_zh_alias_resolution(query: str, expected: str) -> None:
    assert resolve_relic_slug(query) == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("honour_cap", "honour_cap"),
        ("荣誉抗性", "honour_cap"),
        ("四升华", "honour_cap"),
        ("刷圣物", "quant_farm"),
        ("速刷", "speed_run"),
        ("打boss", "boss_carry"),
        ("balanced", "balanced"),
    ],
)
def test_relic_goal_zh_and_en_aliases(query: str, expected: str) -> None:
    assert resolve_relic_goal(query) == expected


def test_pack_relics_enforces_non_rotation_and_blocked_cells() -> None:
    # Starter altar is 4 cols x 3 rows: Vase (1x4) CANNOT fit without rotation; Incense (4x1) CAN!
    rep = pack_relics(
        candidates=[
            {"name": "Tall Vase", "base": "Vase Relic", "monster_damage_pct": 30},
            {"name": "Wide Incense", "base": "Incense Relic", "monster_damage_pct": 25},
        ],
        goal="boss_carry",
        altar="starter",
    )
    _assert_valid_2d_placement(rep)
    assert rep.cols == 4 and rep.rows == 3
    assert [p.relic_base for p in rep.placed] == ["Incense Relic"]
    assert [u.relic_base for u in rep.unplaced] == ["Vase Relic"]
    assert "non-rotatable" in rep.unplaced[0].reason.lower()

    # Blocked cell in middle of row 0 forces 4x1 Incense onto row 1 or 2
    rep_blocked = pack_relics(
        candidates=[
            {"name": "Wide Incense", "base": "Incense Relic", "monster_damage_pct": 25},
            {"name": "Small Seal", "base": "Seal Relic", "movement_speed_pct": 10},
        ],
        goal="speed_run",
        altar="starter",
        blocked_cells=[(1, 0), (2, 0)],
    )
    _assert_valid_2d_placement(rep_blocked)
    inc = next(p for p in rep_blocked.placed if p.relic_base == "Incense Relic")
    assert inc.y in (1, 2)


def test_pack_relics_honour_res_cap_stops_stacking_redundant_honour_res() -> None:
    # 4 pure Honour Resistance Tapestries (+38% each): 2 reach 76% -> capped at 75%.
    # 3rd and 4th provide 0 marginal value and must NOT waste cells!
    pure_hr_cands = [
        {"name": f"HR Tapestry #{i}", "base": "Tapestry Relic", "honour_resistance": 38}
        for i in range(1, 5)
    ]
    rep = pack_relics(candidates=pure_hr_cands, goal="honour_cap", altar="full")
    _assert_valid_2d_placement(rep)
    assert len(rep.placed) == 2
    assert len(rep.unplaced) == 2
    assert rep.totals.honour_resistance_raw == 76.0
    assert rep.totals.honour_resistance_capped == POE2_HONOUR_RESISTANCE_CAP
    assert rep.totals.honour_resistance_wasted == 1.0
    assert all("75% cap" in u.reason for u in rep.unplaced)

    # With competing Quant/MS Urns, solver caps HR at 75% with 2 Tapestries and packs Quant Urns
    # instead of a 3rd redundant HR Tapestry.
    mixed_cands = [
        *pure_hr_cands,
        *[
            {
                "name": f"Quant Urn #{i}",
                "base": "Urn Relic",
                "relic_quantity_pct": 19,
                "movement_speed_pct": 9,
            }
            for i in range(1, 10)
        ],
    ]
    rep_mixed = pack_relics(candidates=mixed_cands, goal="quant_farm", altar="full")
    _assert_valid_2d_placement(rep_mixed)
    placed_hr_tapestries = [p for p in rep_mixed.placed if p.relic_base == "Tapestry Relic"]
    placed_urns = [p for p in rep_mixed.placed if p.relic_base == "Urn Relic"]
    assert len(placed_hr_tapestries) == 2
    assert len(placed_urns) == 9
    assert rep_mixed.cells_used == 24
    assert rep_mixed.totals.honour_resistance_capped == 75.0
    assert rep_mixed.totals.relic_quantity_pct == 171.0

    # Large Coffer with +5% Max Honour Resistance raises effective cap to 80%
    cap_raise = pack_relics(
        candidates=[
            {"name": "HR Tapestry 1", "base": "Tapestry Relic", "honour_resistance": 40},
            {"name": "HR Tapestry 2", "base": "Tapestry Relic", "honour_resistance": 40},
            {"name": "Max HR Coffer", "base": "Coffer Relic", "max_honour_res_bonus": 5},
        ],
        goal="honour_cap",
        altar="full",
    )
    _assert_valid_2d_placement(cap_raise)
    assert cap_raise.totals.effective_honour_res_cap == 80.0
    assert cap_raise.totals.honour_resistance_capped == 80.0


def test_pack_relics_multi_item_clipboard_dump() -> None:
    chunks = split_multi_item_clipboard(MULTI_RELIC_CLIPBOARD)
    assert len(chunks) == 4

    rep = pack_relics(item_text=MULTI_RELIC_CLIPBOARD, goal="balanced", altar="full")
    _assert_valid_2d_placement(rep)
    assert len(rep.placed) == 4
    assert rep.cells_used == 3 + 3 + 2 + 2
    assert rep.totals.honour_resistance_raw == 77.0
    assert rep.totals.honour_resistance_capped == 75.0
    assert rep.totals.max_honour_pct == 40.0
    assert rep.totals.merchant_choices == 1
    assert rep.totals.movement_speed_pct == 17.0
    assert rep.totals.relic_quantity_pct == 37.0


@pytest.mark.parametrize(
    "goal", ["honour_cap", "quant_farm", "boss_carry", "speed_run", "balanced"]
)
def test_plan_relics_goals_pack_and_compile_verified_stash_regex(goal: str) -> None:
    rep = plan_relics(goal, altar="full")
    _assert_valid_2d_placement(rep.packed_altar)
    assert rep.packed_altar.exact_optimal is True
    assert rep.packed_altar.cells_used == 24
    assert rep.packed_altar.totals.honour_resistance_capped == 75.0
    assert rep.shape_odds
    for odds in rep.shape_odds:
        assert 0.0 < odds.prefix_any_tier_probability_pct <= 100.0
        assert 0.0 < odds.suffix_any_tier_probability_pct <= 100.0
        assert 0.0 < odds.combined_1p1s_any_tier_pct <= 100.0

    # Verify stash regex strictly fits <=50 chars with 0 false negatives
    rx = rep.stash_regex
    assert rx.within_client_limit is True
    assert rx.char_length <= 50
    assert rx.false_negatives == 0
    inner = rx.regex.strip('"')
    compiled = re.compile(inner, re.I)

    # Ensure regex matches actual SQLite-rendered mods on the planned loadout
    catalog = get_relic_catalog()
    matched_any_planned = 0
    for p in rep.packed_altar.placed:
        for mod_line in p.mods:
            if compiled.search(mod_line):
                matched_any_planned += 1
    assert matched_any_planned >= len(rep.packed_altar.placed)

    if goal == "honour_cap":
        assert rep.packed_altar.totals.max_honour_pct >= 150.0
        assert rep.packed_altar.totals.merchant_choices >= 2
    elif goal == "quant_farm":
        assert (
            rep.packed_altar.totals.relic_quantity_pct >= POE2_ZAROKH_DOUBLE_UNIQUE_QUANT_BREAKPOINT
        )
        assert rep.packed_altar.totals.merchant_choices >= 1
        assert rep.packed_altar.totals.movement_speed_pct >= 50.0
    elif goal == "boss_carry":
        assert rep.packed_altar.totals.boss_damage_pct >= 100.0
        assert rep.packed_altar.totals.movement_speed_pct > 0.0
    assert len(catalog) == 7


def test_run_relic_tool_dispatcher() -> None:
    plan_res = run_relic_tool("plan", goal="刷圣物", altar="floor2")
    assert isinstance(plan_res, RelicPlanReport)
    assert plan_res.goal == "quant_farm"
    assert plan_res.cols == 4 and plan_res.rows == 4
    _assert_valid_2d_placement(plan_res.packed_altar)

    pack_res = run_relic_tool("pack", item_text=MULTI_RELIC_CLIPBOARD, altar="full")
    assert isinstance(pack_res, RelicPackReport)
    assert len(pack_res.placed) == 4

    insp_res = run_relic_tool("inspect", relic="香炉圣物")
    assert isinstance(insp_res, RelicInspectReport)
    assert insp_res.base_group_slug == "Incense_Relic"
    assert (insp_res.width, insp_res.height) == (4, 1)

    with pytest.raises(ValueError, match="Unsupported relic tool mode"):
        run_relic_tool("invalid")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# PoB2 Passive Tree Ops (Wheels, Leaf Pruning & Weapon Set Split) Tests
# ---------------------------------------------------------------------------


def _write_synthetic_tree_json(path: Path) -> Path:
    """Create a deterministic mini PoE2 tree.json with wheels, bridges, leaves, and ascendancy."""
    # Graph structure:
    #   ClassStart(1) -- BridgeA(2) -- Hub(3) -- LeafWeak(4)
    #                                  Hub(3) -- LeafStrong(5)
    #   ClassStart(1) -- CycleX(10) -- CycleY(11) -- ClassStart(1)
    #   ClassStart(1) -- AscStart(900) -- AscNotable(901)
    # Unallocated wheels:
    #   Group 500 ("Storm Wheel"): Travel(100) -> NotableA(101), NotableB(102)
    #   Group 600 ("Crit Wheel"):  Travel(200) -> NotableC(201)
    #   Group 700 ("Defence Wheel"): Travel(300) -> NotableD(301)
    tree_payload = {
        "nodes": {
            "1": {
                "skill": 1,
                "name": "WITCH",
                "classesStart": ["Witch", "Sorceress"],
                "group": 1,
                "connections": [{"id": 2}, {"id": 10}, {"id": 11}, {"id": 900}],
                "stats": [],
            },
            "2": {
                "skill": 2,
                "name": "Spell Path",
                "group": 2,
                "connections": [{"id": 3}],
                "stats": ["+10 to Intelligence"],
            },
            "3": {
                "skill": 3,
                "name": "Elemental Hub",
                "group": 3,
                "isNotable": True,
                "connections": [{"id": 4}, {"id": 5}, {"id": 100}, {"id": 200}, {"id": 300}],
                "stats": ["20% increased Elemental Damage"],
            },
            "4": {
                "skill": 4,
                "name": "Minor Int Node",
                "group": 4,
                "connections": [],
                "stats": ["+5 to Intelligence"],
            },
            "5": {
                "skill": 5,
                "name": "Arcane Surge Leaf",
                "group": 5,
                "isNotable": True,
                "connections": [],
                "stats": ["25% increased Spell Damage", "15% increased Energy Shield"],
            },
            "10": {
                "skill": 10,
                "name": "Loop Node Left",
                "group": 10,
                "connections": [{"id": 11}],
                "stats": ["8% increased Cast Speed"],
            },
            "11": {
                "skill": 11,
                "name": "Loop Node Right",
                "group": 11,
                "connections": [],
                "stats": ["6% increased Maximum Energy Shield"],
            },
            "900": {
                "skill": 900,
                "name": "Stormweaver",
                "ascendancyName": "Stormweaver",
                "isAscendancyStart": True,
                "group": 900,
                "connections": [{"id": 901}],
                "stats": [],
            },
            "901": {
                "skill": 901,
                "name": "Force of Will",
                "ascendancyName": "Stormweaver",
                "isNotable": True,
                "group": 900,
                "connections": [],
                "stats": ["20% increased Effect of Arcane Surge on you"],
            },
            "100": {
                "skill": 100,
                "name": "Storm Travel",
                "group": 500,
                "connections": [{"id": 101}, {"id": 102}],
                "stats": ["10% increased Lightning Damage"],
            },
            "101": {
                "skill": 101,
                "name": "Storm Swell",
                "group": 500,
                "isNotable": True,
                "connections": [],
                "stats": ["30% increased Lightning Damage"],
            },
            "102": {
                "skill": 102,
                "name": "Storm Surge",
                "group": 500,
                "isNotable": True,
                "connections": [],
                "stats": ["25% increased Shock Magnitude", "15% increased Cast Speed"],
            },
            "200": {
                "skill": 200,
                "name": "Crit Travel",
                "group": 600,
                "connections": [{"id": 201}],
                "stats": ["12% increased Critical Hit Chance"],
            },
            "201": {
                "skill": 201,
                "name": "Heartstopping",
                "group": 600,
                "isNotable": True,
                "connections": [],
                "stats": ["35% increased Critical Damage Bonus"],
            },
            "300": {
                "skill": 300,
                "name": "Barrier Travel",
                "group": 700,
                "connections": [{"id": 301}],
                "stats": ["8% increased Energy Shield"],
            },
            "301": {
                "skill": 301,
                "name": "Melding",
                "group": 700,
                "isNotable": True,
                "connections": [],
                "stats": ["25% increased Maximum Energy Shield"],
            },
        }
    }
    path.write_text(json.dumps(tree_payload), encoding="utf-8")
    return path


class FakeTreePobBridge:
    """Deterministic PoB2 bridge mock for testing wheel ranking, pruning, and weapon-set audit."""

    request_timeout: float = 30.0

    def __init__(
        self,
        *,
        level: int = 92,
        base_dps: float = 100_000.0,
        base_ehp: float = 40_000.0,
        summary: Mapping[str, Any] | None = None,
        notable_rows: list[dict[str, Any]] | None = None,
        add_effects: Mapping[int, tuple[float, float]] | None = None,
        remove_effects: Mapping[int, tuple[float, float]] | None = None,
        dependents_map: Mapping[int, list[int]] | None = None,
        joint_synergy_bonus: Mapping[frozenset[int], tuple[float, float]] | None = None,
    ) -> None:
        self.level = level
        self.base_dps = base_dps
        self.base_ehp = base_ehp
        self.summary = dict(summary or {})
        self.notable_rows = list(notable_rows or [])
        self.add_effects = dict(add_effects or {})
        self.remove_effects = dict(remove_effects or {})
        self.dependents_map = dict(dependents_map or {})
        self.joint_synergy_bonus = dict(joint_synergy_bonus or {})
        self.diff_calls: list[dict[str, Any]] = []

    def close(self) -> None:
        pass

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        p = dict(params or {})
        slot = str(p.get("slot") or "main")

        if method == "get_build_summary":
            return dict(self.summary)

        if method == "rank_passive_notables":
            return {
                "slot": slot,
                "stat": p.get("stat", "FullDPS"),
                "baseValue": self.base_dps,
                "notables": list(self.notable_rows),
            }

        if method == "diff_passive_nodes":
            self.diff_calls.append(p)
            add_ids = [int(n) for n in (p.get("addNodeIds") or ())]
            rem_ids = [int(n) for n in (p.get("removeNodeIds") or ())]
            inc_dep = bool(p.get("includeDependents"))

            eff_rem_ids: list[int] = []
            for nid in rem_ids:
                if inc_dep and nid in self.dependents_map:
                    for dep in self.dependents_map[nid]:
                        if dep not in eff_rem_ids:
                            eff_rem_ids.append(dep)
                elif nid not in eff_rem_ids:
                    eff_rem_ids.append(nid)

            dps_delta = 0.0
            ehp_delta = 0.0
            for nid in add_ids:
                dd, ed = self.add_effects.get(nid, (0.0, 0.0))
                dps_delta += dd
                ehp_delta += ed
            if frozenset(add_ids) in self.joint_synergy_bonus:
                sd, se = self.joint_synergy_bonus[frozenset(add_ids)]
                dps_delta += sd
                ehp_delta += se
            for nid in eff_rem_ids:
                dd, ed = self.remove_effects.get(nid, (-500.0, -200.0))
                dps_delta += dd
                ehp_delta += ed

            after_dps = self.base_dps + dps_delta
            after_ehp = self.base_ehp + ehp_delta
            dps_pct = (dps_delta / self.base_dps) * 100.0 if self.base_dps > 0 else 0.0
            ehp_pct = (ehp_delta / self.base_ehp) * 100.0 if self.base_ehp > 0 else 0.0
            return {
                "slot": slot,
                "addedNodes": [
                    {"id": nid, "name": f"Node {nid}", "type": "Normal"} for nid in add_ids
                ],
                "removedNodes": [
                    {"id": nid, "name": f"Node {nid}", "type": "Normal"} for nid in eff_rem_ids
                ],
                "netPointDelta": len(add_ids) - len(eff_rem_ids),
                "before": {
                    "FullDPS": self.base_dps,
                    "EffectiveDPS": self.base_dps,
                    "TotalEHP": self.base_ehp,
                },
                "after": {
                    "FullDPS": after_dps,
                    "EffectiveDPS": after_dps,
                    "TotalEHP": after_ehp,
                },
                "delta": {
                    "FullDPS": dps_delta,
                    "EffectiveDPS": dps_delta,
                    "TotalEHP": ehp_delta,
                },
                "pctChange": {
                    "FullDPS": dps_pct,
                    "EffectiveDPS": dps_pct,
                    "TotalEHP": ehp_pct,
                },
            }

        raise AssertionError(f"Unexpected bridge RPC method: {method}")


def _make_sample_summary(level: int = 92) -> dict[str, Any]:
    return {
        "slot": "main",
        "character": {
            "name": "StormSpark92",
            "level": level,
            "className": "Sorceress",
            "ascendancyName": "Stormweaver",
            "passivePointsUsed": 8,
        },
        "stats": {
            "FullDPS": 100_000.0,
            "EffectiveDPS": 100_000.0,
            "TotalEHP": 40_000.0,
            "Life": 1600.0,
            "EnergyShield": 4800.0,
            "FireResist": 75.0,
            "ColdResist": 75.0,
            "LightningResist": 75.0,
            "ChaosResist": 40.0,
            "CalculatedWeaponSet": 1,
            "Spirit": 160,
            "SpiritReserved": 120,
            "SpiritUnreserved": 40,
            "SpiritCalculated": True,
        },
        "skills": {
            "mainSocketGroup": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Spark",
                    "weaponSet": "Set 1",
                    "weaponSetLocked": True,
                    "includeInFullDPS": True,
                    "gems": [{"name": "Spark", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Conductivity",
                    "weaponSet": "Set 2",
                    "weaponSetLocked": True,
                    "includeInFullDPS": False,
                    "gems": [{"name": "Conductivity", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "mainActiveSkillName": "Frost Bomb",
                    "weaponSet": "Both",
                    "weaponSetLocked": False,
                    "includeInFullDPS": False,
                    "gems": [{"name": "Frost Bomb", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 4,
                    "enabled": True,
                    "mainActiveSkillName": "Comet",
                    "weaponSet": "Both",
                    "weaponSetLocked": False,
                    "includeInFullDPS": False,
                    "gems": [{"name": "Comet", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 5,
                    "enabled": True,
                    "mainActiveSkillName": "Blink",
                    "weaponSet": "Set 2",
                    "weaponSetLocked": True,
                    "includeInFullDPS": False,
                    "gems": [{"name": "Blink", "isSupport": False, "enabled": True}],
                },
            ],
        },
        "tree": {
            "allocatedCount": 8,
            "allocatedNodeIds": [1, 2, 3, 4, 5, 10, 11, 900, 901],
            "notables": [
                {
                    "id": 3,
                    "name": "Elemental Hub",
                    "type": "Notable",
                    "stats": ["20% increased Elemental Damage"],
                    "weaponSet": 0,
                },
                {
                    "id": 5,
                    "name": "Arcane Surge Leaf",
                    "type": "Notable",
                    "stats": ["25% increased Spell Damage"],
                    "weaponSet": 1,
                },
            ],
            "keystones": [],
            "ascendancyNodes": [
                {
                    "id": 900,
                    "name": "Stormweaver",
                    "type": "AscendClassStart",
                    "ascendancyName": "Stormweaver",
                    "stats": [],
                    "weaponSet": 0,
                },
                {
                    "id": 901,
                    "name": "Force of Will",
                    "type": "Notable",
                    "ascendancyName": "Stormweaver",
                    "stats": ["20% increased Effect of Arcane Surge on you"],
                    "weaponSet": 0,
                },
            ],
        },
        "items": [
            {"slot": "Weapon 1", "name": "Tempest Wand", "baseName": "Siphoning Wand"},
            {"slot": "Weapon 2", "name": "Storm Focus", "baseName": "Crystal Focus"},
            {"slot": "Weapon 1 Swap", "name": "Chiming Staff", "baseName": "Chiming Staff"},
        ],
        "weaponSwap": {
            "hasWeaponSwap": True,
            "activeSet": 1,
            "alternateSet": 2,
            "weaponSet1Passives": 14,
            "weaponSet2Passives": 8,
            "alternateStats": {
                "FullDPS": 85_000.0,
                "EffectiveDPS": 85_000.0,
                "TotalEHP": 28_000.0,  # 30% EHP drop on swap!
                "Str": 40,
                "ReqStr": 40,
                "Dex": 40,
                "ReqDex": 40,
                "Int": 180,
                "ReqInt": 150,
                "Spirit": 100,
                "SpiritReserved": 120,
                "SpiritUnreserved": -20,
                "SpiritCalculated": True,
            },
        },
    }


def test_rank_passive_wheels_deduplicates_shared_travel_and_evaluates_jointly(
    tmp_path: Path,
) -> None:
    tree_file = _write_synthetic_tree_json(tmp_path / "tree.json")
    bridge = FakeTreePobBridge(
        level=92,
        summary=_make_sample_summary(92),
        notable_rows=[
            {
                "nodeId": 101,
                "name": "Storm Swell",
                "type": "Notable",
                "stats": ["30% increased Lightning Damage"],
                "pathDist": 2,
                "pathNodeIds": [100, 101],
                "singleNodeDelta": 6000.0,
                "fullPathDelta": 7000.0,
                "perPointDelta": 3500.0,
            },
            {
                "nodeId": 102,
                "name": "Storm Surge",
                "type": "Notable",
                "stats": ["25% increased Shock Magnitude", "15% increased Cast Speed"],
                "pathDist": 2,
                "pathNodeIds": [100, 102],
                "singleNodeDelta": 6500.0,
                "fullPathDelta": 7500.0,
                "perPointDelta": 3750.0,
            },
            {
                "nodeId": 201,
                "name": "Heartstopping",
                "type": "Notable",
                "stats": ["35% increased Critical Damage Bonus"],
                "pathDist": 2,
                "pathNodeIds": [200, 201],
                "singleNodeDelta": 7000.0,
                "fullPathDelta": 8000.0,
                "perPointDelta": 4000.0,
            },
            {
                "nodeId": 301,
                "name": "Melding",
                "type": "Notable",
                "stats": ["25% increased Maximum Energy Shield"],
                "pathDist": 2,
                "pathNodeIds": [300, 301],
                "singleNodeDelta": 1000.0,
                "fullPathDelta": 1200.0,
                "perPointDelta": 600.0,
            },
        ],
        add_effects={
            100: (1000.0, 0.0),
            101: (6000.0, 0.0),
            102: (6500.0, 500.0),
            200: (1000.0, 0.0),
            201: (7000.0, 0.0),
            300: (200.0, 1500.0),
            301: (1000.0, 4500.0),
        },
        # Synergistic joint bonus when Storm Swell + Storm Surge are taken together!
        joint_synergy_bonus={frozenset({100, 101, 102}): (2500.0, 0.0)},
    )
    svc = BuildService(bridge=bridge)

    report = rank_passive_wheels(svc, slot="main", stat="FullDPS", top_n=2, tree_path=tree_file)
    assert isinstance(report, PassiveWheelReport)
    assert report.used_tree_graph is True
    assert report.wheels_grouped == 3
    # Capped to top_n=2 distinct wheel diff evaluations
    assert report.wheels_evaluated == 2
    assert len(bridge.diff_calls) == 2

    top_wheel = report.wheels[0]
    assert top_wheel.group_id == 500
    assert set(top_wheel.notable_ids) == {101, 102}
    # Shared travel node 100 deduplicated: 3 points instead of 2 + 2 = 4!
    assert top_wheel.union_path_node_ids == [100, 102, 101] or set(
        top_wheel.union_path_node_ids
    ) == {
        100,
        101,
        102,
    }
    assert top_wheel.total_points_needed == 3
    assert top_wheel.naive_sum_points == 4
    assert top_wheel.shared_travel_points_saved == 1
    # Exact joint diff includes synergy: 1000 + 6000 + 6500 + 2500 = 16000 -> 5333.33/pt > 4000/pt
    assert top_wheel.dps_delta == 16000.0
    assert top_wheel.stat_gain_per_point == pytest.approx(16000.0 / 3.0, abs=0.02)
    expected_gold = 3 * estimate_poe2_gold_respec(92).gold_per_passive_point
    assert top_wheel.respec_gold_if_swapped == expected_gold

    # Also verify fallback grouping when tree.json is missing (shared parent travel node 100)
    missing_tree = tmp_path / "does_not_exist_tree.json"
    bridge.diff_calls.clear()
    fb_report = rank_passive_wheels(
        svc, slot="main", stat="FullDPS", top_n=3, tree_path=missing_tree
    )
    assert fb_report.used_tree_graph is False
    assert fb_report.warnings
    assert fb_report.wheels[0].total_points_needed == 3
    assert fb_report.wheels[0].shared_travel_points_saved == 1


def test_prune_passive_nodes_excludes_articulation_class_start_and_ascendancy(
    tmp_path: Path,
) -> None:
    tree_file = _write_synthetic_tree_json(tmp_path / "tree.json")
    bridge = FakeTreePobBridge(
        level=92,
        summary=_make_sample_summary(92),
        remove_effects={
            4: (-400.0, -100.0),  # -0.4% DPS, -0.25% EHP -> combined 0.65% (lowest impact!)
            11: (-1000.0, -800.0),  # -1.0% DPS, -2.0% EHP -> combined 3.0%
            10: (-2500.0, -200.0),  # -2.5% DPS, -0.5% EHP -> combined 3.0%
            5: (-6000.0, -2000.0),  # -6.0% DPS, -5.0% EHP -> combined 11.0% (highest impact)
        },
        # For fallback mode (no tree.json), removing bridge 2 or hub 3 disconnects dependents!
        dependents_map={
            2: [2, 3, 4, 5],
            3: [3, 4, 5],
            1: [1, 2, 3, 4, 5, 10, 11],
        },
    )
    svc = BuildService(bridge=bridge)

    report = prune_passive_nodes(svc, slot="main", stat="FullDPS", top_n=10, tree_path=tree_file)
    assert isinstance(report, PassivePruneReport)
    assert report.used_tree_graph is True
    assert report.excluded_articulation_count == 2  # Nodes 2 and 3 are articulation points!
    assert report.excluded_ascendancy_count == 2  # Nodes 900 and 901

    cand_ids = [c.node_id for c in report.candidates]
    # Must NEVER recommend ClassStart (1), Ascendancy (900, 901), or bridges (2, 3)
    for forbidden in (1, 2, 3, 900, 901):
        assert forbidden not in cand_ids
    # Safe removable nodes: true leaves (4, 5) + cycle nodes (10, 11)
    assert set(cand_ids) == {4, 5, 10, 11}
    # Sorted ascending by lowest combined loss first
    assert report.candidates[0].node_id == 4
    assert report.candidates[0].is_leaf is True
    assert report.candidates[0].combined_loss_pct == pytest.approx(0.65, abs=0.01)
    assert report.candidates[-1].node_id == 5
    assert [c.combined_loss_pct for c in report.candidates] == sorted(
        c.combined_loss_pct for c in report.candidates
    )

    # Exact PoE2 0.5.5 Level 92 Gold refund cost
    expected_per_pt = estimate_poe2_gold_respec(92).gold_per_passive_point
    assert report.gold_per_passive_point == expected_per_pt
    assert all(c.refund_gold_cost == expected_per_pt for c in report.candidates)
    assert report.respec_estimate.total_gold_cost == expected_per_pt * len(report.candidates)

    # Fallback mode without tree.json must ALSO exclude bridges 2 & 3 via include_dependents=True
    missing_tree = tmp_path / "no_tree.json"
    fb_report = prune_passive_nodes(
        svc, slot="main", stat="FullDPS", top_n=10, tree_path=missing_tree
    )
    assert fb_report.used_tree_graph is False
    fb_ids = [c.node_id for c in fb_report.candidates]
    for forbidden in (1, 2, 3, 900, 901):
        assert forbidden not in fb_ids
    assert fb_report.candidates[0].node_id == 4


def test_analyze_weapon_set_tree_and_run_tree_tool(tmp_path: Path) -> None:
    tree_file = _write_synthetic_tree_json(tmp_path / "tree.json")
    bridge = FakeTreePobBridge(level=92, summary=_make_sample_summary(92))
    svc = BuildService(bridge=bridge)

    report = analyze_weapon_set_tree(svc, slot="main", tree_path=tree_file)
    assert isinstance(report, WeaponSetTreeReport)
    assert report.max_weapon_set_points == MAX_WEAPON_SET_POINTS == 24
    assert report.ws1_points_used == 14
    assert report.ws2_points_used == 8
    assert report.unused_weapon_set_capacity == 10
    assert report.ws1_unused_points == 10
    assert report.ws2_unused_points == 16
    assert report.ws1_skills == ["Spark"]
    assert set(report.ws2_skills) == {"Conductivity", "Blink"}
    assert set(report.shared_skills) == {"Frost Bomb", "Comet"}
    assert len(report.ws1_nodes) == 1 and report.ws1_nodes[0].name == "Arcane Surge Leaf"

    # Concrete recommendations grounded in the build's actual skills
    rec_cats = {r.category: r for r in report.recommendations}
    assert "clear_and_mapping" in rec_cats and "Spark" in rec_cats["clear_and_mapping"].skills
    assert (
        "curse_and_mark_debuff" in rec_cats
        and "Conductivity" in rec_cats["curse_and_mark_debuff"].skills
    )
    assert (
        "exposure_shock_setup" in rec_cats
        and "Frost Bomb" in rec_cats["exposure_shock_setup"].skills
    )
    assert (
        "single_target_boss_burst" in rec_cats
        and "Comet" in rec_cats["single_target_boss_burst"].skills
    )
    assert (
        "mobility_and_defensive_swap" in rec_cats
        and "Blink" in rec_cats["mobility_and_defensive_swap"].skills
    )

    # Warnings surface unused capacity, asymmetric WS1/WS2 split, EHP drop, and Spirit over-reserve
    joined_warnings = " | ".join(report.warnings).lower()
    assert "unused" in joined_warnings
    assert "asymmetric" in joined_warnings
    assert "spirit" in joined_warnings
    assert "totalehp" in joined_warnings

    # Unified dispatcher
    ws_via_tool = run_tree_tool(svc, mode="weapon-set", slot="main", tree_path=tree_file)
    assert isinstance(ws_via_tool, WeaponSetTreeReport)
    with pytest.raises(ValueError, match="Unsupported tree tool mode"):
        run_tree_tool(svc, mode="unknown")  # type: ignore[arg-type]


def test_real_pob2_tree_json_loads_cleanly_if_installed() -> None:
    graph = load_passive_tree_graph()
    if graph is None:
        pytest.skip("Local PoB2 0_5/tree.json not bootstrapped in this environment")
    assert len(graph.nodes) > 3000
    assert sum(1 for v in graph.group_notables.values() if len(v) >= 2) > 100
    class_starts = [nid for nid, info in graph.nodes.items() if info.is_class_start]
    assert len(class_starts) >= 6


def test_classify_skill_roles_sqlite_backed_and_fallback() -> None:
    from poe2brain.pob.tree_ops import classify_skill_role, classify_skill_roles

    expected = {
        "Arc": "primary_clear",  # prefers ArcPlayer over monster JellyfishNettlerArc
        "Spark": "primary_clear",
        "Comet": "boss_burst",
        "Frost Bomb": "utility_setup",
        "Elemental Weakness": "curse_mark",
        "Pounce": "mobility",  # skill_mechanics Travel/Jumping beats gem "mark" tag
        "Blink": "mobility",
        "Herald of Thunder": "persistent",
        "Cast on Critical": "persistent",
        "Conductivity": "curse_mark",  # legacy fallback when absent from 0.5.5 SQLite
    }
    for skill, role in expected.items():
        assert classify_skill_role(skill) == role, f"{skill} classified unexpectedly"

    grouped = classify_skill_roles(list(expected.keys()))
    assert grouped == {
        "primary_clear": ["Arc", "Spark"],
        "boss_burst": ["Comet"],
        "utility_setup": ["Frost Bomb"],
        "curse_mark": ["Elemental Weakness", "Conductivity"],
        "mobility": ["Pounce", "Blink"],
        "persistent": ["Herald of Thunder", "Cast on Critical"],
    }
