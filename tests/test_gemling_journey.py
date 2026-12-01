# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path

import pytest

from poe2brain import mcp_server as mcp
from poe2brain.knowledge.meta import MetaService
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.zh_aliases import build_names_zh, translate_zh_query
from poe2brain.ninja.service import _NINJA_PROFILE_URL_RE, _POE2DB_POB_RE, NinjaBuildsService
from poe2brain.pob import BuildService


def test_chinese_gemling_and_ascendancy_queries_resolve_accurately() -> None:
    assert translate_zh_query("古灵") == "Gemling Legionnaire"
    assert translate_zh_query("古灵使徒") == "Gemling Legionnaire"
    assert translate_zh_query("崩雷鸣") == "Falling Thunder"
    assert translate_zh_query("冰凇") == "Verglas"

    meta = MetaService()
    insp = meta.inspect_ascendancy("古灵")
    assert insp.primary is not None
    assert insp.primary.name == "Gemling Legionnaire"
    assert {a.name for a in meta.list_ascendancies("佣兵")} == {
        "Witchhunter",
        "Gemling Legionnaire",
        "Tactician",
    }
    with pytest.raises(LookupError):
        meta.inspect_ascendancy("不存在的升华")

    names = build_names_zh()["passive"]
    assert names["Bolstering Implants"] == "强化植入体"
    assert names["Motoric Implants"] == "运动植入体"
    assert names["Neurological Implants"] == "神经植入体"


def test_gem_inspection_exposes_description_and_gemling_alt_quality() -> None:
    ks = KnowledgeService()
    fb = ks.inspect_gem("烈焰爆破")
    assert fb.name == "Flameblast"
    assert fb.description and "Channel" in fb.description
    assert any("damaging_ailment_effect_per_stage" in s for s in fb.alt_quality_stats)

    fw = ks.inspect_gem("冰墙")
    assert fw.name == "Frost Wall"
    assert any("ice_crystal_maximum_life" in s for s in fw.alt_quality_stats)

    verglas = ks.inspect_gem("冰凇")
    assert verglas.name == "Verglas"
    assert verglas.support_tier == 3


def test_profile_and_localized_poe2db_urls_and_wegame_handoff(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    m_prof = _NINJA_PROFILE_URL_RE.match(
        "https://poe.ninja/poe2/profile/Cieno-3723/forbiddenrites/character/CienoRites"
    )
    assert m_prof is not None
    assert (m_prof.group(1), m_prof.group(2), m_prof.group(3)) == (
        "Cieno-3723",
        "forbiddenrites",
        "CienoRites",
    )
    m_db = _POE2DB_POB_RE.match("https://poe2db.tw/cn/pob/XVcovIc9T1")
    assert m_db is not None and m_db.group(1) == "XVcovIc9T1"

    assert not NinjaBuildsService._matches_term_in_list(
        "未知中文词", ["Gemling Legionnaire", "Deadeye"]
    )

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    resp = mcp.poe2_pob_import_character("https://www.wegame.com.cn/helper/poe2/")
    assert resp["ok"] is False
    assert "poe2db.tw/cn/account" in resp["error"]
    assert "OAuth" not in resp["error"]


def test_gemling_adaptive_capability_rage_sustain_totem_mana_and_verglas_audit(
    build_service: BuildService,
) -> None:
    # 1. Adaptive Capability (`node 53108`) satisfies Support Gem Str/Dex requirements via Int
    xml_adaptive = """<PathOfBuilding2>
<Build level="95" targetVersion="0_1" mainSocketGroup="1"/>
<Config activeConfigSet="1"><ConfigSet id="1">
  <Input name="multiplierRage" number="30"/>
</ConfigSet></Config>
<Skills activeSkillSet="1"><SkillSet id="1">
  <Skill enabled="true" mainActiveSkill="2" mainActiveSkillCalcs="2">
    <Gem gemId="Metadata/Items/Gems/SkillGemSpellTotem" nameSpec="Spell Totem"
         skillId="SummonMetaTotemSpellTotemPlayer" variantId="MetaSpellTotem"
         level="20" quality="20" enabled="true"/>
    <Gem gemId="Metadata/Items/Gems/SkillGemArc" nameSpec="Arc"
         skillId="ArcPlayer" variantId="Arc" level="20" quality="20" enabled="true"/>
    <Gem gemId="Metadata/Items/Gem/SupportGemAncestralUrgencyThree"
         nameSpec="Urgent Totems III" skillId="SupportUrgentTotemsPlayerThree"
         variantId="UrgentTotemsSupportThree" level="1" quality="0" enabled="true"/>
    <Gem gemId="Metadata/Items/Gems/SupportGemExecuteThree"
         nameSpec="Execute III" skillId="SupportExecutePlayerThree"
         variantId="ExecuteSupportThree" level="1" quality="0" enabled="true"/>
  </Skill>
  <Skill enabled="true" mainActiveSkill="1" mainActiveSkillCalcs="1">
    <Gem gemId="Metadata/Items/Gems/SkillGemEternalRage" nameSpec="Eternal Rage"
         skillId="EternalRagePlayer" variantId="EternalRage" level="18" quality="0" enabled="true"/>
  </Skill>
  <Skill enabled="true" mainActiveSkill="1" mainActiveSkillCalcs="1">
    <Gem gemId="Metadata/Items/Gems/SkillGemFrostWall" nameSpec="Frost Wall"
         skillId="FrostWallPlayer" variantId="FrostWall" level="20" quality="20" enabled="true"/>
    <Gem gemId="Metadata/Items/Gem/SupportGemGlacier" nameSpec="Glacier"
         skillId="SupportGlacierPlayer" variantId="GlacierSupport"
         level="1" quality="0" enabled="true"/>
  </Skill>
  <Skill enabled="true" mainActiveSkill="1" mainActiveSkillCalcs="1">
    <Gem gemId="Metadata/Items/Gems/SkillGemFrostbolt" nameSpec="Frostbolt"
         skillId="FrostboltPlayer" variantId="FrostBolt" level="20" quality="20" enabled="true"/>
    <Gem gemId="Metadata/Items/Gem/SupportGemVerglas" nameSpec="Verglas"
         skillId="SupportVerglasPlayer" variantId="VerglasSupport"
         level="1" quality="0" enabled="true"/>
  </Skill>
</SkillSet></Skills>
<Items activeItemSet="1">
  <Item id="1">Rarity: RARE
Mind Wand
Attuned Wand
Implicits: 0
+200 to Intelligence
+200 to Spirit
+500 to maximum Mana</Item>
  <Item id="2">Rarity: UNIQUE
Lavianga's Spirits
Gargantuan Mana Flask
Implicits: 0
This Flask cannot be Used but applies its Effect constantly
70% reduced Amount Recovered</Item>
  <ItemSet id="1">
    <Slot name="Weapon 1" itemId="1"/>
    <Slot name="Flask 2" itemId="2" active="true"/>
  </ItemSet>
</Items>
<Tree activeSpec="1">
  <Spec treeVersion="0_5" classInternalId="9" ascendancyInternalId="Mercenary3"
        nodes="55536,1442,53108,34882,11641,45248,14429"/>
</Tree>
</PathOfBuilding2>"""
    st_totem = build_service.load_build(xml_adaptive, slot="gemling_totem_test", skill_group=1)
    assert st_totem.attributes_met is True
    assert st_totem.mana_sustainable is True
    audit_totem = build_service.audit_build(slot="gemling_totem_test")
    assert all(f.flag != "multiplierRage" for f in audit_totem.stripped_flags)
    assert all(f.flag != "Flask 2" for f in audit_totem.stripped_flags)

    # 2. Verglas + Frost Wall surfaces exact IceCrystalLife -> Extra Cold % diagnostic
    build_service.load_build(xml_adaptive, slot="gemling_verglas_test", skill_group=4)
    audit_verglas = build_service.audit_build(slot="gemling_verglas_test")
    assert "unmodeled_verglas_crystal_life" in audit_verglas.warning_codes
    assert any("Verglas" in w and "Ice Crystal Life" in w for w in audit_verglas.warnings)


def test_rage_on_hit_kept_while_on_kill_rage_stripped(
    build_service: BuildService,
) -> None:
    def _make_melee_xml(extra_weapon_mod: str) -> str:
        return f"""<PathOfBuilding2>
<Build level="90" targetVersion="0_1" mainSocketGroup="1"/>
<Config activeConfigSet="1"><ConfigSet id="1">
  <Input name="multiplierRage" number="30"/>
</ConfigSet></Config>
<Skills activeSkillSet="1"><SkillSet id="1">
  <Skill enabled="true" mainActiveSkill="1" mainActiveSkillCalcs="1">
    <Gem gemId="Metadata/Items/Gems/SkillGemRollingSlam" nameSpec="Rolling Slam"
         skillId="RollingSlamPlayer" variantId="RollingSlam" level="20" quality="0" enabled="true"/>
  </Skill>
</SkillSet></Skills>
<Items activeItemSet="1">
  <Item id="1">Rarity: RARE
Rage Maul
Cultist Greathammer
Implicits: 0
Adds 100 to 200 Physical Damage
{extra_weapon_mod}</Item>
  <ItemSet id="1">
    <Slot name="Weapon 1" itemId="1"/>
  </ItemSet>
</Items>
<Tree activeSpec="1">
  <Spec treeVersion="0_5" classInternalId="1" ascendancyInternalId="Warrior1" nodes="50986"/>
</Tree>
</PathOfBuilding2>"""

    # Boss-sustainable Rage on Melee Hit is preserved and recorded in buff_provenance
    build_service.load_build(
        _make_melee_xml("Gain 3 Rage on Melee Hit"), slot="rage_hit_test", skill_group=1
    )
    audit_hit = build_service.audit_build(slot="rage_hit_test")
    assert all(f.flag != "multiplierRage" for f in audit_hit.stripped_flags)
    assert audit_hit.sustainable_pinnacle_stats.effective_dps > 0
    assert "Rage" in audit_hit.buff_provenance

    # Kill-only Rage is NOT sustainable in Pinnacle boss fights and is stripped
    build_service.load_build(
        _make_melee_xml("Gain 3 Rage when you kill an enemy"),
        slot="rage_kill_test",
        skill_group=1,
    )
    audit_kill = build_service.audit_build(slot="rage_kill_test")
    assert any(f.flag == "multiplierRage" for f in audit_kill.stripped_flags)
    assert (
        audit_hit.sustainable_pinnacle_stats.effective_dps
        > audit_kill.sustainable_pinnacle_stats.effective_dps * 1.25
    )


def test_tri_locale_passive_and_skill_translation_and_headhunter_caveat(
    build_service: BuildService,
) -> None:
    ks = KnowledgeService()

    # 1. English passive lookup exposes verified zh-CN & zh-TW official names
    en_hits = ks.search("Chaos Inoculation", limit=5)
    ci_hit = next((h for h in en_hits if h.title == "Chaos Inoculation"), None)
    assert ci_hit is not None
    assert ci_hit.metadata.get("locales", {}).get("zh-CN")
    assert ci_hit.metadata.get("locales", {}).get("zh-TW")

    # 2. Chinese passive lookup resolves back to exact English passive with locales
    zh_cn_name = ci_hit.metadata["locales"]["zh-CN"]
    zh_hits = ks.search(zh_cn_name, limit=5)
    assert any(h.title == "Chaos Inoculation" for h in zh_hits)

    # 3. Gem lookup attaches verified zh-CN & zh-TW names
    gem_hits = ks.search("Ice Shot", category="gem", limit=5)
    ice_hit = next((h for h in gem_hits if h.title == "Ice Shot"), None)
    assert ice_hit is not None
    assert ice_hit.metadata.get("locales", {}).get("zh-CN")
    assert ice_hit.metadata.get("locales", {}).get("zh-TW")

    # 4. Headhunter belt triggers explicit unmodeled mapping-buff caveat in audit_build
    hh_xml = """<PathOfBuilding2>
<Build level="92" targetVersion="0_1" mainSocketGroup="1"/>
<Skills activeSkillSet="1"><SkillSet id="1">
  <Skill enabled="true" mainActiveSkill="1" mainActiveSkillCalcs="1">
    <Gem gemId="Metadata/Items/Gems/SkillGemRollingSlam" nameSpec="Rolling Slam"
         skillId="RollingSlamPlayer" variantId="RollingSlam" level="20" quality="0" enabled="true"/>
  </Skill>
</SkillSet></Skills>
<Items activeItemSet="1">
  <Item id="1">Rarity: RARE
Rage Maul
Cultist Greathammer
Implicits: 0
Adds 100 to 200 Physical Damage</Item>
  <Item id="2">Rarity: UNIQUE
Headhunter
Heavy Belt
Implicits: 0
+40 to Strength
When you Kill a Rare monster, you gain its Modifiers for 60 seconds</Item>
  <ItemSet id="1">
    <Slot name="Weapon 1" itemId="1"/>
    <Slot name="Belt" itemId="2"/>
  </ItemSet>
</Items>
<Tree activeSpec="1">
  <Spec treeVersion="0_5" classInternalId="1" ascendancyInternalId="Warrior1" nodes="50986"/>
</Tree>
</PathOfBuilding2>"""
    build_service.load_build(hh_xml, slot="hh_caveat_test", skill_group=1)
    audit_hh = build_service.audit_build(slot="hh_caveat_test")
    assert "unmodeled_headhunter_buffs" in audit_hh.warning_codes
    assert any("Headhunter" in w for w in audit_hh.warnings)
