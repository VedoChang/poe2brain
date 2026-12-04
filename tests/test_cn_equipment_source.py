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


def test_wegame_item_granted_spirit_skills_and_fox_idol_bonded_mods(
    shared_pob_service: BuildService,
) -> None:
    """Item-granted Spirit skills reserve 0 Spirit and Fox Idol activates sibling Bonded mods."""
    bundle = {
        "roleInfo": {"role": {"name": "精魂与雕像测试", "level": 90, "class_name": "狱术师"}},
        "roleProfile": {"skills": [{"name": "comet_player", "total_dps": 120000}]},
        "talentTree": {
            "hashes": [44683],
            "specialisations": {"set1": [], "set2": []},
            "skill_overrides": {},
            "quest_stats": ["+100 点精魂"],
        },
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Amulet",
                    "frameType": 2,
                    "name": "恐慌 颈环",
                    "baseType": "失神项链",
                    "ilvl": 82,
                    "grantedSkills": [
                        {"name": "获得技能", "values": [["等级 20 元素异常状态时施放", 25]]}
                    ],
                    "implicitMods": [
                        {"description": "允许的前缀 -1"},
                        {"description": "允许的后缀 -1"},
                    ],
                    "explicitMods": [{"description": "+50 精魂"}],
                    "socketedItems": [],
                },
                {
                    "inventoryId": "BodyArmour",
                    "frameType": 3,
                    "name": "流丝之沙",
                    "baseType": "符文师匠蔽影背心",
                    "ilvl": 80,
                    "grantedSkills": [{"name": "获得技能", "values": [["等级 20 闪现", 25]]}],
                    "sockets": [{"type": "rune"}] * 4,
                    "runeMods": [
                        {"description": ("护甲: +10% 的[Armour|护甲]同样作用于[Chaos|混沌伤害]")},
                        {
                            "description": (
                                "护甲: 你的[Equipment|装备]中每镶嵌一个[Idol|雕像]，"
                                "+3 点[Spirit|精魂]"
                            )
                        },
                        {"description": "护甲: [Deflect|偏转值]提高 10%"},
                        {
                            "description": (
                                "护甲: 镶嵌在该物品上的[Idol|雕像]获得其自身的"
                                "[ShamanOnlyMods|绑定]词缀的强化效果"
                            )
                        },
                    ],
                    "explicitMods": [{"description": "[Evasion|闪避]值提高 75%"}],
                    "socketedItems": [
                        {
                            "baseType": "鹰隼雕像",
                            "icon": (
                                "https://poecdn.game.qq.com/gen/image/"
                                "WzI1LDE0LHsiZiI6IjJESXRlbXMvQ3VycmVuY3kvVG9ybWVudGVkU3Bpcml0"
                                "U29ja2V0YWJsZXMvQXptZXJpU29ja2V0YWJsZUhhd2siLCJ3IjoxLCJoIjox"
                                "LCJzY2FsZSI6MSwicmVhbG0iOiJwb2UyIn1d/91ec0a8623/"
                                "AzmeriSocketableHawk.png"
                            ),
                            "explicitMods": [{"description": "护甲: [Deflect|偏转值]提高 10%"}],
                        },
                        {
                            "baseType": "黑豹雕像",
                            "icon": (
                                "https://poecdn.game.qq.com/gen/image/"
                                "WzI1LDE0LHsiZiI6IjJESXRlbXMvQ3VycmVuY3kvVG9ybWVudGVkU3Bpcml0"
                                "U29ja2V0YWJsZXMvQXptZXJpU29ja2V0YWJsZVBhbnRoZXIiLCJ3IjoxLCJo"
                                "IjoxLCJzY2FsZSI6MSwicmVhbG0iOiJwb2UyIn1d/2beaea0889/"
                                "AzmeriSocketablePanther.png"
                            ),
                            "explicitMods": [
                                {
                                    "description": (
                                        "护甲: +10% 的[Armour|护甲]同样作用于[Chaos|混沌伤害]"
                                    )
                                }
                            ],
                        },
                        {
                            "baseType": "狐狸雕像",
                            "icon": (
                                "https://poecdn.game.qq.com/gen/image/"
                                "WzI1LDE0LHsiZiI6IjJESXRlbXMvQ3VycmVuY3kvVG9ybWVudGVkU3Bpcml0"
                                "U29ja2V0YWJsZXMvQXptZXJpU29ja2V0YWJsZUZveCIsInciOjEsImgiOjEs"
                                "InNjYWxlIjoxLCJyZWFsbSI6InBvZTIifV0/ade2c93a17/"
                                "AzmeriSocketableFox.png"
                            ),
                            "explicitMods": [
                                {
                                    "description": (
                                        "护甲: 镶嵌在该物品上的[Idol|雕像]获得其自身的"
                                        "[ShamanOnlyMods|绑定]词缀的强化效果"
                                    )
                                }
                            ],
                        },
                        {
                            "baseType": "雕琢威严",
                            "icon": (
                                "https://poecdn.game.qq.com/gen/image/"
                                "WzI1LDE0LHsiZiI6IjJESXRlbXMvQ3VycmVuY3kvUml0dWFsL1JpdHVhbE1h"
                                "amVzdGljQmVhc3RzIiwidyI6MSwiaCI6MSwic2NhbGUiOjEsInJlYWxtIjoi"
                                "cG9lMiJ9XQ/72d4ce7856/RitualMajesticBeasts.png"
                            ),
                            "explicitMods": [
                                {
                                    "description": (
                                        "护甲: 你的[Equipment|装备]中每镶嵌一个[Idol|雕像]，"
                                        "+3 点[Spirit|精魂]"
                                    )
                                }
                            ],
                        },
                    ],
                },
            ]
        },
        "skills": {
            "skills": [
                {
                    "inventoryId": None,
                    "baseType": "闪现",
                    "support": False,
                    "properties": [{"name": "等级", "values": [["20(最高等级)", 0]]}],
                    "socketedItems": [
                        {"baseType": "冷却回复 II", "support": True, "properties": []}
                    ],
                },
                {
                    "inventoryId": None,
                    "baseType": "元素异常状态时施放",
                    "support": False,
                    "properties": [
                        {"name": "等级", "values": [["20(最高等级)", 0]]},
                        {"name": "保留", "values": [["100 [Spirit|精魂]", 0]]},
                    ],
                    "socketedItems": [
                        {
                            "baseType": "彗星落",
                            "support": False,
                            "properties": [{"name": "等级", "values": [["20", 0]]}],
                        }
                    ],
                },
                {
                    "inventoryId": "SkillSlots",
                    "baseType": "元素异常状态时施放",
                    "corrupted": True,
                    "support": False,
                    "properties": [
                        {"name": "等级", "values": [["20", 0]]},
                        {"name": "保留", "values": [["100 [Spirit|精魂]", 0]]},
                    ],
                    "socketedItems": [
                        {
                            "baseType": "彗星落",
                            "support": False,
                            "properties": [{"name": "等级", "values": [["20", 0]]}],
                        }
                    ],
                },
            ]
        },
        "jewels": {"jewel_data": "[]"},
    }

    xml_str, _ = wegame_bundle_to_pob2_xml(bundle)
    assert "Rune: Hawk Idol" in xml_str
    assert "Rune: Panther Idol" in xml_str
    assert "Rune: Fox Idol" in xml_str
    assert "Rune: Carved Majesty" in xml_str
    assert "Grants Skill: Level 20 Blink" in xml_str
    assert "Grants Skill: Level 20 Cast on Elemental Ailment" in xml_str

    stats = shared_pob_service.load_build(xml_str, slot="cn_wegame_granted_idols")
    audit = shared_pob_service.audit_build(slot="cn_wegame_granted_idols")

    assert "ambiguous_granted_skills" not in audit.warning_codes
    # 50 amulet + 12 Carved Majesty (4 idols * 3) = 62 base; * 1.05 Bonded = 65
    assert stats.spirit_total == 65
    # Panther Idol Bonded (+8% Chaos) and Hawk Idol Bonded (+12% Cold) via Fox Idol
    assert stats.chaos_resist == 8.0
    assert stats.cold_resist == -48.0
    # Sands of Silk Blink (0) + Absent Amulet CoEA (0) + SkillSlots CoEA (100) = 100
    assert stats.spirit_reserved == 100
    assert stats.spirit_unreserved == -35
    item_granted = [sr for sr in audit.spirit_reservations if sr.source_item_name]
    assert len(item_granted) == 2
    assert all(sr.reserved == 0 for sr in item_granted)


def test_wegame_cross_slot_idols_inverse_polarity_fists_of_stone_and_chakra(
    shared_pob_service: BuildService,
) -> None:
    """Verify cross-slot Carved Majesty Idols, CN inverse-polarity mods, Fists of Stone,
    WeGame Chakra runes, and poe2db non-standard resistance wording."""
    from poe2brain.i18n.modifiers import canonical_item_modifier

    assert (
        canonical_item_modifier("[Presence|在场]范围降低 40%")
        == "40% reduced Presence Area of Effect"
    )
    assert (
        canonical_item_modifier("[ShamanOnlyMods|羁绊]： 生命再生率降低 25%")
        == "Bonded: 25% reduced Life Regeneration rate"
    )
    assert (
        canonical_item_modifier("每有一级玩家等级，+3 闪避值")
        == "Has +3 to Evasion Rating per player level"
    )
    assert (
        canonical_item_modifier("每有一级玩家等级，+1 能量护盾上限")
        == "Has +1 to maximum Energy Shield per player level"
    )
    assert (
        canonical_item_modifier("全局闪避值与能量护盾总增 19%")
        == "19% more Global Evasion Rating and Energy Shield"
    )

    bundle = {
        "role_info": {
            "role": {"name": "石拳武圣", "class_name": "武圣", "level": 90},
        },
        "talent_tree": {"nodes": []},
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Gloves",
                    "frameType": 2,
                    "name": "腐肉 之触",
                    "baseType": "石拳",
                    "ilvl": 81,
                    "implicitMods": [
                        {"description": "每有一级玩家等级，+3 闪避值"},
                        {"description": "每有一级玩家等级，+1 能量护盾上限"},
                    ],
                    "explicitMods": [
                        {"description": "全局闪避值与能量护盾总增 19%"},
                    ],
                },
                {
                    "inventoryId": "Helm",
                    "frameType": 2,
                    "name": "远古 冠冕",
                    "baseType": "翠玉冠冕",
                    "ilvl": 80,
                    "sockets": [{"type": "rune"}],
                    "socketedItems": [
                        {
                            "baseType": "埃什塔之雕像",
                            "icon": (
                                "https://poecdn.game.qq.com/gen/image/"
                                "WzI1LDE0LHsiZiI6IjJESXRlbXMvQ3VycmVuY3kvU291bENvcmVzL0F6bWVyaVNvY2tldGFibGVPd2xTcGVjaWFsIiwidyI6MSwiaCI6MSwic2NhbGUiOjEsInJlYWxtIjoicG9lMiJ9XQ/"
                                "abc/AzmeriSocketableOwlSpecial.png"
                            ),
                        }
                    ],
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
                    "runeMods": [
                        "你的[Equipment|装备]中每镶嵌一个[Idol|雕像]，+3 点[Spirit|精魂]",
                        "镶嵌在该物品上的[Idol|雕像]获得其自身的[ShamanOnlyMods|绑定]词缀的强化效果",
                        "[ShamanOnlyMods|羁绊]： [Spirit|精魂]提高 5%",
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
    assert "Has +1 to maximum Energy Shield per player level" in xml_str
    assert "19% more Global Evasion Rating and Energy Shield" in xml_str
    assert 'name="Chakra"' in xml_str
    assert "Farrul's Rune of the Chase" in xml_str

    # 3 Idols across Body Armour + Helm (Idol of Eeshta) = +9 * 1.05 = 9 Spirit
    stats = shared_pob_service.load_build(xml_str, slot="cn_wegame_cross_slot_idols")
    assert stats.spirit_total >= 9
    assert stats.energy_shield >= 105  # 90 base ES from Fists of Stone * 1.19 more
