# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Fill missing Traditional Chinese (zh-TW) skill / passive / gem names from PoE2DB TW.

Source: `https://poe2db.tw/tw/<Slug>` page titles, for names that the catalog-page pairing in
`sync_build_names_zh.py` could not reach. Companion scripts:
  * `audit_zh_tw_poe2db.py`  compares every bundled zh-TW name against poe2db.tw/tw.
  * `sync_zh_tw_mods.py`     verifies / extends zh-TW modifier templates against poe2db.tw.

Run: `uv run --with opencc-python-reimplemented scripts/sync_zh_tw.py`
The script is idempotent. It merges rows into `data/zh_localization_<patch>.json.gz` and into the
bundled SQLite (`entity_names`). `--dry-run` only prints a summary.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, get_gamedata_db_path
from poe2brain.http import Poe2HttpClient

_CJK_RE = re.compile(r"[㐀-鿿]")
_TITLE_RE = re.compile(r"<title>([^<]+?)\s*-\s*流亡2編年史")


def _norm_roman(txt: str) -> str:
    return re.sub(r"(?<=[㐀-鿿])([IVX]+)$", r" \1", txt)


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
        missing = missing_tw_names(conn)
        found = 0
        for cat, names in missing.items():
            for en in names:
                tw = poe2db_tw_title(http, en)
                if tw:
                    add(cat, en, tw)
                    found += 1
        print(f"poe2db_filled={found}/{sum(map(len, missing.values()))}")
        if dry_run:
            return 0

        with gzip.open(seed_path, "rt", encoding="utf-8") as gz:
            seed = json.load(gz)
        merged = {tuple(r) for r in seed.get("entity_aliases", [])}
        merged.update(tuple(r) for r in alias_rows)
        seed["entity_aliases"] = sorted([list(r) for r in merged])
        with gzip.open(seed_path, "wt", encoding="utf-8") as gz:
            json.dump(seed, gz, sort_keys=True, ensure_ascii=False)

        conn.executemany("INSERT OR REPLACE INTO entity_names VALUES (?, ?, ?, ?)", alias_rows)
        conn.commit()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="Fetch and report; write nothing.")
    return run(dry_run=parser.parse_args(argv).dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
