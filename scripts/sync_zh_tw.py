# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Fill Traditional Chinese (zh-TW) localization gaps from the Taiwan realm and PoE2DB TW.

Sources (all public, same entities as the international realm):
  * `https://pathofexile.tw/api/trade2/data/static` -> currency names (paired with the
    international catalog by stable `id`).
  * `https://pathofexile.tw/api/trade2/data/stats`  -> item modifier templates (paired by stat id).
  * `https://poe2db.tw/tw/<Slug>` page titles        -> skill / passive / gem names that the
    catalog-page pairing in `sync_build_names_zh.py` could not reach.

Run: `uv run --with opencc-python-reimplemented scripts/sync_zh_tw.py`
The script is idempotent. It merges rows into `data/zh_localization_<patch>.json.gz` and into the
bundled SQLite (`entity_names`, `zh_item_modifiers`). `--dry-run` only prints a summary.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, get_gamedata_db_path
from poe2brain.http import Poe2HttpClient

_CJK_RE = re.compile(r"[㐀-鿿]")
_TW_TRADE = "https://pathofexile.tw/api/trade2/data"
_INTL_TRADE = "https://www.pathofexile.com/api/trade2/data"
_TITLE_RE = re.compile(r"<title>([^<]+?)\s*-\s*流亡2編年史")


def _norm_roman(txt: str) -> str:
    return re.sub(r"(?<=[㐀-鿿])([IVX]+)$", r" \1", txt)


def tw_currency(http: Poe2HttpClient) -> dict[str, str]:
    """Pair international and Taiwan `data/static` entries by id -> {en_name: zh_tw_name}."""

    def _by_id(url: str) -> dict[str, str]:
        return {
            e["id"]: e["text"].strip()
            for g in http.get_json(url)["result"]
            for e in g.get("entries", [])
            if e.get("id") and e.get("text")
        }

    en, tw = _by_id(f"{_INTL_TRADE}/static"), _by_id(f"{_TW_TRADE}/static")
    return {en[k]: tw[k] for k in en.keys() & tw.keys() if _CJK_RE.search(tw[k])}


def tw_modifier_templates(http: Poe2HttpClient) -> dict[str, str]:
    """Return {zh_tw_template: en_template} for unambiguous, placeholder-compatible stats."""

    def _stats(url: str) -> dict[str, str]:
        return {
            row["id"]: row["text"]
            for group in http.get_json(url)["result"]
            if group["id"] != "pseudo"
            for row in group["entries"]
        }

    en, tw = _stats(f"{_INTL_TRADE}/stats"), _stats(f"{_TW_TRADE}/stats")
    candidates: dict[str, set[str]] = defaultdict(set)
    for stat in en.keys() & tw.keys():
        e, t = en[stat], tw[stat]
        if e.count("#") != t.count("#") or (e.count("#") > 1 and "\n" in t):
            continue
        candidates[t].add(e)
    return {t: next(iter(e)) for t, e in candidates.items() if len(e) == 1}


def poe2db_tw_title(http: Poe2HttpClient, en_name: str) -> str | None:
    """Fetch the Traditional page title of an entity from PoE2DB TW using its English slug."""
    slug = quote(re.sub(r"\s+", "_", en_name.strip()), safe="_'")
    try:
        html = http.get_text(f"https://poe2db.tw/tw/{slug}")
    except Exception:
        return None
    m = _TITLE_RE.search(html)
    if m and _CJK_RE.search(m.group(1)):
        return m.group(1).strip()
    return None


def missing_tw_names(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """English names that have a zh-CN entry (or are live gems) but no zh-TW entry."""
    out: dict[str, list[str]] = {}
    for cat in ("skill", "passive"):
        rows = conn.execute(
            "SELECT DISTINCT en_name FROM entity_names WHERE category=? AND locale='zh-CN' "
            "AND en_name NOT IN (SELECT en_name FROM entity_names "
            "WHERE category=? AND locale='zh-TW')",
            (cat, cat),
        ).fetchall()
        out[cat] = sorted(r[0].strip() for r in rows)
    gem_rows = conn.execute(
        "SELECT DISTINCT name FROM gems WHERE is_live_poe2=1 AND name NOT IN "
        "(SELECT en_name FROM entity_names WHERE category='skill' AND locale='zh-TW')"
    ).fetchall()
    known = set(out["skill"])
    out["skill"].extend(sorted(r[0] for r in gem_rows if r[0] not in known))
    return out


def run(*, dry_run: bool = False) -> int:
    from opencc import OpenCC

    t2s = OpenCC("t2s")
    db_path: Path = get_gamedata_db_path()
    seed_path = BUNDLED_DATA_DIR / f"zh_localization_{POE2_PATCH}.json.gz"
    alias_rows: list[list[str]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(cat: str, en: str, tw: str) -> None:
        tw = tw.strip()
        if not en or not tw or not _CJK_RE.search(tw) or (cat, en, tw) in seen:
            return
        seen.add((cat, en, tw))
        tw_fmt = _norm_roman(tw) if cat == "skill" else tw
        alias_rows.append([cat, en, "zh-TW", tw_fmt])
        alias_rows.append([cat, en, "zh-TW-s", _norm_roman(t2s.convert(tw))])

    with closing(Poe2HttpClient()) as http, closing(sqlite3.connect(db_path)) as conn:
        currency = tw_currency(http)
        for en, tw in sorted(currency.items()):
            add("currency", en, tw)
        templates = tw_modifier_templates(http)
        missing = missing_tw_names(conn)
        found = 0
        for cat, names in missing.items():
            for en in names:
                tw = poe2db_tw_title(http, en)
                if tw:
                    add(cat, en, tw)
                    found += 1
        print(
            f"currency={len(currency)} modifier_templates={len(templates)} "
            f"poe2db_filled={found}/{sum(map(len, missing.values()))}"
        )
        if dry_run:
            return 0

        with gzip.open(seed_path, "rt", encoding="utf-8") as gz:
            seed = json.load(gz)
        merged = {tuple(r) for r in seed.get("entity_aliases", [])}
        merged.update(tuple(r) for r in alias_rows)
        seed["entity_aliases"] = sorted([list(r) for r in merged])
        seed["item_modifiers"] = {**seed.get("item_modifiers", {}), **templates}
        with gzip.open(seed_path, "wt", encoding="utf-8") as gz:
            json.dump(seed, gz, sort_keys=True, ensure_ascii=False)

        conn.executemany("INSERT OR REPLACE INTO entity_names VALUES (?, ?, ?, ?)", alias_rows)
        conn.executemany(
            "INSERT OR REPLACE INTO zh_item_modifiers VALUES (?, ?)", sorted(templates.items())
        )
        conn.commit()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="Fetch and report; write nothing.")
    return run(dry_run=parser.parse_args(argv).dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
