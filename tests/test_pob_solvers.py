# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

import pytest

from poe2brain.knowledge.service import KnowledgeService
from poe2brain.pob.fix_gaps import (
    _compute_catalyst_gain,
    _extract_scalable_jewellery_lines,
    _parse_jewellery_catalyst_state,
    _parse_stat_gains,
    fix_build_gaps,
)
from poe2brain.pob.service import BuildService
from poe2brain.pob.spirit import (
    SpiritSkillReservation,
    _lookup_skill_mechanics,
    optimize_spirit_reservations,
    solve_spirit_knapsack,
)
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

_SIMULATED_RUNE_GAINS: dict[str, dict[str, float]] = {
    "Greater Desert Rune": {"FireResist": 18.0},
    "Greater Glacial Rune": {"ColdResist": 18.0},
    "Greater Storm Rune": {"LightningResist": 18.0},
    "Soul Core of Tacati": {"ChaosResist": 13.0},
    "Greater Robust Rune": {"Str": 12.0},
    "Perfect Robust Rune": {"Str": 15.0},
    "Greater Adept Rune": {"Dex": 12.0},
    "Perfect Adept Rune": {"Dex": 15.0},
    "Greater Resolve Rune": {"Int": 12.0},
    "Perfect Resolve Rune": {"Int": 15.0},
}


class FakePob2Bridge:
    """In-memory mock of Pob2Bridge supporting slots, equip_item rune rewrites,
    calc_breakdown, search_passive_tree, and audit_build for deterministic unit tests.
    """

    request_timeout: float = 30.0

    def __init__(
        self,
        summary: Mapping[str, Any],
        *,
        passive_matches: Mapping[str, list[dict[str, Any]]] | None = None,
        spirit_calc_payload: Mapping[str, Any] | None = None,
        audit_payload: Mapping[str, Any] | None = None,
    ) -> None:
        self.slots: dict[str, dict[str, Any]] = {"main": copy.deepcopy(dict(summary))}
        self.active_slot: str = "main"
        self.passive_matches: dict[str, list[dict[str, Any]]] = {
            k.lower(): copy.deepcopy(v) for k, v in (passive_matches or {}).items()
        }
        self.spirit_calc_payload = copy.deepcopy(dict(spirit_calc_payload or {}))
        self.audit_payload = copy.deepcopy(dict(audit_payload or {}))
        self.equipped_calls: list[tuple[str, str, str]] = []
        self.deleted_slots: list[str] = []
        self.audit_build_calls: int = 0

    def close(self) -> None:
        pass

    def _extract_runes(self, raw_text: str) -> list[str]:
        out: list[str] = []
        for ln in raw_text.splitlines():
            s = ln.strip()
            if s.startswith("Rune:"):
                rn = s.removeprefix("Rune:").strip()
                if rn:
                    out.append(rn)
        return out

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        p = dict(params or {})
        slot = str(p.get("slot") or self.active_slot)

        if method == "get_build_summary":
            data = copy.deepcopy(self.slots[slot])
            data.setdefault("slot", slot)
            if not p.get("includeItemRaw"):
                for it in data.get("items") or []:
                    if isinstance(it, dict):
                        it.pop("raw", None)
            if p.get("includeWeaponSwap") and "weaponSwap" not in data:
                if "weaponSwap" in self.audit_payload:
                    data["weaponSwap"] = copy.deepcopy(self.audit_payload["weaponSwap"])
            return data

        if method == "clone_slot":
            src = str(p["source"])
            dst = str(p["target"])
            self.slots[dst] = copy.deepcopy(self.slots[src])
            self.slots[dst]["slot"] = dst
            if p.get("activate"):
                self.active_slot = dst
            return {"ok": True, "source": src, "target": dst}

        if method == "switch_slot":
            self.active_slot = slot
            return {"ok": True, "slot": slot}

        if method == "delete_slot":
            self.deleted_slots.append(slot)
            self.slots.pop(slot, None)
            return {"ok": True, "slot": slot}

        if method == "equip_item":
            target_slot = str(p["targetSlot"])
            item_text = str(p["itemText"])
            self.equipped_calls.append((slot, target_slot, item_text))
            state = self.slots[slot]
            stats = state["stats"]
            old_runes: list[str] = []
            for it in state.get("items") or []:
                if it.get("slot") == target_slot:
                    old_runes = list(it.get("runes") or [])
                    new_runes = self._extract_runes(item_text)
                    it["runes"] = new_runes
                    it["raw"] = item_text
                    # Apply exact net rune stat delta on the scratch slot
                    for rn in old_runes:
                        for stat_k, val in _SIMULATED_RUNE_GAINS.get(rn, {}).items():
                            stats[stat_k] = float(stats.get(stat_k, 0.0)) - val
                    for rn in new_runes:
                        for stat_k, val in _SIMULATED_RUNE_GAINS.get(rn, {}).items():
                            stats[stat_k] = float(stats.get(stat_k, 0.0)) + val
                    # Cap displayed elemental resists at 75 while tracking overcap
                    for elem in ("Fire", "Cold", "Lightning"):
                        rk = f"{elem}Resist"
                        ok = f"{elem}ResistOverCap"
                        total_r = float(stats.get(rk, 0.0)) + float(stats.get(ok, 0.0))
                        if total_r > 75.0:
                            stats[rk] = 75.0
                            stats[ok] = total_r - 75.0
                            stats[f"Missing{elem}Resist"] = 0.0
                        else:
                            stats[rk] = total_r
                            stats[ok] = 0.0
                            stats[f"Missing{elem}Resist"] = max(0.0, 75.0 - total_r)
                    break
            return {"ok": True, "slot": slot, "targetSlot": target_slot}

        if method == "search_passive_tree":
            query = str(p.get("query") or "").strip().lower()
            max_dist = int(p.get("maxPathDist") or 30)
            matches = [
                m
                for m in self.passive_matches.get(query, [])
                if m.get("pathDist") is not None and int(m["pathDist"]) <= max_dist
            ]
            return {
                "slot": slot,
                "query": query,
                "matches": matches,
                "plannedNotables": [],
                "plannedPathNodeIds": [],
                "pointsUsed": 0,
                "dpsDelta": 0.0,
                "ehpDelta": 0.0,
            }

        if method == "calc_breakdown":
            if self.spirit_calc_payload:
                return copy.deepcopy(self.spirit_calc_payload)
            return {
                "slot": slot,
                "query": str(p.get("query") or ""),
                "skillGroup": 1,
                "activeSkillName": "Spark",
                "matchedOutputs": [],
                "formulaBreakdowns": [],
                "modifierCountTotal": 0,
                "modifiers": [],
                "sourceTotals": {},
                "warnings": [],
            }

        if method == "audit_build":
            self.audit_build_calls += 1
            if self.audit_payload:
                return copy.deepcopy(self.audit_payload)
            base = copy.deepcopy(self.slots[slot])
            return {
                "slot": slot,
                "character": base.get("character") or {},
                "skills": base.get("skills") or {},
                "tree": base.get("tree") or {},
                "items": base.get("items") or [],
                "rawStats": base.get("stats") or {},
                "sustainableStats": base.get("stats") or {},
                "unselectedQuestRewards": (base.get("config") or {}).get(
                    "unselectedQuestRewards", []
                ),
                "culprits": [],
                "unparsedModifiers": [],
            }

        raise AssertionError(f"Unexpected bridge method call: {method}({p})")


def _make_service(bridge: FakePob2Bridge) -> BuildService:
    return BuildService(bridge=bridge, owns_bridge=False)


# ==============================================================================
# 1. fix_build_gaps tests
# ==============================================================================


def test_fix_gaps_full_cascade_with_quests_runes_catalysts_passives_and_pob_verify() -> None:
    """Exercise all 5 stages end-to-end: quest rewards, overwriteable vs socket-bound runes,
    jewellery 20% catalyst math, passive node fallback + exact 0.5.5 Gold cost, and PoB2
    scratch-slot verification.
    """
    summary = {
        "character": {"level": 88, "className": "Sorceress", "ascendancyName": "Stormweaver"},
        "stats": {
            "FireResist": 49.0,  # gap 26: Blackjaw +10, Helmet Greater Desert Rune +18 -> 0
            "ColdResist": 57.0,  # gap 18: Boots Greater Glacial Rune +18 -> 0
            "LightningResist": 75.0,
            "MissingFireResist": 26.0,
            "MissingColdResist": 18.0,
            "MissingLightningResist": 0.0,
            "ChaosResist": 35.0,  # gap 25: Gloves Tacati +13, Ring 2 Chayula +6, passive +10 -> 0
            "ChaosInoculation": False,
            "Str": 70,
            "ReqStr": 100,  # gap 30: Ngamahu +5, Weapon 1 Perfect Robust +15, Ring 1 +4, node +10
            "Dex": 90,
            "ReqDex": 80,
            "Int": 180,
            "ReqInt": 150,
            "Life": 1800.0,
            "EnergyShield": 2400.0,
            "EffectiveDPS": 120000.0,
            "TotalEHP": 22000.0,
        },
        "skills": {"socketGroups": [], "spiritReservations": []},
        "tree": {"allocatedCount": 95, "notables": [], "keystones": [], "ascendancyNodes": []},
        "config": {
            "unselectedQuestRewards": [
                {
                    "key": "questAct3JiquaniBlackjaw",
                    "act": "Act 3",
                    "area": "Jiquani's Machinarium",
                    "source": "Blackjaw",
                    "kind": "fixed",
                    "selected": False,
                    "reward": "+10% to Fire Resistance",
                    "options": [],
                },
                {
                    "key": "questAct4HallsNgamahu",
                    "act": "Act 4",
                    "area": "Halls Of The Dead",
                    "source": "Ngamahu's Test",
                    "kind": "choice",
                    "selected": False,
                    "reward": None,
                    "options": ["+5 to Strength", "+5% to Fire Resistance"],
                },
                {
                    "key": "questInterlude2Qimah",
                    "act": "Interlude 2",
                    "area": "Qimah",
                    "source": "Seven Pillars",
                    "kind": "choice",
                    "selected": False,
                    "reward": None,
                    "options": [
                        "5% increased Experience Gain; -5% to all Elemental Resistances",
                        "3% increased Movement Speed",
                    ],
                },
            ]
        },
        "items": [
            {
                "slot": "Helmet",
                "name": "Atziri Crown",
                "baseName": "Kamasan Tiara",
                "type": "Helmet",
                "corrupted": False,
                "runeSockets": 2,
                # Atziri's Soul Core of Devotion is is_socket_bound=1 in SQLite 0.5.5!
                "runes": ["Atziri's Soul Core of Devotion", "Greater Iron Rune"],
                "raw": (
                    "Rarity: RARE\nAtziri Crown\nKamasan Tiara\nSockets: S S\n"
                    "Rune: Atziri's Soul Core of Devotion\nRune: Greater Iron Rune\n"
                    "Implicits: 0\n+120 to maximum Energy Shield"
                ),
            },
            {
                "slot": "Boots",
                "name": "Wind Stride",
                "baseName": "Straw Sandals",
                "type": "Boots",
                "corrupted": False,
                "runeSockets": 1,
                "runes": [],
                "raw": (
                    "Rarity: RARE\nWind Stride\nStraw Sandals\nSockets: S\n"
                    "Implicits: 0\n25% increased Movement Speed"
                ),
            },
            {
                "slot": "Gloves",
                "name": "Shadow Grips",
                "baseName": "Gauze Wraps",
                "type": "Gloves",
                "corrupted": False,
                "runeSockets": 1,
                "runes": [],
                "raw": (
                    "Rarity: RARE\nShadow Grips\nGauze Wraps\nSockets: S\n"
                    "Implicits: 0\n+60 to maximum Energy Shield"
                ),
            },
            {
                "slot": "Weapon 1",
                "name": "Storm Spire",
                "baseName": "Attuned Wand",
                "type": "Wand",
                "corrupted": False,
                "runeSockets": 1,
                "runes": ["Greater Iron Rune"],
                "raw": (
                    "Rarity: RARE\nStorm Spire\nAttuned Wand\nSockets: S\n"
                    "Rune: Greater Iron Rune\nImplicits: 0\n55% increased Spell Damage"
                ),
            },
            {
                "slot": "Ring 1",
                "name": "Titan Band",
                "baseName": "Ruby Ring",
                "type": "Ring",
                "corrupted": False,
                "runeSockets": 0,
                "runes": [],
                "raw": (
                    "Rarity: RARE\nTitan Band\nRuby Ring\nImplicits: 1\n"
                    "+25% to Fire Resistance\n"
                    "+22 to Strength\n"
                    "+60 to maximum Life"
                ),
            },
            {
                "slot": "Ring 2",
                "name": "Dusk Loop",
                "baseName": "Amethyst Ring",
                "type": "Ring",
                "corrupted": False,
                "runeSockets": 0,
                "runes": [],
                "raw": (
                    "Rarity: RARE\nDusk Loop\nAmethyst Ring\nImplicits: 1\n"
                    "+13% to Chaos Resistance\n"
                    "+20% to Chaos Resistance"
                ),
            },
            {
                "slot": "Amulet",
                "name": "Corrupted Charm",
                "baseName": "Amber Amulet",
                "type": "Amulet",
                "corrupted": True,
                "runeSockets": 0,
                "runes": [],
                "raw": (
                    "Rarity: RARE\nCorrupted Charm\nAmber Amulet\nImplicits: 1\n"
                    "+30 to Strength\n+30% to Cold Resistance\nCorrupted"
                ),
            },
        ],
    }

    passive_matches = {
        "strength": [
            {
                "nodeId": 41201,
                "name": "Brute Strength",
                "type": "Notable",
                "pathDist": 2,
                "pathNodeIds": [41200, 41201],
                "stats": ["+10 to Strength", "+15 to maximum Life"],
            },
            {
                "nodeId": 41299,
                "name": "Distant Titan",
                "type": "Notable",
                "pathDist": 5,
                "pathNodeIds": [1, 2, 3, 4, 41299],
                "stats": ["+30 to Strength"],
            },
        ],
        "chaos resistance": [
            {
                "nodeId": 42100,
                "name": "Wither Ward",
                "type": "Notable",
                "pathDist": 1,
                "pathNodeIds": [42100],
                "stats": ["+10% to Chaos Resistance"],
            }
        ],
    }

    bridge = FakePob2Bridge(summary, passive_matches=passive_matches)
    svc = _make_service(bridge)

    report = fix_build_gaps(
        svc,
        slot="main",
        target_ele_resist=75.0,
        target_chaos_resist=60.0,
        attr_buffer=0,
        max_passive_points=3,
        verify_in_pob=True,
    )

    # Initial deficits accurately captured
    assert report.deficits_before.fire_resist_gap == 26.0
    assert report.deficits_before.cold_resist_gap == 18.0
    assert report.deficits_before.lightning_resist_gap == 0.0
    assert report.deficits_before.chaos_resist_gap == 25.0
    assert report.deficits_before.str_gap == 30

    # Stage 1: Quest rewards picked Blackjaw (+10 Fire) and Ngamahu's Test (+5 Str),
    # skipping Qimah's negative-resist Experience option.
    quest_steps = [s for s in report.steps if s.stage == "quest_rewards"]
    assert len(quest_steps) == 2
    assert any("Blackjaw" in s.slot_or_target and s.gains.get("fire") == 10.0 for s in quest_steps)
    assert any("Ngamahu" in s.slot_or_target and s.gains.get("str") == 5.0 for s in quest_steps)
    assert not any("Qimah" in s.slot_or_target for s in quest_steps)

    # Stage 2: Socket-bound augment on Helmet MUST be preserved verbatim in PoB2 equip_item call!
    # Cold gap (18%) > Fire gap after Blackjaw (16%), so Helmet gets Glacial & Boots Desert.
    assert report.pob_verified is True
    assert any("Atziri's Soul Core of Devotion" in n for n in report.notes)
    helmet_calls = [txt for (_s, eq, txt) in bridge.equipped_calls if eq == "Helmet"]
    assert len(helmet_calls) == 1
    assert "Rune: Atziri's Soul Core of Devotion" in helmet_calls[0]
    assert "Rune: Greater Glacial Rune" in helmet_calls[0]
    assert "Rune: Greater Iron Rune" not in helmet_calls[0]

    # Scratch slot must be cleaned up cleanly after PoB2 verification
    assert len(bridge.deleted_slots) == 1
    assert bridge.deleted_slots[0].startswith("__fixgaps_")
    assert bridge.active_slot == "main"

    rune_steps = [s for s in report.steps if s.stage == "rune_swaps"]
    assert len(rune_steps) == 4
    assert all(s.verified_in_pob for s in rune_steps)
    assert any(
        "Boots" in s.slot_or_target and "Greater Desert Rune" in s.action for s in rune_steps
    )
    assert any(
        "Gloves" in s.slot_or_target and "Soul Core of Tacati" in s.action for s in rune_steps
    )
    # Weapon 1 received Perfect Robust Rune (+15 Str) for the 25-point Str gap (>12!)
    assert any(
        "Weapon 1" in s.slot_or_target and "Perfect Robust Rune" in s.action for s in rune_steps
    )
    assert report.pob_verified_attributes_after["str"] == 85  # 70 + 15
    assert report.pob_verified_resists_after["cold"] == 75.0
    assert report.pob_verified_resists_after["chaos"] == 48.0  # 35 + 13

    # Stage 3: Jewellery 20% catalysts applied to Ring 1 & Ring 2, NEVER to Corrupted Amulet!
    cat_steps = [s for s in report.steps if s.stage == "jewellery_catalysts"]
    assert any("Ring 1" in s.slot_or_target and "Adaptive Catalyst" in s.action for s in cat_steps)
    ring1_step = next(s for s in cat_steps if "Ring 1" in s.slot_or_target)
    # floor(22 * 0.20) = 4 Str
    assert ring1_step.gains["str"] == 4.0
    assert any("Ring 2" in s.slot_or_target and "Chayula's Catalyst" in s.action for s in cat_steps)
    ring2_step = next(s for s in cat_steps if "Ring 2" in s.slot_or_target)
    # floor(13*0.20)=2 + floor(20*0.20)=4 = 6% Chaos
    assert ring2_step.gains["chaos"] == 6.0
    assert not any("Amulet" in s.slot_or_target for s in cat_steps)

    # Stage 4: Passive nodes resolved Str (+10, 2 pts) and Chaos (+10, 1 pt) within 3-pt budget
    passive_steps = [s for s in report.steps if s.stage == "passive_nodes"]
    assert len(passive_steps) == 2
    gold_lvl88 = estimate_poe2_gold_respec(88).gold_per_passive_point
    str_node_step = next(s for s in passive_steps if "Brute Strength" in s.action)
    assert f"{2 * gold_lvl88:,} Gold" in str_node_step.cost_summary
    chaos_node_step = next(s for s in passive_steps if "Wither Ward" in s.action)
    assert f"{gold_lvl88:,} Gold" in chaos_node_step.cost_summary

    # Stage 5: Every gap fully resolved!
    assert report.all_gaps_resolved is True
    assert not report.deficits_after.has_any_gap()
    assert report.next_gear_recommendations == []


def test_fix_gaps_ci_skips_chaos_and_preserves_existing_resist_runes() -> None:
    """Chaos Inoculation (chaos_immune=True) must skip chaos deficit completely,
    and existing helpful elemental resist runes must not be overwritten when fixing another resist.
    """
    summary = {
        "character": {"level": 92, "className": "Witch", "ascendancyName": "Chronomancer"},
        "stats": {
            "FireResist": 75.0,
            "ColdResist": 57.0,  # gap 18
            "LightningResist": 75.0,
            "MissingFireResist": 0.0,
            "MissingColdResist": 18.0,
            "MissingLightningResist": 0.0,
            "ChaosResist": 0.0,  # 0%, but CI!
            "ChaosInoculation": True,
            "Str": 30,
            "ReqStr": 20,
            "Dex": 40,
            "ReqDex": 30,
            "Int": 220,
            "ReqInt": 180,
        },
        "skills": {"socketGroups": [], "spiritReservations": []},
        "tree": {
            "allocatedCount": 100,
            "notables": [],
            "keystones": [{"id": 1, "name": "Chaos Inoculation"}],
            "ascendancyNodes": [],
        },
        "config": {"unselectedQuestRewards": []},
        "items": [
            {
                "slot": "Body Armour",
                "name": "Hexer Robe",
                "baseName": "Hexer's Robe",
                "type": "Body Armour",
                "corrupted": False,
                "runeSockets": 2,
                "runes": ["Greater Desert Rune", "Greater Iron Rune"],
                "raw": (
                    "Rarity: RARE\nHexer Robe\nHexer's Robe\nSockets: S S\n"
                    "Rune: Greater Desert Rune\nRune: Greater Iron Rune\n"
                    "Implicits: 0\n+200 to maximum Energy Shield"
                ),
            }
        ],
    }

    bridge = FakePob2Bridge(summary)
    svc = _make_service(bridge)

    report = fix_build_gaps(
        svc,
        slot="main",
        target_ele_resist=75.0,
        target_chaos_resist=60.0,
        verify_in_pob=True,
    )

    assert report.chaos_immune is True
    assert report.deficits_before.chaos_resist_gap == 0.0
    assert report.deficits_before.cold_resist_gap == 18.0
    assert report.all_gaps_resolved is True
    assert not any("Tacati" in s.action for s in report.steps)

    # Greater Desert Rune MUST remain alongside the new Greater Glacial Rune so Fire stays 75%!
    body_calls = [txt for (_s, eq, txt) in bridge.equipped_calls if eq == "Body Armour"]
    assert len(body_calls) == 1
    assert "Rune: Greater Desert Rune" in body_calls[0]
    assert "Rune: Greater Glacial Rune" in body_calls[0]
    assert report.pob_verified_resists_after["fire"] == 75.0
    assert report.pob_verified_resists_after["cold"] == 75.0


def test_fix_gaps_overcap_target_attr_buffer_and_remaining_recommendations() -> None:
    """Support overcap resist targets (>75%) using FireResistOverCap, attr_buffer margins,
    and concise next_gear_recommendations when sockets/catalysts/passives cannot close all gaps.
    """
    summary = {
        "character": {"level": 80},
        "stats": {
            "FireResist": 75.0,
            "FireResistOverCap": 10.0,  # effective 85% -> gap 10 vs target 95%
            "ColdResist": 75.0,
            "ColdResistOverCap": 25.0,  # effective 100% -> gap 0 vs target 95%
            "LightningResist": 75.0,
            "LightningResistOverCap": 20.0,  # effective 95% -> gap 0 vs target 95%
            "ChaosResist": 60.0,
            "ChaosInoculation": False,
            "Str": 100,
            "ReqStr": 100,  # gap 15 when attr_buffer=15
            "Dex": 50,
            "ReqDex": 0,
            "Int": 50,
            "ReqInt": 0,
        },
        "skills": {"socketGroups": [], "spiritReservations": []},
        "tree": {"allocatedCount": 80, "notables": [], "keystones": [], "ascendancyNodes": []},
        "config": {"unselectedQuestRewards": []},
        "items": [],
    }
    bridge = FakePob2Bridge(summary)
    svc = _make_service(bridge)

    report = fix_build_gaps(
        svc,
        target_ele_resist=95.0,
        target_chaos_resist=60.0,
        attr_buffer=15,
        max_passive_points=0,
        verify_in_pob=False,
    )

    assert report.deficits_before.fire_resist_gap == 10.0
    assert report.deficits_before.cold_resist_gap == 0.0
    assert report.deficits_before.lightning_resist_gap == 0.0
    assert report.deficits_before.str_gap == 15
    assert report.deficits_before.dex_gap == 0
    assert report.all_gaps_resolved is False
    assert len(report.next_gear_recommendations) == 2
    assert any("Fire" in rec for rec in report.next_gear_recommendations)
    assert any("STR" in rec for rec in report.next_gear_recommendations)


def test_fix_gaps_jewellery_catalyst_helpers_exact_math() -> None:
    """Verify exact +20% catalyst math for single/dual/all rolls, top-up from 10%,
    and skipping already-20% matching catalyst or enchant lines.
    """
    raw_ring = (
        "Rarity: RARE\nPrism Ring\nPrismatic Ring\nQuality (Attribute Modifiers): +10%\n"
        "Implicits: 1\n+15% to all Elemental Resistances\n"
        "{enchant}Allocates +30 to Strength\n"
        "+22 to Strength and Dexterity\n"
        "+16 to all Attributes\n"
    )
    q, cat_kind, unmod = _parse_jewellery_catalyst_state(raw_ring)
    assert q == 10
    assert cat_kind == "attribute"
    assert unmod is False

    lines = _extract_scalable_jewellery_lines(raw_ring)
    assert not any("Allocates" in ln for ln in lines)

    # Adaptive Catalyst top-up from 10% -> 20% on +22 (base 20: floor(4)-floor(2)=2)
    # and +16 (base 15: floor(3)-floor(1.5)=2)
    _, a_gain = _compute_catalyst_gain(
        lines,
        catalyst_kind="attribute",
        trigger_keys=("str", "dex", "int"),
        existing_quality=10,
        existing_catalyst="attribute",
    )
    assert a_gain == {"str": 4, "dex": 4, "int": 2}

    # Already at 20% same catalyst returns zero gain
    _, zero_gain = _compute_catalyst_gain(
        lines,
        catalyst_kind="attribute",
        trigger_keys=("str", "dex", "int"),
        existing_quality=20,
        existing_catalyst="attribute",
    )
    assert zero_gain == {}

    # Xoph's Catalyst scales "+15% to all Elemental Resistances" by +3% each
    r_gain, _ = _compute_catalyst_gain(
        lines,
        catalyst_kind="fire",
        trigger_keys=("fire",),
        existing_quality=10,
        existing_catalyst="attribute",
    )
    assert r_gain == {"fire": 3.0, "cold": 3.0, "lightning": 3.0}

    # Parser ignores negative resist lines and handles dual attributes cleanly
    rg, ag = _parse_stat_gains(
        "+12% to Fire and Cold Resistances; +10 to Strength and Intelligence; "
        "-5% to Fire Resistance"
    )
    assert rg == {"fire": 12.0, "cold": 12.0}
    assert ag == {"str": 10, "int": 10}


# ==============================================================================
# 2. optimize_spirit_reservations & exact 0/1 knapsack tests
# ==============================================================================


def test_real_sqlite_spirit_skill_mechanics_lookup() -> None:
    """Verify real Patch 0.5.5 SQLite skill_mechanics lookups for key Spirit buffs & supports."""
    ks = KnowledgeService()
    expected = {
        "Clarity I": 10,
        "Precision I": 10,
        "Cannibalism I": 15,
        "Herbalism I": 15,
        "Vitality I": 20,
        "Ghost Dance": 30,
        "Wind Dancer": 30,
        "Grim Feast": 30,
        "Herald of Ice": 30,
        "Herald of Thunder": 30,
        "Herald of Ash": 30,
        "Arctic Armour": 30,
        "Convalescence": 30,
        "Blink": 60,
        "Archmage": 100,
    }
    for name, exp_cost in expected.items():
        resolved, cost, _stypes = _lookup_skill_mechanics(ks, name)
        assert resolved == name
        assert cost == exp_cost, f"Expected {name} = {exp_cost} Spirit, got {cost}"

    # Shorthand without Roman numeral ("Clarity") resolves cleanly to "Clarity I" (10)
    resolved_short, cost_short, _ = _lookup_skill_mechanics(ks, "Clarity")
    assert resolved_short == "Clarity I"
    assert cost_short == 10


def test_solve_spirit_knapsack_exact_non_greedy_optimality() -> None:
    """Exact 0/1 DP must beat greedy on non-greedy cases:
    Budget 60: Item A (cost 45, value 50.0, density 1.111) vs Item B (30, 32.0) + Item C (30, 32.0).
    Greedy picks A (value 50.0); exact 0/1 DP MUST pick B + C (cost 60, value 64.0).
    """
    items = [
        SpiritSkillReservation(
            skill_name="HighDensity45",
            cost=45,
            value_score=50.0,
            is_equipped=False,
        ),
        SpiritSkillReservation(
            skill_name="PairOptionA",
            cost=30,
            value_score=32.0,
            is_equipped=False,
        ),
        SpiritSkillReservation(
            skill_name="PairOptionB",
            cost=30,
            value_score=32.0,
            is_equipped=False,
        ),
    ]

    selected, dropped, infeasible, reason = solve_spirit_knapsack(items, capacity=60)
    assert infeasible is False
    assert reason is None
    selected_names = {it.skill_name for it in selected}
    assert selected_names == {"PairOptionA", "PairOptionB"}
    assert sum(it.cost for it in selected) == 60
    assert sum(it.value_score for it in selected) == pytest.approx(64.0)
    assert [it.skill_name for it in dropped] == ["HighDensity45"]


def test_optimize_spirit_normal_headroom_provenance_support_adders_and_both_weapon_sets() -> None:
    """Audit both Weapon Set 1 and Weapon Set 2, extract Spirit provenance from explain_calc,
    detect Spirit support adders, and pack verified SQLite candidates into free Spirit headroom.
    """
    summary = {
        "character": {"level": 85, "className": "Monk", "ascendancyName": "Invoker"},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 160,
            "SpiritReserved": 70,
            "SpiritUnreserved": 90,
            "EnergyShield": 2800.0,
            "Evasion": 4500.0,
            "Life": 1600.0,
            "Mana": 600.0,
            "ManaRegenRecovery": 15.0,
            "ManaPerSecondCost": 28.0,
            "CritChance": 35.0,
            "ChaosInoculation": False,
        },
        "skills": {
            "itemTabWeaponSet": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Tempest Flurry",
                    "weaponSet": "Set 1",
                    "gems": [{"name": "Tempest Flurry", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Herald of Ice",
                    "weaponSet": "Both",
                    "gems": [
                        {"name": "Herald of Ice", "isSupport": False, "enabled": True},
                        {"name": "Clarity I", "isSupport": True, "enabled": True},
                    ],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "mainActiveSkillName": "Ghost Dance",
                    "weaponSet": "Set 1",
                    "gems": [{"name": "Ghost Dance", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 4,
                    "enabled": True,
                    "mainActiveSkillName": "Blink",
                    "weaponSet": "Set 2",
                    "gems": [{"name": "Blink", "isSupport": False, "enabled": True}],
                },
            ],
            "spiritReservations": [
                {
                    "groupIndex": 2,
                    "skillName": "Herald of Ice",
                    "enabled": True,
                    "weaponSet": "Both",
                    "activeInWeaponSet": True,
                    "baseFlat": 30,
                    "basePercent": 0,
                    "reserved": 40,  # 30 base + 10 Clarity I
                },
                {
                    "groupIndex": 3,
                    "skillName": "Ghost Dance",
                    "enabled": True,
                    "weaponSet": "Set 1",
                    "activeInWeaponSet": True,
                    "baseFlat": 30,
                    "basePercent": 0,
                    "reserved": 30,
                },
                {
                    "groupIndex": 4,
                    "skillName": "Blink",
                    "enabled": True,
                    "weaponSet": "Set 2",
                    "activeInWeaponSet": False,
                    "baseFlat": 60,
                    "basePercent": 0,
                    "reserved": 0,
                },
            ],
        },
        "tree": {"allocatedCount": 90, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [
            {"slot": "Weapon 1", "name": "Crackling Quarterstaff", "type": "Quarterstaff"},
        ],
        "config": {"unselectedQuestRewards": []},
    }

    calc_payload = {
        "slot": "main",
        "query": "Spirit",
        "skillGroup": 1,
        "activeSkillName": "Tempest Flurry",
        "matchedOutputs": [{"key": "Spirit", "value": 160}],
        "formulaBreakdowns": [],
        "modifierCountTotal": 3,
        "modifiers": [
            {
                "statName": "Spirit",
                "modType": "BASE",
                "value": 100,
                "sourceType": "Config",
                "sourceLabel": "Campaign Quests",
                "flags": "",
            },
            {
                "statName": "Spirit",
                "modType": "BASE",
                "value": 60,
                "sourceType": "Item",
                "sourceLabel": "Spirit Amulet (Amulet)",
                "flags": "",
            },
        ],
        "sourceTotals": {},
        "warnings": [],
    }

    bridge = FakePob2Bridge(summary, spirit_calc_payload=calc_payload)
    svc = _make_service(bridge)

    report = optimize_spirit_reservations(svc, slot="main", objective="balanced")

    # Both Weapon Set 1 and Weapon Set 2 pools audited
    assert len(report.weapon_set_pools) == 2
    ws1, ws2 = report.weapon_set_pools[0], report.weapon_set_pools[1]
    assert ws1.weapon_set == 1 and ws1.spirit_total == 160 and ws1.spirit_reserved == 70
    assert ws1.spirit_unreserved == 90 and ws1.is_overflowing is False
    assert ws2.weapon_set == 2 and ws2.spirit_total == 160 and ws2.spirit_reserved == 100
    assert ws2.spirit_unreserved == 60 and "Blink" in ws2.active_skill_names

    # Provenance rows extracted from explain_calc("Spirit")
    assert len(report.spirit_sources) == 2
    assert sum(src.amount for src in report.spirit_sources) == 160.0

    # Support adder Clarity I (+10) detected on Herald of Ice
    herald = next(r for r in report.current_reservations if r.skill_name == "Herald of Ice")
    assert "Clarity I (+10)" in herald.support_adders

    # Free headroom (90 Spirit >= 10) packed archetype-appropriate SQLite candidates
    assert report.infeasible_locks is False
    assert report.reserved_after <= 160
    assert len(report.added_candidates) >= 1
    assert report.next_breakpoint.kind == "unlock_skill"
    assert report.next_breakpoint.additional_spirit_needed > 0
    assert any("Soul Core of Azcapa" in w for w in report.next_breakpoint.ways_to_gain)
    assert any("Carved Majesty" in w for w in report.next_breakpoint.ways_to_gain)


def test_optimize_spirit_overflow_resolution_locks_excludes_and_extra_spirit() -> None:
    """Verify overflow resolution, include_skills lock (feasible & infeasible), exclude_skills,
    extra_spirit headroom, and missing campaign Spirit (<100) breakpoint guidance.
    """
    summary = {
        "character": {"level": 72, "className": "Sorceress", "ascendancyName": "Stormweaver"},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 70,  # Missing +30 campaign Spirit!
            "SpiritReserved": 100,  # Overflowing by 30!
            "SpiritUnreserved": -30,
            "EnergyShield": 1800.0,
            "Life": 1200.0,
            "ChaosInoculation": False,
        },
        "skills": {
            "itemTabWeaponSet": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Ghost Dance",
                    "weaponSet": "Both",
                    "gems": [{"name": "Ghost Dance", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Grim Feast",
                    "weaponSet": "Both",
                    "gems": [{"name": "Grim Feast", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "mainActiveSkillName": "Arctic Armour",
                    "weaponSet": "Both",
                    "gems": [{"name": "Arctic Armour", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 4,
                    "enabled": True,
                    "mainActiveSkillName": "Clarity I",
                    "weaponSet": "Both",
                    "gems": [{"name": "Clarity I", "isSupport": True, "enabled": True}],
                },
            ],
            "spiritReservations": [
                {
                    "groupIndex": 1,
                    "skillName": "Ghost Dance",
                    "enabled": True,
                    "weaponSet": "Both",
                    "activeInWeaponSet": True,
                    "baseFlat": 30,
                    "reserved": 30,
                },
                {
                    "groupIndex": 2,
                    "skillName": "Grim Feast",
                    "enabled": True,
                    "weaponSet": "Both",
                    "activeInWeaponSet": True,
                    "baseFlat": 30,
                    "reserved": 30,
                },
                {
                    "groupIndex": 3,
                    "skillName": "Arctic Armour",
                    "enabled": True,
                    "weaponSet": "Both",
                    "activeInWeaponSet": True,
                    "baseFlat": 30,
                    "reserved": 30,
                },
                {
                    "groupIndex": 4,
                    "skillName": "Clarity I",
                    "enabled": True,
                    "weaponSet": "Both",
                    "activeInWeaponSet": True,
                    "baseFlat": 10,
                    "reserved": 10,
                },
            ],
        },
        "tree": {"allocatedCount": 70, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [{"slot": "Weapon 1", "name": "Spark Wand", "type": "Wand"}],
        "config": {"unselectedQuestRewards": []},
    }

    bridge = FakePob2Bridge(summary)
    svc = _make_service(bridge)

    # 1. Default overflow resolution: budget 70 fits two 30-Spirit buffs + Clarity I (10) = 70!
    rep_over = optimize_spirit_reservations(svc, slot="main", objective="ehp")
    assert rep_over.weapon_set_pools[0].is_overflowing is True
    assert rep_over.reserved_after == 70
    assert rep_over.unreserved_after == 0
    assert len(rep_over.dropped_skills) == 1
    assert rep_over.next_breakpoint.kind == "resolve_overflow"
    assert rep_over.next_breakpoint.additional_spirit_needed == 30
    assert any("Campaign Spirit" in w for w in rep_over.next_breakpoint.ways_to_gain)

    # 2. Must-include lock + exclude_skills: lock Arctic Armour, exclude Grim Feast
    rep_lock = optimize_spirit_reservations(
        svc,
        slot="main",
        include_skills=["Arctic Armour"],
        exclude_skills=["Grim Feast"],
        objective="ehp",
    )
    sel_names = {s.skill_name for s in rep_lock.selected_skills}
    assert "Arctic Armour" in sel_names
    assert "Grim Feast" not in sel_names
    assert rep_lock.reserved_after <= 70
    assert rep_lock.infeasible_locks is False

    # 3. Infeasible include_skills lock: Archmage (100) + Blink (60) exceeds budget 70
    rep_infeas = optimize_spirit_reservations(
        svc,
        slot="main",
        include_skills=["Archmage", "Blink"],
    )
    assert rep_infeas.infeasible_locks is True
    assert rep_infeas.infeasible_reason is not None
    assert rep_infeas.next_breakpoint.kind == "resolve_overflow"
    assert rep_infeas.next_breakpoint.additional_spirit_needed == 90  # 160 - 70

    # 4. extra_spirit=30 resolves overflow completely so ALL 4 equipped skills fit!
    rep_extra = optimize_spirit_reservations(svc, slot="main", extra_spirit=30)
    assert rep_extra.capacity == 100
    assert rep_extra.reserved_after == 100
    assert rep_extra.unreserved_after == 0
    assert rep_extra.dropped_skills == []
    assert rep_extra.next_breakpoint.kind == "unlock_skill"


def test_optimize_spirit_objective_changes_selection_with_candidate_skills() -> None:
    """With capacity=60 and candidates Herald of Ice (30, DPS) + Herald of Thunder (30, DPS)
    vs Ghost Dance (30, EHP) + Grim Feast (30, EHP), dps vs ehp objectives pick the right pair.
    """
    summary = {
        "character": {"level": 80},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 60,
            "SpiritReserved": 0,
            "SpiritUnreserved": 60,
            "EnergyShield": 2200.0,
            "Evasion": 3000.0,
            "Life": 1500.0,
        },
        "skills": {"itemTabWeaponSet": 1, "socketGroups": [], "spiritReservations": []},
        "tree": {"allocatedCount": 80, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [{"slot": "Weapon 1", "name": "Fast Bow", "type": "Bow"}],
        "config": {"unselectedQuestRewards": []},
    }
    bridge = FakePob2Bridge(summary)
    svc = _make_service(bridge)

    cands = ["Herald of Ice", "Herald of Thunder", "Ghost Dance", "Grim Feast"]
    rep_dps = optimize_spirit_reservations(
        svc,
        candidate_skills=cands,
        exclude_skills=["Clarity I", "Precision I", "Cannibalism I", "Herbalism I", "Vitality I"],
        objective="dps",
    )
    rep_ehp = optimize_spirit_reservations(
        svc,
        candidate_skills=cands,
        exclude_skills=["Clarity I", "Precision I", "Cannibalism I", "Herbalism I", "Vitality I"],
        objective="ehp",
    )

    dps_names = {s.skill_name for s in rep_dps.selected_skills}
    ehp_names = {s.skill_name for s in rep_ehp.selected_skills}
    assert dps_names == {"Herald of Ice", "Herald of Thunder"}
    assert ehp_names == {"Ghost Dance", "Grim Feast"}


def test_fix_gaps_already_capped_returns_zero_steps() -> None:
    """An already-capped build returns all_gaps_resolved=True with zero repair steps."""
    summary = {
        "character": {"level": 90},
        "stats": {
            "FireResist": 75.0,
            "ColdResist": 75.0,
            "LightningResist": 75.0,
            "ChaosResist": 65.0,
            "Str": 120,
            "ReqStr": 100,
            "Dex": 120,
            "ReqDex": 100,
            "Int": 120,
            "ReqInt": 100,
        },
        "skills": {"socketGroups": [], "spiritReservations": []},
        "tree": {"allocatedCount": 95, "notables": [], "keystones": [], "ascendancyNodes": []},
        "config": {"unselectedQuestRewards": []},
        "items": [],
    }
    bridge = FakePob2Bridge(summary)
    svc = _make_service(bridge)

    report = fix_build_gaps(svc)
    assert report.all_gaps_resolved is True
    assert report.steps == []
    assert report.next_gear_recommendations == []
    assert not report.deficits_before.has_any_gap()
    assert not report.deficits_after.has_any_gap()


def test_optimize_spirit_weapon_set_2_swap_audit() -> None:
    """Selecting weapon_set=2 uses Weapon Set 2's Spirit pool (via audit_build swap check)
    and optimizes Set 2's active reservation skills independently of Set 1.
    """
    summary = {
        "character": {"level": 90},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 100,
            "SpiritReserved": 60,
            "SpiritUnreserved": 40,
            "EnergyShield": 2000.0,
            "Life": 1600.0,
        },
        "skills": {
            "itemTabWeaponSet": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Ghost Dance",
                    "weaponSet": "Set 1",
                    "gems": [{"name": "Ghost Dance", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Arctic Armour",
                    "weaponSet": "Both",
                    "gems": [{"name": "Arctic Armour", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "mainActiveSkillName": "Blink",
                    "weaponSet": "Set 2",
                    "gems": [{"name": "Blink", "isSupport": False, "enabled": True}],
                },
            ],
            "spiritReservations": [
                {
                    "groupIndex": 1,
                    "skillName": "Ghost Dance",
                    "enabled": True,
                    "weaponSet": "Set 1",
                    "activeInWeaponSet": True,
                    "baseFlat": 30,
                    "reserved": 30,
                },
                {
                    "groupIndex": 2,
                    "skillName": "Arctic Armour",
                    "enabled": True,
                    "weaponSet": "Both",
                    "activeInWeaponSet": True,
                    "baseFlat": 30,
                    "reserved": 30,
                },
                {
                    "groupIndex": 3,
                    "skillName": "Blink",
                    "enabled": True,
                    "weaponSet": "Set 2",
                    "activeInWeaponSet": False,
                    "baseFlat": 60,
                    "reserved": 0,
                },
            ],
        },
        "tree": {"allocatedCount": 90, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [
            {"slot": "Weapon 1", "name": "Main Wand", "type": "Wand"},
            {"slot": "Weapon 1 Swap", "name": "Spirit Sceptre", "type": "Sceptre"},
        ],
        "config": {"unselectedQuestRewards": []},
    }

    audit_payload = {
        "slot": "main",
        "character": summary["character"],
        "skills": summary["skills"],
        "tree": summary["tree"],
        "items": summary["items"],
        "rawStats": summary["stats"],
        "sustainableStats": summary["stats"],
        "weaponSwap": {
            "hasWeaponSwap": True,
            "activeSet": 1,
            "alternateSet": 2,
            "weaponSet1Passives": 10,
            "weaponSet2Passives": 10,
            "alternateStats": {
                **summary["stats"],
                "CalculatedWeaponSet": 2,
                "SpiritCalculated": True,
                "Spirit": 200,  # Sceptre adds +100 Spirit on Weapon Set 2!
                "SpiritReserved": 90,
                "SpiritUnreserved": 110,
            },
        },
        "unselectedQuestRewards": [],
        "culprits": [],
        "unparsedModifiers": [],
    }

    bridge = FakePob2Bridge(summary, audit_payload=audit_payload)
    svc = _make_service(bridge)

    rep_ws2 = optimize_spirit_reservations(svc, weapon_set=2, objective="balanced")
    assert bridge.audit_build_calls == 0
    assert rep_ws2.active_weapon_set == 2
    assert rep_ws2.capacity == 200
    ws1, ws2 = rep_ws2.weapon_set_pools[0], rep_ws2.weapon_set_pools[1]
    assert ws1.spirit_total == 100
    assert ws2.spirit_total == 200
    assert ws2.spirit_reserved == 90
    assert ws2.spirit_unreserved == 110
    sel_names = {s.skill_name for s in rep_ws2.selected_skills}
    assert "Blink" in sel_names
    assert "Arctic Armour" in sel_names
    assert "Ghost Dance" not in sel_names


def test_fix_gaps_regressions_surplus_decrement_dual_chaos_non_player_catalyst_swap_and_3rd_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from poe2brain.knowledge.db import GamedataDB

    # 1. Dual Chaos resist parsing + Minion / Ally / Totem / Small Passive in Radius exclusion
    rg_dual, ag_dual = _parse_stat_gains(
        "+15% to Fire and Chaos Resistances; "
        "+12% to Cold and Chaos Resistances; "
        "+10% to Lightning and Chaos Resistances; "
        "Minions have +20% to all Elemental Resistances; "
        "Allies in your Presence have +15% to Fire Resistance; "
        "Totems gain +25% to Cold Resistance; "
        "Small Passive Skills in Radius also grant +5 to Strength"
    )
    assert rg_dual == {"fire": 15.0, "cold": 12.0, "lightning": 10.0, "chaos": 37.0}
    assert ag_dual == {}

    # 2. Stage 2 multi-rune surplus decrement (95% Fire w/ 2x +18% Desert Runes -> only 1 replaced)
    #    AND verify_in_pob=False overwritten-rune stat deduction preventing Stage 3 Fire uncap!
    db_enters = 0
    db_exits = 0
    orig_enter = GamedataDB.__enter__
    orig_exit = GamedataDB.__exit__

    def _spy_enter(self: GamedataDB) -> GamedataDB:
        nonlocal db_enters
        db_enters += 1
        return orig_enter(self)

    def _spy_exit(self: GamedataDB, *exc_info: object) -> None:
        nonlocal db_exits
        db_exits += 1
        orig_exit(self, *exc_info)  # type: ignore[arg-type]

    monkeypatch.setattr(GamedataDB, "__enter__", _spy_enter)
    monkeypatch.setattr(GamedataDB, "__exit__", _spy_exit)

    multi_rune_summary = {
        "character": {"level": 85},
        "stats": {
            "FireResist": 75.0,
            "FireResistOverCap": 20.0,  # 95% effective -> +20% surplus (fits 1x 18%, NOT 2x 18%!)
            "ColdResist": 39.0,  # gap 36%
            "LightningResist": 75.0,
            "MissingFireResist": 0.0,
            "MissingColdResist": 36.0,
            "MissingLightningResist": 0.0,
            "ChaosResist": 65.0,
            "ChaosInoculation": False,
            "Str": 100,
            "ReqStr": 80,
            "Dex": 100,
            "ReqDex": 80,
            "Int": 100,
            "ReqInt": 80,
        },
        "skills": {"socketGroups": [], "spiritReservations": []},
        "tree": {"allocatedCount": 90, "notables": [], "keystones": [], "ascendancyNodes": []},
        "config": {"unselectedQuestRewards": []},
        "items": [
            {
                "slot": "Body Armour",
                "name": "Flame Plate",
                "baseName": "Full Plate",
                "type": "Body Armour",
                "corrupted": False,
                "runeSockets": 2,
                "runes": ["Greater Desert Rune", "Greater Desert Rune"],
                "raw": (
                    "Rarity: RARE\nFlame Plate\nFull Plate\nSockets: S S\n"
                    "Rune: Greater Desert Rune\nRune: Greater Desert Rune\n"
                    "Implicits: 0\n+100 to maximum Life"
                ),
            },
            {
                "slot": "Ring 1",
                "name": "Ember Band",
                "baseName": "Ruby Ring",
                "type": "Ring",
                "corrupted": False,
                "runeSockets": 0,
                "runes": [],
                # Existing 20% Fire catalyst gives +6% Fire; after overwriting 1x +18% Fire rune,
                # Fire is 77% (+2% surplus), so swapping Fire->Cold catalyst (-6% Fire -> 71%)
                # MUST be rejected even when verify_in_pob=False!
                "raw": (
                    "Rarity: RARE\nEmber Band\nRuby Ring\n"
                    "Quality (Fire Modifiers): +20%\n"
                    "Implicits: 0\n+36% to Fire Resistance\n+30% to Cold Resistance"
                ),
            },
        ],
    }
    mr_bridge = FakePob2Bridge(multi_rune_summary)
    mr_svc = _make_service(mr_bridge)

    rep_pob = fix_build_gaps(mr_svc, verify_in_pob=True, max_passive_points=0)
    assert rep_pob.pob_verified is True
    assert rep_pob.pob_verified_resists_after["fire"] == 75.0  # 77% capped at 75, NOT 59%!
    assert rep_pob.pob_verified_resists_after["cold"] == 57.0  # 39 + 18
    assert not any(s.stage == "jewellery_catalysts" for s in rep_pob.steps)

    rep_no_pob = fix_build_gaps(mr_svc, verify_in_pob=False, max_passive_points=0)
    assert len([s for s in rep_no_pob.steps if s.stage == "rune_swaps"]) == 1
    assert not any(s.stage == "jewellery_catalysts" for s in rep_no_pob.steps)
    assert rep_no_pob.deficits_after.fire_resist_gap == 0.0
    assert rep_no_pob.deficits_after.cold_resist_gap == 18.0
    assert db_enters == db_exits >= 2

    # 3. Stage 3 Catalyst swap allowed ONLY when Fire surplus covers lost Fire Catalyst bonus
    safe_swap_summary = copy.deepcopy(multi_rune_summary)
    safe_swap_summary["items"] = [multi_rune_summary["items"][1]]  # Ring 1 only, no runes
    safe_swap_summary["stats"]["FireResistOverCap"] = 10.0  # 85% Fire -> 85 - 6 = 79 >= 75!
    safe_swap_summary["stats"]["ColdResist"] = 69.0  # gap 6%
    safe_swap_summary["stats"]["MissingColdResist"] = 6.0
    rep_cat_ok = fix_build_gaps(
        _make_service(FakePob2Bridge(safe_swap_summary)),
        verify_in_pob=False,
        max_passive_points=0,
    )
    cat_steps = [s for s in rep_cat_ok.steps if s.stage == "jewellery_catalysts"]
    assert len(cat_steps) == 1
    assert "Tul's Catalyst" in cat_steps[0].action
    assert cat_steps[0].gains == {"cold": 6.0, "fire": -6.0}
    assert rep_cat_ok.all_gaps_resolved is True

    # 4. Stage 4 addresses 3rd deficit while points_left > 0 ([:2] truncation removed)
    three_gap_summary = {
        "character": {"level": 80},
        "stats": {
            "FireResist": 70.0,
            "ColdResist": 70.0,
            "LightningResist": 70.0,
            "MissingFireResist": 5.0,
            "MissingColdResist": 5.0,
            "MissingLightningResist": 5.0,
            "ChaosResist": 65.0,
            "ChaosInoculation": False,
            "Str": 100,
            "ReqStr": 80,
            "Dex": 100,
            "ReqDex": 80,
            "Int": 100,
            "ReqInt": 80,
        },
        "skills": {"socketGroups": [], "spiritReservations": []},
        "tree": {"allocatedCount": 80, "notables": [], "keystones": [], "ascendancyNodes": []},
        "config": {"unselectedQuestRewards": []},
        "items": [],
    }
    three_nodes = {
        "fire resistance": [
            {
                "nodeId": 101,
                "name": "Fire Ward",
                "type": "Normal",
                "pathDist": 1,
                "pathNodeIds": [101],
                "stats": ["+8% to Fire Resistance"],
            }
        ],
        "cold resistance": [
            {
                "nodeId": 102,
                "name": "Cold Ward",
                "type": "Normal",
                "pathDist": 1,
                "pathNodeIds": [102],
                "stats": ["+8% to Cold Resistance"],
            }
        ],
        "lightning resistance": [
            {
                "nodeId": 103,
                "name": "Storm Ward",
                "type": "Normal",
                "pathDist": 1,
                "pathNodeIds": [103],
                "stats": ["+8% to Lightning Resistance"],
            }
        ],
    }
    rep_3 = fix_build_gaps(
        _make_service(FakePob2Bridge(three_gap_summary, passive_matches=three_nodes)),
        verify_in_pob=False,
        max_passive_points=3,
    )
    assert len([s for s in rep_3.steps if s.stage == "passive_nodes"]) == 3
    assert rep_3.all_gaps_resolved is True


def test_spirit_knapsack_fast_path_db_close_cli_objectives_and_real_ws2(
    shared_pob_service: BuildService,
    pob_daemon_socket,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    import json as _json

    from typer.testing import CliRunner

    from poe2brain import mcp_server as mcp_mod
    from poe2brain.cli import app
    from poe2brain.config import get_pob2_paths
    from poe2brain.knowledge.db import GamedataDB
    from poe2brain.pob.bridge import POB_SOCKET_ENV_VAR

    # 1. O(1) fast-path in solve_spirit_knapsack when rem_cap >= sum(costs) (50M capacity, gcd=1)
    prime_items = [
        SpiritSkillReservation(skill_name="Prime17", cost=17, value_score=20.0),
        SpiritSkillReservation(skill_name="Prime31", cost=31, value_score=35.0),
        SpiritSkillReservation(skill_name="Prime43", cost=43, value_score=50.0),
    ]
    sel_fast, drop_fast, infeas_fast, _ = solve_spirit_knapsack(prime_items, capacity=50_000_000)
    assert infeas_fast is False
    assert drop_fast == []
    assert [it.skill_name for it in sel_fast] == ["Prime17", "Prime31", "Prime43"]

    # 2. GamedataDB closed via context manager in optimize_spirit_reservations
    db_enters = 0
    db_exits = 0
    orig_enter = GamedataDB.__enter__
    orig_exit = GamedataDB.__exit__

    def _spy_enter(self: GamedataDB) -> GamedataDB:
        nonlocal db_enters
        db_enters += 1
        return orig_enter(self)

    def _spy_exit(self: GamedataDB, *exc_info: object) -> None:
        nonlocal db_exits
        db_exits += 1
        orig_exit(self, *exc_info)  # type: ignore[arg-type]

    monkeypatch.setattr(GamedataDB, "__enter__", _spy_enter)
    monkeypatch.setattr(GamedataDB, "__exit__", _spy_exit)

    # 3. Real headless PoB2 Weapon Set 2 Spirit pool without audit_build
    ws2_xml = """<PathOfBuilding2>
      <Build level="80" targetVersion="0_1" mainSocketGroup="1"/>
      <Tree activeSpec="1">
        <Spec treeVersion="0_5" classInternalId="11" ascendancyInternalId="Sorceress1"/>
      </Tree>
      <Skills activeSkillSet="1">
        <SkillSet id="1">
          <Skill enabled="true" mainActiveSkill="1">
            <Gem nameSpec="Spark" level="18" quality="0" enabled="true"/>
          </Skill>
        </SkillSet>
      </Skills>
      <Items activeItemSet="1">
        <Item id="1">Rarity: RARE
Storm Wand
Attuned Wand
Implicits: 0
50% increased Spell Damage
</Item>
        <Item id="2">Rarity: RARE
Command Sceptre
Rattling Sceptre
Implicits: 0
+40 to Spirit
</Item>
        <ItemSet id="1">
          <Slot name="Weapon 1" itemId="1"/>
          <Slot name="Weapon 1 Swap" itemId="2"/>
        </ItemSet>
      </Items>
    </PathOfBuilding2>"""
    shared_pob_service.load_build(ws2_xml, slot="spirit_ws2_real")
    real_rep = optimize_spirit_reservations(
        shared_pob_service, slot="spirit_ws2_real", weapon_set=2
    )
    assert real_rep.weapon_set_pools[1].spirit_total > real_rep.weapon_set_pools[0].spirit_total
    assert db_enters == db_exits >= 1

    # 4. CLI `poe2 pob spirit --objective balanced|dps|ehp` works without crashing!
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_paths().root_dir))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv(POB_SOCKET_ENV_VAR, str(pob_daemon_socket))
    mcp_mod.close_services()

    xml_file = tmp_path / "spirit_cli.xml"
    xml_file.write_text(ws2_xml, encoding="utf-8")
    runner = CliRunner()
    load_res = runner.invoke(app, ["pob", "load", str(xml_file), "--slot", "cli_sp", "--json"])
    assert load_res.exit_code == 0, load_res.output

    for obj_flag in ("balanced", "dps", "ehp"):
        res_cli = runner.invoke(
            app, ["pob", "spirit", "--slot", "cli_sp", "--objective", obj_flag, "--json"]
        )
        assert res_cli.exit_code == 0, f"--objective {obj_flag} failed: {res_cli.output}"
        parsed = _json.loads(res_cli.stdout)
        assert parsed["objective"] == obj_flag

    bad_cli = runner.invoke(
        app, ["pob", "spirit", "--slot", "cli_sp", "--objective", "invalid_obj", "--json"]
    )
    assert bad_cli.exit_code != 0


def test_pob2_measured_spirit_scoring_and_sqlite_augment_catalog(
    shared_pob_service: BuildService,
) -> None:
    from poe2brain.knowledge.db import GamedataDB
    from poe2brain.pob.fix_gaps.parsers import AugmentSlotCatalog

    # 1. AugmentSlotCatalog loads rune values directly from SQLite augments
    with GamedataDB() as db:
        cat = AugmentSlotCatalog(KnowledgeService(db=db))
        ele_specs = cat.ele_resist_specs()
        assert {(k, nm, val) for k, nm, val, _ in ele_specs} == {
            ("fire", "Greater Desert Rune", 18.0),
            ("cold", "Greater Glacial Rune", 18.0),
            ("lightning", "Greater Storm Rune", 18.0),
        }
        chaos_nm, chaos_val, _ = cat.chaos_resist_spec()
        assert chaos_nm == "Soul Core of Tacati" and chaos_val == 13.0
        g_str, p_str = cat.attr_rune_specs("str")
        assert g_str[:2] == ("Greater Robust Rune", 12)
        assert p_str[:2] == ("Perfect Robust Rune", 15)

    # 2. Modeled Spirit skills (Archmage) are measured in PoB2 before static fallback (Blink)
    slot = "spirit_measured_real"
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=85, slot=slot)
    shared_pob_service.set_gem_links(
        ["Spark 20/20"], slot=slot, include_in_full_dps=True, set_main=True
    )
    shared_pob_service.equip_item(
        "Rarity: RARE\nMana Robe\nHexer's Robe\nImplicits: 0\n"
        "+100 to Spirit\n+400 to maximum Mana\n+300 to maximum Energy Shield",
        target_slot="Body Armour",
        slot=slot,
    )
    rep = optimize_spirit_reservations(
        shared_pob_service,
        slot=slot,
        candidate_skills=["Archmage", "Blink"],
        objective="dps",
    )
    by_name = {s.skill_name: s for s in [*rep.selected_skills, *rep.dropped_skills]}
    assert "Archmage" in by_name
    assert "PoB2-measured" in by_name["Archmage"].rationale
    assert "Blink" in by_name
    assert "PoB2-measured" not in by_name["Blink"].rationale
    assert by_name["Archmage"].value_score > by_name["Blink"].value_score
