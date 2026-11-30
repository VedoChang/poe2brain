# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build patch-stamped PoB labels and modifier translations from bilingual game data.

Run with `uv run --with opencc-python-reimplemented scripts/sync_build_names_zh.py`.
EE2 attribution is in data/ee2/LICENSE.Exiled-Exchange-2. OpenCC supplies
Simplified spellings. PoE2DB catalog links pair English and mainland entity names.
Tencent and international trade2 stat IDs identify the same modifier in both languages.
"""

from __future__ import annotations

import gzip
import json
import re
from collections import defaultdict
from contextlib import closing
from html.parser import HTMLParser
from urllib.parse import unquote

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
                    ("UniqueItems", "unique"),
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


def game_labels(http: Poe2HttpClient, target_lang: str = "cn") -> dict[str, dict[str, str]]:
    kinds = ("class", "ascendancy", "skill", "passive", "unique")
    labels = {kind: defaultdict(set) for kind in kinds}
    pages = (
        "Skill_Gems",
        "Support_Gems",
        "Ascendancy_class",
        "Keystone",
        "Notable",
        "Unique_item",
    )
    for page in pages:
        catalogs = []
        for lang in ("us", target_lang):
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


def trade_static_labels(http: Poe2HttpClient) -> dict[str, str]:
    en_cat = http.get_json("https://www.pathofexile.com/api/trade2/data/static")["result"]
    zh_cat = http.get_json("https://poe.game.qq.com/api/trade2/data/static")["result"]
    en_by_id = {
        e["id"]: e["text"].strip()
        for g in en_cat
        for e in g.get("entries", [])
        if e.get("id") and e.get("text")
    }
    zh_by_id = {
        e["id"]: e["text"].strip()
        for g in zh_cat
        for e in g.get("entries", [])
        if e.get("id") and e.get("text")
    }
    return {
        en_by_id[k]: zh_by_id[k]
        for k in (en_by_id.keys() & zh_by_id.keys())
        if re.search(r"[\u3400-\u9fff]", zh_by_id[k])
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
        if en.count("#") != zh.count("#") or (en.count("#") > 1 and "\n" in zh):
            continue
        candidates[zh].add(en)
        if stat.startswith("skill.") and zh.startswith("获得技能: 等级 # "):
            candidates["Grants Skill: Level # " + zh.removeprefix("获得技能: 等级 # ")].add(en)
    return {zh: next(iter(en)) for zh, en in candidates.items() if len(en) == 1}


def main() -> None:
    from opencc import OpenCC

    ee2 = BUNDLED_DATA_DIR / "ee2"
    rev = json.loads((ee2 / "ee2_manifest.json").read_text())["commit"]
    base = f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{rev}/renderer/public/data/cmn-Hant"
    with closing(Poe2HttpClient()) as http:
        catalog = game_labels(http, "cn")
        tw_catalog = game_labels(http, "tw")
        static_currencies = trade_static_labels(http)
        templates = trade_modifier_templates(http)
        ee2_items_raw = http.get_text(f"{base}/items.ndjson")
        chinese = http.get_text(f"{base}/stats.ndjson")
    english = (ee2 / "ee2_stats.ndjson").read_text()
    en_stats, zh_stats = (
        {row["ref"]: row["matchers"] for row in map(json.loads, text.splitlines())}
        for text in (english, chinese)
    )
    converter = OpenCC("t2s")
    ee2_rows = [json.loads(line) for line in ee2_items_raw.splitlines() if line.strip()]

    def _norm_roman(txt: str) -> str:
        return re.sub(r"(?<=[\u3400-\u9fff])([IVX]+)$", r" \1", txt)

    skills = {
        row["refName"]: _norm_roman(converter.convert(row["name"]))
        for row in ee2_rows
        if row.get("namespace") == "GEM" and row.get("refName") and row.get("name")
    }
    uniques: dict[str, str] = {
        row["refName"]: converter.convert(row["name"])
        for row in ee2_rows
        if row.get("namespace") == "UNIQUE" and row.get("refName") and row.get("name")
    }
    uniques.update(catalog["unique"])
    base_items_zh: dict[str, str] = {
        row["refName"]: converter.convert(row["name"])
        for row in ee2_rows
        if row.get("namespace") == "ITEM" and row.get("refName") and row.get("name")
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
    src = get_pob2_paths().src_dir
    tree = json.loads((src / "TreeData" / "0_5" / "tree.json").read_text())
    classes = tree["classes"]
    catalog["class"] = {c["name"]: catalog["class"][c["name"]] for c in classes}
    with closing(Poe2HttpClient()) as http:
        for node in (tree.get("nodes") or {}).values():
            if not isinstance(node, dict) or not node.get("ascendancyName"):
                continue
            if not (node.get("isNotable") or node.get("isMultipleChoiceOption")):
                continue
            en_node = str(node.get("name") or "").strip()
            if not en_node or en_node in passives:
                continue
            slug = re.sub(r"[^A-Za-z0-9]+", "_", en_node).strip("_")
            page_html = http.get_text(f"https://poe2db.tw/cn/{slug}")
            title_m = re.search(r"<title>([^<]+?)\s*-\s*流亡2编年史", page_html)
            if title_m and re.search(r"[\u4e00-\u9fff]", title_m.group(1)):
                passives.setdefault(en_node, title_m.group(1).strip())
    base_names: dict[str, set[str]] = defaultdict(set)
    for gem in parse_pob_gems(src / "Data" / "Gems.lua").values():
        if gem["base_type_name"] and gem["name"] in skills:
            base_names[gem["base_type_name"]].add(skills[gem["name"]])
    for name, translations in base_names.items():
        if len(translations) == 1:
            skills.setdefault(name, next(iter(translations)))
    data = {
        "class": catalog["class"],
        "ascendancy": catalog["ascendancy"],
        "passive": passives,
        "skill": skills,
        "unique": uniques,
        "base_item": base_items_zh,
        "currency": static_currencies,
    }
    entity_aliases: list[list[str]] = []
    seen_aliases: set[tuple[str, str, str, str]] = set()

    def _add_alias(cat: str, en_nm: str, loc: str, zh_nm: str) -> None:
        zh_clean = zh_nm.strip()
        if not en_nm or not zh_clean or not re.search(r"[\u3400-\u9fff]", zh_clean):
            return
        key = (cat, en_nm, loc, zh_clean)
        if key not in seen_aliases:
            seen_aliases.add(key)
            entity_aliases.append([cat, en_nm, loc, zh_clean])

    for cat, mapping in data.items():
        for en_nm, zh_nm in sorted(mapping.items()):
            _add_alias(cat, en_nm, "zh-CN", zh_nm)

    for cat, mapping in tw_catalog.items():
        for en_nm, tw_nm in sorted(mapping.items()):
            tw_fmt = _norm_roman(tw_nm) if cat == "skill" else tw_nm
            _add_alias(cat, en_nm, "zh-TW", tw_fmt)
            _add_alias(cat, en_nm, "zh-TW-s", _norm_roman(converter.convert(tw_nm)))

    ns_to_cat = {"GEM": "skill", "UNIQUE": "unique", "ITEM": "base_item"}
    for row in ee2_rows:
        cat = ns_to_cat.get(str(row.get("namespace") or ""))
        en_nm = str(row.get("refName") or "").strip()
        tw_nm = str(row.get("name") or "").strip()
        if cat and en_nm and tw_nm:
            _add_alias(cat, en_nm, "zh-TW", _norm_roman(tw_nm))
            _add_alias(cat, en_nm, "zh-TW-s", _norm_roman(converter.convert(tw_nm)))

    entity_aliases.sort()
    seed_path = BUNDLED_DATA_DIR / f"zh_localization_{POE2_PATCH}.json.gz"
    with gzip.open(seed_path, "wt", encoding="utf-8") as gz:
        json.dump(
            {
                "patch": POE2_PATCH,
                "build_names": data,
                "entity_aliases": entity_aliases,
                "item_modifiers": templates,
            },
            gz,
            sort_keys=True,
            ensure_ascii=False,
        )


if __name__ == "__main__":
    main()
