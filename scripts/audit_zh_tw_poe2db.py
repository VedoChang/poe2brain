# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Compare every bundled zh-TW name against its PoE2DB TW page and report/fix differences.

A page counts as evidence only when the PoE2DB US page of the same slug has the same English
title, so fallback/search pages are never mistaken for the entity.

  uv run python scripts/audit_zh_tw_poe2db.py --out audit.json          # report only
  uv run --with opencc-python-reimplemented python scripts/audit_zh_tw_poe2db.py --apply audit.json
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import httpx

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, get_gamedata_db_path

_CJK = re.compile(r"[㐀-鿿]")
_TW_TITLE = re.compile(r"<title>([^<]+?)\s*-\s*流亡2編年史")
_US_TITLE = re.compile(r"<title>([^<]+?)\s*-\s*PoE2DB")
_UA = {"User-Agent": "Mozilla/5.0 (poe2brain zh-TW audit)"}


def _slug(en: str) -> str:
    return quote(re.sub(r"\s+", "_", en.strip()), safe="_'")


def _title(client: httpx.Client, url: str, pat: re.Pattern[str]) -> str | None:
    for attempt in range(3):
        try:
            r = client.get(url, headers=_UA, timeout=30, follow_redirects=True)
            if r.status_code == 200:
                m = pat.search(r.text)
                return html.unescape(m.group(1)).strip() if m else None
            if r.status_code == 404:
                return None
        except httpx.HTTPError:
            pass
        time.sleep(1 + attempt)
    return None


def check(client: httpx.Client, en: str) -> str | None:
    """Return the verified PoE2DB TW title for an English name, or None when unverifiable."""
    slug = _slug(en)
    us = _title(client, f"https://poe2db.tw/us/{slug}", _US_TITLE)
    if us is None or us.lower() != en.strip().lower():
        return None
    tw = _title(client, f"https://poe2db.tw/tw/{slug}", _TW_TITLE)
    if not tw or not _CJK.search(tw) or re.search(r"[A-Za-z]{4,}", tw):
        return None
    return tw


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).replace("（", "(").replace("）", ")")


def audit(out: Path, workers: int) -> None:
    conn = sqlite3.connect(get_gamedata_db_path())
    rows = conn.execute(
        "SELECT category, en_name, zh_name FROM entity_names WHERE locale='zh-TW' "
        "AND category != 'class'"
    ).fetchall()
    by_en: dict[str, list[tuple[str, str]]] = {}
    for cat, en, zh in rows:
        by_en.setdefault(en.strip(), []).append((cat, zh))
    names = sorted(by_en)
    print(f"{len(names)} unique English names to check")
    result: dict[str, dict] = {}
    with httpx.Client(limits=httpx.Limits(max_connections=workers)) as client:
        with ThreadPoolExecutor(workers) as pool:
            titles = pool.map(lambda n: check(client, n), names)
            for i, (en, tw) in enumerate(zip(names, titles, strict=True)):
                if i % 500 == 0:
                    print(f"  {i}/{len(names)}")
                if tw is None:
                    result[en] = {"status": "unverified"}
                    continue
                mine = {zh for _, zh in by_en[en]}
                ok = any(_norm(tw) == _norm(m) for m in mine)
                result[en] = {
                    "status": "ok" if ok else "diff",
                    "poe2db": tw,
                    "bundled": sorted(mine),
                    "categories": sorted({c for c, _ in by_en[en]}),
                }
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    counts = {
        s: sum(v["status"] == s for v in result.values()) for s in ("ok", "diff", "unverified")
    }
    print(counts, "->", out)


def apply(report: Path) -> None:
    from opencc import OpenCC

    t2s = OpenCC("t2s")
    data = json.loads(report.read_text(encoding="utf-8"))
    diffs = {
        en: v
        for en, v in data.items()
        if v["status"] == "diff"
        # Item pages append the base type ("<name> <base>"); the name itself is unchanged.
        and not any(v["poe2db"].startswith(b + " ") for b in v["bundled"])
        # Same-named pages (e.g. notable "Oracle" vs the Ascendancy) are not evidence.
        and not {"ascendancy", "class"} & set(v["categories"])
    }
    conn = sqlite3.connect(get_gamedata_db_path())
    seed_path = BUNDLED_DATA_DIR / f"zh_localization_{POE2_PATCH}.json.gz"
    with gzip.open(seed_path, "rt", encoding="utf-8") as gz:
        seed = json.load(gz)
    aliases = seed["entity_aliases"]
    for en, v in diffs.items():
        tw = v["poe2db"]
        for cat in v["categories"]:
            conn.execute(
                "DELETE FROM entity_names WHERE category=? AND en_name=? "
                "AND locale IN ('zh-TW','zh-TW-s')",
                (cat, en),
            )
            conn.executemany(
                "INSERT OR REPLACE INTO entity_names VALUES (?,?,?,?)",
                [(cat, en, "zh-TW", tw), (cat, en, "zh-TW-s", t2s.convert(tw))],
            )
        aliases[:] = [r for r in aliases if not (r[1] == en and r[2] in ("zh-TW", "zh-TW-s"))]
        for cat in v["categories"]:
            aliases.append([cat, en, "zh-TW", tw])
            aliases.append([cat, en, "zh-TW-s", t2s.convert(tw)])
    seed["entity_aliases"] = sorted(aliases)
    with gzip.open(seed_path, "wt", encoding="utf-8") as gz:
        json.dump(seed, gz, sort_keys=True, ensure_ascii=False)
    conn.commit()
    print(f"applied {len(diffs)} corrections")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("zh_tw_audit.json"))
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--apply", type=Path, help="Apply the diffs from a previous report.")
    args = ap.parse_args()
    if args.apply:
        apply(args.apply)
    else:
        audit(args.out, args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
