# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unit and real headless PoB2 tests for build ablation, auto-target crafting, and Omen catalog."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from poe2brain.config import REPO_ROOT, get_gamedata_db_path
from poe2brain.crafting.auto_target import (
    AutoCraftPlanReport,
    CraftOmenCatalogReport,
    derive_auto_craft_targets,
    list_crafting_omens,
)
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.knowledge.tree import PassiveTree
from poe2brain.models.builds import BuildStats, SlotStatWeights, StatWeightEntry
from poe2brain.models.crafting import CraftPlanResult
from poe2brain.pob.ablate import (
    AblationItem,
    BuildAblationReport,
    _compute_orphaned_nodes_map,
    ablate_build,
)
from poe2brain.pob.service import BuildService

AMAZON_FIXTURE = REPO_ROOT / "benchmarks" / "fixtures" / "amazon_ice_shot_0_5_5.xml"


# ---------------------------------------------------------------------------
# Lightweight fake BuildService for deterministic unit tests
# ---------------------------------------------------------------------------


class _FakeBridge:
    def __init__(self, *, fail_xml: bool = False) -> None:
        self.fail_xml = fail_xml
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(params or {})
        self.calls.append((method, payload))
        if method == "load_build_xml" and self.fail_xml:
            raise RuntimeError("simulated XML load error")
        return {"ok": True}


class _FakeBuildService:
    def __init__(
        self,
        *,
        base_stats: BuildStats,
        items: list[dict[str, Any]] | None = None,
        skills: dict[str, Any] | None = None,
        tree: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
        unequip_effects: dict[str, BuildStats | Exception] | None = None,
        config_effects: dict[str, BuildStats | Exception] | None = None,
        node_diffs: dict[tuple[int, ...], dict[str, Any] | Exception] | None = None,
        xml_text: str = "",
        stat_weights: SlotStatWeights | None = None,
    ) -> None:
        self.base_stats = base_stats
        self.items = items or []
        self.skills = skills or {"mainSocketGroup": 1, "socketGroups": []}
        self.tree = tree or {"allocatedNodeIds": [], "notables": [], "keystones": []}
        self.config = config or {"input": {}, "customMods": ""}
        self.unequip_effects = unequip_effects or {}
        self.config_effects = config_effects or {}
        self.node_diffs = node_diffs or {}
        self.xml_text = xml_text
        self._stat_weights = stat_weights
        self.bridge = _FakeBridge()
        self.mutated_slots: list[str] = []
        self._slot_stats: dict[str, BuildStats] = {"main": base_stats}

    @contextmanager
    def _scratch_slot(
        self,
        source_slot: str,
        *,
        prefix: str = "tmp",
        restore_slot: str | None = None,
    ) -> Iterator[str]:
        _ = restore_slot
        tmp = f"__{prefix}_test"
        self._slot_stats[tmp] = self._slot_stats[source_slot]
        try:
            yield tmp
        finally:
            self._slot_stats.pop(tmp, None)

    def inspect_build(
        self, slot: str = "main", *, include_item_raw: bool = False
    ) -> dict[str, Any]:
        _ = include_item_raw
        return {
            "slot": slot,
            "stats": self._slot_stats.get(slot, self.base_stats),
            "items": self.items,
            "skills": self.skills,
            "tree": self.tree,
            "config": self.config,
        }

    def get_stats(self, slot: str = "main") -> BuildStats:
        return self._slot_stats.get(slot, self.base_stats)

    def export_build(self, slot: str = "main", *, fmt: str = "xml") -> str:
        _ = (slot, fmt)
        return self.xml_text

    def clone_slot(self, source: str, target: str, *, activate: bool = False) -> dict[str, Any]:
        _ = activate
        self._slot_stats[target] = self._slot_stats.get(source, self.base_stats)
        return {"ok": True}

    def undo(self, slot: str = "main") -> BuildStats:
        self._slot_stats[slot] = self.base_stats
        return self.base_stats

    def unequip_item(self, target_slot: str, *, slot: str = "main") -> BuildStats:
        self.mutated_slots.append(slot)
        eff = self.unequip_effects.get(target_slot, self.base_stats)
        if isinstance(eff, Exception):
            raise eff
        self._slot_stats[slot] = eff
        return eff

    def set_config(
        self,
        values: dict[str, Any] | None = None,
        *,
        custom_mods: str | None = None,
        reset_keys: list[str] | None = None,
        slot: str = "main",
    ) -> BuildStats:
        self.mutated_slots.append(slot)
        key = "customMods" if custom_mods is not None else next(iter((values or {}).keys()), "")
        if not key and reset_keys:
            key = reset_keys[0]
        eff = self.config_effects.get(key, self.base_stats)
        if isinstance(eff, Exception):
            raise eff
        self._slot_stats[slot] = eff
        return eff

    def diff_passive_nodes(
        self,
        *,
        add_node_ids: list[int] | None = None,
        remove_node_ids: list[int] | None = None,
        slot: str = "main",
        include_path: bool = False,
        include_dependents: bool = False,
    ) -> dict[str, Any]:
        _ = (add_node_ids, slot, include_path, include_dependents)
        key = tuple(int(n) for n in (remove_node_ids or ()))
        res = self.node_diffs.get(key)
        if res is None and key:
            res = self.node_diffs.get((key[0],))
        if isinstance(res, Exception):
            raise res
        assert res is not None, f"Unexpected node diff lookup: {key}"
        return res

    def compute_stat_weights(self, equip_slot: str, *, slot: str = "main") -> SlotStatWeights:
        _ = (equip_slot, slot)
        assert self._stat_weights is not None
        return self._stat_weights


def _make_synthetic_tree() -> PassiveTree:
    """Build a small deterministic tree:
    ClassStart(1) -- BridgeNotable(2) -- Small(3) -- LeafNotable(4)
                   \\-- LeafKeystone(5)
    Plus a disconnected radius-jewel node IsolatedNotable(6).
    """
    raw = {
        "classes": [{"name": "Ranger", "integerId": 2, "ascendancies": []}],
        "nodes": {
            "1": {"skill": 1, "name": "RANGER", "classesStart": ["Ranger"], "out": ["2", "5"]},
            "2": {"skill": 2, "name": "Bridge Notable", "isNotable": True, "out": ["3"]},
            "3": {"skill": 3, "name": "Small Travel", "out": ["4"]},
            "4": {"skill": 4, "name": "Leaf Notable", "isNotable": True, "out": []},
            "5": {"skill": 5, "name": "Leaf Keystone", "isKeystone": True, "out": []},
            "6": {"skill": 6, "name": "Radius Notable", "isNotable": True, "out": []},
        },
    }
    return PassiveTree.from_raw_dict(raw, tree_version="test")


# ---------------------------------------------------------------------------
# 1. Deterministic unit tests for ablate_build
# ---------------------------------------------------------------------------


def test_ablate_invalid_kind_raises() -> None:
    svc = _FakeBuildService(base_stats=BuildStats(effective_dps=1000.0, total_ehp=5000.0))
    with pytest.raises(ValueError, match="Unsupported ablation kind"):
        ablate_build(svc, "main", kind="bogus")  # type: ignore[arg-type]


def test_ablate_node_orphan_graph_and_path_contribution(monkeypatch: pytest.MonkeyPatch) -> None:
    syn_tree = _make_synthetic_tree()
    monkeypatch.setattr("poe2brain.pob.ablate.load_passive_tree", lambda: syn_tree)

    orphans = _compute_orphaned_nodes_map(syn_tree, {1, 2, 3, 4, 5, 6}, [2, 4, 5, 6])
    assert orphans[2] == {3, 4}
    assert orphans[4] == set()
    assert orphans[5] == set()
    assert orphans[6] == set()

    def _diff(dps_after: float, ehp_after: float) -> dict[str, Any]:
        return {
            "before": {"EffectiveDPS": 10000.0, "TotalEHP": 20000.0},
            "after": {"EffectiveDPS": dps_after, "TotalEHP": ehp_after},
        }

    svc = _FakeBuildService(
        base_stats=BuildStats(class_name="Ranger", effective_dps=10000.0, total_ehp=20000.0),
        tree={
            "allocatedNodeIds": [1, 2, 3, 4, 5, 6],
            "keystones": [{"id": 5, "name": "Leaf Keystone", "type": "Keystone"}],
            "notables": [
                {"id": 2, "name": "Bridge Notable", "type": "Notable"},
                {"id": 4, "name": "Leaf Notable", "type": "Notable"},
                {"id": 6, "name": "Radius Notable", "type": "Notable"},
            ],
            "ascendancyNodes": [],
        },
        node_diffs={
            (2, 3, 4): _diff(7000.0, 18000.0),  # -30% DPS, -10% EHP -> score 35
            (5,): _diff(10000.0, 12000.0),  # 0% DPS, -40% EHP -> score 20
            (4,): _diff(9000.0, 20000.0),  # -10% DPS -> score 10
            (6,): _diff(9500.0, 20000.0),  # -5% DPS -> score 5
        },
    )

    rep = ablate_build(svc, "main", kind="node", top_k=10)
    assert isinstance(rep, BuildAblationReport)
    assert rep.complete is True
    assert rep.total_candidates == 4
    assert rep.evaluated_candidates == 4
    assert rep.skipped_candidates == []

    by_id = {e.target_id: e for e in rep.entries}
    assert by_id["node:2"].orphaned_nodes == 2
    assert by_id["node:2"].path_contribution is True
    assert by_id["node:2"].dps_delta_pct == -30.0
    assert by_id["node:4"].orphaned_nodes == 0
    assert by_id["node:4"].path_contribution is False
    assert by_id["node:5"].orphaned_nodes == 0
    assert by_id["node:5"].path_contribution is False
    assert by_id["node:6"].orphaned_nodes == 0
    assert by_id["node:6"].path_contribution is False

    # Verify descending impact ranking: abs(dps_delta_pct) + 0.5 * abs(ehp_delta_pct)
    assert [e.target_id for e in rep.entries] == ["node:2", "node:5", "node:4", "node:6"]
    assert "main" not in svc.mutated_slots


def test_ablate_completeness_and_skipped_candidates() -> None:
    base = BuildStats(effective_dps=10000.0, total_ehp=10000.0)
    svc = _FakeBuildService(
        base_stats=base,
        items=[
            {"slot": "Weapon 1", "name": "Bow", "baseName": "Heavy Bow"},
            {"slot": "Helmet", "name": "Cap", "baseName": "Freebooter Cap"},
            {"slot": "Boots", "name": "Boots", "baseName": "Drakeskin Boots"},
        ],
        unequip_effects={
            "Weapon 1": BuildStats(effective_dps=2000.0, total_ehp=10000.0),
            "Helmet": RuntimeError("bridge error 1"),
            "Boots": RuntimeError("bridge error 2"),
        },
    )

    rep = ablate_build(svc, "main", kind="item")
    # 2 of 3 skipped (> total / 2) => complete must be False with explanatory summary note
    assert rep.complete is False
    assert rep.total_candidates == 3
    assert rep.evaluated_candidates == 1
    assert len(rep.skipped_candidates) == 2
    assert any("incomplete" in note.lower() for note in rep.summary_notes)
    assert "main" not in svc.mutated_slots

    # All failing (0 evaluated) => complete must be False
    svc_zero = _FakeBuildService(
        base_stats=base,
        items=[{"slot": "Weapon 1", "name": "Bow", "baseName": "Heavy Bow"}],
        unequip_effects={"Weapon 1": RuntimeError("boom")},
    )
    rep_zero = ablate_build(svc_zero, "main", kind="item")
    assert rep_zero.complete is False
    assert rep_zero.evaluated_candidates == 0
    assert rep_zero.total_candidates == 1
    assert any("0/1" in note for note in rep_zero.summary_notes)


def test_ablate_config_custom_mods_and_filtering() -> None:
    base = BuildStats(effective_dps=10000.0, total_ehp=10000.0)
    svc = _FakeBuildService(
        base_stats=base,
        config={
            "input": {
                "enemyIsBoss": "Pinnacle",
                "resistancePenalty": -60,
                "questAct 1ClearfellBeira": True,
                "multiplierCurrentManaPercentage": 100,
                "useFrenzyCharges": True,
                "buffOnslaught": True,
            },
            "customMods": "+50% more Damage",
        },
        config_effects={
            "customMods": BuildStats(effective_dps=6666.67, total_ehp=10000.0),
            "useFrenzyCharges": BuildStats(effective_dps=8500.0, total_ehp=10000.0),
            "buffOnslaught": BuildStats(effective_dps=9000.0, total_ehp=10000.0),
        },
    )

    rep = ablate_build(svc, "main", kind="config")
    assert rep.complete is True
    assert rep.total_candidates == 3
    assert [e.target_id for e in rep.entries] == [
        "config:customMods",
        "config:useFrenzyCharges",
        "config:buffOnslaught",
    ]
    assert rep.entries[0].dps_delta_pct == pytest.approx(-33.33, abs=0.05)
    assert "main" not in svc.mutated_slots


def test_ablate_item_skips_inactive_flasks_and_tracks_spirit() -> None:
    base = BuildStats(
        effective_dps=10000.0,
        total_ehp=15000.0,
        spirit_total=140,
        spirit_unreserved=20,
        weapon_set=1,
    )
    svc = _FakeBuildService(
        base_stats=base,
        items=[
            {"slot": "Amulet", "name": "Spirit Amulet", "baseName": "Solar Amulet"},
            {"slot": "Weapon 1 Swap", "name": "Offswap", "baseName": "Heavy Bow"},
            {"slot": "Flask 1", "name": "Life Flask", "baseName": "Life Flask", "active": False},
            {"slot": "Flask 2", "name": "Unique Flask", "baseName": "Mana Flask", "active": True},
        ],
        unequip_effects={
            "Amulet": BuildStats(
                effective_dps=8000.0,
                total_ehp=15000.0,
                spirit_total=100,
                spirit_unreserved=-20,
                attributes_met=False,
            ),
            "Flask 2": BuildStats(
                effective_dps=9500.0,
                total_ehp=15000.0,
                spirit_total=140,
                spirit_unreserved=20,
            ),
        },
    )

    rep = ablate_build(svc, "main", kind="item")
    assert rep.complete is True
    assert rep.total_candidates == 2
    assert {e.target_id for e in rep.entries} == {"item:Amulet", "item:Flask 2"}
    amulet = next(e for e in rep.entries if e.target_id == "item:Amulet")
    assert amulet.spirit_delta == -40.0
    assert any("spirit overflow" in n.lower() for n in amulet.notes)
    assert any("attribute" in n.lower() for n in amulet.notes)


# ---------------------------------------------------------------------------
# 2. Deterministic unit tests for derive_auto_craft_targets & list_crafting_omens
# ---------------------------------------------------------------------------


def test_derive_auto_craft_targets_unit_mocked_bow_and_boots() -> None:
    # A. Heavy Bow with symbolic PoB2 weights (plus an uncraftable stat that MUST be skipped!)
    bow_weights = SlotStatWeights(
        equipment_slot="Weapon 1",
        objective="FullDPS",
        weights=[
            StatWeightEntry(stat_id="MovementSpeed", stat_label="MovementSpeed", weight=99.0),
            StatWeightEntry(stat_id="AddedColdDamage", stat_label="AddedColdDamage", weight=5.0),
            StatWeightEntry(stat_id="CritChance", stat_label="CritChance", weight=3.2),
            StatWeightEntry(stat_id="AttackSpeed", stat_label="AttackSpeed", weight=2.1),
        ],
    )
    svc_bow = _FakeBuildService(
        base_stats=BuildStats(),
        items=[{"slot": "Weapon 1", "name": "Bow", "baseName": "Heavy Bow"}],
        stat_weights=bow_weights,
    )
    rep_bow = derive_auto_craft_targets(
        svc_bow,
        "Weapon 1",
        ilvl=82,
        max_targets=2,
        offline_prices=True,
        n_sims=300,
    )
    assert isinstance(rep_bow, AutoCraftPlanReport)
    assert isinstance(rep_bow.plan, CraftPlanResult)
    assert rep_bow.inferred_base == "Heavy Bow"
    assert rep_bow.derived_targets == ["LocalColdDamage", "LocalBaseCriticalStrikeChance"]
    assert rep_bow.plan.expected_cost_exalted > 0
    assert len(rep_bow.plan.policy_steps) >= 1
    skipped_ms = next(w for w in rep_bow.weight_basis if w.stat_id == "MovementSpeed")
    assert skipped_ms.selected is False
    assert skipped_ms.skip_reason == "not_in_base_mod_pool"

    # B. Drakeskin Boots via directly injected stat_weights dict (service=None!)
    rep_boots = derive_auto_craft_targets(
        None,
        "Boots",
        base_name="Drakeskin Boots",
        ilvl=82,
        max_targets=2,
        offline_prices=True,
        stat_weights={
            "SpellGemLevel": 25.0,  # uncraftable on Boots -> skipped cleanly!
            "Spirit": 15.0,  # uncraftable on Boots -> skipped cleanly!
            "MovementSpeed": 10.0,
            "Life": 6.0,
            "ElementalResist": 4.0,
        },
        n_sims=300,
    )
    assert rep_boots.inferred_base == "Drakeskin Boots"
    assert rep_boots.derived_targets == ["MovementVelocity", "IncreasedLife"]
    assert rep_boots.plan.expected_cost_exalted > 0
    assert len(rep_boots.plan.policy_steps) >= 1

    # C. Siphoning Wand caster stats (SpellGemLevel + CastSpeed)
    rep_wand = derive_auto_craft_targets(
        None,
        "Weapon 1",
        base_name="Siphoning Wand",
        ilvl=82,
        max_targets=2,
        offline_prices=True,
        stat_weights={"SpellGemLevel": 12.0, "CastSpeed": 4.5, "EnergyShield": 3.0},
        n_sims=300,
    )
    assert rep_wand.inferred_base == "Siphoning Wand"
    assert len(rep_wand.derived_targets) == 2
    assert rep_wand.derived_targets[1] == "IncreasedCastSpeed"
    assert rep_wand.plan.expected_cost_exalted > 0


def test_derive_auto_craft_targets_enforces_family_and_desecrated_constraints() -> None:
    # Two mutually exclusive gem-level stats + two desecrated-only stats on Amulet
    rep = derive_auto_craft_targets(
        None,
        "Amulet",
        base_name="Solar Amulet",
        ilvl=82,
        max_targets=2,
        offline_prices=True,
        stat_weights=[
            StatWeightEntry(
                stat_id="explicit.stat_3040571529",
                stat_label="#% increased Deflection Rating",
                weight=14.0,
            ),
            StatWeightEntry(
                stat_id="explicit.stat_4283407333",
                stat_label="# to Level of all Skills",
                weight=12.0,
            ),
            StatWeightEntry(
                stat_id="explicit.stat_1202301673",
                stat_label="# to Level of all Projectile Skills",
                weight=10.0,
            ),
            StatWeightEntry(stat_id="Spirit", stat_label="Spirit", weight=8.0),
        ],
        n_sims=300,
    )
    # Deflection (desecrated-only) selected #1; Level of all Skills (desecrated-only) skipped;
    # Level of all Projectile Skills (normal pool) selected #2!
    assert len(rep.derived_targets) == 2
    assert rep.derived_targets == [
        "GlobalDeflectionRating",
        "GlobalIncreaseProjectileSkillGemLevel",
    ]
    all_skills_row = next(w for w in rep.weight_basis if w.stat_id == "explicit.stat_4283407333")
    assert all_skills_row.selected is False
    assert all_skills_row.skip_reason == "item_limited_to_one_desecrated_mod"
    assert rep.plan.expected_cost_exalted > 0


def test_list_crafting_omens_complete_and_accurate() -> None:
    report = list_crafting_omens(offline_prices=True)
    assert isinstance(report, CraftOmenCatalogReport)

    # Exact match against SQLite crafting_levers table
    conn = sqlite3.connect(get_gamedata_db_path())
    try:
        db_count = conn.execute(
            "SELECT COUNT(*) FROM crafting_levers WHERE category = 'omen'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert report.total_omens == db_count
    assert report.modeled_count + report.unmodeled_count == report.total_omens
    assert report.modeled_count >= 20
    assert report.unmodeled_count >= 20

    # Exact parity with ActionTransitionKernel compatible_omens
    with ModPoolEngine() as engine:
        kernel_omens = {
            om_id
            for op in engine.kernel._operators_by_id.values()
            for om_id in op.compatible_omens
        }
    reported_modeled = {o.lever_id for o in report.omens if o.modeled}
    assert reported_modeled == kernel_omens

    by_name = {o.name: o for o in report.omens}
    assert by_name["Omen of Whittling"].modeled is True
    assert by_name["Omen of Whittling"].price_exalted is not None
    assert by_name["Omen of Whittling"].price_exalted > 0
    assert by_name["Omen of Whittling"].zh_name

    assert by_name["Omen of Light"].modeled is True
    assert by_name["Omen of Abyssal Echoes"].modeled is True
    assert by_name["Omen of Corruption"].modeled is False
    assert "corrupt" in by_name["Omen of Corruption"].reason.lower()
    assert by_name["Omen of Amelioration"].modeled is False
    assert "survival" in by_name["Omen of Amelioration"].reason.lower()
    assert by_name["Omen of Homogenising Exaltation"].modeled is False
    assert by_name["Omen of Homogenising Exaltation"].is_active_in_patch is False

    for entry in report.omens:
        assert entry.reason.strip() != ""
        if entry.price_exalted is not None:
            assert entry.price_exalted >= 0.0


# ---------------------------------------------------------------------------
# 3. Real headless LuaJIT PoB2 integration tests on amazon_ice_shot_0_5_5.xml
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def amazon_service() -> Iterator[tuple[BuildService, BuildStats]]:
    svc = BuildService(owns_bridge=True)
    try:
        base_stats = svc.load_build(AMAZON_FIXTURE, slot="main")
        yield svc, base_stats
    finally:
        svc.close()


def test_real_pob2_ablate_all_modes_and_invariance(
    amazon_service: tuple[BuildService, BuildStats],
) -> None:
    svc, baseline = amazon_service
    insp_before = svc.inspect_build("main", include_item_raw=False)

    # 1. Gem ablation: finds top support and flags zero-impact supports
    gem_rep = ablate_build(svc, "main", kind="gem", top_k=12)
    assert gem_rep.complete is True
    assert gem_rep.evaluated_candidates >= 3
    assert gem_rep.entries[0].kind == "gem"
    assert "Rakiata's Flow" in gem_rep.entries[0].label
    assert gem_rep.entries[0].dps_delta_pct < -30.0
    zero_gems = [e for e in gem_rep.entries if abs(e.dps_delta_pct) < 0.05]
    assert len(zero_gems) >= 1
    assert any("zero measured" in n.lower() for n in zero_gems[0].notes)

    # 2. Item ablation: captures Weapon 1 DPS, Helmet/Belt/Boots EHP, and Amulet Spirit loss
    item_rep = ablate_build(svc, "main", kind="item", top_k=12, max_candidates_per_kind=10)
    assert item_rep.complete is True
    assert item_rep.evaluated_candidates == 10
    item_by_id = {e.target_id: e for e in item_rep.entries}
    assert item_by_id["item:Weapon 1"].dps_delta_pct <= -95.0
    assert item_by_id["item:Amulet"].spirit_delta is not None
    assert item_by_id["item:Amulet"].spirit_delta < 0.0

    # 3. Node ablation: verifies orphaned_nodes & path_contribution via load_passive_tree()
    node_rep = ablate_build(svc, "main", kind="node", top_k=12, max_candidates_per_kind=10)
    assert node_rep.complete is True
    assert node_rep.evaluated_candidates == 10
    path_nodes = [e for e in node_rep.entries if e.path_contribution]
    leaf_nodes = [e for e in node_rep.entries if not e.path_contribution]
    assert len(path_nodes) >= 1
    assert all(e.orphaned_nodes > 0 for e in path_nodes)
    assert len(leaf_nodes) >= 1
    assert all(e.orphaned_nodes == 0 for e in leaf_nodes)

    # 4. Config ablation: exposes Rage & Blind config inflation
    cfg_rep = ablate_build(svc, "main", kind="config", top_k=12, max_candidates_per_kind=10)
    assert cfg_rep.complete is True
    assert cfg_rep.evaluated_candidates >= 5
    cfg_by_id = {e.target_id: e for e in cfg_rep.entries}
    assert "config:multiplierRage" in cfg_by_id
    assert cfg_by_id["config:multiplierRage"].dps_delta_pct < -20.0

    # 5. Combined kind="all": mixes kinds, sorted by impact score, respects top_k
    all_rep = ablate_build(svc, "main", kind="all", top_k=8, max_candidates_per_kind=6)
    assert all_rep.complete is True
    assert len(all_rep.entries) == 8
    assert len({e.kind for e in all_rep.entries}) >= 3
    scores = [abs(e.dps_delta_pct) + 0.5 * abs(e.ehp_delta_pct) for e in all_rep.entries]
    assert scores == sorted(scores, reverse=True)
    assert all(isinstance(e, AblationItem) for e in all_rep.entries)

    # 6. Non-destructive invariance: main slot is untouched after all ablations
    after_stats = svc.get_stats("main")
    insp_after = svc.inspect_build("main", include_item_raw=False)
    assert after_stats.effective_dps == pytest.approx(baseline.effective_dps, rel=1e-6)
    assert after_stats.total_ehp == pytest.approx(baseline.total_ehp, rel=1e-6)
    assert after_stats.spirit_total == baseline.spirit_total
    assert after_stats.spirit_unreserved == baseline.spirit_unreserved
    assert after_stats.allocated_nodes == baseline.allocated_nodes
    assert len(insp_after["items"]) == len(insp_before["items"])


def test_real_pob2_derive_auto_craft_targets(
    amazon_service: tuple[BuildService, BuildStats],
) -> None:
    svc, _baseline = amazon_service

    # Weapon 1 (Heavy Bow) -> verified craftable bow mods + Bellman MDP plan
    bow_plan = derive_auto_craft_targets(
        svc,
        "Weapon 1",
        pob_slot="main",
        ilvl=82,
        max_targets=2,
        offline_prices=True,
        n_sims=400,
    )
    assert bow_plan.equip_slot == "Weapon 1"
    assert bow_plan.inferred_base == "Heavy Bow"
    assert len(bow_plan.derived_targets) == 2
    assert len(bow_plan.weight_basis) >= 2
    assert bow_plan.plan.expected_cost_exalted > 0.0
    assert len(bow_plan.plan.policy_steps) >= 1

    # Boots (Drakeskin Boots) -> defensive/balanced weights + Bellman MDP plan
    boots_plan = derive_auto_craft_targets(
        svc,
        "Boots",
        pob_slot="main",
        ilvl=82,
        max_targets=2,
        offline_prices=True,
        n_sims=400,
    )
    assert boots_plan.inferred_base == "Drakeskin Boots"
    assert len(boots_plan.derived_targets) == 2
    assert boots_plan.plan.expected_cost_exalted > 0.0
    assert len(boots_plan.plan.policy_steps) >= 1
