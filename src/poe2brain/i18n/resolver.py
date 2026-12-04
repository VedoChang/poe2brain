# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Entity resolution, glossary-locked prose/SRT translation, and CN build report helpers."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal

from poe2brain.i18n.catalog import LocaleCatalog, decode_icon_asset_path, get_locale_catalog
from poe2brain.i18n.modifiers import contains_cjk, strip_inline_markup
from poe2brain.i18n.slang import (
    MAINLAND_UNIQUE_NAMES,
    SORTED_ZH_TERMS,
    UNIQUE_ICON_LEAF_MAP,
    ZH_TO_EN_ALIASES,
)

BuildLanguage = Literal["en", "zh", "zh-CN", "zh-TW"]
CanonicalLocale = Literal["en", "zh-CN", "zh-TW"]

_LOCALE_ALIASES: dict[str, CanonicalLocale] = {
    "en": "en",
    "en-us": "en",
    "us": "en",
    "zh-cn": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "zh": "zh-CN",
    "cn": "zh-CN",
    "zh-tw": "zh-TW",
    "zh_tw": "zh-TW",
    "zh-hant": "zh-TW",
    "tw": "zh-TW",
}

_CATEGORY_ALIASES: dict[str, str] = {
    "gem": "skill",
    "gems": "skill",
    "base": "base_item",
    "bases": "base_item",
    "item": "base_item",
    "uniques": "unique",
    "augments": "augment",
    "passives": "passive",
    "skills": "skill",
}

_ROMAN_SUFFIX_RE = re.compile(r"(?<=[\u3400-\u9fff])([IVX]+)$")
_SRT_INDEX_RE = re.compile(r"^\s*\d+\s*$")
_SRT_TIME_RE = re.compile(
    r"^\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}.*$"
)
_LINE_END_RE = re.compile(r"(\r\n|\n|\r)$")


def _normalize_locale(locale: str) -> CanonicalLocale:
    key = (locale or "").strip().lower()
    if key in _LOCALE_ALIASES:
        return _LOCALE_ALIASES[key]
    raise ValueError(f"Unsupported locale {locale!r}; expected one of 'en', 'zh-CN', 'zh-TW'.")


def is_zh_language(lang: str | None) -> bool:
    if not lang:
        return False
    return lang.strip().lower() in {
        "zh",
        "cn",
        "zh-cn",
        "zh_cn",
        "zh-hans",
        "tw",
        "zh-tw",
        "zh_tw",
        "zh-hant",
    }


def _normalize_category(category: str | None) -> str | None:
    if category is None:
        return None
    key = category.strip().lower()
    return _CATEGORY_ALIASES.get(key, key) if key else None


@dataclass(frozen=True, slots=True)
class _SqliteArtIndex:
    unique_by_dds: dict[str, str]
    unique_by_leaf: dict[str, str]
    augment_by_dds: dict[str, str]
    augment_by_leaf: dict[str, str]
    gem_by_dds: dict[str, str]
    gem_by_leaf: dict[str, str]


@cache
def _get_sqlite_art_index() -> _SqliteArtIndex:
    """Load build-time `dds_file` and `art_leaf` maps from SQLite `uniques`, `augments`, `gems`."""
    unique_by_dds: dict[str, str] = {}
    unique_by_leaf: dict[str, str] = {}
    augment_by_dds: dict[str, str] = {}
    augment_by_leaf: dict[str, str] = {}
    gem_by_dds: dict[str, str] = {}
    gem_by_leaf: dict[str, str] = {}

    from poe2brain.knowledge.db import GamedataDB

    try:
        with GamedataDB(auto_sync=False) as db:
            for table, dds_dst, leaf_dst in (
                ("uniques", unique_by_dds, unique_by_leaf),
                ("augments", augment_by_dds, augment_by_leaf),
                ("gems", gem_by_dds, gem_by_leaf),
            ):
                cols = {
                    str(r["name"]) for r in db.query_all(f"PRAGMA table_info({table})")
                }
                if "dds_file" not in cols or "art_leaf" not in cols:
                    continue
                for row in db.query_all(
                    f"SELECT name, dds_file, art_leaf FROM {table} "
                    "WHERE is_live_poe2 = 1 AND (dds_file IS NOT NULL OR art_leaf IS NOT NULL) "
                    "ORDER BY name ASC"
                ):
                    nm = str(row["name"]).strip()
                    if not nm:
                        continue
                    dds = str(row["dds_file"] or "").strip()
                    leaf = str(row["art_leaf"] or "").strip()
                    if dds:
                        dds_dst.setdefault(dds.lower(), nm)
                    if leaf:
                        leaf_dst.setdefault(leaf.lower(), nm)
    except (FileNotFoundError, OSError, ValueError):
        pass

    return _SqliteArtIndex(
        unique_by_dds=unique_by_dds,
        unique_by_leaf=unique_by_leaf,
        augment_by_dds=augment_by_dds,
        augment_by_leaf=augment_by_leaf,
        gem_by_dds=gem_by_dds,
        gem_by_leaf=gem_by_leaf,
    )


@cache
def get_jewel_radius_defaults() -> tuple[dict[str, str], dict[str, str]]:
    """Load `(unique_jewel_radii, base_jewel_radii)` directly from SQLite gamedata."""
    unique_radii: dict[str, str] = {}
    base_radii: dict[str, str] = {}
    base_unique_candidates: dict[str, set[str]] = {}
    radius_re = re.compile(r"^Radius:\s*(.+)$", re.IGNORECASE)
    from poe2brain.knowledge.db import GamedataDB

    try:
        with GamedataDB(auto_sync=False) as db:
            for row in db.query_all(
                "SELECT name, base_type, explicits_json FROM uniques WHERE slot_category = 'jewel'"
            ):
                uname = str(row["name"] or "").strip()
                btype = str(row["base_type"] or "").strip()
                for line in json.loads(str(row["explicits_json"] or "[]")):
                    m = radius_re.match(str(line).strip())
                    if m:
                        rad = m.group(1).strip()
                        if uname:
                            unique_radii.setdefault(uname, rad)
                        if btype:
                            base_unique_candidates.setdefault(btype, set()).add(rad)
                        break

            for row in db.query_all(
                "SELECT name, tags_json FROM base_items WHERE item_class = 'Jewel'"
            ):
                bname = str(row["name"] or "").strip()
                tags = set(json.loads(str(row["tags_json"] or "[]")))
                if bname and "radius_jewel" in tags:
                    base_radii.setdefault(bname, "Small")
    except (FileNotFoundError, OSError, ValueError):
        return {}, {}

    for btype, rads in base_unique_candidates.items():
        if len(rads) == 1 and btype not in base_radii and btype not in {
            "Diamond",
            "Ruby",
            "Emerald",
            "Sapphire",
        }:
            base_radii[btype] = next(iter(rads))

    return unique_radii, base_radii


def strip_runic_prefix_zh(raw_base_zh: str) -> tuple[bool, bool, str]:
    """Parse CN runic prefixes (`符文师匠` / `符文`) -> `(runemaster, runeforged, stripped)`."""
    runemaster = raw_base_zh.startswith("符文师匠")
    runeforged = (
        not runemaster and raw_base_zh.startswith("符文") and raw_base_zh not in {"符文之叉"}
    )
    stripped = (
        raw_base_zh.removeprefix("符文师匠")
        if runemaster
        else (raw_base_zh.removeprefix("符文") if runeforged else raw_base_zh)
    )
    return runemaster, runeforged, stripped


def apply_runic_prefix(
    raw_base_zh: str,
    base_en: str,
    catalog: LocaleCatalog | None = None,
) -> str:
    """Apply `Runemastered ` / `Runeforged ` prefix to `base_en` when present in `raw_base_zh`."""
    cat = catalog if catalog is not None else get_locale_catalog()
    runemaster, runeforged, _ = strip_runic_prefix_zh(raw_base_zh)
    if runemaster and f"Runemastered {base_en}" in cat.all_bases:
        return f"Runemastered {base_en}"
    if runeforged and f"Runeforged {base_en}" in cat.all_bases:
        return f"Runeforged {base_en}"
    return base_en


def _resolve_base_from_dds(
    f_path: str,
    catalog: LocaleCatalog,
    *,
    runemaster: bool = False,
    runeforged: bool = False,
    ilvl: int = 82,
) -> str | None:
    candidates = catalog.dds_to_bases.get(f_path)
    if not candidates:
        return None
    if runemaster:
        pref = [c for c in candidates if c[0].startswith("Runemastered ")]
    elif runeforged:
        pref = [c for c in candidates if c[0].startswith("Runeforged ")]
    else:
        pref = [c for c in candidates if not c[0].startswith(("Runemastered ", "Runeforged "))]
    pool = pref or candidates
    eligible = [c for c in pool if c[1] <= max(1, ilvl)] or pool
    eligible.sort(key=lambda item: item[1], reverse=True)
    return eligible[0][0]


def _resolve_unique_from_icon(
    f_path: str | None,
    leaf: str | None,
    catalog: LocaleCatalog,
) -> str | None:
    art = _get_sqlite_art_index()
    if f_path:
        norm_dds = f_path.removeprefix("Art/").removesuffix(".dds").lower()
        dds_hit = art.unique_by_dds.get(norm_dds)
        if dds_hit:
            return dds_hit
    if leaf:
        leaf_low = leaf.lower()
        leaf_hit = art.unique_by_leaf.get(leaf_low)
        if leaf_hit:
            return leaf_hit
        mapped = UNIQUE_ICON_LEAF_MAP.get(leaf_low)
        if mapped:
            return mapped
        slug_hit = catalog.uniques_by_slug.get(re.sub(r"[^a-z0-9]", "", leaf_low))
        if slug_hit:
            return slug_hit[0]
    return None


def _resolve_augment_from_icon(
    f_path: str | None,
    leaf: str | None,
    catalog: LocaleCatalog,
) -> str | None:
    art = _get_sqlite_art_index()
    if f_path:
        norm_dds = f_path.removeprefix("Art/").removesuffix(".dds")
        hit = catalog.dds_to_augment.get(norm_dds) or art.augment_by_dds.get(norm_dds.lower())
        if hit:
            return hit
    if leaf:
        hit = art.augment_by_leaf.get(leaf.lower())
        if hit:
            return hit
    return None


def _resolve_to_english(
    cleaned: str,
    *,
    category: str | None,
    icon_url: str | None,
    catalog: LocaleCatalog,
    ilvl: int = 82,
) -> str | None:
    norm_zh = _ROMAN_SUFFIX_RE.sub(r" \1", cleaned) if cleaned else ""
    f_path, leaf = decode_icon_asset_path(icon_url)
    runemaster, runeforged, stripped_runic = strip_runic_prefix_zh(cleaned)

    def _apply_runic(base_en: str) -> str:
        if runemaster and f"Runemastered {base_en}" in catalog.all_bases:
            return f"Runemastered {base_en}"
        if runeforged and f"Runeforged {base_en}" in catalog.all_bases:
            return f"Runeforged {base_en}"
        return base_en

    if category is not None:
        if cleaned:
            low = cleaned.lower()
            en_direct = catalog.en_by_category_lower.get(category, {}).get(low)
            if en_direct:
                return en_direct

            cat_zh = catalog.zh_to_en_by_category.get(category, {})
            if cleaned in cat_zh:
                return cat_zh[cleaned]
            if norm_zh in cat_zh:
                return cat_zh[norm_zh]

            if category == "unique":
                hit = catalog.zh_to_unique.get(cleaned) or ZH_TO_EN_ALIASES.get(cleaned)
                if hit and hit in catalog.uniques_by_name:
                    return hit
            elif category == "base_item":
                base_hit = catalog.zh_to_base.get(cleaned) or catalog.zh_to_base.get(stripped_runic)
                if not base_hit:
                    alias_base = ZH_TO_EN_ALIASES.get(cleaned) or ZH_TO_EN_ALIASES.get(
                        stripped_runic
                    )
                    if alias_base and (
                        alias_base in catalog.all_bases or alias_base == "Fists of Stone"
                    ):
                        base_hit = alias_base
                if base_hit:
                    return _apply_runic(base_hit)
            elif category == "augment":
                aug_hit = catalog.zh_to_augment.get(cleaned) or ZH_TO_EN_ALIASES.get(cleaned)
                if aug_hit and aug_hit in catalog.augment_names:
                    return aug_hit
            elif category == "skill":
                skill_hit = (
                    catalog.gem_zh_to_en.get(norm_zh)
                    or catalog.gem_zh_to_en.get(cleaned)
                    or catalog.gem_zh_to_en.get(norm_zh.removesuffix("辅助").strip())
                    or ZH_TO_EN_ALIASES.get(norm_zh)
                    or ZH_TO_EN_ALIASES.get(cleaned)
                )
                if skill_hit:
                    return skill_hit
            elif category == "passive":
                passive_hit = catalog.passive_zh_to_en.get(cleaned) or ZH_TO_EN_ALIASES.get(cleaned)
                if passive_hit:
                    return passive_hit
            else:
                alias_hit = ZH_TO_EN_ALIASES.get(cleaned)
                cat_en = catalog.en_by_category_lower.get(category, {})
                if alias_hit and alias_hit.lower() in cat_en:
                    return cat_en[alias_hit.lower()]

        if category == "unique":
            return _resolve_unique_from_icon(f_path, leaf, catalog)
        if category == "augment":
            return _resolve_augment_from_icon(f_path, leaf, catalog)
        if category == "skill":
            art = _get_sqlite_art_index()
            if f_path:
                g_hit = art.gem_by_dds.get(f_path.removeprefix("Art/").removesuffix(".dds").lower())
                if g_hit:
                    return g_hit
            if leaf:
                return art.gem_by_leaf.get(leaf.lower())
        if category == "base_item" and f_path:
            return _resolve_base_from_dds(
                f_path, catalog, runemaster=runemaster, runeforged=runeforged, ilvl=ilvl
            )
        return None

    # Unscoped lookup across all categories.
    if cleaned:
        en_direct = catalog.all_en_lower.get(cleaned.lower())
        if en_direct:
            return en_direct

        for mapping in (
            catalog.zh_to_unique,
            catalog.canonical_zh_to_en,
            ZH_TO_EN_ALIASES,
            catalog.zh_to_base,
            catalog.zh_to_augment,
            catalog.gem_zh_to_en,
            catalog.passive_zh_to_en,
        ):
            if cleaned in mapping:
                return mapping[cleaned]
            if norm_zh != cleaned and norm_zh in mapping:
                return mapping[norm_zh]

        if stripped_runic != cleaned and stripped_runic in catalog.zh_to_base:
            return _apply_runic(catalog.zh_to_base[stripped_runic])

    aug_hit = _resolve_augment_from_icon(f_path, leaf, catalog)
    if aug_hit:
        return aug_hit
    if f_path and "/Uniques/" in f_path:
        u_hit = _resolve_unique_from_icon(f_path, leaf, catalog)
        if u_hit:
            return u_hit
    u_hit = _resolve_unique_from_icon(f_path, leaf, catalog)
    if u_hit:
        return u_hit
    if f_path:
        return _resolve_base_from_dds(
            f_path, catalog, runemaster=runemaster, runeforged=runeforged, ilvl=ilvl
        )
    return None


def resolve_entity(
    text: str,
    *,
    category: str | None = None,
    icon_url: str | None = None,
    target_locale: str = "en",
    ilvl: int = 82,
) -> str | None:
    """Resolve a PoE2 entity across `en`, `zh-CN`, and `zh-TW`, with DDS icon fallback."""
    dst = _normalize_locale(target_locale)
    cat = _normalize_category(category)
    cleaned = strip_inline_markup(text).strip() if text else ""
    if not cleaned and not icon_url:
        return None

    catalog = get_locale_catalog()
    en_name = _resolve_to_english(
        cleaned, category=cat, icon_url=icon_url, catalog=catalog, ilvl=ilvl
    )
    if not en_name:
        return None
    if dst == "en":
        return en_name

    loc_by_cat = catalog.en_to_locale.get(dst, {})
    if cat is not None:
        search_cats = (cat, "base_item", "currency") if cat == "augment" else (cat,)
        for search_cat in search_cats:
            hit = loc_by_cat.get(search_cat, {}).get(en_name)
            if hit:
                return hit
    return catalog.en_to_locale_flat.get(dst, {}).get(en_name)


@cache
def _opencc_converter(direction: Literal["s2t", "t2s"]) -> Any:
    try:
        from opencc import OpenCC  # type: ignore[import-not-found]
    except ImportError:
        return None
    config = "s2twp" if direction == "s2t" else "tw2sp"
    try:
        return OpenCC(config)
    except Exception:
        return OpenCC(direction)


def _convert_chinese_script(text: str, direction: Literal["s2t", "t2s"]) -> str:
    if not text or not contains_cjk(text):
        return text
    converter = _opencc_converter(direction)
    if converter is not None:
        return str(converter.convert(text))
    catalog = get_locale_catalog()
    table = catalog.s2t_char_table if direction == "s2t" else catalog.t2s_char_table
    return text.translate(table)


@cache
def _glossary_buckets(
    source_locale: CanonicalLocale,
    target_locale: CanonicalLocale,
) -> dict[str, tuple[tuple[str, str], ...]]:
    catalog = get_locale_catalog()
    raw_map: dict[str, str] = {}

    if source_locale == "zh-CN" and target_locale == "zh-TW":
        raw_map = dict(catalog.zh_cn_to_zh_tw)
    elif source_locale == "zh-TW" and target_locale == "zh-CN":
        raw_map = dict(catalog.zh_tw_to_zh_cn)
    elif source_locale in {"zh-CN", "zh-TW"} and target_locale == "en":
        raw_map = {k: v for k, v in catalog.canonical_zh_to_en.items() if len(k) >= 2}
        if source_locale == "zh-CN":
            for k, v in MAINLAND_UNIQUE_NAMES.items():
                raw_map.setdefault(k, v)
    elif source_locale == "en" and target_locale in {"zh-CN", "zh-TW"}:
        raw_map = {
            k: v
            for k, v in catalog.en_to_locale_flat.get(target_locale, {}).items()
            if len(k) >= 3
        }

    grouped: dict[str, list[tuple[str, str]]] = {}
    for src_term, dst_term in raw_map.items():
        if not src_term or not dst_term:
            continue
        grouped.setdefault(src_term[0], []).append((src_term, dst_term))

    return {
        ch: tuple(sorted(pairs, key=lambda kv: len(kv[0]), reverse=True))
        for ch, pairs in grouped.items()
    }


def _is_ascii_word_char(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch == "_")


def _translate_line(
    line: str,
    *,
    source_locale: CanonicalLocale,
    target_locale: CanonicalLocale,
    buckets: dict[str, tuple[tuple[str, str], ...]],
    script_dir: Literal["s2t", "t2s"] | None,
) -> str:
    if not line or _SRT_INDEX_RE.match(line) or _SRT_TIME_RE.match(line):
        return line
    if source_locale in {"zh-CN", "zh-TW"} and not contains_cjk(line):
        return line

    require_word_bounds = source_locale == "en"
    out: list[str] = []
    prose: list[str] = []
    n = len(line)
    i = 0

    def _flush_prose() -> None:
        if not prose:
            return
        chunk = "".join(prose)
        prose.clear()
        out.append(_convert_chinese_script(chunk, script_dir) if script_dir else chunk)

    while i < n:
        cands = buckets.get(line[i])
        matched: tuple[str, str] | None = None
        if cands and (not require_word_bounds or i == 0 or not _is_ascii_word_char(line[i - 1])):
            for src_term, dst_term in cands:
                end = i + len(src_term)
                if end <= n and line.startswith(src_term, i):
                    if require_word_bounds and end < n and _is_ascii_word_char(line[end]):
                        continue
                    matched = (src_term, dst_term)
                    break
        if matched is not None:
            _flush_prose()
            out.append(matched[1])
            i += len(matched[0])
        else:
            prose.append(line[i])
            i += 1

    _flush_prose()
    return "".join(out)


def translate_text(
    text: str,
    *,
    source_locale: str = "zh-CN",
    target_locale: str = "zh-TW",
) -> str:
    """Glossary-locked prose & SRT translator keeping PoE2 terms consistent across locales."""
    if not text:
        return text
    src = _normalize_locale(source_locale)
    dst = _normalize_locale(target_locale)
    if src == dst:
        return text

    buckets = _glossary_buckets(src, dst)
    script_dir: Literal["s2t", "t2s"] | None = None
    if src == "zh-CN" and dst == "zh-TW":
        script_dir = "s2t"
    elif src == "zh-TW" and dst == "zh-CN":
        script_dir = "t2s"

    out_lines: list[str] = []
    for raw_line in text.splitlines(keepends=True):
        m_end = _LINE_END_RE.search(raw_line)
        if m_end:
            body, ending = raw_line[: m_end.start()], m_end.group(1)
        else:
            body, ending = raw_line, ""
        translated = _translate_line(
            body,
            source_locale=src,
            target_locale=dst,
            buckets=buckets,
            script_dir=script_dir,
        )
        out_lines.append(translated + ending)
    return "".join(out_lines)


class SocketedItemTextRequired(ValueError):
    def __init__(self, name: str, count: int) -> None:
        self.item_name = name
        self.socket_count = count
        super().__init__(
            f"已记下「{name}」和 {count} 孔。请在游戏里对物品按 Ctrl+C，把完整物品文字贴过来。"
        )


def require_text_for_socket_query(query: str, *, knowledge_lookup: bool = False) -> None:
    """Preserve the socket constraint when the player's nickname has no verified item identity."""
    count = r"(?P<count>[1-6一二三四五六])\s*[孔洞槽]"
    name = r"(?P<name>[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9·]*)"
    query = query.strip()
    match = re.fullmatch(count + r"\s*(?:的\s*)?" + name, query) or re.fullmatch(
        name + r"\s*" + count, query
    )
    if match:
        if knowledge_lookup and translate_zh_query(match["name"]) != match["name"]:
            return
        number = match["count"].translate(str.maketrans("一二三四五六", "123456"))
        raise SocketedItemTextRequired(match["name"], int(number))


def _is_cjk_subsequence(short: str, full: str) -> bool:
    it = iter(full)
    return all(ch in it for ch in short)


def resolve_fuzzy_zh_candidates(
    query: str, *, category: str | None = None
) -> list[tuple[str, str]]:
    """Return `(zh_label, en_canonical)` ordered-subsequence matches for CJK abbreviations."""
    q = query.strip()
    if len(q) < 2 or not contains_cjk(q):
        return []
    pool: dict[str, set[str]] = {}
    names_by_cat = get_locale_catalog().build_names
    cats = (category,) if category and category in names_by_cat else tuple(names_by_cat.keys())
    for cat in cats:
        for en, zh in names_by_cat[cat].items():
            pool.setdefault(zh, set()).add(en)
    if category is None:
        for zh, en in ZH_TO_EN_ALIASES.items():
            pool.setdefault(zh, set()).add(en)

    hits: list[tuple[int, str, str]] = []
    for zh, en_set in pool.items():
        if len(en_set) != 1 or len(zh) <= len(q):
            continue
        if q in zh:
            hits.append((0, zh, next(iter(en_set))))
        elif zh[0] == q[0] and _is_cjk_subsequence(q, zh):
            hits.append((1, zh, next(iter(en_set))))
    hits.sort(key=lambda row: (row[0], len(row[1]), row[1]))
    seen_en: dict[str, str] = {}
    for _, zh, en in hits:
        seen_en.setdefault(en, zh)
    return [(zh, en) for en, zh in seen_en.items()]


def translate_zh_query(text: str) -> str:
    """Translate Chinese PoE2 terms in a user query into canonical English terms."""
    if not text or not contains_cjk(text):
        return text
    stripped = text.strip()
    exact = get_locale_catalog().canonical_zh_to_en.get(stripped)
    if exact:
        return exact
    out = text
    for zh, en in SORTED_ZH_TERMS:
        if zh in out:
            out = out.replace(zh, f" {en} ")
    translated = " ".join(out.split())
    if translated == stripped:
        fuzzy = resolve_fuzzy_zh_candidates(stripped)
        if len(fuzzy) == 1:
            return fuzzy[0][1]
    return translated


_REPORT_NAME_FIELDS = {
    "class_name": "class",
    "ascendancy_name": "ascendancy",
    **dict.fromkeys(
        (
            "main_skill",
            "source_main_skill",
            "alternate_main_skill",
            "skill_name",
            "active_skill",
            "active_skill_name",
            "active_skill_label",
            "active_skills",
            "added_skills",
            "removed_skills",
            "active_gems",
            "support_gems",
            "current_supports",
            "added_supports",
            "removed_supports",
            "lineage_conflict_skill",
            "replaces_gem",
            "gem_name",
        ),
        "skill",
    ),
    **dict.fromkeys(
        (
            "keystones",
            "notables",
            "added_keystones",
            "removed_keystones",
            "added_notables",
            "removed_notables",
            "ascendancy_notables",
            "class_notables",
            "added_ascendancy_nodes",
            "removed_ascendancy_nodes",
            "ring_notables",
            "nearby_unallocated_notables",
        ),
        "passive",
    ),
}


def _build_names_for_locale(locale: CanonicalLocale) -> dict[str, dict[str, str]]:
    cat = get_locale_catalog()
    if locale != "zh-TW":
        return cat.build_names
    tw_by_cat = cat.en_to_locale.get("zh-TW") or {}
    out: dict[str, dict[str, str]] = {}
    for category, cn_map in cat.build_names.items():
        tw_direct = tw_by_cat.get(category) or {}
        merged: dict[str, str] = {}
        for en_name, cn_name in cn_map.items():
            merged[en_name] = tw_direct.get(en_name) or cn_name.translate(cat.s2t_char_table)
        for en_name, tw_name in tw_direct.items():
            merged.setdefault(en_name, tw_name)
        out[category] = merged
    return out


def chinese_build_report(
    report: dict[str, Any],
    *,
    display: bool = False,
    locale: CanonicalLocale = "zh-CN",
) -> dict[str, Any]:
    """Supply encountered game names to agents (`names_zh`), or render them in terminal output."""
    glossary: dict[str, dict[str, str]] = {}
    names = _build_names_for_locale(locale)

    if not display:

        def collect(value: Any, category: str | None = None) -> None:
            if isinstance(value, list):
                for item in value:
                    collect(item, category)
            elif isinstance(value, dict):
                name_category = (
                    "passive" if "node_id" in value else ("skill" if "gem_id" in value else None)
                )
                for key, item in value.items():
                    if key == "skill_groups" and isinstance(item, dict):
                        for skill in item.values():
                            collect(skill, "skill")
                    else:
                        cat_key = name_category if key == "name" else _REPORT_NAME_FIELDS.get(key)
                        collect(item, cat_key)
            elif category and isinstance(value, str) and value in names[category]:
                glossary.setdefault(category, {})[value] = names[category][value]

        collect(report)
        return {**report, "names_zh": glossary}

    def visit(value: Any, category: str | None = None) -> Any:
        if isinstance(value, list):
            return [visit(item, category) for item in value]
        if isinstance(value, dict):
            name_category = (
                "passive" if "node_id" in value else ("skill" if "gem_id" in value else None)
            )
            return {
                key: (
                    {index: visit(skill, "skill") for index, skill in item.items()}
                    if key == "skill_groups" and isinstance(item, dict)
                    else visit(
                        item, name_category if key == "name" else _REPORT_NAME_FIELDS.get(key)
                    )
                )
                for key, item in value.items()
            }
        if category and isinstance(value, str) and value in names[category]:
            translated = names[category][value]
            glossary.setdefault(category, {})[value] = translated
            return translated
        return value

    return visit(report)


_AUDIT_BOSSES = {
    "None": "普通敌人",
    "Boss": "普通首领",
    "Pinnacle": "巅峰首领",
    "Uber": "终极巅峰首领",
}
_AUDIT_DAMAGE = {"full_dps": "计入总伤害的技能合计", "player": "角色技能", "minion": "召唤物技能"}
_AUDIT_RESISTS = {"fire": "火焰", "cold": "冰霜", "lightning": "闪电"}
_AUDIT_SLOTS = {
    "Weapon 1": "武器组一主手",
    "Weapon 2": "武器组一副手",
    "Weapon 1 Swap": "武器组二主手",
    "Weapon 2 Swap": "武器组二副手",
    "Helmet": "头盔",
    "Body Armour": "胸甲",
    "Gloves": "手套",
    "Boots": "鞋子",
    "Amulet": "项链",
    "Ring 1": "左戒指",
    "Ring 2": "右戒指",
    "Belt": "腰带",
    "Charm 1": "护符一",
    "Charm 2": "护符二",
    "Charm 3": "护符三",
    "Flask 1": "药剂一",
    "Flask 2": "药剂二",
    "Chakra": "空明之掌符文位",
    "Custom modifiers": "自定义词缀",
}
_AUDIT_CONDITIONS = {
    **_AUDIT_SLOTS,
    "enemyIsBoss": "首领类型",
    "resistancePenalty": "终局抗性惩罚",
    "customMods": "自定义词缀",
    "useFrenzyCharges": "狂怒球",
    "usePowerCharges": "暴击球",
    "useEnduranceCharges": "耐力球",
    "conditionEnemyCriticalWeakness": "敌人受到暴击弱点影响",
    "conditionCritRecently": "近期暴击",
    "conditionEnemyBlinded": "敌人被致盲",
    "conditionBeenHitRecently": "近期被击中",
    "conditionEnemyBleeding": "敌人流血",
    "conditionEnemyChilled": "敌人冰缓",
    "conditionEnemyIgnited": "敌人点燃",
    "multiplierNearbyEnemies": "附近敌人数",
    "multiplierNearbyRareOrUniqueEnemies": "附近稀有或传奇敌人数",
}
_AUDIT_RISKS = {
    "bleed_poison_es_bypass": "流血和中毒会绕过能量护盾，可用生命为 {s[life_unreserved]:,.0f}。",
    "chaos_2x_es_vulnerability": "混沌击中对能量护盾造成双倍损耗。"
    "混沌抗性 {s[chaos_resist]:.0f}%，可承受单次混沌伤害 {s[chaos_max_hit]:,.0f}。",
    "low_chaos_mitigation": "混沌抗性 {s[chaos_resist]:.0f}%，"
    "可承受单次混沌伤害 {s[chaos_max_hit]:,.0f}。",
    "low_pinnacle_phys_max_hit": "最多承受一次 {s[phys_max_hit]:,.0f} 的物理击中，"
    "低于巅峰首领重击参考值 {r[threshold_value]:,.0f}。",
    "unmet_attribute_requirements": "力量 {s[str_total]}/{s[req_str]}、敏捷 {s[dex_total]}/"
    "{s[req_dex]}、智慧 {s[int_total]}/{s[req_int]}，有装备或宝石的属性需求未满足。",
    "unpayable_mana_cost": "单次魔力消耗 {s[mana_cost]:,.0f}，可用 {s[mana_unreserved]:,.0f}。",
    "mana_sustain_deficit": "每秒消耗 {s[mana_per_second_cost]:,.0f} 魔力，"
    "每秒回复 {s[mana_regen]:,.0f}。请核对实战中的回蓝来源。",
    "passive_block_overcap": "格挡 {r[metric_value]:.0f}%，上限 {r[threshold_value]:.0f}%。",
}
_AUDIT_BOTTLENECK_BY_CODE = {
    "thin_attribute_margin": "属性余量很小，换装前核对力量、敏捷和智慧需求。",
    "low_chaos_resist": "比较候选装备时，优先检查混沌抗性。",
    "low_phys_max_hit": "调整防御后，用相同首领配置复算物理单次承伤。",
    "slow_mobility": "移动速度偏低，可检查鞋子的移动速度和位移技能。",
    "over_invested_iir": "物品稀有度投入偏高，可比较让出词缀后的伤害和防御。",
    "high_pob_inflation": "比较换装前后的收益时，使用同一套可持续配置。",
}


def _spirit_zh(set_number: int, total: int, reserved: int, free: int) -> str:
    return f"武器组 {set_number} 精魂总量 {total}，保留 {reserved}，剩余 {free:+d}。"


def format_audit_zh(audit: dict[str, Any], *, locale: CanonicalLocale = "zh-CN") -> str:
    raw, stats = audit["raw_stats"], audit["sustainable_pinnacle_stats"]
    before = _AUDIT_BOSSES.get(audit["configured_boss"], "未指定敌人")
    after = _AUDIT_BOSSES.get(audit["audited_boss"], "未指定敌人")
    raw_damage = _AUDIT_DAMAGE.get(raw["effective_dps_source"], "有效")
    damage = _AUDIT_DAMAGE.get(stats["effective_dps_source"], "有效")
    w_codes = set(audit.get("warning_codes") or ())
    b_codes = list(audit.get("bottleneck_codes") or ())
    lines = [
        f"原配置按{before}计算，复核按{after}的可持续状态计算。",
        f"原配置{raw_damage}每秒伤害 {raw['effective_dps']:,.1f}，"
        f"可持续{damage}每秒伤害 {stats['effective_dps']:,.1f}，"
        f"原配置相对复核值 {audit['dps_inflation_pct']:+.1f}%。",
        f"有效生命 {raw['total_ehp']:,.0f} → {stats['total_ehp']:,.0f}，"
        f"原配置相对复核值 {audit['ehp_inflation_pct']:+.1f}%。",
        f"生命 {stats['life']:,.0f}，能量护盾 {stats['energy_shield']:,.0f}，"
        f"可用魔力 {stats['mana_unreserved']:,.0f} / {stats['mana']:,.0f}。",
    ]
    if "skill_group_mismatch" in w_codes or (
        not stats["skill_group_confirmed"]
        and stats["source_skill_group"] != stats["calculated_skill_group"]
    ):
        lines.append("存档和复核选了不同的技能组。先确认你平时用哪组，再判断是否需要换装。")
    if stats["spirit_calculated"]:
        lines.append(
            _spirit_zh(
                stats["weapon_set"],
                stats["spirit_total"],
                stats["spirit_reserved"],
                stats["spirit_unreserved"],
            )
        )
    else:
        lines.append("本次未能算出当前武器组的精魂。")
    swap = audit["weapon_swap_audit"]
    if swap:
        other = swap["alternate_set"]
        lines.append(
            f"武器组 {other} 使用技能组 {swap['alternate_skill_group']}"
            f"（{swap['alternate_main_skill']}），有效每秒伤害 {swap['alternate_full_dps']:,.1f}，"
            f"有效生命 {swap['alternate_total_ehp']:,.0f}。"
        )
        if swap["alternate_spirit_calculated"]:
            lines.append(
                _spirit_zh(
                    other,
                    swap["alternate_spirit_total"],
                    swap["alternate_spirit_reserved"],
                    swap["alternate_spirit_unreserved"],
                )
            )
        else:
            lines.append(f"本次未能算出武器组 {other} 的精魂。")
        if not swap["alternate_attributes_met"]:
            lines.append(f"切到武器组 {other} 后，有装备或宝石的属性需求未满足。")
        if swap["ehp_drop_pct"] >= 20:
            lines.append(f"切到武器组 {other} 后，有效生命减少 {swap['ehp_drop_pct']:.1f}%。")
        for key in swap["newly_uncapped_resists"]:
            current, alternate = stats[f"{key}_resist"], swap["alternate_resists"][key]
            lines.append(
                f"切到武器组 {other} 后，{_AUDIT_RESISTS[key]}抗性"
                f"从 {current:.0f}% 降到 {alternate:.0f}%。"
            )
    elif "weapon_swap_same_set" in w_codes:
        lines.append("这个技能固定使用当前武器组，另一组没有独立的计算结果。")
    if (stats["spirit_calculated"] and stats["spirit_unreserved"] < 0) or (
        swap and swap["alternate_spirit_calculated"] and swap["alternate_spirit_unreserved"] < 0
    ):
        lines.append("请核对游戏里常用的武器组，以及这组实际开启的持续技能。")

    for risk in audit["hc_rip_risks"]:
        key = risk["risk_id"]
        text = _AUDIT_RISKS.get(key)
        if key.startswith("uncapped_"):
            element = _AUDIT_RESISTS[key.split("_")[1]]
            text = f"{element}抗性 {{r[metric_value]:.0f}}%，低于上限 {{r[threshold_value]:.0f}}%。"
        if text:
            level = {"critical": "严重风险", "high": "高风险", "medium": "留意", "info": "提示"}
            lines.append(f"{level[risk['severity']]} · " + text.format(s=stats, r=risk))
    if "conditional_support_padding" in w_codes:
        lines.append("部分辅助技能有触发或覆盖条件，请核对实战覆盖率。")
    if "unsustainable_speed_padding" in w_codes:
        lines.append(
            f"面板攻击或施法速度为每秒 {stats['attack_cast_speed']:.2f} 次，目前的回蓝难以维持。"
        )
    if "snapshot_drift" in w_codes:
        lines.append("复核结束时的存档校验有差异，请重新载入原始 PoB 码。")
    for code in b_codes:
        if code == "uncapped_elemental_resistances":
            names = [
                _AUDIT_RESISTS[r["risk_id"].split("_")[1]]
                for r in audit["hc_rip_risks"]
                if r["risk_id"].startswith("uncapped_")
            ]
            lines.append(f"先补足{'、'.join(names)}抗性。")
        elif code in _AUDIT_BOTTLENECK_BY_CODE:
            lines.append(_AUDIT_BOTTLENECK_BY_CODE[code])
    if "low_player_iir" in w_codes or "negative_player_iir" in w_codes:
        lines.append(f"当前装备物品稀有度 {stats['item_rarity_pct']:+.0f}%，请结合刷图目标判断。")
    if "unselected_quest_rewards" in w_codes and audit.get("unselected_quest_rewards"):
        q_cnt = len(audit["unselected_quest_rewards"])
        lines.append(
            f"导出档中有 {q_cnt} 项剧情永久奖励未勾选（如多选抗性/属性石柱），"
            "面板三抗或属性可能比游戏内偏低。"
        )
    if audit["stripped_flags"]:
        flags = audit["stripped_flags"]
        lines.append(f"复核时调整了 {len(flags)} 项战斗条件或配置。")
        for flag in flags:
            dps, ehp = flag["dps_inflation_pct"], flag["ehp_inflation_pct"]
            if dps or ehp:
                label = _AUDIT_CONDITIONS.get(flag["flag"], "其他战斗条件")
                lines.append(f"  {label}，单项伤害差 {dps:+.1f}%，有效生命差 {ehp:+.1f}%。")
    if audit.get("unmodeled_mechanics"):
        um_names = "、".join(str(u["skill_or_item"]) for u in audit["unmodeled_mechanics"])
        lines.append(
            f"注意：PoB2 未完整模拟 {um_names} 的触发/连击/荣耀机制，实测伤害可能与面板存在偏差。"
        )
    if audit["unparsed_modifiers"]:
        counts = Counter(
            _AUDIT_SLOTS.get(mod["source"], "其他部位") for mod in audit["unparsed_modifiers"]
        )
        slots = "、".join(f"{slot} {n} 条" for slot, n in counts.items())
        lines.append(f"PoB 未识别 {counts.total()} 条词缀（{slots}）。使用 --json 可查看原文。")
        if "unverified_item_resistances" in w_codes:
            lines.append(
                "抗性词缀未计入面板。请提供编年史角色链接或游戏内装备原文，核对后再补抗性。"
            )
    rendered = "\n".join(lines)
    if locale == "zh-TW":
        return rendered.translate(get_locale_catalog().s2t_char_table)
    return rendered
