# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Stat-line parsers, deficit calculators, and jewellery Catalyst math for fix_gaps."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from poe2brain.models.builds import BuildStats
from poe2brain.pob.fix_gaps.models import BuildDeficits, GapFixCategory
from poe2brain.pob.stats import _elemental_resistances

if TYPE_CHECKING:
    from poe2brain.knowledge.service import KnowledgeService

_POB_TAG_PREFIX_RE = re.compile(r"^(?:\{[^}]*\})+")
_HEADER_PREFIXES = (
    "rarity:",
    "item class:",
    "item level:",
    "levelreq:",
    "quality:",
    "quality (",
    "catalyst:",
    "catalystquality:",
    "sockets:",
    "rune:",
    "implicits:",
    "unique id:",
    "variant:",
    "selected variant:",
    "league:",
    "armour:",
    "evasion:",
    "energy shield:",
    "ward:",
    "radius:",
    "limited to:",
    "corrupted",
    "mirrored",
    "sanctified",
    "unidentified",
    "--------",
)

_NON_PLAYER_STAT_LINE_RE = re.compile(
    r"\b(?:minions?|allies|ally|totems?|companions?|monsters?|enemies|"
    r"(?:small|notable|medium|large)\s+passive\s+skills\s+in\s+radius|"
    r"passive\s+skills\s+in\s+radius)\b",
    re.IGNORECASE,
)

_RES_SINGLE_RE = re.compile(
    r"(?<!-)\+(\d+)%\s+to\s+(Fire|Cold|Lightning|Chaos)\s+Resistance\b",
    re.IGNORECASE,
)
_RES_DUAL_RE = re.compile(
    r"(?<!-)\+(\d+)%\s+to\s+(Fire|Cold|Lightning|Chaos)\s+and\s+"
    r"(Fire|Cold|Lightning|Chaos)\s+Resistances?\b",
    re.IGNORECASE,
)
_RES_ALL_ELE_RE = re.compile(
    r"(?<!-)\+(\d+)%\s+to\s+all\s+Elemental\s+Resistances?\b",
    re.IGNORECASE,
)
_ATTR_SINGLE_RE = re.compile(
    r"(?<!-)\+(\d+)\s+to\s+(Strength|Dexterity|Intelligence)\b",
    re.IGNORECASE,
)
_ATTR_DUAL_RE = re.compile(
    r"(?<!-)\+(\d+)\s+to\s+(Strength|Dexterity|Intelligence)\s+and\s+"
    r"(Strength|Dexterity|Intelligence)\b",
    re.IGNORECASE,
)
_ATTR_ALL_RE = re.compile(
    r"(?<!-)\+(\d+)\s+to\s+all\s+Attributes\b",
    re.IGNORECASE,
)

_ATTR_KEY_MAP = {
    "strength": "str",
    "dexterity": "dex",
    "intelligence": "int",
}

_CATALYST_SPECS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Xoph's Catalyst", "fire", ("fire",)),
    ("Tul's Catalyst", "cold", ("cold",)),
    ("Esh's Catalyst", "lightning", ("lightning",)),
    ("Chayula's Catalyst", "chaos", ("chaos",)),
    ("Adaptive Catalyst", "attribute", ("str", "dex", "int")),
)

_CATALYST_TRIGGERS_BY_KIND: dict[str, tuple[str, ...]] = {
    kind: triggers for _name, kind, triggers in _CATALYST_SPECS
}

_ELE_RUNE_NAMES: tuple[tuple[str, str], ...] = (
    ("fire", "Greater Desert Rune"),
    ("cold", "Greater Glacial Rune"),
    ("lightning", "Greater Storm Rune"),
)

_CHAOS_RUNE_NAME: str = "Soul Core of Tacati"

_ATTR_RUNE_NAMES: dict[str, tuple[str, str]] = {
    "str": ("Greater Robust Rune", "Perfect Robust Rune"),
    "dex": ("Greater Adept Rune", "Perfect Adept Rune"),
    "int": ("Greater Resolve Rune", "Perfect Resolve Rune"),
}

_PASSIVE_QUERY_BY_KEY: dict[str, str] = {
    "fire": "Fire Resistance",
    "cold": "Cold Resistance",
    "lightning": "Lightning Resistance",
    "chaos": "Chaos Resistance",
    "str": "Strength",
    "dex": "Dexterity",
    "int": "Intelligence",
}


class AugmentSlotCatalog:
    """SQLite-backed augment slot effect & overwritability resolver shared by PoB2 solvers."""

    def __init__(self, ks: KnowledgeService) -> None:
        self._ks = ks
        self._cache: dict[str, tuple[dict[str, list[str]], bool]] = {}

    def lookup(self, aug_name: str) -> tuple[dict[str, list[str]], bool]:
        if aug_name not in self._cache:
            eff_map: dict[str, list[str]] = {}
            overwritable = True
            for hit in self._ks.inspect_augment(aug_name, limit=6):
                if hit.name.lower() == aug_name.lower():
                    eff_map = {
                        str(k): [str(x) for x in v] for k, v in (hit.slot_effects or {}).items()
                    }
                    overwritable = hit.can_overwrite_in_socket and (not hit.is_socket_bound)
                    break
            self._cache[aug_name] = (eff_map, overwritable)
        return self._cache[aug_name]

    def slot_effect_line(
        self,
        aug_name: str,
        slot_keys: tuple[str, ...],
        *,
        fallback: str = "",
    ) -> tuple[str, bool]:
        eff_map, overwritable = self.lookup(aug_name)
        for sk in slot_keys:
            vals = eff_map.get(sk)
            if vals:
                return str(vals[0]), overwritable
        return fallback, overwritable

    def slot_effect(
        self,
        aug_name: str,
        slot_keys: tuple[str, ...],
        *,
        fallback: str = "",
    ) -> tuple[str, dict[str, float], dict[str, int], bool]:
        line, overwritable = self.slot_effect_line(aug_name, slot_keys, fallback=fallback)
        r_g, a_g = _parse_stat_gains(line)
        return line, r_g, a_g, overwritable

    def ele_resist_specs(self) -> list[tuple[str, str, float, str]]:
        specs: list[tuple[str, str, float, str]] = []
        for elem_key, rune_name in _ELE_RUNE_NAMES:
            line, r_g, _a_g, _overw = self.slot_effect(rune_name, ("Armour", "All"))
            gain = float(r_g.get(elem_key, 0.0))
            if gain > 0.0 and line:
                specs.append((elem_key, rune_name, gain, line))
        return specs

    def chaos_resist_spec(self) -> tuple[str, float, str]:
        line, r_g, _a_g, _overw = self.slot_effect(_CHAOS_RUNE_NAME, ("Armour", "All"))
        gain = float(r_g.get("chaos", 0.0))
        return _CHAOS_RUNE_NAME, gain, line

    def attr_rune_specs(
        self, attr_key: str
    ) -> tuple[tuple[str, int, str], tuple[str, int, str]]:
        greater_name, perfect_name = _ATTR_RUNE_NAMES[attr_key]
        g_line, _rg, g_ag, _ = self.slot_effect(greater_name, ("All", "Armour"))
        p_line, _rg2, p_ag, _ = self.slot_effect(perfect_name, ("All", "Armour"))
        return (
            (greater_name, int(g_ag.get(attr_key, 0)), g_line),
            (perfect_name, int(p_ag.get(attr_key, 0)), p_line),
        )


def _clean_mod_line(line: str) -> str:
    return _POB_TAG_PREFIX_RE.sub("", line.strip()).strip()


def _parse_stat_gains(text: str) -> tuple[dict[str, float], dict[str, int]]:
    """Parse positive player resistance and attribute gains from one or more PoE2 stat lines."""
    res_gains: dict[str, float] = {}
    attr_gains: dict[str, int] = {}

    for raw_part in re.split(r"[\r\n;]+", text):
        cleaned = _clean_mod_line(raw_part)
        if not cleaned or _NON_PLAYER_STAT_LINE_RE.search(cleaned):
            continue
        for m in _RES_ALL_ELE_RE.finditer(cleaned):
            val = float(m.group(1))
            for k in ("fire", "cold", "lightning"):
                res_gains[k] = res_gains.get(k, 0.0) + val
        for m in _RES_DUAL_RE.finditer(cleaned):
            val = float(m.group(1))
            k1, k2 = m.group(2).lower(), m.group(3).lower()
            res_gains[k1] = res_gains.get(k1, 0.0) + val
            if k2 != k1:
                res_gains[k2] = res_gains.get(k2, 0.0) + val
        for m in _RES_SINGLE_RE.finditer(cleaned):
            val = float(m.group(1))
            k = m.group(2).lower()
            res_gains[k] = res_gains.get(k, 0.0) + val
        for m in _ATTR_ALL_RE.finditer(cleaned):
            val = int(m.group(1))
            for k in ("str", "dex", "int"):
                attr_gains[k] = attr_gains.get(k, 0) + val
        for m in _ATTR_DUAL_RE.finditer(cleaned):
            val = int(m.group(1))
            k1 = _ATTR_KEY_MAP[m.group(2).lower()]
            k2 = _ATTR_KEY_MAP[m.group(3).lower()]
            attr_gains[k1] = attr_gains.get(k1, 0) + val
            if k2 != k1:
                attr_gains[k2] = attr_gains.get(k2, 0) + val
        for m in _ATTR_SINGLE_RE.finditer(cleaned):
            tail = cleaned[m.end() :]
            if re.match(r"^\s+and\s+(?:Strength|Dexterity|Intelligence)\b", tail, re.IGNORECASE):
                continue
            val = int(m.group(1))
            k = _ATTR_KEY_MAP[m.group(2).lower()]
            attr_gains[k] = attr_gains.get(k, 0) + val

    return res_gains, attr_gains


def _step_category(res_gains: Mapping[str, float], attr_gains: Mapping[str, int]) -> GapFixCategory:
    has_res = any(v > 0 for v in res_gains.values())
    has_attr = any(v > 0 for v in attr_gains.values())
    if has_res and has_attr:
        return "mixed"
    if has_attr:
        return "attribute"
    return "resistance"


def _combine_gains(
    res_gains: Mapping[str, float], attr_gains: Mapping[str, int]
) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in res_gains.items():
        if v != 0:
            out[k] = round(float(v), 1)
    for k, v in attr_gains.items():
        if v != 0:
            out[k] = float(v)
    return out


def _score_coverage(
    res_gains: Mapping[str, float],
    attr_gains: Mapping[str, int],
    rem_res: Mapping[str, float],
    rem_attr: Mapping[str, int],
) -> float:
    ele_cov = sum(
        min(rem_res.get(k, 0.0), max(0.0, res_gains.get(k, 0.0)))
        for k in ("fire", "cold", "lightning")
    )
    chaos_cov = min(rem_res.get("chaos", 0.0), max(0.0, res_gains.get("chaos", 0.0)))
    attr_cov = sum(
        min(rem_attr.get(k, 0), max(0, attr_gains.get(k, 0))) for k in ("str", "dex", "int")
    )
    return ele_cov * 1.2 + attr_cov * 1.4 + chaos_cov * 0.9


def _apply_gains_to_remaining(
    res_gains: Mapping[str, float],
    attr_gains: Mapping[str, int],
    rem_res: dict[str, float],
    rem_attr: dict[str, int],
) -> None:
    for k, v in res_gains.items():
        if k in rem_res and v > 0:
            rem_res[k] = round(max(0.0, rem_res[k] - v), 1)
    for k, v in attr_gains.items():
        if k in rem_attr and v > 0:
            rem_attr[k] = max(0, rem_attr[k] - int(v))


def _any_remaining_gap(rem_res: Mapping[str, float], rem_attr: Mapping[str, int]) -> bool:
    return any(v > 0.0 for v in rem_res.values()) or any(v > 0 for v in rem_attr.values())


def _build_deficits(rem_res: Mapping[str, float], rem_attr: Mapping[str, int]) -> BuildDeficits:
    return BuildDeficits(
        fire_resist_gap=round(max(0.0, rem_res.get("fire", 0.0)), 1),
        cold_resist_gap=round(max(0.0, rem_res.get("cold", 0.0)), 1),
        lightning_resist_gap=round(max(0.0, rem_res.get("lightning", 0.0)), 1),
        chaos_resist_gap=round(max(0.0, rem_res.get("chaos", 0.0)), 1),
        str_gap=max(0, int(rem_attr.get("str", 0))),
        dex_gap=max(0, int(rem_attr.get("dex", 0))),
        int_gap=max(0, int(rem_attr.get("int", 0))),
    )


def _effective_resistances(stats: BuildStats, raw_stats: Mapping[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for elem_name, (cur_res, _missing) in _elemental_resistances(stats).items():
        overcap = max(0.0, float(raw_stats.get(f"{elem_name}ResistOverCap") or 0.0))
        out[elem_name.lower()] = float(cur_res) + overcap
    chaos_overcap = max(0.0, float(raw_stats.get("ChaosResistOverCap") or 0.0))
    out["chaos"] = float(stats.chaos_resist) + chaos_overcap
    return out


def _recompute_remaining_from_totals(
    cur_eff_res: Mapping[str, float],
    cur_attr: Mapping[str, int],
    req_attr: Mapping[str, int],
    *,
    chaos_immune: bool,
    target_ele_resist: float,
    target_chaos_resist: float,
    attr_buffer: int,
) -> tuple[dict[str, float], dict[str, int]]:
    rem_res = {
        "fire": round(max(0.0, target_ele_resist - cur_eff_res["fire"]), 1),
        "cold": round(max(0.0, target_ele_resist - cur_eff_res["cold"]), 1),
        "lightning": round(max(0.0, target_ele_resist - cur_eff_res["lightning"]), 1),
        "chaos": (
            0.0
            if chaos_immune
            else round(max(0.0, target_chaos_resist - cur_eff_res["chaos"]), 1)
        ),
    }
    buf = max(0, int(attr_buffer))
    rem_attr = {
        k: (max(0, int(req_attr[k]) + buf - int(cur_attr[k])) if int(req_attr[k]) > 0 else 0)
        for k in ("str", "dex", "int")
    }
    return rem_res, rem_attr


def _measure_deficits(
    stats: BuildStats,
    raw_stats: Mapping[str, Any],
    *,
    target_ele_resist: float,
    target_chaos_resist: float,
    attr_buffer: int,
) -> tuple[dict[str, float], dict[str, int]]:
    eff_res = _effective_resistances(stats, raw_stats)
    cur_attr = {"str": stats.str_total, "dex": stats.dex_total, "int": stats.int_total}
    req_attr = {"str": stats.req_str, "dex": stats.req_dex, "int": stats.req_int}
    return _recompute_remaining_from_totals(
        eff_res,
        cur_attr,
        req_attr,
        chaos_immune=stats.chaos_immune,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
    )


def _parse_jewellery_catalyst_state(raw_text: str) -> tuple[int, str | None, bool]:
    """Return `(quality_pct, catalyst_kind_or_none, is_unmodifiable)` from PoB2 jewellery text."""
    quality = 0
    cat_kind: str | None = None
    unmodifiable = False

    cat_map = {
        "fire": "fire",
        "cold": "cold",
        "lightning": "lightning",
        "chaos": "chaos",
        "attribute": "attribute",
        "attributes": "attribute",
        "life": "life",
        "mana": "mana",
        "defence": "defence",
        "defense": "defence",
        "attack": "attack",
        "caster": "caster",
        "speed": "speed",
        "physical": "physical",
        "minion": "minion",
    }

    for ln in raw_text.splitlines():
        s = ln.strip()
        low = s.lower()
        if low in ("corrupted", "mirrored"):
            unmodifiable = True
        m_q_typed = re.match(r"^Quality\s*\(([^)]+)\)\s*:\s*\+?(\d+)%", s, re.IGNORECASE)
        if m_q_typed:
            quality = max(quality, int(m_q_typed.group(2)))
            desc = m_q_typed.group(1).lower()
            for tok, kind in cat_map.items():
                if tok in desc:
                    cat_kind = kind
                    break
            continue
        m_q = re.match(r"^Quality:\s*\+?(\d+)%?", s, re.IGNORECASE)
        if m_q:
            quality = max(quality, int(m_q.group(1)))
            continue
        m_cq = re.match(r"^CatalystQuality:\s*\+?(\d+)", s, re.IGNORECASE)
        if m_cq:
            quality = max(quality, int(m_cq.group(1)))
            continue
        m_cat = re.match(r"^Catalyst:\s*(.+)$", s, re.IGNORECASE)
        if m_cat:
            desc = m_cat.group(1).strip().lower()
            for tok, kind in cat_map.items():
                if tok in desc:
                    cat_kind = kind
                    break
            if cat_kind is None and desc:
                cat_kind = desc

    return quality, cat_kind, unmodifiable


def _extract_scalable_jewellery_lines(raw_text: str) -> list[str]:
    """Return implicit and explicit mod lines eligible for Catalyst quality scaling."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    out: list[str] = []
    seen_implicits = False
    for idx, ln in enumerate(lines):
        low = ln.lower()
        if low.startswith("implicits:"):
            seen_implicits = True
            continue
        if any(low.startswith(pref) for pref in _HEADER_PREFIXES):
            continue
        if not seen_implicits and idx < 3:
            continue
        if "{enchant}" in low or "{rune}" in low:
            continue
        if low.startswith("allocates "):
            continue
        out.append(ln)
    return out


def _compute_catalyst_gain(
    mod_lines: Sequence[str],
    *,
    catalyst_kind: str,
    trigger_keys: tuple[str, ...],
    existing_quality: int,
    existing_catalyst: str | None,
) -> tuple[dict[str, float], dict[str, int]]:
    """Compute exact signed net stat delta of applying 20% `catalyst_kind` to a Ring/Amulet,
    including any lost quality bonus from an overwritten `existing_catalyst`.
    """
    same_cat = existing_catalyst == catalyst_kind
    if same_cat and existing_quality >= 20:
        return {}, {}

    old_triggers = (
        _CATALYST_TRIGGERS_BY_KIND.get(existing_catalyst, ())
        if existing_catalyst and existing_quality > 0
        else ()
    )

    res_out: dict[str, float] = {}
    attr_out: dict[str, int] = {}

    for line in mod_lines:
        r_g, a_g = _parse_stat_gains(line)
        matches_old = bool(old_triggers) and any(
            (k in r_g and r_g[k] > 0) or (k in a_g and a_g[k] > 0) for k in old_triggers
        )
        matches_new = any(
            (k in r_g and r_g[k] > 0) or (k in a_g and a_g[k] > 0) for k in trigger_keys
        )
        if not matches_old and not matches_new:
            continue

        for k, cur_val in r_g.items():
            if matches_old:
                base_val = round(cur_val / (1.0 + existing_quality / 100.0))
                old_bonus = math.floor(base_val * (existing_quality / 100.0))
            else:
                base_val = round(cur_val)
                old_bonus = 0
            new_bonus = math.floor(base_val * 0.20) if matches_new else 0
            delta = new_bonus - old_bonus
            if delta != 0:
                res_out[k] = res_out.get(k, 0.0) + float(delta)

        for k, cur_val in a_g.items():
            if matches_old:
                base_val = round(cur_val / (1.0 + existing_quality / 100.0))
                old_bonus = math.floor(base_val * (existing_quality / 100.0))
            else:
                base_val = int(cur_val)
                old_bonus = 0
            new_bonus = math.floor(base_val * 0.20) if matches_new else 0
            delta = new_bonus - old_bonus
            if delta != 0:
                attr_out[k] = attr_out.get(k, 0) + int(delta)

    res_out = {k: v for k, v in res_out.items() if v != 0.0}
    attr_out = {k: v for k, v in attr_out.items() if v != 0}
    return res_out, attr_out
