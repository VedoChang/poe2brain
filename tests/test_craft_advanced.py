# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from poe2brain.crafting.next_step import (
    CraftNextReport,
    CraftSweetspotReport,
    find_craft_sweetspot,
    recommend_craft_next,
)
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import (
    CraftingState,
    ModPoolEngine,
    RemovedLeverError,
)
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity


@pytest.fixture(scope="module")
def engine() -> ModPoolEngine:
    eng = ModPoolEngine()
    yield eng
    eng.close()


@pytest.fixture(scope="module")
def planner(engine: ModPoolEngine) -> CraftingPlanner:
    return CraftingPlanner(engine)


# ---------------------------------------------------------------------------
# 1. Currency-floor mod-family exemption (pool.eligible_pool + callers)
# ---------------------------------------------------------------------------


def test_currency_floor_exemption_preserves_low_cap_families_and_culls_multi_tier(
    engine: ModPoolEngine,
) -> None:
    bow = engine.resolve_base("Gemini Bow")
    state = CraftingState(base=bow, ilvl=82, rarity=ItemRarity.RARE)

    # Perfect Exalted Orb has min_mod_level_floor = 50
    perf_ex = engine.resolve_lever("Perfect Exalted Orb")
    assert perf_ex.min_mod_level_floor == 50

    elig_p50 = engine.eligible_pool(state, source_pool="normal", min_mod_level=50)
    by_family: dict[str, list[tuple[int, str]]] = {}
    for mod, _ in elig_p50:
        by_family.setdefault(mod.family_id, []).append((mod.required_level, mod.mod_id))

    # Low-cap family: IncreasedAttackSpeed on Bows caps at req_lvl=37 (< 50).
    # Must be EXEMPT from elimination and keep ONLY its highest eligible tier(s) (req_lvl=37).
    assert "IncreasedAttackSpeed" in by_family
    as_levels = {lvl for lvl, _ in by_family["IncreasedAttackSpeed"]}
    assert as_levels == {37}

    t1_as = engine.resolve_target("Bows", "T1 Attack Speed", ilvl=82)
    ev_as = engine.evaluate_action(state, set(t1_as.matching_mod_ids), "Perfect Exalted Orb")
    assert ev_as.hit_probability > 0.0
    assert ev_as.target_weight > 0

    # Multi-tier family WITH tiers >= 50: Dexterity on Bows spans req_lvl 1..74.
    # All sub-50 tiers must be dropped; all >= 50 tiers (<= 82) remain eligible.
    assert "Dexterity" in by_family
    dex_levels = {lvl for lvl, _ in by_family["Dexterity"]}
    assert all(lvl >= 50 for lvl in dex_levels)
    all_dex_above_50 = {
        m.required_level
        for m in engine.get_mod_tiers("Bows", "normal")
        if m.family_id == "Dexterity" and m.weight > 0 and 50 <= m.required_level <= 82
    }
    assert dex_levels == all_dex_above_50

    # Single-tier low-cap family: EnergyShieldRegeneration on Boots_int (1 tier at req_lvl=48)
    # remains eligible under Perfect Exalted Orb (floor=50), while MovementVelocity (max=82)
    # properly drops its tiers below 50.
    boots = engine.resolve_base("Sekhema Sandals")
    boots_state = CraftingState(base=boots, ilvl=82, rarity=ItemRarity.RARE)
    boots_elig = engine.eligible_pool(boots_state, source_pool="normal", min_mod_level=50)
    boots_by_fam: dict[str, set[int]] = {}
    for mod, _ in boots_elig:
        boots_by_fam.setdefault(mod.family_id, set()).add(mod.required_level)

    assert boots_by_fam.get("EnergyShieldRegeneration") == {48}
    assert "MovementVelocity" in boots_by_fam
    assert all(lvl >= 50 for lvl in boots_by_fam["MovementVelocity"])
    assert min(boots_by_fam["MovementVelocity"]) >= 50

    # Low-ilvl item boundary: at ilvl=30 with Greater Exalted Orb (floor=35),
    # no tier > state.ilvl=30 may leak in, and each family keeps its highest tier <= 30.
    low_state = CraftingState(base=bow, ilvl=30, rarity=ItemRarity.RARE)
    low_elig = engine.eligible_pool(low_state, source_pool="normal", min_mod_level=35)
    assert len(low_elig) > 0
    assert all(m.required_level <= 30 for m, _ in low_elig)
    low_as = [m.required_level for m, _ in low_elig if m.family_id == "IncreasedAttackSpeed"]
    expected_low_as_max = max(
        m.required_level
        for m in engine.get_mod_tiers("Bows", "normal")
        if m.family_id == "IncreasedAttackSpeed" and m.weight > 0 and m.required_level <= 30
    )
    assert set(low_as) == {expected_low_as_max}


# ---------------------------------------------------------------------------
# 2. recommend_craft_next (half-crafted items, collateral safety, stop-loss)
# ---------------------------------------------------------------------------


_HALF_CRAFTED_WAND = """Item Class: Wands
Rarity: Rare
Storm Song
Attuned Wand
--------
Item Level: 82
--------
112% increased Spell Damage
+6 to Intelligence
"""

_COMPLETED_WAND = """Item Class: Wands
Rarity: Rare
Perfect Song
Attuned Wand
--------
Item Level: 82
--------
112% increased Spell Damage
34% increased Cast Speed
"""

_BRICKED_6MOD_WAND = """Item Class: Wands
Rarity: Rare
Bricked Wand
Attuned Wand
--------
Item Level: 82
--------
15% increased Spell Damage
+15 to maximum Mana
12% increased Fire Damage
+6 to Intelligence
5% increased Cast Speed
12% increased Mana Regeneration Rate
"""

_DESECRATED_JUNK_WAND = """Item Class: Wands
Rarity: Rare
Desec Song
Attuned Wand
--------
Item Level: 82
--------
112% increased Spell Damage
+6 to Intelligence (desecrated)
"""

_FULL_SUFFIX_WAND = """Item Class: Wands
Rarity: Rare
Crowded Song
Attuned Wand
--------
Item Level: 82
--------
112% increased Spell Damage
+6 to Intelligence
12% increased Mana Regeneration Rate
25% increased Flammability Magnitude
"""

_CORRUPTED_WAND = """Item Class: Wands
Rarity: Rare
Vaaled Song
Attuned Wand
--------
Item Level: 82
--------
112% increased Spell Damage
+6 to Intelligence
--------
Corrupted
"""


def test_recommend_craft_next_half_crafted_rare_and_collateral_protection(
    engine: ModPoolEngine,
    planner: CraftingPlanner,
) -> None:
    report: CraftNextReport = recommend_craft_next(
        engine,
        planner,
        item_text=_HALF_CRAFTED_WAND,
        target_mods=["T1 Spell Damage", "T2 Increased Cast Speed"],
        base_cost_ex=5.0,
        offline_prices=True,
        protect_existing=True,
        max_options=8,
    )
    assert report.base_type == "Attuned Wand"
    assert report.base_group_slug == "Wands"
    assert report.item_level == 82
    assert report.rarity == "rare"
    assert report.prefix_count == 1
    assert report.suffix_count == 1
    assert report.open_prefixes == 2
    assert report.open_suffixes == 2
    assert len(report.matched_targets) == 1
    assert len(report.missing_targets) == 1
    assert "Spell Damage" in report.matched_targets[0]
    assert "Cast Speed" in report.missing_targets[0]

    assert 1 <= len(report.options) <= 8
    assert report.recommended_option is not None
    assert report.recommended_option == report.options[0]
    # Top recommended moves must protect the already-hit T1 Spell Damage (0% collateral)
    assert report.recommended_option.collateral_brick_prob == 0.0
    for opt in report.options:
        assert opt.action_cost_ex > 0.0
        assert opt.hit_probability > 0.0
        assert "homogenis" not in opt.action_label.lower()
        assert "recombinat" not in opt.action_label.lower()

    assert report.stop_loss_verdict == "continue"
    assert report.estimated_remaining_cost_ex is not None
    assert report.fresh_craft_cost_ex is not None
    assert report.estimated_remaining_cost_ex < report.fresh_craft_cost_ex
    assert report.stop_loss_rationale


def test_recommend_craft_next_collateral_safety_on_full_suffix_and_desecrated_items(
    engine: ModPoolEngine,
    planner: CraftingPlanner,
) -> None:
    # 3/3 suffixes full + protected T1 Spell Damage prefix (req=80) + low-ilvl junk Int (req=1):
    # Safe 0%-collateral moves (Dextral Erasure / Whittling / Dextral Crystallisation / Annul)
    # must strictly outrank collateral-risking bare Chaos Orb when protect_existing=True.
    full_rep = recommend_craft_next(
        engine,
        planner,
        item_text=_FULL_SUFFIX_WAND,
        target_mods=["T1 Spell Damage", "T1 Increased Cast Speed"],
        offline_prices=True,
        protect_existing=True,
        max_options=25,
    )
    assert full_rep.open_suffixes == 0
    assert full_rep.options
    assert full_rep.options[0].collateral_brick_prob == 0.0

    # Verify ordering invariant: once a collateral_brick_prob > 0 option appears, no 0%-collateral
    # option may appear after it.
    seen_risky = False
    for opt in full_rep.options:
        if opt.collateral_brick_prob > 0.0:
            seen_risky = True
        else:
            assert not seen_risky, f"Safe option {opt.action_label} ranked behind a risky move"

    # Item with a junk Desecrated modifier exposes Omen of Light + Annul with 0% collateral
    desec_rep = recommend_craft_next(
        engine,
        planner,
        item_text=_DESECRATED_JUNK_WAND,
        target_mods=["T1 Spell Damage", "T1 Increased Cast Speed"],
        offline_prices=True,
        protect_existing=True,
        max_options=30,
    )
    assert desec_rep.has_desecrated is True
    light_opts = [o for o in desec_rep.options if o.omen_name == "Omen of Light"]
    assert len(light_opts) == 1
    assert light_opts[0].lever_name == "Orb of Annulment"
    assert light_opts[0].collateral_brick_prob == 0.0
    assert light_opts[0].hit_probability == pytest.approx(1.0)


def test_recommend_craft_next_already_complete_and_stop_loss_verdicts(
    engine: ModPoolEngine,
    planner: CraftingPlanner,
) -> None:
    # 1. already_complete when all targets are already hit
    done_rep = recommend_craft_next(
        engine,
        planner,
        item_text=_COMPLETED_WAND,
        target_mods=["T1 Spell Damage", "T2 Increased Cast Speed"],
        offline_prices=True,
    )
    assert done_rep.stop_loss_verdict == "already_complete"
    assert len(done_rep.matched_targets) == 2
    assert done_rep.missing_targets == []
    assert done_rep.options == []
    assert done_rep.recommended_option is None
    assert done_rep.estimated_remaining_cost_ex == 0.0

    # 2. buy_finished when market price undercuts both remaining cost and fresh craft cost
    buy_rep = recommend_craft_next(
        engine,
        planner,
        item_text=_HALF_CRAFTED_WAND,
        target_mods=["T1 Spell Damage", "T2 Increased Cast Speed"],
        buy_price_ex=15.0,
        base_cost_ex=5.0,
        offline_prices=True,
    )
    assert buy_rep.stop_loss_verdict == "buy_finished"
    assert buy_rep.buy_price_ex == 15.0
    assert buy_rep.estimated_remaining_cost_ex is not None
    assert buy_rep.estimated_remaining_cost_ex > 15.0

    # 3. sell_or_restart when bricked 6-mod rare is far more expensive to fix than restarting
    brick_rep = recommend_craft_next(
        engine,
        planner,
        item_text=_BRICKED_6MOD_WAND,
        target_mods=["T2 Spell Damage"],
        base_cost_ex=2.0,
        offline_prices=True,
    )
    assert brick_rep.stop_loss_verdict == "sell_or_restart"
    assert brick_rep.estimated_remaining_cost_ex is not None
    assert brick_rep.fresh_craft_cost_ex is not None
    assert brick_rep.estimated_remaining_cost_ex > brick_rep.fresh_craft_cost_ex

    # 4. Corrupted incomplete item cannot be modified -> sell_or_restart (or buy_finished)
    corr_rep = recommend_craft_next(
        engine,
        planner,
        item_text=_CORRUPTED_WAND,
        target_mods=["T1 Spell Damage", "T2 Increased Cast Speed"],
        offline_prices=True,
    )
    assert corr_rep.stop_loss_verdict == "sell_or_restart"
    assert corr_rep.options == []
    assert corr_rep.estimated_remaining_cost_ex is None

    # 5. Active-patch guard blocks removed levers
    with pytest.raises(RemovedLeverError):
        recommend_craft_next(
            engine,
            planner,
            item_text=_HALF_CRAFTED_WAND,
            target_mods=["Omen of Homogenising Exaltation"],
            offline_prices=True,
        )


# ---------------------------------------------------------------------------
# 3. find_craft_sweetspot (real SQLite breakpoints & dilution analysis)
# ---------------------------------------------------------------------------


def test_find_craft_sweetspot_vile_robe_and_amethyst_ring_real_sqlite(
    engine: ModPoolEngine,
) -> None:
    robe_rep: CraftSweetspotReport = find_craft_sweetspot(
        engine,
        base="Vile Robe",
        target_mods=["T1 increased Energy Shield"],
        lever_name="Exalted Orb",
    )
    assert robe_rep.base_group_slug == "Body_Armours_int"
    assert robe_rep.affix_sides_evaluated == [AffixSide.PREFIX]
    assert robe_rep.unlock_ilvl == 75
    assert robe_rep.optimal_ilvl <= 84
    assert robe_rep.optimal_ilvl == 75
    assert len(robe_rep.breakpoints) >= 4

    # Strictly monotonically increasing breakpoint ilvls & required anchors present
    bp_ilvls = [bp.ilvl for bp in robe_rep.breakpoints]
    assert bp_ilvls == sorted(set(bp_ilvls))
    for anchor in (75, 81, 82, 84):
        assert anchor in bp_ilvls

    # Verify exact probability match vs direct ModPoolEngine.eligible_pool at optimal, 82, 84
    robe_base = engine.resolve_base("Vile Robe")
    t_spec = engine.resolve_target("Body_Armours_int", "T1 increased Energy Shield", ilvl=84)
    t_ids = {
        e.mod_id for e in t_spec.matching_entries if e.source_pool == "normal" and e.weight > 0
    }
    probs_direct: dict[int, float] = {}
    for lvl in (robe_rep.optimal_ilvl, 82, 84):
        st = CraftingState(base=robe_base, ilvl=lvl, rarity=ItemRarity.RARE)
        elig = engine.eligible_pool(
            st,
            source_pool="normal",
            target_rarity=ItemRarity.RARE,
            side_constraint=AffixSide.PREFIX,
        )
        probs_direct[lvl] = sum(w for m, w in elig if m.mod_id in t_ids) / sum(w for _, w in elig)

    assert robe_rep.optimal_hit_probability_pct == pytest.approx(
        probs_direct[robe_rep.optimal_ilvl] * 100.0, abs=1e-3
    )
    expected_imp82 = ((probs_direct[75] - probs_direct[82]) / probs_direct[82]) * 100.0
    expected_imp84 = ((probs_direct[75] - probs_direct[84]) / probs_direct[84]) * 100.0
    assert robe_rep.improvement_vs_ilvl82_pct == pytest.approx(expected_imp82, abs=0.02)
    assert robe_rep.improvement_vs_ilvl84_pct == pytest.approx(expected_imp84, abs=0.02)
    assert robe_rep.improvement_vs_ilvl82_pct is not None and robe_rep.improvement_vs_ilvl82_pct > 0
    assert len(robe_rep.dilution_traps_avoided) > 0
    assert all(t.unlock_ilvl > robe_rep.optimal_ilvl for t in robe_rep.dilution_traps_avoided)

    # Multi-side sweetspot on Amethyst Ring (prefix + suffix)
    ring_rep = find_craft_sweetspot(
        engine,
        base="Amethyst Ring",
        target_mods=["T1 Physical Damage", "T1 Cast Speed"],
        lever_name="Exalted Orb",
    )
    assert ring_rep.base_group_slug == "Rings"
    assert set(ring_rep.affix_sides_evaluated) == {AffixSide.PREFIX, AffixSide.SUFFIX}
    assert ring_rep.unlock_ilvl == 75
    assert ring_rep.optimal_ilvl == 75
    assert ring_rep.improvement_vs_ilvl82_pct is not None and ring_rep.improvement_vs_ilvl82_pct > 0
    assert ring_rep.improvement_vs_ilvl84_pct is not None and ring_rep.improvement_vs_ilvl84_pct > 0
    avoided_fams = {t.family_id for t in ring_rep.dilution_traps_avoided}
    assert {"ColdResistance", "FireResistance", "LightningResistance"} <= avoided_fams


def test_find_craft_sweetspot_gemini_bow_exemption_and_unlock_validation(
    engine: ModPoolEngine,
) -> None:
    # Gemini Bow with Perfect Exalted Orb (floor=50) targeting low-cap T1 Attack Speed (max=37):
    # Mod-family exemption keeps Attack Speed rollable and reveals the true non-trivial optimum.
    bow_as = find_craft_sweetspot(
        engine,
        base="Gemini Bow",
        target_mods=["T1 Attack Speed"],
        lever_name="Perfect Exalted Orb",
    )
    assert bow_as.base_group_slug == "Bows"
    assert bow_as.lever_min_mod_level_floor == 50
    assert bow_as.unlock_ilvl == 37
    assert bow_as.unlock_ilvl <= bow_as.optimal_ilvl <= 84
    assert bow_as.optimal_hit_probability_pct > 0.0
    assert bow_as.improvement_vs_ilvl82_pct is not None and bow_as.improvement_vs_ilvl82_pct > 0.0
    assert bow_as.improvement_vs_ilvl84_pct is not None and bow_as.improvement_vs_ilvl84_pct > 0.0
    assert len(bow_as.breakpoints) >= 10
    assert [bp.ilvl for bp in bow_as.breakpoints] == sorted({bp.ilvl for bp in bow_as.breakpoints})

    # Tie breaking favors lowest ilvl when ilvl 82 and ilvl 84 have identical pools
    bow_phys = find_craft_sweetspot(
        engine,
        base="Gemini Bow",
        target_mods=["T1 Physical Damage"],
        lever_name="Exalted Orb",
    )
    assert bow_phys.unlock_ilvl == 82
    assert bow_phys.optimal_ilvl == 82
    assert bow_phys.improvement_vs_ilvl82_pct == 0.0
    assert bow_phys.improvement_vs_ilvl84_pct == 0.0

    # Monotonic unlock validation: max_ilvl below required unlock level must fail cleanly
    with pytest.raises(ValueError, match="exceeding max_ilvl"):
        find_craft_sweetspot(
            engine,
            base="Gemini Bow",
            target_mods=["T1 Physical Damage"],
            max_ilvl=70,
        )

    with pytest.raises(ValueError, match="max_ilvl"):
        find_craft_sweetspot(
            engine,
            base="Vile Robe",
            target_mods=["T1 increased Energy Shield"],
            min_ilvl=85,
            max_ilvl=84,
        )

    with pytest.raises(RemovedLeverError):
        find_craft_sweetspot(
            engine,
            base="Vile Robe",
            target_mods=["T1 increased Energy Shield"],
            lever_name="Omen of Homogenising Exaltation",
        )

    with pytest.raises(ValueError, match="weighted pool-rolling"):
        find_craft_sweetspot(
            engine,
            base="Vile Robe",
            target_mods=["T1 increased Energy Shield"],
            lever_name="Greater Essence of Sorcery",
        )


def test_bellman_mdp_bow_cases_unified_craft_next_and_essence_warning(
    engine: ModPoolEngine,
    planner: CraftingPlanner,
) -> None:
    import time

    # 1. Gemini Bow Cold + T3 Crit: exact Bellman rolls T1 Cold first then finishes via
    # Greater Essence of Seeking at p=1.0 (~20.88 Ex, p50 ~15.6 Ex, NOT 41,058+ Ex!) in <50ms.
    engine.get_mod_tiers("Bows")
    t0 = time.perf_counter()
    bow_plan = planner.plan_craft(
        base="Gemini Bow",
        ilvl=82,
        target_mods=["ColdDamage", "t3 CriticalStrikeChanceIncrease"],
        n_sims=1000,
        seed=42,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert bow_plan.expected_cost_exalted < 30.0
    assert bow_plan.p50_cost_exalted < 25.0
    assert elapsed_ms < 50.0, f"plan_craft took {elapsed_ms:.1f} ms (budget < 50 ms)"
    assert any(
        s.recommended_action == "Greater Essence of Seeking" and s.transition_probability == 1.0
        for s in bow_plan.policy_steps
    )

    bow_magic_cold = """Item Class: Bows
Rarity: Magic
Frostbite Gemini Bow
--------
Item Level: 82
--------
Adds 75 to 115 Cold Damage
"""

    # 2. 1-mod Magic T1 Cold Gemini Bow -> t3 CriticalStrikeChanceIncrease:
    # craft_next ranks Greater Essence of Seeking #1 ahead of Orb of Augmentation,
    # explicitly pricing Augmentation's miss/block cost, and agrees 100% with plan_craft!
    rep_t3 = recommend_craft_next(
        engine,
        planner,
        item_text=bow_magic_cold,
        target_mods=["t3 CriticalStrikeChanceIncrease"],
        offline_prices=True,
    )
    assert rep_t3.stop_loss_verdict == "continue"
    assert rep_t3.recommended_option is not None
    assert rep_t3.recommended_option.lever_name == "Greater Essence of Seeking"
    assert rep_t3.recommended_option.hit_probability == pytest.approx(1.0)
    assert rep_t3.recommended_option.miss_cost_ex == pytest.approx(0.0)
    assert rep_t3.recommended_option.expected_total_cost_ex == pytest.approx(3.5, abs=0.01)

    aug_t3 = next(o for o in rep_t3.options if o.lever_name == "Orb of Augmentation")
    assert aug_t3.miss_cost_ex is not None and aug_t3.miss_cost_ex > 0.0
    assert aug_t3.expected_total_cost_ex is not None
    assert rep_t3.recommended_option.expected_total_cost_ex < aug_t3.expected_total_cost_ex

    # 3. 1-mod Magic T1 Cold Gemini Bow -> unqualified CriticalStrikeChanceIncrease (defaults <=T1):
    # craft_next ranks Perfect/Greater Orb of Augmentation ahead of basic Orb of Augmentation
    # once reacquisition/miss cost is priced, AND emits the T3 Greater Essence of Seeking warning!
    rep_t1 = recommend_craft_next(
        engine,
        planner,
        item_text=bow_magic_cold,
        target_mods=["CriticalStrikeChanceIncrease"],
        offline_prices=True,
    )
    assert rep_t1.stop_loss_verdict == "continue"
    assert rep_t1.recommended_option is not None
    assert rep_t1.recommended_option.lever_name in (
        "Perfect Orb of Augmentation",
        "Greater Orb of Augmentation",
    )
    opt_names = [o.lever_name for o in rep_t1.options]
    assert opt_names.index("Perfect Orb of Augmentation") < opt_names.index("Orb of Augmentation")
    assert opt_names.index("Greater Orb of Augmentation") < opt_names.index("Orb of Augmentation")
    assert any("Greater Essence of Seeking" in w and "T3" in w for w in rep_t1.warnings)

    # plan_craft also surfaces the T3 Greater Essence of Seeking warning on unqualified Bow Crit
    bow_t1_plan = planner.plan_craft(
        base="Gemini Bow",
        ilvl=82,
        target_mods=["ColdDamage", "CriticalStrikeChanceIncrease"],
        n_sims=500,
        seed=42,
    )
    assert any("Greater Essence of Seeking" in w and "T3" in w for w in bow_t1_plan.warnings)


def test_next_step_cold_import_and_spdx_header() -> None:
    proc = subprocess.run(
        [sys.executable, "-c", "import poe2brain.crafting.next_step"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Cold import failed: {proc.stderr}"

    next_step_path = (
        Path(__file__).resolve().parent.parent / "src" / "poe2brain" / "crafting" / "next_step.py"
    )
    lines = next_step_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# SPDX-License-Identifier: GPL-3.0-only"
    assert lines[1] == (
        "# Copyright (C) 2026 lifan-builds. poe2brain; "
        "Section 7 attribution terms in ATTRIBUTION.md."
    )
