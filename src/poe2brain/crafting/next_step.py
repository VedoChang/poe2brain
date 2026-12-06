# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, GameRealm, get_game_realm
from poe2brain.crafting.pool import (
    CraftingMod,
    CraftingState,
    ModEntry,
    ModPoolEngine,
    PoolEvalResult,
    TargetSpec,
    exact_three_choice_unveil_prob,
)
from poe2brain.models.common import AffixSide, Poe2Model
from poe2brain.models.items import ItemRarity

if TYPE_CHECKING:
    from poe2brain.crafting.planner import CraftingPlanner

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
    miss_cost_ex: float | None = None
    expected_total_cost_ex: float | None = None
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
    flex_groups: list[dict[str, Any]] = Field(default_factory=list)
    jackpot_hits: list[dict[str, Any]] = Field(default_factory=list)
    options: list[CraftNextOption] = Field(default_factory=list)
    recommended_option: CraftNextOption | None = None
    stop_loss_verdict: StopLossVerdict
    sell_jackpot_recommended: bool = False
    estimated_remaining_cost_ex: float | None = None
    continue_ev_ex: float | None = None
    restart_ev_ex: float | None = None
    sell_jackpot_ev_ex: float | None = None
    ev_savings_continuing_ex: float | None = None
    fresh_craft_cost_ex: float | None = None
    buy_price_ex: float | None = None
    base_cost_ex: float = 0.0
    stop_loss_rationale: str
    solver_mode: Literal["bellman_v1", "hypergraph_v2"] = "bellman_v1"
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


_EMPTY_EE2_BUNDLE: Any = None


def _parse_item_for_crafting(item_text: str, engine: ModPoolEngine) -> tuple[Any, CraftingState]:
    """Parse clipboard text into `(ParsedItem, CraftingState)` without loading EE2 trade stats.

    `ModPoolEngine.parse_state_from_item` matches mods directly against SQLite `mod_tiers`,
    so loading the 100ms Trade2 EE2 stat bundle is only needed as a fallback when a Magic item's
    affixed name cannot be resolved directly by `engine.resolve_base`.
    """
    global _EMPTY_EE2_BUNDLE
    from pathlib import Path

    from poe2brain.trade.ee2_bundle import EE2Bundle
    from poe2brain.trade.item_parser import parse_clipboard_item

    if _EMPTY_EE2_BUNDLE is None:
        _EMPTY_EE2_BUNDLE = EE2Bundle(
            data_dir=Path("."),
            manifest={},
            stats=[],
            items=[],
            remnants={},
            item_drops=[],
            stat_by_match_str={},
            stat_by_ref={},
            items_by_name={},
            items_by_any_name={},
            base_item_names_desc=[],
            trade_tag_by_name={},
            augment_by_trade_id={},
            official_stats_by_domain={},
            official_stats_flat=[],
        )

    parsed_item = parse_clipboard_item(item_text, bundle=_EMPTY_EE2_BUNDLE)
    try:
        state = engine.parse_state_from_item(parsed_item)
        return parsed_item, state
    except ValueError:
        if parsed_item.rarity == ItemRarity.MAGIC:
            parsed_full = parse_clipboard_item(item_text)
            return parsed_full, engine.parse_state_from_item(parsed_full)
        raise


def _resolve_currency_prices(
    league: str,
    *,
    offline_prices: bool,
) -> tuple[dict[str, float], str, list[str]]:
    if offline_prices or get_game_realm() == GameRealm.CN:
        from poe2brain.crafting.planner import get_reference_crafting_prices

        ref_prices = get_reference_crafting_prices()
        prices: dict[str, float] = {k: float(v) for k, v in ref_prices.items() if v > 0}
        source = (
            "offline_reference_0.5.5_not_tencent_prices"
            if (get_game_realm() == GameRealm.CN and not offline_prices)
            else "fallback_reference_0.5.5"
        )
        return prices, source, []

    import httpx

    from poe2brain.crafting.profit_pricing import build_sanitized_crafting_prices
    from poe2brain.trade.economy import EconomyService

    try:
        with EconomyService() as econ:
            prices, _, _, source, anomalies = build_sanitized_crafting_prices(econ, league)
        return prices, source, anomalies
    except (httpx.HTTPError, OSError):
        prices, _, _, source, anomalies = build_sanitized_crafting_prices(None, league)
        return prices, source, anomalies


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


def _recommend_craft_next_v2(
    engine: ModPoolEngine,
    planner: CraftingPlanner,
    *,
    item_text: str,
    target_mods: Sequence[str],
    flex_exprs: Sequence[str],
    jackpot_exprs: Sequence[str],
    buy_price_ex: float | None,
    base_cost_ex: float | None,
    league: str,
    offline_prices: bool,
    protect_existing: bool,
    max_options: int,
) -> CraftNextReport:
    """Hypergraph SSP v2 next-step advisor with `--flex`, `--jackpot`, and stop-loss EV."""
    from poe2brain.crafting.hypergraph import (
        HypergraphPlanSolution,
        HypergraphSspSolver,
        JackpotSpec,
        _estimate_jackpot_resale_ex,
        _guard_removed_lever_in_target,
        parse_flex_expression,
        parse_jackpot_expression,
    )
    from poe2brain.crafting.planner import PriceBook

    wants = [t.strip() for t in target_mods if t and t.strip()]
    flexes = [f.strip() for f in flex_exprs if f and f.strip()]
    jps_raw = [j.strip() for j in jackpot_exprs if j and j.strip()]
    if not wants and not flexes:
        raise ValueError(
            "recommend_craft_next requires at least one --target/--want or --flex modifier."
        )

    for w in wants:
        _guard_removed_lever_in_target(engine, w)

    parsed_item, state = _parse_item_for_crafting(item_text, engine)
    eff_base_cost = float(base_cost_ex) if base_cost_ex is not None else 0.0
    slug = state.base.poe2db_slug

    prices, price_source, anomalies = _resolve_currency_prices(
        league, offline_prices=offline_prices
    )
    price_book = PriceBook.build(prices, use_fallback_prices=True)
    warnings: list[str] = []
    if anomalies:
        warnings.extend(anomalies[:3])

    want_specs = [engine.resolve_target(slug, w, state.ilvl) for w in wants]
    flex_raw_groups: list[tuple[int, str, list[TargetSpec]]] = []
    for f_expr in flexes:
        req_cnt, alts = parse_flex_expression(f_expr)
        for alt in alts:
            _guard_removed_lever_in_target(engine, alt)
        flex_raw_groups.append(
            (req_cnt, f_expr, [engine.resolve_target(slug, alt, state.ilvl) for alt in alts])
        )

    jackpot_specs: list[JackpotSpec] = []
    for jp_expr in jps_raw:
        mod_q, explicit_ex = parse_jackpot_expression(
            jp_expr, divine_rate_ex=price_book.divine_rate_ex
        )
        _guard_removed_lever_in_target(engine, mod_q)
        jp_sp = engine.resolve_target(slug, mod_q, state.ilvl)
        if explicit_ex is None:
            est_ex = _estimate_jackpot_resale_ex(
                engine, state.base, state.ilvl, jp_sp, price_book, eff_base_cost
            )
            jackpot_specs.append(
                JackpotSpec(spec=jp_sp, resale_ex=est_ex, pricing_source="auto_estimated")
            )
            warnings.append(f"Auto-estimated jackpot resale for {jp_sp.label} at {est_ex:.1f} Ex.")
        else:
            jackpot_specs.append(
                JackpotSpec(spec=jp_sp, resale_ex=explicit_ex, pricing_source="explicit")
            )

    # Evaluate current item progress against want + flex + jackpot
    matched_labels: list[str] = []
    missing_labels: list[str] = []
    missing_specs: list[TargetSpec] = []
    matched_specs: list[TargetSpec] = []
    for sp in want_specs:
        if sp.is_satisfied_by(state):
            matched_specs.append(sp)
            matched_labels.append(sp.label)
        else:
            missing_specs.append(sp)
            missing_labels.append(sp.label)

    flex_progress: list[dict[str, Any]] = []
    all_flex_satisfied = True
    for req_cnt, f_expr, alt_specs in flex_raw_groups:
        m_alts = [sp for sp in alt_specs if sp.is_satisfied_by(state)]
        u_alts = [sp for sp in alt_specs if not sp.is_satisfied_by(state)]
        satisfied = len(m_alts) >= req_cnt
        for sp in m_alts:
            if sp not in matched_specs:
                matched_specs.append(sp)
                matched_labels.append(sp.label)
        if not satisfied:
            all_flex_satisfied = False
            for sp in u_alts:
                if sp not in missing_specs:
                    missing_specs.append(sp)
            missing_labels.append(
                f"FLEX {req_cnt - len(m_alts)} more of: " + " | ".join(sp.label for sp in u_alts)
            )
        flex_progress.append(
            {
                "expression": f_expr,
                "required_count": req_cnt,
                "matched_count": len(m_alts),
                "satisfied": satisfied,
                "matched": [sp.label for sp in m_alts],
                "remaining_candidates": [sp.label for sp in u_alts],
            }
        )

    hit_jackpots: list[JackpotSpec] = sorted(
        [jp for jp in jackpot_specs if jp.spec.is_satisfied_by(state)],
        key=lambda j: -j.resale_ex,
    )
    jackpot_hits_out = [
        {
            "label": jp.spec.label,
            "family_id": jp.spec.family_id,
            "resale_ex": round(jp.resale_ex, 2),
            "pricing_source": jp.pricing_source,
        }
        for jp in hit_jackpots
    ]

    max_p, max_s = state.max_slots_for_rarity(
        ItemRarity.RARE if state.rarity == ItemRarity.NORMAL else state.rarity
    )
    open_p = max(0, max_p - state.prefix_count)
    open_s = max(0, max_s - state.suffix_count)
    existing_mod_labels = [_format_existing_mod(m) for m in state.mods]

    warnings.extend(engine.find_essence_tier_shortcuts(state.base, state.ilvl, missing_specs))

    goal_complete = (
        len(matched_specs) >= len(want_specs)
        and all(sp.is_satisfied_by(state) for sp in want_specs)
        and all_flex_satisfied
    )
    if goal_complete:
        return CraftNextReport(
            base_type=state.base.name,
            base_group_slug=slug,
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
            flex_groups=flex_progress,
            jackpot_hits=jackpot_hits_out,
            options=[],
            recommended_option=None,
            stop_loss_verdict="already_complete",
            estimated_remaining_cost_ex=0.0,
            continue_ev_ex=0.0,
            restart_ev_ex=None,
            sell_jackpot_ev_ex=None,
            ev_savings_continuing_ex=None,
            fresh_craft_cost_ex=None,
            buy_price_ex=round(buy_price_ex, 2) if buy_price_ex is not None else None,
            base_cost_ex=round(eff_base_cost, 2),
            stop_loss_rationale=(
                f"All want and flex targets are already satisfied on this {state.base.name} "
                f"(ilvl {state.ilvl}); stop crafting to preserve the item."
            ),
            solver_mode="hypergraph_v2",
            league=league,
            price_source=price_source,
            protect_existing=protect_existing,
            warnings=warnings,
        )

    # Implicit high-tier mod protection when caller only named missing targets
    # (never promote an explicit --jackpot mod into a conjunctive want requirement!)
    extra_prot_mods: list[CraftingMod] = []
    extra_prot_penalty = 0.0
    solver_want_specs = list(want_specs)
    all_user_specs = list(want_specs) + [sp for _, _, alts in flex_raw_groups for sp in alts]
    jackpot_fams = {jp.spec.family_id for jp in jackpot_specs}
    if protect_existing:
        implicit_mods = [
            pm
            for pm in planner._identify_implicit_protected_mods(state, all_user_specs)
            if pm.family_id not in jackpot_fams
        ]
        if implicit_mods:
            total_atoms_now = len({sp.family_id for sp in all_user_specs})
            if total_atoms_now + len(implicit_mods) <= 4:
                existing_fams = {sp.family_id for sp in all_user_specs}
                for pm in implicit_mods:
                    if pm.family_id not in existing_fams:
                        solver_want_specs.append(planner._spec_for_existing_mod(slug, pm))
                        existing_fams.add(pm.family_id)
            else:
                extra_prot_mods = implicit_mods
                extra_prot_penalty = planner._estimate_protected_reacquire_penalty(
                    state.base,
                    state.ilvl,
                    implicit_mods,
                    price_book,
                    eff_base_cost,
                    use_fallback_prices=True,
                )

    unmodifiable_reason: str | None = None
    if parsed_item.corrupted:
        unmodifiable_reason = "Item is Corrupted and cannot be modified further."
    elif parsed_item.mirrored:
        unmodifiable_reason = "Item is Mirrored and cannot be modified further."
    else:
        unmodifiable_reason = _has_irreversible_fracture_block(
            state, [sp for sp in want_specs if not sp.is_satisfied_by(state)]
        )

    solver = HypergraphSspSolver(
        engine,
        state.base,
        state.ilvl,
        want_specs=solver_want_specs,
        flex_raw_groups=flex_raw_groups,
        jackpots=jackpot_specs,
        price_book=price_book,
        base_cost_ex=eff_base_cost,
        can_restart=True,
        use_fallback_prices=True,
        init_state=state,
        extra_protected_mods=extra_prot_mods,
        extra_protected_penalty_ex=extra_prot_penalty,
    )
    defer_frac = bool(not state.has_fractured and solver._actions_rare_frac)
    states, state_to_id, transitions, normal_id, init_id = solver.build_graph(
        include_normal_anchor=True,
        allow_fracture=not defer_frac,
    )
    solver._normal_id_ref = normal_id
    base_pol = solver._build_proper_initial_policy(len(states), transitions, normal_id)
    opt_pol = solver._solve_policy_iteration(states, transitions, normal_id, base_pol)
    opt_met = solver.evaluate_policy_exact(states, transitions, normal_id, opt_pol)
    if defer_frac and solver._may_fracture_improve(
        states, opt_met.values_net, opt_met.restart_net_ex
    ):
        states, state_to_id, transitions, normal_id, init_id = solver.build_graph(
            include_normal_anchor=True,
            allow_fracture=True,
        )
        solver._normal_id_ref = normal_id
        base_pol = solver._build_proper_initial_policy(len(states), transitions, normal_id)
        opt_pol = solver._solve_policy_iteration(states, transitions, normal_id, base_pol)
        opt_met = solver.evaluate_policy_exact(states, transitions, normal_id, opt_pol)

    restart_ev_ex = (
        round(opt_met.restart_net_ex, 2) if math.isfinite(opt_met.restart_net_ex) else 0.0
    )
    sell_jp_ev: float | None = (
        round(restart_ev_ex - hit_jackpots[0].resale_ex, 2) if hit_jackpots else None
    )

    if unmodifiable_reason is not None:
        warnings.append(unmodifiable_reason)
        if buy_price_ex is not None and buy_price_ex <= restart_ev_ex:
            verdict: StopLossVerdict = "buy_finished"
            rationale = (
                f"{unmodifiable_reason} Buying finished ({buy_price_ex:.1f} Ex) beats "
                f"starting a fresh craft ({restart_ev_ex:.1f} Ex)."
            )
        else:
            verdict = "sell_or_restart"
            jp_note = (
                f" Sell jackpot ({hit_jackpots[0].spec.label}, "
                f"+{hit_jackpots[0].resale_ex:.1f} Ex) "
                f"for net restart EV {sell_jp_ev:.1f} Ex."
                if hit_jackpots and sell_jp_ev is not None
                else f" Fresh craft EV: {restart_ev_ex:.1f} Ex."
            )
            rationale = f"{unmodifiable_reason}{jp_note}"
        return CraftNextReport(
            base_type=state.base.name,
            base_group_slug=slug,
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
            flex_groups=flex_progress,
            jackpot_hits=jackpot_hits_out,
            options=[],
            recommended_option=None,
            stop_loss_verdict=verdict,
            sell_jackpot_recommended=bool(hit_jackpots),
            estimated_remaining_cost_ex=None,
            continue_ev_ex=None,
            restart_ev_ex=restart_ev_ex,
            sell_jackpot_ev_ex=sell_jp_ev,
            ev_savings_continuing_ex=None,
            fresh_craft_cost_ex=restart_ev_ex,
            buy_price_ex=round(buy_price_ex, 2) if buy_price_ex is not None else None,
            base_cost_ex=round(eff_base_cost, 2),
            stop_loss_rationale=rationale,
            solver_mode="hypergraph_v2",
            league=league,
            price_source=price_source,
            protect_existing=protect_existing,
            warnings=warnings,
        )

    sol = HypergraphPlanSolution(
        states=states,
        state_to_id=state_to_id,
        actions=solver.actions,
        transitions=transitions,
        normal_state_id=normal_id,
        init_state_id=init_id,
        can_restart=True,
        want_specs=solver.want_specs,
        flex_groups=solver.flex_groups,
        atom_specs=solver.atom_specs,
        jackpots=solver.jackpots,
        solver=solver,
        optimal_metrics=opt_met,
    )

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
            protected_ids.update(m.mod_id for m in high_tier)

    missing_target_ids: set[str] = {mid for sp in missing_specs for mid in sp.matching_mod_ids}
    legal_specs = engine.enumerate_legal_actions(
        state,
        missing_target_ids,
        include_recovery=True,
        missing_specs=missing_specs,
        protected_ids=protected_ids,
    )

    options: list[CraftNextOption] = []
    for act_spec in legal_specs:
        res: PoolEvalResult = engine.evaluate_action(
            state,
            missing_target_ids,
            act_spec.lever_name,
            list(act_spec.omens),
            protected_mod_ids=protected_ids,
        )
        if res.hit_probability <= 0.0:
            continue
        step_cost = price_book.action_cost(res.lever, res.omens, use_category_fallback=True)
        if step_cost is None or step_cost <= 0.0:
            continue

        exp_step_cost = step_cost / res.hit_probability
        q_eval = sol.q_value_for_action(
            init_id, res.lever.name, [o.name for o in res.omens], opt_met
        )
        if q_eval is not None and math.isfinite(q_eval[0]):
            q_total, miss_cost, _p_prog, p_jp = q_eval
        else:
            miss_cost = (1.0 - res.hit_probability) * restart_ev_ex
            q_total = step_cost + miss_cost
            p_jp = 0.0

        omen_str = " + ".join(o.name for o in res.omens) if res.omens else None
        action_label = f"{res.lever.name} + {omen_str}" if omen_str else res.lever.name
        note_parts: list[str] = []
        if act_spec.is_recovery:
            note_parts.append("Recovery/unblock step")
        if res.notes:
            note_parts.append(res.notes)
        if protect_existing and protected_ids:
            note_parts.append(f"collateral_risk={res.collateral_remove_probability:.1%}")
        if p_jp > 0.0:
            note_parts.append(f"jackpot_hit={p_jp:.2%}")
        note_parts.append(f"E[total]={q_total:.2f} Ex (vs restart={restart_ev_ex:.2f} Ex)")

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
                miss_cost_ex=round(miss_cost, 3),
                expected_total_cost_ex=round(q_total, 3),
                eligible_pool_weight=res.eligible_pool_weight,
                target_weight=res.target_weight,
                is_recovery_step=act_spec.is_recovery,
                notes="; ".join(note_parts),
            )
        )

    use_safety_priority = protect_existing and bool(protected_ids)
    options.sort(
        key=lambda opt: (
            (0 if opt.collateral_brick_prob == 0.0 else 1) if use_safety_priority else 0,
            opt.expected_total_cost_ex if opt.expected_total_cost_ex is not None else float("inf"),
            -opt.hit_probability,
        )
    )
    ranked_options = options[:max_options]
    recommended = ranked_options[0] if ranked_options else None

    if state.rarity == ItemRarity.NORMAL and not state.mods:
        continue_ev_ex: float | None = round(max(0.0, restart_ev_ex - eff_base_cost), 2)
    elif recommended is not None and recommended.expected_total_cost_ex is not None:
        continue_ev_ex = round(recommended.expected_total_cost_ex, 2)
    else:
        continue_ev_ex = None

    savings_vs_restart: float | None = (
        round(restart_ev_ex - continue_ev_ex, 2) if continue_ev_ex is not None else None
    )
    sell_jp_rec = False

    if (
        sell_jp_ev is not None
        and hit_jackpots
        and (continue_ev_ex is None or sell_jp_ev < continue_ev_ex - 1e-6)
        and (buy_price_ex is None or sell_jp_ev <= buy_price_ex)
    ):
        verdict = "sell_or_restart"
        sell_jp_rec = True
        jp0 = hit_jackpots[0]
        cont_str = f"{continue_ev_ex:.1f} Ex" if continue_ev_ex is not None else "infeasible"
        rationale = (
            f"Stop and sell jackpot ({jp0.spec.label}, +{jp0.resale_ex:.1f} Ex resale): "
            f"selling & restarting has net EV {sell_jp_ev:.1f} Ex vs continuing ({cont_str}) "
            f"or plain restart ({restart_ev_ex:.1f} Ex)."
        )
    elif continue_ev_ex is None:
        if buy_price_ex is not None and buy_price_ex <= restart_ev_ex:
            verdict = "buy_finished"
            rationale = (
                f"No feasible continuation path on current item; buy finished "
                f"({buy_price_ex:.1f} Ex) vs fresh craft ({restart_ev_ex:.1f} Ex)."
            )
        else:
            verdict = "sell_or_restart"
            rationale = (
                f"No feasible continuation path on current item; sell/abandon and restart fresh "
                f"(~{restart_ev_ex:.1f} Ex)."
            )
    elif (
        buy_price_ex is not None and buy_price_ex < continue_ev_ex and buy_price_ex <= restart_ev_ex
    ):
        verdict = "buy_finished"
        rationale = (
            f"Buy finished item at {buy_price_ex:.1f} Ex: saves "
            f"{continue_ev_ex - buy_price_ex:.1f} Ex vs finishing this item "
            f"({continue_ev_ex:.1f} Ex) and beats fresh craft ({restart_ev_ex:.1f} Ex)."
        )
    elif continue_ev_ex > restart_ev_ex * 1.01:
        verdict = "sell_or_restart"
        rationale = (
            f"Cut losses and sell/restart: continuing has Hypergraph EV={continue_ev_ex:.1f} Ex, "
            f"which is {continue_ev_ex - restart_ev_ex:.1f} Ex more expensive than restarting on a "
            f"fresh base ({restart_ev_ex:.1f} Ex, base={eff_base_cost:.1f} Ex)."
        )
    else:
        verdict = "continue"
        save_ex = max(0.0, restart_ev_ex - continue_ev_ex)
        buy_note = (
            f" and undercuts market buy price ({buy_price_ex:.1f} Ex)"
            if buy_price_ex is not None
            else ""
        )
        rationale = (
            f"Continue crafting: Hypergraph SSP EV={continue_ev_ex:.1f} Ex vs fresh restart "
            f"{restart_ev_ex:.1f} Ex (saves {save_ex:.1f} Ex by continuing){buy_note}."
        )

    return CraftNextReport(
        base_type=state.base.name,
        base_group_slug=slug,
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
        flex_groups=flex_progress,
        jackpot_hits=jackpot_hits_out,
        options=ranked_options,
        recommended_option=recommended,
        stop_loss_verdict=verdict,
        sell_jackpot_recommended=sell_jp_rec,
        estimated_remaining_cost_ex=continue_ev_ex,
        continue_ev_ex=continue_ev_ex,
        restart_ev_ex=restart_ev_ex,
        sell_jackpot_ev_ex=sell_jp_ev,
        ev_savings_continuing_ex=savings_vs_restart,
        fresh_craft_cost_ex=restart_ev_ex,
        buy_price_ex=round(buy_price_ex, 2) if buy_price_ex is not None else None,
        base_cost_ex=round(eff_base_cost, 2),
        stop_loss_rationale=rationale,
        solver_mode="hypergraph_v2",
        league=league,
        price_source=price_source,
        protect_existing=protect_existing,
        warnings=warnings,
    )


def recommend_craft_next(
    engine: ModPoolEngine,
    planner: CraftingPlanner,
    *,
    item_text: str,
    target_mods: Sequence[str] = (),
    flex_exprs: Sequence[str] = (),
    jackpot_exprs: Sequence[str] = (),
    use_v2: bool = False,
    buy_price_ex: float | None = None,
    base_cost_ex: float | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    protect_existing: bool = True,
    max_options: int = 8,
) -> CraftNextReport:
    """Recommend optimal next crafting step via exact Bellman/Hypergraph Q*(s, a) and stop-loss."""
    if max_options < 1:
        raise ValueError(f"max_options must be >= 1, got {max_options}.")
    if buy_price_ex is not None and buy_price_ex <= 0:
        raise ValueError(f"buy_price_ex must be positive when provided, got {buy_price_ex}.")
    if base_cost_ex is not None and base_cost_ex < 0:
        raise ValueError(f"base_cost_ex must be >= 0 when provided, got {base_cost_ex}.")

    flex_list = [f.strip() for f in flex_exprs if f and f.strip()]
    jp_list = [j.strip() for j in jackpot_exprs if j and j.strip()]
    if use_v2 or flex_list or jp_list:
        return _recommend_craft_next_v2(
            engine,
            planner,
            item_text=item_text,
            target_mods=target_mods,
            flex_exprs=flex_list,
            jackpot_exprs=jp_list,
            buy_price_ex=buy_price_ex,
            base_cost_ex=base_cost_ex,
            league=league,
            offline_prices=offline_prices,
            protect_existing=protect_existing,
            max_options=max_options,
        )

    targets = [t.strip() for t in target_mods if t and t.strip()]
    if not targets:
        raise ValueError("recommend_craft_next requires at least one target modifier.")

    # Guard against removed / PoE1 levers passed accidentally as target names
    for t in targets:
        t_low = t.lower()
        if "homogenis" in t_low or "homogeniz" in t_low or "recombinat" in t_low:
            engine.resolve_lever(t)

    from poe2brain.crafting.planner import PriceBook

    parsed_item, state = _parse_item_for_crafting(item_text, engine)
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

    warnings.extend(engine.find_essence_tier_shortcuts(state.base, state.ilvl, missing_specs))

    existing_mod_labels = [_format_existing_mod(m) for m in state.mods]
    matched_labels = [sp.label for sp in matched_specs]
    missing_labels = [sp.label for sp in missing_specs]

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
            continue_ev_ex=0.0,
            restart_ev_ex=None,
            ev_savings_continuing_ex=None,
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

    unmodifiable_reason: str | None = None
    if parsed_item.corrupted:
        unmodifiable_reason = "Item is Corrupted and cannot be modified further."
    elif parsed_item.mirrored:
        unmodifiable_reason = "Item is Mirrored and cannot be modified further."
    else:
        unmodifiable_reason = _has_irreversible_fracture_block(state, missing_specs)

    if unmodifiable_reason is not None:
        fresh_sol = planner.solve_mdp(
            state.base,
            state.ilvl,
            specs,
            price_book,
            starting_state=None,
            base_cost_ex=eff_base_cost,
            can_restart=True,
            use_fallback_prices=True,
            protect_existing=False,
        )
        fresh_craft_cost_ex = round(fresh_sol.restart_cost_ex, 2)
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
            continue_ev_ex=None,
            restart_ev_ex=fresh_craft_cost_ex,
            ev_savings_continuing_ex=None,
            fresh_craft_cost_ex=fresh_craft_cost_ex,
            buy_price_ex=round(buy_price_ex, 2) if buy_price_ex is not None else None,
            base_cost_ex=round(eff_base_cost, 2),
            stop_loss_rationale=rationale,
            league=league,
            price_source=price_source,
            protect_existing=protect_existing,
            warnings=warnings,
        )

    # Solve unified exact Bellman MDP ONCE (covers both fresh Normal anchor and current state!)
    sol = planner.solve_mdp(
        state.base,
        state.ilvl,
        specs,
        price_book,
        starting_state=state,
        base_cost_ex=eff_base_cost,
        can_restart=True,
        use_fallback_prices=True,
        protect_existing=protect_existing,
        include_normal_anchor=True,
    )
    fresh_craft_cost_ex = (
        round(sol.restart_cost_ex, 2) if math.isfinite(sol.restart_cost_ex) else 0.0
    )
    init_id = sol.init_state_id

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
    legal_specs = engine.enumerate_legal_actions(
        state,
        missing_target_ids,
        include_recovery=True,
        missing_specs=missing_specs,
        protected_ids=protected_ids,
    )

    options: list[CraftNextOption] = []
    for act_spec in legal_specs:
        res: PoolEvalResult = engine.evaluate_action(
            state,
            missing_target_ids,
            act_spec.lever_name,
            list(act_spec.omens),
            protected_mod_ids=protected_ids,
        )
        if res.hit_probability <= 0.0:
            continue
        step_cost = price_book.action_cost(res.lever, res.omens, use_category_fallback=True)
        if step_cost is None or step_cost <= 0.0:
            continue

        exp_step_cost = step_cost / res.hit_probability
        q_eval = sol.eval_single_action_q(init_id, res.lever, res.omens, step_cost)
        if q_eval is not None and math.isfinite(q_eval[0]):
            q_total, miss_cost, _ = q_eval
        else:
            # Fallback if an action is outside the MDP action set (e.g. non-improving fracture)
            miss_cost = (1.0 - res.hit_probability) * fresh_craft_cost_ex
            q_total = step_cost + miss_cost

        omen_str = " + ".join(o.name for o in res.omens) if res.omens else None
        action_label = f"{res.lever.name} + {omen_str}" if omen_str else res.lever.name

        note_parts: list[str] = []
        if act_spec.is_recovery:
            note_parts.append("Recovery/unblock step")
        if res.notes:
            note_parts.append(res.notes)
        if protect_existing and protected_ids:
            note_parts.append(f"collateral_risk={res.collateral_remove_probability:.1%}")
        note_parts.append(f"E[total]={q_total:.2f} Ex (miss_cost={miss_cost:.2f} Ex)")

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
                miss_cost_ex=round(miss_cost, 3),
                expected_total_cost_ex=round(q_total, 3),
                eligible_pool_weight=res.eligible_pool_weight,
                target_weight=res.target_weight,
                is_recovery_step=act_spec.is_recovery,
                notes="; ".join(note_parts),
            )
        )

    # Rank strictly by exact Bellman Q*(s, a) = c(a) + E[V*(s')], honoring 0%-collateral
    # protection tier first when caller requested `protect_existing=True`.
    use_safety_priority = protect_existing and bool(protected_ids)
    options.sort(
        key=lambda opt: (
            (0 if opt.collateral_brick_prob == 0.0 else 1) if use_safety_priority else 0,
            opt.expected_total_cost_ex if opt.expected_total_cost_ex is not None else float("inf"),
            -opt.hit_probability,
        )
    )
    ranked_options = options[:max_options]
    recommended = ranked_options[0] if ranked_options else None

    # Exact Bellman remaining cost to continue from current item state (sunk base cost = 0)
    if state.rarity == ItemRarity.NORMAL and not state.mods:
        est_remaining_ex: float | None = round(max(0.0, fresh_craft_cost_ex - eff_base_cost), 2)
    elif recommended is not None and recommended.expected_total_cost_ex is not None:
        est_remaining_ex = round(recommended.expected_total_cost_ex, 2)
    else:
        est_remaining_ex = None

    # Stop-loss decision: directly consistent with Bellman V*(s) vs V_restart vs buy_price_ex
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
    elif est_remaining_ex > fresh_craft_cost_ex * 1.01:
        verdict = "sell_or_restart"
        extra_buy = f" (market finished: {buy_price_ex:.1f} Ex)" if buy_price_ex is not None else ""
        rationale = (
            f"Cut losses and sell/restart: continuing on this item has Bellman E[total]="
            f"{est_remaining_ex:.1f} Ex, which is {est_remaining_ex - fresh_craft_cost_ex:.1f} Ex "
            f"more than starting fresh ({fresh_craft_cost_ex:.1f} Ex, base={eff_base_cost:.1f} Ex)"
            f"{extra_buy}."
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
            f"Continue crafting: optimal Bellman path costs ~{est_remaining_ex:.1f} Ex "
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
        continue_ev_ex=est_remaining_ex,
        restart_ev_ex=fresh_craft_cost_ex,
        ev_savings_continuing_ex=(
            round(fresh_craft_cost_ex - est_remaining_ex, 2)
            if est_remaining_ex is not None
            else None
        ),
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
