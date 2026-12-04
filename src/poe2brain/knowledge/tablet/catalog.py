# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Mtime-cached SQLite Precursor Tablet catalog loader and EN/ZH base/goal resolvers."""

from __future__ import annotations

import json
import re
from pathlib import Path

from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.tablet.data import (
    _MOD_VALUE_TAGS,
    _PLURAL_NORMALIZATIONS,
    ALL_TABLET_SLUGS,
    GOAL_ALIASES,
    TABLET_ALIASES,
    ZH_TABLET_KEYWORD_MAP,
)
from poe2brain.knowledge.tablet.models import TabletGoal, TabletModOption, _TabletBaseRecord
from poe2brain.knowledge.waystone_regex import _sanitize_stat_text

_USES_REMAINING_RE = re.compile(r"(?P<uses>\d+)(?:\(\d+-\d+\))?\s+uses remaining", re.I)
_TABLET_IMPLICIT_LINE_RE = re.compile(
    r"^(?:\d+(?:\(\d+-\d+\))?\s+uses remaining"
    r"|Adds .+ to a Map"
    r"|Empowers the Map Boss of a Map"
    r"|Maps contain an? .+ Encounter)$",
    re.I,
)
_ROLL_RANGE_CAPTURE_RE = re.compile(
    r"\((?P<lo>[+-]?\d+(?:\.\d+)?)\s*-\s*(?P<hi>[+-]?\d+(?:\.\d+)?)\)"
)
_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_MAGIC_SUFFIX_AFTER_TABLET_RE = re.compile(r"(\btablet)\s+of\b.*$", re.I)

_CATALOG_CACHE: dict[tuple[Path, int, int], dict[str, _TabletBaseRecord]] = {}


def _catalog_cache_key(db_path: Path | None) -> tuple[Path, int, int] | None:
    target = (db_path or get_gamedata_db_path()).expanduser().resolve()
    try:
        st = target.stat()
    except OSError:
        return None
    return (target, st.st_mtime_ns, st.st_size)


def _clean_tablet_stat_text(stat_text: str) -> str:
    sanitized = _sanitize_stat_text(stat_text)
    if not sanitized:
        return ""
    kept = [ln for ln in sanitized.splitlines() if not ln.startswith("% ")]
    return "\n".join(kept) if kept else sanitized


def _value_tags_for_mod(mod_id: str, clean_text: str) -> list[str]:
    if mod_id in _MOD_VALUE_TAGS:
        return list(_MOD_VALUE_TAGS[mod_id])
    low = clean_text.lower()
    tags: list[str] = []
    if "pack size" in low:
        tags.extend(["pack_size", "density", "top_tier"])
    if "rarity of items" in low:
        tags.extend(["item_rarity", "currency", "top_tier"])
    if "rare monster" in low:
        tags.extend(["rare_monsters", "density", "high_value"])
    if "waystone" in low:
        tags.extend(["waystone_sustain", "high_value"])
    if "experience" in low:
        tags.extend(["xp", "high_value"])
    if "chance to contain" in low:
        tags.extend(["extra_content_chance", "low_value"])
    return list(dict.fromkeys(tags or ["utility"]))


def _normalize_match_text(text: str) -> str:
    norm = _ROLL_RANGE_CAPTURE_RE.sub("#", text.strip().lower())
    norm = _NUMBER_RE.sub("#", norm)
    norm = norm.replace("+#", "#")
    norm = re.sub(r"\bin your maps\b", "in map", norm)
    norm = re.sub(r"\bin maps\b", "in map", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    for plural, singular in _PLURAL_NORMALIZATIONS:
        norm = re.sub(rf"\b{plural}\b", singular, norm)
    return norm


def _parse_tablet_implicit(implicits_json: str) -> tuple[str, int]:
    try:
        entries = json.loads(implicits_json)
    except (TypeError, ValueError):
        entries = []
    effect_lines: list[str] = []
    default_uses = 10
    for entry in entries:
        for raw_ln in str(entry).splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            m_uses = _USES_REMAINING_RE.search(ln)
            if m_uses:
                default_uses = int(m_uses.group("uses"))
            else:
                effect_lines.append(ln)
    return (" / ".join(effect_lines) if effect_lines else "Modifies a Map", default_uses)


def _load_tablet_catalog(db: GamedataDB) -> dict[str, _TabletBaseRecord]:
    cache_key = _catalog_cache_key(db.db_path)
    if cache_key is not None and cache_key in _CATALOG_CACHE:
        return _CATALOG_CACHE[cache_key]

    base_rows = db.query_all(
        """
        SELECT name, item_class, poe2db_slug, drop_level, max_prefixes, max_suffixes, implicits_json
        FROM base_items
        WHERE item_class = 'TowerAugmentation' AND is_live_poe2 = 1
        ORDER BY poe2db_slug
        """
    )
    zh_rows = db.query_all(
        """
        SELECT en_name, locale, zh_name
        FROM entity_names
        WHERE category = 'base_item' AND en_name LIKE '%Tablet%'
        ORDER BY CASE locale WHEN 'zh-CN' THEN 0 WHEN 'zh-TW' THEN 1 ELSE 2 END
        """
    )
    zh_by_en: dict[str, str] = {}
    for r in zh_rows:
        en = str(r["en_name"])
        if en not in zh_by_en:
            zh_by_en[en] = str(r["zh_name"])

    mod_rows = db.query_all(
        """
        SELECT base_group_slug, source_pool, affix_side, mod_id, affix_name, weight, stat_text
        FROM mod_tiers
        WHERE base_group_slug LIKE '%_Tablet' AND stat_text != ''
        ORDER BY base_group_slug, affix_side, mod_id
        """
    )
    grouped_mods: dict[str, dict[str, list[dict[str, object]]]] = {}
    excluded_counts: dict[str, int] = {}
    for r in mod_rows:
        slug = str(r["base_group_slug"])
        side = str(r["affix_side"])
        pool = str(r["source_pool"])
        if side not in ("prefix", "suffix") or pool == "corruption_upgrade":
            excluded_counts[slug] = excluded_counts.get(slug, 0) + 1
            continue
        clean_txt = _clean_tablet_stat_text(str(r["stat_text"]))
        if not clean_txt:
            continue
        grouped_mods.setdefault(slug, {"prefix": [], "suffix": []})[side].append(
            {
                "mod_id": str(r["mod_id"]),
                "affix_side": side,
                "affix_name": str(r["affix_name"] or r["mod_id"]).strip(),
                "stat_text": clean_txt,
                "weight": int(r["weight"]),
            }
        )

    catalog: dict[str, _TabletBaseRecord] = {}
    for br in base_rows:
        slug = str(br["poe2db_slug"] or "")
        if not slug:
            continue
        name = str(br["name"])
        raw_p = grouped_mods.get(slug, {}).get("prefix", [])
        raw_s = grouped_mods.get(slug, {}).get("suffix", [])
        p_total = sum(int(m["weight"]) for m in raw_p)
        s_total = sum(int(m["weight"]) for m in raw_s)

        prefixes = tuple(
            TabletModOption(
                mod_id=str(m["mod_id"]),
                affix_side="prefix",
                affix_name=str(m["affix_name"]),
                stat_text=str(m["stat_text"]),
                weight=int(m["weight"]),
                roll_probability_pct=(
                    round(100.0 * int(m["weight"]) / p_total, 4) if p_total > 0 else 0.0
                ),
                value_tags=_value_tags_for_mod(str(m["mod_id"]), str(m["stat_text"])),
            )
            for m in raw_p
        )
        suffixes = tuple(
            TabletModOption(
                mod_id=str(m["mod_id"]),
                affix_side="suffix",
                affix_name=str(m["affix_name"]),
                stat_text=str(m["stat_text"]),
                weight=int(m["weight"]),
                roll_probability_pct=(
                    round(100.0 * int(m["weight"]) / s_total, 4) if s_total > 0 else 0.0
                ),
                value_tags=_value_tags_for_mod(str(m["mod_id"]), str(m["stat_text"])),
            )
            for m in raw_s
        )
        implicit_effect, default_uses = _parse_tablet_implicit(str(br["implicits_json"] or "[]"))
        catalog[slug] = _TabletBaseRecord(
            base_name=name,
            slug=slug,
            zh_name=zh_by_en.get(name),
            item_class=str(br["item_class"]),
            drop_level=int(br["drop_level"]),
            max_prefixes=int(br["max_prefixes"]),
            max_suffixes=int(br["max_suffixes"]),
            implicit_effect=implicit_effect,
            default_uses=default_uses,
            prefixes=prefixes,
            suffixes=suffixes,
            prefix_total_weight=p_total,
            suffix_total_weight=s_total,
            excluded_corrupted_count=excluded_counts.get(slug, 0),
        )

    if cache_key is not None:
        if len(_CATALOG_CACHE) >= 8:
            _CATALOG_CACHE.clear()
        _CATALOG_CACHE[cache_key] = catalog
    return catalog


def get_tablet_catalog(db_path: Path | None = None) -> dict[str, _TabletBaseRecord]:
    """Return mtime-cached Precursor Tablet catalog, querying SQLite only on cache miss."""
    cache_key = _catalog_cache_key(db_path)
    if cache_key is not None and cache_key in _CATALOG_CACHE:
        return _CATALOG_CACHE[cache_key]
    with GamedataDB(db_path) as db:
        return _load_tablet_catalog(db)


def resolve_tablet_slug(query: str, catalog: dict[str, _TabletBaseRecord] | None = None) -> str:
    """Resolve an EN/ZH tablet name or alias to its canonical SQLite `*_Tablet` slug."""
    raw = query.strip()
    if not raw:
        raise ValueError("Empty tablet name. Expected one of: " + ", ".join(ALL_TABLET_SLUGS))

    low = raw.lower()
    norm = re.sub(r"[\s_-]+", " ", low).strip()
    # Strip trailing Magic suffix (`... Tablet of the Boss`) before alias matching so
    # suffix words like "of the Boss" never mis-resolve a generic Precursor Tablet as Overseer.
    base_norm = _MAGIC_SUFFIX_AFTER_TABLET_RE.sub(r"\1", norm).strip()
    compact = base_norm.replace(" ", "")

    for cand in (raw, low, norm, norm.replace(" ", "_"), base_norm, base_norm.replace(" ", "_")):
        if cand in TABLET_ALIASES:
            return TABLET_ALIASES[cand]

    if catalog:
        for slug, rec in catalog.items():
            if low in (slug.lower(), rec.base_name.lower()) or base_norm in (
                slug.lower(),
                rec.base_name.lower(),
            ):
                return slug
            if rec.zh_name and raw == rec.zh_name:
                return slug

    for alias, slug in sorted(TABLET_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True):
        if alias in ("precursor tablet", "generic", "generic tablet"):
            continue
        if alias in base_norm or alias.replace(" ", "") in compact:
            return slug

    if "precursor tablet" in base_norm or base_norm == "tablet":
        return "Irradiated_Tablet"

    valid = ", ".join(s.replace("_", " ") for s in ALL_TABLET_SLUGS)
    raise ValueError(f"Unknown Precursor Tablet {query!r}. Valid PoE2 0.5.5 tablets: {valid}.")


def resolve_tablet_goal(goal: str) -> TabletGoal:
    """Resolve an EN/ZH farming goal alias to a canonical `TabletGoal`."""
    raw = goal.strip()
    low = raw.lower()
    norm = re.sub(r"[\s-]+", "_", low).strip("_")
    spaced = re.sub(r"[\s_-]+", " ", low).strip()

    for cand in (raw, low, norm, spaced):
        if cand in GOAL_ALIASES:
            return GOAL_ALIASES[cand]

    for alias, canonical in sorted(GOAL_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True):
        if alias in low or alias in spaced:
            return canonical

    valid = ", ".join(sorted(set(GOAL_ALIASES.values())))
    raise ValueError(f"Unknown tablet planning goal {goal!r}. Supported goals: {valid}.")


def _translate_tablet_keyword(query: str) -> str:
    out = query.strip()
    for zh, en in ZH_TABLET_KEYWORD_MAP:
        if zh in out:
            out = out.replace(zh, f" {en} ")
    return re.sub(r"\s+", " ", out).strip()
