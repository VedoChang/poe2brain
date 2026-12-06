# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Track 2 fixes: P0-2 (fix-gaps WS/verification/apply), P0-3 (eval-item Spirit &
whole-build attrs), P0-4 (zh-CN item normalization), and P1-1 (5 S04 audit checks + zh-CN).
"""

from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path
from typing import Any

from poe2brain.models.builds import BuildStats
from poe2brain.pob.audit import (
    _detect_inactive_bonded_items,
    _detect_vaal_limbs,
    _strip_vaal_limbs_from_xml,
    audit_build,
)
from poe2brain.pob.cn import normalize_item_text_for_pob2
from poe2brain.pob.fix_gaps.stages import fix_build_gaps
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks
from poe2brain.pob.service import BuildService
from poe2brain.pob.upgrades import _to_item_upgrade_diff


def _load_fixture_code(fixture_id: str) -> str:
    fixture_path = Path(__file__).parent / "fixtures" / "sample_builds_0.5.5.json.gz"
    with gzip.open(fixture_path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    return next(row["pob_code"] for row in rows if row["fixture_id"] == fixture_id)


class _FakeFixGapsBridge:
    request_timeout: float = 30.0

    def __init__(self, summary: dict[str, Any], *, apply_rune_gains: bool = True) -> None:
        self._slots: dict[str, dict[str, Any]] = {"main": copy.deepcopy(summary)}
        self.active_slot = "main"
        self.equipped_calls: list[tuple[str, str, str]] = []
        self.config_calls: list[tuple[str, dict[str, Any]]] = []
        self.tree_calls: list[tuple[str, list[int]]] = []
        self._apply_rune_gains = apply_rune_gains

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        p = params or {}
        if method == "get_build_summary":
            return copy.deepcopy(self._slots[p.get("slot", self.active_slot)])
        if method == "clone_slot":
            self._slots[p["target"]] = copy.deepcopy(self._slots[p["source"]])
            return {"ok": True}
        if method == "switch_slot":
            self.active_slot = p["slot"]
            return {"ok": True}
        if method == "delete_slot":
            self._slots.pop(p["slot"], None)
            return {"ok": True}
        if method == "set_config":
            slot = p.get("slot", self.active_slot)
            vals = dict(p.get("values") or {})
            self.config_calls.append((slot, vals))
            return {"ok": True}
        if method == "mutate_tree":
            slot = p.get("slot", self.active_slot)
            ids = list(p.get("addNodeIds") or [])
            self.tree_calls.append((slot, ids))
            return {"ok": True}
        if method == "equip_item":
            slot = p.get("slot", self.active_slot)
            eq_slot = str(p["targetSlot"])
            txt = str(p["itemText"])
            self.equipped_calls.append((slot, eq_slot, txt))
            if self._apply_rune_gains:
                st = self._slots[slot]["stats"]
                for line in txt.splitlines():
                    s = line.strip()
                    if s == "Rune: Perfect Resolve Rune":
                        st["Int"] = int(st.get("Int", 0)) + 15
                    elif s == "Rune: Greater Resolve Rune":
                        st["Int"] = int(st.get("Int", 0)) + 12
            return {"ok": True}
        if method == "search_passive_tree":
            return {"matches": []}
        raise AssertionError(f"Unexpected RPC: {method} ({p})")


def _make_fake_service(bridge: Any) -> BuildService:
    return BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]


def test_fix_gaps_filters_inactive_ws1_and_refuses_false_pob_verification() -> None:
    """P0-2 unit: WS2 active skill skips inactive WS1 weapons and uses Weapon 1 Swap;
    when PoB2 reports 0 actual gain, verified_in_pob MUST stay False.
    """
    ws2_summary = {
        "character": {"level": 98, "className": "Mercenary", "ascendancyName": "Witchhunter"},
        "stats": {
            "CalculatedWeaponSet": 2,
            "FireResist": 75.0,
            "ColdResist": 75.0,
            "LightningResist": 75.0,
            "MissingFireResist": 0.0,
            "MissingColdResist": 0.0,
            "MissingLightningResist": 0.0,
            "ChaosResist": 65.0,
            "ChaosInoculation": False,
            "Str": 190,
            "ReqStr": 147,
            "Dex": 110,
            "ReqDex": 100,
            "Int": 128,
            "ReqInt": 147,
        },
        "skills": {
            "itemTabWeaponSet": 2,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "isMainSkill": True,
                    "mainActiveSkillName": "Crossbow Shot",
                    "slot": "Weapon 1 Swap",
                    "weaponSet": "Set 2",
                    "gems": [{"name": "Crossbow Shot", "isSupport": False, "enabled": True}],
                }
            ],
            "spiritReservations": [],
        },
        "tree": {"allocatedCount": 100, "notables": [], "keystones": [], "ascendancyNodes": []},
        "config": {"unselectedQuestRewards": []},
        "items": [
            {
                "slot": "Weapon 1",
                "name": "Inactive WS1 Wand",
                "baseName": "Dueling Wand",
                "type": "Wand",
                "corrupted": False,
                "runeSockets": 2,
                "runes": [],
                "raw": "Rarity: RARE\nInactive WS1 Wand\nDueling Wand\nSockets: S S\nImplicits: 0",
            },
            {
                "slot": "Weapon 1 Swap",
                "name": "Active WS2 Crossbow",
                "baseName": "Desolate Crossbow",
                "type": "Crossbow",
                "corrupted": False,
                "runeSockets": 2,
                "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                "raw": (
                    "Rarity: RARE\nActive WS2 Crossbow\nDesolate Crossbow\nSockets: S S\n"
                    "Rune: Greater Iron Rune\nRune: Greater Iron Rune\nImplicits: 0"
                ),
            },
        ],
    }

    # Case 1: active WS2 swap gains Int -> verified honestly
    bridge_ok = _FakeFixGapsBridge(ws2_summary, apply_rune_gains=True)
    rep_ok = fix_build_gaps(
        _make_fake_service(bridge_ok),
        slot="main",
        max_passive_points=0,
        verify_in_pob=True,
        apply=True,
    )
    assert rep_ok.pob_verified is True
    assert rep_ok.all_gaps_resolved is True
    assert rep_ok.deficits_after.int_gap == 0
    assert rep_ok.pob_verified_attributes_after["int"] >= 147
    assert all("Weapon 1 Swap" in s.slot_or_target for s in rep_ok.steps)
    assert not any("Inactive WS1 Wand" in s.slot_or_target for s in rep_ok.steps)
    assert rep_ok.applied is True
    assert any("Weapon 1 Swap" in m for m in rep_ok.applied_mutations)

    # Case 2: 0 gain observed in PoB2 -> MUST NOT stamp verified_in_pob=True!
    bridge_zero = _FakeFixGapsBridge(ws2_summary, apply_rune_gains=False)
    rep_zero = fix_build_gaps(
        _make_fake_service(bridge_zero),
        slot="main",
        max_passive_points=0,
        verify_in_pob=True,
    )
    assert rep_zero.pob_verified is False
    assert rep_zero.steps and all(not s.verified_in_pob for s in rep_zero.steps)
    assert rep_zero.deficits_after.int_gap == 19
    assert any("did not observe deficit reduction" in n for n in rep_zero.notes)


def test_eval_item_spirit_semantics_and_whole_build_attr_breakage_unit() -> None:
    """P0-3 unit: unchanged pre-existing negative Spirit must not brick; worsening Spirit
    or breaking whole-build Str/Dex/Int requirements MUST flag brick + descriptive warnings.
    """
    base_raw = {
        "targetSlot": "Gloves",
        "before": {
            "EffectiveDPS": 200000.0,
            "TotalDPS": 200000.0,
            "TotalEHP": 20000.0,
            "SpiritUnreserved": -96,
            "MissingFireResist": 0.0,
            "MissingColdResist": 0.0,
            "MissingLightningResist": 0.0,
            "Str": 166,
            "ReqStr": 137,
            "Dex": 170,
            "ReqDex": 157,
            "Int": 88,
            "ReqInt": 80,
        },
        "after": {
            "EffectiveDPS": 190000.0,
            "TotalDPS": 190000.0,
            "TotalEHP": 22000.0,
            "SpiritUnreserved": -96,
            "MissingFireResist": 0.0,
            "MissingColdResist": 0.0,
            "MissingLightningResist": 0.0,
            "Str": 166,
            "ReqStr": 137,
            "Dex": 170,
            "ReqDex": 157,
            "Int": 88,
            "ReqInt": 80,
        },
        "delta": {"TotalEHP": 2000.0, "SpiritUnreserved": 0},
        "pctChange": {"EffectiveDPS": -5.0, "TotalDPS": -5.0, "TotalEHP": 10.0},
        "warnings": [],
    }
    safe = _to_item_upgrade_diff(base_raw)
    assert safe.spirit_already_overflowing is True
    assert safe.breaks_spirit is False
    assert safe.breaks_attrs is False
    assert safe.is_brick is False

    # Worsening pre-existing negative Spirit (-96 -> -126) DOES break spirit
    worse_sp = copy.deepcopy(base_raw)
    worse_sp["after"]["SpiritUnreserved"] = -126
    worse_sp["delta"]["SpiritUnreserved"] = -30
    diff_sp = _to_item_upgrade_diff(worse_sp)
    assert diff_sp.spirit_already_overflowing is True
    assert diff_sp.breaks_spirit is True
    assert diff_sp.is_brick is True

    # Whole-build attribute breakage (Ring trap dropping Str 166->127 < 137 & Int 88->49 < 80)
    attr_brick = copy.deepcopy(base_raw)
    attr_brick["targetSlot"] = "Ring 2"
    attr_brick["after"]["Str"] = 127
    attr_brick["after"]["Int"] = 49
    diff_attr = _to_item_upgrade_diff(attr_brick)
    assert diff_attr.breaks_spirit is False
    assert diff_attr.breaks_attrs is True
    assert diff_attr.is_brick is True
    assert any("Strength" in w and "137" in w and "127" in w for w in diff_attr.warnings)
    assert any("Intelligence" in w and "80" in w and "49" in w for w in diff_attr.warnings)


def test_normalize_item_text_for_pob2_zh_cn_and_en_passthrough() -> None:
    """P0-4 unit: zh-CN clipboard & PoB2 text translate cleanly to English PoB2 text;
    English input passes through unchanged.
    """
    en_text = (
        "Rarity: RARE\nBramble Coil\nIron Ring\nImplicits: 1\n"
        "Adds 1 to 4 Physical Damage to Attacks\n+12% to Fire Resistance"
    )
    assert normalize_item_text_for_pob2(en_text) == en_text

    zh_bow_clipboard = (
        "物 品 类 别: 弓\n"
        "稀 有 度: 稀有\n"
        "暴风之翼\n"
        "狂热之弓\n"
        "--------\n"
        "品质: +20% (augmented)\n"
        "物理伤害: 180-340 (augmented)\n"
        "--------\n"
        "物品等级: 82\n"
        "--------\n"
        "该装备的物理伤害提高 145%\n"
        "附加 22 - 44 基础物理伤害\n"
        "攻击速度提高 18%\n"
        "+27% 火焰抗性\n"
    )
    out = normalize_item_text_for_pob2(zh_bow_clipboard)
    assert "Rarity: RARE" in out
    assert "Zealot Bow" in out
    assert "Quality: 20" in out
    assert "Item Level: 82" in out
    assert "145% increased Physical Damage" in out
    assert "Adds 22 to 44 Physical Damage" in out
    assert "18% increased Attack Speed" in out
    assert "+27% to Fire Resistance" in out


def test_p1_audit_checks_and_zh_localization_unit() -> None:
    """P1-1 unit: verify all 5 S04 checks (Bonded, Vaal limbs, overcap threshold, Brass Dome,
    negative Life Regen) and zh-CN/zh-TW localization.
    """
    non_shaman = BuildStats(
        class_name="Druid",
        ascendancy_name="Oracle",
        level=99,
        life=1800.0,
        life_unreserved=1800.0,
        life_regen=-54.72,
        fire_resist=74.0,
        cold_resist=74.0,
        lightning_resist=74.0,
        chaos_resist=75.0,
        phys_max_hit=15000.0,
        chaos_max_hit=15000.0,
    )
    items = [
        {
            "slot": "Body Armour",
            "name": "The Brass Dome",
            "baseName": "Champion Cuirass",
            "runes": ["Rabbit Idol", "Fox Idol"],
        },
        {
            "slot": "Weapon 1",
            "name": "Viper Chant",
            "runes": ["Hedgewitch Assandra's Rune of Wisdom"],
        },
        {"slot": "Arm 2", "name": "Caster Arm", "type": "Transcendent Limb"},
        {"slot": "Leg 2", "name": "Sturdy Leg", "type": "Transcendent Limb"},
    ]

    inactive_bonded = _detect_inactive_bonded_items(non_shaman, None, items, [])
    assert len(inactive_bonded) == 1
    assert "Weapon 1" in inactive_bonded[0]
    assert not any("Body Armour" in entry for entry in inactive_bonded)

    shaman = BuildStats(
        class_name="Druid",
        ascendancy_name="Shaman",
        ascendancy_notables=["Wisdom of the Maji"],
    )
    assert _detect_inactive_bonded_items(shaman, None, items, []) == []

    limbs = _detect_vaal_limbs(items)
    assert limbs == [("Arm 2", "Caster Arm"), ("Leg 2", "Sturdy Leg")]

    sample_xml = (
        '<Slot itemId="14" name="Arm 2"/><Slot name="Leg 2" itemId="15"/>'
        '<Slot itemId="9" name="Ring 2"/>'
    )
    stripped = _strip_vaal_limbs_from_xml(sample_xml)
    assert 'itemId="0" name="Arm 2"' in stripped
    assert 'name="Leg 2" itemId="0"' in stripped
    assert 'itemId="9" name="Ring 2"' in stripped

    raw_stats = {
        "FireResistOverCap": 4.0,
        "ColdResistOverCap": 11.0,
        "LightningResistOverCap": 1.0,
    }
    risks_en, _, _ = _evaluate_hc_rip_risks(
        non_shaman,
        raw_pob_stats=raw_stats,
        items=items,
        overcap_target=15,
        inactive_bonded_items=inactive_bonded,
    )
    risk_ids = {r.risk_id for r in risks_en}
    assert {
        "thin_resist_overcap",
        "brass_dome_max_res_cap",
        "negative_life_regen",
        "inactive_bonded_augments",
    }.issubset(risk_ids)

    # Lower overcap threshold -> only Fire (+4%) and Lightning (+1%) flagged, Cold (+11%) ok
    risks_5, _, _ = _evaluate_hc_rip_risks(
        non_shaman, raw_pob_stats=raw_stats, items=items, overcap_target=5
    )
    ov_risk = next(r for r in risks_5 if r.risk_id == "thin_resist_overcap")
    assert "Lightning +1%" in ov_risk.title
    assert "Fire +4%" in ov_risk.title
    assert "Cold" not in ov_risk.title

    # zh-CN localization
    risks_zh, _, _ = _evaluate_hc_rip_risks(
        non_shaman,
        raw_pob_stats=raw_stats,
        items=items,
        overcap_target=15,
        inactive_bonded_items=inactive_bonded,
        lang="zh-CN",
    )
    assert any("元素抗性溢出余量不足" in r.title for r in risks_zh)
    assert any("黄铜穹顶最大抗性上限说明" in r.title for r in risks_zh)
    assert any("净生命流失" in r.title for r in risks_zh)
    assert any("未生效的羁绊符文/雕像" in r.title for r in risks_zh)


def test_real_pob2_builds_a_b_c_d_eval_fix_gaps_and_audit(
    shared_pob_service: BuildService,
) -> None:
    """End-to-end real headless PoB2 verification across Builds A, B, C, D and trap/CN items."""
    # Build A (Amazon): P0-3 Ring trap + safe gloves, P0-4 zh-CN bow, P1-1 Bonded(5) + LifeRegen
    shared_pob_service.load_build(
        _load_fixture_code("ninja-2026-10-11-huntress-amazon-ice-shot-182e794cb5d9"),
        slot="t2_build_a",
    )
    ring_trap = (
        "Item Class: Rings\nRarity: Rare\nBramble Coil\nIron Ring\n--------\n"
        "Requires: Level 44\n--------\nItem Level: 75\n--------\n"
        "Adds 1 to 4 Physical Damage to Attacks (implicit)\n--------\n"
        "18% increased Rarity of Items found\n+19 to maximum Mana\n"
        "+12% to Fire Resistance\n+11 to Accuracy Rating\nGain 12 Life per enemy killed"
    )
    trap_diff = shared_pob_service.diff_item(ring_trap, target_slot="Ring 2", slot="t2_build_a")
    assert trap_diff.spirit_already_overflowing is True
    assert trap_diff.breaks_spirit is False
    assert trap_diff.breaks_attrs is True
    assert trap_diff.is_brick is True
    assert any("Strength" in w and "137" in w and "127" in w for w in trap_diff.warnings)
    assert any("Intelligence" in w and "80" in w and "49" in w for w in trap_diff.warnings)

    zh_bow = (
        "物 品 类 别: 弓\n稀 有 度: 稀有\n暴风之翼\n狂热之弓\n--------\n"
        "品质: +20% (augmented)\n物理伤害: 180-340 (augmented)\n--------\n"
        "物品等级: 82\n--------\n该装备的物理伤害提高 145%\n"
        "附加 22 - 44 基础物理伤害\n攻击速度提高 18%\n+27% 火焰抗性"
    )
    zh_diff = shared_pob_service.diff_item(zh_bow, target_slot="Weapon 1", slot="t2_build_a")
    assert zh_diff.equipment_slot == "Weapon 1"
    assert zh_diff.full_dps_before > 0
    assert zh_diff.full_dps_after > 0
    assert zh_diff.breaks_spirit is False

    aud_a = audit_build(shared_pob_service, slot="t2_build_a")
    assert "negative_life_regen" in aud_a.warning_codes
    assert "inactive_bonded_augments" in aud_a.warning_codes
    assert len(aud_a.inactive_bonded_items) == 5

    aud_a_zh = audit_build(shared_pob_service, slot="t2_build_a", lang="zh-CN")
    assert any("净生命流失" in w for w in aud_a_zh.warnings)
    assert any("羁绊" in w for w in aud_a_zh.warnings)

    # Build B (Abyssal Lich): 4 Vaal limbs + thin overcaps (+1% Light, +4% Fire)
    shared_pob_service.load_build(_load_fixture_code("abyssal-lich-01"), slot="t2_build_b")
    aud_b = audit_build(shared_pob_service, slot="t2_build_b")
    assert "vaal_limbs_lost_on_death" in aud_b.warning_codes
    assert aud_b.vaal_limb_audit is not None
    assert aud_b.vaal_limb_audit.limb_count == 4
    assert aud_b.vaal_limb_audit.dps_loss_on_death is not None
    assert aud_b.vaal_limb_audit.dps_loss_on_death > 0
    assert "thin_resist_overcap" in aud_b.warning_codes
    assert aud_b.resist_overcaps["lightning"] <= 2.0
    assert aud_b.resist_overcaps["fire"] <= 5.0

    # Build C (Witchhunter WS2): P0-2 fix-gaps resolves -19 Int honestly on WS2 + Brass Dome note
    shared_pob_service.load_build(
        _load_fixture_code("ninja-2026-10-13-mercenary-witchhunter-crossbow-shot-084d3b2ad49a"),
        slot="t2_build_c",
    )
    aud_c = audit_build(shared_pob_service, slot="t2_build_c")
    assert "brass_dome_max_res_cap" in aud_c.warning_codes
    assert any(r.risk_id == "brass_dome_max_res_cap" for r in aud_c.hc_rip_risks)

    fg_c = fix_build_gaps(shared_pob_service, slot="t2_build_c", verify_in_pob=True)
    assert fg_c.deficits_before.int_gap == 19
    assert fg_c.pob_verified is True
    assert fg_c.deficits_after.int_gap == 0
    assert fg_c.pob_verified_attributes_after["int"] >= 147
    assert any("Weapon 1 Swap" in s.slot_or_target and s.verified_in_pob for s in fg_c.steps)
    assert not any("Apocalypse Charm" in s.slot_or_target for s in fg_c.steps)

    # Build D (Oracle): 3 inactive Bonded items (Body Armour Fox Idol excluded!) + 2 Vaal limbs
    shared_pob_service.load_build(
        _load_fixture_code("ninja-2026-10-27-druid-oracle-lightning-bolt-9d9e08107068"),
        slot="t2_build_d",
    )
    aud_d = audit_build(shared_pob_service, slot="t2_build_d")
    assert "inactive_bonded_augments" in aud_d.warning_codes
    assert len(aud_d.inactive_bonded_items) == 3
    assert not any("Body Armour" in entry for entry in aud_d.inactive_bonded_items)
    assert "vaal_limbs_lost_on_death" in aud_d.warning_codes
    assert aud_d.vaal_limb_audit is not None
    assert aud_d.vaal_limb_audit.limb_count == 2
    assert aud_d.vaal_limb_audit.dps_loss_on_death is not None
    assert aud_d.vaal_limb_audit.dps_loss_on_death > 0

    for tmp_slot in ("t2_build_a", "t2_build_b", "t2_build_c", "t2_build_d"):
        shared_pob_service.delete_slot(tmp_slot)
