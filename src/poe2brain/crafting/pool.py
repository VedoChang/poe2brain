# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import random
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
    "AffixSide",
    "BaseItemEntry",
    "CraftingMod",
    "CraftingState",
    "ItemRarity",
    "LeverEntry",
    "MARK_OF_ABYSS_MOD_ID",
    "ModDomain",
    "ModEntry",
    "ModPoolEngine",
    "ModTierSpec",
    "POB_CLASS_TO_SLUG_PREFIX",
    "ParsedItem",
    "PoolCatalog",
    "PoolEvalResult",
    "RemovedLeverError",
    "TargetSpec",
    "exact_three_choice_unveil_prob",
    "get_gamedata_db_path",
]


def exact_three_choice_unveil_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
) -> float:
    """Exact probability that >=1 of 3 without-replacement weighted draws hits `target_mod_ids`."""
    total_w = sum(w for _, w in eligible if w > 0)
    if total_w <= 0:
        return 0.0
    hit_w = sum(w for m, w in eligible if w > 0 and m.mod_id in target_mod_ids)
    if hit_w <= 0:
        return 0.0
    misses = [w for m, w in eligible if w > 0 and m.mod_id not in target_mod_ids]
    if len(misses) < 3:
        return 1.0

    miss_w_sum = total_w - hit_w
    p_all_three_miss = 0.0
    n_miss = len(misses)
    for i in range(n_miss):
        wi = misses[i]
        rem1 = total_w - wi
        if rem1 <= 0:
            continue
        p1 = wi / total_w
        inner = 0.0
        for j in range(n_miss):
            if i == j:
                continue
            wj = misses[j]
            rem2 = rem1 - wj
            if rem2 <= 0:
                continue
            rem_miss_w = miss_w_sum - wi - wj
            if rem_miss_w > 0:
                inner += (wj / rem1) * (rem_miss_w / rem2)
        p_all_three_miss += p1 * inner

    return max(0.0, min(1.0, 1.0 - p_all_three_miss))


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

    def close(self) -> None:
        self._catalog.close()

    def __enter__(self) -> ModPoolEngine:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _load_levers(self) -> None:
        self._catalog._load_levers()

    def list_levers(
        self, category: str | None = None, *, active_only: bool = True
    ) -> list[LeverEntry]:
        return self._catalog.list_levers(category, active_only=active_only)

    def resolve_lever(self, name_or_id: str, *, allow_legacy: bool = False) -> LeverEntry:
        return self._catalog.resolve_lever(name_or_id, allow_legacy=allow_legacy)

    def resolve_base(self, base_name_or_slug: str) -> BaseItemEntry:
        return self._catalog.resolve_base(base_name_or_slug)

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

    def evaluate_action(
        self,
        state: CraftingState,
        target_mod_ids: set[str],
        lever_name: str,
        omens: list[str] | None = None,
        *,
        protected_mod_ids: set[str] | None = None,
    ) -> PoolEvalResult:
        lever = self.resolve_lever(lever_name)
        omen_entries = tuple(self.resolve_lever(om) for om in (omens or []))
        protected = protected_mod_ids or set()

        side_con: AffixSide | None = None
        boss_con: str | None = None
        has_whittling = False
        has_light = False
        has_echoes = False
        has_catalysing = False
        extra_mods = False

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
                extra_mods = True

        if lever.max_item_level is not None and state.ilvl > lever.max_item_level:
            raise ValueError(
                f"{lever.name} has max item level {lever.max_item_level}, got ilvl={state.ilvl}"
            )

        floor = lever.min_mod_level_floor or 1

        # Case 1: Pure Add-1 Orbs (Transmute, Augment, Regal, Exalt)
        if lever.name in (
            "Orb of Transmutation",
            "Greater Orb of Transmutation",
            "Perfect Orb of Transmutation",
            "Orb of Augmentation",
            "Greater Orb of Augmentation",
            "Perfect Orb of Augmentation",
            "Regal Orb",
            "Greater Regal Orb",
            "Perfect Regal Orb",
            "Exalted Orb",
            "Greater Exalted Orb",
            "Perfect Exalted Orb",
        ):
            if "Transmutation" in lever.name:
                if state.rarity != ItemRarity.NORMAL:
                    return PoolEvalResult(
                        lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Normal item"
                    )
                next_rar = ItemRarity.MAGIC
            elif "Augmentation" in lever.name:
                if state.rarity != ItemRarity.MAGIC:
                    return PoolEvalResult(
                        lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Magic item"
                    )
                next_rar = ItemRarity.MAGIC
            elif "Regal" in lever.name:
                if state.rarity != ItemRarity.MAGIC:
                    return PoolEvalResult(
                        lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Magic item"
                    )
                next_rar = ItemRarity.RARE
            else:
                if state.rarity != ItemRarity.RARE:
                    return PoolEvalResult(
                        lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Rare item"
                    )
                next_rar = ItemRarity.RARE

            elig = self.eligible_pool(
                state,
                source_pool="normal",
                target_rarity=next_rar,
                side_constraint=side_con,
                min_mod_level=floor,
                use_catalyst=has_catalysing,
            )
            tot_w = sum(w for _, w in elig)
            hits = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
            hit_w = sum(w for m, w in elig if m.mod_id in target_mod_ids)
            p1 = (hit_w / tot_w) if tot_w > 0 else 0.0
            if extra_mods and p1 < 1.0 and tot_w > 0:
                p1 = 1.0 - (1.0 - p1) ** 2
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=p1,
                collateral_remove_probability=0.0,
                eligible_pool_weight=tot_w,
                target_weight=hit_w,
                matching_tiers=hits,
                notes=f"floor={floor}" + (f", side={side_con.value}" if side_con else ""),
            )

        # Case 2: Orb of Annulment
        if lever.name == "Orb of Annulment":
            if state.rarity not in (ItemRarity.MAGIC, ItemRarity.RARE):
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Magic/Rare"
                )
            rem = self._removable_indices(
                state, side_constraint=side_con, only_desecrated=has_light
            )
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")
            good_rem = sum(1 for idx in rem if state.mods[idx].mod_id not in protected)
            collat = sum(1 for idx in rem if state.mods[idx].mod_id in protected) / len(rem)
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=good_rem / len(rem),
                collateral_remove_probability=collat,
                eligible_pool_weight=len(rem),
                target_weight=good_rem,
                matching_tiers=(),
                notes="Removes 1 non-protected mod" + (" (Desecrated only)" if has_light else ""),
            )

        # Case 3: Chaos Orb / Greater / Perfect (+ Erasure / Whittling)
        if lever.name in ("Chaos Orb", "Greater Chaos Orb", "Perfect Chaos Orb"):
            if state.rarity != ItemRarity.RARE:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Rare item")
            rem = self._removable_indices(state, side_constraint=side_con, whittling=has_whittling)
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")

            total_hit_prob = 0.0
            collat_prob = 0.0
            last_tot_w = 0
            last_hit_w = 0
            matched_map: dict[str, ModEntry] = {}

            for idx in rem:
                p_rem = 1.0 / len(rem)
                removed_mod = state.mods[idx]
                if removed_mod.mod_id in protected:
                    collat_prob += p_rem
                    continue
                sub_state = state.clone()
                sub_state.mods.pop(idx)
                elig = self.eligible_pool(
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
            if has_whittling:
                removed_lvls = sorted({state.mods[i].required_level for i in rem})
                sniped_desc = ", ".join(
                    f"{state.mods[i].stat_text.splitlines()[0]} "
                    f"(T{state.mods[i].display_tier}, req_lvl={state.mods[i].required_level})"
                    for i in rem
                )
                note_parts.append(
                    f"Whittling removes min_ilvl={removed_lvls[0]} ({len(rem)} tied: {sniped_desc})"
                )
            if side_con:
                note_parts.append(f"Erasure side={side_con.value}")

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

        # Case 4: Regular Essences (Lesser / Normal / Greater: Magic -> Rare)
        if lever.category == "essence":
            if state.rarity != ItemRarity.MAGIC:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Magic item"
                )
            forced = self._lookup_forced_mod_entry(state.base, lever)
            if forced is None:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Not applicable to base"
                )
            if any(f in state.blocked_families() for f in forced.families):
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Mod family already present"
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

        # Case 5: Perfect / Corrupted Essences & Verisium Alloys (Rare remove-1 + forced-add-1)
        if lever.category in ("perfect_or_corrupted_essence", "alloy"):
            if state.rarity != ItemRarity.RARE:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Rare item")
            forced = self._lookup_forced_mod_entry(state.base, lever)
            if forced is None:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Not applicable to base"
                )

            rem = self._removable_indices(state, side_constraint=side_con)
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")

            valid_hits = 0
            collat = 0
            for idx in rem:
                removed = state.mods[idx]
                if removed.mod_id in protected:
                    collat += 1
                    continue
                sub = state.clone()
                sub.mods.pop(idx)
                if forced.affix_side == AffixSide.PREFIX and not sub.has_open_prefix(
                    ItemRarity.RARE
                ):
                    continue
                if forced.affix_side == AffixSide.SUFFIX and not sub.has_open_suffix(
                    ItemRarity.RARE
                ):
                    continue
                if any(f in sub.blocked_families() for f in forced.families):
                    continue
                if forced.mod_id in target_mod_ids or forced.mod_id == MARK_OF_ABYSS_MOD_ID:
                    valid_hits += 1

            p_hit = valid_hits / len(rem)
            side_label = side_con.value if side_con else "any"
            notes_str = f"Removes 1 ({side_label}) + forces {forced.stat_text}"
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=p_hit
                if (forced.mod_id in target_mod_ids or forced.mod_id == MARK_OF_ABYSS_MOD_ID)
                else 0.0,
                collateral_remove_probability=collat / len(rem),
                eligible_pool_weight=len(rem),
                target_weight=valid_hits,
                matching_tiers=(forced,) if valid_hits > 0 else (),
                notes=notes_str,
            )

        # Case 6: Fracturing Orb (Rare >= 4 mods, no existing fracture)
        if lever.name == "Fracturing Orb":
            if state.rarity != ItemRarity.RARE or len(state.mods) < 4 or state.has_fractured:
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
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=hits_on_item / k,
                collateral_remove_probability=0.0,
                eligible_pool_weight=k,
                target_weight=hits_on_item,
                matching_tiers=(),
                notes=f"1/{k} fracture lock odds",
            )

        # Case 7: Abyssal Desecration Bones (Jawbone / Rib / Collarbone)
        if lever.category == "bone":
            if state.rarity != ItemRarity.RARE:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Rare item")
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

            pool_mode = "desecrated" if boss_con else "desecrated_combined"

            def _eval_unveil_on(
                sub_st: CraftingState,
            ) -> tuple[float, int, int, tuple[ModEntry, ...]]:
                elig = self.eligible_pool(
                    sub_st,
                    source_pool=pool_mode,
                    target_rarity=ItemRarity.RARE,
                    side_constraint=side_con,
                    min_mod_level=floor,
                    boss_tag=boss_con,
                )
                p3 = exact_three_choice_unveil_prob(elig, target_mod_ids)
                if has_echoes:
                    p3 = 1.0 - (1.0 - p3) ** 2
                tw = sum(w for _, w in elig)
                hw = sum(w for m, w in elig if m.mod_id in target_mod_ids)
                mt = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
                return p3, tw, hw, mt

            # Essence of the Abyss deterministic Mark replacement!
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
                    + (" + Echoes reroll" if has_echoes else ""),
                )

            # Full 6-mod item (or full target side): removes 1 random mod first
            needs_remove = len(state.mods) >= (state.base.max_prefixes + state.base.max_suffixes)
            if side_con == AffixSide.PREFIX and not state.has_open_prefix(ItemRarity.RARE):
                needs_remove = True
            elif side_con == AffixSide.SUFFIX and not state.has_open_suffix(ItemRarity.RARE):
                needs_remove = True

            if needs_remove:
                rem = self._removable_indices(state, side_constraint=side_con)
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
                + (f", boss={boss_con}" if boss_con else "")
                + (", Echoes=2x" if has_echoes else "")
                + ")",
            )

        # Case 8: Orb of Alchemy (Normal -> Rare 4 mods)
        if lever.name == "Orb of Alchemy":
            if state.rarity != ItemRarity.NORMAL:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Requires Normal item"
                )
            elig = self.eligible_pool(
                state,
                source_pool="normal",
                target_rarity=ItemRarity.RARE,
                side_constraint=side_con,
            )
            tw = sum(w for _, w in elig)
            hw = sum(w for m, w in elig if m.mod_id in target_mod_ids)
            p_single = (hw / tw) if tw > 0 else 0.0
            p_approx_4 = 1.0 - (1.0 - p_single) ** (3 if side_con else 4)
            mt = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
            return PoolEvalResult(
                lever, omen_entries, p_approx_4, 0.0, tw, hw, mt, "4-mod Rare opener"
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
        """Apply a concrete stochastic currency transition to `state` using exact pool weights."""
        lever = self.resolve_lever(lever_name)
        omen_entries = [self.resolve_lever(om) for om in (omens or [])]
        nxt = state.clone()

        side_con: AffixSide | None = None
        boss_con: str | None = None
        has_whittling = False
        has_light = False
        has_echoes = False
        has_catalysing = False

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

        floor = lever.min_mod_level_floor or 1

        def _weighted_pick(pool: list[tuple[ModEntry, int]]) -> ModEntry | None:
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

        if "Transmutation" in lever.name and nxt.rarity == ItemRarity.NORMAL:
            nxt.rarity = ItemRarity.MAGIC
            pick = _weighted_pick(self.eligible_pool(nxt, min_mod_level=floor))
            if pick:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if "Augmentation" in lever.name and nxt.rarity == ItemRarity.MAGIC:
            pick = _weighted_pick(self.eligible_pool(nxt, min_mod_level=floor))
            if pick:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if "Regal" in lever.name and nxt.rarity == ItemRarity.MAGIC:
            nxt.rarity = ItemRarity.RARE
            pick = _weighted_pick(
                self.eligible_pool(nxt, side_constraint=side_con, min_mod_level=floor)
            )
            if pick:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if "Exalted" in lever.name and nxt.rarity == ItemRarity.RARE:
            pick = _weighted_pick(
                self.eligible_pool(
                    nxt,
                    side_constraint=side_con,
                    min_mod_level=floor,
                    use_catalyst=has_catalysing,
                )
            )
            if has_catalysing:
                nxt.quality = 0
            if pick:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if lever.name == "Orb of Annulment":
            rem = self._removable_indices(nxt, side_constraint=side_con, only_desecrated=has_light)
            if rem:
                nxt.mods.pop(rng.choice(rem))
            return nxt

        if "Chaos" in lever.name and nxt.rarity == ItemRarity.RARE:
            rem = self._removable_indices(nxt, side_constraint=side_con, whittling=has_whittling)
            if rem:
                nxt.mods.pop(rng.choice(rem))
                pick = _weighted_pick(self.eligible_pool(nxt, min_mod_level=floor))
                if pick:
                    nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if lever.category == "essence" and nxt.rarity == ItemRarity.MAGIC:
            nxt.rarity = ItemRarity.RARE
            forced = self._lookup_forced_mod_entry(nxt.base, lever)
            if forced and not any(f in nxt.blocked_families() for f in forced.families):
                nxt.mods.append(CraftingMod.from_entry(forced))
            return nxt

        if (
            lever.category in ("perfect_or_corrupted_essence", "alloy")
            and nxt.rarity == ItemRarity.RARE
        ):
            forced = self._lookup_forced_mod_entry(nxt.base, lever)
            rem = self._removable_indices(nxt, side_constraint=side_con)
            if forced and rem:
                nxt.mods.pop(rng.choice(rem))
                if not any(f in nxt.blocked_families() for f in forced.families):
                    nxt.mods.append(CraftingMod.from_entry(forced))
            return nxt

        if lever.name == "Fracturing Orb" and nxt.rarity == ItemRarity.RARE and len(nxt.mods) >= 4:
            if not nxt.has_fractured:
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

        if lever.category == "bone" and nxt.rarity == ItemRarity.RARE and not nxt.has_desecrated:
            if nxt.has_abyss_mark:
                nxt.mods = [m for m in nxt.mods if not m.is_abyss_mark]
            elif len(nxt.mods) >= (nxt.base.max_prefixes + nxt.base.max_suffixes):
                rem = self._removable_indices(nxt, side_constraint=side_con)
                if rem:
                    nxt.mods.pop(rng.choice(rem))

            pool_mode = "desecrated" if boss_con else "desecrated_combined"
            elig = self.eligible_pool(
                nxt,
                source_pool=pool_mode,
                side_constraint=side_con,
                min_mod_level=floor,
                boss_tag=boss_con,
            )

            def _draw_three(pool_items: list[tuple[ModEntry, int]]) -> list[ModEntry]:
                local_pool = list(pool_items)
                picks: list[ModEntry] = []
                for _ in range(min(3, len(local_pool))):
                    chosen = _weighted_pick(local_pool)
                    if chosen is None:
                        break
                    picks.append(chosen)
                    local_pool = [(m, w) for m, w in local_pool if m.mod_id != chosen.mod_id]
                return picks

            choices = _draw_three(elig)
            hit_choice = next((c for c in choices if c.mod_id in desired_mod_ids), None)
            if hit_choice is None and has_echoes:
                choices = _draw_three(elig)
                hit_choice = next((c for c in choices if c.mod_id in desired_mod_ids), None)

            selected = hit_choice or (choices[0] if choices else None)
            if selected is not None:
                nxt.mods.append(CraftingMod.from_entry(selected, is_desecrated=True))
            return nxt

        return nxt
