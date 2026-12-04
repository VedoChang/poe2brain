# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from poe2brain.config import get_gamedata_db_path as get_gamedata_db_path
from poe2brain.crafting.pool_catalog import (
    _RANGE_OR_NUM_TOKEN_RE as _RANGE_OR_NUM_TOKEN_RE,
)
from poe2brain.crafting.pool_catalog import (
    MARK_OF_ABYSS_MOD_ID as MARK_OF_ABYSS_MOD_ID,
)
from poe2brain.crafting.pool_catalog import (
    POB_CLASS_TO_SLUG_PREFIX as POB_CLASS_TO_SLUG_PREFIX,
)
from poe2brain.crafting.pool_catalog import (
    BaseItemEntry as BaseItemEntry,
)
from poe2brain.crafting.pool_catalog import (
    CraftingMod as CraftingMod,
)
from poe2brain.crafting.pool_catalog import (
    CraftingState as CraftingState,
)
from poe2brain.crafting.pool_catalog import (
    LeverEntry as LeverEntry,
)
from poe2brain.crafting.pool_catalog import (
    ModEntry as ModEntry,
)
from poe2brain.crafting.pool_catalog import (
    PoolCatalog as PoolCatalog,
)
from poe2brain.crafting.pool_catalog import (
    PoolEvalResult as PoolEvalResult,
)
from poe2brain.crafting.pool_catalog import (
    RemovedLeverError as RemovedLeverError,
)
from poe2brain.crafting.pool_catalog import (
    TargetSpec as TargetSpec,
)
from poe2brain.crafting.pool_catalog import (
    _extract_all_roll_bounds as _extract_all_roll_bounds,
)
from poe2brain.crafting.pool_catalog import (
    _extract_primary_roll_bounds as _extract_primary_roll_bounds,
)
from poe2brain.crafting.pool_catalog import (
    _norm_key as _norm_key,
)
from poe2brain.crafting.pool_catalog import (
    _strip_numbers_to_pattern as _strip_numbers_to_pattern,
)
from poe2brain.crafting.pool_catalog import (
    base_matches_target_class as base_matches_target_class,
)
from poe2brain.models.common import AffixSide as AffixSide
from poe2brain.models.crafting import ModTierSpec as ModTierSpec
from poe2brain.models.items import (
    ItemRarity as ItemRarity,
)
from poe2brain.models.items import (
    ModDomain as ModDomain,
)
from poe2brain.models.items import (
    ParsedItem as ParsedItem,
)

__all__ = [
    "ActionTransitionKernel",
    "AffixSide",
    "BaseItemEntry",
    "CraftingMod",
    "CraftingState",
    "ItemRarity",
    "LegalActionSpec",
    "LeverEntry",
    "MARK_OF_ABYSS_MOD_ID",
    "ModDomain",
    "ModEntry",
    "ModPoolEngine",
    "ModTierSpec",
    "OperatorKind",
    "OperatorSpec",
    "POB_CLASS_TO_SLUG_PREFIX",
    "ParsedItem",
    "PoolCatalog",
    "PoolEvalResult",
    "RemovedLeverError",
    "TargetSpec",
    "base_matches_target_class",
    "exact_three_choice_unveil_prob",
    "exact_two_draw_hypergeometric_prob",
    "get_gamedata_db_path",
]


class OperatorKind(StrEnum):
    TRANSMUTE = "transmute"
    AUGMENT = "augment"
    ALCHEMY = "alchemy"
    REGAL = "regal"
    EXALT = "exalt"
    ANNUL = "annul"
    CHAOS = "chaos"
    REGULAR_ESSENCE = "regular_essence"
    PERFECT_ESSENCE_OR_ALLOY = "perfect_essence_or_alloy"
    FRACTURE = "fracture"
    DESECRATION_BONE = "desecration_bone"


@dataclass(frozen=True, slots=True)
class OperatorSpec:
    lever: LeverEntry
    kind: OperatorKind
    allowed_rarities: tuple[ItemRarity, ...]
    next_rarity: ItemRarity | None
    min_mod_level: int
    max_item_level: int | None
    compatible_omens: tuple[str, ...]
    wipes_mods: bool = False
    is_deterministic_forced: bool = False


@dataclass(frozen=True, slots=True)
class LegalActionSpec:
    lever_name: str
    omens: tuple[str, ...] = ()
    is_recovery: bool = False


@dataclass(frozen=True, slots=True)
class _OmenFlags:
    side_con: AffixSide | None = None
    boss_con: str | None = None
    has_whittling: bool = False
    has_light: bool = False
    has_echoes: bool = False
    has_catalysing: bool = False
    has_greater_exalt: bool = False
    has_greater_annul: bool = False


def exact_three_choice_unveil_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
) -> float:
    """Exact probability that >=1 of 3 without-replacement weighted draws hits `target_mod_ids`."""
    total_w = 0
    hit_w = 0
    n_miss = 0
    miss_counts: dict[int, int] = {}
    for m, w in eligible:
        if w <= 0:
            continue
        total_w += w
        if m.mod_id in target_mod_ids:
            hit_w += w
        else:
            n_miss += 1
            miss_counts[w] = miss_counts.get(w, 0) + 1
    if total_w <= 0 or hit_w <= 0:
        return 0.0
    if n_miss < 3:
        return 1.0

    miss_w_sum = total_w - hit_w
    weight_counts = list(miss_counts.items())
    n_g = len(weight_counts)
    p_all_three_miss = 0.0
    for i in range(n_g):
        wi, ci = weight_counts[i]
        rem1 = total_w - wi
        if rem1 <= 0:
            continue
        p1 = (ci * wi) / total_w
        inner = 0.0
        if ci >= 2:
            rem2 = rem1 - wi
            rem_miss_w = miss_w_sum - 2 * wi
            if rem2 > 0 and rem_miss_w > 0:
                inner += (((ci - 1) * wi) / rem1) * (rem_miss_w / rem2)
        for j in range(n_g):
            if i == j:
                continue
            wj, cj = weight_counts[j]
            rem2 = rem1 - wj
            rem_miss_w = miss_w_sum - wi - wj
            if rem2 > 0 and rem_miss_w > 0:
                inner += ((cj * wj) / rem1) * (rem_miss_w / rem2)
        p_all_three_miss += p1 * inner

    return max(0.0, min(1.0, 1.0 - p_all_three_miss))


def _exact_k_family_draw_hit_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
    k: int,
) -> float:
    """Exact without-replacement hit probability in `k` family-exclusive draws."""
    if k <= 0 or not eligible:
        return 0.0

    fam_tot: dict[str, int] = {}
    fam_hit: dict[str, int] = {}
    for m, w in eligible:
        if w <= 0:
            continue
        fam_tot[m.family_id] = fam_tot.get(m.family_id, 0) + w
        if m.mod_id in target_mod_ids:
            fam_hit[m.family_id] = fam_hit.get(m.family_id, 0) + w

    total_w = sum(fam_tot.values())
    total_hit = sum(fam_hit.values())
    if total_w <= 0 or total_hit <= 0:
        return 0.0
    if k == 1:
        return min(1.0, total_hit / total_w)

    fams = list(fam_tot.keys())
    w_list = [fam_tot[f] for f in fams]
    m_list = [fam_tot[f] - fam_hit.get(f, 0) for f in fams]
    miss_total = sum(m_list)
    if miss_total <= 0:
        return 1.0

    if k == 2:
        p_all_miss = 0.0
        for i, wi in enumerate(w_list):
            mi = m_list[i]
            if mi <= 0:
                continue
            rem1 = total_w - wi
            if rem1 <= 0:
                p_all_miss += mi / total_w
                continue
            rem_miss = miss_total - mi
            if rem_miss > 0:
                p_all_miss += (mi / total_w) * (rem_miss / rem1)
        return max(0.0, min(1.0, 1.0 - p_all_miss))

    # k == 3 (used for Sinistral / Dextral Alchemy max 3 prefixes or 3 suffixes)
    p_all_miss = 0.0
    n_f = len(fams)
    for i in range(n_f):
        mi = m_list[i]
        if mi <= 0:
            continue
        wi = w_list[i]
        rem1 = total_w - wi
        if rem1 <= 0:
            p_all_miss += mi / total_w
            continue
        p1 = mi / total_w
        inner = 0.0
        for j in range(n_f):
            if i == j:
                continue
            mj = m_list[j]
            if mj <= 0:
                continue
            wj = w_list[j]
            rem2 = rem1 - wj
            if rem2 <= 0:
                inner += mj / rem1
                continue
            rem_miss2 = miss_total - mi - mj
            if rem_miss2 > 0:
                inner += (mj / rem1) * (rem_miss2 / rem2)
        p_all_miss += p1 * inner
    return max(0.0, min(1.0, 1.0 - p_all_miss))


def exact_two_draw_hypergeometric_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
    *,
    open_prefixes: int,
    open_suffixes: int,
    base_effective_tags: set[str] | None = None,
    tag_filter_fn: Any | None = None,
) -> float:
    """Exact probability that >=1 of 2 draws without replacement hits `target_mod_ids`.

    Accounts for family mutual exclusion, prefix/suffix slot saturation (e.g. rolling
    the last open prefix forces draw 2 onto suffixes), and dynamic `adds_tags` filtering.
    """
    if not eligible:
        return 0.0
    total_w = sum(w for _, w in eligible if w > 0)
    if total_w <= 0:
        return 0.0
    hit_w = sum(w for m, w in eligible if w > 0 and m.mod_id in target_mod_ids)
    if hit_w <= 0:
        return 0.0

    p1 = hit_w / total_w
    if open_prefixes + open_suffixes <= 1 or p1 >= 1.0:
        return min(1.0, p1)

    # Group miss weight by (affix_side, families, adds_tags) so draw-2 conditioning is exact
    groups: dict[tuple[AffixSide, tuple[str, ...], tuple[str, ...]], int] = {}
    for m, w in eligible:
        if w <= 0 or m.mod_id in target_mod_ids:
            continue
        key = (m.affix_side, m.families, m.adds_tags)
        groups[key] = groups.get(key, 0) + w

    p_hit = p1
    base_tags = base_effective_tags or set()

    # Pre-aggregate per-side totals and per-family totals for O(1) standard updates
    w_prefix = sum(w for m, w in eligible if w > 0 and m.affix_side == AffixSide.PREFIX)
    h_prefix = sum(
        w
        for m, w in eligible
        if w > 0 and m.affix_side == AffixSide.PREFIX and m.mod_id in target_mod_ids
    )
    w_suffix = total_w - w_prefix
    h_suffix = hit_w - h_prefix

    single_fam_w: dict[str, int] = {}
    single_fam_h: dict[str, int] = {}
    single_fam_p_w: dict[str, int] = {}
    single_fam_p_h: dict[str, int] = {}
    single_fam_s_w: dict[str, int] = {}
    single_fam_s_h: dict[str, int] = {}
    for m, w in eligible:
        if w <= 0:
            continue
        is_hit = m.mod_id in target_mod_ids
        is_p = m.affix_side == AffixSide.PREFIX
        for f in m.families:
            single_fam_w[f] = single_fam_w.get(f, 0) + w
            if is_hit:
                single_fam_h[f] = single_fam_h.get(f, 0) + w
            if is_p:
                single_fam_p_w[f] = single_fam_p_w.get(f, 0) + w
                if is_hit:
                    single_fam_p_h[f] = single_fam_p_h.get(f, 0) + w
            else:
                single_fam_s_w[f] = single_fam_s_w.get(f, 0) + w
                if is_hit:
                    single_fam_s_h[f] = single_fam_s_h.get(f, 0) + w

    for (side, fams, adds_tags), miss_w in groups.items():
        next_open_p = open_prefixes - (1 if side == AffixSide.PREFIX else 0)
        next_open_s = open_suffixes - (1 if side == AffixSide.SUFFIX else 0)
        if next_open_p <= 0 and next_open_s <= 0:
            continue

        if adds_tags and tag_filter_fn is not None:
            eff2 = base_tags | set(adds_tags)
            fam_set = set(fams)
            rem_tot = 0
            rem_hit = 0
            for m, w in eligible:
                if w <= 0:
                    continue
                if m.affix_side == AffixSide.PREFIX and next_open_p <= 0:
                    continue
                if m.affix_side == AffixSide.SUFFIX and next_open_s <= 0:
                    continue
                if fam_set.intersection(m.families):
                    continue
                if not tag_filter_fn(m, eff2):
                    continue
                rem_tot += w
                if m.mod_id in target_mod_ids:
                    rem_hit += w
        elif len(fams) == 1:
            f0 = fams[0]
            if next_open_p <= 0:
                rem_tot = w_suffix - single_fam_s_w.get(f0, 0)
                rem_hit = h_suffix - single_fam_s_h.get(f0, 0)
            elif next_open_s <= 0:
                rem_tot = w_prefix - single_fam_p_w.get(f0, 0)
                rem_hit = h_prefix - single_fam_p_h.get(f0, 0)
            else:
                rem_tot = total_w - single_fam_w.get(f0, 0)
                rem_hit = hit_w - single_fam_h.get(f0, 0)
        else:
            fam_set = set(fams)
            rem_tot = 0
            rem_hit = 0
            for m, w in eligible:
                if w <= 0:
                    continue
                if m.affix_side == AffixSide.PREFIX and next_open_p <= 0:
                    continue
                if m.affix_side == AffixSide.SUFFIX and next_open_s <= 0:
                    continue
                if fam_set.intersection(m.families):
                    continue
                rem_tot += w
                if m.mod_id in target_mod_ids:
                    rem_hit += w

        if rem_tot > 0 and rem_hit > 0:
            p_hit += (miss_w / total_w) * (rem_hit / rem_tot)

    return max(0.0, min(1.0, p_hit))


def _weighted_pick(pool: list[tuple[ModEntry, int]], rng: random.Random) -> ModEntry | None:
    tot = sum(w for _, w in pool)
    if tot <= 0:
        return None
    r = rng.uniform(0, tot)
    acc = 0.0
    for m, w in pool:
        acc += w
        if r <= acc:
            return m
    return pool[-1][0]


class ActionTransitionKernel:
    """Single declarative PoE2 0.5.5 crafting transition kernel backed by SQLite `crafting_levers`.

    Drives `evaluate_action()`, `sample_transition()`, and `enumerate_legal_actions()` from one
    operator table so probabilities, preconditions, and stochastic rollouts can never drift.
    """

    def __init__(self, engine: ModPoolEngine) -> None:
        self._engine = engine
        self._catalog = engine._catalog
        self._operators_by_id: dict[str, OperatorSpec] = {}
        self._operators_by_kind: dict[OperatorKind, list[OperatorSpec]] = {
            k: [] for k in OperatorKind
        }
        self._build_operator_table()

    def _build_operator_table(self) -> None:
        self._operators_by_id.clear()
        for lst in self._operators_by_kind.values():
            lst.clear()
        for lv in self._catalog.list_levers(active_only=True):
            spec = self._classify_lever(lv)
            if spec is not None:
                self._operators_by_id[lv.lever_id] = spec
                self._operators_by_kind[spec.kind].append(spec)

    @staticmethod
    def _classify_lever(lv: LeverEntry) -> OperatorSpec | None:
        floor = lv.min_mod_level_floor or 1
        lid = lv.lever_id
        if lv.category == "orb":
            if lid.endswith("transmutation"):
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.TRANSMUTE,
                    allowed_rarities=(ItemRarity.NORMAL,),
                    next_rarity=ItemRarity.MAGIC,
                    min_mod_level=floor,
                    max_item_level=lv.max_item_level,
                    compatible_omens=(),
                )
            if lid.endswith("augmentation"):
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.AUGMENT,
                    allowed_rarities=(ItemRarity.MAGIC,),
                    next_rarity=ItemRarity.MAGIC,
                    min_mod_level=floor,
                    max_item_level=lv.max_item_level,
                    compatible_omens=(),
                )
            if lid == "orb_of_alchemy":
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.ALCHEMY,
                    allowed_rarities=(ItemRarity.NORMAL, ItemRarity.MAGIC),
                    next_rarity=ItemRarity.RARE,
                    min_mod_level=floor,
                    max_item_level=lv.max_item_level,
                    compatible_omens=("omen_of_sinistral_alchemy", "omen_of_dextral_alchemy"),
                    wipes_mods=True,
                )
            if lid.endswith("regal_orb"):
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.REGAL,
                    allowed_rarities=(ItemRarity.MAGIC,),
                    next_rarity=ItemRarity.RARE,
                    min_mod_level=floor,
                    max_item_level=lv.max_item_level,
                    compatible_omens=(
                        "omen_of_sinistral_coronation",
                        "omen_of_dextral_coronation",
                    ),
                )
            if lid.endswith("exalted_orb"):
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.EXALT,
                    allowed_rarities=(ItemRarity.RARE,),
                    next_rarity=ItemRarity.RARE,
                    min_mod_level=floor,
                    max_item_level=lv.max_item_level,
                    compatible_omens=(
                        "omen_of_sinistral_exaltation",
                        "omen_of_dextral_exaltation",
                        "omen_of_greater_exaltation",
                        "omen_of_catalysing_exaltation",
                    ),
                )
            if lid == "orb_of_annulment":
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.ANNUL,
                    allowed_rarities=(ItemRarity.MAGIC, ItemRarity.RARE),
                    next_rarity=None,
                    min_mod_level=1,
                    max_item_level=lv.max_item_level,
                    compatible_omens=(
                        "omen_of_sinistral_annulment",
                        "omen_of_dextral_annulment",
                        "omen_of_light",
                        "omen_of_greater_annulment",
                    ),
                )
            if lid.endswith("chaos_orb"):
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.CHAOS,
                    allowed_rarities=(ItemRarity.RARE,),
                    next_rarity=ItemRarity.RARE,
                    min_mod_level=floor,
                    max_item_level=lv.max_item_level,
                    compatible_omens=(
                        "omen_of_whittling",
                        "omen_of_sinistral_erasure",
                        "omen_of_dextral_erasure",
                    ),
                )
            if lid == "fracturing_orb":
                return OperatorSpec(
                    lever=lv,
                    kind=OperatorKind.FRACTURE,
                    allowed_rarities=(ItemRarity.RARE,),
                    next_rarity=ItemRarity.RARE,
                    min_mod_level=1,
                    max_item_level=lv.max_item_level,
                    compatible_omens=(),
                )
        if lv.category == "essence":
            return OperatorSpec(
                lever=lv,
                kind=OperatorKind.REGULAR_ESSENCE,
                allowed_rarities=(ItemRarity.MAGIC,),
                next_rarity=ItemRarity.RARE,
                min_mod_level=1,
                max_item_level=lv.max_item_level,
                compatible_omens=(),
                is_deterministic_forced=True,
            )
        if lv.category in ("perfect_or_corrupted_essence", "alloy"):
            return OperatorSpec(
                lever=lv,
                kind=OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
                allowed_rarities=(ItemRarity.RARE,),
                next_rarity=ItemRarity.RARE,
                min_mod_level=1,
                max_item_level=lv.max_item_level,
                compatible_omens=(
                    "omen_of_sinistral_crystallisation",
                    "omen_of_dextral_crystallisation",
                ),
                is_deterministic_forced=True,
            )
        if lv.category == "bone":
            supports_boss = any(
                c in ("Weapon", "Amulet", "Ring", "Belt") for c in lv.target_classes
            )
            bone_omens: tuple[str, ...] = (
                "omen_of_sinistral_necromancy",
                "omen_of_dextral_necromancy",
                "omen_of_abyssal_echoes",
            )
            if supports_boss:
                bone_omens = (
                    *bone_omens,
                    "omen_of_the_liege",
                    "omen_of_the_blackblooded",
                    "omen_of_the_sovereign",
                )
            return OperatorSpec(
                lever=lv,
                kind=OperatorKind.DESECRATION_BONE,
                allowed_rarities=(ItemRarity.RARE,),
                next_rarity=ItemRarity.RARE,
                min_mod_level=floor,
                max_item_level=lv.max_item_level,
                compatible_omens=bone_omens,
            )
        return None

    def operator_for(self, lever: LeverEntry) -> OperatorSpec | None:
        return self._operators_by_id.get(lever.lever_id)

    def operators_of_kind(self, kind: OperatorKind) -> list[OperatorSpec]:
        return list(self._operators_by_kind.get(kind, ()))

    @staticmethod
    def parse_omen_flags(omen_entries: Sequence[LeverEntry]) -> _OmenFlags:
        side_con: AffixSide | None = None
        boss_con: str | None = None
        has_whittling = False
        has_light = False
        has_echoes = False
        has_catalysing = False
        has_greater_exalt = False
        has_greater_annul = False

        for om in omen_entries:
            if om.omen_side_constraint is not None:
                side_con = om.omen_side_constraint
            if om.omen_boss_constraint is not None:
                boss_con = om.omen_boss_constraint
            if om.lever_id == "omen_of_whittling":
                has_whittling = True
            elif om.lever_id == "omen_of_light":
                has_light = True
            elif om.lever_id == "omen_of_abyssal_echoes":
                has_echoes = True
            elif om.lever_id == "omen_of_catalysing_exaltation":
                has_catalysing = True
            elif om.lever_id == "omen_of_greater_exaltation":
                has_greater_exalt = True
            elif om.lever_id == "omen_of_greater_annulment":
                has_greater_annul = True

        return _OmenFlags(
            side_con=side_con,
            boss_con=boss_con,
            has_whittling=has_whittling,
            has_light=has_light,
            has_echoes=has_echoes,
            has_catalysing=has_catalysing,
            has_greater_exalt=has_greater_exalt,
            has_greater_annul=has_greater_annul,
        )

    @staticmethod
    def can_apply_forced_mod(
        state: CraftingState, forced: ModEntry, target_rarity: ItemRarity
    ) -> bool:
        """Single source of truth for forced Essence/Alloy open-slot + family checks."""
        if forced.affix_side == AffixSide.PREFIX and not state.has_open_prefix(target_rarity):
            return False
        if forced.affix_side == AffixSide.SUFFIX and not state.has_open_suffix(target_rarity):
            return False
        if any(f in state.blocked_families() for f in forced.families):
            return False
        return True

    @staticmethod
    def bone_needs_overwrite(state: CraftingState, side_con: AffixSide | None) -> bool:
        """Single source of truth for full-item / full-side Desecration overwrite checks."""
        if len(state.mods) >= (state.base.max_prefixes + state.base.max_suffixes):
            return True
        if side_con == AffixSide.PREFIX and not state.has_open_prefix(ItemRarity.RARE):
            return True
        if side_con == AffixSide.SUFFIX and not state.has_open_suffix(ItemRarity.RARE):
            return True
        return False

    def validate_preconditions(self, state: CraftingState, lever: LeverEntry) -> None:
        """Enforce ilvl caps and SQLite `target_classes` base-class guardrails identically."""
        if lever.max_item_level is not None and state.ilvl > lever.max_item_level:
            raise ValueError(
                f"{lever.name} has max item level {lever.max_item_level}, got ilvl={state.ilvl}"
            )
        if lever.category == "bone" and not self._catalog.lever_matches_base_class(
            state.base, lever
        ):
            match_bone = self._catalog.matching_bone_for_base(state.base, lever)
            if match_bone is not None:
                raise ValueError(
                    f"{lever.name} only applies to {', '.join(lever.target_classes)}, "
                    f"not {state.base.name} ({state.base.item_class}). "
                    f"Use {match_bone.name} instead."
                )
            raise ValueError(
                f"{lever.name} cannot be applied to {state.base.name} "
                f"({state.base.item_class}); Desecration Bones only apply to Equipment "
                f"(Jawbone: Weapons/Quivers, Rib: Armour/Shields/Foci, Collarbone: Jewellery)."
            )

    def _rarity_hint_for_mismatch(self, spec: OperatorSpec, state: CraftingState) -> str:
        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            if state.rarity == ItemRarity.RARE:
                return (
                    "Requires Magic item: in PoE2, Lesser/Normal/Greater Essences act as "
                    "targeted Regal Orbs (Magic -> Rare). On a Rare item, use a Perfect Essence, "
                    "Corrupted Essence, or Verisium Alloy instead (removes 1 random mod + adds "
                    "1 guaranteed mod; pair with Omen of Sinistral/Dextral Crystallisation)."
                )
            return (
                "Requires Magic item: in PoE2, Lesser/Normal/Greater Essences upgrade Magic -> "
                "Rare (apply an Orb of Transmutation to a Normal base first)."
            )
        if spec.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            if state.rarity == ItemRarity.MAGIC:
                return (
                    "Requires Rare item: in PoE2, Perfect/Corrupted Essences and Verisium Alloys "
                    "modify Rare items (remove 1 random mod + add 1 guaranteed mod). On a Magic "
                    "item, use a Lesser/Normal/Greater Essence or upgrade with a Regal Orb first."
                )
            return (
                "Requires Rare item: in PoE2, Perfect/Corrupted Essences and Verisium Alloys "
                "modify Rare items only (upgrade Normal -> Magic -> Rare or use Orb of Alchemy)."
            )
        req = "/".join(r.value.capitalize() for r in spec.allowed_rarities)
        return f"Requires {req} item"

    def _eval_alchemy_hit_prob(
        self,
        blank_rare: CraftingState,
        target_mod_ids: set[str],
        side_con: AffixSide | None,
    ) -> tuple[float, int, int, tuple[ModEntry, ...]]:
        """Exact/without-replacement 4-mod Rare hit probability for Orb of Alchemy."""
        max_p, max_s = blank_rare.max_slots_for_rarity(ItemRarity.RARE)
        elig_all = self._engine.eligible_pool(
            blank_rare,
            source_pool="normal",
            target_rarity=ItemRarity.RARE,
            side_constraint=None,
            min_mod_level=1,
        )
        elig_p = [(m, w) for m, w in elig_all if m.affix_side == AffixSide.PREFIX]
        elig_s = [(m, w) for m, w in elig_all if m.affix_side == AffixSide.SUFFIX]

        if side_con == AffixSide.PREFIX:
            n_p = min(4, max_p)
            n_s = max(0, 4 - n_p)
            p_p = _exact_k_family_draw_hit_prob(elig_p, target_mod_ids, n_p)
            p_s = _exact_k_family_draw_hit_prob(elig_s, target_mod_ids, n_s)
            prob = 1.0 - (1.0 - p_p) * (1.0 - p_s)
            tw = sum(w for _, w in elig_p) if n_s == 0 else sum(w for _, w in elig_all)
            hw = (
                sum(w for m, w in elig_p if m.mod_id in target_mod_ids)
                if n_s == 0
                else sum(w for m, w in elig_all if m.mod_id in target_mod_ids)
            )
            mt = tuple(
                m for m, _ in (elig_p if n_s == 0 else elig_all) if m.mod_id in target_mod_ids
            )
            return prob, tw, hw, mt

        if side_con == AffixSide.SUFFIX:
            n_s = min(4, max_s)
            n_p = max(0, 4 - n_s)
            p_s = _exact_k_family_draw_hit_prob(elig_s, target_mod_ids, n_s)
            p_p = _exact_k_family_draw_hit_prob(elig_p, target_mod_ids, n_p)
            prob = 1.0 - (1.0 - p_p) * (1.0 - p_s)
            tw = sum(w for _, w in elig_s) if n_p == 0 else sum(w for _, w in elig_all)
            hw = (
                sum(w for m, w in elig_s if m.mod_id in target_mod_ids)
                if n_p == 0
                else sum(w for m, w in elig_all if m.mod_id in target_mod_ids)
            )
            mt = tuple(
                m for m, _ in (elig_s if n_p == 0 else elig_all) if m.mod_id in target_mod_ids
            )
            return prob, tw, hw, mt

        # Plain 4-mod Orb of Alchemy respecting max_p / max_s slot saturation
        tw = sum(w for _, w in elig_all)
        hw = sum(w for m, w in elig_all if m.mod_id in target_mod_ids)
        mt = tuple(m for m, _ in elig_all if m.mod_id in target_mod_ids)
        if tw <= 0 or hw <= 0:
            return 0.0, tw, hw, mt

        def _side_stats(pool: list[tuple[ModEntry, int]]) -> tuple[float, float, float, float]:
            f_tot: dict[str, int] = {}
            f_hit: dict[str, int] = {}
            for m, w in pool:
                if w <= 0:
                    continue
                f_tot[m.family_id] = f_tot.get(m.family_id, 0) + w
                if m.mod_id in target_mod_ids:
                    f_hit[m.family_id] = f_hit.get(m.family_id, 0) + w
            w_sum = float(sum(f_tot.values()))
            m_sum = float(sum(f_tot[f] - f_hit.get(f, 0) for f in f_tot))
            if m_sum <= 0.0:
                return w_sum, 0.0, 0.0, 0.0
            # Size-biased expected total & miss family weight removed upon drawing a miss
            e_w_rem = sum((f_tot[f] - f_hit.get(f, 0)) * f_tot[f] for f in f_tot) / m_sum
            e_m_rem = sum((f_tot[f] - f_hit.get(f, 0)) ** 2 for f in f_tot) / m_sum
            return w_sum, m_sum, e_w_rem, e_m_rem

        w_p, m_p, ew_p, em_p = _side_stats(elig_p)
        w_s, m_s, ew_s, em_s = _side_stats(elig_s)

        dp: dict[tuple[int, int], float] = {(0, 0): 1.0}
        n_draws = min(4, max_p + max_s)
        for _ in range(n_draws):
            nxt_dp: dict[tuple[int, int], float] = {}
            for (pu, su), prob_miss_so_far in dp.items():
                if prob_miss_so_far <= 0.0:
                    continue
                rem_wp = max(0.0, w_p - pu * ew_p) if pu < max_p else 0.0
                rem_mp = max(0.0, min(rem_wp, m_p - pu * em_p)) if pu < max_p else 0.0
                rem_ws = max(0.0, w_s - su * ew_s) if su < max_s else 0.0
                rem_ms = max(0.0, min(rem_ws, m_s - su * em_s)) if su < max_s else 0.0
                denom = rem_wp + rem_ws
                if denom <= 0.0:
                    nxt_dp[(pu, su)] = nxt_dp.get((pu, su), 0.0) + prob_miss_so_far
                    continue
                if rem_mp > 0.0:
                    nxt_dp[(pu + 1, su)] = nxt_dp.get((pu + 1, su), 0.0) + prob_miss_so_far * (
                        rem_mp / denom
                    )
                if rem_ms > 0.0:
                    nxt_dp[(pu, su + 1)] = nxt_dp.get((pu, su + 1), 0.0) + prob_miss_so_far * (
                        rem_ms / denom
                    )
            dp = nxt_dp

        p_all_miss = sum(dp.values())
        return max(0.0, min(1.0, 1.0 - p_all_miss)), tw, hw, mt

    def evaluate_action(
        self,
        state: CraftingState,
        target_mod_ids: set[str],
        lever_name: str,
        omens: list[str] | None = None,
        *,
        protected_mod_ids: set[str] | None = None,
    ) -> PoolEvalResult:
        lever = self._catalog.resolve_lever(lever_name)
        omen_entries = tuple(self._catalog.resolve_lever(om) for om in (omens or []))
        protected = protected_mod_ids or set()
        self.validate_preconditions(state, lever)

        spec = self.operator_for(lever)
        if spec is None:
            return PoolEvalResult(
                lever, omen_entries, 0.0, 0.0, 0, 0, (), "Unsupported action state"
            )

        flags = self.parse_omen_flags(omen_entries)

        if state.rarity not in spec.allowed_rarities:
            return PoolEvalResult(
                lever,
                omen_entries,
                0.0,
                0.0,
                0,
                0,
                (),
                self._rarity_hint_for_mismatch(spec, state),
            )

        floor = spec.min_mod_level

        # 1. Pure additive orbs (Transmute, Augment, Regal, Exalt)
        if spec.kind in (
            OperatorKind.TRANSMUTE,
            OperatorKind.AUGMENT,
            OperatorKind.REGAL,
            OperatorKind.EXALT,
        ):
            next_rar = spec.next_rarity or state.rarity
            elig = self._engine.eligible_pool(
                state,
                source_pool="normal",
                target_rarity=next_rar,
                side_constraint=flags.side_con,
                min_mod_level=floor,
                use_catalyst=flags.has_catalysing,
            )
            tot_w = sum(w for _, w in elig)
            hits = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
            hit_w = sum(w for m, w in elig if m.mod_id in target_mod_ids)

            note_parts = [f"floor={floor}"]
            if flags.side_con is not None:
                note_parts.append(f"side={flags.side_con.value}")

            if spec.kind == OperatorKind.EXALT and flags.has_greater_exalt and tot_w > 0:
                max_p, max_s = state.max_slots_for_rarity(next_rar)
                open_p = max(0, max_p - state.prefix_count)
                open_s = max(0, max_s - state.suffix_count)
                if flags.side_con == AffixSide.PREFIX:
                    open_s = 0
                elif flags.side_con == AffixSide.SUFFIX:
                    open_p = 0
                p_hit = exact_two_draw_hypergeometric_prob(
                    elig,
                    target_mod_ids,
                    open_prefixes=open_p,
                    open_suffixes=open_s,
                    base_effective_tags=state.effective_tags(),
                    tag_filter_fn=self._engine._is_tag_eligible,
                )
                if open_p + open_s >= 2:
                    note_parts.append("2-mod hypergeometric (without replacement)")
                else:
                    note_parts.append("only 1 open slot remaining (adds 1 mod)")
            else:
                p_hit = (hit_w / tot_w) if tot_w > 0 else 0.0

            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=p_hit,
                collateral_remove_probability=0.0,
                eligible_pool_weight=tot_w,
                target_weight=hit_w,
                matching_tiers=hits,
                notes=", ".join(note_parts),
            )

        # 2. Orb of Alchemy (Normal OR Magic -> wiped 4-mod Rare, Patch 0.5)
        if spec.kind == OperatorKind.ALCHEMY:
            non_frac_protected = [
                m for m in state.mods if not m.fractured and m.mod_id in protected
            ]
            collat = 1.0 if (state.rarity == ItemRarity.MAGIC and non_frac_protected) else 0.0
            blank_rare = CraftingState(
                base=state.base,
                ilvl=state.ilvl,
                rarity=ItemRarity.RARE,
                mods=[m for m in state.mods if m.fractured],
                quality=state.quality,
                catalyst_tag=state.catalyst_tag,
            )
            p_hit, tw, hw, mt = self._eval_alchemy_hit_prob(
                blank_rare, target_mod_ids, flags.side_con
            )
            note = (
                "Patch 0.5 Magic->Rare wipe + 4-mod reforge"
                if state.rarity == ItemRarity.MAGIC
                else "4-mod Rare opener"
            )
            if flags.side_con == AffixSide.PREFIX:
                note += " (Sinistral: max prefixes)"
            elif flags.side_con == AffixSide.SUFFIX:
                note += " (Dextral: max suffixes)"
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=p_hit,
                collateral_remove_probability=collat,
                eligible_pool_weight=tw,
                target_weight=hw,
                matching_tiers=mt,
                notes=note,
            )

        # 3. Orb of Annulment (+ Sinistral / Dextral / Omen of Light / Greater Annulment)
        if spec.kind == OperatorKind.ANNUL:
            rem = self._engine._removable_indices(
                state, side_constraint=flags.side_con, only_desecrated=flags.has_light
            )
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")
            n_rem = len(rem)
            good_rem = sum(1 for idx in rem if state.mods[idx].mod_id not in protected)
            if flags.has_greater_annul and n_rem >= 2:
                # Probability both randomly removed mods are non-protected
                p_safe = (good_rem * max(0, good_rem - 1)) / (n_rem * (n_rem - 1))
                collat = 1.0 - p_safe
                return PoolEvalResult(
                    lever=lever,
                    omens=omen_entries,
                    hit_probability=p_safe,
                    collateral_remove_probability=collat,
                    eligible_pool_weight=n_rem,
                    target_weight=good_rem,
                    matching_tiers=(),
                    notes="Removes 2 non-protected mods"
                    + (" (Desecrated only)" if flags.has_light else ""),
                )
            collat = (n_rem - good_rem) / n_rem
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=good_rem / n_rem,
                collateral_remove_probability=collat,
                eligible_pool_weight=n_rem,
                target_weight=good_rem,
                matching_tiers=(),
                notes="Removes 1 non-protected mod"
                + (" (Desecrated only)" if flags.has_light else ""),
            )

        # 4. Chaos / Greater Chaos / Perfect Chaos (+ Whittling / Erasure)
        if spec.kind == OperatorKind.CHAOS:
            rem = self._engine._removable_indices(
                state, side_constraint=flags.side_con, whittling=flags.has_whittling
            )
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")

            total_hit_prob = 0.0
            collat_prob = 0.0
            last_tot_w = 0
            last_hit_w = 0
            matched_map: dict[str, ModEntry] = {}

            for idx in rem:
                p_rem = 1.0 / len(rem)
                if state.mods[idx].mod_id in protected:
                    collat_prob += p_rem
                    continue
                sub_state = state.clone()
                sub_state.mods.pop(idx)
                elig = self._engine.eligible_pool(
                    sub_state,
                    source_pool="normal",
                    target_rarity=ItemRarity.RARE,
                    min_mod_level=floor,
                )
                tot_w = sum(w for _, w in elig)
                hit_w = sum(w for m, w in elig if m.mod_id in target_mod_ids)
                for m, _ in elig:
                    if m.mod_id in target_mod_ids:
                        matched_map[m.mod_id] = m
                last_tot_w = tot_w
                last_hit_w = hit_w
                if tot_w > 0:
                    total_hit_prob += p_rem * (hit_w / tot_w)

            note_parts = [f"floor={floor}"]
            if flags.has_whittling:
                removed_lvls = sorted({state.mods[i].required_level for i in rem})
                sniped_desc = ", ".join(
                    f"{state.mods[i].stat_text.splitlines()[0]} "
                    f"(T{state.mods[i].display_tier}, req_lvl={state.mods[i].required_level})"
                    for i in rem
                )
                note_parts.append(
                    f"Whittling removes min_ilvl={removed_lvls[0]} ({len(rem)} tied: {sniped_desc})"
                )
            if flags.side_con:
                note_parts.append(f"Erasure side={flags.side_con.value}")

            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=total_hit_prob,
                collateral_remove_probability=collat_prob,
                eligible_pool_weight=last_tot_w,
                target_weight=last_hit_w,
                matching_tiers=tuple(matched_map.values()),
                notes=", ".join(note_parts),
            )

        # 5. Regular Essences (Lesser / Normal / Greater: Magic -> Rare)
        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            forced = self._catalog.lookup_forced_mod_entry(state.base, lever)
            if forced is None:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Not applicable to base"
                )
            if not self.can_apply_forced_mod(state, forced, ItemRarity.RARE):
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Mod family already present or side full",
                )
            is_hit = 1.0 if forced.mod_id in target_mod_ids else 0.0
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=is_hit,
                collateral_remove_probability=0.0,
                eligible_pool_weight=1,
                target_weight=int(is_hit),
                matching_tiers=(forced,) if is_hit else (),
                notes=f"Deterministic Magic->Rare: {forced.stat_text}",
            )

        # 6. Perfect / Corrupted Essences & Verisium Alloys (Rare remove-1 + forced-add-1)
        if spec.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            forced = self._catalog.lookup_forced_mod_entry(state.base, lever)
            if forced is None:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Not applicable to base"
                )
            rem = self._engine._removable_indices(state, side_constraint=flags.side_con)
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")

            valid_hits = 0
            collat = 0
            is_target_forced = (
                forced.mod_id in target_mod_ids or forced.mod_id == MARK_OF_ABYSS_MOD_ID
            )
            for idx in rem:
                if state.mods[idx].mod_id in protected:
                    collat += 1
                    continue
                sub = state.clone()
                sub.mods.pop(idx)
                if not self.can_apply_forced_mod(sub, forced, ItemRarity.RARE):
                    continue
                if is_target_forced:
                    valid_hits += 1

            p_hit = valid_hits / len(rem)
            side_label = flags.side_con.value if flags.side_con else "any"
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=p_hit if is_target_forced else 0.0,
                collateral_remove_probability=collat / len(rem),
                eligible_pool_weight=len(rem),
                target_weight=valid_hits,
                matching_tiers=(forced,) if valid_hits > 0 else (),
                notes=f"Removes 1 ({side_label}) + forces {forced.stat_text}",
            )

        # 7. Fracturing Orb (Rare >= 4 mods, unfractured)
        if spec.kind == OperatorKind.FRACTURE:
            if len(state.mods) < 4 or state.has_fractured:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Requires unfractured Rare item with >= 4 modifiers",
                )
            k = len(state.mods)
            hits_on_item = sum(1 for m in state.mods if m.mod_id in target_mod_ids)
            warns: tuple[str, ...] = ()
            note = f"1/{k} fracture lock odds"
            if k >= 5:
                warn_msg = (
                    f"Suboptimal Fracturing Orb on {k}-mod Rare ({100.0 / k:.1f}% lock odds "
                    f"vs 25.0% on a 4-mod Rare); consider annulling down to 4 mods first if safe."
                )
                warns = (warn_msg,)
                note = f"{note}; WARNING: {warn_msg}"
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=hits_on_item / k,
                collateral_remove_probability=0.0,
                eligible_pool_weight=k,
                target_weight=hits_on_item,
                matching_tiers=(),
                notes=note,
                warnings=warns,
            )

        # 8. Abyssal Desecration Bones (Jawbone / Rib / Collarbone)
        if spec.kind == OperatorKind.DESECRATION_BONE:
            if state.has_desecrated:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Item already has a Desecrated modifier (use Annul + Omen of Light first)",
                )

            pool_mode = "desecrated" if flags.boss_con else "desecrated_combined"

            def _eval_unveil_on(
                sub_st: CraftingState,
            ) -> tuple[float, int, int, tuple[ModEntry, ...]]:
                elig = self._engine.eligible_pool(
                    sub_st,
                    source_pool=pool_mode,
                    target_rarity=ItemRarity.RARE,
                    side_constraint=flags.side_con,
                    min_mod_level=floor,
                    boss_tag=flags.boss_con,
                )
                p3 = exact_three_choice_unveil_prob(elig, target_mod_ids)
                if flags.has_echoes:
                    p3 = 1.0 - (1.0 - p3) ** 2
                tw = sum(w for _, w in elig)
                hw = sum(w for m, w in elig if m.mod_id in target_mod_ids)
                mt = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
                return p3, tw, hw, mt

            if state.has_abyss_mark:
                sub = state.clone()
                sub.mods = [m for m in sub.mods if not m.is_abyss_mark]
                p_hit, tw, hw, mt = _eval_unveil_on(sub)
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    p_hit,
                    0.0,
                    tw,
                    hw,
                    mt,
                    "Replaces Mark of the Abyssal Lord + 3-choice Well of Souls unveil"
                    + (" + Echoes reroll" if flags.has_echoes else ""),
                )

            if self.bone_needs_overwrite(state, flags.side_con):
                rem = self._engine._removable_indices(state, side_constraint=flags.side_con)
                if not rem:
                    return PoolEvalResult(
                        lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods"
                    )
                p_acc = 0.0
                collat = 0.0
                tw_last, hw_last = 0, 0
                mt_last: tuple[ModEntry, ...] = ()
                for idx in rem:
                    if state.mods[idx].mod_id in protected:
                        collat += 1.0 / len(rem)
                        continue
                    sub = state.clone()
                    sub.mods.pop(idx)
                    p3, tw_last, hw_last, mt_last = _eval_unveil_on(sub)
                    p_acc += (1.0 / len(rem)) * p3
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    p_acc,
                    collat,
                    tw_last,
                    hw_last,
                    mt_last,
                    f"Full-affix overwrite + 3-choice unveil (floor={floor})",
                )

            p_hit, tw, hw, mt = _eval_unveil_on(state)
            return PoolEvalResult(
                lever,
                omen_entries,
                p_hit,
                0.0,
                tw,
                hw,
                mt,
                f"3-choice Well of Souls unveil (floor={floor}"
                + (f", boss={flags.boss_con}" if flags.boss_con else "")
                + (", Echoes=2x" if flags.has_echoes else "")
                + ")",
            )

        return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "Unsupported action state")

    def sample_transition(
        self,
        state: CraftingState,
        lever_name: str,
        omens: list[str] | None,
        desired_mod_ids: set[str],
        rng: random.Random,
    ) -> CraftingState:
        """Apply a concrete stochastic transition using the exact same operator table & checks."""
        lever = self._catalog.resolve_lever(lever_name)
        omen_entries = [self._catalog.resolve_lever(om) for om in (omens or [])]
        self.validate_preconditions(state, lever)

        nxt = state.clone()
        spec = self.operator_for(lever)
        if spec is None or nxt.rarity not in spec.allowed_rarities:
            return nxt

        flags = self.parse_omen_flags(omen_entries)
        floor = spec.min_mod_level

        if spec.kind == OperatorKind.TRANSMUTE:
            nxt.rarity = ItemRarity.MAGIC
            pick = _weighted_pick(self._engine.eligible_pool(nxt, min_mod_level=floor), rng)
            if pick is not None:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.AUGMENT:
            pick = _weighted_pick(self._engine.eligible_pool(nxt, min_mod_level=floor), rng)
            if pick is not None:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.ALCHEMY:
            # Patch 0.5: works on Normal and Magic, wiping non-fractured mods into 4-mod Rare
            nxt.rarity = ItemRarity.RARE
            nxt.mods = [m for m in nxt.mods if m.fractured]
            max_p, max_s = nxt.max_slots_for_rarity(ItemRarity.RARE)
            if flags.side_con == AffixSide.PREFIX:
                draw_sides: list[AffixSide | None] = [AffixSide.PREFIX] * min(4, max_p) + [
                    AffixSide.SUFFIX
                ] * max(0, 4 - min(4, max_p))
            elif flags.side_con == AffixSide.SUFFIX:
                draw_sides = [AffixSide.SUFFIX] * min(4, max_s) + [AffixSide.PREFIX] * max(
                    0, 4 - min(4, max_s)
                )
            else:
                draw_sides = [None] * min(4, max_p + max_s)
            for ds in draw_sides:
                pool = self._engine.eligible_pool(
                    nxt,
                    source_pool="normal",
                    target_rarity=ItemRarity.RARE,
                    side_constraint=ds,
                    min_mod_level=1,
                )
                pick = _weighted_pick(pool, rng)
                if pick is not None:
                    nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.REGAL:
            nxt.rarity = ItemRarity.RARE
            pick = _weighted_pick(
                self._engine.eligible_pool(
                    nxt, side_constraint=flags.side_con, min_mod_level=floor
                ),
                rng,
            )
            if pick is not None:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.EXALT:
            n_draws = 2 if flags.has_greater_exalt else 1
            for _ in range(n_draws):
                pool = self._engine.eligible_pool(
                    nxt,
                    side_constraint=flags.side_con,
                    min_mod_level=floor,
                    use_catalyst=flags.has_catalysing,
                )
                pick = _weighted_pick(pool, rng)
                if pick is None:
                    break
                nxt.mods.append(CraftingMod.from_entry(pick))
            if flags.has_catalysing:
                nxt.quality = 0
            return nxt

        if spec.kind == OperatorKind.ANNUL:
            rem = self._engine._removable_indices(
                nxt, side_constraint=flags.side_con, only_desecrated=flags.has_light
            )
            if flags.has_greater_annul and len(rem) >= 2:
                to_drop = sorted(rng.sample(rem, 2), reverse=True)
                for idx in to_drop:
                    nxt.mods.pop(idx)
            elif rem:
                nxt.mods.pop(rng.choice(rem))
            return nxt

        if spec.kind == OperatorKind.CHAOS:
            rem = self._engine._removable_indices(
                nxt, side_constraint=flags.side_con, whittling=flags.has_whittling
            )
            if rem:
                nxt.mods.pop(rng.choice(rem))
                pick = _weighted_pick(self._engine.eligible_pool(nxt, min_mod_level=floor), rng)
                if pick is not None:
                    nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            forced = self._catalog.lookup_forced_mod_entry(nxt.base, lever)
            if forced is not None and self.can_apply_forced_mod(nxt, forced, ItemRarity.RARE):
                nxt.rarity = ItemRarity.RARE
                nxt.mods.append(CraftingMod.from_entry(forced))
            return nxt

        if spec.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            forced = self._catalog.lookup_forced_mod_entry(nxt.base, lever)
            rem = self._engine._removable_indices(nxt, side_constraint=flags.side_con)
            if forced is None or not rem:
                return nxt
            # Verify at least one removable mod allows forced mod to fit (matches evaluate_action)
            can_any = False
            for idx in rem:
                probe = nxt.clone()
                probe.mods.pop(idx)
                if self.can_apply_forced_mod(probe, forced, ItemRarity.RARE):
                    can_any = True
                    break
            if not can_any:
                return nxt
            nxt.mods.pop(rng.choice(rem))
            if self.can_apply_forced_mod(nxt, forced, ItemRarity.RARE):
                nxt.mods.append(CraftingMod.from_entry(forced))
            return nxt

        if spec.kind == OperatorKind.FRACTURE:
            if len(nxt.mods) >= 4 and not nxt.has_fractured:
                idx = rng.randrange(len(nxt.mods))
                old = nxt.mods[idx]
                nxt.mods[idx] = CraftingMod(
                    mod_id=old.mod_id,
                    mod_type=old.mod_type,
                    family_id=old.family_id,
                    families=old.families,
                    affix_side=old.affix_side,
                    display_tier=old.display_tier,
                    required_level=old.required_level,
                    stat_text=old.stat_text,
                    adds_tags=old.adds_tags,
                    mod_tags=old.mod_tags,
                    fractured=True,
                    is_desecrated=old.is_desecrated,
                    is_abyss_mark=old.is_abyss_mark,
                )
            return nxt

        if spec.kind == OperatorKind.DESECRATION_BONE:
            if nxt.has_desecrated:
                return nxt
            if nxt.has_abyss_mark:
                nxt.mods = [m for m in nxt.mods if not m.is_abyss_mark]
            elif self.bone_needs_overwrite(nxt, flags.side_con):
                rem = self._engine._removable_indices(nxt, side_constraint=flags.side_con)
                if not rem:
                    return nxt
                nxt.mods.pop(rng.choice(rem))

            pool_mode = "desecrated" if flags.boss_con else "desecrated_combined"
            elig = self._engine.eligible_pool(
                nxt,
                source_pool=pool_mode,
                side_constraint=flags.side_con,
                min_mod_level=floor,
                boss_tag=flags.boss_con,
            )

            def _draw_three(pool_items: list[tuple[ModEntry, int]]) -> list[ModEntry]:
                local_pool = list(pool_items)
                picks: list[ModEntry] = []
                for _ in range(min(3, len(local_pool))):
                    chosen = _weighted_pick(local_pool, rng)
                    if chosen is None:
                        break
                    picks.append(chosen)
                    local_pool = [(m, w) for m, w in local_pool if m.mod_id != chosen.mod_id]
                return picks

            choices = _draw_three(elig)
            hit_choice = next((c for c in choices if c.mod_id in desired_mod_ids), None)
            if hit_choice is None and flags.has_echoes:
                choices = _draw_three(elig)
                hit_choice = next((c for c in choices if c.mod_id in desired_mod_ids), None)

            selected = hit_choice or (choices[0] if choices else None)
            if selected is not None:
                nxt.mods.append(CraftingMod.from_entry(selected, is_desecrated=True))
            return nxt

        return nxt

    def enumerate_legal_actions(
        self,
        state: CraftingState,
        target_ids: set[str] | None = None,
        *,
        include_recovery: bool = False,
        missing_specs: Sequence[TargetSpec] | None = None,
        protected_ids: set[str] | None = None,
        include_magic_alchemy: bool = True,
    ) -> list[LegalActionSpec]:
        """Enumerate all legal active-patch actions from the single operator table."""
        seen: set[tuple[str, tuple[str, ...]]] = set()
        out: list[LegalActionSpec] = []
        prot = protected_ids or set()

        def _add(
            lever_name: str, omens: tuple[str, ...] = (), *, is_recovery: bool = False
        ) -> None:
            key = (lever_name, omens)
            if key in seen:
                return
            seen.add(key)
            out.append(LegalActionSpec(lever_name=lever_name, omens=omens, is_recovery=is_recovery))

        if state.rarity == ItemRarity.NORMAL:
            for sp in self._operators_by_kind[OperatorKind.TRANSMUTE]:
                _add(sp.lever.name)
            for sp in self._operators_by_kind[OperatorKind.ALCHEMY]:
                _add(sp.lever.name)
                _add(sp.lever.name, ("Omen of Sinistral Alchemy",))
                _add(sp.lever.name, ("Omen of Dextral Alchemy",))
            return out

        if state.rarity == ItemRarity.MAGIC:
            if state.has_open_prefix(ItemRarity.MAGIC) or state.has_open_suffix(ItemRarity.MAGIC):
                for sp in self._operators_by_kind[OperatorKind.AUGMENT]:
                    _add(sp.lever.name)
            for sp in self._operators_by_kind[OperatorKind.REGAL]:
                _add(sp.lever.name)
                _add(sp.lever.name, ("Omen of Sinistral Coronation",))
                _add(sp.lever.name, ("Omen of Dextral Coronation",))
            for sp in self._operators_by_kind[OperatorKind.REGULAR_ESSENCE]:
                forced = self._catalog.lookup_forced_mod_entry(state.base, sp.lever)
                if forced is None:
                    continue
                if target_ids is not None and forced.mod_id not in target_ids:
                    continue
                _add(sp.lever.name)
            if include_magic_alchemy:
                for sp in self._operators_by_kind[OperatorKind.ALCHEMY]:
                    _add(sp.lever.name)
                    _add(sp.lever.name, ("Omen of Sinistral Alchemy",))
                    _add(sp.lever.name, ("Omen of Dextral Alchemy",))
            if include_recovery and state.mods:
                m_specs = list(missing_specs or ())
                needs_magic_clear = (
                    not m_specs
                    or any(msp.is_family_blocked_by_junk(state) for msp in m_specs)
                    or (
                        any(msp.affix_side == AffixSide.PREFIX for msp in m_specs)
                        and not state.has_open_prefix(ItemRarity.MAGIC)
                    )
                    or (
                        any(msp.affix_side == AffixSide.SUFFIX for msp in m_specs)
                        and not state.has_open_suffix(ItemRarity.MAGIC)
                    )
                )
                if needs_magic_clear:
                    _add("Orb of Annulment", is_recovery=True)
            return out

        if state.rarity == ItemRarity.RARE:
            max_p, max_s = state.max_slots_for_rarity(ItemRarity.RARE)
            open_p = max(0, max_p - state.prefix_count)
            open_s = max(0, max_s - state.suffix_count)
            open_total = open_p + open_s

            for sp in self._operators_by_kind[OperatorKind.EXALT]:
                if open_total > 0:
                    _add(sp.lever.name)
                if open_p > 0:
                    _add(sp.lever.name, ("Omen of Sinistral Exaltation",))
                if open_s > 0:
                    _add(sp.lever.name, ("Omen of Dextral Exaltation",))
                if open_total >= 2:
                    _add(sp.lever.name, ("Omen of Greater Exaltation",))
                if open_total > 0 and state.quality > 0 and state.catalyst_tag:
                    _add(sp.lever.name, ("Omen of Catalysing Exaltation",))

            if state.mods:
                for sp in self._operators_by_kind[OperatorKind.CHAOS]:
                    _add(sp.lever.name)
                    _add(sp.lever.name, ("Omen of Whittling",))
                    _add(sp.lever.name, ("Omen of Sinistral Erasure",))
                    _add(sp.lever.name, ("Omen of Dextral Erasure",))

                for sp in self._operators_by_kind[OperatorKind.PERFECT_ESSENCE_OR_ALLOY]:
                    if sp.lever.name == "Essence of the Abyss":
                        continue
                    forced = self._catalog.lookup_forced_mod_entry(state.base, sp.lever)
                    if forced is None:
                        continue
                    if target_ids is not None and forced.mod_id not in target_ids:
                        continue
                    _add(sp.lever.name)
                    _add(sp.lever.name, ("Omen of Sinistral Crystallisation",))
                    _add(sp.lever.name, ("Omen of Dextral Crystallisation",))

            if len(state.mods) >= 4 and not state.has_fractured:
                for sp in self._operators_by_kind[OperatorKind.FRACTURE]:
                    _add(sp.lever.name)

            if not state.has_desecrated:
                has_desec_target = target_ids is None or any(
                    m.mod_id in target_ids
                    for m in self._engine.get_mod_tiers(state.base.poe2db_slug, "desecrated")
                )
                for sp in self._operators_by_kind[OperatorKind.DESECRATION_BONE]:
                    if not self._catalog.lever_matches_base_class(state.base, sp.lever):
                        continue
                    if sp.max_item_level is not None and state.ilvl > sp.max_item_level:
                        continue
                    if sp.lever.lever_id == "altered_collarbone":
                        continue
                    _add(sp.lever.name)
                    _add(sp.lever.name, ("Omen of Sinistral Necromancy",))
                    _add(sp.lever.name, ("Omen of Dextral Necromancy",))
                    if has_desec_target:
                        _add(sp.lever.name, ("Omen of Abyssal Echoes",))
                        if "omen_of_the_liege" in sp.compatible_omens:
                            for b_omen in (
                                "Omen of the Liege",
                                "Omen of the Blackblooded",
                                "Omen of the Sovereign",
                            ):
                                _add(sp.lever.name, (b_omen,))
                                _add(sp.lever.name, (b_omen, "Omen of Abyssal Echoes"))

            if include_recovery:
                has_unprotected_desecrated = any(
                    m.is_desecrated and not m.fractured and m.mod_id not in prot for m in state.mods
                )
                if has_unprotected_desecrated:
                    _add("Orb of Annulment", ("Omen of Light",), is_recovery=True)

                m_specs = list(missing_specs or ())
                need_p_space = not m_specs or any(
                    msp.affix_side == AffixSide.PREFIX
                    and (open_p == 0 or msp.is_family_blocked_by_junk(state))
                    for msp in m_specs
                )
                need_s_space = not m_specs or any(
                    msp.affix_side == AffixSide.SUFFIX
                    and (open_s == 0 or msp.is_family_blocked_by_junk(state))
                    for msp in m_specs
                )
                if need_p_space and state.prefix_count > 0:
                    _add("Orb of Annulment", ("Omen of Sinistral Annulment",), is_recovery=True)
                if need_s_space and state.suffix_count > 0:
                    _add("Orb of Annulment", ("Omen of Dextral Annulment",), is_recovery=True)
                if (need_p_space or need_s_space) and state.mods:
                    _add("Orb of Annulment", is_recovery=True)

        return out


class ModPoolEngine:
    """Exact PoE2 0.5.5 modifier pool & crafting probability engine backed by SQLite."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._catalog = PoolCatalog(db_path=db_path)
        self.db_path = self._catalog.db_path
        self._conn = self._catalog._conn
        self._levers_by_key = self._catalog._levers_by_key
        self._all_levers = self._catalog._all_levers
        self._mods_by_slug = self._catalog._mods_by_slug
        self._bases_cache = self._catalog._bases_cache
        self.kernel = ActionTransitionKernel(self)

    def close(self) -> None:
        self._catalog.close()

    def __enter__(self) -> ModPoolEngine:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _load_levers(self) -> None:
        self._catalog._load_levers()
        self.kernel._build_operator_table()

    def list_levers(
        self, category: str | None = None, *, active_only: bool = True
    ) -> list[LeverEntry]:
        return self._catalog.list_levers(category, active_only=active_only)

    def resolve_lever(self, name_or_id: str, *, allow_legacy: bool = False) -> LeverEntry:
        return self._catalog.resolve_lever(name_or_id, allow_legacy=allow_legacy)

    def resolve_base(self, base_name_or_slug: str) -> BaseItemEntry:
        return self._catalog.resolve_base(base_name_or_slug)

    def lever_matches_base_class(self, base: BaseItemEntry, lever: LeverEntry) -> bool:
        return self._catalog.lever_matches_base_class(base, lever)

    def bone_family_for_base(self, base: BaseItemEntry) -> str | None:
        return self._catalog.bone_family_for_base(base)

    def find_essence_tier_shortcuts(
        self, base: BaseItemEntry, ilvl: int, specs: Sequence[TargetSpec]
    ) -> list[str]:
        return self._catalog.find_essence_tier_shortcuts(base, ilvl, specs)

    def get_mod_tiers(self, base_slug: str, source_pool: str | None = None) -> list[ModEntry]:
        return self._catalog.get_mod_tiers(base_slug, source_pool=source_pool)

    def resolve_target(
        self,
        base_slug: str,
        target: str | dict[str, Any] | TargetSpec,
        ilvl: int = 82,
    ) -> TargetSpec:
        return self._catalog.resolve_target(base_slug, target, ilvl=ilvl)

    def parse_state_from_item(self, item: ParsedItem) -> CraftingState:
        return self._catalog.parse_state_from_item(item)

    def _lookup_forced_mod_entry(self, base: BaseItemEntry, lever: LeverEntry) -> ModEntry | None:
        return self._catalog.lookup_forced_mod_entry(base, lever)

    def _is_tag_eligible(self, mod: ModEntry, effective_tags: set[str]) -> bool:
        if not mod.spawn_weights:
            if (
                "fire" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_fire_spell_mods" in effective_tags
            ):
                return False
            if (
                "cold" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_cold_spell_mods" in effective_tags
            ):
                return False
            if (
                "lightning" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_lightning_spell_mods" in effective_tags
            ):
                return False
            if (
                "chaos" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_chaos_spell_mods" in effective_tags
            ):
                return False
            if (
                "physical" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_physical_spell_mods" in effective_tags
            ):
                return False
            return True

        # First matching tag in GGG's ordered spawn_weights table wins!
        for tag, w in mod.spawn_weights:
            if tag in effective_tags:
                if tag == "default":
                    return w > 0 or mod.weight > 0
                return w > 0
        return True

    def eligible_pool(
        self,
        state: CraftingState,
        *,
        source_pool: str = "normal",
        target_rarity: ItemRarity | None = None,
        side_constraint: AffixSide | None = None,
        min_mod_level: int = 1,
        boss_tag: str | None = None,
        use_catalyst: bool = False,
    ) -> list[tuple[ModEntry, int]]:
        eff_rarity = target_rarity or state.rarity
        open_p = state.has_open_prefix(eff_rarity)
        open_s = state.has_open_suffix(eff_rarity)
        if side_constraint == AffixSide.PREFIX:
            open_s = False
        elif side_constraint == AffixSide.SUFFIX:
            open_p = False
        if not open_p and not open_s:
            return []

        blocked_fams = state.blocked_families()
        eff_tags = state.effective_tags()

        pools_to_scan = (
            [source_pool] if source_pool != "desecrated_combined" else ["normal", "desecrated"]
        )
        candidates: list[tuple[ModEntry, int]] = []

        for pname in pools_to_scan:
            for mod in self.get_mod_tiers(state.base.poe2db_slug, pname):
                if mod.affix_side == AffixSide.PREFIX and not open_p:
                    continue
                if mod.affix_side == AffixSide.SUFFIX and not open_s:
                    continue
                if mod.affix_side not in (AffixSide.PREFIX, AffixSide.SUFFIX):
                    continue
                if mod.required_level > state.ilvl:
                    continue
                if boss_tag is not None and mod.boss_tag != boss_tag:
                    continue
                if any(f in blocked_fams for f in mod.families):
                    continue
                if not self._is_tag_eligible(mod, eff_tags):
                    continue

                w = mod.weight
                if boss_tag is not None and pname == "desecrated":
                    w = 1000
                if w <= 0:
                    continue
                if use_catalyst and state.catalyst_tag and state.quality > 0:
                    if state.catalyst_tag in mod.mod_tags:
                        w = int(round(w * (1.0 + state.quality / 20.0)))
                candidates.append((mod, w))

        if min_mod_level <= 1:
            return candidates

        # Currency-floor mod-family exemption: keep tiers >= min_mod_level when a family
        # reaches the floor within state.ilvl; otherwise keep its highest eligible tier(s)
        # so low-cap families are not wiped out by Greater/Perfect currency orbs.
        max_lvl_by_family: dict[str, int] = {}
        for mod, _ in candidates:
            prev = max_lvl_by_family.get(mod.family_id)
            if prev is None or mod.required_level > prev:
                max_lvl_by_family[mod.family_id] = mod.required_level

        out: list[tuple[ModEntry, int]] = []
        for mod, w in candidates:
            fam_max = max_lvl_by_family[mod.family_id]
            if fam_max >= min_mod_level:
                if mod.required_level >= min_mod_level:
                    out.append((mod, w))
            elif mod.required_level == fam_max:
                out.append((mod, w))

        return out

    def _removable_indices(
        self,
        state: CraftingState,
        *,
        side_constraint: AffixSide | None = None,
        only_desecrated: bool = False,
        whittling: bool = False,
    ) -> list[int]:
        idxs = [
            i
            for i, m in enumerate(state.mods)
            if not m.fractured
            and (side_constraint is None or m.affix_side == side_constraint)
            and (not only_desecrated or m.is_desecrated)
        ]
        if whittling and idxs:
            min_lvl = min(state.mods[i].required_level for i in idxs)
            idxs = [i for i in idxs if state.mods[i].required_level == min_lvl]
        return idxs

    def enumerate_legal_actions(
        self,
        state: CraftingState,
        target_ids: set[str] | None = None,
        *,
        include_recovery: bool = False,
        missing_specs: Sequence[TargetSpec] | None = None,
        protected_ids: set[str] | None = None,
        include_magic_alchemy: bool = True,
    ) -> list[LegalActionSpec]:
        return self.kernel.enumerate_legal_actions(
            state,
            target_ids,
            include_recovery=include_recovery,
            missing_specs=missing_specs,
            protected_ids=protected_ids,
            include_magic_alchemy=include_magic_alchemy,
        )

    def evaluate_action(
        self,
        state: CraftingState,
        target_mod_ids: set[str],
        lever_name: str,
        omens: list[str] | None = None,
        *,
        protected_mod_ids: set[str] | None = None,
    ) -> PoolEvalResult:
        return self.kernel.evaluate_action(
            state,
            target_mod_ids,
            lever_name,
            omens,
            protected_mod_ids=protected_mod_ids,
        )

    def sample_transition(
        self,
        state: CraftingState,
        lever_name: str,
        omens: list[str] | None,
        desired_mod_ids: set[str],
        rng: random.Random,
    ) -> CraftingState:
        return self.kernel.sample_transition(
            state,
            lever_name,
            omens,
            desired_mod_ids,
            rng,
        )
