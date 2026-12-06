# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from poe2brain.config import REPO_ROOT
from poe2brain.i18n import (
    LocaleCatalog,
    canonical_item_modifier,
    decode_icon_asset_path,
    get_locale_catalog,
    normalize_multiline_modifiers,
    resolve_entity,
    translate_text,
)
from poe2brain.i18n import resolver as i18n_resolver
from poe2brain.knowledge import zh_aliases
from poe2brain.pob import cn as pob_cn


def _make_icon_url(dds_path: str, leaf: str) -> str:
    payload = (
        base64.urlsafe_b64encode(json.dumps([25, 14, {"f": dds_path}]).encode())
        .decode()
        .rstrip("=")
    )
    return f"https://poecdn.game.qq.com/gen/image/{payload}/abc123/{leaf}.png"


def _load_sync_script_module() -> Any:
    script_path = REPO_ROOT / "scripts" / "sync_build_names_zh.py"
    spec = importlib.util.spec_from_file_location("sync_build_names_zh", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_locale_catalog_is_cached_and_populated() -> None:
    cat1 = get_locale_catalog()
    cat2 = get_locale_catalog()
    assert isinstance(cat1, LocaleCatalog)
    assert cat1 is cat2

    assert len(cat1.build_names["class"]) == 8
    assert len(cat1.build_names["ascendancy"]) == 23
    assert len(cat1.item_modifier_templates) > 500
    assert len(cat1.uniques_by_name) > 400
    assert len(cat1.dds_to_bases) > 500
    assert len(cat1.dds_to_augment) > 100
    assert len(cat1.active_gems_by_en) > 100
    assert len(cat1.support_gems_by_en) > 100
    assert len(cat1.spectres) > 10
    assert len(cat1.quests) > 5
    assert len(cat1.zh_cn_to_zh_tw) > 1000
    assert len(cat1.s2t_char_table) > 500
    assert len(cat1.t2s_char_table) > 500


def test_resolve_entity_across_locales_and_dds_icon_fallback() -> None:
    assert resolve_entity("驱炎使", category="ascendancy", target_locale="en") == "Infernalist"
    assert resolve_entity("驱炎使", category="ascendancy", target_locale="zh-TW") == "獄火師"
    assert resolve_entity("神谕者", category="ascendancy", target_locale="zh-TW") == "天啟先知"
    assert resolve_entity("冰霜射击", category="skill", target_locale="en") == "Ice Shot"
    assert resolve_entity("冰霜射击", category="skill", target_locale="zh-TW") == "冰霜射擊"
    assert resolve_entity("法师之血", category="unique", target_locale="en") == "Mageblood"
    assert resolve_entity("法师之血", category="unique", target_locale="zh-TW") == "魔血"
    assert resolve_entity("异灵之体", category="passive", target_locale="en") == "Chaos Inoculation"
    assert resolve_entity("异灵之体", category="passive", target_locale="zh-TW") == "異靈之體"

    assert resolve_entity("獄火師", category="ascendancy", target_locale="en") == "Infernalist"
    assert resolve_entity("獄火師", category="ascendancy", target_locale="zh-CN") == "驱炎使"
    assert resolve_entity("女巫獵人", category="ascendancy", target_locale="zh-CN") == "猎巫人"

    assert (
        resolve_entity("Stormweaver", category="ascendancy", target_locale="zh-CN") == "风暴编织者"
    )
    assert (
        resolve_entity("Stormweaver", category="ascendancy", target_locale="zh-TW") == "風暴編織者"
    )
    assert resolve_entity("Comet", category="skill", target_locale="zh-CN") == "彗星落"
    assert resolve_entity("Comet", category="skill", target_locale="zh-TW") == "彗星"

    assert resolve_entity("[Ascendancy|驱炎使]", category="ascendancy") == "Infernalist"

    fox_icon = _make_icon_url(
        "2DItems/Currency/TormentedSpiritSocketables/AzmeriSocketableFox",
        "AzmeriSocketableFox",
    )
    assert decode_icon_asset_path(fox_icon) == (
        "2DItems/Currency/TormentedSpiritSocketables/AzmeriSocketableFox",
        "AzmeriSocketableFox",
    )
    assert resolve_entity("未知新雕像", category="augment", icon_url=fox_icon) == "Fox Idol"
    assert resolve_entity("", icon_url=fox_icon) == "Fox Idol"

    mageblood_icon = _make_icon_url("2DItems/Belts/Uniques/Mageblood", "Mageblood")
    assert resolve_entity("未知暗金腰带", category="unique", icon_url=mageblood_icon) == "Mageblood"
    assert (
        resolve_entity(
            "未知暗金腰带", category="unique", icon_url=mageblood_icon, target_locale="zh-TW"
        )
        == "魔血"
    )

    runic_icon = _make_icon_url("2DItems/Amulets/Uniques/RunicDiviner", "RunicDiviner")
    assert resolve_entity("", category="unique", icon_url=runic_icon) == "Runeseeker's Call"

    catalog = get_locale_catalog()
    sample_dds, sample_entries = next(
        (k, v) for k, v in catalog.dds_to_bases.items() if len(v) == 1
    )
    sample_base_icon = _make_icon_url(sample_dds, "BaseIcon")
    assert (
        resolve_entity("未知基底", category="base_item", icon_url=sample_base_icon)
        == sample_entries[0][0]
    )

    assert resolve_entity("完全不存在的词条") is None
    assert resolve_entity("") is None
    with pytest.raises(ValueError, match="Unsupported locale"):
        resolve_entity("Spark", target_locale="fr-FR")


def test_translate_text_glossary_locked_and_pure_python_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Force pure-Python SQLite-derived fallback (no opencc required)
    monkeypatch.setattr(i18n_resolver, "_opencc_converter", lambda _dir: None)

    cn_prose = "驱炎使和命源法师在后期都可以用彗星落配合异灵之体，神谕者则走护盾路线。"
    tw_out = translate_text(cn_prose, source_locale="zh-CN", target_locale="zh-TW")
    assert "獄火師" in tw_out
    assert "血法師" in tw_out
    assert "彗星" in tw_out and "彗星落" not in tw_out
    assert "異靈之體" in tw_out
    assert "天啟先知" in tw_out
    assert "後期" in tw_out
    assert "護盾" in tw_out

    tw_prose = "獄火師與智勇軍師搭配異靈之體很強。"
    cn_out = translate_text(tw_prose, source_locale="zh-TW", target_locale="zh-CN")
    assert "驱炎使" in cn_out
    assert "战术家" in cn_out
    assert "异灵之体" in cn_out

    en_prose = "Spark Stormweaver uses Mageblood, not Sparkling wine."
    en_to_cn = translate_text(en_prose, source_locale="en", target_locale="zh-CN")
    assert "电球" in en_to_cn
    assert "风暴编织者" in en_to_cn
    assert "Sparkling" in en_to_cn


def test_translate_text_preserves_srt_structure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n_resolver, "_opencc_converter", lambda _dir: None)

    srt = (
        "1\n"
        "00:00:01,000 --> 00:00:04,500\n"
        "大家好，今天测试驱炎使的彗星落构筑。\n"
        "\n"
        "2\n"
        "00:00:05,200 --> 00:00:09,000\n"
        "装备绑定法师之血，天赋点出异灵之体。\n"
    )
    out = translate_text(srt, source_locale="zh-CN", target_locale="zh-TW")
    lines = out.splitlines()
    assert out.endswith("\n")
    assert lines[0] == "1"
    assert lines[1] == "00:00:01,000 --> 00:00:04,500"
    assert "獄火師" in lines[2] and "彗星" in lines[2] and "彗星落" not in lines[2]
    assert lines[3] == ""
    assert lines[4] == "2"
    assert lines[5] == "00:00:05,200 --> 00:00:09,000"
    assert "魔血" in lines[6] and "異靈之體" in lines[6]


def test_multiline_modifier_normalization_and_facade_exports() -> None:
    block = "{crafted}冰霜抗性 +33%\n火焰抗性 -12%\n具有 1 个咒符位"
    normalized = normalize_multiline_modifiers(block)
    assert normalized == (
        "{crafted}+33% to Cold Resistance\n-12% to Fire Resistance\nHas 1 Charm Slot"
    )
    assert zh_aliases.canonical_item_modifier is canonical_item_modifier
    assert zh_aliases.normalize_query is zh_aliases.translate_zh_query
    assert zh_aliases.localize_build_report is zh_aliases.chinese_build_report
    for sym in (
        "wegame_share_code",
        "fetch_wegame_bundle",
        "wegame_bundle_to_pob2_xml",
        "wegame_bundle_to_pob2_code",
        "cn_export_name",
        "cn_export_url",
        "read_cn_export_code",
        "unverified_item_resistances",
        "normalize_export_item_modifiers",
        "_reconcile_equipment",
    ):
        assert hasattr(pob_cn, sym)


def test_trade_item_labels_and_check_gaps_cli() -> None:
    sync_mod = _load_sync_script_module()

    class _FakeHttp:
        def get_json(self, url: str) -> dict[str, Any]:
            if "pathofexile.com" in url:
                return {
                    "result": [
                        {
                            "id": "accessory",
                            "entries": [
                                {
                                    "name": "Mageblood",
                                    "type": "Heavy Belt",
                                    "flags": {"unique": True},
                                },
                                {"type": "Heavy Belt", "text": "Heavy Belt"},
                                {"type": "Golden Charm", "text": "Golden Charm"},
                            ],
                        },
                        {
                            "id": "socketable",
                            "entries": [
                                {"id": "fox_idol", "type": "Fox Idol", "text": "Fox Idol"},
                                {"type": "Iron Rune", "text": "Iron Rune"},
                            ],
                        },
                        {
                            "id": "mismatched",
                            "entries": [
                                {"type": "Only One", "text": "Only One"},
                            ],
                        },
                    ]
                }
            return {
                "result": [
                    {
                        "id": "accessory",
                        "entries": [
                            {
                                "name": "法师之血",
                                "type": "重革腰带",
                                "flags": {"unique": True},
                            },
                            {"type": "重革腰带", "text": "重革腰带"},
                            {"type": "黄金咒符", "text": "黄金咒符"},
                        ],
                    },
                    {
                        "id": "socketable",
                        "entries": [
                            {"id": "fox_idol", "type": "狐狸雕像", "text": "狐狸雕像"},
                            {"type": "钢铁符文", "text": "钢铁符文"},
                        ],
                    },
                    {
                        "id": "mismatched",
                        "entries": [
                            {"type": "不匹配一", "text": "不匹配一"},
                            {"type": "不匹配二", "text": "不匹配二"},
                        ],
                    },
                ]
            }

    paired = sync_mod.trade_item_labels(_FakeHttp())
    assert paired["unique"] == {"Mageblood": "法师之血"}
    assert paired["base_item"]["Heavy Belt"] == "重革腰带"
    assert paired["base_item"]["Golden Charm"] == "黄金咒符"
    assert paired["base_item"]["Fox Idol"] == "狐狸雕像"
    assert paired["base_item"]["Iron Rune"] == "钢铁符文"
    assert "Only One" not in paired["base_item"]

    report = sync_mod.check_localization_gaps()
    assert set(report.keys()) == {"uniques", "bases", "augments", "gems"}
    for cat_stats in report.values():
        assert cat_stats["total"] > 0
        assert 0.0 <= cat_stats["zh_cn_pct"] <= 100.0
        assert 0.0 <= cat_stats["zh_tw_pct"] <= 100.0

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "sync_build_names_zh.py"), "--check-gaps"],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(REPO_ROOT),
    )
    assert "uniques" in proc.stdout
    assert "bases" in proc.stdout
    assert "augments" in proc.stdout
    assert "gems" in proc.stdout
    assert "%" in proc.stdout


def test_sqlite_dds_file_and_art_leaf_resolution_without_slang_hotfix() -> None:
    from poe2brain.i18n.resolver import get_jewel_radius_defaults
    from poe2brain.i18n.slang import UNIQUE_ICON_LEAF_MAP
    from poe2brain.knowledge.db import GamedataDB

    with GamedataDB(auto_sync=False) as db:
        u_cnt = int(
            db.query_one("SELECT COUNT(*) AS n FROM uniques WHERE dds_file IS NOT NULL")["n"]
        )
        g_cnt = int(
            db.query_one("SELECT COUNT(*) AS n FROM gems WHERE dds_file IS NOT NULL")["n"]
        )
        a_cnt = int(
            db.query_one("SELECT COUNT(*) AS n FROM augments WHERE dds_file IS NOT NULL")["n"]
        )
    assert u_cnt >= 400
    assert g_cnt >= 1500
    assert a_cnt >= 300

    assert "uhtredslegacy" not in UNIQUE_ICON_LEAF_MAP
    assert "ritualjewel" not in UNIQUE_ICON_LEAF_MAP
    assert "courtlydiscord" not in UNIQUE_ICON_LEAF_MAP

    uhtred_icon = _make_icon_url("2DItems/Flasks/Uniques/UhtredsLegacy", "UhtredsLegacy")
    assert resolve_entity("未知圣杯", category="unique", icon_url=uhtred_icon) == "Uhtred's Chalice"

    from_nothing_icon = _make_icon_url("2DItems/Jewels/RitualJewel", "RitualJewel")
    assert (
        resolve_entity("未知宝钻", category="unique", icon_url=from_nothing_icon) == "From Nothing"
    )

    adonia_icon = _make_icon_url(
        "2DItems/Weapons/OneHandWeapons/Wands/Uniques/CourtlyDiscord", "CourtlyDiscord"
    )
    assert resolve_entity("未知法杖", category="unique", icon_url=adonia_icon) == "Adonia's Ego"

    unique_radii, base_radii = get_jewel_radius_defaults()
    assert unique_radii["From Nothing"] == "Small"
    assert unique_radii["Against the Darkness"] == "Small"
    assert unique_radii["Controlled Metamorphosis"] == "Variable"
    assert unique_radii["Heroic Tragedy"] == "Very Large"
    assert unique_radii["Undying Hate"] == "Very Large"
    assert base_radii["Time-Lost Diamond"] == "Small"


def test_zh_tw_currency_names_from_taiwan_realm() -> None:
    assert resolve_entity("Divine Orb", category="currency", target_locale="zh-TW") == "神聖石"
    assert resolve_entity("Exalted Orb", category="currency", target_locale="zh-TW") == "崇高石"


def test_zh_tw_gem_names_from_poe2db_tw() -> None:
    assert resolve_entity("Cast on Melee Kill", category="skill", target_locale="zh-TW") == (
        "近戰擊殺時施放"
    )


def test_zh_tw_item_modifier_lines_normalize_to_english() -> None:
    from poe2brain.i18n.modifiers import canonical_item_modifier

    assert canonical_item_modifier("+35%冰冷抗性") == "+35% to Cold Resistance"
    assert canonical_item_modifier("命定: 35%冰冷抗性") == "Bonded: 35% to Cold Resistance"
    assert canonical_item_modifier("對你的擊中減少15%暴擊傷害加成") == (
        "Hits against you have 15% reduced Critical Damage Bonus"
    )
    assert canonical_item_modifier("範圍內核心天賦也會賦予 20%最大冰冷抗性") == (
        "Notable Passive Skills in Radius also grant 20% to Maximum Cold Resistance"
    )
