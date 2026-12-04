# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Deterministic unit + real headless LuaJIT tests for P1 SpiritBreakdown & 4 audit refinements."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from poe2brain.models.builds import BuildStats
from poe2brain.pob.audit import (
    _detect_reverie_constant_life_flask,
    _filter_unparsed_modifiers,
    _has_bonded_unlock,
    audit_build,
)
from poe2brain.pob.service import BuildService
from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations


class _FakeAuditBridge:
    request_timeout: float = 30.0

    def __init__(
        self,
        *,
        summary: dict[str, Any] | None = None,
        audit_payload: dict[str, Any] | None = None,
        calc_payload: dict[str, Any] | None = None,
    ) -> None:
        self._summary = summary or {}
        self._audit = audit_payload or {}
        self._calc = calc_payload

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if method == "get_build_summary":
            return self._summary
        if method == "audit_build":
            return self._audit
        if method == "calc_breakdown":
            if self._calc is not None:
                return self._calc
            return {
                "slot": "main",
                "query": "Spirit",
                "skillGroup": 1,
                "activeSkillName": "Spark",
                "matchedOutputs": [],
                "formulaBreakdowns": [],
                "modifierCountTotal": 0,
                "modifiers": [],
                "sourceTotals": {},
                "warnings": [],
            }
        raise AssertionError(f"Unexpected RPC call: {method} ({params})")


def _fake_service(bridge: _FakeAuditBridge) -> BuildService:
    return BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]


def _load_fixture_code(fixture_id: str) -> str:
    fixture_path = Path(__file__).parent / "fixtures" / "sample_builds_0.5.5.json.gz"
    with gzip.open(fixture_path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    return next(row["pob_code"] for row in rows if row["fixture_id"] == fixture_id)


# ==============================================================================
# 1. Unit tests: engine-backed spiritBreakdown, % + support flat, duplicates, WS2
# ==============================================================================


def test_spirit_optimizer_prefers_engine_breakdown_percent_and_duplicate_item_grants() -> None:
    """Engine spiritBreakdown overrides heuristics, separates % from support flat Spirit,
    tags itemGranted/noReservation (0 base Spirit), and drops manual duplicate of Sands of Silk.
    """
    summary = {
        "character": {"level": 90, "className": "Huntress", "ascendancyName": "Amazon"},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 200,
            "SpiritReserved": 200,
            "SpiritUnreserved": 0,
            "ws2Populated": False,
            "ws2TreeConfigured": False,
            "Life": 1800.0,
            "Evasion": 4000.0,
            "spiritBreakdown": [
                {
                    "label": "Companion: Dire Wolf",
                    "groupIndex": 1,
                    "slotName": None,
                    "flatReserved": 0,
                    "percentReserved": 30,
                    "supportFlatReserved": 10,
                    "totalReserved": 70,
                    "itemGranted": False,
                    "noReservation": False,
                    "weaponSet": "Both",
                    "sourceItemName": None,
                    "supportAdders": ["Clarity I (+10)"],
                },
                {
                    "label": "Blink",
                    "groupIndex": 2,
                    "slotName": None,
                    "flatReserved": 60,
                    "percentReserved": 0,
                    "supportFlatReserved": 10,
                    "totalReserved": 70,
                    "itemGranted": False,
                    "noReservation": False,
                    "weaponSet": "Both",
                    "sourceItemName": None,
                    "supportAdders": ["Precision I (+10)"],
                },
                {
                    "label": "Blink",
                    "groupIndex": 3,
                    "slotName": "Body Armour",
                    "flatReserved": 0,
                    "percentReserved": 0,
                    "supportFlatReserved": 10,
                    "totalReserved": 10,
                    "itemGranted": True,
                    "noReservation": True,
                    "weaponSet": "Both",
                    "sourceItemName": "Sands of Silk, Shrouded Vest",
                    "supportAdders": ["Clarity I (+10)"],
                },
                {
                    "label": "Mystery Engine Buff",
                    "groupIndex": 4,
                    "slotName": None,
                    "flatReserved": 42,
                    "percentReserved": 0,
                    "supportFlatReserved": 8,
                    "totalReserved": 50,
                    "itemGranted": False,
                    "noReservation": False,
                    "weaponSet": "Both",
                    "sourceItemName": None,
                    "supportAdders": ["Custom Sup (+8)"],
                },
            ],
        },
        "skills": {
            "itemTabWeaponSet": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Companion: Dire Wolf",
                    "weaponSet": "Both",
                    "gems": [
                        {"name": "Companion: Dire Wolf", "isSupport": False, "enabled": True},
                        {"name": "Clarity I", "isSupport": True, "enabled": True},
                    ],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Blink",
                    "weaponSet": "Both",
                    "gems": [
                        {"name": "Blink", "isSupport": False, "enabled": True},
                        {"name": "Precision I", "isSupport": True, "enabled": True},
                    ],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "mainActiveSkillName": "Blink",
                    "slot": "Body Armour",
                    "sourceItemName": "Sands of Silk, Shrouded Vest",
                    "weaponSet": "Both",
                    "gems": [
                        {"name": "Blink", "isSupport": False, "enabled": True},
                        {"name": "Clarity I", "isSupport": True, "enabled": True},
                    ],
                },
                {
                    "index": 4,
                    "enabled": True,
                    "mainActiveSkillName": "Mystery Engine Buff",
                    "weaponSet": "Both",
                    "gems": [{"name": "Mystery Engine Buff", "isSupport": False, "enabled": True}],
                },
            ],
            "spiritReservations": [],
        },
        "tree": {"allocatedCount": 90, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [{"slot": "Weapon 1", "name": "Warmonger Bow", "type": "Bow"}],
        "config": {"unselectedQuestRewards": []},
    }

    svc = _fake_service(_FakeAuditBridge(summary=summary))
    # Cap budget below 200 (via Spirit=140) to test duplicate demotion cleanly
    summary["stats"]["Spirit"] = 140
    summary["stats"]["SpiritReserved"] = 200
    summary["stats"]["SpiritUnreserved"] = -60

    rep = optimize_spirit_reservations(svc, slot="main", objective="balanced")
    by_grp = {r.group_index: r for r in rep.current_reservations}

    # Companion separates 30% reservation from +10 flat support Spirit
    comp = by_grp[1]
    assert comp.percent_reserved == 30.0
    assert comp.flat_reserved == 0
    assert comp.support_flat_reserved == 10
    assert comp.cost == 70

    # Sands of Silk Blink is tagged itemGranted/noReservation with 0 base + 10 support = 10
    granted_blink = by_grp[3]
    assert granted_blink.item_granted is True
    assert granted_blink.no_reservation is True
    assert granted_blink.flat_reserved == 0
    assert granted_blink.support_flat_reserved == 10
    assert granted_blink.cost == 10
    assert granted_blink.slot_name == "Body Armour"

    # Engine-backed cost (50) beats any 30 heuristic fallback for unknown skills
    mystery = by_grp[4]
    assert mystery.flat_reserved == 42
    assert mystery.support_flat_reserved == 8
    assert mystery.cost == 50

    # Duplicate manual Blink detected, demoted, and dropped before real skills
    manual_blink = by_grp[2]
    assert manual_blink.duplicate_of_item_grant is True
    assert "Blink" in rep.duplicate_granted_skills
    assert any("Duplicate Spirit skill 'Blink'" in n and "70 Spirit" in n for n in rep.notes)
    dropped_groups = {r.group_index for r in rep.dropped_skills}
    selected_groups = {r.group_index for r in rep.selected_skills}
    assert 2 in dropped_groups
    assert {1, 3, 4}.issubset(selected_groups)


def test_dual_ws_overlap_vs_tree_only_ws2_spirit_overload_unit() -> None:
    """ws2Populated=True explains PoB2 generic-aura overlap instead of false spirit_over_reserved;
    ws2Populated=False + ws2TreeConfigured=True preserves true Spirit overload warnings.
    """

    def _make_payload(*, ws2_pop: bool, ws2_tree: bool) -> tuple[dict[str, Any], dict[str, Any]]:
        stats_block = {
            "CalculatedSkillGroup": 1,
            "CalculatedSkillName": "Spark",
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 100,
            "SpiritReserved": 130,
            "SpiritUnreserved": -30,
            "ws2Populated": ws2_pop,
            "ws2TreeConfigured": ws2_tree,
            "spiritBreakdown": [
                {
                    "label": "Archmage",
                    "groupIndex": 2,
                    "slotName": None,
                    "flatReserved": 100,
                    "percentReserved": 0,
                    "supportFlatReserved": 0,
                    "totalReserved": 100,
                    "itemGranted": False,
                    "noReservation": False,
                    "weaponSet": "Both",
                    "sourceItemName": None,
                    "supportAdders": [],
                },
                {
                    "label": "Arctic Armour",
                    "groupIndex": 3,
                    "slotName": None,
                    "flatReserved": 30,
                    "percentReserved": 0,
                    "supportFlatReserved": 0,
                    "totalReserved": 30,
                    "itemGranted": False,
                    "noReservation": False,
                    "weaponSet": "Both",
                    "sourceItemName": None,
                    "supportAdders": [],
                },
            ],
        }
        skills_block = {
            "itemTabWeaponSet": 1,
            "sourceSocketGroup": 1,
            "skillGroupConfirmed": True,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Spark",
                    "weaponSet": "Both",
                    "gems": [{"name": "Spark", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Archmage",
                    "weaponSet": "Both",
                    "gems": [{"name": "Archmage", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "mainActiveSkillName": "Arctic Armour",
                    "weaponSet": "Both",
                    "gems": [{"name": "Arctic Armour", "isSupport": False, "enabled": True}],
                },
            ],
            "spiritReservations": [],
        }
        items = [{"slot": "Weapon 1", "name": "Storm Wand", "type": "Wand"}]
        if ws2_pop:
            items.append({"slot": "Weapon 1 Swap", "name": "Spirit Sceptre", "type": "Sceptre"})
        summary = {
            "character": {"level": 88, "className": "Sorceress", "ascendancyName": "Stormweaver"},
            "stats": stats_block,
            "skills": skills_block,
            "tree": {"allocatedCount": 90, "notables": [], "keystones": [], "ascendancyNodes": []},
            "items": items,
            "config": {"unselectedQuestRewards": []},
        }
        audit_payload = {
            "slot": "main",
            "character": summary["character"],
            "skills": skills_block,
            "tree": summary["tree"],
            "items": items,
            "rawStats": stats_block,
            "sustainableStats": stats_block,
            "weaponSwap": {
                "hasWeaponSwap": True,
                "activeSet": 1,
                "alternateSet": 2,
                "weaponSet1Passives": 12 if ws2_tree else 0,
                "weaponSet2Passives": 12 if ws2_tree else 0,
                "ws2Populated": ws2_pop,
                "ws2TreeConfigured": ws2_tree,
                "alternateStats": (
                    {**stats_block, "CalculatedWeaponSet": 2, "Spirit": 200, "SpiritUnreserved": 70}
                    if ws2_pop
                    else {**stats_block, "CalculatedWeaponSet": 2}
                ),
            },
            "unselectedQuestRewards": [],
            "unparsedModifiers": [],
            "culprits": [],
        }
        return summary, audit_payload

    # Populated dual-WS: no false spirit_over_reserved; overlap explained cleanly
    sum_pop, aud_pop = _make_payload(ws2_pop=True, ws2_tree=False)
    svc_pop = _fake_service(_FakeAuditBridge(summary=sum_pop, audit_payload=aud_pop))
    audit_pop = audit_build(svc_pop)
    assert "spirit_over_reserved" not in audit_pop.warning_codes
    assert "spirit_dual_weapon_set_overlap" in audit_pop.warning_codes
    assert any("Both" in w and "overlap" in w.lower() for w in audit_pop.warnings)

    sp_pop = optimize_spirit_reservations(svc_pop)
    assert sp_pop.ws2_populated is True
    assert sp_pop.ws2_tree_configured is False
    assert sp_pop.spirit_overloaded is False
    assert sp_pop.weapon_set_pools[0].overlap_explained is True

    # Tree-only WS2 (no swap gear/skills): true Spirit overload MUST remain flagged
    sum_tree, aud_tree = _make_payload(ws2_pop=False, ws2_tree=True)
    svc_tree = _fake_service(_FakeAuditBridge(summary=sum_tree, audit_payload=aud_tree))
    audit_tree = audit_build(svc_tree)
    assert "spirit_over_reserved" in audit_tree.warning_codes
    assert "spirit_dual_weapon_set_overlap" not in audit_tree.warning_codes
    assert any("passive tree overrides" in w for w in audit_tree.warnings)

    sp_tree = optimize_spirit_reservations(svc_tree)
    assert sp_tree.ws2_populated is False
    assert sp_tree.ws2_tree_configured is True
    assert sp_tree.spirit_overloaded is True


# ==============================================================================
# 2. Unit tests: Bonded silencing, Charm 1..3 filtering, Reverie + Herbalism
# ==============================================================================


def test_bonded_noise_silenced_without_shaman_or_fox_idol_unit() -> None:
    """Non-Shaman builds without Fox Idol silence Bonded lines (EN + CJK) read-only;
    Shaman with Wisdom of the Maji and non-Shaman with Fox Idol preserve them unchanged.
    """
    raw_unparsed = [
        {
            "source": "Weapon 1",
            "item_name": "Warmonger Bow",
            "line": "Bonded: 20% increased effect of Fully Broken Armour",
        },
        {
            "source": "Body Armour",
            "item_name": "Hexer's Robe",
            "line": "羁绊：+15% 混沌抗性",
        },
        {
            "source": "Weapon 1",
            "item_name": "Warmonger Bow",
            "line": "Some genuine unmodeled weapon mechanic",
        },
    ]

    non_shaman = BuildStats(class_name="Sorceress", ascendancy_name="Stormweaver")
    items_no_fox = [{"slot": "Body Armour", "name": "Hexer's Robe", "runes": ["Rabbit Idol"]}]
    assert _has_bonded_unlock(non_shaman, None, items_no_fox) is False
    filtered_no_fox = _filter_unparsed_modifiers(
        raw_unparsed, sust_stats=non_shaman, tree_info=None, items=items_no_fox
    )
    assert [u["line"] for u in filtered_no_fox] == ["Some genuine unmodeled weapon mechanic"]

    # Adding Fox Idol restores full Bonded auditing
    items_with_fox = [
        {"slot": "Body Armour", "name": "Hexer's Robe", "runes": ["Rabbit Idol", "Fox Idol"]}
    ]
    assert _has_bonded_unlock(non_shaman, None, items_with_fox) is True
    filtered_with_fox = _filter_unparsed_modifiers(
        raw_unparsed, sust_stats=non_shaman, tree_info=None, items=items_with_fox
    )
    assert len(filtered_with_fox) == 3

    # Shaman allocating Wisdom of the Maji preserves Bonded lines
    shaman_maji = BuildStats(
        class_name="Druid",
        ascendancy_name="Shaman",
        ascendancy_notables=["Wisdom of the Maji"],
    )
    assert _has_bonded_unlock(shaman_maji, None, items_no_fox) is True
    assert (
        len(
            _filter_unparsed_modifiers(
                raw_unparsed, sust_stats=shaman_maji, tree_info=None, items=items_no_fox
            )
        )
        == 3
    )

    # Shaman with explicit non-Maji ascendancy notables (and no Fox Idol) silences Bonded noise
    shaman_no_maji = BuildStats(
        class_name="Druid",
        ascendancy_name="Shaman",
        ascendancy_notables=["Bringer of the Apocalypse", "Sacred Flow"],
    )
    assert _has_bonded_unlock(shaman_no_maji, None, items_no_fox) is False
    assert [
        u["line"]
        for u in _filter_unparsed_modifiers(
            raw_unparsed, sust_stats=shaman_no_maji, tree_info=None, items=items_no_fox
        )
    ] == ["Some genuine unmodeled weapon mechanic"]


def test_charm_mundane_red_text_filtering_preserves_uniques_and_charge_mechanics_unit() -> None:
    """Filter mundane EN + CJK defensive/ailment/Guard Charm 1..3 lines on non-unique charms
    while preserving unique charms and charge-generation / build-defining charm lines.
    """
    stats = BuildStats(class_name="Witch", ascendancy_name="Lich")
    items = [
        {"slot": "Charm 1", "name": "Sunburst Thawing Charm", "rarity": "MAGIC"},
        {"slot": "Charm 2", "name": "解冻咒符", "rarity": "MAGIC"},
        {"slot": "Charm 3", "name": "Beira's Anguish, Dousing Charm", "rarity": "UNIQUE"},
    ]
    raw_unparsed = [
        # Mundane non-unique EN lines -> filtered
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Used when you become Frozen",
        },
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Used when you start Bleeding",
        },
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Used when you become Stunned",
        },
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Used when you become Poisoned",
        },
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Used when you become Ignited",
        },
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Used when you become Shocked",
        },
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Also grants 420 Guard",
        },
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "Recover 260 Life when Used",
        },
        # Charge-generation on non-unique charm -> PRESERVED
        {
            "source": "Charm 1",
            "item_name": "Sunburst Thawing Charm",
            "line": "25% Chance to gain a Charge when you kill an enemy",
        },
        # Mundane non-unique CJK lines -> filtered
        {"source": "Charm 2", "item_name": "解冻咒符", "line": "当你被冰冻时使用"},
        {"source": "Charm 2", "item_name": "解冻咒符", "line": "额外获得 350 点护卫"},
        # CJK charge-generation -> PRESERVED
        {
            "source": "Charm 2",
            "item_name": "解冻咒符",
            "line": "击杀敌人时有 25% 几率获得 1 次充能",
        },
        # Unique charm -> ALL lines PRESERVED
        {
            "source": "Charm 3",
            "item_name": "Beira's Anguish, Dousing Charm",
            "line": "Used when you become Ignited",
        },
        {
            "source": "Charm 3",
            "item_name": "Beira's Anguish, Dousing Charm",
            "line": "Creates Ignited Ground for 4 seconds when used",
        },
    ]

    kept = _filter_unparsed_modifiers(raw_unparsed, sust_stats=stats, tree_info=None, items=items)
    kept_lines = [u["line"] for u in kept]
    assert kept_lines == [
        "25% Chance to gain a Charge when you kill an enemy",
        "击杀敌人时有 25% 几率获得 1 次充能",
        "Used when you become Ignited",
        "Creates Ignited Ground for 4 seconds when used",
    ]


def test_reverie_constant_life_flask_detection_requires_non_unique_flask_unit() -> None:
    reverie_items = [
        {
            "slot": "Body Armour",
            "name": "Reverie, Shaman Mantle",
            "rarity": "UNIQUE",
            "baseName": "Shaman Mantle",
        }
    ]
    magic_life = {
        "slot": "Flask 1",
        "name": "Ultimate Life Flask",
        "baseName": "Ultimate Life Flask",
        "rarity": "MAGIC",
    }
    unique_life = {
        "slot": "Flask 1",
        "name": "Olroth's Resolve, Ultimate Life Flask",
        "baseName": "Ultimate Life Flask",
        "rarity": "UNIQUE",
    }

    ok_magic, flask_nm = _detect_reverie_constant_life_flask(
        [*reverie_items, magic_life], []
    )
    assert ok_magic is True
    assert flask_nm == "Ultimate Life Flask"

    ok_unique, flask_u = _detect_reverie_constant_life_flask(
        [*reverie_items, unique_life], []
    )
    assert ok_unique is False
    assert flask_u is None


# ==============================================================================
# 3. Real headless LuaJIT PoB2 integration tests
# ==============================================================================


def test_real_pob2_spirit_breakdown_duplicates_and_ws2_flags(
    shared_pob_service: BuildService,
) -> None:
    """Verify real LuaJIT stats output exposes spiritBreakdown + ws2Populated/ws2TreeConfigured,
    separates support flat Spirit, handles Sands of Silk + manual Blink duplicate, and never
    crashes on minimal builds.
    """
    # 1) Minimal empty build: defensive nil safety
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=1, slot="p1_minimal")
    min_summary = shared_pob_service.bridge.call("get_build_summary", {"slot": "p1_minimal"})
    assert min_summary["stats"]["spiritBreakdown"] == []
    assert min_summary["stats"]["ws2Populated"] is False
    assert min_summary["stats"]["ws2TreeConfigured"] is False

    # 2) Real Sands of Silk Blink + manual Blink + Clarity I + Arctic Armour + Herbalism I
    #    + Herald of Ice + incompatible Herbalism I
    xml_dup = """<PathOfBuilding2>
  <Build level="85" targetVersion="0_1" mainSocketGroup="1"/>
  <Tree activeSpec="1">
    <Spec treeVersion="0_5" classInternalId="11" ascendancyInternalId="Sorceress1"/>
  </Tree>
  <Skills activeSkillSet="1"><SkillSet id="1">
    <Skill enabled="true" mainActiveSkill="1">
      <Gem nameSpec="Spark" level="20" quality="0" enabled="true"/>
    </Skill>
    <Skill enabled="true" mainActiveSkill="1">
      <Gem nameSpec="Blink" level="20" quality="0" enabled="true"/>
      <Gem nameSpec="Clarity I" level="1" quality="0" enabled="true"/>
    </Skill>
    <Skill enabled="true" mainActiveSkill="1">
      <Gem nameSpec="Arctic Armour" level="20" quality="0" enabled="true"/>
      <Gem nameSpec="Herbalism I" level="1" quality="0" enabled="true"/>
    </Skill>
    <Skill enabled="true" mainActiveSkill="1">
      <Gem nameSpec="Herald of Ice" level="20" quality="0" enabled="true"/>
      <Gem nameSpec="Herbalism I" level="1" quality="0" enabled="true"/>
    </Skill>
  </SkillSet></Skills>
  <Items activeItemSet="1">
    <Item id="1">Rarity: UNIQUE
Sands of Silk
Shrouded Vest
Implicits: 1
Grants Skill: Level 20 Blink
+100 to Spirit</Item>
    <ItemSet id="1">
      <Slot name="Body Armour" itemId="1"/>
    </ItemSet>
  </Items>
</PathOfBuilding2>"""
    shared_pob_service.load_build(xml_dup, slot="p1_sands_dup")
    summary = shared_pob_service.bridge.call("get_build_summary", {"slot": "p1_sands_dup"})
    st = summary["stats"]
    assert st["ws2Populated"] is False
    assert st["ws2TreeConfigured"] is False

    bd = st["spiritBreakdown"]
    required_keys = {
        "label",
        "groupIndex",
        "slotName",
        "flatReserved",
        "percentReserved",
        "supportFlatReserved",
        "totalReserved",
        "itemGranted",
        "noReservation",
    }
    assert bd and all(required_keys.issubset(row.keys()) for row in bd)

    manual_blink = next(r for r in bd if r["label"] == "Blink" and not r["itemGranted"])
    granted_blink = next(r for r in bd if r["label"] == "Blink" and r["itemGranted"])
    arctic = next(r for r in bd if r["label"] == "Arctic Armour")
    herald = next(r for r in bd if r["label"] == "Herald of Ice")

    assert manual_blink["flatReserved"] == 60
    assert manual_blink["supportFlatReserved"] == 10
    assert manual_blink["totalReserved"] == 70
    assert manual_blink["noReservation"] is False

    assert granted_blink["flatReserved"] == 0
    assert granted_blink["supportFlatReserved"] == 0
    assert granted_blink["totalReserved"] == 0
    assert granted_blink["noReservation"] is True
    assert granted_blink["slotName"] == "Body Armour"

    assert arctic["flatReserved"] == 30
    assert arctic["supportFlatReserved"] == 15
    assert arctic["totalReserved"] == 45

    # PoB2 rejects Herbalism I on Herald of Ice -> engine reports 0 support flat Spirit
    assert herald["flatReserved"] == 30
    assert herald["supportFlatReserved"] == 0
    assert herald["totalReserved"] == 30

    audit_dup = shared_pob_service.audit_build(slot="p1_sands_dup")
    assert "duplicate_item_granted_spirit_skill" in audit_dup.warning_codes
    assert any(
        "Duplicate Spirit skill 'Blink'" in w and "70 Spirit (60 base + 10 supports)" in w
        for w in audit_dup.warnings
    )

    sp_rep = optimize_spirit_reservations(shared_pob_service, slot="p1_sands_dup")
    assert "Blink" in sp_rep.duplicate_granted_skills
    assert any(
        r.skill_name == "Blink" and r.duplicate_of_item_grant for r in sp_rep.current_reservations
    )

    # 3) Real WS2-exclusive active skill group WITHOUT swap weapons -> ws2Populated=True
    xml_ws2_skill = """<PathOfBuilding2>
  <Build level="80" targetVersion="0_1" mainSocketGroup="1"/>
  <Tree activeSpec="1">
    <Spec treeVersion="0_5" classInternalId="11" ascendancyInternalId="Sorceress1"/>
  </Tree>
  <Skills activeSkillSet="1"><SkillSet id="1">
    <Skill enabled="true" set1="true" set2="false" mainActiveSkill="1">
      <Gem nameSpec="Spark" level="20" quality="0" enabled="true"/>
    </Skill>
    <Skill enabled="true" set1="false" set2="true" mainActiveSkill="1">
      <Gem nameSpec="Conductivity" level="20" quality="0" enabled="true"/>
    </Skill>
  </SkillSet></Skills>
  <Items activeItemSet="1"><ItemSet id="1"/></Items>
</PathOfBuilding2>"""
    shared_pob_service.load_build(xml_ws2_skill, slot="p1_ws2_skill")
    ws2_sum = shared_pob_service.bridge.call("get_build_summary", {"slot": "p1_ws2_skill"})
    assert ws2_sum["stats"]["ws2Populated"] is True
    assert ws2_sum["stats"]["ws2TreeConfigured"] is False

    # 4) Real tree-only WS2 build (`oracle-05`): ws2Populated=False, ws2TreeConfigured=True
    shared_pob_service.load_build(_load_fixture_code("oracle-05"), slot="p1_oracle05")
    o5_sum = shared_pob_service.bridge.call("get_build_summary", {"slot": "p1_oracle05"})
    assert o5_sum["stats"]["ws2Populated"] is False
    assert o5_sum["stats"]["ws2TreeConfigured"] is True
    o5_audit = shared_pob_service.audit_build(slot="p1_oracle05")
    assert "spirit_over_reserved" in o5_audit.warning_codes
    assert "spirit_dual_weapon_set_overlap" not in o5_audit.warning_codes

    # 5) Real populated dual-WS fixture (`witchhunter`): ws2Populated=True, no false overload
    shared_pob_service.load_build(
        _load_fixture_code("ninja-2026-10-13-mercenary-witchhunter-crossbow-shot-084d3b2ad49a"),
        slot="p1_wh",
    )
    wh_audit = shared_pob_service.audit_build(slot="p1_wh")
    assert "spirit_over_reserved" not in wh_audit.warning_codes
    assert "spirit_dual_weapon_set_overlap" in wh_audit.warning_codes
    assert "duplicate_item_granted_spirit_skill" in wh_audit.warning_codes


def test_real_pob2_bonded_charm_and_reverie_herbalism_refinements(
    shared_pob_service: BuildService,
) -> None:
    """End-to-end real headless PoB2 checks for Bonded silencing, Charm 1..3 filtering,
    and Reverie constant Life Flask + Herbalism exemption.
    """
    slot = "p1_refinements"
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=85, slot=slot)
    shared_pob_service.set_gem_links(["Spark 20/20"], slot=slot, set_main=True)
    shared_pob_service.set_gem_links(
        ["Arctic Armour 20/0", "Herbalism I 20/0"], slot=slot, set_main=False
    )

    # Non-Shaman + Rabbit Idol (unparsed Bonded Gold line) + ordinary Guard/Freeze/Bleed charms
    # + Unique Nascent Hope charm + active non-unique Life Flask WITHOUT Reverie
    shared_pob_service.equip_item(
        "Rarity: RARE\nBonded Chest\nHexer's Robe\nSockets: S\nRune: Rabbit Idol\n"
        "Implicits: 0\n+50 to maximum Energy Shield",
        target_slot="Body Armour",
        slot=slot,
    )
    shared_pob_service.equip_item(
        "Rarity: MAGIC\nSunburst Thawing Charm\nImplicits: 1\nUsed when you become Frozen\n"
        "Also grants 400 Guard",
        target_slot="Charm 1",
        slot=slot,
        active=False,
    )
    shared_pob_service.equip_item(
        "Rarity: MAGIC\nNatural Staunching Charm\nImplicits: 1\nUsed when you start Bleeding\n"
        "Recover 250 Life when Used\n25% Chance to gain a Charge when you kill an enemy",
        target_slot="Charm 2",
        slot=slot,
        active=False,
    )
    shared_pob_service.equip_item(
        "Rarity: UNIQUE\nNascent Hope\nThawing Charm\nImplicits: 1\nUsed when you become Frozen\n"
        "25% Chance to gain a Charge when you kill an enemy\nEnergy Shield Recharge starts on use",
        target_slot="Charm 3",
        slot=slot,
        active=False,
    )
    shared_pob_service.equip_item(
        "Rarity: MAGIC\nUltimate Life Flask\nImplicits: 0\n40% increased Amount Recovered",
        target_slot="Flask 1",
        slot=slot,
        active=True,
    )

    audit_before = shared_pob_service.audit_build(slot=slot)

    # 1) Non-Shaman Bonded noise silenced read-only (item XML untouched!)
    assert not any(m.line.startswith("Bonded:") for m in audit_before.unparsed_modifiers)
    xml_after = shared_pob_service.export_build(slot=slot, fmt="xml")
    assert "Rune: Rabbit Idol" in xml_after

    # 2) Mundane Charm 1..2 lines filtered, while Charm 2 charge-gen & Unique Charm 3 preserved
    charm_lines = {
        (m.source, m.line)
        for m in audit_before.unparsed_modifiers
        if m.source.startswith("Charm")
    }
    assert ("Charm 1", "Used when you become Frozen") not in charm_lines
    assert ("Charm 1", "Also grants 400 Guard") not in charm_lines
    assert ("Charm 2", "Used when you start Bleeding") not in charm_lines
    assert ("Charm 2", "Recover 250 Life when Used") not in charm_lines
    assert ("Charm 2", "25% Chance to gain a Charge when you kill an enemy") in charm_lines
    assert ("Charm 3", "Energy Shield Recharge starts on use") in charm_lines

    # 3) Without Reverie: active Life Flask stripped + Herbalism flask-uptime padding flagged
    assert any(sf.flag == "Flask 1" for sf in audit_before.stripped_flags)
    assert "herbalism_flask_uptime_padding" in audit_before.warning_codes
    assert "reverie_constant_life_flask_synergy" not in audit_before.warning_codes

    # 4) Equipping Fox Idol restores Bonded auditing for non-Shaman
    shared_pob_service.equip_item(
        "Rarity: RARE\nFox Chest\nHexer's Robe\nSockets: S S\n"
        "Rune: Rabbit Idol\nRune: Fox Idol\nImplicits: 0\n+50 to maximum Energy Shield",
        target_slot="Body Armour",
        slot=slot,
    )
    audit_fox = shared_pob_service.audit_build(slot=slot)
    assert any(m.line.startswith("Bonded:") for m in audit_fox.unparsed_modifiers)

    # 5) Real Shaman fixture (`shaman-01`) preserves full Shaman Bonded auditing
    shared_pob_service.load_build(_load_fixture_code("shaman-01"), slot="p1_shaman01")
    shaman_audit = shared_pob_service.audit_build(slot="p1_shaman01")
    assert any(m.line.startswith("Bonded:") for m in shaman_audit.unparsed_modifiers)

    # 6) Equipping Reverie + non-unique Life Flask exempts Flask 1 & Herbalism and emits info note
    shared_pob_service.equip_item(
        "Rarity: UNIQUE\nReverie\nShaman Mantle\nVariant: Current\nSelected Variant: 3\n"
        "Implicits: 1\nGrants Skill: Level 20 Rite of Restoration\n"
        "120% increased Armour and Energy Shield\n-10% to Fire Resistance\n"
        "+20% to Chaos Resistance\nCannot use Life Flasks\n"
        "Non-Unique Life Flasks apply their Effects constantly\n"
        "Recovery from Life Flasks cannot be Instant\n"
        "Recovery from your Life Flasks cannot be applied to anything other than you\n"
        "50% less Life Flask Recovery",
        target_slot="Body Armour",
        slot=slot,
    )
    audit_reverie = shared_pob_service.audit_build(slot=slot)
    assert all(sf.flag != "Flask 1" for sf in audit_reverie.stripped_flags)
    assert "herbalism_flask_uptime_padding" not in audit_reverie.warning_codes
    assert "reverie_constant_life_flask_synergy" in audit_reverie.warning_codes
    rev_um = next(
        u
        for u in audit_reverie.unmodeled_mechanics
        if u.code == "reverie_constant_life_flask_synergy"
    )
    assert rev_um.severity == "info"
    assert "Herbalism I" in rev_um.skill_or_item
    assert "does not natively model" in rev_um.reason

    # 7) Replacing non-unique Life Flask with UNIQUE Life Flask removes Reverie exemption
    shared_pob_service.equip_item(
        "Rarity: UNIQUE\nOlroth's Resolve\nUltimate Life Flask\nVersion: Current\n"
        "Implicits: 0\n100% increased Charges per use\n"
        "Regenerate 5% of maximum Runic Ward per second during Effect",
        target_slot="Flask 1",
        slot=slot,
        active=True,
    )
    audit_unique_flask = shared_pob_service.audit_build(slot=slot)
    assert any(sf.flag == "Flask 1" for sf in audit_unique_flask.stripped_flags)
    assert "reverie_constant_life_flask_synergy" not in audit_unique_flask.warning_codes
    assert "herbalism_flask_uptime_padding" in audit_unique_flask.warning_codes
