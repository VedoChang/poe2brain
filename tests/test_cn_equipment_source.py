# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import base64
import html
import json
import zlib
from xml.etree import ElementTree as ET

import pytest

from poe2brain.knowledge.zh_aliases import canonical_item_modifier
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml
from poe2brain.pob import BuildService
from poe2brain.pob.cn import (
    read_cn_export_code,
    wegame_bundle_to_pob2_xml,
    wegame_share_code,
)


def build_code(*mods: str, implicits: int = 0) -> str:
    root = ET.Element("PathOfBuilding2")
    items = ET.SubElement(root, "Items")
    ET.SubElement(items, "Item", id="1").text = "\n".join(
        ["Rarity: RARE", "Test Belt", "Double Belt", f"Implicits: {implicits}", *mods]
    )
    item_set = ET.SubElement(items, "ItemSet", id="1")
    ET.SubElement(item_set, "Slot", name="Belt", itemId="1")
    return base64.urlsafe_b64encode(zlib.compress(ET.tostring(root))).decode()


def gear(*rows: str, slot: str = "Belt", rarity: str = "Rare") -> str:
    tip = html.escape("".join(rows), quote=True)
    return f'<img class="item frameType{rarity}" style="grid-area: {slot};" data-bs-title="{tip}">'


LIFE = '<div class="explicitMod">+10 生命上限</div>'
FIRE = '<div class="explicitMod"><a>火焰抗性</a> +33%</div>'
RUNE = '<div class="runeMod">冰霜抗性 +18%</div>'


def test_normalizes_only_independently_corroborated_modifier_and_preserves_tags() -> None:
    code = build_code(
        "{enchant}{rune}Cold Resistance is +18%",
        "+10 to maximum Life",
        "Fire Resistance is +33%",
        "Your Maximum Resistances are 80%",
        "Chaos Resistance is zero",
        implicits=1,
    )
    page = f'<input id="pobCode" value="{code}">' + gear(
        RUNE,
        LIFE,
        FIRE,
        '<div class="explicitMod">你的抗性上限为 80%</div>',
        '<div class="explicitMod">混沌抗性归零</div>',
        rarity="RunicRare",
    )
    notes = []
    result = read_cn_export_code(page, notes=notes)
    xml = decode_pob2_code_to_xml(result)
    assert "{enchant}{rune}+18% to Cold Resistance" in xml
    assert "+33% to Fire Resistance" in xml
    assert "Your Maximum Resistances are 80%" in xml
    assert "Chaos Resistance is zero" in xml
    assert len(notes) == 1


@pytest.mark.parametrize(
    ("rows", "mods"),
    [
        (gear(LIFE, FIRE, slot="Helmet"), []),
        (gear(LIFE, FIRE, rarity="Unique"), []),
        (gear(FIRE), []),
        (gear(LIFE, FIRE, FIRE), []),
        (gear(LIFE, FIRE), ["Fire Resistance is +33%"]),
        (gear(LIFE, FIRE), ["+33% to Fire Resistance"]),
        (gear(LIFE, FIRE.replace("33", "34")), []),
        (gear(LIFE, FIRE.replace("explicitMod", "implicitMod")), []),
        (gear(LIFE, FIRE) + gear(LIFE, FIRE), []),
    ],
)
def test_unverified_sources_keep_the_exact_share_code(rows: str, mods: list[str]) -> None:
    code = build_code("+10 to maximum Life", "Fire Resistance is +33%", *mods)
    assert read_cn_export_code(f'<input id="pobCode" value="{code}">{rows}') == code


def test_cn_client_phrasings_and_wegame_share_bundle_roundtrip(
    shared_pob_service: BuildService,
) -> None:
    token = "tTQBxug4aBR-pnf4ZaHqRb-yNE85rlIaiXeJfALO6oWFlinNUtUa011PN9ARHNfX"
    assert wegame_share_code(f"https://www.wegame.com.cn/helper/poe2/#/share/{token}") == token
    assert (
        wegame_share_code(f"https://wegame.com.cn/helper/poe2/?from=chat#/share/{token}?x=1")
        == token
    )
    assert wegame_share_code("https://www.wegame.com.cn/helper/poe2/#/share/short") is None
    assert wegame_share_code("https://www.wegame.com.cn/helper/poe2/") is None

    assert canonical_item_modifier("[LegacyOfQuicksilver|水银] 继承") == "Legacy of Quicksilver"
    assert (
        canonical_item_modifier(
            "你每拥有一个重复的[MagesLegacy|法师遗产]，所有[MagesLegacy|法师遗产]效果提高 47%"
        )
        == "All Mage's Legacies have 47% increased effect per duplicate Mage's Legacy you have"
    )
    assert canonical_item_modifier(
        "[passive_keystone_chaos_inoculation|异灵之体]范围内的天赋可以在\n"
        "未连结至天赋树的情况下配置"
    ) == (
        "Passives in Radius of Chaos Inoculation can be Allocated\n"
        "without being connected to your tree"
    )
    assert canonical_item_modifier("配置 [DeliriumAnoint_Paragon|典范]") == "Allocates Paragon"
    assert canonical_item_modifier("[Bulwark|壁垒]") == "Allocates Bulwark"
    assert (
        canonical_item_modifier("[ShamanOnlyMods|羁绊]： +20 生命上限")
        == "Bonded: +20 to maximum Life"
    )
    assert (
        canonical_item_modifier("范围内的核心天赋同时提供 施法速度提高 6%")
        == "Notable Passive Skills in Radius also grant 6% increased Cast Speed"
    )

    icon_payload = (
        base64.urlsafe_b64encode(
            json.dumps([25, 14, {"f": "2DItems/Belts/Uniques/Mageblood"}]).encode()
        )
        .decode()
        .rstrip("=")
    )
    synthetic_bundle = {
        "roleInfo": {
            "role": {"role_id": "1001", "name": "国服测试角色", "level": 95, "class_name": "驱炎使"}
        },
        "roleProfile": {"skills": [{"name": "comet", "total_dps": "12500000"}]},
        "talentTree": {
            "talent_tree": {
                "hashes": [60735, 61834],
                "specialisations": {"set1": [], "set2": []},
                "skill_overrides": {
                    "10131": {"id": "generic_attribute_strength", "grantedStrength": 5},
                },
                "quest_stats": [
                    "+20 生命上限",
                    "生命上限提高 5%",
                    "魔力上限提高 5%",
                    "+100 [Spirit|精魂]",
                    "+5 [Strength|力量]",
                    "+5 [Dexterity|敏捷]",
                    "+5 [Intelligence|智慧]",
                    "[Resistances|火焰抗性] +10%",
                    "[Resistances|冰霜抗性] +10%",
                    "[Resistances|闪电抗性] +10%",
                    "+15% 的[Armour|护甲]同样作用于[ElementalDamage|元素伤害]",
                    "获得相当于[Evasion|闪避值] 12% 的[Deflect|偏转值]",
                    "[FasterESRechargeStart|能量护盾充能时间提前] 12%",
                    "魔力再生率提高 25%",
                    "全[Attributes|属性] +5",
                    "[Flask|药剂]的魔力回复提高 30%",
                    "获得的[Charm|咒符]充能提高 30%",
                    "[Charm|咒符]栏 +1",
                    "42 个[BrokenFace|毁面首领]",
                ],
            }
        },
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Belt",
                    "name": "法师之血",
                    "baseType": "万用腰带",
                    "frameType": 3,
                    "ilvl": 82,
                    "icon": f"https://poecdn.game.qq.com/gen/image/{icon_payload}/x/Mageblood.png",
                    "implicitMods": [{"description": "具有 3 个[Charm|咒符]位"}],
                    "explicitMods": [
                        {"description": "[LegacyOfRuby|红玉] 继承"},
                        {
                            "description": (
                                "你每拥有一个重复的[MagesLegacy|法师遗产]，"
                                "所有[MagesLegacy|法师遗产]效果提高 45%"
                            )
                        },
                    ],
                },
                {
                    "inventoryId": "Weapon",
                    "name": "雷鸣 法杖",
                    "baseType": "调和法杖",
                    "frameType": 2,
                    "ilvl": 82,
                    "explicitMods": [
                        {"description": "所有[Spell|法术]技能等级 +4"},
                        {"description": "[Spell|法术]伤害提高 95%"},
                    ],
                },
            ]
        },
        "skills": {
            "skills": [
                {
                    "inventoryId": "SkillSlots",
                    "baseType": "元素异常状态时施放",
                    "support": False,
                    "properties": [
                        {"name": "等级", "values": [["25", 1]]},
                        {"name": "", "values": [["技能石等级（最大） 20", 0]]},
                        {"name": "", "values": [["由腐化 +1 等级", 1]]},
                        {"name": "[Quality|品质]", "values": [["+20%", 1]]},
                        {"name": "保留", "values": [["100 [Spirit|精魂]", 0]]},
                    ],
                    "socketedItems": [
                        {
                            "baseType": "彗星落",
                            "support": False,
                            "properties": [
                                {"name": "等级", "values": [["25", 1]]},
                                {"name": "", "values": [["技能石等级（最大） 20", 0]]},
                                {"name": "[Quality|品质]", "values": [["+20%", 1]]},
                            ],
                        },
                        {"baseType": "处决 III", "support": True, "properties": []},
                    ],
                },
                {
                    "inventoryId": "SkillSlots",
                    "baseType": "元素汇流",
                    "support": False,
                    "properties": [
                        {"name": "等级", "values": [["20", 0]]},
                        {"name": "保留", "values": [["100 [Spirit|精魂]", 0]]},
                    ],
                    "socketedItems": [],
                },
                {
                    "inventoryId": "SkillSlots",
                    "baseType": "卡古兰残片",
                    "support": False,
                    "properties": [
                        {"name": "等级", "values": [["20", 0]]},
                        {"name": "保留", "values": [["30 [Spirit|精魂]", 0]]},
                    ],
                    "socketedItems": [],
                },
            ]
        },
        "jewels": {
            "jewel_data": json.dumps(
                [
                    {
                        "socket_id": "PassiveJewel_5",
                        "jewel": {
                            "display_name": "无根之源",
                            "name": "宝钻",
                            "rarity": 3,
                            "level": 82,
                            "mod_descriptions": [
                                {
                                    "type": 0,
                                    "values": [
                                        "[passive_keystone_chaos_inoculation|异灵之体]范围内的天赋可以在\n未连结至天赋树的情况下配置"
                                    ],
                                }
                            ],
                        },
                    }
                ],
                ensure_ascii=False,
            )
        },
    }

    notes: list[str] = []
    xml_str, char_name = wegame_bundle_to_pob2_xml(synthetic_bundle, notes=notes)
    assert char_name == "国服测试角色"
    assert notes

    stats = shared_pob_service.load_build(xml_str, slot="cn_wegame_test")
    audit = shared_pob_service.audit_build(slot="cn_wegame_test")
    assert stats.class_name == "Witch"
    assert stats.ascendancy_name == "Infernalist"
    assert stats.main_skill == "Comet"
    assert stats.effective_dps > 0
    assert len(audit.unselected_quest_rewards) == 0
    assert stats.spirit_total == 100
    assert stats.spirit_unreserved < 0
    assert "spirit_over_reserved" in audit.warning_codes
    res_by_skill = {sr.skill_name: sr.reserved for sr in audit.spirit_reservations}
    assert res_by_skill["Cast on Elemental Ailment"] >= 100
    assert res_by_skill["Elemental Conflux"] >= 60
    assert res_by_skill["Remnants of Kalguur"] == 30
    assert sum(res_by_skill.values()) > stats.spirit_total
