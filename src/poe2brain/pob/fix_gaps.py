# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-buy / low-cost resistance and attribute gap repair cascade for PoE2 0.5.5 builds."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.knowledge.service import KnowledgeService
from poe2brain.models.builds import BuildStats, QuestRewardStatus
from poe2brain.models.common import Poe2Model
from poe2brain.pob.optimizer import _rewrite_item_runes, search_passive_tree
from poe2brain.pob.stats import _elemental_resistances
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


GapFixStage = Literal["quest_rewards", "rune_swaps", "jewellery_catalysts", "passive_nodes"]
GapFixCategory = Literal["resistance", "attribute", "mixed"]


class BuildDeficits(Poe2Model):
    fire_resist_gap: float = 0.0
    cold_resist_gap: float = 0.0
    lightning_resist_gap: float = 0.0
    chaos_resist_gap: float = 0.0
    str_gap: int = 0
    dex_gap: int = 0
    int_gap: int = 0

    def has_any_gap(self) -> bool:
        return (
            self.fire_resist_gap > 0.0
            or self.cold_resist_gap > 0.0
            or self.lightning_resist_gap > 0.0
            or self.chaos_resist_gap > 0.0
            or self.str_gap > 0
            or self.dex_gap > 0
            or self.int_gap > 0
        )


class GapFixStep(Poe2Model):
    stage: GapFixStage
    category: GapFixCategory
    action: str
    slot_or_target: str
    gains: dict[str, float] = Field(default_factory=dict)
    cost_summary: str
    verified_in_pob: bool = False


class GapFixReport(Poe2Model):
    slot_name: str = "main"
    target_ele_resist: float = 75.0
    target_chaos_resist: float = 60.0
    attr_buffer: int = 0
    chaos_immune: bool = False
    deficits_before: BuildDeficits
    deficits_after: BuildDeficits
    all_gaps_resolved: bool = True
    pob_verified: bool = False
    pob_verified_resists_after: dict[str, float] = Field(default_factory=dict)
    pob_verified_attributes_after: dict[str, int] = Field(default_factory=dict)
    steps: list[GapFixStep] = Field(default_factory=list)
    next_gear_recommendations: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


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

_RES_SINGLE_RE = re.compile(
    r"(?<!-)\+(\d+)%\s+to\s+(Fire|Cold|Lightning|Chaos)\s+Resistance\b",
    re.IGNORECASE,
)
_RES_DUAL_RE = re.compile(
    r"(?<!-)\+(\d+)%\s+to\s+(Fire|Cold|Lightning)\s+and\s+(Fire|Cold|Lightning)\s+Resistances?\b",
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

_ELE_RUNE_SPECS: tuple[tuple[str, str, float, str], ...] = (
    ("fire", "Greater Desert Rune", 18.0, "+18% to Fire Resistance"),
    ("cold", "Greater Glacial Rune", 18.0, "+18% to Cold Resistance"),
    ("lightning", "Greater Storm Rune", 18.0, "+18% to Lightning Resistance"),
)

_ATTR_RUNE_SPECS: dict[str, tuple[tuple[str, int, str], tuple[str, int, str]]] = {
    "str": (
        ("Greater Robust Rune", 12, "+12 to Strength"),
        ("Perfect Robust Rune", 15, "+15 to Strength"),
    ),
    "dex": (
        ("Greater Adept Rune", 12, "+12 to Dexterity"),
        ("Perfect Adept Rune", 15, "+15 to Dexterity"),
    ),
    "int": (
        ("Greater Resolve Rune", 12, "+12 to Intelligence"),
        ("Perfect Resolve Rune", 15, "+15 to Intelligence"),
    ),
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


def _clean_mod_line(line: str) -> str:
    return _POB_TAG_PREFIX_RE.sub("", line.strip()).strip()


def _parse_stat_gains(text: str) -> tuple[dict[str, float], dict[str, int]]:
    """Parse positive resistance and attribute gains from one or more PoE2 stat lines."""
    res_gains: dict[str, float] = {}
    attr_gains: dict[str, int] = {}

    for raw_part in re.split(r"[\r\n;]+", text):
        cleaned = _clean_mod_line(raw_part)
        if not cleaned:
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
            # Avoid double-counting the first attribute in "+X to Strength and Dexterity"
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
        if v > 0:
            out[k] = round(float(v), 1)
    for k, v in attr_gains.items():
        if v > 0:
            out[k] = float(v)
    return out


def _score_coverage(
    res_gains: Mapping[str, float],
    attr_gains: Mapping[str, int],
    rem_res: Mapping[str, float],
    rem_attr: Mapping[str, int],
) -> float:
    ele_cov = sum(
        min(rem_res.get(k, 0.0), res_gains.get(k, 0.0)) for k in ("fire", "cold", "lightning")
    )
    chaos_cov = min(rem_res.get("chaos", 0.0), res_gains.get("chaos", 0.0))
    attr_cov = sum(min(rem_attr.get(k, 0), attr_gains.get(k, 0)) for k in ("str", "dex", "int"))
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


def _measure_deficits(
    stats: BuildStats,
    raw_stats: Mapping[str, Any],
    *,
    target_ele_resist: float,
    target_chaos_resist: float,
    attr_buffer: int,
) -> tuple[dict[str, float], dict[str, int]]:
    eff_res = _effective_resistances(stats, raw_stats)
    rem_res = {
        "fire": round(max(0.0, target_ele_resist - eff_res["fire"]), 1),
        "cold": round(max(0.0, target_ele_resist - eff_res["cold"]), 1),
        "lightning": round(max(0.0, target_ele_resist - eff_res["lightning"]), 1),
        "chaos": (
            0.0
            if stats.chaos_immune
            else round(max(0.0, target_chaos_resist - eff_res["chaos"]), 1)
        ),
    }
    buf = max(0, int(attr_buffer))
    rem_attr = {
        "str": max(0, stats.req_str + buf - stats.str_total) if stats.req_str > 0 else 0,
        "dex": max(0, stats.req_dex + buf - stats.dex_total) if stats.req_dex > 0 else 0,
        "int": max(0, stats.req_int + buf - stats.int_total) if stats.req_int > 0 else 0,
    }
    return rem_res, rem_attr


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
            # Rarity / item name / base type lines before Implicits:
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
    """Compute exact net stat gain of applying 20% of `catalyst_kind` to a Ring/Amulet."""
    same_cat = existing_catalyst == catalyst_kind
    if same_cat and existing_quality >= 20:
        return {}, {}

    res_out: dict[str, float] = {}
    attr_out: dict[str, int] = {}

    for line in mod_lines:
        r_g, a_g = _parse_stat_gains(line)
        matches_trigger = any(
            (k in r_g and r_g[k] > 0) or (k in a_g and a_g[k] > 0) for k in trigger_keys
        )
        if not matches_trigger:
            continue
        for k, cur_val in r_g.items():
            if same_cat and existing_quality > 0:
                base_val = round(cur_val / (1.0 + existing_quality / 100.0))
                delta = math.floor(base_val * 0.20) - math.floor(
                    base_val * (existing_quality / 100.0)
                )
            else:
                delta = math.floor(cur_val * 0.20)
            if delta > 0:
                res_out[k] = res_out.get(k, 0.0) + float(delta)
        for k, cur_val in a_g.items():
            if same_cat and existing_quality > 0:
                base_val = round(cur_val / (1.0 + existing_quality / 100.0))
                delta = math.floor(base_val * 0.20) - math.floor(
                    base_val * (existing_quality / 100.0)
                )
            else:
                delta = math.floor(cur_val * 0.20)
            if delta > 0:
                attr_out[k] = attr_out.get(k, 0) + int(delta)

    return res_out, attr_out


def fix_build_gaps(
    service: BuildService,
    slot: str = "main",
    *,
    target_ele_resist: float = 75.0,
    target_chaos_resist: float = 60.0,
    attr_buffer: int = 0,
    max_passive_points: int = 3,
    verify_in_pob: bool = True,
) -> GapFixReport:
    """Resolve elemental/chaos resistance and attribute deficits via a zero-buy / low-cost cascade:

    1. Unselected permanent campaign quest rewards (0 currency)
    2. Overwriteable Armour/Shield/Focus/Weapon Rune & Soul Core swaps (preserving socket-bound)
    3. Non-corrupted Ring/Amulet 20% Catalyst upgrades
    4. Reachable passive tree nodes within `max_passive_points` + exact 0.5.5 Gold respec cost
    5. Concise gear recommendations for any remaining unresolved deficits
    """
    stats = service.get_stats(slot=slot)
    summary = service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": True})
    raw_stats = summary.get("stats") or {}
    items = summary.get("items") or []

    rem_res, rem_attr = _measure_deficits(
        stats,
        raw_stats,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
    )
    deficits_before = _build_deficits(rem_res, rem_attr)
    eff_res_before = _effective_resistances(stats, raw_stats)

    steps: list[GapFixStep] = []
    notes: list[str] = []
    pob_verified = False
    pob_res_after: dict[str, float] = {}
    pob_attr_after: dict[str, int] = {}

    if not deficits_before.has_any_gap():
        notes.append("All target resistances and attribute requirements are already satisfied.")
        return GapFixReport(
            slot_name=slot,
            target_ele_resist=target_ele_resist,
            target_chaos_resist=target_chaos_resist,
            attr_buffer=attr_buffer,
            chaos_immune=stats.chaos_immune,
            deficits_before=deficits_before,
            deficits_after=deficits_before,
            all_gaps_resolved=True,
            pob_verified=False,
            steps=[],
            next_gear_recommendations=[],
            notes=notes,
        )

    # ------------------------------------------------------------------
    # Stage 1: Unselected permanent campaign quest rewards (0 currency)
    # ------------------------------------------------------------------
    raw_unselected = (
        (summary.get("config") or {}).get("unselectedQuestRewards")
        or summary.get("unselectedQuestRewards")
        or []
    )
    stage1_res_gains: dict[str, float] = {"fire": 0.0, "cold": 0.0, "lightning": 0.0, "chaos": 0.0}
    stage1_attr_gains: dict[str, int] = {"str": 0, "dex": 0, "int": 0}

    for raw_q in raw_unselected:
        if not _any_remaining_gap(rem_res, rem_attr):
            break
        q = QuestRewardStatus.model_validate(raw_q)
        if q.selected:
            continue
        target_label = f"{q.act}: {q.area} ({q.source})"
        if q.kind == "fixed" and q.reward:
            r_g, a_g = _parse_stat_gains(q.reward)
            if stats.chaos_immune:
                r_g.pop("chaos", None)
            if _score_coverage(r_g, a_g, rem_res, rem_attr) > 0:
                _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)
                for k, v in r_g.items():
                    stage1_res_gains[k] = stage1_res_gains.get(k, 0.0) + v
                for k, v in a_g.items():
                    stage1_attr_gains[k] = stage1_attr_gains.get(k, 0) + v
                steps.append(
                    GapFixStep(
                        stage="quest_rewards",
                        category=_step_category(r_g, a_g),
                        action=f"Claim permanent quest reward '{q.reward}' ({target_label})",
                        slot_or_target=target_label,
                        gains=_combine_gains(r_g, a_g),
                        cost_summary="0 currency (permanent campaign quest reward)",
                        verified_in_pob=False,
                    )
                )
        elif q.kind == "choice" and q.options:
            best_opt: str | None = None
            best_score = 0.0
            best_rg: dict[str, float] = {}
            best_ag: dict[str, int] = {}
            for opt in q.options:
                opt_low = opt.lower()
                if "reduced" in opt_low or re.search(r"-\d+", opt):
                    continue
                r_g, a_g = _parse_stat_gains(opt)
                if stats.chaos_immune:
                    r_g.pop("chaos", None)
                sc = _score_coverage(r_g, a_g, rem_res, rem_attr)
                if sc > best_score:
                    best_score = sc
                    best_opt = opt
                    best_rg = r_g
                    best_ag = a_g
            if best_opt is not None and best_score > 0:
                _apply_gains_to_remaining(best_rg, best_ag, rem_res, rem_attr)
                for k, v in best_rg.items():
                    stage1_res_gains[k] = stage1_res_gains.get(k, 0.0) + v
                for k, v in best_ag.items():
                    stage1_attr_gains[k] = stage1_attr_gains.get(k, 0) + v
                steps.append(
                    GapFixStep(
                        stage="quest_rewards",
                        category=_step_category(best_rg, best_ag),
                        action=f"Select '{best_opt}' at {target_label}",
                        slot_or_target=target_label,
                        gains=_combine_gains(best_rg, best_ag),
                        cost_summary="0 currency (permanent campaign quest choice)",
                        verified_in_pob=False,
                    )
                )

    # ------------------------------------------------------------------
    # Stage 2: Overwriteable Armour/Shield/Focus/Weapon Rune & Soul Core swaps
    # ------------------------------------------------------------------
    ks = KnowledgeService()
    aug_cache: dict[str, tuple[dict[str, list[str]], bool]] = {}

    def _lookup_augment(aug_name: str) -> tuple[dict[str, list[str]], bool]:
        if aug_name not in aug_cache:
            eff_map: dict[str, list[str]] = {}
            overwritable = True
            for h in ks.inspect_augment(aug_name, limit=6):
                if h.name.lower() == aug_name.lower():
                    eff_map = {
                        str(k): [str(x) for x in v] for k, v in (h.slot_effects or {}).items()
                    }
                    overwritable = h.can_overwrite_in_socket and (not h.is_socket_bound)
                    break
            aug_cache[aug_name] = (eff_map, overwritable)
        return aug_cache[aug_name]

    def _augment_slot_effect(
        aug_name: str, slot_keys: tuple[str, ...], fallback_line: str
    ) -> tuple[str, dict[str, float], dict[str, int]]:
        eff_map, _ = _lookup_augment(aug_name)
        chosen_line = fallback_line
        for sk in slot_keys:
            vals = eff_map.get(sk)
            if vals:
                chosen_line = str(vals[0])
                break
        r_g, a_g = _parse_stat_gains(chosen_line)
        return chosen_line, r_g, a_g

    armour_slots = {"Body Armour", "Helmet", "Gloves", "Boots"}
    weapon_slots = {"Weapon 1", "Weapon 2"}

    # Catalog socket inventory across equipped items (preserving locked & non-surplus gap runes)
    slot_inventory: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        s_name = str(it.get("slot") or "")
        raw_s_cnt = int(it.get("runeSockets") or 0)
        if raw_s_cnt <= 0:
            continue
        item_type = str(it.get("type") or "").lower()
        item_title = str(it.get("name") or it.get("baseName") or s_name)
        if s_name in armour_slots:
            cat = "armour"
            effect_keys: tuple[str, ...] = (s_name, "Armour", "All")
        elif s_name in weapon_slots:
            if "shield" in item_type:
                cat = "shield"
                effect_keys = ("Shield", "Armour", "All")
            elif "focus" in item_type:
                cat = "focus"
                effect_keys = ("Focus", "Armour", "All")
            else:
                cat = "weapon"
                effect_keys = ("Martial Weapon", "Wand or Staff", "All")
        else:
            continue

        equipped_runes = [str(r) for r in (it.get("runes") or []) if r]
        locked_runes: list[str] = []
        preserved_runes: list[str] = []
        replaceable_runes: list[str] = []

        for r_name in equipped_runes:
            eff_map, overwritable = _lookup_augment(r_name)
            if not overwritable:
                locked_runes.append(r_name)
                continue
            # Check if this overwriteable rune is actively holding up a needed resist or attribute
            mod_text = ""
            for ek in effect_keys:
                if eff_map.get(ek):
                    mod_text = "; ".join(eff_map[ek])
                    break
            r_g, a_g = _parse_stat_gains(mod_text)
            protects_stat = False
            for rk, rv in r_g.items():
                if rk == "chaos" and stats.chaos_immune:
                    continue
                target_r = target_chaos_resist if rk == "chaos" else target_ele_resist
                if eff_res_before.get(rk, 0.0) - rv < target_r:
                    protects_stat = True
                    break
            if not protects_stat:
                attr_have = {"str": stats.str_total, "dex": stats.dex_total, "int": stats.int_total}
                attr_req = {"str": stats.req_str, "dex": stats.req_dex, "int": stats.req_int}
                for ak, av in a_g.items():
                    if attr_req[ak] > 0 and (attr_have[ak] - av) < (attr_req[ak] + attr_buffer):
                        protects_stat = True
                        break
            if protects_stat:
                preserved_runes.append(r_name)
            else:
                replaceable_runes.append(r_name)

        if locked_runes:
            notes.append(
                f"Preserved socket-bound augment(s) on {item_title} ({s_name}): "
                f"{', '.join(locked_runes)}."
            )

        empty_cnt = max(0, raw_s_cnt - len(equipped_runes))
        free_cnt = empty_cnt + len(replaceable_runes)
        if free_cnt <= 0:
            continue

        slot_inventory.append(
            {
                "slot": s_name,
                "title": item_title,
                "cat": cat,
                "raw": str(it["raw"]) if it.get("raw") else "",
                "locked": locked_runes,
                "preserved": preserved_runes,
                "replaceable": replaceable_runes,
                "empty_cnt": empty_cnt,
                "free_cnt": free_cnt,
                "new_runes": [],
            }
        )

    # Order Armour/Shield/Focus sockets before Weapon sockets so resists consume armour sockets
    # and attributes can spill into weapon sockets ("All" slot effect).
    armour_inv = [e for e in slot_inventory if e["cat"] in ("armour", "shield", "focus")]
    weapon_inv = [e for e in slot_inventory if e["cat"] == "weapon"]

    rune_step_start_idx = len(steps)

    def _pick_attr_rune(
        attr_key: str, needed: int
    ) -> tuple[str, str, dict[str, float], dict[str, int]]:
        greater_spec, perfect_spec = _ATTR_RUNE_SPECS[attr_key]
        if needed > greater_spec[1]:
            r_name, _val, fallback = perfect_spec
        else:
            r_name, _val, fallback = greater_spec
        line, r_g, a_g = _augment_slot_effect(r_name, ("All", "Armour"), fallback)
        if not a_g:
            a_g = {attr_key: perfect_spec[1] if needed > greater_spec[1] else greater_spec[1]}
        return r_name, line, r_g, a_g

    if _any_remaining_gap(rem_res, rem_attr):
        # Pass 2A: Elemental resists + Chaos resist on Armour/Shield/Focus sockets
        for entry in armour_inv:
            while entry["free_cnt"] > 0 and any(
                rem_res[k] > 0.0 for k in ("fire", "cold", "lightning")
            ):
                # Always pick the largest remaining elemental resist gap
                ele_key, r_name, fallback_val, fallback_line = max(
                    _ELE_RUNE_SPECS, key=lambda spec: rem_res[spec[0]]
                )
                if rem_res[ele_key] <= 0.0:
                    break
                mod_line, r_g, a_g = _augment_slot_effect(r_name, ("Armour",), fallback_line)
                if not r_g:
                    r_g = {ele_key: fallback_val}
                entry["new_runes"].append((r_name, mod_line, r_g, a_g))
                entry["free_cnt"] -= 1
                _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)

            while entry["free_cnt"] > 0 and (not stats.chaos_immune) and rem_res["chaos"] > 0.0:
                r_name = "Soul Core of Tacati"
                mod_line, r_g, a_g = _augment_slot_effect(
                    r_name, ("Armour",), "+13% to Chaos Resistance"
                )
                if not r_g:
                    r_g = {"chaos": 13.0}
                entry["new_runes"].append((r_name, mod_line, r_g, a_g))
                entry["free_cnt"] -= 1
                _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)

        # Pass 2B: Attribute runes on Weapon sockets first (to spare Armour sockets if needed),
        # then any remaining Armour/Shield/Focus sockets.
        for entry in [*weapon_inv, *armour_inv]:
            while entry["free_cnt"] > 0 and any(v > 0 for v in rem_attr.values()):
                attr_key = max(("str", "dex", "int"), key=lambda k: rem_attr[k])
                needed = rem_attr[attr_key]
                if needed <= 0:
                    break
                r_name, mod_line, r_g, a_g = _pick_attr_rune(attr_key, needed)
                entry["new_runes"].append((r_name, mod_line, r_g, a_g))
                entry["free_cnt"] -= 1
                _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)

    modified_equip: dict[str, str] = {}
    for entry in slot_inventory:
        chosen_list = entry["new_runes"]
        if not chosen_list:
            continue
        k_new = len(chosen_list)
        overwritten_cnt = max(0, k_new - entry["empty_cnt"])
        untouched_replaceable = entry["replaceable"][overwritten_cnt:]
        keep_runes = [*entry["locked"], *entry["preserved"], *untouched_replaceable]
        new_rune_names = [x[0] for x in chosen_list]
        if entry["raw"]:
            modified_equip[entry["slot"]] = _rewrite_item_runes(
                entry["raw"], keep_runes, new_rune_names
            )

        # Aggregate counts per augment on this item slot for clean reporting
        counts: dict[str, int] = {}
        line_by_rune: dict[str, str] = {}
        agg_rg: dict[str, float] = {}
        agg_ag: dict[str, int] = {}
        for r_name, mod_line, r_g, a_g in chosen_list:
            counts[r_name] = counts.get(r_name, 0) + 1
            line_by_rune[r_name] = mod_line
            for rk, rv in r_g.items():
                agg_rg[rk] = agg_rg.get(rk, 0.0) + rv
            for ak, av in a_g.items():
                agg_ag[ak] = agg_ag.get(ak, 0) + av

        rune_summary = ", ".join(f"{cnt}x {rn} ({line_by_rune[rn]})" for rn, cnt in counts.items())
        steps.append(
            GapFixStep(
                stage="rune_swaps",
                category=_step_category(agg_rg, agg_ag),
                action=f"Socket {rune_summary} into {entry['title']} ({entry['slot']})",
                slot_or_target=f"{entry['slot']} ({entry['title']})",
                gains=_combine_gains(agg_rg, agg_ag),
                cost_summary=f"{k_new} overwriteable socket(s) (standard 0.5.5 Rune/Soul Core)",
                verified_in_pob=False,
            )
        )

    # PoB2 scratch-slot verification for Stage 2 rune swaps
    if verify_in_pob and modified_equip:
        try:
            with service._scratch_slot(slot, prefix="fixgaps", restore_slot=slot) as tmp:
                for equipment_slot, item_text in modified_equip.items():
                    service.bridge.call(
                        "equip_item",
                        {
                            "slot": tmp,
                            "targetSlot": equipment_slot,
                            "itemText": item_text,
                        },
                    )
                after_stats = service.get_stats(slot=tmp)
                after_raw: Mapping[str, Any] = {}
                if target_ele_resist > 75.0 or target_chaos_resist > 75.0:
                    after_sum = service.bridge.call(
                        "get_build_summary", {"slot": tmp, "includeItemRaw": False}
                    )
                    after_raw = after_sum.get("stats") or {}

            pob_verified = True
            for step in steps[rune_step_start_idx:]:
                if step.stage == "rune_swaps":
                    step.verified_in_pob = True

            eff_after = _effective_resistances(after_stats, after_raw)
            pob_res_after = {
                "fire": round(after_stats.fire_resist, 1),
                "cold": round(after_stats.cold_resist, 1),
                "lightning": round(after_stats.lightning_resist, 1),
                "chaos": round(after_stats.chaos_resist, 1),
            }
            pob_attr_after = {
                "str": int(after_stats.str_total),
                "dex": int(after_stats.dex_total),
                "int": int(after_stats.int_total),
            }

            # Reconcile remaining deficits with exact PoB2 post-rune deltas + Stage 1 quests
            for rk, target_val in (
                ("fire", target_ele_resist),
                ("cold", target_ele_resist),
                ("lightning", target_ele_resist),
                ("chaos", target_chaos_resist),
            ):
                if rk == "chaos" and after_stats.chaos_immune:
                    rem_res[rk] = 0.0
                else:
                    rem_res[rk] = round(
                        max(0.0, target_val - eff_after[rk] - stage1_res_gains.get(rk, 0.0)), 1
                    )
            buf = max(0, int(attr_buffer))
            for ak, have_after, req_after in (
                ("str", after_stats.str_total, after_stats.req_str),
                ("dex", after_stats.dex_total, after_stats.req_dex),
                ("int", after_stats.int_total, after_stats.req_int),
            ):
                if req_after > 0:
                    rem_attr[ak] = max(
                        0, req_after + buf - have_after - stage1_attr_gains.get(ak, 0)
                    )
                else:
                    rem_attr[ak] = 0
        except Exception as exc:
            notes.append(f"PoB2 rune swap verification skipped: {exc}")

    # ------------------------------------------------------------------
    # Stage 3: Jewellery 20% Catalysts (Ring 1, Ring 2, Amulet)
    # ------------------------------------------------------------------
    if _any_remaining_gap(rem_res, rem_attr):
        jewellery_slots = ("Ring 1", "Ring 2", "Amulet")
        items_by_slot = {str(it.get("slot") or ""): it for it in items if isinstance(it, Mapping)}
        for j_slot in jewellery_slots:
            if not _any_remaining_gap(rem_res, rem_attr):
                break
            it = items_by_slot.get(j_slot)
            if not it:
                continue
            raw_text = str(it.get("raw") or "")
            if not raw_text:
                continue
            existing_q, existing_cat, unmod = _parse_jewellery_catalyst_state(raw_text)
            if bool(it.get("corrupted")) or unmod:
                continue
            mod_lines = _extract_scalable_jewellery_lines(raw_text)
            if not mod_lines:
                continue

            best_cat_name: str | None = None
            best_cat_kind: str | None = None
            best_score = 0.0
            best_rg: dict[str, float] = {}
            best_ag: dict[str, int] = {}

            for cat_name, cat_kind, trigger_keys in _CATALYST_SPECS:
                if cat_kind == "chaos" and stats.chaos_immune:
                    continue
                r_g, a_g = _compute_catalyst_gain(
                    mod_lines,
                    catalyst_kind=cat_kind,
                    trigger_keys=trigger_keys,
                    existing_quality=existing_q,
                    existing_catalyst=existing_cat,
                )
                if stats.chaos_immune:
                    r_g.pop("chaos", None)
                sc = _score_coverage(r_g, a_g, rem_res, rem_attr)
                if sc > best_score:
                    best_score = sc
                    best_cat_name = cat_name
                    best_cat_kind = cat_kind
                    best_rg = r_g
                    best_ag = a_g

            if best_cat_name is not None and best_score > 0:
                item_title = str(it.get("name") or it.get("baseName") or j_slot)
                _apply_gains_to_remaining(best_rg, best_ag, rem_res, rem_attr)
                replace_note = (
                    f" (replaces existing {existing_q}% {existing_cat} quality)"
                    if existing_q > 0 and existing_cat and existing_cat != best_cat_kind
                    else (f" (top up from {existing_q}% to 20%)" if existing_q > 0 else "")
                )
                steps.append(
                    GapFixStep(
                        stage="jewellery_catalysts",
                        category=_step_category(best_rg, best_ag),
                        action=(
                            f"Apply {best_cat_name} to 20% Quality on {item_title} ({j_slot})"
                            f"{replace_note}"
                        ),
                        slot_or_target=f"{j_slot} ({item_title})",
                        gains=_combine_gains(best_rg, best_ag),
                        cost_summary=f"20x {best_cat_name} (no gear replacement)",
                        verified_in_pob=False,
                    )
                )

    # ------------------------------------------------------------------
    # Stage 4: Passive tree node fallback within `max_passive_points`
    # ------------------------------------------------------------------
    if _any_remaining_gap(rem_res, rem_attr) and max_passive_points > 0:
        points_left = int(max_passive_points)
        gold_est = estimate_poe2_gold_respec(stats.level)
        used_node_ids: set[int] = set()

        # Rank remaining gaps (prioritizing uncapped ele resists -> unmet attrs -> chaos resist)
        deficit_priorities: list[tuple[float, str]] = []
        for k in ("fire", "cold", "lightning"):
            if rem_res[k] > 0.0:
                deficit_priorities.append((rem_res[k] * 1.2, k))
        for k in ("str", "dex", "int"):
            if rem_attr[k] > 0:
                deficit_priorities.append((float(rem_attr[k]) * 1.4, k))
        if (not stats.chaos_immune) and rem_res["chaos"] > 0.0:
            deficit_priorities.append((rem_res["chaos"] * 0.9, "chaos"))
        deficit_priorities.sort(key=lambda x: x[0], reverse=True)

        for _, gap_key in deficit_priorities[:2]:
            if points_left <= 0 or not _any_remaining_gap(rem_res, rem_attr):
                break
            if gap_key in rem_res and rem_res[gap_key] <= 0.0:
                continue
            if gap_key in rem_attr and rem_attr[gap_key] <= 0:
                continue

            query = _PASSIVE_QUERY_BY_KEY[gap_key]
            try:
                tree_report = search_passive_tree(
                    service,
                    query,
                    slot=slot,
                    max_path_dist=points_left,
                    top_n=5,
                )
            except Exception as exc:
                notes.append(f"Passive tree search for '{query}' skipped: {exc}")
                continue

            ranked_nodes: list[tuple[int, float, Any, dict[str, float], dict[str, int]]] = []
            for node in tree_report.matches:
                if node.node_id in used_node_ids:
                    continue
                if node.path_dist is None or node.path_dist <= 0 or node.path_dist > points_left:
                    continue
                r_g, a_g = _parse_stat_gains("\n".join(node.stats))
                if stats.chaos_immune:
                    r_g.pop("chaos", None)
                cov = _score_coverage(r_g, a_g, rem_res, rem_attr)
                if cov > 0:
                    # Prefer lowest point cost, then highest gap coverage per point
                    ranked_nodes.append((node.path_dist, -(cov / node.path_dist), node, r_g, a_g))

            ranked_nodes.sort(key=lambda item: (item[0], item[1]))
            for p_dist, _, node, r_g, a_g in ranked_nodes:
                if p_dist > points_left:
                    continue
                if _score_coverage(r_g, a_g, rem_res, rem_attr) <= 0:
                    continue
                used_node_ids.add(node.node_id)
                points_left -= p_dist
                _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)
                respec_gold = p_dist * gold_est.gold_per_passive_point
                stat_preview = "; ".join(node.stats[:3])
                steps.append(
                    GapFixStep(
                        stage="passive_nodes",
                        category=_step_category(r_g, a_g),
                        action=f"Allocate '{node.name}' ({p_dist} pt(s)): {stat_preview}",
                        slot_or_target=f"Passive #{node.node_id} ({node.name})",
                        gains=_combine_gains(r_g, a_g),
                        cost_summary=(
                            f"{p_dist} passive point(s) (0 Gold if unspent; "
                            f"{respec_gold:,} Gold to respec at Lv{stats.level})"
                        ),
                        verified_in_pob=False,
                    )
                )
                break

    # ------------------------------------------------------------------
    # Stage 5: Finalize remaining deficits & concise gear recommendations
    # ------------------------------------------------------------------
    deficits_after = _build_deficits(rem_res, rem_attr)
    all_resolved = not deficits_after.has_any_gap()
    next_gear_recs: list[str] = []

    if not all_resolved:
        ele_rem = [
            f"{k.title()} (-{rem_res[k]:g}%)"
            for k in ("fire", "cold", "lightning")
            if rem_res[k] > 0.0
        ]
        if ele_rem:
            next_gear_recs.append(
                f"Still uncapped on Elemental Resistances ({', '.join(ele_rem)}): upgrade a "
                "Ring, Boots, Belt, or Gloves suffix or add an Artificer's Orb socket on "
                "unsocketed Armour."
            )
        if (not stats.chaos_immune) and rem_res["chaos"] > 0.0:
            next_gear_recs.append(
                f"Still short {rem_res['chaos']:g}% Chaos Resistance: swap to an Amethyst Ring "
                "base, add a Chaos Resistance suffix on Ring/Belt/Helmet, or add another "
                "Soul Core of Tacati (+13%)."
            )
        attr_rem = [
            f"{k.upper()} (-{rem_attr[k]})" for k in ("str", "dex", "int") if rem_attr[k] > 0
        ]
        if attr_rem:
            next_gear_recs.append(
                f"Still short on Attributes ({', '.join(attr_rem)}): reroll small +5 travel "
                "attribute nodes on the passive tree (0.5.5 Gold respec), roll Strength/Dexterity/"
                "Intelligence or All Attributes on Amulet/Rings/Gloves, or upgrade to Perfect "
                "Robust/Adept/Resolve Runes (+15)."
            )

    return GapFixReport(
        slot_name=slot,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
        chaos_immune=stats.chaos_immune,
        deficits_before=deficits_before,
        deficits_after=deficits_after,
        all_gaps_resolved=all_resolved,
        pob_verified=pob_verified,
        pob_verified_resists_after=pob_res_after,
        pob_verified_attributes_after=pob_attr_after,
        steps=steps,
        next_gear_recommendations=next_gear_recs,
        notes=notes,
    )
