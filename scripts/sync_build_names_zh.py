# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build the Chinese PoB name index from the pinned Exiled Exchange 2 dataset (MIT).

Run with `uv run --with opencc-python-reimplemented scripts/sync_build_names_zh.py`.
EE2 attribution is in data/ee2/LICENSE.Exiled-Exchange-2. OpenCC supplies
Simplified spellings. The small explicit game-name corrections are checked
against the Tencent client via its public trade2 catalog and PoE2DB.
"""

from __future__ import annotations

import json
import re
from contextlib import closing

from opencc import OpenCC

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH
from poe2brain.http import Poe2HttpClient

CLASSES = {
    "Druid": "德鲁伊",
    "Huntress": "女猎手",
    "Mercenary": "佣兵",
    "Monk": "行者",
    "Ranger": "游侠",
    "Sorceress": "魔巫",
    "Warrior": "战士",
    "Witch": "女巫",
}
# In-game names checked against https://poe2db.tw/cn/Ascendancy_class.
ASCENDANCIES = {
    "Abyssal Lich": "深渊巫妖",
    "Acolyte of Chayula": "夏乌拉追随者",
    "Amazon": "亚马逊",
    "Blood Mage": "命源法师",
    "Chronomancer": "塑时术师",
    "Deadeye": "锐眼",
    "Disciple of Varashta": "瓦拉煞的门徒",
    "Gemling Legionnaire": "古灵使徒斗士",
    "Infernalist": "驱炎使",
    "Invoker": "祈求者",
    "Lich": "巫妖",
    "Martial Artist": "武圣",
    "Oracle": "神谕者",
    "Pathfinder": "追猎者",
    "Ritualist": "仪祭师",
    "Shaman": "萨满",
    "Smith of Kitava": "奇塔弗匠师",
    "Spirit Walker": "灵魂行者",
    "Stormweaver": "风暴编织者",
    "Tactician": "战术家",
    "Titan": "泰坦",
    "Warbringer": "战争使者",
    "Witchhunter": "猎巫人",
}
DEADEYE_NODES = {
    "Avidity": "热望",
    "Bullseye": "正中靶心",
    "Called Shots": "言出箭随",
    "Endless Munitions": "无限弹药",
    "Gathering Winds": "聚风",
    "Honed Instincts": "娴熟本能",
    "Point Blank": "零点射击",
    "Mirage Deadeye": "蜃影神射",
    "Projectile Proximity Specialisation": "投射物近距离专精",
    "Thrilling Chase": "热血追猎",
}


def main() -> None:
    ee2 = BUNDLED_DATA_DIR / "ee2"
    rev = json.loads((ee2 / "ee2_manifest.json").read_text())["commit"]
    base = f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{rev}/renderer/public/data/cmn-Hant"
    with closing(Poe2HttpClient()) as http:
        gems = http.get_text(f"{base}/items.ndjson")
        chinese = http.get_text(f"{base}/stats.ndjson")
    english = (ee2 / "ee2_stats.ndjson").read_text()
    en_stats, zh_stats = (
        {row["ref"]: row["matchers"] for row in map(json.loads, text.splitlines())}
        for text in (english, chinese)
    )
    converter = OpenCC("t2s")
    skills = {
        row["refName"]: re.sub(
            r"(?<=[\u3400-\u9fff])([IVX]+)$", r" \1", converter.convert(row["name"])
        )
        for row in map(json.loads, gems.splitlines())
        if row["namespace"] == "GEM"
    }
    passives = {}
    for ref, en_pattern, zh_pattern, target in (
        ("Allocates #", r"Allocates (.+)", r"配置(.+)", passives),
        (
            "# to Level of all # Skills",
            r"# to Level of all (.+) Skills",
            r"全部(.+)技能#等級",
            skills,
        ),
    ):
        zh_by_id = {row["value"]: row["string"] for row in zh_stats[ref]}
        for row in en_stats[ref]:
            en = re.fullmatch(en_pattern, row["string"])
            zh = re.fullmatch(zh_pattern, zh_by_id[row["value"]])
            if en and zh:
                target[en[1]] = converter.convert(zh[1])
    for ref, matchers in zh_stats.items():
        if ref.startswith("Grants Skill: Level # "):
            zh = re.fullmatch(r"賦予技能: 等級 # (.+)", matchers[0]["string"])
            if zh:
                skills[ref.removeprefix("Grants Skill: Level # ")] = converter.convert(zh[1])

    # Local game names checked individually against https://poe.game.qq.com/api/trade2/data/stats.
    skills.update(
        {
            "Ice Shot": "冰霜射击",
            "Bow Shot": "弓射击",
            "Herald of Ice": "寒冰之捷",
            "Lightning Arrow": "闪电箭矢",
            "Dark Effigy": "黑暗塑像",
            "Comet": "彗星落",
            "Spark": "电球",
            "Lightning Rod": "引雷针",
            "Wind Dancer": "风舞者",
            "Galvanic Shards": "电光散射",
            "Snipe": "狙击",
            "Sigil of Power": "威能法印",
            "Ricochet I": "弹射 I",
            "Called Shots": DEADEYE_NODES["Called Shots"],
        }
    )
    passives.update(DEADEYE_NODES)
    passives.update(
        {
            "Chaos Inoculation": "异灵之体",
            "Glancing Blows": "斗转星移",
            "Sacrifice of Flesh": "血肉牺牲",
            "Blood Magic": "祭血术",
            "Mind Over Matter": "心灵升华",
            "Resolute Technique": "坚毅之心",
            "Eldritch Battery": "异能魔力",
            "Iron Reflexes": "霸体",
            "Giant's Blood": "巨人之血",
            "Vaal Pact": "瓦尔契约",
            "Pain Attunement": "苦痛灵曲",
        }
    )
    data = {"class": CLASSES, "ascendancy": ASCENDANCIES, "passive": passives, "skill": skills}
    path = BUNDLED_DATA_DIR / f"build_names_zh_{POE2_PATCH}.json"
    path.write_text(
        json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
