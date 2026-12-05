# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build patch-stamped PoB labels and modifier translations from bilingual game data.

Run with `uv run --with opencc-python-reimplemented scripts/sync_build_names_zh.py`.
Run offline coverage audit with `uv run python scripts/sync_build_names_zh.py --check-gaps`.
EE2 attribution is in data/ee2/LICENSE.Exiled-Exchange-2. OpenCC supplies
Simplified spellings. PoE2DB catalog links pair English and mainland entity names.
Tencent and international trade2 stat/item catalogs identify the same entities in both languages.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, get_gamedata_db_path, get_pob2_paths
from poe2brain.http import Poe2HttpClient

_CJK_RE = re.compile(r"[\u3400-\u9fff]")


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
                if _CJK_RE.search(translated):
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
        if _CJK_RE.search(zh_by_id[k])
    }


def trade_item_labels(http: Poe2HttpClient) -> dict[str, dict[str, str]]:
    """Pair international & mainland CN `/api/trade2/data/items` catalogs by group & position/id."""
    en_groups = {
        str(g["id"]): list(g.get("entries") or [])
        for g in http.get_json("https://www.pathofexile.com/api/trade2/data/items")["result"]
        if g.get("id")
    }
    zh_groups = {
        str(g["id"]): list(g.get("entries") or [])
        for g in http.get_json("https://poe.game.qq.com/api/trade2/data/items")["result"]
        if g.get("id")
    }

    unique_cands: dict[str, set[str]] = defaultdict(set)
    base_cands: dict[str, set[str]] = defaultdict(set)

    def _record(en_entry: dict[str, Any], zh_entry: dict[str, Any], *, is_unique: bool) -> None:
        if is_unique:
            en_name = str(en_entry.get("name") or "").strip()
            zh_name = str(zh_entry.get("name") or "").strip()
            if en_name and zh_name and _CJK_RE.search(zh_name):
                unique_cands[en_name].add(zh_name)
        en_type = str(en_entry.get("type") or en_entry.get("text") or "").strip()
        zh_type = str(zh_entry.get("type") or zh_entry.get("text") or "").strip()
        if en_type and zh_type and _CJK_RE.search(zh_type):
            base_cands[en_type].add(zh_type)

    def _entry_key(entry: dict[str, Any]) -> str | None:
        for field in ("id", "disc"):
            val = str(entry.get(field) or "").strip()
            if val:
                return f"{field}:{val}"
        return None

    for group_id in en_groups.keys() & zh_groups.keys():
        en_entries = en_groups[group_id]
        zh_entries = zh_groups[group_id]
        for is_unique in (True, False):
            en_slice = [
                e for e in en_entries if bool((e.get("flags") or {}).get("unique")) == is_unique
            ]
            zh_slice = [
                e for e in zh_entries if bool((e.get("flags") or {}).get("unique")) == is_unique
            ]
            if not en_slice or not zh_slice:
                continue

            # 1. Pair entries sharing a unique explicit `id` / `disc` key inside this slice.
            en_by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
            zh_by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for e in en_slice:
                k = _entry_key(e)
                if k:
                    en_by_key[k].append(e)
            for e in zh_slice:
                k = _entry_key(e)
                if k:
                    zh_by_key[k].append(e)
            matched_keys: set[str] = set()
            for k in en_by_key.keys() & zh_by_key.keys():
                if len(en_by_key[k]) == len(zh_by_key[k]) == 1:
                    _record(en_by_key[k][0], zh_by_key[k][0], is_unique=is_unique)
                    matched_keys.add(k)

            # 2. Pair remaining entries positionally when both locales have identical slice counts.
            en_rem = [e for e in en_slice if _entry_key(e) not in matched_keys]
            zh_rem = [e for e in zh_slice if _entry_key(e) not in matched_keys]
            if len(en_rem) == len(zh_rem):
                for en_e, zh_e in zip(en_rem, zh_rem, strict=True):
                    _record(en_e, zh_e, is_unique=is_unique)

    return {
        "unique": {en: next(iter(zhs)) for en, zhs in unique_cands.items() if len(zhs) == 1},
        "base_item": {en: next(iter(zhs)) for en, zhs in base_cands.items() if len(zhs) == 1},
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


def check_localization_gaps(db_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Audit offline `zh-CN` / `zh-TW` coverage across uniques, bases, augments, and gems."""
    target = db_path or get_gamedata_db_path()
    specs: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        ("uniques", "SELECT DISTINCT name FROM uniques WHERE is_live_poe2 = 1", ("unique",)),
        (
            "bases",
            "SELECT DISTINCT name FROM base_items "
            "WHERE is_live_poe2 = 1 AND item_class NOT LIKE '%Gem'",
            ("base_item", "currency"),
        ),
        (
            "augments",
            "SELECT DISTINCT name FROM augments WHERE is_live_poe2 = 1",
            ("base_item", "currency"),
        ),
        ("gems", "SELECT DISTINCT name FROM gems WHERE is_live_poe2 = 1", ("skill",)),
    )

    report: dict[str, dict[str, Any]] = {}
    with closing(sqlite3.connect(f"file:{target}?mode=ro", uri=True)) as con:
        for label, sql, cats in specs:
            items = {str(r[0]) for r in con.execute(sql)}
            placeholders = ",".join("?" for _ in cats)
            cn = {
                str(r[0])
                for r in con.execute(
                    f"SELECT DISTINCT en_name FROM entity_names "
                    f"WHERE locale = 'zh-CN' AND category IN ({placeholders})",
                    cats,
                )
            }
            tw = {
                str(r[0])
                for r in con.execute(
                    f"SELECT DISTINCT en_name FROM entity_names "
                    f"WHERE locale = 'zh-TW' AND category IN ({placeholders})",
                    cats,
                )
            }
            total = len(items)
            cn_hit = len(items & cn)
            tw_hit = len(items & tw)
            report[label] = {
                "total": total,
                "zh_cn_count": cn_hit,
                "zh_cn_pct": round((cn_hit / total) * 100.0, 2) if total else 100.0,
                "zh_tw_count": tw_hit,
                "zh_tw_pct": round((tw_hit / total) * 100.0, 2) if total else 100.0,
                "missing_zh_cn": sorted(items - cn),
                "missing_zh_tw": sorted(items - tw),
            }
    return report


def format_gap_report(report: dict[str, dict[str, Any]]) -> str:
    """Render `check_localization_gaps` results as a readable terminal summary."""
    lines = [
        f"PoE2 {POE2_PATCH} Localization Coverage Audit (zh-CN / zh-TW)",
        f"{'Category':<10} {'Total':>6}  {'zh-CN':>16}  {'zh-TW':>16}  {'Missing (CN/TW)':>15}",
        "-" * 71,
    ]
    for label, row in report.items():
        cn_str = f"{row['zh_cn_count']}/{row['total']} ({row['zh_cn_pct']:.1f}%)"
        tw_str = f"{row['zh_tw_count']}/{row['total']} ({row['zh_tw_pct']:.1f}%)"
        miss_str = f"{len(row['missing_zh_cn'])}/{len(row['missing_zh_tw'])}"
        lines.append(f"{label:<10} {row['total']:>6}  {cn_str:>16}  {tw_str:>16}  {miss_str:>15}")
        if row["missing_zh_cn"]:
            sample = ", ".join(row["missing_zh_cn"][:5])
            lines.append(f"  missing zh-CN sample: {sample}")
        if row["missing_zh_tw"] and row["missing_zh_tw"] != row["missing_zh_cn"]:
            sample = ", ".join(row["missing_zh_tw"][:5])
            lines.append(f"  missing zh-TW sample: {sample}")
    return "\n".join(lines)


def sync_all() -> None:
    from opencc import OpenCC
    from sync_gamedata import parse_pob_gems

    ee2 = BUNDLED_DATA_DIR / "ee2"
    rev = json.loads((ee2 / "ee2_manifest.json").read_text())["commit"]
    base = f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{rev}/renderer/public/data/cmn-Hant"
    base_en = f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{rev}/renderer/public/data/en"
    with closing(Poe2HttpClient()) as http:
        catalog = game_labels(http, "cn")
        tw_catalog = game_labels(http, "tw")
        static_currencies = trade_static_labels(http)
        trade_items = trade_item_labels(http)
        templates = trade_modifier_templates(http)
        ee2_items_raw = http.get_text(f"{base}/items.ndjson")
        chinese = http.get_text(f"{base}/stats.ndjson")
        try:
            english = http.get_text(f"{base_en}/stats.ndjson")
        except Exception:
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
    uniques.update(trade_items["unique"])
    base_items_zh: dict[str, str] = {
        row["refName"]: converter.convert(row["name"])
        for row in ee2_rows
        if row.get("namespace") == "ITEM" and row.get("refName") and row.get("name")
    }
    base_items_zh.update(trade_items["base_item"])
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
        zh_by_id = {row["value"]: row["string"] for row in zh_stats.get(ref, ())}
        for row in en_stats.get(ref, ()):
            zh_str = zh_by_id.get(row["value"])
            if not zh_str:
                continue
            en = re.fullmatch(en_pattern, row["string"])
            zh = re.fullmatch(zh_pattern, zh_str)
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
    from poe2brain.knowledge.tree import discover_latest_tree_version

    src = get_pob2_paths().src_dir
    tree_ver = discover_latest_tree_version(src / "TreeData")
    tree = json.loads((src / "TreeData" / tree_ver / "tree.json").read_text())
    classes = tree["classes"]
    catalog["class"] = {
        c["name"]: catalog["class"][c["name"]]
        for c in classes
        if c.get("name") in catalog["class"]
    }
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
        if not en_nm or not zh_clean or not _CJK_RE.search(zh_clean):
            return
        key = (cat, en_nm, loc, zh_clean)
        if key not in seen_aliases:
            seen_aliases.add(key)
            entity_aliases.append([cat, en_nm, loc, zh_clean])

    for cat, mapping in data.items():
        for en_nm, zh_nm in sorted(mapping.items()):
            _add_alias(cat, en_nm, "zh-CN", zh_nm)

    for cat, mapping in trade_items.items():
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync PoE2 bilingual localization data or audit offline SQLite coverage gaps."
    )
    parser.add_argument(
        "--check-gaps",
        action="store_true",
        help="Inspect bundled SQLite offline and report zh-CN / zh-TW coverage across entities.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional SQLite path for --check-gaps (defaults to bundled data/poe2_0.5.5.sqlite).",
    )
    args = parser.parse_args(argv)
    if args.check_gaps:
        report = check_localization_gaps(args.db)
        print(format_gap_report(report))
        return 0
    sync_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
