# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path

from poe2brain.pob import BuildService

LUA_DIR = Path(__file__).resolve().parents[1] / "src" / "poe2brain" / "pob" / "lua"
EXPECTED_MODULES = (
    "helpers.lua",
    "item_patches.lua",
    "skills_grants.lua",
    "stats.lua",
    "calcs.lua",
    "optimizers.lua",
    "what_if.lua",
    "rpc.lua",
)

SAMPLE_BUILD_XML = """<PathOfBuilding2>
  <Build level="75" targetVersion="0_1" mainSocketGroup="1"/>
  <Tree activeSpec="1">
    <Spec treeVersion="0_5" classInternalId="11" ascendancyInternalId="Sorceress1"/>
  </Tree>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill enabled="true" includeInFullDPS="true" mainActiveSkill="1" label="Spark Main">
        <Gem nameSpec="Spark" level="18" quality="20" enabled="true"/>
        <Gem nameSpec="Arcane Tempo" level="1" quality="0" enabled="true"/>
      </Skill>
    </SkillSet>
  </Skills>
  <Items activeItemSet="1">
    <Item id="1">Rarity: RARE
Storm Spire
Attuned Wand
Implicits: 0
+3 to Level of all Lightning Spell Skills
80% increased Spell Damage
20% increased Cast Speed
</Item>
    <Item id="2">Rarity: RARE
Aegis Shroud
Hexer's Robe
Implicits: 0
+120 to maximum Energy Shield
+60 to maximum Life
+35% to Fire Resistance
</Item>
    <ItemSet id="1">
      <Slot name="Weapon 1" itemId="1"/>
      <Slot name="Body Armour" itemId="2"/>
    </ItemSet>
  </Items>
  <Config activeConfigSet="1">
    <ConfigSet id="1">
      <Input name="enemyIsBoss" string="None"/>
      <Input name="resistancePenalty" number="-60"/>
    </ConfigSet>
  </Config>
</PathOfBuilding2>"""

UPGRADE_RING_TEXT = """Rarity: RARE
Tempest Loop
Gold Ring
Implicits: 0
+70 to maximum Life
+80 to maximum Energy Shield
25% increased Lightning Damage
+35% to Cold Resistance"""


def test_modular_lua_layout_exists() -> None:
    bridge_path = LUA_DIR / "pob2_bridge.lua"
    assert bridge_path.is_file()
    bridge_lines = bridge_path.read_text(encoding="utf-8").splitlines()
    assert len(bridge_lines) < 350

    modules_dir = LUA_DIR / "modules"
    assert modules_dir.is_dir()
    for name in EXPECTED_MODULES:
        mod_path = modules_dir / name
        assert mod_path.is_file(), f"Missing modular Lua file: {mod_path}"
        assert mod_path.stat().st_size > 0


def test_modular_lua_bridge_end_to_end(build_service: BuildService) -> None:
    ping = build_service.bridge.ping()
    assert ping["ok"] is True

    slot = "modular_lua_e2e"
    loaded = build_service.load_build(SAMPLE_BUILD_XML, slot=slot)
    assert loaded.effective_dps > 0
    assert loaded.life > 0
    assert loaded.energy_shield > 0

    stats = build_service.get_stats(slot=slot)
    assert stats.effective_dps == loaded.effective_dps
    assert stats.energy_shield == loaded.energy_shield

    audit = build_service.audit_build(slot=slot, apply_dewater=False)
    assert audit.configured_boss == "None"
    assert audit.audited_boss == "Pinnacle"
    assert audit.raw_stats.effective_dps > 0
    assert audit.sustainable_pinnacle_stats.effective_dps > 0
    assert build_service.get_stats(slot=slot).effective_dps == stats.effective_dps

    calc = build_service.explain_calc("EnergyShield", slot=slot)
    assert calc.query == "EnergyShield"
    assert len(calc.matched_stats) >= 1
    assert calc.modifier_count_total >= 1

    wi = build_service.what_if(
        slot=slot,
        equip_items={"Ring 1": UPGRADE_RING_TEXT},
        edit_slot="Body Armour",
        add_mod_lines=["+80 to maximum Energy Shield"],
        apply=False,
    )
    assert wi.applied is False
    assert wi.rolled_back is True
    assert wi.effective_dps_delta > 0
    assert wi.after_stats.energy_shield > wi.baseline_stats.energy_shield

    after_rollback = build_service.get_stats(slot=slot)
    assert after_rollback.effective_dps == stats.effective_dps
    assert after_rollback.energy_shield == stats.energy_shield

    # Verify optimizer & RPC modules respond cleanly as well
    supports = build_service.bridge.call(
        "list_valid_supports", {"slot": slot, "rankByDps": False}
    )
    assert supports["count"] > 0
    item_diff = build_service.bridge.call(
        "diff_item", {"slot": slot, "itemText": UPGRADE_RING_TEXT, "targetSlot": "Ring 1"}
    )
    assert item_diff["ok"] is True
    assert item_diff["delta"]["EffectiveDPS"] > 0
