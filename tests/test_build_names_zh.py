# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server as mcp
from poe2brain.cli import app
from poe2brain.config import REPO_ROOT, get_pob2_paths
from poe2brain.knowledge.zh_aliases import chinese_build_report, translate_zh_query
from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code
from poe2brain.pob.bridge import POB_SOCKET_ENV_VAR
from poe2brain.trade.advisor import _should_route_to_economy
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.stat_matcher import build_item_trade_query


def test_chinese_names_follow_the_entity_type_and_preserve_canonical_input():
    raw = {
        "character": "Deadeye",
        "ascendancy_name": "Deadeye",
        "added_ascendancy_nodes": ["Called Shots", "Point Blank"],
        "keystones": ["Chaos Inoculation", "Unknown Node"],
        "upgrades": [{"node_id": 123, "name": "Called Shots"}],
        "candidates": [{"gem_id": "internal ID", "name": "Ricochet I"}],
        "skill_changes": [{"active_skill": "Ice Shot"}],
        "weapon_swap_audit": {"alternate_main_skill": "Bow Shot"},
    }
    display = chinese_build_report(raw, display=True)
    assert display["character"] == "Deadeye" and display["ascendancy_name"] == "锐眼"
    assert display["keystones"] == ["异灵之体", "Unknown Node"]
    assert display["added_ascendancy_nodes"] == ["言出箭随", "零点射击"]
    assert display["upgrades"][0]["name"] == "言出箭随"
    assert display["candidates"][0] == {"gem_id": "internal ID", "name": "弹射 I"}
    assert display["skill_changes"][0]["active_skill"] == "冰霜射击"
    assert display["weapon_swap_audit"]["alternate_main_skill"] == "弓射击"
    structured = chinese_build_report(raw)
    assert structured["skill_changes"] == [{"active_skill": "Ice Shot"}]
    assert structured["names_zh"]["passive"]["Chaos Inoculation"] == "异灵之体"
    assert "Unknown Node" not in structured["names_zh"]["passive"]
    assert "names_zh" not in raw
    assert translate_zh_query("冰霜射击") == "Ice Shot"
    assert translate_zh_query("零点射击") == "Point Blank"


def test_chinese_build_report_through_pob_cli_and_mcp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pob_daemon_socket: Path
):
    runtime = get_pob2_paths().root_dir
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(runtime))
    monkeypatch.setenv(POB_SOCKET_ENV_VAR, str(pob_daemon_socket))
    runner = CliRunner()
    fixture = str(REPO_ROOT / "benchmarks/fixtures/amazon_ice_shot_0_5_5.xml")
    slot = "localized-stats"
    loaded = runner.invoke(app, ["pob", "load", fixture, "--slot", slot, "--json"])
    assert loaded.exit_code == 0, loaded.output
    english = json.loads(loaded.output)
    assert english["main_skill"] == "Ice Shot" and "names_zh" not in english
    zh = mcp.poe2_pob_stats(slot=slot, lang="zh")
    assert zh["main_skill"] == "Ice Shot"
    assert zh["names_zh"]["skill"]["Ice Shot"] == "冰霜射击"
    assert zh["names_zh"]["ascendancy"]["Amazon"] == "亚马逊"
    assert zh["names_zh"]["passive"]["Glancing Blows"] == "斗转星移"
    result = runner.invoke(app, ["pob", "stats", "--slot", slot, "--lang", "zh"])
    assert result.exit_code == 0, result.output
    assert "冰霜射击" in result.output and "Ice Shot" not in result.output
    assert "武器组" in result.output and "精魂" in result.output
    audit = runner.invoke(app, ["pob", "audit", "--slot", slot, "--lang", "zh"])
    assert audit.exit_code == 0, audit.output
    assert "可持续" in audit.output and "精魂" in audit.output


def test_socket_nickname_requests_clipboard_before_market_access(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    (tmp_path / "realm").write_text("cn")
    for response in (
        mcp.poe2_search_knowledge("六孔音叉"),
        mcp.poe2_price_check("音叉 6 孔"),
        mcp.poe2_currency_price("6孔音叉"),
    ):
        assert response["item_name"] == "音叉"
        assert response["socket_count"] == 6 and "Ctrl+C" in response["error"]
        assert "estimated_exalted" not in response
    other = mcp.poe2_currency_price("四孔没见过的俗称")
    assert (other["socket_count"], other["item_name"]) == (4, "没见过的俗称")
    assert mcp.poe2_search_knowledge("六孔猎首")["results"][0]["title"] == "Headhunter"


def test_clipboard_prices_compare_equipment_with_the_same_number_of_sockets():
    item = parse_clipboard_item(
        "Item Class: Wands\nRarity: Unique\nLifesprig\nAttuned Wand\n--------\n"
        "Sockets: S S S S S S\n--------\nItem Level: 82"
    )
    assert item.rune_sockets == 6
    assert not _should_route_to_economy(item, roll_tolerance=0.0)
    query = build_item_trade_query(item)["query"]
    assert query["name"] == "Lifesprig"
    assert query["filters"]["equipment_filters"]["filters"]["total_augment_sockets"] == {
        "min": 6,
        "max": 6,
    }


def test_base_class_options_are_distinct_from_ascendancy_choices():
    def inspect(class_name: str, ascendancy: str, nodes: str):
        return inspect_pob2_xml_or_code(
            f'<PathOfBuilding2><Build className="{class_name}" ascendClassName="{ascendancy}"/>'
            f'<Tree activeSpec="1"><Spec nodes="{nodes}"/></Tree></PathOfBuilding2>'
        )

    ranger = inspect("Ranger", "Deadeye", "28992,41875,59913")
    assert ranger.class_notables == ["Honed Instincts"]
    assert ranger.ascendancy_notables == ["Point Blank", "Called Shots"]
    for node in ("28992", "32062"):
        huntress = inspect("Huntress", "Amazon", node)
        assert huntress.class_notables == ["Primal Instinct"] and huntress.ascendancy_notables == []


def test_generated_mainland_names_and_item_modifiers():
    from poe2brain.knowledge.zh_aliases import canonical_item_modifier
    from poe2brain.pob.cn import normalize_export_item_modifiers

    raw = {"main_skill": "Rampage", "skill_groups": {"1": "Hollow Focus", "2": "Crossbow Shot"}}
    translated = chinese_build_report(raw, display=True)
    assert translated["main_skill"] == "横冲直撞"
    assert translated["skill_groups"] == {"1": "虚空钟灵", "2": "战弩射击"}
    for original, expected in (
        ("{crafted}冰霜抗性 +33%", "{crafted}+33% to Cold Resistance"),
        ("火焰抗性 -12%", "-12% to Fire Resistance"),
        ("具有 1 个咒符栏", "Has 1 Charm Slot"),
        ("攻击附加 12 - 24 基础闪电伤害", "Adds 12 to 24 Lightning damage to Attacks"),
        ("附加 15-30 物理伤害", "Adds 15 to 30 Physical Damage"),
        (
            "每 20 智慧使攻击的附加 5 - 45 闪电伤害",
            "Adds 5 to 45 Lightning Damage to Attacks per 20 Intelligence",
        ),
        ("Grants Skill: Level 18 雷光霹雳", "Grants Skill: Level 18 Lightning Bolt"),
        ("非词缀 99", "非词缀 99"),
    ):
        assert canonical_item_modifier(original) == expected
    xml = (
        "<PathOfBuilding2><Items><Item>具有 1 个咒符栏\nImplicits: 1\n"
        "具有 1 个咒符栏</Item></Items></PathOfBuilding2>"
    )
    assert "具有 1 个咒符栏\nImplicits: 1\nHas 1 Charm Slot" in normalize_export_item_modifiers(xml)
