# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re

import pytest

from poe2brain.knowledge.tablet import (
    ALL_TABLET_SLUGS,
    POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
    POE2_STASH_REGEX_MAX_CHARS,
    TABLET_REGEX_PRESET_SPECS,
    TabletInspectReport,
    TabletPlanReport,
    TabletRegexReport,
    compile_tablet_regex,
    inspect_tablet,
    plan_tablets,
    resolve_tablet_goal,
    resolve_tablet_slug,
    run_tablet_tool,
)
from poe2brain.knowledge.waystone_regex import _render_roll_endpoints

BREACH_RARE_JACKPOT_CLIPBOARD = """Item Class: Tablet
Rarity: Rare
Planar Challenge
Breach Precursor Tablet
--------
Item Level: 82
--------
Adds an Otherworldy Breach to a Map
10 uses remaining
--------
7% increased Pack Size in Map
33% increased number of Rare Monsters
56% increased Quantity of Wombgifts found in Map
54% increased Quantity of Hiveblood found in Map
--------
Can be used in a personal Map Device to add modifiers to a Map.
"""

BREACH_MAGIC_OPEN_SUFFIX_CLIPBOARD = """Item Class: Tablet
Rarity: Magic
Breeding Breach Tablet
--------
Item Level: 80
--------
Adds an Otherworldy Breach to a Map
10 uses remaining
--------
6% increased Pack Size in Map
"""

BREACH_MAGIC_JUNK_CLIPBOARD = """Item Class: Tablet
Rarity: Magic
Bountiful Breach Tablet of the Exile
--------
Item Level: 80
--------
Adds an Otherworldy Breach to a Map
10 uses remaining
--------
28% increased Gold found in Map
80% increased chance to contain Rogue Exiles
"""

DELIRIUM_CORRUPTED_ADVANCED_CLIPBOARD = """Item Class: Tablet
Rarity: Rare
Planar Challenge
Delirium Precursor Tablet
--------
Item Level: 84
--------
{ Implicit Modifier }
Adds a Mirror of Delirium to a Map
2 uses remaining
--------
{ Prefix Modifier "Breeding" }
7(5-7)% increased Pack Size in Map
{ Suffix Modifier "of the Simulacrum" (Tier: 1) }
28(15-30)% increased Stack size of Simulacrum Splinters found in Map
--------
Can be used in a personal Map Device to add modifiers to a Map.
--------
Corrupted
"""

RITUAL_NORMAL_CLIPBOARD = """Item Class: Tablet
Rarity: Normal
Ritual Tablet
--------
Item Level: 80
--------
Adds Ritual Altars to a Map
10 uses remaining
"""


@pytest.mark.parametrize(
    ("query", "expected_slug"),
    [
        ("breach", "Breach_Tablet"),
        ("裂隙", "Breach_Tablet"),
        ("裂痕碑牌", "Breach_Tablet"),
        ("delirium", "Delirium_Tablet"),
        ("惊悸", "Delirium_Tablet"),
        ("迷雾", "Delirium_Tablet"),
        ("谵妄碑牌", "Delirium_Tablet"),
        ("expedition", "Expedition_Tablet"),
        ("探险", "Expedition_Tablet"),
        ("炸坟", "Expedition_Tablet"),
        ("ritual", "Ritual_Tablet"),
        ("祭坛", "Ritual_Tablet"),
        ("仪式", "Ritual_Tablet"),
        ("祭祀碑牌", "Ritual_Tablet"),
        ("irradiated", "Irradiated_Tablet"),
        ("辐射", "Irradiated_Tablet"),
        ("辐照碑牌", "Irradiated_Tablet"),
        ("overseer", "Overseer_Tablet"),
        ("首领", "Overseer_Tablet"),
        ("监督者", "Overseer_Tablet"),
        ("总督碑牌", "Overseer_Tablet"),
        ("abyss", "Abyss_Tablet"),
        ("深渊", "Abyss_Tablet"),
        ("temple", "Temple_Tablet"),
        ("神庙", "Temple_Tablet"),
    ],
)
def test_all_8_tablets_resolve_en_and_zh_aliases(query: str, expected_slug: str) -> None:
    assert resolve_tablet_slug(query) == expected_slug


def test_inspect_all_8_tablets_sqlite_pools_exclude_corrupted_and_sum_to_100() -> None:
    assert len(ALL_TABLET_SLUGS) == 8

    for slug in ALL_TABLET_SLUGS:
        report = inspect_tablet(slug)
        assert report.base_group_slug == slug
        assert report.item_class == "TowerAugmentation"
        assert report.max_prefixes == 2
        assert report.max_suffixes == 2
        assert report.default_uses == 10
        assert report.prefix_pool_count == len(report.prefixes) > 0
        assert report.suffix_pool_count == len(report.suffixes) > 0
        assert report.excluded_corrupted_mod_count > 0

        # Ensure corrupted jewel mods are completely excluded
        all_mods = [*report.prefixes, *report.suffixes]
        assert all(m.affix_side in ("prefix", "suffix") for m in all_mods)
        assert all(not m.mod_id.startswith("CorruptionUpgradeJewel") for m in all_mods)
        assert all("Resistance" not in m.stat_text for m in all_mods)
        assert all(m.value_tags for m in all_mods)

        # Prefix and suffix roll probabilities each sum to ~100%
        prefix_prob_sum = sum(m.roll_probability_pct for m in report.prefixes)
        suffix_prob_sum = sum(m.roll_probability_pct for m in report.suffixes)
        assert prefix_prob_sum == pytest.approx(100.0, abs=0.05)
        assert suffix_prob_sum == pytest.approx(100.0, abs=0.05)

        # Verify no raw zero-value placeholder lines leak into stat_text
        for m in all_mods:
            for ln in m.stat_text.splitlines():
                assert not ln.startswith("% ")


def test_inspect_tablet_breach_clipboard_evaluation_and_verdicts() -> None:
    # 1. Rare 2P+2S Breach jackpot -> sell_high_value
    jackpot = inspect_tablet(item_text=BREACH_RARE_JACKPOT_CLIPBOARD)
    assert jackpot.base_group_slug == "Breach_Tablet"
    ev = jackpot.item_evaluation
    assert ev is not None
    assert ev.rarity == "rare"
    assert ev.uses_remaining == 10
    assert ev.corrupted is False
    assert ev.can_modify is True
    assert ev.prefix_count == 2
    assert ev.suffix_count == 2
    assert ev.open_prefix_slots == 0
    assert ev.open_suffix_slots == 0
    assert ev.unmatched_explicit_lines == []
    assert ev.verdict == "sell_high_value"
    assert ev.score >= 85.0
    matched_ids = {m.mod_id for m in ev.matched_mods if m.matched}
    assert matched_ids == {
        "TowerPackSizeIncrease1",
        "TowerRarePackIncrease1",
        "TowerBreachWombgiftQuantity",
        "TowerBreachHivebloodQuantity",
    }

    # 2. Magic 1P+0S Breach -> keep + open suffix slot flagged
    open_magic = inspect_tablet(item_text=BREACH_MAGIC_OPEN_SUFFIX_CLIPBOARD)
    ev_m = open_magic.item_evaluation
    assert ev_m is not None
    assert ev_m.rarity == "magic"
    assert ev_m.max_prefixes_for_rarity == 1
    assert ev_m.max_suffixes_for_rarity == 1
    assert ev_m.prefix_count == 1
    assert ev_m.suffix_count == 0
    assert ev_m.open_prefix_slots == 0
    assert ev_m.open_suffix_slots == 1
    assert ev_m.verdict == "keep"
    assert any("Augmentation" in h for h in ev_m.action_hints)

    # 3. Magic junk Breach -> reroll
    junk = inspect_tablet(item_text=BREACH_MAGIC_JUNK_CLIPBOARD)
    ev_j = junk.item_evaluation
    assert ev_j is not None
    assert ev_j.verdict == "reroll"
    assert ev_j.score < 30.0

    # 4. Corrupted Delirium Ctrl+Alt+C with 2 uses remaining -> corrupted + keep (not sell)
    corr = inspect_tablet(item_text=DELIRIUM_CORRUPTED_ADVANCED_CLIPBOARD)
    assert corr.base_group_slug == "Delirium_Tablet"
    ev_c = corr.item_evaluation
    assert ev_c is not None
    assert ev_c.corrupted is True
    assert ev_c.can_modify is False
    assert ev_c.uses_remaining == 2
    assert ev_c.verdict == "keep"
    assert any("Corrupted" in h for h in ev_c.action_hints)

    # 5. Normal Ritual tablet (0 explicit mods; implicit line NOT misclassified as explicit)
    norm = inspect_tablet(item_text=RITUAL_NORMAL_CLIPBOARD)
    assert norm.base_group_slug == "Ritual_Tablet"
    ev_n = norm.item_evaluation
    assert ev_n is not None
    assert ev_n.rarity == "normal"
    assert ev_n.uses_remaining == 10
    assert ev_n.matched_mods == []
    assert ev_n.unmatched_explicit_lines == []
    assert ev_n.verdict == "reroll"


def test_inspect_tablet_both_args_and_error_handling() -> None:
    rep = inspect_tablet("breach", item_text=BREACH_RARE_JACKPOT_CLIPBOARD)
    assert rep.base_group_slug == "Breach_Tablet"
    assert rep.item_evaluation is not None

    with pytest.raises(ValueError, match="Provide either"):
        inspect_tablet()

    with pytest.raises(ValueError, match="Unknown Precursor Tablet"):
        inspect_tablet("not_a_real_tablet")


@pytest.mark.parametrize(
    ("goal", "expected_primary_slug"),
    [
        ("breach", "Breach_Tablet"),
        ("ritual", "Ritual_Tablet"),
        ("boss_rush", "Overseer_Tablet"),
        ("currency", "Irradiated_Tablet"),
        ("expedition", "Expedition_Tablet"),
        ("ssf", "Expedition_Tablet"),
        ("delirium", "Delirium_Tablet"),
        ("abyss", "Abyss_Tablet"),
        ("temple", "Temple_Tablet"),
        ("xp", "Irradiated_Tablet"),
    ],
)
def test_plan_tablets_goals_exact_sqlite_odds_and_stash_regex(
    goal: str,
    expected_primary_slug: str,
) -> None:
    plan = plan_tablets(goal=goal, slots=3, budget="mid")
    assert plan.goal == goal
    assert plan.effective_slots == 3
    assert len(plan.slots) == 3
    assert plan.slots[0].base_group_slug == expected_primary_slug

    # Verify stash_regex meets PoE2 50-char limit with 0 false negatives
    assert plan.stash_regex.within_client_limit is True
    assert plan.stash_regex.char_length <= POE2_STASH_REGEX_MAX_CHARS
    assert plan.stash_regex.false_negatives == 0

    # Verify every slot's target mods exist verbatim in SQLite and odds math is exact
    for idx, sp in enumerate(plan.slots, start=1):
        assert sp.slot == idx
        assert sp.target_prefixes
        assert sp.target_suffixes
        assert sp.slot_regex.within_client_limit is True
        assert sp.slot_regex.char_length <= POE2_STASH_REGEX_MAX_CHARS
        assert sp.slot_regex.false_negatives == 0

        inspected = inspect_tablet(sp.base_group_slug)
        sql_p_by_id = {m.mod_id: m for m in inspected.prefixes}
        sql_s_by_id = {m.mod_id: m for m in inspected.suffixes}

        for tp in sp.target_prefixes:
            assert tp.mod_id in sql_p_by_id
            assert tp.stat_text == sql_p_by_id[tp.mod_id].stat_text
            expected_p_pct = round(100.0 * tp.weight / inspected.prefix_total_weight, 4)
            assert tp.roll_probability_pct == expected_p_pct

        for ts in sp.target_suffixes:
            assert ts.mod_id in sql_s_by_id
            assert ts.stat_text == sql_s_by_id[ts.mod_id].stat_text
            expected_s_pct = round(100.0 * ts.weight / inspected.suffix_total_weight, 4)
            assert ts.roll_probability_pct == expected_s_pct

        p_side = sum(m.weight for m in sp.target_prefixes) / inspected.prefix_total_weight
        s_side = sum(m.weight for m in sp.target_suffixes) / inspected.suffix_total_weight
        assert sp.any_target_prefix_probability_pct == pytest.approx(100.0 * p_side, abs=1e-3)
        assert sp.any_target_suffix_probability_pct == pytest.approx(100.0 * s_side, abs=1e-3)
        assert sp.combined_1p1s_probability_pct == pytest.approx(100.0 * p_side * s_side, abs=1e-3)
        assert sp.expected_rolls_1p1s == pytest.approx(1.0 / (p_side * s_side), abs=0.02)
        assert sp.combined_2p2s_at_least_one_each_pct > sp.combined_1p1s_probability_pct

    # Map Device 0.5.5 rule must be present
    assert any("Map Device" in note for note in plan.map_device_notes)


def test_plan_tablets_slots_clamping_zh_goals_budgets_and_avoid() -> None:
    # slots=1..3 exact
    for n_slots in (1, 2, 3):
        p = plan_tablets("breach", slots=n_slots)
        assert p.effective_slots == n_slots
        assert len(p.slots) == n_slots
        assert p.warnings == []

    # slots=5 clamped to 3 with explicit warning
    clamped_hi = plan_tablets("breach", slots=5)
    assert clamped_hi.requested_slots == 5
    assert clamped_hi.effective_slots == POE2_MAP_DEVICE_MAX_TABLET_SLOTS
    assert len(clamped_hi.slots) == 3
    assert any("clamped to 3" in w for w in clamped_hi.warnings)

    # slots=0 clamped to 1 with explicit warning
    clamped_lo = plan_tablets("breach", slots=0)
    assert clamped_lo.effective_slots == 1
    assert len(clamped_lo.slots) == 1
    assert any("clamped to 1" in w for w in clamped_lo.warnings)

    # Chinese goal aliases
    for zh_goal, expected_goal in (
        ("通货", "currency"),
        ("裂隙", "breach"),
        ("迷雾", "delirium"),
        ("探险", "expedition"),
        ("祭坛", "ritual"),
        ("打boss", "boss_rush"),
        ("深渊", "abyss"),
        ("神庙", "temple"),
        ("升级", "xp"),
    ):
        assert resolve_tablet_goal(zh_goal) == expected_goal

    zh_plan = plan_tablets("祭坛", slots=2, budget="juice")
    assert zh_plan.goal == "ritual"
    assert zh_plan.slots[0].target_rarity == "Rare (2P+2S)"
    assert any("Sacred Bloom" in n for n in zh_plan.atlas_synergy_notes)

    # Budget ordering: starter has higher 1P+1S hit probability than juice
    starter_p = plan_tablets("currency", slots=3, budget="starter")
    juice_p = plan_tablets("currency", slots=3, budget="juice")
    assert (
        starter_p.slots[0].combined_1p1s_probability_pct
        > juice_p.slots[0].combined_1p1s_probability_pct
    )

    # avoid_mechanics filters out avoided tablets (EN & ZH)
    avoided = plan_tablets("currency", slots=3, avoid_mechanics=["ritual", "裂隙"])
    planned_slugs = {s.base_group_slug for s in avoided.slots}
    assert "Ritual_Tablet" not in planned_slugs
    assert "Breach_Tablet" not in planned_slugs
    assert len(avoided.slots) == 3
    assert "Ritual Tablet" in avoided.avoided_mechanics
    assert "Breach Tablet" in avoided.avoided_mechanics


@pytest.mark.parametrize("preset_name", list(TABLET_REGEX_PRESET_SPECS))
def test_compile_tablet_regex_all_7_presets_under_50_chars_zero_fn(preset_name: str) -> None:
    report = compile_tablet_regex(preset=preset_name)
    assert report.preset == preset_name
    assert report.within_client_limit is True
    assert report.char_length <= POE2_STASH_REGEX_MAX_CHARS
    assert report.want_regex.char_length <= POE2_STASH_REGEX_MAX_CHARS
    assert report.false_negatives == 0
    assert report.false_positives == 0
    assert report.matched_want_mods

    # Independently verify compiled regex matches every matched SQLite mod's rendered endpoints
    inner = report.want_regex.regex.strip('"')
    cre = re.compile(inner, re.I)
    for mod in report.matched_want_mods:
        lo_s, hi_s = _render_roll_endpoints(mod.stat_text)
        assert cre.search(lo_s) is not None, f"{inner!r} missed {lo_s!r}"
        assert cre.search(hi_s) is not None, f"{inner!r} missed {hi_s!r}"


def test_compile_tablet_regex_custom_en_zh_want_and_avoid() -> None:
    # EN custom want + avoid on Breach Tablet
    rep_en = compile_tablet_regex(
        tablets=["breach"],
        want=["Wombgifts", "Hiveblood", "Pack Size"],
        avoid=["Gold", "Rogue Exiles"],
    )
    assert rep_en.tablets == ["Breach Tablet"]
    assert rep_en.within_client_limit is True
    assert rep_en.want_regex.char_length <= POE2_STASH_REGEX_MAX_CHARS
    assert rep_en.want_regex.false_negatives == 0
    assert rep_en.avoid_regex is not None
    assert rep_en.avoid_regex.regex.startswith('!"')
    assert rep_en.avoid_regex.char_length <= POE2_STASH_REGEX_MAX_CHARS
    assert rep_en.avoid_regex.false_negatives == 0
    assert rep_en.matched_want_mods
    assert rep_en.matched_avoid_mods

    # Verify avoid_regex inner pattern hits avoided mods and skips wanted mods
    avoid_inner = rep_en.avoid_regex.regex[2:-1]
    avoid_re = re.compile(avoid_inner, re.I)
    for mod in rep_en.matched_avoid_mods:
        lo_s, _ = _render_roll_endpoints(mod.stat_text)
        assert avoid_re.search(lo_s) is not None
    for mod in rep_en.matched_want_mods:
        lo_s, _ = _render_roll_endpoints(mod.stat_text)
        assert avoid_re.search(lo_s) is None

    # ZH custom want + avoid on Ritual Tablet
    rep_zh = compile_tablet_regex(
        tablets=["祭坛"],
        want=["预兆", "重掷"],
        avoid=["金币", "流放者"],
    )
    assert rep_zh.tablets == ["Ritual Tablet"]
    assert rep_zh.within_client_limit is True
    assert rep_zh.false_negatives == 0
    assert rep_zh.avoid_regex is not None
    assert rep_zh.combined_regex is not None
    assert len(rep_zh.combined_regex) <= POE2_STASH_REGEX_MAX_CHARS

    # All-8-tablets default scope when `tablets=None`
    rep_all = compile_tablet_regex(want=["Pack Size", "Waystones"])
    assert len(rep_all.tablets) == 8
    assert rep_all.within_client_limit is True
    assert rep_all.false_negatives == 0


def test_run_tablet_tool_unified_entrypoint_modes() -> None:
    plan_res = run_tablet_tool("plan", goal="currency", slots=3, budget="mid")
    assert isinstance(plan_res, TabletPlanReport)
    assert plan_res.model_dump(mode="json")["goal"] == "currency"

    inspect_res = run_tablet_tool("inspect", tablet="裂隙", item_text=BREACH_RARE_JACKPOT_CLIPBOARD)
    assert isinstance(inspect_res, TabletInspectReport)
    assert inspect_res.item_evaluation is not None
    assert inspect_res.item_evaluation.verdict == "sell_high_value"

    regex_res = run_tablet_tool("regex", tablets="breach,ritual", want="Pack Size")
    assert isinstance(regex_res, TabletRegexReport)
    assert regex_res.within_client_limit is True


def test_tablet_audit_regressions_currencies_boss_suffix_presets_and_combined_len(
    tmp_path,
) -> None:
    import shutil

    from poe2brain.config import get_gamedata_db_path
    from poe2brain.knowledge.tablet import _CATALOG_CACHE, get_tablet_catalog

    # 1. Magic & Rare reroll hints must never hallucinate PoE1 Alteration or full Chaos reroll
    magic_junk = inspect_tablet(item_text=BREACH_MAGIC_JUNK_CLIPBOARD)
    assert magic_junk.item_evaluation is not None
    magic_hints = " ".join(magic_junk.item_evaluation.action_hints)
    assert "Alteration" not in magic_hints
    assert "Orb of Alchemy" in magic_hints

    rare_junk_clipboard = """Item Class: Tablet
Rarity: Rare
Dull Stone
Breach Precursor Tablet
--------
Item Level: 80
--------
Adds an Otherworldy Breach to a Map
10 uses remaining
--------
28% increased Gold found in Map
Map is inhabited by 1 additional Rogue Exiles
Map has 80% increased chance to contain Rogue Exiles
Map has 75% increased chance to contain Shrines
"""
    rare_junk = inspect_tablet(item_text=rare_junk_clipboard)
    assert rare_junk.item_evaluation is not None
    assert rare_junk.item_evaluation.verdict == "reroll"
    rare_hints = " ".join(rare_junk.item_evaluation.action_hints)
    assert "Chaos-reroll" not in rare_hints
    assert "swap 1 random mod with a Chaos Orb" in rare_hints

    # 2. 'Precursor Tablet of the Boss' & magic suffix variants resolve to Irradiated, NOT Overseer
    for irrad_name in (
        "Precursor Tablet of the Boss",
        "Breeding Precursor Tablet of the Boss",
        "Precursor Tablet of the Simulacrum",
    ):
        assert resolve_tablet_slug(irrad_name) == "Irradiated_Tablet"

    boss_suffix_clipboard = """Item Class: Tablet
Rarity: Magic
Precursor Tablet of the Boss
--------
Item Level: 79
--------
10 uses remaining
"""
    insp_irrad = inspect_tablet(item_text=boss_suffix_clipboard)
    assert insp_irrad.base_group_slug == "Irradiated_Tablet"
    assert resolve_tablet_slug("Overseer Precursor Tablet of the Exile") == "Overseer_Tablet"

    # 3. Incompatible (tablets, preset) combos raise ValueError cleanly
    with pytest.raises(ValueError, match="incompatible"):
        compile_tablet_regex(tablets=["breach"], preset="ritual_nameless")
    with pytest.raises(ValueError, match="incompatible"):
        compile_tablet_regex(tablets=["ritual"], preset="breach_juice")

    compat = compile_tablet_regex(tablets=["breach", "irradiated"], preset="breach_juice")
    assert compat.preset == "breach_juice"

    # 4. report.char_length and within_client_limit reflect combined_regex accurately
    rep_fit = compile_tablet_regex(
        tablets=["breach"],
        want=["Wombgifts", "Hiveblood", "Pack Size"],
        avoid=["Gold", "Rogue Exiles"],
        max_chars=50,
    )
    assert rep_fit.combined_regex is not None
    assert rep_fit.char_length == len(rep_fit.combined_regex)
    assert rep_fit.char_length > rep_fit.want_regex.char_length
    assert rep_fit.within_client_limit is True

    rep_over = compile_tablet_regex(
        tablets=["breach"],
        want=["Wombgifts", "Hiveblood", "Pack Size"],
        avoid=["Gold", "Rogue Exiles"],
        max_chars=30,
    )
    assert rep_over.want_regex.within_client_limit is True
    assert rep_over.avoid_regex is not None and rep_over.avoid_regex.within_client_limit is True
    assert rep_over.combined_regex is None
    assert rep_over.char_length > 30
    assert rep_over.within_client_limit is False

    # 5. Mtime-keyed catalog cache hits on same file and invalidates when mtime changes
    db_copy = tmp_path / "copy_gamedata.sqlite"
    shutil.copy2(get_gamedata_db_path(), db_copy)
    _CATALOG_CACHE.clear()
    cat1 = get_tablet_catalog(db_copy)
    cat2 = get_tablet_catalog(db_copy)
    assert cat1 is cat2
    assert len(_CATALOG_CACHE) == 1
    st = db_copy.stat()
    import os

    os.utime(db_copy, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    cat3 = get_tablet_catalog(db_copy)
    assert cat3 is not cat1
    assert len(_CATALOG_CACHE) == 2

    regex_res = run_tablet_tool(
        "regex",
        tablets="breach,irradiated",
        want="Pack Size,Waystones",
        avoid="Gold",
    )
    assert isinstance(regex_res, TabletRegexReport)
    assert regex_res.tablets == ["Breach Tablet", "Irradiated Tablet"]
    assert regex_res.within_client_limit is True
    assert regex_res.false_negatives == 0
    assert regex_res.avoid_regex is not None

    with pytest.raises(ValueError, match="Unsupported tablet tool mode"):
        run_tablet_tool("invalid")  # type: ignore[arg-type]
