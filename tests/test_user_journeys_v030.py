# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""End-to-end adversarial user-journey QA suite for the v0.3.0 structural redesign.

Covers all 10 user journeys (J1-J10) offline and hermetically:
- J1: @子零 Cold+Crit Bow (`plan_craft` & `recommend_craft_next` T3 + T1 + Essence warning)
- J2: Neighboring crafting journeys (Magic Alchemy + MC, Omen of Greater Exaltation,
      3P open-slot parity, Bone x Base-Class guard, PoE1 RemovedLeverError,
      two-tier Essence rarity hints, 5-mod Fracture warning, Boots 35% MS + Wand +5 Spell)
- J3: Ascendancy edge cases & unified version-agnostic `PassiveTree`
- J4: PoB2 unmodeled mechanics + duplicate Lineage Support + `skill_group_mismatch` +
      `dewater_recommended` + single-step `audit_build(skill_group=...)`
- J5: Paper-DPS upgrade brick defense (`eval_item`/`_to_item_upgrade_diff` warnings &
      `is_brick`; `find_live_slot_upgrades` brick demotion + `min_spirit` auto-inference)
- J6: CN Realm / WeGame journey (`init cn` -> auto `zh-CN` across all MCP tools,
      CN bootstrap mirror + fail-fast timeout, WeGame DDS/Chakra/Stonefist/Idols/inverse mods,
      `_runtime_notices` on unset realm & `patch_outdated`)
- J7: Alva 687-currency received-item gold fee (`Vaal Cultivation Orb` 3,450g) +
      Trade 1-securable whisper-fixer defense + `BudgetPlan.total_gold_fee`
- J8: Sekhema Relic 2D 75% HR cap + Passive Tree articulation-point-safe leaf prune
      & WS1/WS2 24pt audit
- J9: Filter safety (`restyle` default `base_only=True`, in-place overwrite refusal,
      strict validation, hermetic `conftest` real filter folder block)
- J10: Warm CLI PoB2 auto-daemon attaches on default `BuildService()` under
       `POE2BRAIN_POB_AUTO_DAEMON=1` + non-default explicit `pob2_dir` still isolates
"""

from __future__ import annotations

import inspect
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import poe2brain.filters.preview as filter_preview_mod
from poe2brain.config import (
    GameRealm,
    get_preferred_language,
    set_game_realm,
)
from poe2brain.crafting.next_step import recommend_craft_next
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import (
    CraftingMod,
    CraftingState,
    ItemRarity,
    ModPoolEngine,
    RemovedLeverError,
)
from poe2brain.filters.neversink import NeverSinkAdapter
from poe2brain.i18n.modifiers import canonical_item_modifier
from poe2brain.knowledge.meta import MetaService
from poe2brain.knowledge.relic import POE2_HONOUR_RESISTANCE_CAP, pack_relics
from poe2brain.mcp import filter_tools, knowledge_tools, ninja_tools, pob_tools
from poe2brain.mcp.common import _safe_tool_call
from poe2brain.models.builds import BuildStats, SlotStatWeights
from poe2brain.models.common import SaleType
from poe2brain.models.trade import TradeListing
from poe2brain.pob.audit import _detect_unmodeled_poe2_mechanics
from poe2brain.pob.bootstrap import _candidate_github_urls
from poe2brain.pob.budget import BudgetOffer, BudgetPlan, plan_budget_upgrades
from poe2brain.pob.service import BuildService
from poe2brain.pob.stats import _to_build_stats
from poe2brain.pob.tree_ops import (
    MAX_WEAPON_SET_POINTS,
    analyze_weapon_set_tree,
    prune_passive_nodes,
)
from poe2brain.pob.upgrades import _to_item_upgrade_diff, find_live_slot_upgrades
from poe2brain.pob.wegame import wegame_bundle_to_pob2_xml
from poe2brain.trade.arbitrage_orderbook import (
    _load_alva_gold_fees,
    estimate_alva_gold_per_unit,
    estimate_leg_gold,
)
from poe2brain.trade.trade2_client import summarize_price_check

REPO_ROOT = Path(__file__).resolve().parent.parent

MAGIC_T1_COLD_GEMINI_BOW = """Item Class: Bows
Rarity: Magic
Crystalising Gemini Bow
--------
Item Level: 82
--------
Adds 76 to 118 Cold Damage
"""


# ---------------------------------------------------------------------------
# J1: @子零 Cold+Crit Bow (plan_craft & craft_next T3 + T1 + Essence warning)
# ---------------------------------------------------------------------------


def test_j01_bow_cold_crit_bellman_plan_and_unified_next_step() -> None:
    eng = ModPoolEngine()
    planner = CraftingPlanner(pool_engine=eng)

    t0 = time.perf_counter()
    plan = planner.plan_craft(
        "Gemini Bow",
        ilvl=82,
        target_mods=["ColdDamage", "t3 CriticalStrikeChanceIncrease"],
        n_sims=500,
        seed=42,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Exact Bellman policy rolls T1 Cold then finishes with Greater Essence of Seeking (p=1.0),
    # slashing expected cost from v0.2.10's 98,674.59 Ex down to ~15 Ex.
    assert 0.0 < plan.expected_cost_exalted < 100.0
    assert elapsed_ms < 2000.0
    seeking_steps = [
        s for s in plan.policy_steps if "Greater Essence of Seeking" in s.recommended_action
    ]
    assert seeking_steps, f"Expected Greater Essence of Seeking in policy: {plan.policy_steps}"
    assert any(s.transition_probability >= 0.99 for s in seeking_steps)

    # craft_next (T3 Crit): must rank Greater Essence of Seeking #1 ahead of Orb of Augmentation
    next_t3 = recommend_craft_next(
        eng,
        planner,
        item_text=MAGIC_T1_COLD_GEMINI_BOW,
        target_mods=["ColdDamage", "t3 CriticalStrikeChanceIncrease"],
        offline_prices=True,
    )
    assert next_t3.recommended_option is not None
    assert "Greater Essence of Seeking" in next_t3.recommended_option.action_label
    assert next_t3.recommended_option.hit_probability == pytest.approx(1.0)

    opt_by_label = {o.action_label: o for o in next_t3.options}
    if "Orb of Augmentation" in opt_by_label:
        aug_opt = opt_by_label["Orb of Augmentation"]
        seek_opt = next_t3.recommended_option
        assert aug_opt.expected_total_cost_ex is not None
        assert seek_opt.expected_total_cost_ex is not None
        assert aug_opt.expected_total_cost_ex > seek_opt.expected_total_cost_ex

    # craft_next (omitted tier -> T1 Crit): must NOT rank basic Orb of Augmentation #1
    # once miss/reacquisition cost is priced, AND must warn about Greater Essence of Seeking (T3).
    next_t1 = recommend_craft_next(
        eng,
        planner,
        item_text=MAGIC_T1_COLD_GEMINI_BOW,
        target_mods=["ColdDamage", "CriticalStrikeChanceIncrease"],
        offline_prices=True,
    )
    assert next_t1.recommended_option is not None
    top_label = next_t1.recommended_option.action_label
    assert top_label != "Orb of Augmentation"
    assert any(
        tok in top_label for tok in ("Perfect Orb of Augmentation", "Greater Orb of Augmentation")
    )
    assert any("Greater Essence of Seeking" in w for w in next_t1.warnings)


# ---------------------------------------------------------------------------
# J2: Neighboring crafting journeys & ActionTransitionKernel parity
# ---------------------------------------------------------------------------


def test_j02_neighboring_crafting_kernel_guardrails_and_plans() -> None:
    eng = ModPoolEngine()
    planner = CraftingPlanner(pool_engine=eng)
    bow = eng.resolve_base("Gemini Bow")
    boots = eng.resolve_base("Sekhema Sandals")
    cold_entry = eng.resolve_target(bow.poe2db_slug, "ColdDamage", ilvl=82).matching_entries[0]
    crit_target = eng.resolve_target(bow.poe2db_slug, "CriticalStrikeChanceIncrease", ilvl=82)
    phys_entry = eng.resolve_target(
        bow.poe2db_slug, "LocalPhysicalDamagePercent", ilvl=82
    ).matching_entries[0]
    acc_entry = eng.resolve_target(
        bow.poe2db_slug, "LocalAccuracyRating", ilvl=82
    ).matching_entries[0]
    ias_entry = eng.resolve_target(
        bow.poe2db_slug, "IncreasedAttackSpeed", ilvl=82
    ).matching_entries[0]

    # 1) Magic Alchemy reroll (Patch 0.5): works in BOTH evaluate_action & sample_transition
    magic_bow = CraftingState(
        base=bow, ilvl=82, rarity=ItemRarity.MAGIC, mods=(CraftingMod.from_entry(cold_entry),)
    )
    alch_ev = eng.evaluate_action(magic_bow, set(crit_target.matching_mod_ids), "Orb of Alchemy")
    assert alch_ev.hit_probability > 0.0
    for seed in range(5):
        alch_out = eng.sample_transition(
            magic_bow,
            "Orb of Alchemy",
            None,
            set(crit_target.matching_mod_ids),
            random.Random(seed),
        )
        assert alch_out.rarity == ItemRarity.RARE
        assert len(alch_out.mods) >= 4

    # 2) Omen of Greater Exaltation (+2 mods without replacement) in eval & sample
    rare_1mod = CraftingState(
        base=bow, ilvl=82, rarity=ItemRarity.RARE, mods=(CraftingMod.from_entry(cold_entry),)
    )
    ex_ev = eng.evaluate_action(rare_1mod, set(crit_target.matching_mod_ids), "Exalted Orb")
    ge_ev = eng.evaluate_action(
        rare_1mod,
        set(crit_target.matching_mod_ids),
        "Exalted Orb",
        omens=["Omen of Greater Exaltation"],
    )
    assert ge_ev.hit_probability > ex_ev.hit_probability * 1.5
    ge_sample = eng.sample_transition(
        rare_1mod,
        "Exalted Orb",
        ["Omen of Greater Exaltation"],
        set(crit_target.matching_mod_ids),
        random.Random(7),
    )
    assert len(ge_sample.mods) == len(rare_1mod.mods) + 2

    # 3) Perfect Essence open-slot parity: never append a 4th prefix onto 3P Rare
    rare_3p1s = CraftingState(
        base=bow,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=(
            CraftingMod.from_entry(cold_entry),
            CraftingMod.from_entry(phys_entry),
            CraftingMod.from_entry(acc_entry),
            CraftingMod.from_entry(ias_entry),
        ),
    )
    # Perfect Essence of Abrasion grants a Bow Prefix; on 3P/1S it can only succeed
    # if removing a prefix and must NEVER leave > 3 prefixes in sample_transition.
    for seed in range(10):
        pe_out = eng.sample_transition(
            rare_3p1s, "Perfect Essence of Abrasion", None, set(), random.Random(seed)
        )
        assert pe_out.prefix_count <= 3
        assert pe_out.suffix_count <= 3

    # 4) Bone x Base-Class mismatch rejection naming the exact matching bone
    with pytest.raises(ValueError, match="(?i)jawbone"):
        eng.evaluate_action(rare_1mod, set(crit_target.matching_mod_ids), "Preserved Rib")

    rare_boots = CraftingState(base=boots, ilvl=82, rarity=ItemRarity.RARE, mods=())
    ms_target = eng.resolve_target(boots.poe2db_slug, "MovementVelocity", ilvl=82)
    with pytest.raises(ValueError, match="(?i)rib"):
        eng.evaluate_action(rare_boots, set(ms_target.matching_mod_ids), "Preserved Jawbone")

    # 5) PoE1 reset currencies raise RemovedLeverError (not generic ValueError)
    for poe1_lever in ("Orb of Scouring", "Orb of Alteration", "Orb of Fusing", "Chromatic Orb"):
        with pytest.raises(RemovedLeverError):
            eng.evaluate_action(rare_1mod, set(crit_target.matching_mod_ids), poe1_lever)

    # 5b) Two-tier Essence rarity hints (Greater Essence on Rare / Perfect Essence on Magic)
    greater_on_rare = eng.evaluate_action(
        rare_1mod, set(crit_target.matching_mod_ids), "Greater Essence of Seeking"
    )
    assert greater_on_rare.hit_probability == 0.0
    assert "magic" in greater_on_rare.notes.lower() or "perfect" in greater_on_rare.notes.lower()

    perfect_on_magic = eng.evaluate_action(
        magic_bow, set(crit_target.matching_mod_ids), "Perfect Essence of Seeking"
    )
    assert perfect_on_magic.hit_probability == 0.0
    assert "rare" in perfect_on_magic.notes.lower() or "greater" in perfect_on_magic.notes.lower()

    # 6) 5-mod Fracturing Orb emits explicit suboptimal warning vs 4-mod 25% lock
    five_mod_rare = CraftingState(
        base=bow,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=(
            CraftingMod.from_entry(cold_entry),
            CraftingMod.from_entry(phys_entry),
            CraftingMod.from_entry(acc_entry),
            CraftingMod.from_entry(crit_target.matching_entries[0]),
            CraftingMod.from_entry(ias_entry),
        ),
    )
    frac_ev = eng.evaluate_action(five_mod_rare, {cold_entry.mod_id}, "Fracturing Orb")
    assert frac_ev.hit_probability == pytest.approx(0.2)
    assert any(tok in frac_ev.notes.lower() for tok in ("4-mod", "suboptimal", "25%", "warning"))

    # 7) Boots 35% MS currency-floor exemption + neighboring Wand & Boots plans
    boots_elig = eng.eligible_pool(rare_boots, source_pool="normal", min_mod_level=50)
    boots_by_fam: dict[str, set[int]] = {}
    for mod, _ in boots_elig:
        boots_by_fam.setdefault(mod.family_id, set()).add(mod.required_level)
    assert boots_by_fam.get("EnergyShieldRegeneration") == {48}
    assert min(boots_by_fam["MovementVelocity"]) >= 50

    boots_plan = planner.plan_craft(
        "Sekhema Sandals",
        ilvl=82,
        target_mods=["MovementVelocity", "DefencesPercent"],
        n_sims=300,
        seed=42,
    )
    assert 0.0 < boots_plan.expected_cost_exalted < 10_000.0
    wand_plan = planner.plan_craft(
        "Dueling Wand",
        ilvl=82,
        target_mods=["+5 to Level of all Spell Skills", "IncreasedCastSpeed"],
        n_sims=300,
        seed=42,
    )
    assert 0.0 < wand_plan.expected_cost_exalted < 10_000.0


# ---------------------------------------------------------------------------
# J3: Ascendancy edge cases & unified version-agnostic PassiveTree
# ---------------------------------------------------------------------------


def test_j03_ascendancies_and_unified_passive_tree() -> None:
    from poe2brain.knowledge.tree import load_passive_tree

    tree = load_passive_tree()
    assert tree.tree_version
    assert len(tree.classes) >= 7
    assert len(tree.ascendancies) >= 20
    assert len(tree.jewel_slots) >= 10

    # Blood Mage 0-pt Sanguimancy
    bm_free = tree.free_entry_nodes("Blood Mage")
    assert any(tree.nodes[nid].name == "Sanguimancy" for nid in bm_free)
    svc = MetaService()
    bm = svc.inspect_ascendancy("Blood Mage", blind=True).primary
    assert bm is not None
    bm_by = {n.name: n for n in bm.notables}
    assert bm_by["Sanguimancy"].is_free_entry is True
    assert bm_by["Sanguimancy"].min_points == 0
    assert bm_by["Sunder the Flesh"].min_points == 2

    # Ritualist 1-of-3 parallel bridges + shortest paths + legal 8-pt enumeration
    rit = svc.inspect_ascendancy("Ritualist", blind=True).primary
    assert rit is not None
    unfurled = next(n for n in rit.notables if n.name == "Unfurled Finger")
    assert len(unfurled.entry_small_choices) == 3
    choices_joined = " | ".join(unfurled.entry_small_choices)
    assert "Reduced Resistances" in choices_joined
    assert "Reduced Spirit" in choices_joined
    assert "Reduced Mana" in choices_joined

    by_notable, small_map = tree.parallel_entry_bridges("Ritualist")
    assert by_notable and len(small_map) == 3
    paths = tree.all_shortest_paths("Ritualist")
    assert len(paths["Unfurled Finger"]) == 3
    assert len(paths["Mystic Attunement"]) == 3
    legal_paths = tree.enumerate_legal_ascendancy_paths("Ritualist")
    assert len(legal_paths) > 0


# ---------------------------------------------------------------------------
# J4: PoB2 unmodeled mechanics + duplicate Lineage Support + audit/stats flags
# ---------------------------------------------------------------------------


def test_j04_pob2_unmodeled_mechanics_lineage_dup_and_import_warnings(
    shared_pob_service: BuildService,
) -> None:
    # 1) All 5 unmodeled PoE2 mechanics flagged cleanly
    stats = BuildStats(
        main_skill="Tempest Bell",
        active_skills=["Tempest Bell", "Hammer of the Gods", "Cast on Critical"],
        keystones=["Hollow Palm Technique"],
    )
    warnings = _detect_unmodeled_poe2_mechanics(stats, None, has_headhunter=True)
    codes = {w.code for w in warnings}
    assert {
        "unmodeled_tempest_bell",
        "unmodeled_glory_accumulation",
        "unmodeled_meta_trigger_energy",
        "unmodeled_fists_of_stone_combo",
        "unmodeled_headhunter_buffs",
    }.issubset(codes)

    # 2) skill_group_mismatch & dewater_recommended emitted into BuildStats.import_warnings
    mismatch_stats = _to_build_stats(
        {
            "EffectiveDPS": 50000.0,
            "CalculatedSkillGroup": 2,
            "SourceSkillGroup": 1,
        },
        skills={
            "sourceSocketGroup": 1,
            "mainSocketGroup": 2,
            "socketGroups": [
                {"index": 1, "enabled": True, "mainActiveSkillName": "Ice Shot", "gems": []},
                {"index": 2, "enabled": True, "mainActiveSkillName": "Tempest Bell", "gems": []},
            ],
        },
        config={"enemyIsBoss": "None", "customMods": "+100% more Damage"},
    )
    joined_iw = " ".join(mismatch_stats.import_warnings).lower()
    assert "skill_group_mismatch" in joined_iw or "mismatch" in joined_iw
    assert "dewater" in joined_iw

    # 3) Real PoB2 audit_build accepts skill_group=... AND catches duplicate Lineage Support
    sig = inspect.signature(BuildService.audit_build)
    assert "skill_group" in sig.parameters

    shared_pob_service.create_character("Ranger", "Amazon", level=90, slot="j4_lineage")
    shared_pob_service.set_gem_links(
        ["Ice Shot 20/20", "Atziri's Allure 20/0"], slot="j4_lineage", label="Main", set_main=True
    )
    shared_pob_service.set_gem_links(
        ["Freezing Salvo 20/20", "Atziri's Allure 20/0"],
        slot="j4_lineage",
        label="Secondary",
        set_main=False,
    )
    audit = shared_pob_service.audit_build(slot="j4_lineage", skill_group=2)
    assert "duplicate_lineage_support" in audit.warning_codes
    assert any("Atziri's Allure" in w for w in audit.warnings)


# ---------------------------------------------------------------------------
# J5: Paper-DPS upgrade brick defense & min_spirit auto-inference
# ---------------------------------------------------------------------------


def test_j05_paper_dps_brick_warnings_demotion_and_min_spirit_autoinfer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1) _to_item_upgrade_diff preserves Lua warnings and marks Spirit/Resist bricks
    brick_raw = {
        "targetSlot": "Body Armour",
        "label": "Glass Cannon Trap",
        "before": {
            "EffectiveDPS": 100_000.0,
            "TotalDPS": 100_000.0,
            "TotalEHP": 25_000.0,
            "SpiritUnreserved": 10,
            "FireResist": 75.0,
            "ColdResist": 75.0,
            "LightningResist": 75.0,
            "ChaosResist": 50.0,
        },
        "after": {
            "EffectiveDPS": 140_000.0,
            "TotalDPS": 140_000.0,
            "TotalEHP": 18_000.0,
            "SpiritUnreserved": -35,
            "FireResist": 45.0,
            "ColdResist": 75.0,
            "LightningResist": 75.0,
            "ChaosResist": 50.0,
        },
        "delta": {
            "EffectiveDPS": 40_000.0,
            "TotalDPS": 40_000.0,
            "TotalEHP": -7_000.0,
            "SpiritUnreserved": -45,
            "FireResist": -30.0,
            "ColdResist": 0.0,
            "LightningResist": 0.0,
            "ChaosResist": 0.0,
        },
        "pctChange": {"EffectiveDPS": 40.0, "TotalDPS": 40.0, "TotalEHP": -28.0},
        "warnings": [
            "Spirit unreserved drops to -35 (below 0)",
            "Fire Resistance drops to 45% (uncapped)",
        ],
    }
    diff_brick = _to_item_upgrade_diff(brick_raw, price_exalted=20.0)
    assert diff_brick.warnings
    assert diff_brick.spirit_unreserved_after == -35
    assert diff_brick.breaks_spirit is True
    assert diff_brick.uncaps_resists is True
    assert diff_brick.is_brick is True

    # 2) find_live_slot_upgrades demotes bricked Paper-DPS trap below clean upgrade
    #    AND auto-infers min_spirit when equipped Body Armour provides Spirit needed to stay >= 0.
    clean_raw = {
        "targetSlot": "Body Armour",
        "label": "Clean Upgrade Chest",
        "before": brick_raw["before"],
        "after": {
            "EffectiveDPS": 112_000.0,
            "TotalDPS": 112_000.0,
            "TotalEHP": 26_500.0,
            "SpiritUnreserved": 12,
            "FireResist": 75.0,
            "ColdResist": 75.0,
            "LightningResist": 75.0,
            "ChaosResist": 50.0,
        },
        "delta": {
            "EffectiveDPS": 12_000.0,
            "TotalDPS": 12_000.0,
            "TotalEHP": 1_500.0,
            "SpiritUnreserved": 2,
            "FireResist": 0.0,
            "ColdResist": 0.0,
            "LightningResist": 0.0,
            "ChaosResist": 0.0,
        },
        "pctChange": {"EffectiveDPS": 12.0, "TotalDPS": 12.0, "TotalEHP": 6.0},
        "warnings": [],
    }
    diff_clean = _to_item_upgrade_diff(clean_raw, price_exalted=20.0)
    assert diff_clean.is_brick is False

    captured_queries: list[Any] = []

    def _fake_search_upgrade_listings(
        _client: Any,
        queries: list[tuple[str, dict[str, Any]]],
        **_kwargs: Any,
    ) -> tuple[Any, dict[str, str], list[TradeListing], dict[str, Any]]:
        captured_queries.extend(queries)
        page = SimpleNamespace(id="q1", trade_url="https://example.org/q1", total=2)
        listings = [
            TradeListing(
                listing_id="brick_1",
                item_name="Glass Cannon",
                base_type="Sleek Jacket",
                account_name="seller_a",
                price_amount=20,
                price_currency="exalted",
                price_exalted=20.0,
                sale_type=SaleType.SECURABLE,
                fee=500,
                pob_item_text=(
                    "Rarity: RARE\nGlass Cannon\nSleek Jacket\nImplicits: 0\n"
                    "+50% increased Damage"
                ),
            ),
            TradeListing(
                listing_id="clean_1",
                item_name="Clean Vest",
                base_type="Sleek Jacket",
                account_name="seller_b",
                price_amount=20,
                price_currency="exalted",
                price_exalted=20.0,
                sale_type=SaleType.SECURABLE,
                fee=500,
                pob_item_text="Rarity: RARE\nClean Vest\nSleek Jacket\nImplicits: 0\n+42 to Spirit",
            ),
        ]
        return (
            [("broad", queries[0][1], page)],
            {"brick_1": "https://example.org/q1", "clean_1": "https://example.org/q1"},
            listings,
            {},
        )

    import poe2brain.trade.upgrade_queries as uq_mod

    monkeypatch.setattr(uq_mod, "search_upgrade_listings", _fake_search_upgrade_listings)

    class _StubBridge:
        def call(self, method: str, _params: dict[str, Any] | None = None) -> dict[str, Any]:
            assert method == "diff_items_batch"
            return {
                "results": [
                    {"ok": True, "id": "brick_1", **brick_raw},
                    {"ok": True, "id": "clean_1", **clean_raw},
                ]
            }

    class _StubService:
        _trade_client = object()
        bridge = _StubBridge()

        def compute_slot_trade_weights(self, slot_name: str, **_kwargs: Any) -> SlotStatWeights:
            return SlotStatWeights(
                equipment_slot=slot_name,
                metric="FullDPS",
                trade2_weighted_filter={
                    "query": {
                        "status": {"option": "securable"},
                        "stats": [],
                        "filters": {
                            "type_filters": {"filters": {"category": {"option": "armour.chest"}}}
                        },
                    }
                },
            )

        def get_stats(self, _slot: str = "main") -> BuildStats:
            return BuildStats(
                level=90,
                spirit_total=150,
                spirit_reserved=140,
                spirit_unreserved=10,
                spirit_calculated=True,
            )

        def inspect_build(self, _slot: str = "main", **_kwargs: Any) -> dict[str, Any]:
            return {
                "items": [
                    {
                        "slot": "Body Armour",
                        "name": "Equipped Vest",
                        "base": "Sleek Jacket",
                        "raw": (
                            "Rarity: RARE\nEquipped Vest\nSleek Jacket\nImplicits: 0\n+45 to Spirit"
                        ),
                    }
                ],
                "stats": self.get_stats(_slot),
            }

        def diff_items_batch(self, _items: list[dict[str, Any]], **_kwargs: Any) -> list[Any]:
            return [diff_brick, diff_clean]

    report = find_live_slot_upgrades(
        _StubService(),  # type: ignore[arg-type]
        "Body Armour",
        min_spirit=0,
        normalize_craft_topoff=False,
    )
    assert len(report.candidates) == 2
    assert report.candidates[0].listing.listing_id == "clean_1"
    assert report.candidates[0].upgrade_diff.is_brick is False
    assert report.candidates[1].listing.listing_id == "brick_1"
    assert report.candidates[1].upgrade_diff.is_brick is True

    # Auto-inferred min_spirit = max(0, 45 - 10) = 35 should appear in query filters & warnings
    broad_json = json.dumps(captured_queries[0][1])
    assert '"min": 35' in broad_json
    assert any("min_spirit=35" in w for w in report.warnings)


# ---------------------------------------------------------------------------
# J6: CN Realm / WeGame journey + MCP lang persistence + _runtime_notices
# ---------------------------------------------------------------------------


def test_j06_cn_realm_mcp_lang_wegame_and_runtime_notices(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    monkeypatch.delenv("POE2BRAIN_REALM", raising=False)

    # 1) Unset realm injects `_runtime_notices` via `_safe_tool_call`
    unset_payload = _safe_tool_call(lambda: {"ok": True})
    assert "_runtime_notices" in unset_payload
    assert any(
        "realm" in str(n).lower() or "poe2_init" in str(n).lower()
        for n in unset_payload["_runtime_notices"]
    )

    # 2) `poe2_init(realm=GameRealm.CN)` switches auto preferred language to zh-CN
    assert "lang" in inspect.signature(knowledge_tools.poe2_init).parameters
    init_res = knowledge_tools.poe2_init(realm=GameRealm.CN)
    assert init_res.get("game_realm") == "cn"
    assert init_res.get("language") == "zh-CN"
    assert get_preferred_language() == "zh-CN"

    # 3) All 13+ MCP tools with `lang` param default to None (zero hardcoded "en")
    for mod in (pob_tools, ninja_tools, knowledge_tools, filter_tools):
        for name, fn in inspect.getmembers(mod, inspect.isfunction):
            if not name.startswith("poe2_"):
                continue
            sig = inspect.signature(fn)
            if "lang" in sig.parameters:
                assert sig.parameters["lang"].default is None, (
                    f"{name} still hardcodes lang={sig.parameters['lang'].default!r}"
                )

    # 4) Cached patch_outdated injects `_runtime_notices` with upgrade + reload hint
    set_game_realm(GameRealm.CN)
    import poe2brain.setup_tools as setup_tools_mod

    monkeypatch.setattr(
        setup_tools_mod,
        "get_update_status",
        lambda **_kw: SimpleNamespace(
            patch_outdated=True,
            current_patch="0.5.5",
            live_poe2_patch="0.6.0",
            latest_poe2_patch="0.6.0",
            upgrade_command="uv tool upgrade poe2brain",
            mcp_reload_hint="Reload MCP server",
        ),
    )
    outdated_payload = _safe_tool_call(lambda: {"ok": True})
    assert "_runtime_notices" in outdated_payload
    assert any(n.get("code") == "patch_outdated" for n in outdated_payload["_runtime_notices"])

    # 5) CN bootstrap mirror order prioritizes CN mirrors ahead of raw GitHub
    monkeypatch.delenv("POE2BRAIN_GITHUB_MIRROR", raising=False)
    raw_url = "https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/archive/abc.zip"
    cn_urls = _candidate_github_urls(raw_url, cn=True)
    assert cn_urls[0] != raw_url
    assert cn_urls[-1] == raw_url

    # 6) WeGame DDS + Chakra + Fists of Stone + Fox Idol + Carved Majesty + inverse-polarity mods
    assert (
        canonical_item_modifier("[Presence|在场]范围降低 40%")
        == "40% reduced Presence Area of Effect"
    )
    assert (
        canonical_item_modifier("[ShamanOnlyMods|羁绊]： 生命再生率降低 25%")
        == "Bonded: 25% reduced Life Regeneration rate"
    )
    bundle = {
        "role_info": {"role": {"name": "石拳武圣", "class_name": "武圣", "level": 90}},
        "talent_tree": {"nodes": []},
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Gloves",
                    "frameType": 2,
                    "name": "腐肉 之触",
                    "baseType": "石拳",
                    "ilvl": 81,
                    "implicitMods": [{"description": "每有一级玩家等级，+1 能量护盾上限"}],
                    "explicitMods": [{"description": "全局闪避值与能量护盾总增 19%"}],
                },
                {
                    "inventoryId": "BodyArmour",
                    "frameType": 3,
                    "name": "流丝之沙",
                    "baseType": "符文师匠蔽影背心",
                    "ilvl": 80,
                    "sockets": [{"type": "rune"}, {"type": "rune"}],
                    "socketedItems": [
                        {"baseType": "狐狸雕像"},
                        {"baseType": "雕琢威严"},
                    ],
                },
                {
                    "inventoryId": "Chakra",
                    "frameType": 1,
                    "baseType": "法瑞尔的追逐符文",
                },
            ]
        },
        "skills": {"skills": []},
        "jewels": {"jewel_data": "[]"},
    }
    xml_str, _ = wegame_bundle_to_pob2_xml(bundle)
    assert "Fists of Stone" in xml_str
    assert "Fox Idol" in xml_str
    assert "Carved Majesty" in xml_str
    assert 'name="Chakra"' in xml_str
    assert "Farrul's Rune of the Chase" in xml_str


# ---------------------------------------------------------------------------
# J7: Alva 687-currency Gold fee + Trade 1-securable fixer + BudgetPlan.total_gold_fee
# ---------------------------------------------------------------------------


def test_j07_alva_gold_fees_trade_fixer_defense_and_budget_total_gold(
    shared_pob_service: BuildService,
) -> None:
    # 1) Alva 687-currency table + Vaal Cultivation Orb 250g + 4*800g = 3,450g
    alva_table = _load_alva_gold_fees()
    assert len(alva_table) >= 600
    assert estimate_alva_gold_per_unit("vaal-cultivation-orb", 1800.0) == 250
    assert estimate_alva_gold_per_unit("divine", 450.0) == 800
    vco_roundtrip = estimate_leg_gold("vaal-cultivation-orb", 1, 1800.0) + estimate_leg_gold(
        "divine", 4, 450.0
    )
    assert vco_roundtrip == 3_450

    # 2) Trade whisper-fixer defense with just ONE securable Instant Buyout listing
    listings = [
        TradeListing(
            listing_id="w1",
            base_type="Gemini Bow",
            account_name="fixer1",
            price_amount=10,
            price_currency="exalted",
            price_exalted=10.0,
            sale_type=SaleType.WHISPER,
        ),
        TradeListing(
            listing_id="w2",
            base_type="Gemini Bow",
            account_name="fixer2",
            price_amount=12,
            price_currency="exalted",
            price_exalted=12.0,
            sale_type=SaleType.WHISPER,
        ),
        TradeListing(
            listing_id="s1",
            base_type="Gemini Bow",
            account_name="real_seller",
            price_amount=100,
            price_currency="exalted",
            price_exalted=100.0,
            sale_type=SaleType.SECURABLE,
            fee=2500,
        ),
    ]
    res = summarize_price_check(listings, league="Forbidden Rites")
    assert res.fixer_warnings
    assert res.recommended_market_value_exalted is not None
    assert res.recommended_market_value_exalted >= 90.0
    assert res.price_basis
    assert res.securable_median_gold_fee == 2500

    # 3) BudgetPlan.total_gold_fee sums gold fees across selected picks
    assert "total_gold_fee" in BudgetPlan.model_fields
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=85, slot="j7_gold")
    shared_pob_service.set_gem_links(["Spark 1/0"], slot="j7_gold", label="Spark")
    o1 = BudgetOffer(
        slot="Ring 1",
        listing_id="r1",
        price_exalted=1.0,
        gold_fee=1200,
        item_text=(
            "Rarity: RARE\nSpark Band\nGold Ring\nImplicits: 0\n30% increased Lightning Damage"
        ),
    )
    o2 = BudgetOffer(
        slot="Ring 2",
        listing_id="r2",
        price_exalted=1.0,
        gold_fee=800,
        item_text=(
            "Rarity: RARE\nVolt Band\nGold Ring\nImplicits: 0\n25% increased Lightning Damage"
        ),
    )
    b_report = plan_budget_upgrades(
        shared_pob_service, slot="j7_gold", offers=[o1, o2], budgets=[5.0]
    )
    assert b_report.plans[0].total_gold_fee == 2000


# ---------------------------------------------------------------------------
# J8: Sekhema Relic 2D 75% HR cap + articulation-safe leaf prune & WS1/2 24pt
# ---------------------------------------------------------------------------


def test_j08_sekhema_relic_75_cap_and_tree_articulation_ws24(tmp_path: Path) -> None:
    # 1) Sekhema Relic 2D 75% Honour Resistance cap stops wasting cells
    cands = [
        {"name": f"HR Tapestry #{i}", "base": "Tapestry Relic", "honour_resistance": 38}
        for i in range(1, 5)
    ]
    rep = pack_relics(candidates=cands, goal="honour_cap", altar="full")
    assert len(rep.placed) == 2
    assert len(rep.unplaced) == 2
    assert rep.totals.honour_resistance_capped == POE2_HONOUR_RESISTANCE_CAP == 75.0
    assert rep.totals.honour_resistance_wasted == 1.0

    # 2) Passive Tree articulation-point-safe leaf prune & WS1/WS2 24pt audit
    tree_data = {
        "nodes": {
            "1": {"skill": 1, "name": "Witch", "classStartIndex": 0, "out": ["2", "10"]},
            "2": {"skill": 2, "name": "Bridge", "out": ["1", "3"]},
            "3": {"skill": 3, "name": "Hub", "isNotable": True, "out": ["2", "4", "5"]},
            "4": {"skill": 4, "name": "Leaf Weak", "out": ["3"]},
            "5": {"skill": 5, "name": "Leaf Strong", "out": ["3"]},
            "10": {"skill": 10, "name": "Cycle A", "out": ["1", "11"]},
            "11": {"skill": 11, "name": "Cycle B", "out": ["10", "1"]},
            "900": {
                "skill": 900,
                "name": "Asc Entry",
                "ascendancyName": "Stormweaver",
                "isAscendancyStart": True,
                "out": [],
            },
        }
    }
    tree_path = tmp_path / "tree.json"
    tree_path.write_text(json.dumps(tree_data), encoding="utf-8")

    class _FakeTreeBridge:
        def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            p = params or {}
            if method in ("get_summary", "get_build_summary"):
                return {
                    "slot": "main",
                    "character": {
                        "name": "TreeTest",
                        "level": 92,
                        "className": "Sorceress",
                        "ascendancyName": "Stormweaver",
                        "passivePointsUsed": 7,
                    },
                    "stats": {
                        "FullDPS": 100_000.0,
                        "EffectiveDPS": 100_000.0,
                        "TotalEHP": 40_000.0,
                    },
                    "skills": {
                        "mainSocketGroup": 1,
                        "socketGroups": [
                            {
                                "index": 1,
                                "enabled": True,
                                "mainActiveSkillName": "Spark",
                                "weaponSet": "Set 1",
                                "gems": [{"name": "Spark", "isSupport": False, "enabled": True}],
                            },
                            {
                                "index": 2,
                                "enabled": True,
                                "mainActiveSkillName": "Conductivity",
                                "weaponSet": "Set 2",
                                "gems": [
                                    {"name": "Conductivity", "isSupport": False, "enabled": True}
                                ],
                            },
                        ],
                    },
                    "tree": {
                        "allocatedCount": 7,
                        "allocatedNodeIds": [1, 2, 3, 4, 5, 10, 11, 900],
                        "weaponSet1Passives": 14,
                        "weaponSet2Passives": 8,
                        "notables": [{"id": 3, "name": "Hub"}],
                        "ascendancyNodes": [{"id": 900, "name": "Asc Entry"}],
                    },
                }
            if method == "diff_passive_nodes":
                rem = p.get("remove") or []
                nid = rem[0] if rem else 0
                loss = {
                    4: (-400.0, -100.0),
                    5: (-6000.0, -2000.0),
                    10: (-1200.0, -300.0),
                    11: (-900.0, -200.0),
                }
                dd, de = loss.get(nid, (-1000.0, -400.0))
                return {
                    "before": {
                        "FullDPS": 100_000.0,
                        "EffectiveDPS": 100_000.0,
                        "TotalEHP": 40_000.0,
                    },
                    "after": {
                        "FullDPS": 100_000.0 + dd,
                        "EffectiveDPS": 100_000.0 + dd,
                        "TotalEHP": 40_000.0 + de,
                    },
                    "delta": {"FullDPS": dd, "EffectiveDPS": dd, "TotalEHP": de},
                    "pctChange": {
                        "FullDPS": dd / 1000.0,
                        "EffectiveDPS": dd / 1000.0,
                        "TotalEHP": de / 400.0,
                    },
                }
            raise AssertionError(f"Unexpected RPC {method}")

        def close(self) -> None:
            pass

    svc = BuildService(bridge=_FakeTreeBridge())  # type: ignore[arg-type]
    prune = prune_passive_nodes(svc, slot="main", stat="FullDPS", top_n=10, tree_path=tree_path)
    cand_ids = {c.node_id for c in prune.candidates}
    assert prune.excluded_articulation_count >= 2
    assert not ({1, 2, 3, 900} & cand_ids)
    assert prune.candidates[0].node_id == 4

    ws = analyze_weapon_set_tree(svc, slot="main", tree_path=tree_path)
    assert ws.max_weapon_set_points == MAX_WEAPON_SET_POINTS == 24
    assert ws.ws1_points_used == 14
    assert ws.ws2_points_used == 8
    assert ws.ws1_unused_points == 10
    assert ws.ws2_unused_points == 16


# ---------------------------------------------------------------------------
# J9: Filter safety (base_only=True, overwrite block, strict validation, guard)
# ---------------------------------------------------------------------------


def test_j09_filter_safety_defaults_overwrite_and_hermetic_guard(tmp_path: Path) -> None:
    # 1) Default base_only=True on adapter, execute helper, and MCP tool
    assert (
        inspect.signature(NeverSinkAdapter.restyle_and_heal).parameters["base_only"].default is True
    )
    assert (
        inspect.signature(filter_tools.execute_filter_restyle).parameters["base_only"].default
        is True
    )
    assert (
        inspect.signature(filter_tools.poe2_filter_restyle).parameters["base_only"].default is True
    )

    # 2) Refuses in-place overwrite unless overwrite=True is explicitly set
    adapter = NeverSinkAdapter()
    src = tmp_path / "my_filter.filter"
    original = 'Show\n    Class == "Currency"\n    SetFontSize 40\n'
    src.write_text(original, encoding="utf-8")

    with pytest.raises((ValueError, PermissionError, FileExistsError)):
        adapter.restyle_and_heal(
            source_filter_path=src,
            output_path=src,
            theme="default",
            use_live_economy=False,
        )
    assert src.read_text(encoding="utf-8") == original

    # Explicit output path succeeds cleanly
    dst = tmp_path / "my_filter_restyled.filter"
    res = adapter.restyle_and_heal(
        source_filter_path=src,
        output_path=dst,
        theme="default",
        use_live_economy=False,
    )
    assert res.validation.valid is True
    assert dst.is_file()

    # Strict validation refuses to silently emit an invalid filter
    bad_src = tmp_path / "invalid_syntax.filter"
    bad_src.write_text(
        'Show\n    UnknownBrokenOperator "Oops"\n    SetFontSize 999\n', encoding="utf-8"
    )
    bad_dst = tmp_path / "should_not_exist.filter"
    with pytest.raises((ValueError, RuntimeError)):
        adapter.restyle_and_heal(
            source_filter_path=bad_src,
            output_path=bad_dst,
            theme="default",
            use_live_economy=False,
        )
    assert not bad_dst.exists()

    # 3) Hermetic conftest guard blocks writes into real user PoE2 filter folder
    detected = filter_preview_mod.detect_poe2_filter_dir()
    resolved = filter_preview_mod.resolve_filter_install_dir(None)
    real_home = Path.home().resolve()
    for p in (detected, resolved):
        if p is not None:
            low = str(p.resolve()).lower()
            assert "my games" not in low or str(real_home).lower() not in low
            assert "application support/path of exile 2" not in low


# ---------------------------------------------------------------------------
# J10: Warm CLI PoB2 auto-daemon actually attaches under POE2BRAIN_POB_AUTO_DAEMON=1
# ---------------------------------------------------------------------------


def test_j10_warm_cli_pob2_auto_daemon_attaches_and_preserves_explicit_isolation() -> None:
    with tempfile.TemporaryDirectory(prefix="p2b_j10_") as tmp:
        env = os.environ.copy()
        env.pop("PYTEST_CURRENT_TEST", None)
        env.pop("POE2BRAIN_POB_SOCKET", None)
        env["POE2BRAIN_CACHE_DIR"] = tmp
        env["POE2BRAIN_POB2_DIR"] = str((Path.home() / ".cache" / "poe2brain" / "pob2").resolve())
        env["POE2BRAIN_POB_AUTO_DAEMON"] = "1"
        env["POE2BRAIN_DISABLE_UPDATE_CHECK"] = "1"

        probe_script = (
            "import json; from pathlib import Path; "
            "from poe2brain.pob.service import BuildService; "
            "from poe2brain.pob.bridge import Pob2Bridge; "
            "from poe2brain.pob.daemon import stop_background_daemon; "
            "svc = BuildService(); "
            "default_sock = svc.bridge.socket_path; "
            "custom_bridge = Pob2Bridge(pob2_dir=Path('/tmp/custom_isolated_pob2_dir')); "
            "custom_sock = custom_bridge.socket_path; "
            "print(json.dumps({'default_sock': str(default_sock) if default_sock else None, "
            "'custom_sock': str(custom_sock) if custom_sock else None})); "
            "custom_bridge.close(); svc.close(); stop_background_daemon()"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe_script],
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
            check=True,
        )
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["default_sock"] is not None, (
            "Default BuildService() bypassed POE2BRAIN_POB_AUTO_DAEMON=1!"
        )
        assert data["custom_sock"] is None, (
            "Explicit non-default pob2_dir override must stay isolated from shared daemon!"
        )
