# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Single cached LocaleCatalog built from SQLite gamedata tables."""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from poe2brain.i18n.slang import JEWEL_BASE_ZH_TO_EN, MAINLAND_UNIQUE_NAMES

_CATEGORY_PRIORITY: tuple[str, ...] = (
    "ascendancy",
    "class",
    "unique",
    "skill",
    "passive",
    "currency",
    "base_item",
)


def decode_icon_asset_path(icon_url: str | None) -> tuple[str | None, str | None]:
    """Extract `(dds_asset_path, icon_leaf)` from a GGG/Tencent `/gen/image/` icon URL."""
    if not icon_url:
        return None, None
    leaf = icon_url.rsplit("/", 1)[-1].removesuffix(".png").strip() or None
    m = re.search(r"/gen/image/([^/]+)/", icon_url)
    if not m:
        return None, leaf
    try:
        raw_b64 = m.group(1)
        raw_b64 += "=" * (-len(raw_b64) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(raw_b64))
        if isinstance(decoded, list) and len(decoded) >= 3 and isinstance(decoded[2], dict):
            f_path = str(decoded[2].get("f") or "").strip() or None
            return f_path, leaf
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return None, leaf
    return None, leaf


@dataclass(frozen=True, slots=True)
class LocaleCatalog:
    """Unified read-only localization & gamedata entity catalog backed by SQLite."""

    build_names: dict[str, dict[str, str]]
    canonical_zh_to_en: dict[str, str]
    en_to_locale: dict[str, dict[str, dict[str, str]]]
    en_to_locale_flat: dict[str, dict[str, str]]
    zh_to_en_by_category: dict[str, dict[str, str]]
    en_by_category_lower: dict[str, dict[str, str]]
    all_en_lower: dict[str, str]
    item_modifier_templates: dict[str, str]
    passive_zh_to_en: dict[str, str]
    uniques_by_name: dict[str, str]
    uniques_by_slug: dict[str, tuple[str, str]]
    zh_to_unique: dict[str, str]
    zh_to_base: dict[str, str]
    zh_to_augment: dict[str, str]
    dds_to_bases: dict[str, list[tuple[str, int]]]
    dds_to_augment: dict[str, str]
    all_bases: set[str]
    augment_names: set[str]
    active_gems_by_en: dict[str, str]
    support_gems_by_en: dict[str, str]
    gem_kind_by_en: dict[str, str]
    gem_zh_to_en: dict[str, str]
    spectres: dict[str, tuple[str, str]]
    quests: list[dict[str, Any]]
    # Glossary & pure-Python script fallback tables built from entity_names
    zh_cn_to_zh_tw: dict[str, str]
    zh_tw_to_zh_cn: dict[str, str]
    s2t_char_table: dict[int, int]
    t2s_char_table: dict[int, int]


def load_locale_catalog(db_path: Path | None = None) -> LocaleCatalog:
    """Build a fresh `LocaleCatalog` in a single SQLite read pass."""
    build_names: dict[str, dict[str, str]] = {
        "class": {},
        "ascendancy": {},
        "skill": {},
        "passive": {},
    }
    canonical_candidates: dict[str, set[str]] = {}
    en_to_locale: dict[str, dict[str, dict[str, str]]] = {
        "zh-CN": {},
        "zh-TW": {},
        "zh-TW-s": {},
    }
    zh_to_en_by_category: dict[str, dict[str, str]] = {}
    en_by_category_lower: dict[str, dict[str, str]] = {}
    all_en_lower: dict[str, str] = {}
    item_modifier_templates: dict[str, str] = {}

    uniques_by_name: dict[str, str] = {}
    uniques_by_slug: dict[str, tuple[str, str]] = {}
    zh_to_unique: dict[str, str] = dict(MAINLAND_UNIQUE_NAMES)
    zh_to_base: dict[str, str] = dict(JEWEL_BASE_ZH_TO_EN)
    zh_to_augment: dict[str, str] = {}
    dds_to_bases: dict[str, list[tuple[str, int]]] = {}
    dds_to_augment: dict[str, str] = {}
    all_bases: set[str] = set()
    augment_names: set[str] = set()
    active_gems_by_en: dict[str, str] = {}
    support_gems_by_en: dict[str, str] = {}
    gem_kind_by_en: dict[str, str] = {}
    gem_zh_to_en: dict[str, str] = {}
    spectres: dict[str, tuple[str, str]] = {}
    quests: list[dict[str, Any]] = []

    entity_variants: dict[tuple[str, str, str], list[str]] = {}

    from poe2brain.knowledge.db import GamedataDB

    with GamedataDB(db_path=db_path) as db:
        for row in db.query_all("SELECT category, en_name, zh_name FROM zh_build_names"):
            cat = str(row["category"])
            en_nm = str(row["en_name"])
            zh_nm = str(row["zh_name"])
            build_names.setdefault(cat, {})[en_nm] = zh_nm
            en_to_locale["zh-CN"].setdefault(cat, {})[en_nm] = zh_nm
            zh_to_en_by_category.setdefault(cat, {}).setdefault(zh_nm, en_nm)
            en_by_category_lower.setdefault(cat, {}).setdefault(en_nm.lower(), en_nm)
            canonical_candidates.setdefault(zh_nm, set()).add(en_nm)

        for en_sk, zh_sk in build_names.get("skill", {}).items():
            gem_zh_to_en.setdefault(zh_sk, en_sk)
            gem_zh_to_en.setdefault(zh_sk.removesuffix("辅助"), en_sk)

        for row in db.query_all("SELECT zh_template, en_template FROM zh_item_modifiers"):
            item_modifier_templates[str(row["zh_template"])] = str(row["en_template"])

        for row in db.query_all("SELECT name, base_type FROM uniques WHERE is_live_poe2 = 1"):
            uname = str(row["name"])
            btype = str(row["base_type"])
            uniques_by_name[uname] = btype
            en_by_category_lower.setdefault("unique", {}).setdefault(uname.lower(), uname)
            slug = re.sub(r"[^a-z0-9]", "", uname.lower())
            uniques_by_slug.setdefault(slug, (uname, btype))
            if uname.startswith("The "):
                uniques_by_slug.setdefault(
                    re.sub(r"[^a-z0-9]", "", uname[4:].lower()), (uname, btype)
                )

        for row in db.query_all(
            "SELECT name, drop_level, properties_json FROM base_items WHERE is_live_poe2 = 1"
        ):
            bname = str(row["name"])
            dlvl = int(row["drop_level"] or 1)
            all_bases.add(bname)
            en_by_category_lower.setdefault("base_item", {}).setdefault(bname.lower(), bname)
            props = json.loads(str(row["properties_json"] or "{}"))
            dds = str(props.get("dds_file") or "")
            if dds:
                key = dds.removeprefix("Art/").removesuffix(".dds")
                dds_to_bases.setdefault(key, []).append((bname, dlvl))

        for row in db.query_all("SELECT name FROM augments WHERE is_live_poe2 = 1"):
            aname = str(row["name"])
            all_bases.add(aname)
            augment_names.add(aname)
            en_by_category_lower.setdefault("augment", {}).setdefault(aname.lower(), aname)

        for dds_key, base_entries in dds_to_bases.items():
            aug_hits = [bname for bname, _ in base_entries if bname in augment_names]
            if len(aug_hits) == 1:
                dds_to_augment.setdefault(dds_key, aug_hits[0])

        for row in db.query_all("SELECT category, en_name, locale, zh_name FROM entity_names"):
            cat = str(row["category"])
            en_nm = str(row["en_name"])
            loc = str(row["locale"])
            zh_nm = str(row["zh_name"])
            canonical_candidates.setdefault(zh_nm, set()).add(en_nm)
            en_to_locale.setdefault(loc, {}).setdefault(cat, {}).setdefault(en_nm, zh_nm)
            zh_to_en_by_category.setdefault(cat, {}).setdefault(zh_nm, en_nm)
            en_by_category_lower.setdefault(cat, {}).setdefault(en_nm.lower(), en_nm)
            entity_variants.setdefault((cat, en_nm, loc), []).append(zh_nm)

            if cat == "unique" and en_nm in uniques_by_name:
                zh_to_unique.setdefault(zh_nm, en_nm)
            elif cat == "base_item":
                if en_nm in all_bases:
                    zh_to_base.setdefault(zh_nm, en_nm)
                zh_to_augment.setdefault(zh_nm, en_nm)
            elif cat == "currency":
                zh_to_augment.setdefault(zh_nm, en_nm)
            elif cat == "skill":
                gem_zh_to_en.setdefault(zh_nm, en_nm)
                gem_zh_to_en.setdefault(zh_nm.removesuffix("辅助"), en_nm)

        for row in db.query_all(
            "SELECT id, name, gem_kind FROM gems WHERE is_live_poe2 = 1 ORDER BY id"
        ):
            gid = str(row["id"])
            gname = str(row["name"])
            gkind = str(row["gem_kind"])
            low = gname.lower()
            en_by_category_lower.setdefault("skill", {}).setdefault(low, gname)
            is_sup = gkind in {"support", "lineage_support"} or "SupportGem" in gid
            if is_sup:
                if low not in support_gems_by_en or "/Gems/SupportGem" in gid:
                    support_gems_by_en[low] = gid
                    support_gems_by_en[low.removesuffix(" support")] = gid
            else:
                if low not in active_gems_by_en or "/Gems/SkillGem" in gid:
                    active_gems_by_en[low] = gid
            gem_kind_by_en.setdefault(low, gkind)

        for row in db.query_all("SELECT id, name FROM spectres"):
            sname = str(row["name"])
            spectres[sname.lower()] = (str(row["id"]), sname)

        for row in db.query_all(
            "SELECT quest_key, act_label, area, source, reward_kind, stat_text, options_json "
            "FROM quest_rewards ORDER BY act, area_level, quest_key"
        ):
            rkind = str(row["reward_kind"])
            if rkind == "skill_points":
                continue
            quests.append(
                {
                    "var": f"quest{row['act_label']}{row['area']}{row['source']}",
                    "info": str(row["source"]),
                    "kind": rkind,
                    "stat_text": str(row["stat_text"]),
                    "options": json.loads(str(row["options_json"] or "[]")),
                }
            )

    canonical_zh_to_en = {
        zh: next(iter(terms)) for zh, terms in canonical_candidates.items() if len(terms) == 1
    }
    passive_zh_to_en = dict(zh_to_en_by_category.get("passive", {}))

    # Build deterministic flat English -> locale maps following category priority.
    ordered_cats = list(_CATEGORY_PRIORITY)
    for loc_map in en_to_locale.values():
        for cat in loc_map:
            if cat not in ordered_cats:
                ordered_cats.append(cat)

    en_to_locale_flat: dict[str, dict[str, str]] = {}
    for loc, cat_map in en_to_locale.items():
        flat: dict[str, str] = {}
        for cat in ordered_cats:
            for en_nm, label in cat_map.get(cat, {}).items():
                flat.setdefault(en_nm, label)
        en_to_locale_flat[loc] = flat

    for cat in [*ordered_cats, "augment"]:
        for low, en_nm in en_by_category_lower.get(cat, {}).items():
            all_en_lower.setdefault(low, en_nm)

    # Build unambiguous zh-CN <-> zh-TW PoE2 glossary pairs and script char fallback tables.
    cn_to_tw_cands: dict[str, set[str]] = {}
    tw_to_cn_cands: dict[str, set[str]] = {}
    s2t_chars: dict[str, set[str]] = {}
    t2s_chars: dict[str, set[str]] = {}

    for cat in ordered_cats:
        cn_map = en_to_locale.get("zh-CN", {}).get(cat, {})
        tw_map = en_to_locale.get("zh-TW", {}).get(cat, {})
        for en_nm in cn_map.keys() & tw_map.keys():
            canon_cn = cn_map[en_nm]
            canon_tw = tw_map[en_nm]
            for cn_var in set([canon_cn, *entity_variants.get((cat, en_nm, "zh-CN"), [])]):
                if len(cn_var) >= 2:
                    cn_to_tw_cands.setdefault(cn_var, set()).add(canon_tw)
            for tw_var in set([canon_tw, *entity_variants.get((cat, en_nm, "zh-TW"), [])]):
                if len(tw_var) >= 2:
                    tw_to_cn_cands.setdefault(tw_var, set()).add(canon_cn)

    # Include mainland unique overrides (e.g. 法师之血 -> Mageblood -> 魔血)
    unique_tw = en_to_locale.get("zh-TW", {}).get("unique", {})
    for cn_u, en_u in MAINLAND_UNIQUE_NAMES.items():
        tw_u = unique_tw.get(en_u)
        if tw_u and len(cn_u) >= 2:
            cn_to_tw_cands.setdefault(cn_u, set()).add(tw_u)

    # Character-level Simplified <-> Traditional fallback derived from SQLite zh-TW/zh-TW-s.
    for (cat, en_nm, loc), tw_list in entity_variants.items():
        if loc != "zh-TW":
            continue
        tws_list = entity_variants.get((cat, en_nm, "zh-TW-s"), [])
        for tw_str, s_str in zip(tw_list, tws_list, strict=False):
            if len(tw_str) == len(s_str):
                for c_s, c_t in zip(s_str, tw_str, strict=False):
                    if c_s != c_t:
                        s2t_chars.setdefault(c_s, set()).add(c_t)
                        t2s_chars.setdefault(c_t, set()).add(c_s)

    zh_cn_to_zh_tw = {
        src: next(iter(dsts)) for src, dsts in cn_to_tw_cands.items() if len(dsts) == 1
    }
    zh_tw_to_zh_cn = {
        src: next(iter(dsts)) for src, dsts in tw_to_cn_cands.items() if len(dsts) == 1
    }
    s2t_char_table = str.maketrans(
        {c_s: next(iter(c_ts)) for c_s, c_ts in s2t_chars.items() if len(c_ts) == 1}
    )
    t2s_char_table = str.maketrans(
        {c_t: next(iter(c_ss)) for c_t, c_ss in t2s_chars.items() if len(c_ss) == 1}
    )

    return LocaleCatalog(
        build_names=build_names,
        canonical_zh_to_en=canonical_zh_to_en,
        en_to_locale=en_to_locale,
        en_to_locale_flat=en_to_locale_flat,
        zh_to_en_by_category=zh_to_en_by_category,
        en_by_category_lower=en_by_category_lower,
        all_en_lower=all_en_lower,
        item_modifier_templates=item_modifier_templates,
        passive_zh_to_en=passive_zh_to_en,
        uniques_by_name=uniques_by_name,
        uniques_by_slug=uniques_by_slug,
        zh_to_unique=zh_to_unique,
        zh_to_base=zh_to_base,
        zh_to_augment=zh_to_augment,
        dds_to_bases=dds_to_bases,
        dds_to_augment=dds_to_augment,
        all_bases=all_bases,
        augment_names=augment_names,
        active_gems_by_en=active_gems_by_en,
        support_gems_by_en=support_gems_by_en,
        gem_kind_by_en=gem_kind_by_en,
        gem_zh_to_en=gem_zh_to_en,
        spectres=spectres,
        quests=quests,
        zh_cn_to_zh_tw=zh_cn_to_zh_tw,
        zh_tw_to_zh_cn=zh_tw_to_zh_cn,
        s2t_char_table=s2t_char_table,
        t2s_char_table=t2s_char_table,
    )


@cache
def get_locale_catalog() -> LocaleCatalog:
    """Return the process-wide cached `LocaleCatalog` for the bundled SQLite database."""
    return load_locale_catalog()


def build_names_zh() -> dict[str, dict[str, str]]:
    """Return `category -> {en_name: zh_name}` from the cached `LocaleCatalog`."""
    return get_locale_catalog().build_names


def canonical_chinese_names() -> dict[str, str]:
    """Return unambiguous `zh_name -> en_name` mappings from the cached `LocaleCatalog`."""
    return get_locale_catalog().canonical_zh_to_en
