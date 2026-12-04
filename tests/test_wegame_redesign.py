# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for WeGame structural redesign: PassiveTree metadata, SQLite DDS/radii & subset-sum."""

from __future__ import annotations

import base64
import json
from xml.etree import ElementTree as ET

from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.knowledge.tree import try_load_passive_tree
from poe2brain.pob.wegame import _quest_config_inputs, wegame_bundle_to_pob2_xml


def _make_icon_url(dds_path: str, leaf: str) -> str:
    payload = (
        base64.urlsafe_b64encode(json.dumps([25, 14, {"f": dds_path}]).encode())
        .decode()
        .rstrip("=")
    )
    return f"https://poecdn.game.qq.com/gen/image/{payload}/abc123/{leaf}.png"


def test_wegame_quest_subset_sum_exact_and_extensible() -> None:
    catalog = get_locale_catalog()
    expected = {
        30: {"questAct 1FreythornKing In The Mists"},
        40: {"questInterlude 3Kriar VillageLythara"},
        60: {"questAct 1FreythornKing In The Mists", "questAct 3Azak BogIgnagduk"},
        70: {"questAct 1FreythornKing In The Mists", "questInterlude 3Kriar VillageLythara"},
        100: {
            "questAct 1FreythornKing In The Mists",
            "questAct 3Azak BogIgnagduk",
            "questInterlude 3Kriar VillageLythara",
        },
    }
    for spirit_total, exp_vars in expected.items():
        inputs, _ = _quest_config_inputs([f"+{spirit_total} [Spirit|精魂]"], catalog.quests)
        enabled = {var for var, _typ, val in inputs if val == "true"}
        assert enabled == exp_vars

    # Future-patch extensibility: synthetic Act 5 +20 Spirit quest decomposes cleanly via DP
    extended_quests = [
        *catalog.quests,
        {
            "var": "questAct 5NewBoss",
            "info": "NewBoss",
            "kind": "permanent_stat",
            "stat_text": "+20 to Spirit",
            "options": [],
        },
    ]
    for total, exp_count in ((20, 1), (50, 2), (90, 3), (120, 4)):
        inputs, _ = _quest_config_inputs([f"+{total} [Spirit|精魂]"], extended_quests)
        enabled = {var for var, _typ, val in inputs if val == "true"}
        assert len(enabled) == exp_count
        if total in (20, 50, 90, 120):
            assert "questAct 5NewBoss" in enabled


def test_wegame_uses_passive_tree_metadata_sqlite_dds_and_jewel_radii() -> None:
    tree = try_load_passive_tree()
    adonia_icon = _make_icon_url(
        "2DItems/Weapons/OneHandWeapons/Wands/Uniques/CourtlyDiscord",
        "CourtlyDiscord",
    )
    bundle = {
        "roleInfo": {
            "role": {"name": "树元数据测试", "level": 92, "class_name": "武圣"},
        },
        "talentTree": {
            "talent_tree": {
                "hashes": [44683],
                "specialisations": {"set1": [], "set2": []},
                "skill_overrides": {},
                "quest_stats": ["+70 [Spirit|精魂]"],
            }
        },
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Weapon",
                    "name": "完全未知国服暗金名",
                    "baseType": "未知法杖基底",
                    "frameType": 3,
                    "ilvl": 82,
                    "icon": adonia_icon,
                    "explicitMods": [{"description": "[Spell|法术]伤害提高 40%"}],
                }
            ]
        },
        "skills": {"skills": []},
        "jewels": {
            "jewel_data": json.dumps(
                [
                    {
                        "socket_id": "PassiveJewel_0",
                        "jewel": {
                            "display_name": "深渊之愿",
                            "name": "宝钻",
                            "rarity": 3,
                            "level": 82,
                            "icon": _make_icon_url("2DItems/Jewels/RitualJewel", "RitualJewel"),
                            "mod_descriptions": [],
                        },
                    },
                    {
                        "socket_id": "PassiveJewel_1",
                        "jewel": {
                            "display_name": "不朽之恨",
                            "name": "永恒珠宝",
                            "rarity": 3,
                            "level": 82,
                            "icon": _make_icon_url(
                                "2DItems/Jewels/TimelessJewelAbyss", "TimelessJewelAbyss"
                            ),
                            "mod_descriptions": [],
                        },
                    },
                ],
                ensure_ascii=False,
            )
        },
    }

    xml_str, char_name = wegame_bundle_to_pob2_xml(bundle)
    assert char_name == "树元数据测试"

    root = ET.fromstring(xml_str)
    spec = root.find("./Tree/Spec")
    assert spec is not None
    if tree is not None:
        assert spec.attrib["treeVersion"] == tree.tree_version
        ma_info = tree.get_ascendancy("Martial Artist")
        assert ma_info is not None
        assert spec.attrib["classId"] == str(ma_info.class_index)
        assert spec.attrib["ascendClassId"] == str(ma_info.ascendancy_id)

    # Unknown CN unique name resolved purely via SQLite dds_file -> Adonia's Ego
    assert "Adonia's Ego" in xml_str
    # Both jewels resolve via SQLite dds_file and receive SQLite-sourced Radius headers
    assert "From Nothing" in xml_str
    assert "Radius: Small" in xml_str
    assert "Undying Hate" in xml_str
    assert "Radius: Very Large" in xml_str
