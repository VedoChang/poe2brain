# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest

from poe2brain.models.builds import (
    BuildStats,
    DewateredAudit,
    StrippedPobFlag,
    UnmodeledMechanicWarning,
)
from poe2brain.models.ninja import NinjaCharacterImport, NinjaEquippedItemSummary
from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code
from poe2brain.pob.slim import (
    DEFAULT_LARGE_PAYLOAD_THRESHOLD_BYTES,
    EmptySlotsInfo,
    compute_empty_slots_summary,
    large_payload_stderr_hint,
    project_ninja_character,
    project_pob_audit,
    project_pob_stats,
)
from poe2brain.pob.stats import _to_build_stats

SAMPLE_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "sample_builds_0.5.5.json.gz"


def _full_armour_and_jewelry(
    *,
    skip: set[str] | None = None,
    include_ring3: bool = False,
) -> list[dict[str, Any]]:
    skip_set = skip or set()
    slots = [
        ("Helmet", "Kamasan Tiara", "Helmet"),
        ("Body Armour", "Vile Robe", "Body Armour"),
        ("Gloves", "Vaal Gloves", "Gloves"),
        ("Boots", "Sandsworn Sandals", "Boots"),
        ("Amulet", "Jade Amulet", "Amulet"),
        ("Ring 1", "Breach Ring", "Ring"),
        ("Ring 2", "Sapphire Ring", "Ring"),
        ("Belt", "Utility Belt", "Belt"),
    ]
    if include_ring3:
        slots.append(("Ring 3", "Gold Ring", "Ring"))
    return [
        {"slot": s, "name": base, "base_type": base, "item_class": cls, "rarity": "RARE"}
        for s, base, cls in slots
        if s not in skip_set
    ]


# ---------------------------------------------------------------------------
# 1. Empty-Slot Summary (2H, Bow/Quiver, Giant's Blood, Ritualist, Lua types)
# ---------------------------------------------------------------------------


def test_empty_slots_2h_quarterstaff_occupies_weapon2() -> None:
    items = [
        {
            "slot": "Weapon 1",
            "name": "Pain Bane, Sinister Quarterstaff",
            "baseName": "Sinister Quarterstaff",
            "type": "Staff",  # PoB2 Lua reports Quarterstaff with item.type == "Staff"
        },
        *_full_armour_and_jewelry(),
    ]
    info = compute_empty_slots_summary(items)
    assert isinstance(info, EmptySlotsInfo)
    assert info.weapon1_class == "Quarterstaff"
    assert info.occupied_by_2h is True
    assert info.empty_slots == []
    assert "Weapon 2" not in info.empty_slots
    assert info.summary == "All core slots equipped (Weapon 2 occupied by 2H Quarterstaff)"
    assert len(info.summary) <= 120 and "\n" not in info.summary


@pytest.mark.parametrize(
    ("weapon_cls", "base_type"),
    [
        ("Staff", "Chiming Staff"),
        ("Crossbow", "Dyad Crossbow"),
        ("Talisman", "Changeling Talisman"),
        ("Two Hand Sword", "Broad Greatsword"),
        ("Two Hand Axe", "Executioner Greataxe"),
        ("Two Hand Mace", "Cultist Greathammer"),
    ],
)
def test_empty_slots_all_2h_weapon_classes_occupy_weapon2(
    weapon_cls: str, base_type: str
) -> None:
    items = [
        {"slot": "Weapon 1", "name": base_type, "base_type": base_type, "item_class": weapon_cls},
        *_full_armour_and_jewelry(),
    ]
    info = compute_empty_slots_summary(items)
    assert info.weapon1_class == weapon_cls
    assert info.occupied_by_2h is True
    assert info.empty_slots == []
    assert f"2H {weapon_cls}" in info.summary
    assert len(info.summary) <= 120


def test_empty_slots_bow_without_quiver_reports_weapon2_quiver() -> None:
    items = [
        NinjaEquippedItemSummary(
            slot="Weapon 1",
            name="Windripper, Gemini Bow",
            base_type="Gemini Bow",
            item_class="Bow",
            rarity="RARE",
        ),
        *_full_armour_and_jewelry(skip={"Ring 2"}),
    ]
    info = compute_empty_slots_summary(items)
    assert info.weapon1_class == "Bow"
    assert info.occupied_by_2h is False
    assert info.empty_slots == ["Weapon 2 (Quiver)", "Ring 2"]
    assert info.summary == "Empty slots: Weapon 2 (Quiver), Ring 2"
    assert len(info.summary) <= 120

    # Equipping a Quiver fills Weapon 2 cleanly
    items_with_quiver = [
        *items,
        {
            "slot": "Weapon 2",
            "name": "Primed Quiver",
            "base_type": "Primed Quiver",
            "item_class": "Quiver",
        },
    ]
    info_q = compute_empty_slots_summary(items_with_quiver)
    assert info_q.occupied_by_2h is False
    assert info_q.empty_slots == ["Ring 2"]


@pytest.mark.parametrize("weapon_cls", ["Two Hand Mace", "Two Hand Sword", "Two Hand Axe"])
def test_empty_slots_giants_blood_opens_weapon2_for_martial_2h(weapon_cls: str) -> None:
    items = [
        {
            "slot": "Weapon 1",
            "name": "Titan Crusher",
            "base_type": "Temple Maul",
            "item_class": weapon_cls,
        },
        *_full_armour_and_jewelry(),
    ]
    without_gb = compute_empty_slots_summary(items, has_giants_blood=False)
    assert without_gb.occupied_by_2h is True
    assert without_gb.empty_slots == []

    with_gb = compute_empty_slots_summary(items, has_giants_blood=True)
    assert with_gb.occupied_by_2h is False
    assert with_gb.empty_slots == ["Weapon 2"]
    assert with_gb.summary == "Empty slots: Weapon 2"


def test_empty_slots_giants_blood_does_not_affect_non_martial_2h() -> None:
    for weapon_cls, base in (
        ("Quarterstaff", "Slicing Quarterstaff"),
        ("Staff", "Chiming Staff"),
        ("Crossbow", "Dyad Crossbow"),
        ("Talisman", "Changeling Talisman"),
    ):
        items = [
            {"slot": "Weapon 1", "name": base, "base_type": base, "item_class": weapon_cls},
            *_full_armour_and_jewelry(),
        ]
        info = compute_empty_slots_summary(items, has_giants_blood=True)
        assert info.occupied_by_2h is True
        assert info.empty_slots == []


def test_empty_slots_ritualist_tracks_ring3() -> None:
    items = [
        {
            "slot": "Weapon 1",
            "name": "Dueling Wand",
            "base_type": "Dueling Wand",
            "item_class": "Wand",
        },
        {
            "slot": "Weapon 2",
            "name": "Tasalian Focus",
            "base_type": "Tasalian Focus",
            "item_class": "Focus",
        },
        *_full_armour_and_jewelry(),
    ]
    non_rit = compute_empty_slots_summary(items, is_ritualist=False)
    assert non_rit.empty_slots == []
    assert non_rit.summary == "All core slots equipped"

    rit_missing_r3 = compute_empty_slots_summary(items, is_ritualist=True)
    assert rit_missing_r3.empty_slots == ["Ring 3"]
    assert rit_missing_r3.summary == "Empty slots: Ring 3"

    items_with_r3 = [
        *items,
        {"slot": "Ring 3", "name": "Gold Ring", "base_type": "Gold Ring", "item_class": "Ring"},
    ]
    rit_full = compute_empty_slots_summary(items_with_r3, is_ritualist=True)
    assert rit_full.empty_slots == []
    assert rit_full.summary == "All core slots equipped"


def test_empty_slots_naked_summary_respects_120_char_limit() -> None:
    info = compute_empty_slots_summary([], is_ritualist=True)
    assert len(info.empty_slots) == 11
    assert len(info.summary) <= 120
    assert "\n" not in info.summary


# ---------------------------------------------------------------------------
# 2. BuildStats & _to_build_stats Integration (Giant's Blood + Ritualist auto-detection)
# ---------------------------------------------------------------------------


def test_to_build_stats_auto_detects_giants_blood_and_ritualist() -> None:
    mace_items = [
        {
            "slot": "Weapon 1",
            "baseName": "Cultist Greathammer",
            "type": "Two Hand Mace",
            "name": "Cultist Greathammer",
        },
        *_full_armour_and_jewelry(),
    ]
    stats_gb = _to_build_stats(
        {"Life": 3200, "FullDPS": 85000},
        character={"className": "Warrior", "ascendancyName": "Titan", "level": 90},
        tree={"allocatedCount": 100, "keystones": [{"id": 1, "name": "Giant's Blood"}]},
        items=mace_items,
    )
    assert stats_gb.empty_slots_summary == "Empty slots: Weapon 2"

    wand_items = [
        {"slot": "Weapon 1", "baseName": "Attuned Wand", "type": "Wand", "name": "Attuned Wand"},
        {
            "slot": "Weapon 2",
            "baseName": "Hallowed Focus",
            "type": "Focus",
            "name": "Hallowed Focus",
        },
        *_full_armour_and_jewelry(),
    ]
    stats_rit = _to_build_stats(
        {"Life": 2400, "FullDPS": 95000},
        character={"className": "Huntress", "ascendancyName": "Ritualist", "level": 92},
        items=wand_items,
    )
    assert stats_rit.empty_slots_summary == "Empty slots: Ring 3"

    # Without items supplied, empty_slots_summary stays backwards-compatible None
    stats_no_items = _to_build_stats({"Life": 1500}, character={"level": 50})
    assert stats_no_items.empty_slots_summary is None


# ---------------------------------------------------------------------------
# 3. project_pob_stats Slim vs Full Projection & Byte Reduction
# ---------------------------------------------------------------------------


def test_project_pob_stats_reduces_real_build_stats_and_preserves_core_keys() -> None:
    build_stats = BuildStats(
        class_name="Monk",
        ascendancy_name="Martial Artist",
        level=95,
        main_skill="Storm Wave",
        source_skill_group=1,
        source_main_skill="Storm Wave",
        calculated_skill_group=1,
        weapon_set=1,
        item_tab_weapon_set=1,
        skill_groups={1: "Storm Wave", 2: "Tempest Bell", 3: "Herald of Thunder"},
        full_dps=420_000.0,
        total_dps=420_000.0,
        combined_dps=420_000.0,
        effective_dps=420_000.0,
        effective_dps_source="full_dps",
        player_skill_dps=420_000.0,
        total_ehp=68_000.0,
        life=2200.0,
        life_unreserved=2200.0,
        life_regen=120.0,
        energy_shield=4100.0,
        es_recharge=950.0,
        mana=900.0,
        mana_unreserved=900.0,
        mana_regen=85.0,
        mana_cost=28.0,
        mana_per_second_cost=60.0,
        mana_net_sustain=25.0,
        mana_payable=True,
        mana_sustainable=True,
        spirit_calculated=True,
        spirit_total=160,
        spirit_reserved=120,
        spirit_unreserved=40,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        chaos_resist=60.0,
        phys_max_hit=11500.0,
        fire_max_hit=28000.0,
        cold_max_hit=28000.0,
        lightning_max_hit=28000.0,
        chaos_max_hit=9200.0,
        str_total=140,
        dex_total=210,
        int_total=180,
        req_str=90,
        req_dex=160,
        req_int=120,
        attributes_met=True,
        allocated_nodes=112,
        active_skills=["Storm Wave", "Tempest Bell", "Herald of Thunder"],
        keystones=["Chaos Inoculation"],
        notables=[f"Notable Passive #{i}" for i in range(28)],
        ascendancy_notables=["Runic Meridians", "Flow Like Water"],
        import_warnings=["dewater_recommended: verify boss config"],
        empty_slots_summary="All core slots equipped (Weapon 2 occupied by 2H Quarterstaff)",
    )
    raw_payload: dict[str, Any] = {
        **build_stats.model_dump(mode="json"),
        "equipped_items": [
            {
                "slot": "Weapon 1",
                "name": "Pain Bane, Sinister Quarterstaff",
                "base_type": "Sinister Quarterstaff",
                "item_class": "Quarterstaff",
                "rarity": "RARE",
                "raw": (
                    "Rarity: RARE\nPain Bane\nSinister Quarterstaff\n"
                    + ("+10 to Dexterity\n" * 20)
                ),
                "explicit_mods": [f"Mod line {i}" for i in range(12)],
            },
            *_full_armour_and_jewelry(),
        ],
        "config": {"enemyIsBoss": "Pinnacle", "customMods": "", "extra": list(range(50))},
        "allocated_node_ids": list(range(1, 113)),
    }

    full_out = project_pob_stats(raw_payload, full=True)
    slim_out = project_pob_stats(raw_payload, full=False)

    full_bytes = len(json.dumps(full_out, indent=2).encode("utf-8"))
    slim_bytes = len(json.dumps(slim_out, indent=2).encode("utf-8"))
    assert slim_bytes < full_bytes * 0.65, f"Expected >=35% reduction: {full_bytes} -> {slim_bytes}"

    # Core headline keys must NEVER be dropped
    for key in (
        "full_dps",
        "total_dps",
        "effective_dps",
        "total_ehp",
        "life",
        "energy_shield",
        "spirit_total",
        "spirit_unreserved",
        "fire_resist",
        "cold_resist",
        "lightning_resist",
        "chaos_resist",
        "import_warnings",
        "empty_slots_summary",
        "equipped_items",
        "skill_groups",
    ):
        assert key in slim_out, f"Missing core key {key!r}"

    assert "config" not in slim_out
    assert "raw" not in slim_out["equipped_items"][0]
    assert "explicit_mods" not in slim_out["equipped_items"][0]
    assert slim_out["equipped_items"][0]["base_type"] == "Sinister Quarterstaff"
    assert "notables" not in slim_out and slim_out["notables_count"] == 28
    assert "allocated_node_ids" not in slim_out and slim_out["allocated_node_ids_count"] == 112
    assert slim_out["_payload_mode"] == "slim"
    assert "full=True" in slim_out["_hint"] and "--full" in slim_out["_hint"]

    # Full mode preserves raw blobs untouched
    assert "config" in full_out
    assert "raw" in full_out["equipped_items"][0]
    assert "_payload_mode" not in full_out


def test_project_pob_stats_omits_hint_when_nothing_stripped() -> None:
    minimal = {
        "full_dps": 150_000.0,
        "total_dps": 150_000.0,
        "life": 2400.0,
        "energy_shield": 3000.0,
        "ehp": 50_000.0,
        "resistances": {"fire": 75, "cold": 75, "lightning": 75, "chaos": 60},
        "spirit_total": 100,
        "spirit_unreserved": 40,
        "active_skill": "Spark",
        "import_warnings": [],
        "empty_slots_summary": "All core slots equipped",
    }
    projected = project_pob_stats(minimal, full=False)
    assert "_payload_mode" not in projected
    assert "_hint" not in projected
    assert projected == minimal


# ---------------------------------------------------------------------------
# 4. project_pob_audit Clean Omission & Baseline Sub-Blob Stripping
# ---------------------------------------------------------------------------


def test_project_pob_audit_omits_clean_lists_and_strips_baseline_duplication() -> None:
    raw_st = BuildStats(
        class_name="Witch",
        ascendancy_name="Lich",
        level=92,
        main_skill="Essence Drain",
        calculated_skill_group=1,
        full_dps=300_000.0,
        total_dps=300_000.0,
        effective_dps=300_000.0,
        effective_dps_source="full_dps",
        total_ehp=55_000.0,
        life=1800.0,
        energy_shield=6500.0,
        spirit_calculated=True,
        spirit_total=140,
        spirit_reserved=100,
        spirit_unreserved=40,
        notables=[f"Lich Notable {i}" for i in range(20)],
    )
    sust_st = raw_st.model_copy(
        update={
            "full_dps": 180_000.0,
            "total_dps": 180_000.0,
            "effective_dps": 180_000.0,
            "empty_slots_summary": "All core slots equipped",
        }
    )
    audit = DewateredAudit(
        slot_name="main",
        configured_boss="None",
        audited_boss="Pinnacle",
        raw_stats=raw_st,
        sustainable_pinnacle_stats=sust_st,
        dps_inflation_pct=66.67,
        ehp_inflation_pct=0.0,
        stripped_flags=[
            StrippedPobFlag(
                flag="conditionEnemyShocked",
                raw_value=True,
                sustainable_value=False,
                dps_inflation_pct=40.0,
                reason="Shocked",
            )
        ],
        unparsed_modifiers=[],
        skill_weapon_sets=[],
        spirit_reservations=[],
        unselected_quest_rewards=[],
        buff_provenance={},
        unmodeled_mechanics=[
            UnmodeledMechanicWarning(
                code="unmodeled_tempest_bell",
                skill_or_item="Tempest Bell",
                severity="high",
                reason="Combo pulses unmodeled",
            )
        ],
        warnings=["Configured DPS is inflated by +66.7%."],
        warning_codes=["dps_inflated"],
        bottlenecks=[],
        bottleneck_codes=[],
        hc_rip_risks=[],
        attribute_margins={"str": 45, "int": 80},
        weapon_swap_audit=None,
        pinnacle_ready=True,
    )
    payload: dict[str, Any] = {
        **audit.model_dump(mode="json"),
        "verdict": "inflated",
        "inflated_dps": 300_000.0,
        "dewatered_dps": 180_000.0,
        "dewater_pct": 66.67,
        "removed_modifiers": ["conditionEnemyShocked"],
        "duplicate_lineage_supports": [],
        "summary": "DPS inflated +66.7% vs Pinnacle baseline.",
        "baseline_stats": raw_st.model_dump(mode="json"),
    }

    slim = project_pob_audit(payload, full=False)
    full = project_pob_audit(payload, full=True)

    full_bytes = len(json.dumps(full, indent=2).encode("utf-8"))
    slim_bytes = len(json.dumps(slim, indent=2).encode("utf-8"))
    assert slim_bytes < full_bytes * 0.55

    # Clean/empty diagnostic lists & duplicated baseline blobs omitted
    for dropped in (
        "unparsed_modifiers",
        "skill_weapon_sets",
        "spirit_reservations",
        "unselected_quest_rewards",
        "buff_provenance",
        "bottlenecks",
        "bottleneck_codes",
        "hc_rip_risks",
        "weapon_swap_audit",
        "attribute_margins",
        "baseline_stats",
    ):
        assert dropped not in slim, f"Expected clean/duplicate field {dropped!r} to be omitted"

    # Headline audit keys preserved
    for kept in (
        "verdict",
        "warnings",
        "warning_codes",
        "inflated_dps",
        "dewatered_dps",
        "dewater_pct",
        "dps_inflation_pct",
        "removed_modifiers",
        "unmodeled_mechanics",
        "duplicate_lineage_supports",
        "summary",
        "stripped_flags",
    ):
        assert kept in slim, f"Missing headline audit key {kept!r}"

    # raw_stats compacted (headline stats only, no 63-field duplication)
    assert len(slim["raw_stats"]) < len(full["raw_stats"])
    assert slim["raw_stats"]["effective_dps"] == 300_000.0
    assert slim["sustainable_pinnacle_stats"]["effective_dps"] == 180_000.0
    assert slim["_payload_mode"] == "slim"
    assert "_payload_mode" not in full


# ---------------------------------------------------------------------------
# 5. project_ninja_character Real Fixture Reduction & Slot Summary
# ---------------------------------------------------------------------------


def test_project_ninja_character_real_fixture_reduction_and_slot_summary() -> None:
    with gzip.open(SAMPLE_FIXTURE_PATH, "rt", encoding="utf-8") as fh:
        builds = json.load(fh)["builds"]
    row = next(r for r in builds if r.get("ascendancy_name") == "Martial Artist")
    insp = inspect_pob2_xml_or_code(row["pob_code"])
    profile = NinjaCharacterImport(
        source_kind="poeninja_live_pob",
        requested_source=row["character"],
        resolved_url=row["ninja_url"],
        account=row["account"],
        character=row["character"],
        league="Forbidden Rites",
        ninja_url=row["ninja_url"],
        tree_version=insp.tree_version,
        class_name=insp.class_name,
        ascendancy_name=insp.ascendancy_name,
        level=insp.level,
        main_skill=insp.main_skill,
        active_skills=insp.active_skills,
        support_gems=insp.support_gems,
        unique_items=insp.unique_items,
        weapon_types=insp.weapon_types,
        keystones=insp.keystones,
        ascendancy_notables=insp.ascendancy_notables,
        class_notables=insp.class_notables,
        anoints=insp.anoints,
        equipped_items=insp.equipped_items,
        skill_groups=insp.skill_groups,
        xml_stats=insp.xml_stats,
        pob_code=row["pob_code"],
    )
    full_dict = profile.model_dump(mode="json")

    full_proj = project_ninja_character(full_dict, full=True)
    slim_proj = project_ninja_character(full_dict, full=False)

    full_bytes = len(json.dumps(full_proj, indent=2).encode("utf-8"))
    slim_bytes = len(json.dumps(slim_proj, indent=2).encode("utf-8"))
    assert slim_bytes < full_bytes * 0.5, f"Expected >50% reduction: {full_bytes} -> {slim_bytes}"

    assert "pob_code" not in slim_proj
    assert slim_proj["pob_code_len"] == len(row["pob_code"])
    assert "pob_code" in full_proj and full_proj["pob_code"] == row["pob_code"]
    assert slim_proj["empty_slots_summary"] == (
        "All core slots equipped (Weapon 2 occupied by 2H Quarterstaff)"
    )
    assert full_proj["empty_slots_summary"] == slim_proj["empty_slots_summary"]
    assert len(slim_proj["xml_stats"]) < len(full_proj["xml_stats"])
    assert slim_proj["xml_stats_total_keys"] == len(full_proj["xml_stats"])
    assert slim_proj["_payload_mode"] == "slim"
    assert "poe2_pob_import_character" in slim_proj["_hint"]
    assert "full=True" in slim_proj["_hint"]
    for core_key in (
        "character",
        "account",
        "class_name",
        "ascendancy_name",
        "level",
        "main_skill",
        "equipped_items",
        "skill_groups",
        "unique_items",
    ):
        assert core_key in slim_proj


# ---------------------------------------------------------------------------
# 6. large_payload_stderr_hint Threshold Behavior
# ---------------------------------------------------------------------------


def test_large_payload_stderr_hint_thresholds_and_full_flag() -> None:
    assert DEFAULT_LARGE_PAYLOAD_THRESHOLD_BYTES == 16_384

    # Exactly at threshold -> None
    at_limit = "x" * 16_384
    assert large_payload_stderr_hint(at_limit) is None
    assert large_payload_stderr_hint(at_limit.encode("utf-8")) is None

    # One byte over threshold -> single-line [poe2-hint] notice
    over_limit = "x" * 16_385
    hint = large_payload_stderr_hint(over_limit)
    assert hint is not None
    assert hint.startswith("[poe2-hint] JSON output is 16.0 KB")
    assert "\n" not in hint
    assert "--full" in hint

    # Multi-byte UTF-8 characters measured in UTF-8 bytes, not codepoints
    utf8_payload = "魂" * 6_000  # 6,000 chars == 18,000 UTF-8 bytes > 16,384
    hint_utf8 = large_payload_stderr_hint(utf8_payload)
    assert hint_utf8 is not None
    assert "17.6 KB" in hint_utf8

    # Bytes input over threshold
    hint_bytes = large_payload_stderr_hint(b"a" * 24_576)
    assert hint_bytes is not None
    assert "24.0 KB" in hint_bytes

    # full=True suppresses hint regardless of size
    assert large_payload_stderr_hint("x" * 50_000, full=True) is None

    # Custom threshold respected
    assert large_payload_stderr_hint("x" * 100, threshold_bytes=100) is None
    small_hint = large_payload_stderr_hint("x" * 101, threshold_bytes=100)
    assert small_hint is not None and small_hint.startswith("[poe2-hint] JSON output is")
