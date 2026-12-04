# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import httpx
from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, GameRealm, get_game_realm
from poe2brain.crafting.planner import (
    CraftingPlanner,
    PriceBook,
    _bone_family_for_base,
)
from poe2brain.crafting.pool import (
    CraftingMod,
    CraftingState,
    ModEntry,
    ModPoolEngine,
    PoolEvalResult,
    TargetSpec,
    exact_three_choice_unveil_prob,
)
from poe2brain.crafting.profit_pricing import build_sanitized_crafting_prices
from poe2brain.models.common import AffixSide, Poe2Model
from poe2brain.models.items import ItemRarity
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.item_parser import parse_clipboard_item

__all__ = [
    "CraftNextOption",
    "CraftNextReport",
    "CraftSweetspotReport",
    "DilutionTrap",
    "IlvlBreakpoint",
    "StopLossVerdict",
    "find_craft_sweetspot",
    "recommend_craft_next",
]

StopLossVerdict = Literal["already_complete", "continue", "sell_or_restart", "buy_finished"]


class CraftNextOption(Poe2Model):
    lever_name: str
    omen_name: str | None = None
    action_label: str
    lever_id: str
    action_cost_ex: float
    hit_probability: float
    collateral_brick_prob: float
    expected_step_cost_ex: float | None = None
    eligible_pool_weight: int = 0
    target_weight: int = 0
    is_recovery_step: bool = False
    notes: str = ""


class CraftNextReport(Poe2Model):
    base_type: str
    base_group_slug: str
    item_level: int
    rarity: str
    prefix_count: int
    suffix_count: int
    max_prefixes: int
    max_suffixes: int
    open_prefixes: int
    open_suffixes: int
    has_fractured: bool = False
    has_desecrated: bool = False
    existing_mods: list[str] = Field(default_factory=list)
    matched_targets: list[str] = Field(default_factory=list)
    missing_targets: list[str] = Field(default_factory=list)
    options: list[CraftNextOption] = Field(default_factory=list)
    recommended_option: CraftNextOption | None = None
    stop_loss_verdict: StopLossVerdict
    estimated_remaining_cost_ex: float | None = None
    fresh_craft_cost_ex: float | None = None
    buy_price_ex: float | None = None
    base_cost_ex: float = 0.0
    stop_loss_rationale: str
    league: str = DEFAULT_LEAGUE
    price_source: str = "fallback_reference_0.5.5"
    protect_existing: bool = True
    warnings: list[str] = Field(default_factory=list)


class DilutionTrap(Poe2Model):
    family_id: str
    affix_side: AffixSide
    stat_text: str
    unlock_ilvl: int
    avoided_weight: int
    tier_count: int = 1


class IlvlBreakpoint(Poe2Model):
    ilvl: int
    eligible_pool_weight: int
    target_weight: int
    hit_probability_pct: float
    expected_attempts: float | None = None
    newly_unlocked_dilution_families: list[str] = Field(default_factory=list)
    newly_unlocked_dilution_weight: int = 0


class CraftSweetspotReport(Poe2Model):
    base_type: str
    base_group_slug: str
    base_drop_level: int
    lever_name: str
    lever_min_mod_level_floor: int
    target_descriptions: list[str] = Field(default_factory=list)
    target_families: list[str] = Field(default_factory=list)
    affix_sides_evaluated: list[AffixSide] = Field(default_factory=list)
    unlock_ilvl: int
    min_ilvl: int
    max_ilvl: int
    optimal_ilvl: int
    optimal_hit_probability_pct: float
    optimal_expected_attempts: float | None = None
    ilvl82_hit_probability_pct: float | None = None
    ilvl84_hit_probability_pct: float | None = None
    improvement_vs_ilvl82_pct: float | None = None
    improvement_vs_ilvl84_pct: float | None = None
    dilution_traps_avoided: list[DilutionTrap] = Field(default_factory=list)
    breakpoints: list[IlvlBreakpoint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _resolve_currency_prices(
    league: str,
    *,
    offline_prices: bool,
) -> tuple[dict[str, float], str, list[str]]:
    if offline_prices or get_game_realm() == GameRealm.CN:
        prices, _, _, source, anomalies = build_sanitized_crafting_prices(None, league)
        if get_game_realm() == GameRealm.CN and not offline_prices:
            source = "offline_reference_0.5.5_not_tencent_prices"
        return prices, source, anomalies

    try:
        with EconomyService() as econ:
            prices, _, _, source, anomalies = build_sanitized_crafting_prices(econ, league)
        return prices, source, anomalies
    except (httpx.HTTPError, OSError):
        prices, _, _, source, anomalies = build_sanitized_crafting_prices(None, league)
        return prices, source, anomalies


def _enumerate_next_candidates(
    engine: ModPoolEngine,
    state: CraftingState,
    missing_specs: list[TargetSpec],
    missing_target_ids: set[str],
    protected_ids: set[str],
) -> list[tuple[str, list[str], bool]]:
    """Enumerate all active-patch legal `(lever_name, omens, is_recovery)` actions."""
    seen: set[tuple[str, tuple[str, ...]]] = set()
    candidates: list[tuple[str, list[str], bool]] = []

    def _add(lever_name: str, omens: list[str], *, is_recovery: bool = False) -> None:
        key = (lever_name, tuple(omens))
        if key in seen:
            return
        seen.add(key)
        candidates.append((lever_name, omens, is_recovery))

    if state.rarity == ItemRarity.NORMAL:
        for lv_name, oms in (
            ("Orb of Transmutation", []),
            ("Greater Orb of Transmutation", []),
            ("Perfect Orb of Transmutation", []),
            ("Orb of Alchemy", []),
            ("Orb of Alchemy", ["Omen of Sinistral Alchemy"]),
            ("Orb of Alchemy", ["Omen of Dextral Alchemy"]),
        ):
            _add(lv_name, oms)
        return candidates

    if state.rarity == ItemRarity.MAGIC:
        if state.has_open_prefix(ItemRarity.MAGIC) or state.has_open_suffix(ItemRarity.MAGIC):
            for lv_name in (
                "Orb of Augmentation",
                "Greater Orb of Augmentation",
                "Perfect Orb of Augmentation",
            ):
                _add(lv_name, [])
        for reg in ("Regal Orb", "Greater Regal Orb", "Perfect Regal Orb"):
            _add(reg, [])
            _add(reg, ["Omen of Sinistral Coronation"])
            _add(reg, ["Omen of Dextral Coronation"])
        for ess in engine.list_levers("essence", active_only=True):
            if ess.forced_mods and any(
                mid in missing_target_ids for mid in ess.forced_mods.values()
            ):
                _add(ess.name, [])
        needs_magic_clear = (
            any(sp.is_family_blocked_by_junk(state) for sp in missing_specs)
            or (
                any(sp.affix_side == AffixSide.PREFIX for sp in missing_specs)
                and not state.has_open_prefix(ItemRarity.MAGIC)
            )
            or (
                any(sp.affix_side == AffixSide.SUFFIX for sp in missing_specs)
                and not state.has_open_suffix(ItemRarity.MAGIC)
            )
        )
        if needs_magic_clear and state.mods:
            _add("Orb of Annulment", [], is_recovery=True)
        return candidates

    if state.rarity == ItemRarity.RARE:
        max_p, max_s = state.max_slots_for_rarity(ItemRarity.RARE)
        open_p = max(0, max_p - state.prefix_count)
        open_s = max(0, max_s - state.suffix_count)
        open_total = open_p + open_s

        for ex in ("Exalted Orb", "Greater Exalted Orb", "Perfect Exalted Orb"):
            if open_total > 0:
                _add(ex, [])
            if open_p > 0:
                _add(ex, ["Omen of Sinistral Exaltation"])
            if open_s > 0:
                _add(ex, ["Omen of Dextral Exaltation"])
            if open_total >= 2:
                _add(ex, ["Omen of Greater Exaltation"])
            if open_total > 0 and state.quality > 0 and state.catalyst_tag:
                _add(ex, ["Omen of Catalysing Exaltation"])

        if state.mods:
            for ch in ("Chaos Orb", "Greater Chaos Orb", "Perfect Chaos Orb"):
                _add(ch, [])
                _add(ch, ["Omen of Whittling"])
                _add(ch, ["Omen of Sinistral Erasure"])
                _add(ch, ["Omen of Dextral Erasure"])

            for cat in ("perfect_or_corrupted_essence", "alloy"):
                for lv in engine.list_levers(cat, active_only=True):
                    if lv.name == "Essence of the Abyss":
                        continue
                    if not any(mid in missing_target_ids for mid in lv.forced_mods.values()):
                        continue
                    _add(lv.name, [])
                    _add(lv.name, ["Omen of Sinistral Crystallisation"])
                    _add(lv.name, ["Omen of Dextral Crystallisation"])

        if not state.has_desecrated:
            bfam = _bone_family_for_base(state.base)
            if bfam:
                has_desec_target = any(
                    m.mod_id in missing_target_ids
                    for m in engine.get_mod_tiers(state.base.poe2db_slug, "desecrated")
                )
                bone_tiers = ["Preserved", "Ancient"]
                if state.ilvl <= 64:
                    bone_tiers.insert(0, "Gnawed")
                for bt in bone_tiers:
                    bname = f"{bt} {bfam}"
                    _add(bname, [])
                    _add(bname, ["Omen of Sinistral Necromancy"])
                    _add(bname, ["Omen of Dextral Necromancy"])
                    if has_desec_target:
                        _add(bname, ["Omen of Abyssal Echoes"])
                        if bfam in ("Jawbone", "Collarbone"):
                            for b_omen in (
                                "Omen of the Liege",
                                "Omen of the Blackblooded",
                                "Omen of the Sovereign",
                            ):
                                _add(bname, [b_omen])
                                _add(bname, [b_omen, "Omen of Abyssal Echoes"])

        # Recovery / unblocking Annulment moves
        has_unprotected_desecrated = any(
            m.is_desecrated and not m.fractured and m.mod_id not in protected_ids
            for m in state.mods
        )
        if has_unprotected_desecrated:
            _add("Orb of Annulment", ["Omen of Light"], is_recovery=True)

        need_p_space = any(
            sp.affix_side == AffixSide.PREFIX
            and (open_p == 0 or sp.is_family_blocked_by_junk(state))
            for sp in missing_specs
        )
        need_s_space = any(
            sp.affix_side == AffixSide.SUFFIX
            and (open_s == 0 or sp.is_family_blocked_by_junk(state))
            for sp in missing_specs
        )
        if need_p_space and state.prefix_count > 0:
            _add("Orb of Annulment", ["Omen of Sinistral Annulment"], is_recovery=True)
        if need_s_space and state.suffix_count > 0:
            _add("Orb of Annulment", ["Omen of Dextral Annulment"], is_recovery=True)
        if (need_p_space or need_s_space) and state.mods:
            _add("Orb of Annulment", [], is_recovery=True)

    return candidates


def _format_existing_mod(mod: CraftingMod) -> str:
    flags: list[str] = [mod.affix_side.value, f"T{mod.display_tier}", f"req={mod.required_level}"]
    if mod.fractured:
        flags.append("fractured")
    if mod.is_desecrated:
        flags.append("desecrated")
    first_line = mod.stat_text.splitlines()[0] if mod.stat_text else mod.mod_id
    return f"{first_line} ({', '.join(flags)})"


def _has_irreversible_fracture_block(
    state: CraftingState,
    missing_specs: list[TargetSpec],
) -> str | None:
    for sp in missing_specs:
        if any(m.fractured and sp.family_id in m.families for m in state.mods):
            return (
                f"Fractured modifier occupies family {sp.family_id!r}, permanently blocking "
                f"target {sp.label}."
            )
    max_p, max_s = state.max_slots_for_rarity(ItemRarity.RARE)
    frac_p = sum(1 for m in state.mods if m.fractured and m.affix_side == AffixSide.PREFIX)
    frac_s = sum(1 for m in state.mods if m.fractured and m.affix_side == AffixSide.SUFFIX)
    miss_p = sum(1 for sp in missing_specs if sp.affix_side == AffixSide.PREFIX)
    miss_s = sum(1 for sp in missing_specs if sp.affix_side == AffixSide.SUFFIX)
    if frac_p + miss_p > max_p:
        return (
            f"Fractured prefix(es) leave insufficient prefix slots ({max_p - frac_p}) "
            f"for {miss_p} missing prefix target(s)."
        )
    if frac_s + miss_s > max_s:
        return (
            f"Fractured suffix(es) leave insufficient suffix slots ({max_s - frac_s}) "
            f"for {miss_s} missing suffix target(s)."
        )
    return None


def recommend_craft_next(
    engine: ModPoolEngine,
    planner: CraftingPlanner,
    *,
    item_text: str,
    target_mods: Sequence[str],
    buy_price_ex: float | None = None,
    base_cost_ex: float | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    protect_existing: bool = True,
    max_options: int = 8,
) -> CraftNextReport:
    """Recommend optimal next crafting step and stop-loss verdict for a Ctrl+C PoE2 item."""
    targets = [t.strip() for t in target_mods if t and t.strip()]
    if not targets:
        raise ValueError("recommend_craft_next requires at least one target modifier.")
    if max_options < 1:
        raise ValueError(f"max_options must be >= 1, got {max_options}.")
    if buy_price_ex is not None and buy_price_ex <= 0:
        raise ValueError(f"buy_price_ex must be positive when provided, got {buy_price_ex}.")
    if base_cost_ex is not None and base_cost_ex < 0:
        raise ValueError(f"base_cost_ex must be >= 0 when provided, got {base_cost_ex}.")

    # Guard against removed levers passed accidentally as target names
    for t in targets:
        t_low = t.lower()
        if "homogenis" in t_low or "homogeniz" in t_low or "recombinat" in t_low:
            engine.resolve_lever(t)

    parsed_item = parse_clipboard_item(item_text)
    state = engine.parse_state_from_item(parsed_item)
    eff_base_cost = float(base_cost_ex) if base_cost_ex is not None else 0.0

    specs = [engine.resolve_target(state.base.poe2db_slug, t, state.ilvl) for t in targets]
    matched_specs = [sp for sp in specs if sp.is_satisfied_by(state)]
    missing_specs = [sp for sp in specs if not sp.is_satisfied_by(state)]

    max_p, max_s = state.max_slots_for_rarity(
        ItemRarity.RARE if state.rarity == ItemRarity.NORMAL else state.rarity
    )
    open_p = max(0, max_p - state.prefix_count)
    open_s = max(0, max_s - state.suffix_count)

    prices, price_source, anomalies = _resolve_currency_prices(
        league, offline_prices=offline_prices
    )
    price_book = PriceBook.build(prices, use_fallback_prices=True)
    warnings: list[str] = []
    if anomalies:
        warnings.extend(anomalies[:3])

    existing_mod_labels = [_format_existing_mod(m) for m in state.mods]
    matched_labels = [sp.label for sp in matched_specs]
    missing_labels = [sp.label for sp in missing_specs]

    # Case 1: All target modifiers already present on the item
    if not missing_specs:
        return CraftNextReport(
            base_type=state.base.name,
            base_group_slug=state.base.poe2db_slug,
            item_level=state.ilvl,
            rarity=state.rarity.value,
            prefix_count=state.prefix_count,
            suffix_count=state.suffix_count,
            max_prefixes=max_p,
            max_suffixes=max_s,
            open_prefixes=open_p,
            open_suffixes=open_s,
            has_fractured=state.has_fractured,
            has_desecrated=state.has_desecrated,
            existing_mods=existing_mod_labels,
            matched_targets=matched_labels,
            missing_targets=[],
            options=[],
            recommended_option=None,
            stop_loss_verdict="already_complete",
            estimated_remaining_cost_ex=0.0,
            fresh_craft_cost_ex=None,
            buy_price_ex=round(buy_price_ex, 2) if buy_price_ex is not None else None,
            base_cost_ex=round(eff_base_cost, 2),
            stop_loss_rationale=(
                f"All {len(matched_specs)} target modifier(s) are already hit on this "
                f"{state.base.name} (ilvl {state.ilvl}); stop crafting to preserve the item."
            ),
            league=league,
            price_source=price_source,
            protect_existing=protect_existing,
            warnings=warnings,
        )

    # Fresh craft benchmark cost (includes eff_base_cost per attempted fresh base)
    fresh_plan = planner.plan_craft(
        base=state.base.name,
        ilvl=state.ilvl,
        target_mods=targets,
        currency_prices_ex=prices,
        starting_state=None,
        base_cost_ex=eff_base_cost,
        league=league,
        n_sims=600,
        seed=42,
        use_fallback_prices=True,
    )
    fresh_craft_cost_ex = round(fresh_plan.expected_cost_exalted, 2)

    # Check unmodifiable states (Corrupted / Mirrored / Fractured lock-out)
    unmodifiable_reason: str | None = None
    if parsed_item.corrupted:
        unmodifiable_reason = "Item is Corrupted and cannot be modified further."
    elif parsed_item.mirrored:
        unmodifiable_reason = "Item is Mirrored and cannot be modified further."
    else:
        unmodifiable_reason = _has_irreversible_fracture_block(state, missing_specs)

    if unmodifiable_reason is not None:
        warnings.append(unmodifiable_reason)
        if buy_price_ex is not None and buy_price_ex <= fresh_craft_cost_ex:
            verdict: StopLossVerdict = "buy_finished"
            rationale = (
                f"{unmodifiable_reason} Buying finished ({buy_price_ex:.1f} Ex) beats "
                f"starting a fresh craft ({fresh_craft_cost_ex:.1f} Ex)."
            )
        else:
            verdict = "sell_or_restart"
            rationale = (
                f"{unmodifiable_reason} Sell or salvage this item and start fresh "
                f"(estimated fresh craft: {fresh_craft_cost_ex:.1f} Ex)."
            )
        return CraftNextReport(
            base_type=state.base.name,
            base_group_slug=state.base.poe2db_slug,
            item_level=state.ilvl,
            rarity=state.rarity.value,
            prefix_count=state.prefix_count,
            suffix_count=state.suffix_count,
            max_prefixes=max_p,
            max_suffixes=max_s,
            open_prefixes=open_p,
            open_suffixes=open_s,
            has_fractured=state.has_fractured,
            has_desecrated=state.has_desecrated,
            existing_mods=existing_mod_labels,
            matched_targets=matched_labels,
            missing_targets=missing_labels,
            options=[],
            recommended_option=None,
            stop_loss_verdict=verdict,
            estimated_remaining_cost_ex=None,
            fresh_craft_cost_ex=fresh_craft_cost_ex,
            buy_price_ex=round(buy_price_ex, 2) if buy_price_ex is not None else None,
            base_cost_ex=round(eff_base_cost, 2),
            stop_loss_rationale=rationale,
            league=league,
            price_source=price_source,
            protect_existing=protect_existing,
            warnings=warnings,
        )

    # Identify protected mods (matched targets, or existing high-tier non-blocking mods)
    blocked_target_families = {
        sp.family_id for sp in missing_specs if sp.is_family_blocked_by_junk(state)
    }
    protected_ids: set[str] = set()
    if protect_existing:
        for sp in matched_specs:
            protected_ids.update(sp.matching_mod_ids)
        if not protected_ids and state.mods:
            high_tier = [
                m
                for m in state.mods
                if not m.fractured
                and (m.display_tier <= 3 or m.is_desecrated)
                and not any(f in blocked_target_families for f in m.families)
            ]
            if high_tier:
                protected_ids.update(m.mod_id for m in high_tier)

    missing_target_ids: set[str] = {mid for sp in missing_specs for mid in sp.matching_mod_ids}
    candidate_specs = _enumerate_next_candidates(
        engine, state, missing_specs, missing_target_ids, protected_ids
    )

    options: list[CraftNextOption] = []
    for lv_name, om_list, is_recovery in candidate_specs:
        res: PoolEvalResult = engine.evaluate_action(
            state,
            missing_target_ids,
            lv_name,
            om_list,
            protected_mod_ids=protected_ids,
        )
        if res.hit_probability <= 0.0:
            continue
        step_cost = price_book.action_cost(res.lever, res.omens, use_category_fallback=True)
        if step_cost is None or step_cost <= 0.0:
            continue

        exp_step_cost = step_cost / res.hit_probability
        omen_str = " + ".join(o.name for o in res.omens) if res.omens else None
        action_label = f"{res.lever.name} + {omen_str}" if omen_str else res.lever.name

        note_parts: list[str] = []
        if is_recovery:
            note_parts.append("Recovery/unblock step")
        if res.notes:
            note_parts.append(res.notes)
        if protect_existing and protected_ids:
            note_parts.append(f"collateral_risk={res.collateral_remove_probability:.1%}")

        options.append(
            CraftNextOption(
                lever_name=res.lever.name,
                omen_name=omen_str,
                action_label=action_label,
                lever_id=(
                    "+".join([res.lever.lever_id, *(o.lever_id for o in res.omens)])
                    if res.omens
                    else res.lever.lever_id
                ),
                action_cost_ex=round(step_cost, 4),
                hit_probability=round(res.hit_probability, 6),
                collateral_brick_prob=round(res.collateral_remove_probability, 6),
                expected_step_cost_ex=round(exp_step_cost, 3),
                eligible_pool_weight=res.eligible_pool_weight,
                target_weight=res.target_weight,
                is_recovery_step=is_recovery,
                notes="; ".join(note_parts),
            )
        )

    # Prioritize 0% collateral safety first (when protecting existing mods), direct hits
    # over pure slot-clearing recoveries within the same safety tier, then lowest E[step cost].
    use_safety_priority = protect_existing and bool(protected_ids)
    options.sort(
        key=lambda opt: (
            (0 if opt.collateral_brick_prob == 0.0 else 1) if use_safety_priority else 0,
            1 if opt.is_recovery_step else 0,
            round(opt.collateral_brick_prob, 6) if use_safety_priority else 0.0,
            opt.expected_step_cost_ex if opt.expected_step_cost_ex is not None else float("inf"),
            -opt.hit_probability,
        )
    )
    ranked_options = options[:max_options]
    recommended = ranked_options[0] if ranked_options else None

    # Estimate remaining cost to finish from current item state (sunk base cost = 0)
    if state.rarity == ItemRarity.NORMAL and not state.mods:
        est_remaining_ex: float | None = round(max(0.0, fresh_craft_cost_ex - eff_base_cost), 2)
    else:
        rem_plan = planner.plan_craft(
            base=state.base.name,
            ilvl=state.ilvl,
            target_mods=targets,
            currency_prices_ex=prices,
            starting_state=state,
            base_cost_ex=0.0,
            league=league,
            n_sims=600,
            seed=42,
            use_fallback_prices=True,
        )
        if rem_plan.policy_steps and rem_plan.expected_cost_exalted > 0.0:
            est_remaining_ex = round(rem_plan.expected_cost_exalted, 2)
        elif recommended is not None and recommended.expected_step_cost_ex is not None:
            est_remaining_ex = round(recommended.expected_step_cost_ex, 2)
        else:
            est_remaining_ex = None

    # Stop-loss decision: minimize expected future Exalted spend across continue / restart / buy
    if est_remaining_ex is None:
        if buy_price_ex is not None and buy_price_ex <= fresh_craft_cost_ex:
            verdict = "buy_finished"
            rationale = (
                f"No feasible continuation path on current item; buy finished "
                f"({buy_price_ex:.1f} Ex) vs fresh craft ({fresh_craft_cost_ex:.1f} Ex)."
            )
        else:
            verdict = "sell_or_restart"
            rationale = (
                f"No feasible continuation path on current item; sell/abandon and restart fresh "
                f"(~{fresh_craft_cost_ex:.1f} Ex)."
            )
    elif (
        buy_price_ex is not None
        and buy_price_ex < est_remaining_ex
        and buy_price_ex <= fresh_craft_cost_ex
    ):
        verdict = "buy_finished"
        rationale = (
            f"Buy finished item at {buy_price_ex:.1f} Ex: saves "
            f"{est_remaining_ex - buy_price_ex:.1f} Ex vs finishing this item "
            f"({est_remaining_ex:.1f} Ex) and beats a fresh craft ({fresh_craft_cost_ex:.1f} Ex)."
        )
    elif est_remaining_ex > fresh_craft_cost_ex * 1.05:
        verdict = "sell_or_restart"
        extra_buy = f" (market finished: {buy_price_ex:.1f} Ex)" if buy_price_ex is not None else ""
        rationale = (
            f"Cut losses and sell/restart: finishing this item costs ~{est_remaining_ex:.1f} Ex, "
            f"which is {est_remaining_ex - fresh_craft_cost_ex:.1f} Ex more than starting a fresh "
            f"craft ({fresh_craft_cost_ex:.1f} Ex, base={eff_base_cost:.1f} Ex){extra_buy}."
        )
    else:
        verdict = "continue"
        savings_vs_fresh = fresh_craft_cost_ex - est_remaining_ex
        buy_note = (
            f" and undercuts market buy price ({buy_price_ex:.1f} Ex)"
            if buy_price_ex is not None
            else ""
        )
        rationale = (
            f"Continue crafting: finishing from current state costs ~{est_remaining_ex:.1f} Ex "
            f"vs {fresh_craft_cost_ex:.1f} Ex fresh (saves {max(0.0, savings_vs_fresh):.1f} Ex)"
            f"{buy_note}."
        )

    return CraftNextReport(
        base_type=state.base.name,
        base_group_slug=state.base.poe2db_slug,
        item_level=state.ilvl,
        rarity=state.rarity.value,
        prefix_count=state.prefix_count,
        suffix_count=state.suffix_count,
        max_prefixes=max_p,
        max_suffixes=max_s,
        open_prefixes=open_p,
        open_suffixes=open_s,
        has_fractured=state.has_fractured,
        has_desecrated=state.has_desecrated,
        existing_mods=existing_mod_labels,
        matched_targets=matched_labels,
        missing_targets=missing_labels,
        options=ranked_options,
        recommended_option=recommended,
        stop_loss_verdict=verdict,
        estimated_remaining_cost_ex=est_remaining_ex,
        fresh_craft_cost_ex=fresh_craft_cost_ex,
        buy_price_ex=round(buy_price_ex, 2) if buy_price_ex is not None else None,
        base_cost_ex=round(eff_base_cost, 2),
        stop_loss_rationale=rationale,
        league=league,
        price_source=price_source,
        protect_existing=protect_existing,
        warnings=warnings,
    )


def find_craft_sweetspot(
    engine: ModPoolEngine,
    *,
    base: str,
    target_mods: Sequence[str],
    lever_name: str = "Exalted Orb",
    min_ilvl: int = 1,
    max_ilvl: int = 84,
) -> CraftSweetspotReport:
    """Find the optimal item level minimizing unwanted mod-pool dilution for target modifiers."""
    targets = [t.strip() for t in target_mods if t and t.strip()]
    if not targets:
        raise ValueError("find_craft_sweetspot requires at least one target modifier.")
    if min_ilvl < 1:
        raise ValueError(f"min_ilvl must be >= 1, got {min_ilvl}.")
    if max_ilvl < min_ilvl:
        raise ValueError(f"max_ilvl ({max_ilvl}) must be >= min_ilvl ({min_ilvl}).")

    base_entry = engine.resolve_base(base)
    lever = engine.resolve_lever(lever_name)
    if lever.category not in ("orb", "bone") or lever.min_mod_level_floor is None:
        raise ValueError(
            f"find_craft_sweetspot requires a weighted pool-rolling orb or bone, "
            f"got {lever.name!r} (category={lever.category!r})."
        )

    eff_max_ilvl = max_ilvl
    if lever.max_item_level is not None:
        eff_max_ilvl = min(eff_max_ilvl, lever.max_item_level)
        if eff_max_ilvl < min_ilvl:
            raise ValueError(
                f"{lever.name} has max item level {lever.max_item_level}, "
                f"below min_ilvl={min_ilvl}."
            )

    is_bone = lever.category == "bone"
    pool_mode = "desecrated_combined" if is_bone else "normal"
    active_pools = ("normal", "desecrated") if is_bone else ("normal",)
    floor = lever.min_mod_level_floor or 1

    # Resolve target specs at full tier availability (ilvl >= 100) so explicit tiers like
    # "T1 ..." are never silently downgraded when max_ilvl is below the target's unlock_ilvl.
    specs = [
        engine.resolve_target(base_entry.poe2db_slug, t, ilvl=max(100, eff_max_ilvl))
        for t in targets
    ]
    all_target_ids: set[str] = set()
    target_family_ids: set[str] = set()
    sides_set: set[AffixSide] = set()
    per_target_min_unlocks: list[int] = []

    for sp in specs:
        rollable = [
            e for e in sp.matching_entries if e.source_pool in active_pools and e.weight > 0
        ]
        if not rollable:
            raise ValueError(
                f"Target {sp.label!r} has no weighted rollable tiers for {lever.name} "
                f"on {base_entry.name} ({base_entry.poe2db_slug})."
            )
        per_target_min_unlocks.append(min(e.required_level for e in rollable))
        all_target_ids.update(e.mod_id for e in rollable)
        target_family_ids.add(sp.family_id)
        sides_set.add(sp.affix_side)

    unlock_ilvl = max(min_ilvl, max(per_target_min_unlocks))
    if unlock_ilvl > eff_max_ilvl:
        raise ValueError(
            f"Targets require ilvl >= {unlock_ilvl}, exceeding max_ilvl={eff_max_ilvl}."
        )

    side_constraint: AffixSide | None
    if sides_set == {AffixSide.PREFIX}:
        side_constraint = AffixSide.PREFIX
    elif sides_set == {AffixSide.SUFFIX}:
        side_constraint = AffixSide.SUFFIX
    else:
        side_constraint = None

    # Collect every unique required_level breakpoint in SQLite mod_tiers for this base group
    pool_mods: list[ModEntry] = []
    for pname in active_pools:
        pool_mods.extend(engine.get_mod_tiers(base_entry.poe2db_slug, pname))

    raw_levels: set[int] = {
        m.required_level
        for m in pool_mods
        if m.weight > 0
        and m.affix_side in sides_set
        and unlock_ilvl <= m.required_level <= eff_max_ilvl
    }
    raw_levels.add(unlock_ilvl)
    for anchor in (75, 81, 82, 84):
        if unlock_ilvl <= anchor <= eff_max_ilvl:
            raw_levels.add(anchor)
    candidate_ilvls = sorted(raw_levels)

    def _eval_at_ilvl(ilvl_val: int) -> tuple[list[tuple[ModEntry, int]], int, int, float]:
        st = CraftingState(base=base_entry, ilvl=ilvl_val, rarity=ItemRarity.RARE)
        elig = engine.eligible_pool(
            st,
            source_pool=pool_mode,
            target_rarity=ItemRarity.RARE,
            side_constraint=side_constraint,
            min_mod_level=floor,
        )
        tot_w = sum(w for _, w in elig)
        hit_w = sum(w for m, w in elig if m.mod_id in all_target_ids)
        if is_bone:
            prob = exact_three_choice_unveil_prob(elig, all_target_ids)
        else:
            prob = (hit_w / tot_w) if tot_w > 0 else 0.0
        return elig, tot_w, hit_w, prob

    breakpoints: list[IlvlBreakpoint] = []
    exact_probs_by_ilvl: dict[int, float] = {}
    elig_by_ilvl: dict[int, list[tuple[ModEntry, int]]] = {}

    for cand_ilvl in candidate_ilvls:
        elig, tot_w, hit_w, prob = _eval_at_ilvl(cand_ilvl)
        exact_probs_by_ilvl[cand_ilvl] = prob
        elig_by_ilvl[cand_ilvl] = elig

        # Unwanted dilution families whose tier(s) unlock right at cand_ilvl
        new_dil_weight_by_fam: dict[str, int] = {}
        new_dil_total_w = 0
        for m, w in elig:
            if m.required_level == cand_ilvl and m.mod_id not in all_target_ids:
                new_dil_total_w += w
                new_dil_weight_by_fam[m.family_id] = new_dil_weight_by_fam.get(m.family_id, 0) + w
        sorted_new_fams = [
            fam
            for fam, _ in sorted(
                new_dil_weight_by_fam.items(),
                key=lambda kv: (-kv[1], kv[0]),
            )
        ]

        breakpoints.append(
            IlvlBreakpoint(
                ilvl=cand_ilvl,
                eligible_pool_weight=tot_w,
                target_weight=hit_w,
                hit_probability_pct=round(prob * 100.0, 4),
                expected_attempts=round(1.0 / prob, 3) if prob > 0.0 else None,
                newly_unlocked_dilution_families=sorted_new_fams,
                newly_unlocked_dilution_weight=new_dil_total_w,
            )
        )

    # Optimal ilvl: highest exact hit probability; ties broken by lowest ilvl
    best_bp = max(
        breakpoints,
        key=lambda bp: (round(exact_probs_by_ilvl[bp.ilvl], 10), -bp.ilvl),
    )
    opt_ilvl = best_bp.ilvl
    opt_prob = exact_probs_by_ilvl[opt_ilvl]

    def _ref_prob(ref_ilvl: int) -> float | None:
        if ref_ilvl < unlock_ilvl:
            return None
        if lever.max_item_level is not None and ref_ilvl > lever.max_item_level:
            return None
        if ref_ilvl in exact_probs_by_ilvl:
            return exact_probs_by_ilvl[ref_ilvl]
        _, _, _, p = _eval_at_ilvl(ref_ilvl)
        return p

    p82 = _ref_prob(82)
    p84 = _ref_prob(84)
    imp82 = round(((opt_prob - p82) / p82) * 100.0, 2) if (p82 is not None and p82 > 0.0) else None
    imp84 = round(((opt_prob - p84) / p84) * 100.0, 2) if (p84 is not None and p84 > 0.0) else None

    # Compute exact dilution traps locked out by stopping at opt_ilvl vs eff_max_ilvl
    elig_opt_ids = {m.mod_id for m, _ in elig_by_ilvl[opt_ilvl]}
    elig_max = elig_by_ilvl[candidate_ilvls[-1]]
    traps_acc: dict[tuple[str, AffixSide], dict[str, object]] = {}
    for m, w in elig_max:
        if m.mod_id in all_target_ids or m.mod_id in elig_opt_ids:
            continue
        if m.required_level <= opt_ilvl:
            continue
        key = (m.family_id, m.affix_side)
        if key not in traps_acc:
            traps_acc[key] = {
                "stat_text": m.stat_text.splitlines()[0] if m.stat_text else m.family_id,
                "unlock_ilvl": m.required_level,
                "avoided_weight": w,
                "tier_count": 1,
            }
        else:
            rec = traps_acc[key]
            rec["avoided_weight"] = int(rec["avoided_weight"]) + w
            rec["tier_count"] = int(rec["tier_count"]) + 1
            if m.required_level < int(rec["unlock_ilvl"]):
                rec["unlock_ilvl"] = m.required_level

    dilution_traps = [
        DilutionTrap(
            family_id=fam_id,
            affix_side=side,
            stat_text=str(info["stat_text"]),
            unlock_ilvl=int(info["unlock_ilvl"]),
            avoided_weight=int(info["avoided_weight"]),
            tier_count=int(info["tier_count"]),
        )
        for (fam_id, side), info in sorted(
            traps_acc.items(),
            key=lambda kv: (-int(kv[1]["avoided_weight"]), int(kv[1]["unlock_ilvl"]), kv[0][0]),
        )
    ]

    warnings: list[str] = []
    if opt_ilvl < base_entry.drop_level:
        warnings.append(
            f"{base_entry.name} has base drop_level={base_entry.drop_level}; "
            f"optimal ilvl {opt_ilvl} applies to lower-drop-level bases in "
            f"{base_entry.poe2db_slug} (or re-run with min_ilvl={base_entry.drop_level})."
        )

    return CraftSweetspotReport(
        base_type=base_entry.name,
        base_group_slug=base_entry.poe2db_slug,
        base_drop_level=base_entry.drop_level,
        lever_name=lever.name,
        lever_min_mod_level_floor=floor,
        target_descriptions=[sp.label for sp in specs],
        target_families=sorted(target_family_ids),
        affix_sides_evaluated=sorted(sides_set, key=lambda s: s.value),
        unlock_ilvl=unlock_ilvl,
        min_ilvl=min_ilvl,
        max_ilvl=eff_max_ilvl,
        optimal_ilvl=opt_ilvl,
        optimal_hit_probability_pct=best_bp.hit_probability_pct,
        optimal_expected_attempts=best_bp.expected_attempts,
        ilvl82_hit_probability_pct=round(p82 * 100.0, 4) if p82 is not None else None,
        ilvl84_hit_probability_pct=round(p84 * 100.0, 4) if p84 is not None else None,
        improvement_vs_ilvl82_pct=imp82,
        improvement_vs_ilvl84_pct=imp84,
        dilution_traps_avoided=dilution_traps,
        breakpoints=breakpoints,
        warnings=warnings,
    )
