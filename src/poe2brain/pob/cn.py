# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Backward-compatible facade for CN character import (`wegame`, `poe2db_export`)
and CN->EN item normalization.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from poe2brain.i18n.catalog import decode_icon_asset_path as _decode_icon_asset_path
from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.i18n.modifiers import (
    canonical_item_modifier,
    contains_cjk,
    normalize_zh_item_clipboard,
)
from poe2brain.i18n.slang import (
    JEWEL_BASE_ZH_TO_EN as _JEWEL_BASE_ZH_TO_EN,
)
from poe2brain.i18n.slang import (
    MAINLAND_UNIQUE_NAMES as _MAINLAND_UNIQUE_NAMES,
)
from poe2brain.i18n.slang import (
    UNIQUE_ICON_LEAF_MAP as _UNIQUE_ICON_LEAF_MAP,
)
from poe2brain.i18n.slang import (
    ZH_TO_EN_ALIASES as _ZH_TO_EN_ALIASES,
)
from poe2brain.pob.poe2db_export import (
    _reconcile_equipment,
    cn_export_name,
    cn_export_url,
    normalize_export_item_modifiers,
    read_cn_export_code,
    unverified_item_resistances,
)
from poe2brain.pob.wegame import (
    JEWEL_SLOTS_0_5,
    WEGAME_POE2_API_BASE,
    fetch_wegame_bundle,
    wegame_bundle_to_pob2_code,
    wegame_bundle_to_pob2_xml,
    wegame_share_code,
)

_ZH_PROP_KEY_MAP: dict[str, str] = {
    "物理伤害": "Physical Damage",
    "物理傷害": "Physical Damage",
    "元素伤害": "Elemental Damage",
    "元素傷害": "Elemental Damage",
    "火焰伤害": "Fire Damage",
    "火焰傷害": "Fire Damage",
    "冰霜伤害": "Cold Damage",
    "冰冷伤害": "Cold Damage",
    "冰霜傷害": "Cold Damage",
    "闪电伤害": "Lightning Damage",
    "閃電傷害": "Lightning Damage",
    "混沌伤害": "Chaos Damage",
    "混沌傷害": "Chaos Damage",
    "暴击几率": "Critical Hit Chance",
    "攻击暴击率": "Critical Hit Chance",
    "暴擊率": "Critical Hit Chance",
    "暴擊幾率": "Critical Hit Chance",
    "每秒攻击次数": "Attacks per Second",
    "每秒攻擊次數": "Attacks per Second",
    "装填时间": "Reload Time",
    "裝填時間": "Reload Time",
    "格挡几率": "Block chance",
    "格擋幾率": "Block chance",
    "格擋率": "Block chance",
    "武器范围": "Weapon Range",
    "武器範圍": "Weapon Range",
    "符文": "Rune",
    "护盾": "Energy Shield",
    "護盾": "Energy Shield",
    "结界": "Ward",
    "結界": "Ward",
}

_POB_STRUCTURAL_PREFIXES: tuple[str, ...] = (
    "item class:",
    "rarity:",
    "quality:",
    "quality (",
    "catalyst:",
    "catalystquality:",
    "item level:",
    "levelreq:",
    "requires:",
    "requirements:",
    "sockets:",
    "rune:",
    "implicits:",
    "unique id:",
    "variant:",
    "selected variant:",
    "armour:",
    "evasion:",
    "evasion rating:",
    "energy shield:",
    "ward:",
    "spirit:",
    "physical damage:",
    "elemental damage:",
    "fire damage:",
    "cold damage:",
    "lightning damage:",
    "chaos damage:",
    "critical hit chance:",
    "attacks per second:",
    "reload time:",
    "block chance:",
    "weapon range:",
    "corrupted",
    "mirrored",
    "unidentified",
    "--------",
)

_LOCAL_MOD_PREFIX_RE = re.compile(
    r"^(?:使)?(?:该装备的|此装备的|该物品的|該裝備的|此物品的|本地)\s*"
)
_LEADING_TAGS_RE = re.compile(r"^((?:\{[^}\n]+\})+)")
_TRAILING_TAG_RE = re.compile(
    r"\s*(\((?:implicit|enchant|rune|fractured|desecrated|crafted)\))\s*$",
    re.IGNORECASE,
)
_LEADING_NUM_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?%?)\s+(.+)$")
_BASE_DMG_WORD_RE = re.compile(r"基础(物理|火焰|冰霜|冰冷|闪电|混沌)伤害")

_ZH_DMG_EN: dict[str, str] = {
    "物理": "Physical",
    "火焰": "Fire",
    "冰霜": "Cold",
    "冰冷": "Cold",
    "闪电": "Lightning",
    "混沌": "Chaos",
}
_ZH_ATTR_EN: dict[str, str] = {
    "力量": "Strength",
    "敏捷": "Dexterity",
    "智慧": "Intelligence",
    "智力": "Intelligence",
}

_FALLBACK_CN_MOD_PATTERNS: tuple[tuple[re.Pattern[str], Any], ...] = (
    (
        re.compile(r"^对攻击附加\s*(\d+)\s*[-~到至]\s*(\d+)\s*(?:基础)?(物理|火焰|冰霜|冰冷|闪电|混沌)伤害$"),
        lambda m: f"Adds {m[1]} to {m[2]} {_ZH_DMG_EN[m[3]]} Damage to Attacks",
    ),
    (
        re.compile(r"^附加\s*(\d+)\s*[-~到至]\s*(\d+)\s*(?:基础)?(物理|火焰|冰霜|冰冷|闪电|混沌)伤害$"),
        lambda m: f"Adds {m[1]} to {m[2]} {_ZH_DMG_EN[m[3]]} Damage",
    ),
    (
        re.compile(r"^\+?(\d+)%\s*所有元素抗性$"),
        lambda m: f"+{m[1]}% to all Elemental Resistances",
    ),
    (
        re.compile(r"^\+?(\d+)%\s*(火焰|冰霜|冰冷|闪电|混沌)抗性$"),
        lambda m: f"+{m[1]}% to {_ZH_DMG_EN[m[2]]} Resistance",
    ),
    (
        re.compile(r"^\+?(\d+)\s*(?:点)?(?:最大生命|生命上限)$"),
        lambda m: f"+{m[1]} to maximum Life",
    ),
    (
        re.compile(r"^\+?(\d+)\s*(?:点)?(?:最大魔力|魔力上限)$"),
        lambda m: f"+{m[1]} to maximum Mana",
    ),
    (
        re.compile(r"^\+?(\d+)\s*(?:点)?(?:最大能量护盾|能量护盾上限)$"),
        lambda m: f"+{m[1]} to maximum Energy Shield",
    ),
    (
        re.compile(r"^\+?(\d+)\s*(?:点)?(?:精魂|精魄)$"),
        lambda m: f"+{m[1]} to Spirit",
    ),
    (
        re.compile(r"^\+?(\d+)\s*(?:点)?(力量|敏捷|智慧|智力)$"),
        lambda m: f"+{m[1]} to {_ZH_ATTR_EN[m[2]]}",
    ),
    (
        re.compile(r"^\+?(\d+)\s*(?:点)?全属性$"),
        lambda m: f"+{m[1]} to all Attributes",
    ),
)


@lru_cache(maxsize=1)
def _zh_base_lookup_tables() -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """Build cached exact, simplified/no-者 fallback, and unique ZH->EN lookup maps."""
    catalog = get_locale_catalog()
    exact_base: dict[str, str] = {}
    for zh_k, en_v in _JEWEL_BASE_ZH_TO_EN.items():
        exact_base[zh_k] = en_v
    for zh_k, en_v in catalog.zh_to_base.items():
        exact_base[zh_k] = en_v
        simp = zh_k.translate(catalog.t2s_char_table)
        exact_base.setdefault(simp, en_v)

    no_zhe_buckets: dict[str, set[str]] = {}
    for zh_k, en_v in exact_base.items():
        if "者" in zh_k:
            no_zhe_buckets.setdefault(zh_k.replace("者", ""), set()).add(en_v)
    no_zhe_base: dict[str, str] = {
        k: next(iter(vals))
        for k, vals in no_zhe_buckets.items()
        if len(vals) == 1 and k not in exact_base
    }

    exact_unique: dict[str, str] = dict(_MAINLAND_UNIQUE_NAMES)
    for zh_k, en_v in catalog.zh_to_unique.items():
        exact_unique[zh_k] = en_v
        simp = zh_k.translate(catalog.t2s_char_table)
        exact_unique.setdefault(simp, en_v)

    return exact_base, no_zhe_base, exact_unique


def _resolve_zh_item_name(raw_name: str, *, is_unique: bool = False) -> str | None:
    """Resolve a Chinese PoE2 base type or unique name to its canonical English PoB2 name."""
    s = raw_name.strip()
    if not s or not contains_cjk(s):
        return None
    catalog = get_locale_catalog()
    exact_base, no_zhe_base, exact_unique = _zh_base_lookup_tables()

    cleaned = re.sub(r"^(?:精良的|普通的|优质的)\s*", "", s)
    candidates = [cleaned, cleaned.translate(catalog.t2s_char_table)]

    if is_unique:
        for cand in candidates:
            if cand in exact_unique:
                return exact_unique[cand]
            if cand in _ZH_TO_EN_ALIASES:
                return _ZH_TO_EN_ALIASES[cand]

    for cand in candidates:
        if cand in exact_base:
            return exact_base[cand]
        if cand in no_zhe_base:
            return no_zhe_base[cand]
        if cand in _ZH_TO_EN_ALIASES:
            return _ZH_TO_EN_ALIASES[cand]
        if cand in exact_unique:
            return exact_unique[cand]

    # Magic item substring match (e.g. "<prefix>的狂热之弓" or "狂热之弓之<suffix>")
    simp = candidates[1]
    best_match: tuple[int, str] | None = None
    for table in (exact_base, no_zhe_base):
        for zh_k, en_v in table.items():
            if len(zh_k) >= 2 and zh_k in simp:
                if best_match is None or len(zh_k) > best_match[0]:
                    best_match = (len(zh_k), en_v)
    return best_match[1] if best_match is not None else None


def _translate_zh_mod_line(line: str) -> str:
    """Translate a single Chinese PoE2 item modifier line into canonical English PoB2 wording."""
    if not line or not contains_cjk(line):
        return line

    lead_m = _LEADING_TAGS_RE.match(line)
    lead_tags = lead_m.group(1) if lead_m else ""
    rest = line[len(lead_tags) :].strip()

    trail_m = _TRAILING_TAG_RE.search(rest)
    trail_tag = f" {trail_m.group(1)}" if trail_m else ""
    body = rest[: trail_m.start()].strip() if trail_m else rest

    def _finish(en_text: str) -> str:
        return f"{lead_tags}{en_text}{trail_tag}"

    catalog = get_locale_catalog()
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(cand: str) -> None:
        c = " ".join(cand.split())
        if c and c not in seen:
            seen.add(c)
            candidates.append(c)

    _add(body)
    simp = body.translate(catalog.t2s_char_table)
    _add(simp)
    stripped_local = _LOCAL_MOD_PREFIX_RE.sub("", simp).strip()
    _add(stripped_local)
    norm_dmg = _BASE_DMG_WORD_RE.sub(r"\1伤害", stripped_local)
    norm_dmg = re.sub(r"(?<=\d)\s*[到至~]\s*(?=\d)", " - ", norm_dmg)
    _add(norm_dmg)

    for base_cand in list(candidates):
        m_num = _LEADING_NUM_RE.match(base_cand)
        if m_num:
            _add(f"{m_num.group(2)} {m_num.group(1)}")
        if "增加" in base_cand:
            _add(base_cand.replace("增加", "提高"))
        if "减少" in base_cand:
            _add(base_cand.replace("减少", "降低"))

    for cand in candidates:
        translated = canonical_item_modifier(cand)
        if not contains_cjk(translated):
            return _finish(translated)

    for cand in candidates:
        for pat, builder in _FALLBACK_CN_MOD_PATTERNS:
            m_pat = pat.match(cand)
            if m_pat:
                return _finish(str(builder(m_pat)))

    return line


def normalize_item_text_for_pob2(item_text: str) -> str:
    """Translate Chinese PoE2 clipboard or PoB2 item text to English PoB2 item text.

    English item text (containing no CJK characters) is returned unchanged.
    """
    if not item_text or not contains_cjk(item_text):
        return item_text

    from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

    catalog = get_locale_catalog()
    pre = normalize_zh_item_clipboard(item_text.strip().replace("\r\n", "\n"))
    raw_lines = pre.splitlines()

    is_clipboard = any(ln.strip() == "--------" for ln in raw_lines) or any(
        ln.strip().lower().startswith("item class:") for ln in raw_lines[:3]
    )

    # Pass 1: translate remaining CN property headers & locate rarity / nameplate block.
    prop_lines: list[str] = []
    rarity = "RARE"
    rarity_idx: int | None = None
    for idx, ln in enumerate(raw_lines):
        s = ln.strip()
        if s.lower().startswith("rarity:"):
            rarity = s.split(":", 1)[1].strip().upper()
            rarity_idx = idx
            prop_lines.append(ln)
            continue
        if ":" in s or "：" in s:
            raw_k, raw_v = s.replace("：", ":", 1).split(":", 1)
            compact_k = re.sub(r"\s+", "", raw_k)
            val = (
                raw_v.strip()
                .replace("(已強化)", "(augmented)")
                .replace("(已强化)", "(augmented)")
            )
            if compact_k in _ZH_PROP_KEY_MAP:
                en_key = _ZH_PROP_KEY_MAP[compact_k]
                if en_key == "Rune" and contains_cjk(val):
                    val = catalog.zh_to_augment.get(
                        val, catalog.zh_to_augment.get(val.translate(catalog.t2s_char_table), val)
                    )
                prop_lines.append(f"{en_key}: {val}")
                continue
        prop_lines.append(ln)

    # Identify nameplate lines immediately following `Rarity:` before any separator/property.
    nameplate_indices: list[int] = []
    if rarity_idx is not None:
        for idx in range(rarity_idx + 1, len(prop_lines)):
            s = prop_lines[idx].strip()
            if not s:
                continue
            low = s.lower()
            if any(low.startswith(pref) for pref in _POB_STRUCTURAL_PREFIXES):
                break
            nameplate_indices.append(idx)
            if len(nameplate_indices) >= 2:
                break

    if nameplate_indices:
        if rarity == "UNIQUE" and len(nameplate_indices) >= 2:
            en_u = _resolve_zh_item_name(prop_lines[nameplate_indices[0]], is_unique=True)
            if en_u:
                prop_lines[nameplate_indices[0]] = en_u
            en_b = _resolve_zh_item_name(prop_lines[nameplate_indices[1]], is_unique=False)
            if en_b:
                prop_lines[nameplate_indices[1]] = en_b
        elif rarity == "RARE" and len(nameplate_indices) >= 2:
            en_b = _resolve_zh_item_name(prop_lines[nameplate_indices[1]], is_unique=False)
            if en_b:
                prop_lines[nameplate_indices[1]] = en_b
        else:
            en_b = _resolve_zh_item_name(
                prop_lines[nameplate_indices[-1]], is_unique=(rarity == "UNIQUE")
            )
            if en_b:
                prop_lines[nameplate_indices[-1]] = en_b

    # Pass 2: translate modifier lines (skipping nameplate & header/property lines).
    nameplate_set = set(nameplate_indices)
    out_lines: list[str] = []
    for idx, ln in enumerate(prop_lines):
        s = ln.strip()
        low = s.lower()
        if (
            idx in nameplate_set
            or not s
            or not contains_cjk(s)
            or any(low.startswith(pref) for pref in _POB_STRUCTURAL_PREFIXES)
        ):
            out_lines.append(ln)
            continue
        out_lines.append(_translate_zh_mod_line(ln))

    translated = "\n".join(out_lines)
    if is_clipboard:
        parsed = parse_clipboard_item(translated)
        return parsed_item_to_pob2_text(parsed)
    return translated


__all__ = [
    "JEWEL_SLOTS_0_5",
    "WEGAME_POE2_API_BASE",
    "_JEWEL_BASE_ZH_TO_EN",
    "_MAINLAND_UNIQUE_NAMES",
    "_UNIQUE_ICON_LEAF_MAP",
    "_decode_icon_asset_path",
    "_reconcile_equipment",
    "cn_export_name",
    "cn_export_url",
    "fetch_wegame_bundle",
    "normalize_export_item_modifiers",
    "normalize_item_text_for_pob2",
    "read_cn_export_code",
    "unverified_item_resistances",
    "wegame_bundle_to_pob2_code",
    "wegame_bundle_to_pob2_xml",
    "wegame_share_code",
]
