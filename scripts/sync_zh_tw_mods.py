# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Verify and extend zh-TW item modifier templates against PoE2DB (`poe2db.tw/tw` vs `/us`).

Every item-class page lists the same modifiers in the same order in both languages, so the TW and
US lines are paired by position (pages whose line counts differ are skipped). Numbers and ranges
become `#`. A pair is kept only when both sides have the same number of `#` and the TW text maps to
exactly one English template.

  uv run python scripts/sync_zh_tw_mods.py            # report only
  uv run python scripts/sync_zh_tw_mods.py --apply    # fix mismatches + add missing templates
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import re
import sqlite3
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import httpx

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, get_gamedata_db_path

_UA = {"User-Agent": "Mozilla/5.0 (poe2brain zh-TW mod sync)"}
_MOD_RE = re.compile(
    r'<div class="(?:implicit|explicit|desecrated|fractured|enchant|rune|crafted|corrupted)?'
    r'Mod[^"]*"[^>]*>(.*?)</div>',
    re.S,
)
_CJK = re.compile(r"[㐀-鿿]")
PAGES = (
    "Amulets Belts Body_Armours Boots Bows Bucklers Charms Claws Crossbows Daggers Flails Foci "
    "Gloves Helmets Jewels Life_Flasks Mana_Flasks One_Hand_Axes One_Hand_Maces One_Hand_Swords "
    "Quarterstaves Quivers Relics Rings Sceptres Shields Spears Staves Talismans Two_Hand_Axes "
    "Two_Hand_Maces Two_Hand_Swords Wands Waystones Tablets Desecrated_Modifiers Essence Omens"
).split()


def norm_line(raw: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", raw)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("—", "-").replace("–", "-")
    s = re.sub(r"\(\s*-?[\d.]+\s*-\s*-?[\d.]+\s*\)", "#", s)
    s = re.sub(r"(?<![A-Za-z0-9#])-?\d+(?:\.\d+)?", "#", s)
    return re.sub(r"[ \t]+", " ", s).strip()


def page_mods(client: httpx.Client, lang: str, slug: str) -> list[str] | None:
    try:
        r = client.get(f"https://poe2db.tw/{lang}/{slug}", headers=_UA, timeout=60)
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    return [norm_line(m.group(1)) for m in _MOD_RE.finditer(r.text)]


def key(s: str) -> str:
    return re.sub(r"\s+", "", s)


def en_key(s: str) -> str:
    """English comparison key: ignore whitespace, case and singular/plural (second/seconds)."""
    return key(re.sub(r"s(?![a-z])", "", s.lower()))


def collect() -> dict[str, str]:
    pairs: dict[str, set[str]] = defaultdict(set)
    with httpx.Client(follow_redirects=True) as client, ThreadPoolExecutor(8) as pool:
        tw_pages = list(pool.map(lambda s: page_mods(client, "tw", s), PAGES))
        us_pages = list(pool.map(lambda s: page_mods(client, "us", s), PAGES))
    used = 0
    for slug, tw, us in zip(PAGES, tw_pages, us_pages, strict=True):
        if not tw or not us or len(tw) != len(us):
            n_tw, n_us = (None if x is None else len(x) for x in (tw, us))
            print(f"  skip {slug}: tw={n_tw} us={n_us}")
            continue
        used += 1
        for t, e in zip(tw, us, strict=True):
            if _CJK.search(t) and t.count("#") == e.count("#") and not _CJK.search(e):
                pairs[t].add(e)
    print(f"{used}/{len(PAGES)} pages used, {len(pairs)} distinct TW templates")
    return {t: next(iter(es)) for t, es in pairs.items() if len(es) == 1}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    poe2db = collect()
    db_key = {key(t): (t, e) for t, e in poe2db.items()}

    conn = sqlite3.connect(get_gamedata_db_path())
    rows = conn.execute("SELECT zh_template, en_template FROM zh_item_modifiers").fetchall()
    ok = wrong = 0
    fixes: dict[str, tuple[str, str]] = {}
    for zh, en in rows:
        hit = db_key.get(key(zh))
        if not hit:
            continue
        if en_key(hit[1]) == en_key(en):
            ok += 1
        else:
            wrong += 1
            fixes[zh] = (hit[0], hit[1])
    existing = {key(zh) for zh, _ in rows}
    new = {t: e for t, e in poe2db.items() if key(t) not in existing}
    print(f"existing templates: confirmed={ok} mismatched={wrong}; poe2db-only new={len(new)}")
    for zh, (_, e) in list(fixes.items())[:15]:
        en_old = dict(rows)[zh]
        print(f"  MISMATCH {zh}\n    bundled: {en_old}\n    poe2db : {e}")
    if not args.apply:
        return 0

    for zh, (_, e) in fixes.items():
        conn.execute("UPDATE zh_item_modifiers SET en_template=? WHERE zh_template=?", (e, zh))
    conn.executemany("INSERT OR REPLACE INTO zh_item_modifiers VALUES (?, ?)", sorted(new.items()))
    conn.commit()

    seed_path = BUNDLED_DATA_DIR / f"zh_localization_{POE2_PATCH}.json.gz"
    with gzip.open(seed_path, "rt", encoding="utf-8") as gz:
        seed = json.load(gz)
    mods = seed.get("item_modifiers", {})
    for zh, (_, e) in fixes.items():
        mods[zh] = e
    mods.update(new)
    seed["item_modifiers"] = mods
    with gzip.open(seed_path, "wt", encoding="utf-8") as gz:
        json.dump(seed, gz, sort_keys=True, ensure_ascii=False)
    print(f"applied: {len(fixes)} fixed, {len(new)} added")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
