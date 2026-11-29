# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build patch-stamped PoB labels and modifier translations from bilingual game data.

Run with `uv run --with opencc-python-reimplemented scripts/sync_build_names_zh.py`.
EE2 attribution is in data/ee2/LICENSE.Exiled-Exchange-2. OpenCC supplies
Simplified spellings. PoE2DB catalog links pair English and mainland entity names.
Tencent and international trade2 stat IDs identify the same modifier in both languages.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from contextlib import closing
from html.parser import HTMLParser
from urllib.parse import unquote

from opencc import OpenCC
from sync_gamedata import parse_pob_gems

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, get_pob2_paths
from poe2brain.http import Poe2HttpClient


class GameLabels(HTMLParser):
    """Pair the game's displayed names across locales using the same entity links."""

    def __init__(self) -> None:
        super().__init__()
        self.labels: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.entity: tuple[str, str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attr = dict(attrs)
        hover = unquote(attr.get("data-hover", "")).replace("\\", "/")
        category = next(
            (
                kind
                for marker, kind in (
                    ("Characters", "class"),
                    ("Ascendancy", "ascendancy"),
                    ("GemEffects", "skill"),
                    ("PassiveSkills", "passive"),
                )
                if (f"/{marker}/" in hover or f"_Data_{marker}_hover/" in hover)
            ),
            None,
        )
        self.entity = (category, unquote(attr["href"].split("/")[-1])) if category else None

    def handle_data(self, data):
        if self.entity and data.strip():
            self.labels[self.entity].add(data.strip())

    def handle_endtag(self, tag):
        if tag == "a":
            self.entity = None


def game_labels(http: Poe2HttpClient):
    labels = {kind: defaultdict(set) for kind in ("class", "ascendancy", "skill", "passive")}
    for page in ("Skill_Gems", "Support_Gems", "Ascendancy_class", "Keystone", "Notable"):
        catalogs = []
        for lang in ("us", "cn"):
            catalog = GameLabels()
            catalog.feed(http.get_text(f"https://poe2db.tw/{lang}/{page}"))
            if not catalog.labels:
                raise ValueError(f"No game labels in {lang}/{page}")
            catalogs.append(catalog.labels)
        english, chinese = catalogs
        for entity in english.keys() & chinese.keys():
            if len(english[entity]) == len(chinese[entity]) == 1:
                (name,) = english[entity]
                (translated,) = chinese[entity]
                if re.search(r"[\u3400-\u9fff]", translated):
                    labels[entity[0]][name].add(translated)
    return {
        kind: {en: next(iter(zh)) for en, zh in values.items() if len(zh) == 1}
        for kind, values in labels.items()
    }


def trade_modifier_templates(http: Poe2HttpClient) -> dict[str, str]:
    locales = []
    for host in ("www.pathofexile.com", "poe.game.qq.com"):
        catalog = http.get_json(f"https://{host}/api/trade2/data/stats")
        locales.append(
            {
                row["id"]: row["text"]
                for group in catalog["result"]
                if group["id"] != "pseudo"
                for row in group["entries"]
            }
        )
    english, chinese = locales
    candidates: dict[str, set[str]] = defaultdict(set)
    for stat in english.keys() & chinese.keys():
        en, zh = english[stat], chinese[stat]
        if en.count("#") != zh.count("#") or en.count("#") > 1:
            continue
        candidates[zh].add(en)
        if stat.startswith("skill.") and zh.startswith("获得技能: 等级 # "):
            candidates["Grants Skill: Level # " + zh.removeprefix("获得技能: 等级 # ")].add(en)
    return {zh: next(iter(en)) for zh, en in candidates.items() if len(en) == 1}


def main() -> None:
    ee2 = BUNDLED_DATA_DIR / "ee2"
    rev = json.loads((ee2 / "ee2_manifest.json").read_text())["commit"]
    base = f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{rev}/renderer/public/data/cmn-Hant"
    with closing(Poe2HttpClient()) as http:
        catalog = game_labels(http)
        templates = trade_modifier_templates(http)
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

    # These verified names also occur in other game contexts with different translations.
    skills["Ricochet I"] = "弹射 I"
    passives["Point Blank"] = "零点射击"
    skills.update(catalog["skill"])
    official_grants: dict[str, set[str]] = defaultdict(set)
    for zh, en in templates.items():
        if zh.startswith("获得技能: 等级 # ") and en.startswith("Grants Skill: Level # "):
            official_grants[en.removeprefix("Grants Skill: Level # ")].add(
                zh.removeprefix("获得技能: 等级 # ")
            )
    skills.update({en: next(iter(zh)) for en, zh in official_grants.items() if len(zh) == 1})
    passives.update(catalog["passive"])
    (BUNDLED_DATA_DIR / f"item_modifiers_zh_{POE2_PATCH}.json").write_text(
        json.dumps(templates, sort_keys=True, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    src = get_pob2_paths().src_dir
    classes = json.loads((src / "TreeData" / "0_5" / "tree.json").read_text())["classes"]
    catalog["class"] = {c["name"]: catalog["class"][c["name"]] for c in classes}
    base_names: dict[str, set[str]] = defaultdict(set)
    for gem in parse_pob_gems(src / "Data" / "Gems.lua").values():
        if gem["base_type_name"] and gem["name"] in skills:
            base_names[gem["base_type_name"]].add(skills[gem["name"]])
    for name, translations in base_names.items():
        if len(translations) == 1:
            skills.setdefault(name, next(iter(translations)))
    data = {**catalog, "passive": passives, "skill": skills}
    path = BUNDLED_DATA_DIR / f"build_names_zh_{POE2_PATCH}.json"
    path.write_text(
        json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
