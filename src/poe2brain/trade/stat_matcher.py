# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from poe2brain.models.builds import SlotStatWeights
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import (
    extract_unrevealed_desecrated_sides,
    resolve_slot_or_category,
    resolve_trade_category,
)

PLACEHOLDER_MAP: tuple[tuple[tuple[int, ...], ...], ...] = (
    ((),),
    ((0,), ()),
    ((0, 1), (0,), (1,), ()),
    ((0, 1, 2), (1, 2), (0, 2), (0, 1), (2,), (1,), (0,), ()),
    (
        (0, 1, 2, 3),
        (1, 2, 3),
        (0, 2, 3),
        (0, 1, 3),
        (0, 1, 2),
        (2, 3),
        (1, 3),
        (1, 2),
        (0, 3),
        (0, 2),
        (0, 1),
        (3,),
        (2,),
        (1,),
        (0,),
        (),
    ),
)

NUMBER_TOKEN_RE = re.compile(r"(?<!\d|\))(?P<val>[+-]?\d+(?:\.\d+)?)")
WORD_TOKEN_RE = re.compile(r"[a-z0-9+]+")
STAT_ID_RE = re.compile(
    r"^(?:explicit|implicit|fractured|desecrated|rune|enchant|crafted|sanctum|skill|pseudo)\."
)
DISCRETE_EXACT_MIN_RE = re.compile(
    r"(?:\bLevel of all\b|\badditional Arrows?\b|\badditional Projectiles?\b"
    r"|\bCharm Slots?\b|\bSpirit per Socket\b|\badditional Modifiers?\b)",
    re.I,
)
TRAILING_PAREN_TAG_RE = re.compile(r"\s*\([^)]+\)\s*$")

_CASEFOLD_BUNDLE_CACHE: dict[
    int,
    tuple[
        dict[str, list[tuple[dict[str, Any], dict[str, Any]]]],
        dict[str, dict[str, list[str]]],
    ],
] = {}


def _get_casefold_indexes(
    bundle: EE2Bundle,
) -> tuple[
    dict[str, list[tuple[dict[str, Any], dict[str, Any]]]],
    dict[str, dict[str, list[str]]],
]:
    bid = id(bundle)
    cached = _CASEFOLD_BUNDLE_CACHE.get(bid)
    if cached is not None:
        return cached

    ee2_cf: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for m_str, pairs in bundle.stat_by_match_str.items():
        low = m_str.strip().lower()
        ee2_cf.setdefault(low, []).extend(pairs)
        stripped = TRAILING_PAREN_TAG_RE.sub("", m_str).strip().lower()
        if stripped and stripped != low:
            ee2_cf.setdefault(stripped, []).extend(pairs)

    for ref_str, st_obj in bundle.stat_by_ref.items():
        ref_low = ref_str.strip().lower()
        matchers = st_obj.get("matchers") or [{}]
        ee2_cf.setdefault(ref_low, []).append((st_obj, matchers[0] if matchers else {}))

    off_cf: dict[str, dict[str, list[str]]] = {}
    for dom, dom_map in bundle.official_stats_by_domain.items():
        d_cf: dict[str, list[str]] = {}
        for txt, ids in dom_map.items():
            low_t = txt.strip().lower()
            d_cf.setdefault(low_t, []).extend(i for i in ids if i not in d_cf.get(low_t, ()))
            stripped_t = TRAILING_PAREN_TAG_RE.sub("", txt).strip().lower()
            if stripped_t and stripped_t != low_t:
                d_cf.setdefault(stripped_t, []).extend(
                    i for i in ids if i not in d_cf.get(stripped_t, ())
                )
        off_cf[dom] = d_cf

    res = (ee2_cf, off_cf)
    _CASEFOLD_BUNDLE_CACHE[bid] = res
    return res


BUILTIN_IGNORED_SKILLS = frozenset(
    {
        "Grants Skill: Parry",
        "Grants Skill: Raise Shield",
        "Grants Skill: Spear Throw",
    }
)

NATURAL_QUERY_ALIASES: dict[str, list[tuple[str, str]]] = {
    "ms": [("explicit", "#% increased Movement Speed")],
    "move speed": [("explicit", "#% increased Movement Speed")],
    "movement speed": [("explicit", "#% increased Movement Speed")],
    "移速": [("explicit", "#% increased Movement Speed")],
    "移动速度": [("explicit", "#% increased Movement Speed")],
    "spirit": [
        ("explicit", "# to Spirit"),
        ("implicit", "# to Spirit"),
    ],
    "精魂": [
        ("explicit", "# to Spirit"),
        ("implicit", "# to Spirit"),
    ],
    "life": [
        ("explicit", "# to maximum Life"),
        ("pseudo", "+# total maximum Life"),
    ],
    "max life": [
        ("explicit", "# to maximum Life"),
        ("pseudo", "+# total maximum Life"),
    ],
    "maximum life": [
        ("explicit", "# to maximum Life"),
        ("pseudo", "+# total maximum Life"),
    ],
    "total life": [("pseudo", "+# total maximum Life")],
    "生命": [
        ("explicit", "# to maximum Life"),
        ("pseudo", "+# total maximum Life"),
    ],
    "最大生命": [("explicit", "# to maximum Life")],
    "mana": [
        ("explicit", "# to maximum Mana"),
        ("pseudo", "+# total maximum Mana"),
    ],
    "max mana": [
        ("explicit", "# to maximum Mana"),
        ("pseudo", "+# total maximum Mana"),
    ],
    "maximum mana": [("explicit", "# to maximum Mana")],
    "total mana": [("pseudo", "+# total maximum Mana")],
    "魔力": [("explicit", "# to maximum Mana")],
    "es": [("explicit", "# to maximum Energy Shield")],
    "energy shield": [("explicit", "# to maximum Energy Shield")],
    "能量护盾": [("explicit", "# to maximum Energy Shield")],
    "护盾": [("explicit", "# to maximum Energy Shield")],
    # Attributes
    "str": [("explicit", "# to Strength")],
    "strength": [("explicit", "# to Strength")],
    "total str": [("pseudo", "+# total to Strength")],
    "total strength": [("pseudo", "+# total to Strength")],
    "力量": [("explicit", "# to Strength")],
    "dex": [("explicit", "# to Dexterity")],
    "dexterity": [("explicit", "# to Dexterity")],
    "total dex": [("pseudo", "+# total to Dexterity")],
    "total dexterity": [("pseudo", "+# total to Dexterity")],
    "敏捷": [("explicit", "# to Dexterity")],
    "int": [("explicit", "# to Intelligence")],
    "intelligence": [("explicit", "# to Intelligence")],
    "total int": [("pseudo", "+# total to Intelligence")],
    "total intelligence": [("pseudo", "+# total to Intelligence")],
    "智慧": [("explicit", "# to Intelligence")],
    "all attr": [("explicit", "# to all Attributes")],
    "all attributes": [("explicit", "# to all Attributes")],
    "total all attributes": [("pseudo", "+# total to all Attributes")],
    "total attributes": [("pseudo", "+# total to Attributes")],
    "attributes": [("pseudo", "+# total to Attributes")],
    "全属性": [("explicit", "# to all Attributes")],
    # Resistances
    "chaos res": [
        ("pseudo", "+#% total to Chaos Resistance"),
        ("explicit", "+#% to Chaos Resistance"),
    ],
    "chaos resistance": [
        ("explicit", "+#% to Chaos Resistance"),
        ("pseudo", "+#% total to Chaos Resistance"),
    ],
    "total chaos res": [("pseudo", "+#% total to Chaos Resistance")],
    "混沌抗": [("explicit", "+#% to Chaos Resistance")],
    "混沌抗性": [("explicit", "+#% to Chaos Resistance")],
    "fire res": [("explicit", "+#% to Fire Resistance")],
    "fire resistance": [("explicit", "+#% to Fire Resistance")],
    "total fire res": [("pseudo", "+#% total to Fire Resistance")],
    "火抗": [("explicit", "+#% to Fire Resistance")],
    "火焰抗性": [("explicit", "+#% to Fire Resistance")],
    "cold res": [("explicit", "+#% to Cold Resistance")],
    "cold resistance": [("explicit", "+#% to Cold Resistance")],
    "total cold res": [("pseudo", "+#% total to Cold Resistance")],
    "冰抗": [("explicit", "+#% to Cold Resistance")],
    "冰霜抗性": [("explicit", "+#% to Cold Resistance")],
    "lightning res": [("explicit", "+#% to Lightning Resistance")],
    "lightning resistance": [("explicit", "+#% to Lightning Resistance")],
    "total lightning res": [("pseudo", "+#% total to Lightning Resistance")],
    "电抗": [("explicit", "+#% to Lightning Resistance")],
    "闪电抗性": [("explicit", "+#% to Lightning Resistance")],
    "ele res": [("pseudo", "+#% total Elemental Resistance")],
    "total ele res": [("pseudo", "+#% total Elemental Resistance")],
    "elemental resistance": [
        ("pseudo", "+#% total Elemental Resistance"),
        ("explicit", "+#% to all Elemental Resistances"),
    ],
    "total elemental resistance": [("pseudo", "+#% total Elemental Resistance")],
    "total resistance": [("pseudo", "+#% total Resistance")],
    "total res": [("pseudo", "+#% total Resistance")],
    "total resistances": [("pseudo", "# total Resistances")],
    "total elemental resistances": [("pseudo", "# total Elemental Resistances")],
    "all elemental resistances": [("explicit", "+#% to all Elemental Resistances")],
    "all res": [
        ("pseudo", "+#% total Elemental Resistance"),
        ("explicit", "+#% to all Elemental Resistances"),
    ],
    "全抗": [
        ("pseudo", "+#% total Elemental Resistance"),
        ("explicit", "+#% to all Elemental Resistances"),
    ],
    "元素抗": [("pseudo", "+#% total Elemental Resistance")],
    "元素抗性": [("pseudo", "+#% total Elemental Resistance")],
    # Utility / Offense / Caster
    "iir": [("explicit", "#% increased Rarity of Items found")],
    "magic find": [("explicit", "#% increased Rarity of Items found")],
    "rarity": [("explicit", "#% increased Rarity of Items found")],
    "rarity of items found": [("explicit", "#% increased Rarity of Items found")],
    "物品稀有度": [("explicit", "#% increased Rarity of Items found")],
    "稀有度": [("explicit", "#% increased Rarity of Items found")],
    "attack speed": [("explicit", "#% increased Attack Speed")],
    "ias": [("explicit", "#% increased Attack Speed")],
    "攻速": [("explicit", "#% increased Attack Speed")],
    "攻击速度": [("explicit", "#% increased Attack Speed")],
    "cast speed": [("explicit", "#% increased Cast Speed")],
    "施法速度": [("explicit", "#% increased Cast Speed")],
    "spell damage": [("explicit", "#% increased Spell Damage")],
    "法术伤害": [("explicit", "#% increased Spell Damage")],
    "法伤": [("explicit", "#% increased Spell Damage")],
    "wed": [("explicit", "#% increased Elemental Damage with Attacks")],
    "ele damage with attacks": [("explicit", "#% increased Elemental Damage with Attacks")],
    "elemental damage with attacks": [("explicit", "#% increased Elemental Damage with Attacks")],
    "攻击元素伤害": [("explicit", "#% increased Elemental Damage with Attacks")],
    "spell crit": [("explicit", "#% increased Critical Hit Chance for Spells")],
    "法术暴击": [("explicit", "#% increased Critical Hit Chance for Spells")],
    "crit chance": [
        ("explicit", "#% increased Critical Hit Chance"),
        ("explicit", "#% to Critical Hit Chance"),
    ],
    "crit": [
        ("explicit", "#% increased Critical Hit Chance"),
        ("explicit", "#% to Critical Hit Chance"),
    ],
    "暴击率": [("explicit", "#% increased Critical Hit Chance")],
    "crit bonus": [
        ("explicit", "#% increased Critical Damage Bonus"),
        ("explicit", "#% to Critical Damage Bonus"),
    ],
    "crit multi": [
        ("explicit", "#% increased Critical Damage Bonus"),
        ("explicit", "#% to Critical Damage Bonus"),
    ],
    "暴伤": [("explicit", "#% increased Critical Damage Bonus")],
    "爆伤": [("explicit", "#% increased Critical Damage Bonus")],
    "暴击伤害": [("explicit", "#% increased Critical Damage Bonus")],
    "accuracy": [("explicit", "# to Accuracy Rating")],
    "命中": [("explicit", "# to Accuracy Rating")],
    "mana regen": [("explicit", "#% increased Mana Regeneration Rate")],
    "魔力回复": [("explicit", "#% increased Mana Regeneration Rate")],
    "life regen": [("explicit", "Regenerate #% of maximum Life per second")],
    "生命回复": [("explicit", "Regenerate #% of maximum Life per second")],
    "life on kill": [("explicit", "Gain # Life per enemy killed")],
    "mana on kill": [("explicit", "Gain # Mana per enemy killed")],
    "life leech": [("explicit", "Leeches #% of Physical Damage as Life")],
    "mana leech": [("explicit", "Leeches #% of Physical Damage as Mana")],
    # Skill levels
    "spell skills": [("explicit", "# to Level of all Spell Skills")],
    "level of all spell skills": [("explicit", "# to Level of all Spell Skills")],
    "法术技能等级": [("explicit", "# to Level of all Spell Skills")],
    "法术等级": [("explicit", "# to Level of all Spell Skills")],
    "lightning spell skills": [("explicit", "# to Level of all Lightning Spell Skills")],
    "fire spell skills": [("explicit", "# to Level of all Fire Spell Skills")],
    "cold spell skills": [("explicit", "# to Level of all Cold Spell Skills")],
    "chaos spell skills": [("explicit", "# to Level of all Chaos Spell Skills")],
    "physical spell skills": [("explicit", "# to Level of all Physical Spell Skills")],
    "minion skills": [("explicit", "# to Level of all Minion Skills")],
    "召唤等级": [("explicit", "# to Level of all Minion Skills")],
    "projectile skills": [("explicit", "# to Level of all Projectile Skills")],
    "投射物等级": [("explicit", "# to Level of all Projectile Skills")],
    "melee skills": [("explicit", "# to Level of all Melee Skills")],
    "近战等级": [("explicit", "# to Level of all Melee Skills")],
    "attack skills": [("explicit", "# to Level of all Attack Skills")],
    "攻击等级": [("explicit", "# to Level of all Attack Skills")],
    "all skills": [("explicit", "# to Level of all Skills")],
    "全技能等级": [("explicit", "# to Level of all Skills")],
    # Crafting & Endgame meta pseudo stats
    "empty prefix": [("pseudo", "# Empty Prefix Modifiers")],
    "empty suffix": [("pseudo", "# Empty Suffix Modifiers")],
    "open prefix": [("pseudo", "# Empty Prefix Modifiers")],
    "open suffix": [("pseudo", "# Empty Suffix Modifiers")],
    "empty mod": [("pseudo", "# Empty Modifiers")],
    "open mod": [("pseudo", "# Empty Modifiers")],
    "空前": [("pseudo", "# Empty Prefix Modifiers")],
    "空前缀": [("pseudo", "# Empty Prefix Modifiers")],
    "空后": [("pseudo", "# Empty Suffix Modifiers")],
    "空后缀": [("pseudo", "# Empty Suffix Modifiers")],
    "fractured mod": [("pseudo", "# Fractured Modifiers")],
    "fractured mods": [("pseudo", "# Fractured Modifiers")],
    "desecrated prefix": [("pseudo", "# Desecrated Prefix Modifiers")],
    "desecrated suffix": [("pseudo", "# Desecrated Suffix Modifiers")],
    "desecrated mod": [("pseudo", "# Desecrated Modifiers")],
    "unrevealed prefix": [("pseudo", "# Unrevealed Prefix Modifiers")],
    "unrevealed suffix": [("pseudo", "# Unrevealed Suffix Modifiers")],
    "uses remaining": [("pseudo", "# uses remaining (Tablets)")],
    "剩余次数": [("pseudo", "# uses remaining (Tablets)")],
}

_FLAT_DAMAGE_ALIASES: dict[str, str] = {
    "flat phys": "phys",
    "flat physical": "phys",
    "flat physical damage": "phys",
    "added phys": "phys",
    "added physical": "phys",
    "added physical damage": "phys",
    "phys damage to attacks": "phys_attack",
    "physical damage to attacks": "phys_attack",
    "flat phys to attacks": "phys_attack",
    "flat physical to attacks": "phys_attack",
    "flat physical damage to attacks": "phys_attack",
    "物理点伤": "phys",
    "物点伤": "phys",
    "flat fire": "fire",
    "flat fire damage": "fire",
    "added fire": "fire",
    "added fire damage": "fire",
    "fire damage to attacks": "fire_attack",
    "flat fire to attacks": "fire_attack",
    "flat fire damage to attacks": "fire_attack",
    "火点伤": "fire",
    "火焰点伤": "fire",
    "flat cold": "cold",
    "flat cold damage": "cold",
    "added cold": "cold",
    "added cold damage": "cold",
    "cold damage to attacks": "cold_attack",
    "flat cold to attacks": "cold_attack",
    "flat cold damage to attacks": "cold_attack",
    "冰点伤": "cold",
    "冰霜点伤": "cold",
    "flat lightning": "lightning",
    "flat light": "lightning",
    "flat lightning damage": "lightning",
    "added lightning": "lightning",
    "added lightning damage": "lightning",
    "lightning damage to attacks": "lightning_attack",
    "flat lightning to attacks": "lightning_attack",
    "flat lightning damage to attacks": "lightning_attack",
    "电点伤": "lightning",
    "闪电点伤": "lightning",
    "flat chaos": "chaos",
    "flat chaos damage": "chaos",
    "added chaos": "chaos",
    "added chaos damage": "chaos",
    "chaos damage to attacks": "chaos_attack",
    "flat chaos to attacks": "chaos_attack",
    "flat chaos damage to attacks": "chaos_attack",
    "混沌点伤": "chaos",
}

_FLAT_DAMAGE_REFS: dict[str, tuple[str, str]] = {
    # elem -> (attack_ref, local_weapon_ref)
    "phys": ("Adds # to # Physical Damage to Attacks", "Adds # to # Physical Damage"),
    "fire": ("Adds # to # Fire damage to Attacks", "Adds # to # Fire Damage"),
    "cold": ("Adds # to # Cold damage to Attacks", "Adds # to # Cold Damage"),
    "lightning": ("Adds # to # Lightning damage to Attacks", "Adds # to # Lightning Damage"),
    "chaos": ("Adds # to # Chaos Damage to Attacks", "Adds # to # Chaos damage"),
}

_DOMAIN_PREFIX_RE = re.compile(
    r"^(?P<dom>explicit|implicit|fractured|desecrated|rune|enchant|crafted|sanctum|skill|pseudo)\s*:\s*(?P<rest>.+)$",
    re.I,
)


@dataclass(slots=True)
class MatchedStat:
    ref: str
    domain: str
    trade_ids: list[str]
    value: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    option_value: int | str | None = None
    is_decimal: bool = False
    is_negated: bool = False
    trade_inverted: bool = False
    better: int = 1
    ambiguous_local_global: bool = False
    matched_template: str = ""
    discrete_exact: bool = False

    def to_trade_stat_group(
        self,
        *,
        min_override: float | None = None,
        max_override: float | None = None,
        fuzzy_pct: float = 0.0,
    ) -> dict[str, Any]:
        """Convert to a `trade2` filter or `count min:1` group when local/global collide."""
        f_min = min_override
        f_max = max_override
        eff_fuzzy = 0.0 if self.discrete_exact else fuzzy_pct
        if f_min is None and f_max is None and self.value is not None and self.option_value is None:
            raw_v = self.value
            if eff_fuzzy > 0:
                delta = abs(raw_v) * (eff_fuzzy / 100.0)
                lo = raw_v - delta
                hi = raw_v + delta
                f_min = round(lo, 2) if self.is_decimal else math.floor(lo)
                f_max = round(hi, 2) if self.is_decimal else math.ceil(hi)
            else:
                f_min = round(raw_v, 2) if self.is_decimal else math.floor(raw_v)

            if self.better == -1 and min_override is None:
                f_max = (
                    math.ceil(raw_v + (abs(raw_v) * eff_fuzzy / 100.0))
                    if not self.is_decimal
                    else round(raw_v, 2)
                )
                f_min = None
            elif self.better == 1 and max_override is None:
                f_max = None

        if self.trade_inverted:
            a = -f_min if f_min is not None else None
            b = -f_max if f_max is not None else None
            f_min, f_max = b, a

        def _make_single(tid: str) -> dict[str, Any]:
            full_id = tid
            if self.option_value is not None and "|" not in full_id:
                full_id = f"{full_id}|{self.option_value}"
            val_obj: dict[str, Any] = {}
            if f_min is not None:
                val_obj["min"] = f_min
            if f_max is not None:
                val_obj["max"] = f_max
            entry: dict[str, Any] = {"id": full_id}
            if val_obj:
                entry["value"] = val_obj
            return entry

        if len(self.trade_ids) == 1:
            return {"kind": "single", "filter": _make_single(self.trade_ids[0])}
        return {
            "kind": "group",
            "group": {
                "type": "count",
                "value": {"min": 1},
                "filters": [_make_single(tid) for tid in self.trade_ids],
            },
        }


def _avg_roll_values(values: list[float]) -> float:
    if len(values) in (2, 4):
        return sum(values) / len(values)
    return values[0]


def _generate_placeholder_candidates(stat_line: str):
    matches: list[tuple[str, float, bool]] = []
    sentinel = "\x00"

    def _sub(m: re.Match[str]) -> str:
        s = m.group("val")
        matches.append((s, float(s), "." in s))
        return sentinel

    templated = NUMBER_TOKEN_RE.sub(_sub, stat_line)
    if len(matches) < len(PLACEHOLDER_MAP):
        for keep_literal_idxs in PLACEHOLDER_MAP[len(matches)]:
            keep_set = set(keep_literal_idxs)
            slot_iter = iter(range(len(matches)))

            def _restore(_m: re.Match[str], ks=keep_set, it=slot_iter) -> str:
                idx = next(it)
                return matches[idx][0] if idx in ks else "#"

            cand_str = re.sub(sentinel, _restore, templated)
            active_vals = [
                (matches[i][1], matches[i][2]) for i in range(len(matches)) if i not in keep_set
            ]
            yield cand_str, active_vals
            if cand_str.startswith("+#"):
                yield cand_str[1:], active_vals
            if any(
                matches[i][0].startswith("+") and i not in keep_set for i in range(len(matches))
            ):
                slot_iter2 = iter(range(len(matches)))

                def _restore_plus(_m: re.Match[str], ks=keep_set, it2=slot_iter2) -> str:
                    idx = next(it2)
                    if idx in ks:
                        return matches[idx][0]
                    return "+#" if matches[idx][0].startswith("+") else "#"

                plus_str = re.sub(sentinel, _restore_plus, templated)
                if plus_str != cand_str:
                    yield plus_str, active_vals

    yield stat_line, []
    if stat_line.startswith("+#"):
        yield stat_line[1:], []


def _resolve_domain_ids(
    trade_ids_map: dict[str, list[str]], domain: str, collapse_to_explicit: bool
) -> tuple[str, list[str]]:
    if (
        collapse_to_explicit
        and domain in ("fractured", "desecrated", "crafted")
        and "explicit" in trade_ids_map
    ):
        return "explicit", list(trade_ids_map["explicit"])
    if domain in trade_ids_map and trade_ids_map[domain]:
        return domain, list(trade_ids_map[domain])
    if domain == "explicit" and "sanctum" in trade_ids_map:
        return "sanctum", list(trade_ids_map["sanctum"])
    for fallback_dom in (
        "explicit",
        "implicit",
        "rune",
        "enchant",
        "skill",
        "pseudo",
        "fractured",
        "desecrated",
        "crafted",
        "sanctum",
    ):
        if fallback_dom in trade_ids_map and trade_ids_map[fallback_dom]:
            return fallback_dom, list(trade_ids_map[fallback_dom])
    return domain, []


def match_mod_line(
    text: str,
    domain: str | ModDomain = ModDomain.EXPLICIT,
    *,
    bundle: EE2Bundle | None = None,
    collapse_to_explicit: bool = False,
) -> MatchedStat | None:
    """Map a single PoE2 item mod line to official `trade2` stat IDs."""
    if bundle is None:
        bundle = get_default_bundle()
    dom_str = domain.value if isinstance(domain, ModDomain) else domain
    if dom_str == "corrupted":
        dom_str = "enchant"

    clean = text.strip()
    for unscal in (" \u2014 Unscalable Value", " - Unscalable Value"):
        if clean.endswith(unscal):
            clean = clean[: -len(unscal)].rstrip()
    clean = re.sub(
        r"(?P<val>(?<!\d|\))[+-]?\d+(?:\.\d+)?)\([+-]?\d+(?:\.\d+)?(?:-[+-]?\d+(?:\.\d+)?)?\)",
        r"\g<val>",
        clean,
    )
    if clean in BUILTIN_IGNORED_SKILLS:
        return None

    ee2_cf, off_cf = _get_casefold_indexes(bundle)

    for cand_str, active_vals in _generate_placeholder_candidates(clean):
        ee2_hits = bundle.stat_by_match_str.get(cand_str) or ee2_cf.get(cand_str.lower())
        if ee2_hits:
            for stat_obj, matcher in ee2_hits:
                trade_meta = stat_obj.get("trade") or {}
                ids_by_dom = trade_meta.get("ids") or {}
                if not ids_by_dom:
                    continue
                if not collapse_to_explicit and dom_str in ids_by_dom and ids_by_dom[dom_str]:
                    chosen_dom, chosen_ids = dom_str, list(ids_by_dom[dom_str])
                else:
                    chosen_dom, chosen_ids = _resolve_domain_ids(
                        ids_by_dom, dom_str, collapse_to_explicit
                    )
                if not chosen_ids:
                    continue

                negate = bool(matcher.get("negate"))
                opt_val = (
                    matcher.get("value")
                    if trade_meta.get("option") or ("Allocates" in stat_obj["ref"])
                    else None
                )
                val: float | None = None
                is_dp = bool(stat_obj.get("dp")) or any(dec for _, dec in active_vals)

                if active_vals:
                    nums = [(-v if negate else v) for v, _ in active_vals]
                    val = _avg_roll_values(nums)
                elif matcher.get("value") is not None and opt_val is None:
                    val = float(matcher["value"])

                trade_inv = bool(trade_meta.get("inverted"))
                if negate:
                    trade_inv = not trade_inv

                final_ids = [
                    f"{tid}|{opt_val}" if (opt_val is not None and "|" not in tid) else tid
                    for tid in chosen_ids
                ]
                return MatchedStat(
                    ref=stat_obj["ref"],
                    domain=chosen_dom,
                    trade_ids=final_ids,
                    value=val,
                    option_value=opt_val,
                    is_decimal=is_dp,
                    is_negated=negate,
                    trade_inverted=trade_inv,
                    better=int(stat_obj.get("better", 1)),
                    ambiguous_local_global=len(final_ids) > 1,
                    matched_template=cand_str,
                    discrete_exact=bool(DISCRETE_EXACT_MIN_RE.search(stat_obj["ref"])),
                )

        # Secondary fallback in official GGG `/api/trade2/data/stats`
        search_doms = [dom_str] + [
            d
            for d in (
                "explicit",
                "rune",
                "implicit",
                "enchant",
                "skill",
                "desecrated",
                "fractured",
                "crafted",
                "sanctum",
                "pseudo",
            )
            if d != dom_str
        ]
        for sdom in search_doms:
            dom_dict = bundle.official_stats_by_domain.get(sdom)
            cf_dict = off_cf.get(sdom)
            off_ids = (dom_dict.get(cand_str) if dom_dict else None) or (
                cf_dict.get(cand_str.lower()) if cf_dict else None
            )
            if off_ids:
                val = _avg_roll_values([v for v, _ in active_vals]) if active_vals else None
                is_dp = any(dec for _, dec in active_vals)
                return MatchedStat(
                    ref=cand_str,
                    domain=sdom,
                    trade_ids=list(off_ids),
                    value=val,
                    is_decimal=is_dp,
                    ambiguous_local_global=len(off_ids) > 1,
                    matched_template=cand_str,
                    discrete_exact=bool(DISCRETE_EXACT_MIN_RE.search(cand_str)),
                )

    return None


@dataclass(slots=True)
class NaturalStatCandidate:
    query: str
    ref: str
    domain: str
    trade_ids: list[str]
    score: float
    equipment_filter_key: str | None = None
    ambiguous_local_global: bool = False
    option_value: int | str | None = None


def _tokenize_query(text: str) -> list[str]:
    cleaned = text.lower().replace("%", " ").replace("#", " ")
    cleaned = re.sub(r"\blevel of all\b", "level all", cleaned)
    stops = {
        "to",
        "of",
        "the",
        "a",
        "an",
        "in",
        "on",
        "with",
        "for",
        "your",
        "you",
        "have",
        "has",
        "is",
        "are",
        "increased",
    }
    raw_tokens = [t.lstrip("+") for t in WORD_TOKEN_RE.findall(cleaned)]
    out: list[str] = []
    for t in raw_tokens:
        if not t or t in stops or t.isdigit():
            continue
        if t in ("flat", "adds"):
            out.append("added")
        else:
            out.append(t)
    return out


def _lookup_ref_trade_ids(
    bundle: EE2Bundle,
    ref_str: str,
    *,
    preferred_domain: str,
    explicit_domain: bool = False,
) -> tuple[str, list[str]]:
    """Look up official trade IDs for a canonical stat ref across EE2 and official stats."""
    st_obj = bundle.stat_by_ref.get(ref_str)
    ids_map = (st_obj.get("trade") or {}).get("ids") or {} if st_obj else {}

    def _get_for_dom(dom: str) -> list[str]:
        tids = list(ids_map.get(dom) or [])
        if tids:
            return tids
        off_dom = bundle.official_stats_by_domain.get(dom) or {}
        if ref_str in off_dom:
            return list(off_dom[ref_str])
        _, off_cf = _get_casefold_indexes(bundle)
        return list((off_cf.get(dom) or {}).get(ref_str.lower()) or [])

    if explicit_domain:
        exact = _get_for_dom(preferred_domain)
        if exact:
            return preferred_domain, exact

    for dom_try in (preferred_domain, "explicit", "pseudo", "implicit", "enchant", "rune"):
        tids = _get_for_dom(dom_try)
        if tids:
            return dom_try, tids
    return preferred_domain, []


def resolve_natural_stat(
    query: str,
    *,
    domain: str = "explicit",
    category: str | None = None,
    limit: int = 5,
    bundle: EE2Bundle | None = None,
) -> list[NaturalStatCandidate]:
    """
    Resolve natural-language stat queries (e.g. 'movement speed', 'spirit',
    'flat fire', 'fractured:life', 'anoint Void', '+level of all lightning spell skills')
    to ranked official `trade2` stat IDs.
    """
    if bundle is None:
        bundle = get_default_bundle()

    q_clean = query.strip()
    if STAT_ID_RE.match(q_clean):
        base_id, _, opt_part = q_clean.partition("|")
        dom = base_id.split(".", 1)[0]
        opt_val: int | str | None = None
        if opt_part:
            opt_val = int(opt_part) if opt_part.isdigit() else opt_part
        return [
            NaturalStatCandidate(
                query=query,
                ref=q_clean,
                domain=dom,
                trade_ids=[q_clean],
                score=120.0,
                option_value=opt_val,
            )
        ]

    explicit_domain_req = False
    dom_match = _DOMAIN_PREFIX_RE.match(q_clean)
    if dom_match:
        domain = dom_match.group("dom").lower()
        q_clean = dom_match.group("rest").strip()
        explicit_domain_req = True

    q_norm = re.sub(r"\s+", " ", q_clean.lower()).lstrip("+")
    q_norm_noval = re.sub(r"^\d+(?:\.\d+)?%?\+?\s+", "", q_norm)
    if q_norm.startswith("anoint "):
        q_norm = "allocates " + q_norm[len("anoint ") :].strip()
        q_clean = "Allocates " + q_clean[len("anoint ") :].strip()
        if not explicit_domain_req:
            domain = "explicit" if resolve_slot_or_category(category) == "jewel" else "enchant"
            explicit_domain_req = True
    elif q_norm.startswith("涂油"):
        rest_anoint = q_clean[2:].strip()
        if rest_anoint:
            q_norm = "allocates " + rest_anoint.lower()
            q_clean = "Allocates " + rest_anoint
            if not explicit_domain_req:
                domain = "explicit" if resolve_slot_or_category(category) == "jewel" else "enchant"
                explicit_domain_req = True
    elif q_norm.startswith("allocates ") and not explicit_domain_req:
        domain = "explicit" if resolve_slot_or_category(category) == "jewel" else "enchant"
        explicit_domain_req = True

    results: list[NaturalStatCandidate] = []
    seen_key: set[tuple[str, tuple[str, ...]]] = set()

    trade_cat = resolve_slot_or_category(category)
    is_weapon_cat = bool(trade_cat and trade_cat.startswith("weapon"))

    equipment_props = {
        "total energy shield": "es",
        "total es": "es",
        "total armour": "ar",
        "total armor": "ar",
        "total ar": "ar",
        "total evasion": "ev",
        "total ev": "ev",
        "total evasion rating": "ev",
        "physical dps": "pdps",
        "pdps": "pdps",
        "elemental dps": "edps",
        "edps": "edps",
        "total dps": "dps",
        "dps": "dps",
        "attacks per second": "aps",
        "aps": "aps",
        "block": "block",
        "block chance": "block",
        "runic ward": "ward",
        "ward": "ward",
        "reload time": "reload_time",
    }
    prop = (
        "spirit"
        if (
            q_norm in ("spirit", "精魂")
            and trade_cat == "weapon.sceptre"
            and not explicit_domain_req
        )
        else (equipment_props.get(q_norm) if not explicit_domain_req else None)
    )
    if prop:
        return [
            NaturalStatCandidate(
                query=query,
                ref=q_clean,
                domain="property",
                trade_ids=[f"equipment_filters.filters.{prop}"],
                score=110.0,
                equipment_filter_key=prop,
            )
        ]

    # Slot-aware flat damage resolution (weapon local vs non-weapon "to Attacks")
    flat_spec = _FLAT_DAMAGE_ALIASES.get(q_norm) or _FLAT_DAMAGE_ALIASES.get(q_norm_noval)
    if flat_spec:
        force_attack = flat_spec.endswith("_attack")
        elem_key = flat_spec.removesuffix("_attack")
        attack_ref, weapon_ref = _FLAT_DAMAGE_REFS[elem_key]
        ordered_refs = (
            [weapon_ref, attack_ref]
            if (is_weapon_cat and not force_attack)
            else [attack_ref, weapon_ref]
        )
        for idx_f, ref_str in enumerate(ordered_refs):
            use_dom, tids = _lookup_ref_trade_ids(
                bundle,
                ref_str,
                preferred_domain=domain,
                explicit_domain=explicit_domain_req,
            )
            if tids:
                k = (use_dom, tuple(tids))
                if k not in seen_key:
                    seen_key.add(k)
                    results.append(
                        NaturalStatCandidate(
                            query=query,
                            ref=ref_str,
                            domain=use_dom,
                            trade_ids=tids,
                            score=round(109.5 - idx_f * 1.5, 2),
                            ambiguous_local_global=len(tids) > 1,
                        )
                    )

    if q_norm in ("spirit", "精魂") and trade_cat is not None and not explicit_domain_req:
        sp_obj = bundle.stat_by_ref.get("# to Spirit")
        sp_ids_map = (sp_obj.get("trade") or {}).get("ids") or {} if sp_obj else {}
        combined_sp_ids: list[str] = []
        for dom_k in ("explicit", "implicit", "fractured", "desecrated"):
            for tid in sp_ids_map.get(dom_k) or []:
                if tid not in combined_sp_ids:
                    combined_sp_ids.append(tid)
        if combined_sp_ids:
            k = ("explicit", tuple(combined_sp_ids))
            seen_key.add(k)
            results.append(
                NaturalStatCandidate(
                    query=query,
                    ref="# to Spirit",
                    domain="explicit",
                    trade_ids=combined_sp_ids,
                    score=109.5,
                    ambiguous_local_global=len(combined_sp_ids) > 1,
                )
            )

    alias_targets = NATURAL_QUERY_ALIASES.get(q_norm) or NATURAL_QUERY_ALIASES.get(q_norm_noval, [])
    for idx_a, (pref_dom, ref_str) in enumerate(alias_targets):
        target_dom = domain if explicit_domain_req else pref_dom
        use_dom, tids = _lookup_ref_trade_ids(
            bundle,
            ref_str,
            preferred_domain=target_dom,
            explicit_domain=explicit_domain_req,
        )
        if tids:
            k = (use_dom, tuple(tids))
            if k not in seen_key:
                seen_key.add(k)
                results.append(
                    NaturalStatCandidate(
                        query=query,
                        ref=ref_str,
                        domain=use_dom,
                        trade_ids=list(tids),
                        score=round(108.0 - idx_a * 0.5, 2),
                        ambiguous_local_global=len(tids) > 1,
                    )
                )

    direct = match_mod_line(q_clean, domain=domain, bundle=bundle)
    if direct and (not explicit_domain_req or direct.domain == domain):
        k = (direct.domain, tuple(direct.trade_ids))
        if k not in seen_key:
            seen_key.add(k)
            results.insert(
                0,
                NaturalStatCandidate(
                    query=query,
                    ref=direct.ref,
                    domain=direct.domain,
                    trade_ids=list(direct.trade_ids),
                    score=109.0,
                    ambiguous_local_global=direct.ambiguous_local_global,
                    option_value=direct.option_value,
                ),
            )

    q_tokens = _tokenize_query(q_clean)
    if not q_tokens:
        return results[:limit]
    q_set = set(q_tokens)

    scored: list[NaturalStatCandidate] = []
    want_pseudo = (
        (explicit_domain_req and domain == "pseudo")
        or "total" in q_set
        or "empty" in q_set
        or "open" in q_set
    )

    for st_obj in bundle.stats:
        ids_map = (st_obj.get("trade") or {}).get("ids") or {}
        if not ids_map:
            continue
        if explicit_domain_req:
            if domain not in ids_map or not ids_map[domain]:
                continue
            cand_dom = domain
        elif want_pseudo and "pseudo" in ids_map:
            cand_dom = "pseudo"
        elif domain in ids_map:
            cand_dom = domain
        elif "explicit" in ids_map:
            cand_dom = "explicit"
        elif "pseudo" in ids_map:
            cand_dom = "pseudo"
        elif "skill" in ids_map:
            cand_dom = "skill"
        else:
            cand_dom = next(iter(ids_map))

        tids = ids_map.get(cand_dom) or []
        if not tids:
            continue

        ref_text = st_obj["ref"]
        is_opt_stat = bool((st_obj.get("trade") or {}).get("option")) or ref_text == "Allocates #"
        if is_opt_stat:
            for m in st_obj.get("matchers", []):
                m_str = m.get("string", "")
                if not m_str:
                    continue
                m_low = m_str.lower()
                opt_score = 0.0
                if q_norm == m_low:
                    opt_score = 109.5
                elif q_norm in m_low and len(q_norm) >= 4:
                    opt_score = 92.0 + 6.0 * (len(q_norm) / len(m_low))
                else:
                    m_tokens = set(_tokenize_query(m_str))
                    ov = len(q_set & m_tokens)
                    if ov >= len(q_set) and len(q_set) >= 2:
                        opt_score = 62.0 + 18.0 * (ov / max(1, len(m_tokens)))
                if opt_score <= 0.0:
                    continue
                opt_v = m.get("value")
                opt_ids = [f"{tid}|{opt_v}" if opt_v is not None else tid for tid in tids]
                k = (cand_dom, tuple(opt_ids))
                if k not in seen_key:
                    seen_key.add(k)
                    scored.append(
                        NaturalStatCandidate(
                            query=query,
                            ref=m_str,
                            domain=cand_dom,
                            trade_ids=opt_ids,
                            score=round(opt_score, 2),
                            ambiguous_local_global=len(opt_ids) > 1,
                            option_value=opt_v,
                        )
                    )
            continue

        cand_tokens = _tokenize_query(ref_text)
        if not cand_tokens:
            continue
        cand_set = set(cand_tokens)
        overlap = len(q_set & cand_set)
        if overlap == 0:
            continue

        coverage = overlap / len(q_set)
        precision = overlap / len(cand_set)
        if coverage < 0.6 and overlap < 2:
            continue

        score = coverage * 60.0 + precision * 30.0
        if q_norm in ref_text.lower():
            score += 8.0
        if cand_dom == domain or (want_pseudo and cand_dom == "pseudo"):
            score += 4.0
        # Slight slot bias for weapon local vs non-weapon attack flat mods
        if "added" in q_set and "damage" in q_set:
            has_to_attacks = "to attacks" in ref_text.lower()
            if is_weapon_cat and not has_to_attacks:
                score += 5.0
            elif not is_weapon_cat and has_to_attacks:
                score += 5.0

        k = (cand_dom, tuple(tids))
        if k not in seen_key:
            seen_key.add(k)
            scored.append(
                NaturalStatCandidate(
                    query=query,
                    ref=ref_text,
                    domain=cand_dom,
                    trade_ids=list(tids),
                    score=round(score, 2),
                    ambiguous_local_global=len(tids) > 1,
                )
            )

    if len(scored) < limit or explicit_domain_req:
        for o_dom, o_id, o_text in bundle.official_stats_flat:
            if explicit_domain_req:
                if o_dom != domain:
                    continue
            elif domain != "any" and o_dom not in (
                domain,
                "explicit",
                "pseudo",
                "rune",
                "skill",
                "enchant",
            ):
                continue
            cand_tokens = _tokenize_query(o_text)
            if not cand_tokens:
                continue
            cand_set = set(cand_tokens)
            overlap = len(q_set & cand_set)
            if overlap == len(q_set):
                precision = overlap / len(cand_set)
                score = 60.0 + precision * 28.0 + (3.0 if o_dom == domain else 0.0)
                all_ids = bundle.official_stats_by_domain[o_dom].get(o_text, [o_id])
                k = (o_dom, tuple(all_ids))
                if k not in seen_key:
                    seen_key.add(k)
                    scored.append(
                        NaturalStatCandidate(
                            query=query,
                            ref=o_text,
                            domain=o_dom,
                            trade_ids=list(all_ids),
                            score=round(score, 2),
                            ambiguous_local_global=len(all_ids) > 1,
                        )
                    )

    combined = results + scored
    combined.sort(key=lambda c: c.score, reverse=True)
    return combined[:limit]


def _normalize_trade2_base_type(base_type: str, trade_category: str | None) -> str:
    clean = base_type.strip()
    if trade_category == "map.tablet" or clean.endswith("Precursor Tablet"):
        if clean.lower() == "precursor tablet":
            return "Irradiated Tablet"
        return re.sub(r"\s+Precursor\s+Tablet$", " Tablet", clean, flags=re.I)
    return clean


def _build_item_query_skeleton(
    item: ParsedItem,
    *,
    status: str = "securable",
    roll_tolerance: float = 0.9,
    collapse_to_explicit: bool = True,
    max_price_exalted: float | None = None,
    drop_rune_sockets: bool = False,
    bundle: EE2Bundle | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], str | None, int]:
    """Build shared Trade2 query skeleton (base/category/rarity/misc/map filters) without mods."""
    if bundle is None:
        bundle = get_default_bundle()

    trade_category = resolve_trade_category(item, bundle)

    and_filters: list[dict[str, Any]] = []
    filters_block: dict[str, Any] = {}

    def _set_filter(group: str, key: str, val: Any) -> None:
        filters_block.setdefault(group, {"filters": {}})["filters"][key] = val

    query: dict[str, Any] = {
        "status": {"option": status},
        "stats": [{"type": "and", "filters": and_filters}],
    }

    explicit_like_count = sum(
        1
        for m in item.mods
        if m.domain
        in (ModDomain.EXPLICIT, ModDomain.FRACTURED, ModDomain.DESECRATED, ModDomain.CRAFTED)
    )

    if item.rarity == ItemRarity.UNIQUE and item.identified and item.name:
        query["name"] = item.name
        if item.base_type and item.base_type != item.name:
            query["type"] = item.base_type
        is_foil = "Foil Unique" in item.raw_text
        _set_filter("type_filters", "rarity", {"option": "uniquefoil" if is_foil else "unique"})
        if item.twice_corrupted:
            _set_filter("misc_filters", "twice_corrupted", {"option": "true"})
        elif item.corrupted:
            _set_filter("misc_filters", "corrupted", {"option": "true"})
        else:
            _set_filter("misc_filters", "corrupted", {"option": "false"})
    elif item.rarity == ItemRarity.GEM:
        if item.name or item.base_type:
            query["type"] = item.name or item.base_type
        if trade_category:
            _set_filter("type_filters", "category", {"option": trade_category})
        if item.gem_level:
            _set_filter("misc_filters", "gem_level", {"min": item.gem_level})
        if item.quality >= 10:
            _set_filter("type_filters", "quality", {"min": item.quality})
        if item.gem_sockets is not None and item.gem_sockets >= 2:
            _set_filter("misc_filters", "gem_sockets", {"min": item.gem_sockets})
        if item.twice_corrupted:
            _set_filter("misc_filters", "twice_corrupted", {"option": "true"})
        else:
            _set_filter(
                "misc_filters", "corrupted", {"option": "true" if item.corrupted else "false"}
            )
    elif item.rarity == ItemRarity.CURRENCY:
        if item.base_type:
            query["type"] = item.base_type
        if item.area_level:
            if trade_category:
                _set_filter("type_filters", "category", {"option": trade_category})
            _set_filter("misc_filters", "area_level", {"min": item.area_level})
        elif item.gem_level and item.item_class and item.item_class.startswith("Uncut "):
            _set_filter("misc_filters", "gem_level", {"min": item.gem_level})
    else:
        if trade_category:
            _set_filter("type_filters", "category", {"option": trade_category})
        if (
            not trade_category
            or not item.identified
            or trade_category in ("map.tablet", "map.barya", "map.ultimatum", "map.bosskey")
        ) and item.base_type:
            query["type"] = _normalize_trade2_base_type(item.base_type, trade_category)

        if not item.identified:
            if item.rarity in (
                ItemRarity.NORMAL,
                ItemRarity.MAGIC,
                ItemRarity.RARE,
                ItemRarity.UNIQUE,
            ):
                _set_filter("type_filters", "rarity", {"option": item.rarity.value})
            if item.item_level:
                _set_filter("type_filters", "ilvl", {"min": item.item_level})
        elif item.rarity in (ItemRarity.NORMAL, ItemRarity.MAGIC, ItemRarity.RARE):
            _set_filter("type_filters", "rarity", {"option": "nonunique"})

        if item.waystone_tier:
            _set_filter("map_filters", "map_tier", {"min": item.waystone_tier})
        if item.waystone_revives is not None:
            _set_filter("map_filters", "map_revives", {"min": item.waystone_revives})
        if item.waystone_drop_chance_pct is not None and item.waystone_drop_chance_pct > 0:
            _set_filter(
                "map_filters",
                "map_bonus",
                {"min": max(0, int(math.floor(item.waystone_drop_chance_pct * roll_tolerance)))},
            )
        if item.area_level:
            _set_filter("misc_filters", "area_level", {"min": item.area_level})

    if not item.identified:
        _set_filter("misc_filters", "identified", {"option": "false"})
        if item.unidentified_tier:
            _set_filter("misc_filters", "unidentified_tier", {"min": item.unidentified_tier})
    if item.rarity in (ItemRarity.NORMAL, ItemRarity.MAGIC, ItemRarity.RARE):
        if item.twice_corrupted:
            _set_filter("misc_filters", "twice_corrupted", {"option": "true"})
        elif item.corrupted:
            _set_filter("misc_filters", "corrupted", {"option": "true"})
        else:
            _set_filter("misc_filters", "corrupted", {"option": "false"})
        if not item.mirrored:
            _set_filter("misc_filters", "mirrored", {"option": "false"})
    if item.sanctified:
        _set_filter("misc_filters", "sanctified", {"option": "true"})
    if item.fractured and (not collapse_to_explicit or explicit_like_count <= 4):
        _set_filter("misc_filters", "fractured_item", {"option": "true"})
    if item.veiled_desecrated:
        _set_filter("misc_filters", "veiled", {"option": "true"})
        desec_p, desec_s = extract_unrevealed_desecrated_sides(item.raw_text)
        if desec_p > 0:
            and_filters.append(
                {
                    "id": "pseudo.pseudo_number_of_desecrated_prefix_mods",
                    "value": {"min": desec_p},
                }
            )
        if desec_s > 0:
            and_filters.append(
                {
                    "id": "pseudo.pseudo_number_of_desecrated_suffix_mods",
                    "value": {"min": desec_s},
                }
            )
    if max_price_exalted is not None:
        _set_filter("trade_filters", "price", {"max": max_price_exalted})

    if item.rune_sockets and not drop_rune_sockets:
        _set_filter(
            "equipment_filters",
            "total_augment_sockets",
            {"min": item.rune_sockets, "max": item.rune_sockets},
        )

    return query, and_filters, filters_block, trade_category, explicit_like_count


def match_item_trade_mods(
    item: ParsedItem,
    *,
    trade_category: str | None,
    explicit_like_count: int,
    collapse_to_explicit: bool = True,
    bundle: EE2Bundle | None = None,
) -> list[tuple[Any, MatchedStat]]:
    """Match all price-check-eligible mods on `item` to Trade2 `MatchedStat` descriptors."""
    if bundle is None:
        bundle = get_default_bundle()

    matched_pairs: list[tuple[Any, MatchedStat]] = []
    for mod in item.mods:
        if mod.domain == ModDomain.RUNE and item.rarity != ItemRarity.UNIQUE:
            continue
        # Non-unique Waystones are valued by map_tier / map_bonus / Delirious enchants rather
        # than requiring the exact random combination of 6 monster/curse affixes.
        if (
            trade_category == "map.waystone"
            and item.rarity != ItemRarity.UNIQUE
            and mod.domain == ModDomain.EXPLICIT
        ):
            continue
        # On Uniques, skip fixed non-variable mods unless roll_ranges indicate variability
        if (
            item.rarity == ItemRarity.UNIQUE
            and mod.roll_ranges
            and all(r.min == r.max for r in mod.roll_ranges)
            and mod.domain not in (ModDomain.ENCHANT, ModDomain.CORRUPTED)
        ):
            continue

        match_dom = (
            "sanctum"
            if (trade_category == "sanctum.relic" and mod.domain == ModDomain.EXPLICIT)
            else mod.domain.value
        )
        preserve_fractured_stat = mod.domain == ModDomain.FRACTURED and (
            not collapse_to_explicit
            or explicit_like_count <= 2
            or bool(DISCRETE_EXACT_MIN_RE.search(mod.raw_text))
        )
        matched = match_mod_line(
            mod.raw_text,
            domain=match_dom,
            bundle=bundle,
            collapse_to_explicit=(
                collapse_to_explicit
                and item.rarity != ItemRarity.UNIQUE
                and not preserve_fractured_stat
            ),
        )
        if matched is not None:
            matched_pairs.append((mod, matched))
    return matched_pairs


def build_item_trade_query(
    item: ParsedItem,
    *,
    status: str = "securable",
    roll_tolerance: float = 0.9,
    collapse_to_explicit: bool = True,
    max_price_exalted: float | None = None,
    bundle: EE2Bundle | None = None,
) -> dict[str, Any]:
    """
    Build a verified official `POST /api/trade2/search/poe2/<League>` JSON payload
    for price-checking a `ParsedItem`. Defaults to Instant Buyout (`status="securable"`).
    `roll_tolerance=0.9` searches >=90% of each roll.
    """
    if bundle is None:
        bundle = get_default_bundle()

    fuzzy_pct = max(0.0, (1.0 - roll_tolerance) * 100.0)
    query, and_filters, filters_block, trade_category, explicit_like_count = (
        _build_item_query_skeleton(
            item,
            status=status,
            roll_tolerance=roll_tolerance,
            collapse_to_explicit=collapse_to_explicit,
            max_price_exalted=max_price_exalted,
            bundle=bundle,
        )
    )
    extra_stat_groups: list[dict[str, Any]] = []
    for _mod, matched in match_item_trade_mods(
        item,
        trade_category=trade_category,
        explicit_like_count=explicit_like_count,
        collapse_to_explicit=collapse_to_explicit,
        bundle=bundle,
    ):
        built = matched.to_trade_stat_group(fuzzy_pct=fuzzy_pct)
        if built["kind"] == "single":
            and_filters.append(built["filter"])
        else:
            extra_stat_groups.append(built["group"])

    cap_unauth_stat_groups(and_filters, extra_stat_groups)
    query["stats"].extend(extra_stat_groups)
    if filters_block:
        query["filters"] = filters_block

    return {"query": query, "sort": {"price": "asc"}}


def cap_unauth_stat_groups(
    and_filters: list[dict[str, Any]],
    extra_groups: list[dict[str, Any]],
    *,
    max_non_empty_groups: int = 3,
    reserved_groups: int = 0,
) -> None:
    """Collapse overflow `count` stat groups into `and_filters` so total non-empty
    `query.stats` groups never exceed GGG's unauthenticated <=3 stat-group ceiling.

    Preserves index 0 (fracture-capable opener) and index -1 (Desecrated finisher) first.
    """
    seen_and_ids = {str(f.get("id")) for f in and_filters if isinstance(f, Mapping) and f.get("id")}
    while (1 if and_filters else 0) + len(extra_groups) + reserved_groups > max_non_empty_groups:
        if not extra_groups:
            break
        pop_idx = 1 if len(extra_groups) >= 3 else 0
        grp = extra_groups.pop(pop_idx)
        grp_filters = grp.get("filters") or []
        if not grp_filters:
            continue
        chosen = next(
            (
                f
                for f in grp_filters
                if isinstance(f, Mapping) and str(f.get("id", "")).startswith("explicit.")
            ),
            grp_filters[0],
        )
        cid = str(chosen.get("id") or "") if isinstance(chosen, Mapping) else ""
        if cid and cid not in seen_and_ids:
            and_filters.append(dict(chosen))
            seen_and_ids.add(cid)
        elif not cid and isinstance(chosen, Mapping):
            and_filters.append(dict(chosen))


def _normalize_stat_constraints(
    raw: Sequence[Any] | Mapping[str, Any] | None,
) -> list[tuple[str, float | None, float | None]]:
    if not raw:
        return []
    out: list[tuple[str, float | None, float | None]] = []
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            if isinstance(v, tuple) and len(v) == 2:
                out.append((str(k), v[0], v[1]))
            elif isinstance(v, Mapping):
                out.append((str(k), v.get("min"), v.get("max")))
            elif isinstance(v, (int, float)):
                out.append((str(k), float(v), None))
            else:
                out.append((str(k), None, None))
        return out

    for item in raw:
        if isinstance(item, tuple):
            if len(item) == 3:
                out.append((str(item[0]), item[1], item[2]))
            elif len(item) == 2:
                out.append((str(item[0]), item[1], None))
        elif isinstance(item, Mapping):
            q = str(item.get("stat") or item.get("id") or item.get("query") or "")
            out.append((q, item.get("min"), item.get("max")))
        elif isinstance(item, str):
            match = re.fullmatch(r"(.+?)\s*(>=|<=|=)\s*([+-]?\d+(?:\.\d+)?)%?\s*", item)
            if match:
                name, operator, value = match.groups()
                amount = float(value)
                out.append(
                    (
                        name.strip(),
                        amount if operator in (">=", "=") else None,
                        amount if operator in ("<=", "=") else None,
                    )
                )
            elif any(operator in item for operator in "<>="):
                raise ValueError(
                    f"Use a numeric stat constraint such as 'movement speed >= 25': {item!r}"
                )
            else:
                out.append((item, None, None))
    return out


def validate_trade_budget(max_price_exalted: float | None) -> None:
    if max_price_exalted is not None and not (0 < max_price_exalted < math.inf):
        raise ValueError("The trade budget must be a positive, finite amount in Exalted.")


def build_natural_trade_query(
    *,
    category: str | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    stat_constraints: Sequence[Any] | Mapping[str, Any] | None = None,
    weighted_stats: SlotStatWeights
    | Mapping[str, float]
    | Sequence[tuple[str, float]]
    | None = None,
    min_weight: float | None = None,
    min_spirit_prop: int | None = None,
    min_rune_sockets: int | None = None,
    min_pdps: float | None = None,
    min_dps: float | None = None,
    min_es: int | None = None,
    min_ev: int | None = None,
    min_ar: int | None = None,
    max_price_exalted: float | None = None,
    corrupted: bool | None = False,
    status: str = "securable",
    bundle: EE2Bundle | None = None,
) -> dict[str, Any]:
    """
    Build a ready-to-POST `/api/trade2/search/poe2/<League>` payload from natural-language
    constraints or PoB2 `SlotStatWeights`. Emits `count min:1` when local/global IDs collide.
    """
    validate_trade_budget(max_price_exalted)
    if bundle is None:
        bundle = get_default_bundle()

    and_filters: list[dict[str, Any]] = []
    extra_groups: list[dict[str, Any]] = []
    weight_filters: list[dict[str, Any]] = []
    filters_block: dict[str, Any] = {}

    def _set_filter(group: str, key: str, val: Any) -> None:
        filters_block.setdefault(group, {"filters": {}})["filters"][key] = val

    trade_cat = resolve_slot_or_category(category)
    if trade_cat:
        _set_filter("type_filters", "category", {"option": trade_cat})
    if not unique_name and trade_cat and not trade_cat.startswith(("gem", "currency", "card")):
        _set_filter("type_filters", "rarity", {"option": "nonunique"})
    if unique_name:
        _set_filter("type_filters", "rarity", {"option": "unique"})

    if min_spirit_prop is not None and min_spirit_prop > 0:
        if trade_cat in (None, "weapon.sceptre"):
            _set_filter("equipment_filters", "spirit", {"min": min_spirit_prop})
        else:
            sp_cands = resolve_natural_stat("spirit", category=trade_cat, limit=1, bundle=bundle)
            if sp_cands and sp_cands[0].trade_ids:
                extra_groups.append(
                    {
                        "type": "count",
                        "value": {"min": 1},
                        "filters": [
                            {"id": tid, "value": {"min": min_spirit_prop}}
                            for tid in sp_cands[0].trade_ids
                        ],
                    }
                )
            else:
                _set_filter("equipment_filters", "spirit", {"min": min_spirit_prop})
    elif min_spirit_prop == 0 and trade_cat in (None, "weapon.sceptre"):
        _set_filter("equipment_filters", "spirit", {"min": 0})
    if min_rune_sockets is not None:
        _set_filter("equipment_filters", "rune_sockets", {"min": min_rune_sockets})
    if min_pdps is not None:
        _set_filter("equipment_filters", "pdps", {"min": min_pdps})
    if min_dps is not None:
        _set_filter("equipment_filters", "dps", {"min": min_dps})
    if min_es is not None:
        _set_filter("equipment_filters", "es", {"min": min_es})
    if min_ev is not None:
        _set_filter("equipment_filters", "ev", {"min": min_ev})
    if min_ar is not None:
        _set_filter("equipment_filters", "ar", {"min": min_ar})
    if corrupted is not None:
        _set_filter("misc_filters", "corrupted", {"option": "true" if corrupted else "false"})
    if max_price_exalted is not None:
        _set_filter("trade_filters", "price", {"max": max_price_exalted})

    for stat_q, min_v, max_v in _normalize_stat_constraints(stat_constraints):
        cands = resolve_natural_stat(stat_q, category=trade_cat, limit=1, bundle=bundle)
        if not cands:
            raise ValueError(f"Unrecognized PoE2 stat query: {stat_q!r}")
        best = cands[0]
        if best.equipment_filter_key:
            val_range: dict[str, Any] = {}
            if min_v is not None:
                val_range["min"] = min_v
            if max_v is not None:
                val_range["max"] = max_v
            _set_filter("equipment_filters", best.equipment_filter_key, val_range)
            continue

        matched = match_mod_line(stat_q, domain=best.domain, bundle=bundle)
        ms = matched or MatchedStat(
            ref=best.ref,
            domain=best.domain,
            trade_ids=best.trade_ids,
            ambiguous_local_global=best.ambiguous_local_global,
        )
        built = ms.to_trade_stat_group(min_override=min_v, max_override=max_v)
        if built["kind"] == "single":
            and_filters.append(built["filter"])
        else:
            extra_groups.append(built["group"])

    if weighted_stats is not None:
        raw_weights: list[tuple[str, float]] = []
        if isinstance(weighted_stats, SlotStatWeights):
            for w_ent in weighted_stats.weights:
                raw_weights.append((w_ent.stat_id or w_ent.stat_label, w_ent.weight))
        elif isinstance(weighted_stats, Mapping):
            raw_weights = [(str(k), float(v)) for k, v in weighted_stats.items()]
        else:
            raw_weights = [(str(k), float(v)) for k, v in weighted_stats]

        seen_w_ids: set[str] = set()
        for w_key, w_val in sorted(raw_weights, key=lambda x: abs(x[1]), reverse=True):
            if w_val == 0:
                continue
            cands = resolve_natural_stat(w_key, category=trade_cat, limit=1, bundle=bundle)
            if not cands or cands[0].equipment_filter_key:
                continue
            for tid in cands[0].trade_ids:
                if tid not in seen_w_ids and len(weight_filters) < 35:
                    seen_w_ids.add(tid)
                    weight_filters.append({"id": tid, "value": {"weight": round(w_val, 4)}})

    stats_list: list[dict[str, Any]] = []
    if weight_filters:
        w_group: dict[str, Any] = {"type": "weight", "filters": weight_filters}
        if min_weight is not None:
            w_group["value"] = {"min": min_weight}
        stats_list.append(w_group)
    cap_unauth_stat_groups(
        and_filters,
        extra_groups,
        reserved_groups=(1 if weight_filters else 0),
    )
    stats_list.append({"type": "and", "filters": and_filters})
    stats_list.extend(extra_groups)

    query: dict[str, Any] = {
        "status": {"option": status},
        "stats": stats_list,
    }
    if unique_name:
        query["name"] = unique_name
    if base_type:
        query["type"] = base_type
    if filters_block:
        query["filters"] = filters_block

    sort_spec = {"statgroup.0": "desc"} if weight_filters else {"price": "asc"}
    return {"query": query, "sort": sort_spec}
