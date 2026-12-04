# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""3-slot Map Device Precursor Tablet loadout planner and unified CLI/MCP dispatcher."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.tablet.blueprints import (
    _DEFAULT_FALLBACK_SLOTS,
    _GOAL_BLUEPRINTS,
    _SlotBlueprint,
)
from poe2brain.knowledge.tablet.catalog import (
    get_tablet_catalog,
    resolve_tablet_goal,
    resolve_tablet_slug,
)
from poe2brain.knowledge.tablet.data import ALL_TABLET_SLUGS
from poe2brain.knowledge.tablet.inspect import inspect_tablet
from poe2brain.knowledge.tablet.models import (
    POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
    TabletBudget,
    TabletInspectReport,
    TabletModOption,
    TabletPlanReport,
    TabletRegexReport,
    TabletSlotPlan,
    TabletToolMode,
)
from poe2brain.knowledge.tablet.regex import _compile_mods_stash_regex, compile_tablet_regex
from poe2brain.knowledge.waystone_regex import POE2_STASH_REGEX_MAX_CHARS
from poe2brain.models.common import coerce_str_list


def _coerce_str_list(value: Sequence[str] | str | None) -> list[str]:
    return coerce_str_list(value, split_delimiters=True, dedupe=False)


def _prob_at_least_one_in_two_draws(
    pool: Sequence[TabletModOption],
    target_ids: set[str],
) -> float:
    """Exact probability of hitting >= 1 target in 2 weighted draws without replacement."""
    total_w = sum(m.weight for m in pool)
    if total_w <= 0 or not target_ids:
        return 0.0
    miss_mods = [m for m in pool if m.mod_id not in target_ids]
    miss_w = sum(m.weight for m in miss_mods)
    if miss_w <= 0:
        return 1.0
    if len(miss_mods) < 2:
        return 1.0
    p_both_miss = 0.0
    for m in miss_mods:
        denom_after = total_w - m.weight
        if denom_after > 0:
            p_both_miss += (m.weight / total_w) * ((miss_w - m.weight) / denom_after)
    return max(0.0, min(1.0, 1.0 - p_both_miss))


def plan_tablets(
    goal: str = "currency",
    *,
    slots: int = POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
    budget: TabletBudget = "mid",
    avoid_mechanics: Sequence[str] | None = None,
    db_path: Path | None = None,
) -> TabletPlanReport:
    """Plan an optimal 1–3 slot PoE2 0.5.5 Map Device Precursor Tablet loadout from SQLite."""
    resolved_goal = resolve_tablet_goal(goal)
    if budget not in ("starter", "mid", "juice"):
        raise ValueError(f"Unsupported budget {budget!r}; expected 'starter', 'mid', or 'juice'.")

    warnings: list[str] = []
    effective_slots = slots
    if slots > POE2_MAP_DEVICE_MAX_TABLET_SLOTS:
        effective_slots = POE2_MAP_DEVICE_MAX_TABLET_SLOTS
        warnings.append(
            f"Requested {slots} tablet slots, clamped to {POE2_MAP_DEVICE_MAX_TABLET_SLOTS} — "
            "the PoE2 0.5.5 personal Map Device holds up to 3 Precursor Tablets alongside your "
            "Waystone (obsolete Lost Tower slotting was removed)."
        )
    elif slots < 1:
        effective_slots = 1
        warnings.append(f"Requested {slots} tablet slots, clamped to 1 (minimum 1 slot).")

    catalog = get_tablet_catalog(db_path)

    avoided_slugs: set[str] = set()
    avoided_names: list[str] = []
    for raw_av in avoid_mechanics or ():
        tok = str(raw_av).strip()
        if not tok:
            continue
        try:
            av_slug = resolve_tablet_slug(tok, catalog)
            if av_slug not in avoided_slugs:
                avoided_slugs.add(av_slug)
                avoided_names.append(catalog[av_slug].base_name)
        except ValueError:
            warnings.append(f"Ignored unrecognized avoided mechanic {tok!r}.")

    blueprint = _GOAL_BLUEPRINTS[resolved_goal]
    chosen_blueprints: list[_SlotBlueprint] = []
    for sb in blueprint.slots:
        if sb.slug not in avoided_slugs:
            chosen_blueprints.append(sb)
        else:
            warnings.append(
                f"Replaced avoided {catalog[sb.slug].base_name} from default {resolved_goal} "
                "loadout with the highest-synergy available substitute."
            )

    fallback_order = [*blueprint.fallback_slugs, *ALL_TABLET_SLUGS]
    for fb_slug in fallback_order:
        if len(chosen_blueprints) >= effective_slots:
            break
        if fb_slug in avoided_slugs:
            continue
        if any(sb.slug == fb_slug for sb in chosen_blueprints):
            continue
        chosen_blueprints.append(_DEFAULT_FALLBACK_SLOTS[fb_slug])

    while len(chosen_blueprints) < effective_slots:
        legal_slug = next((s for s in ALL_TABLET_SLUGS if s not in avoided_slugs), None)
        if legal_slug is None:
            raise ValueError("Cannot plan tablets when all 8 Precursor Tablet types are avoided.")
        chosen_blueprints.append(_DEFAULT_FALLBACK_SLOTS[legal_slug])

    chosen_blueprints = chosen_blueprints[:effective_slots]

    slot_plans: list[TabletSlotPlan] = []
    planned_scope_mods: list[TabletModOption] = []
    seen_scope_slugs: set[str] = set()
    all_target_mods_ordered: list[TabletModOption] = []
    priority_target_mods: list[TabletModOption] = []

    target_rarity: Literal["Magic (1P+1S)", "Rare (2P+2S)"] = (
        "Rare (2P+2S)" if budget == "juice" else "Magic (1P+1S)"
    )

    for idx, sb in enumerate(chosen_blueprints, start=1):
        rec = catalog[sb.slug]
        if rec.slug not in seen_scope_slugs:
            seen_scope_slugs.add(rec.slug)
            planned_scope_mods.extend(rec.prefixes)
            planned_scope_mods.extend(rec.suffixes)

        p_by_id = {m.mod_id: m for m in rec.prefixes}
        s_by_id = {m.mod_id: m for m in rec.suffixes}

        want_p_ids = sb.prefix_ids_by_budget[budget]
        want_s_ids = sb.suffix_ids_by_budget[budget]

        target_prefixes = [p_by_id[mid] for mid in want_p_ids if mid in p_by_id]
        target_suffixes = [s_by_id[mid] for mid in want_s_ids if mid in s_by_id]

        p_hit_prob = (
            sum(m.weight for m in target_prefixes) / rec.prefix_total_weight
            if rec.prefix_total_weight > 0
            else 0.0
        )
        s_hit_prob = (
            sum(m.weight for m in target_suffixes) / rec.suffix_total_weight
            if rec.suffix_total_weight > 0
            else 0.0
        )
        combined_1p1s = p_hit_prob * s_hit_prob
        expected_rolls = round(1.0 / combined_1p1s, 2) if combined_1p1s > 0 else None

        p_2draw = _prob_at_least_one_in_two_draws(rec.prefixes, {m.mod_id for m in target_prefixes})
        s_2draw = _prob_at_least_one_in_two_draws(rec.suffixes, {m.mod_id for m in target_suffixes})
        combined_2p2s = p_2draw * s_2draw

        slot_rx = _compile_mods_stash_regex(
            f"tablet_slot_{idx}_{rec.slug.lower()}",
            [*target_prefixes, *target_suffixes],
            [*rec.prefixes, *rec.suffixes],
            negate=False,
            max_chars=POE2_STASH_REGEX_MAX_CHARS,
            usage_note=(
                f"Slot {idx} ({rec.base_name}): paste into Stash Search while rolling target "
                "prefixes & suffixes."
            ),
        )

        for m in target_suffixes:
            all_target_mods_ordered.append(m)
        for m in target_prefixes:
            all_target_mods_ordered.append(m)
        if target_suffixes:
            priority_target_mods.append(target_suffixes[0])
        if target_prefixes:
            priority_target_mods.append(target_prefixes[0])

        slot_plans.append(
            TabletSlotPlan(
                slot=idx,
                tablet_base=rec.base_name,
                base_group_slug=rec.slug,
                role=sb.role,
                target_rarity=target_rarity,
                target_prefixes=target_prefixes,
                target_suffixes=target_suffixes,
                any_target_prefix_probability_pct=round(100.0 * p_hit_prob, 4),
                any_target_suffix_probability_pct=round(100.0 * s_hit_prob, 4),
                combined_1p1s_probability_pct=round(100.0 * combined_1p1s, 4),
                expected_rolls_1p1s=expected_rolls,
                combined_2p2s_at_least_one_each_pct=round(100.0 * combined_2p2s, 4),
                slot_regex=slot_rx,
            )
        )

    combined_rx = _compile_mods_stash_regex(
        f"tablet_plan_{resolved_goal}",
        all_target_mods_ordered,
        planned_scope_mods,
        negate=False,
        max_chars=POE2_STASH_REGEX_MAX_CHARS,
        usage_note=(
            f"Combined {resolved_goal} ({budget}) Stash Search regex across your "
            f"{effective_slots}-slot Map Device Tablet loadout (strictly <=50 chars)."
        ),
    )
    if combined_rx.false_negatives > 0 or not combined_rx.within_client_limit:
        all_planned_ids = {m.mod_id for m in all_target_mods_ordered}
        core_mods: list[TabletModOption] = []
        seen_ids: set[str] = set()
        for cand in priority_target_mods:
            if cand.mod_id not in seen_ids:
                seen_ids.add(cand.mod_id)
                core_mods.append(cand)
        core_rx = _compile_mods_stash_regex(
            f"tablet_plan_{resolved_goal}",
            core_mods,
            planned_scope_mods,
            negate=False,
            max_chars=POE2_STASH_REGEX_MAX_CHARS,
            usage_note=(
                f"Core {resolved_goal} ({budget}) Stash Search regex fitting <=50 chars; "
                "use each slot's `slot_regex` for full per-tablet rolling."
            ),
            neutral_mod_ids=all_planned_ids,
        )
        if core_rx.within_client_limit and core_rx.false_negatives == 0:
            combined_rx = core_rx
        else:
            kept_mods: list[TabletModOption] = []
            for cand in core_mods:
                trial = [*kept_mods, cand]
                trial_rx = _compile_mods_stash_regex(
                    f"tablet_plan_{resolved_goal}",
                    trial,
                    planned_scope_mods,
                    negate=False,
                    max_chars=POE2_STASH_REGEX_MAX_CHARS,
                    usage_note=(
                        f"Core {resolved_goal} ({budget}) Stash Search regex fitting <=50 chars; "
                        "use each slot's `slot_regex` for full per-tablet rolling."
                    ),
                    neutral_mod_ids=all_planned_ids,
                )
                if trial_rx.within_client_limit and trial_rx.false_negatives == 0:
                    kept_mods = trial
                    combined_rx = trial_rx

    map_device_notes = [
        f"Socket all {effective_slots} Precursor Tablet(s) directly into the personal Map Device "
        "alongside your Waystone (PoE2 0.5.5 holds up to 3 Tablets; Lost Tower slotting is gone).",
        "Waystone Revive Rule: 4-mod Rare Waystones grant 2 revives (safe default), while 6-mod "
        "Waystones have 0 revives — a single death bricks the map and forfeits Tablet uses.",
        (
            "Budget Mode (juice): Craft 2P+2S Rare Tablets (Regal + Exalted) and consider "
            "Ancient Infuser corruption only on surplus bases."
            if budget == "juice"
            else (
                "Budget Mode (starter): Roll 1P+1S Magic Tablets with Transmutation/Augmentation "
                "for fast, cheap hits before scaling into 2P+2S Rares."
                if budget == "starter"
                else "Budget Mode (mid): Target clean 1P+1S Magic tablets first, then Regal + "
                "Exalt your best top-tier rolls to 2P+2S Rares."
            )
        ),
    ]

    return TabletPlanReport(
        patch=POE2_PATCH,
        goal=resolved_goal,
        budget=budget,
        requested_slots=slots,
        effective_slots=effective_slots,
        max_map_device_slots=POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
        avoided_mechanics=avoided_names,
        atlas_master=blueprint.atlas_master,
        atlas_master_nodes=list(blueprint.atlas_master_nodes),
        slots=slot_plans,
        stash_regex=combined_rx,
        map_device_notes=map_device_notes,
        atlas_synergy_notes=list(blueprint.synergy_notes),
        warnings=warnings,
    )


def run_tablet_tool(
    mode: TabletToolMode = "plan",
    *,
    goal: str = "currency",
    slots: int = POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
    budget: TabletBudget = "mid",
    avoid_mechanics: Sequence[str] | str | None = None,
    tablet: str | None = None,
    item_text: str | None = None,
    tablets: Sequence[str] | str | None = None,
    want: Sequence[str] | str | None = None,
    avoid: Sequence[str] | str | None = None,
    preset: str | None = None,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    db_path: Path | None = None,
) -> TabletPlanReport | TabletInspectReport | TabletRegexReport:
    """Unified entrypoint for CLI (`poe2 wiki tablet`) and MCP (`poe2_tablet_plan`)."""
    if mode == "plan":
        return plan_tablets(
            goal=goal,
            slots=slots,
            budget=budget,
            avoid_mechanics=_coerce_str_list(avoid_mechanics) or None,
            db_path=db_path,
        )
    if mode == "inspect":
        return inspect_tablet(
            tablet=tablet,
            item_text=item_text,
            db_path=db_path,
        )
    if mode == "regex":
        return compile_tablet_regex(
            tablets=_coerce_str_list(tablets) or None,
            want=_coerce_str_list(want) or None,
            avoid=_coerce_str_list(avoid) or None,
            preset=preset,
            max_chars=max_chars,
            db_path=db_path,
        )
    raise ValueError(
        f"Unsupported tablet tool mode {mode!r}; expected 'plan', 'inspect', or 'regex'."
    )
