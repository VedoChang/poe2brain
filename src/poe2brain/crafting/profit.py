# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import random
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting.planner import (
    CraftingPlanner,
    PriceBook,
    _percentile,
)
from poe2brain.crafting.pool import (
    AffixSide,
    BaseItemEntry,
    CraftingMod,
    CraftingState,
    ModEntry,
    ModPoolEngine,
    TargetSpec,
)
from poe2brain.crafting.profit_pricing import (
    _TIER_ORDER_CHAINS as _TIER_ORDER_CHAINS,
)
from poe2brain.crafting.profit_pricing import (
    MIN_TRUSTED_EXCHANGE_VOLUME_DIV as MIN_TRUSTED_EXCHANGE_VOLUME_DIV,
)
from poe2brain.crafting.profit_pricing import (
    build_sanitized_crafting_prices as build_sanitized_crafting_prices,
)
from poe2brain.crafting.profit_pricing import (
    build_trade_query_from_market_spec as build_trade_query_from_market_spec,
)
from poe2brain.crafting.profit_pricing import (
    classify_budget_tier as classify_budget_tier,
)
from poe2brain.crafting.profit_pricing import (
    lookup_crafting_input_price_ex,
    resolve_market_quote,
    score_recipe_evaluation,
)
from poe2brain.crafting.profit_specs import (
    BudgetTier as BudgetTier,
)
from poe2brain.crafting.profit_specs import (
    CraftProfitEvaluation as CraftProfitEvaluation,
)
from poe2brain.crafting.profit_specs import (
    CraftProfitScanReport as CraftProfitScanReport,
)
from poe2brain.crafting.profit_specs import (
    CraftRecipeSpec as CraftRecipeSpec,
)
from poe2brain.crafting.profit_specs import (
    CraftStageKind as CraftStageKind,
)
from poe2brain.crafting.profit_specs import (
    CraftStageSpec as CraftStageSpec,
)
from poe2brain.crafting.profit_specs import (
    MarketQuerySpec as MarketQuerySpec,
)
from poe2brain.crafting.profit_specs import (
    MarketQuoteSummary as MarketQuoteSummary,
)
from poe2brain.crafting.profit_specs import (
    RecipeExecutionStep as RecipeExecutionStep,
)
from poe2brain.crafting.profit_specs import (
    default_curated_recipes as default_curated_recipes,
)
from poe2brain.models.items import ItemRarity
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.trade2_client import Trade2Client

__all__ = [
    "BudgetTier",
    "CraftProfitEvaluation",
    "CraftProfitScanReport",
    "CraftProfitScanner",
    "CraftRecipeSpec",
    "CraftStageKind",
    "CraftStageSpec",
    "MIN_TRUSTED_EXCHANGE_VOLUME_DIV",
    "MarketQuerySpec",
    "MarketQuoteSummary",
    "RecipeExecutionStep",
    "build_sanitized_crafting_prices",
    "build_trade_query_from_market_spec",
    "classify_budget_tier",
    "default_curated_recipes",
    "format_craft_profit_slim",
]


def format_craft_profit_slim(report: CraftProfitScanReport) -> dict[str, Any]:
    """Build a compact (<15 KB) agent-friendly summary payload from `CraftProfitScanReport`."""
    slim_evals: list[dict[str, Any]] = []
    for ev in report.evaluations:
        exit_q = ev.exit_market_quote
        if exit_q.source == "live_trade2_securable" and exit_q.total_active_listings >= 5:
            confidence = "high_live_securable"
        elif exit_q.source == "live_trade2_securable":
            confidence = "low_liquidity_live"
        elif exit_q.source == "economy_service":
            confidence = "live_economy_quote"
        else:
            confidence = "reference_benchmark"

        slim_evals.append(
            {
                "rank": ev.rank,
                "recipe_id": ev.recipe_id,
                "name": ev.name,
                "budget_tier": ev.budget_tier,
                "base_type": ev.base_type,
                "ilvl": ev.ilvl,
                "expected_cost_divine": ev.expected_cost_divine,
                "exit_price_divine": ev.exit_price_divine,
                "profit_divine": ev.profit_divine,
                "expected_roi_pct": ev.expected_roi_pct,
                "p80_ex": ev.p80_ex,
                "success_prob_per_base": ev.success_probability_per_base,
                "competition_level": ev.competition_level,
                "margin_tier": ev.margin_tier,
                "confidence": confidence,
                "steps_count": len(ev.execution_steps),
            }
        )

    top_by_tier_ids = {
        tier: [ev.recipe_id for ev in evs[:5]] for tier, evs in report.top_by_tier.items()
    }
    return {
        "_payload_mode": "slim",
        "_hint": (
            "Pass --full (or full=True) for per-step playbooks, market quotes, and trade URLs."
        ),
        "league": report.league,
        "divine_rate_ex": report.divine_rate_ex,
        "chaos_rate_ex": report.chaos_rate_ex,
        "price_source": report.price_source,
        "live_trade_queries_used": report.live_trade_queries_used,
        "total_recipes_evaluated": report.total_recipes_evaluated,
        "profitable_count": report.profitable_count,
        "top_overall_ids": [ev.recipe_id for ev in report.top_overall],
        "top_by_tier_ids": top_by_tier_ids,
        "evaluations": slim_evals,
        "price_anomalies_count": len(report.price_anomalies_sanitized),
    }


class CraftProfitScanner:
    """Live PoE2 Patch 0.5.5 Crafting Profit, ROI, Tail-Risk & Liquidity Scanner."""

    def __init__(
        self,
        *,
        pool_engine: ModPoolEngine | None = None,
        planner: CraftingPlanner | None = None,
        economy: EconomyService | None = None,
        trade2: Trade2Client | None = None,
        bundle: EE2Bundle | None = None,
        trade_cache_ttl_seconds: float = 1800.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._owns_engine = pool_engine is None and planner is None
        self.engine = pool_engine or (planner.engine if planner is not None else ModPoolEngine())
        self.planner = planner or CraftingPlanner(self.engine)
        self._economy = economy
        self._owns_economy = False
        self._trade2 = trade2
        self._owns_trade2 = False
        self.bundle = bundle or get_default_bundle()
        self.trade_cache_ttl_seconds = trade_cache_ttl_seconds
        self._sleep_fn = sleep_fn
        self._live_trade_calls_made = 0

    def close(self) -> None:
        if self._owns_trade2 and self._trade2 is not None:
            self._trade2.close()
        if self._owns_economy and self._economy is not None:
            self._economy.close()
        if self._owns_engine:
            self.engine.close()

    def __enter__(self) -> CraftProfitScanner:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get_economy(self) -> EconomyService:
        if self._economy is None:
            self._economy = EconomyService()
            self._owns_economy = True
        return self._economy

    def _get_trade2(self) -> Trade2Client:
        if self._trade2 is None:
            self._trade2 = Trade2Client(economy=self._economy)
            self._owns_trade2 = True
        return self._trade2

    def default_recipes(self) -> list[CraftRecipeSpec]:
        return default_curated_recipes()

    def _lookup_price_ex(
        self, price_book: PriceBook, item_name: str, raw_map: Mapping[str, float]
    ) -> float:
        return lookup_crafting_input_price_ex(self.engine, price_book, item_name, raw_map)

    def _resolve_market_quote(
        self,
        spec: MarketQuerySpec,
        *,
        league: str,
        divine_rate_ex: float,
        allow_live_trade2: bool,
        max_trade_queries: int,
        trade_delay_seconds: float,
        is_exit: bool,
    ) -> MarketQuoteSummary:
        del divine_rate_ex
        quote, made_network_call = resolve_market_quote(
            spec,
            economy=self._economy,
            trade2_instance=self._trade2,
            get_trade2=self._get_trade2,
            bundle=self.bundle,
            league=league,
            allow_live_trade2=allow_live_trade2,
            live_trade_calls_made=self._live_trade_calls_made,
            max_trade_queries=max_trade_queries,
            trade_delay_seconds=trade_delay_seconds,
            trade_cache_ttl_seconds=self.trade_cache_ttl_seconds,
            is_exit=is_exit,
            sleep_fn=self._sleep_fn,
            query_builder=build_trade_query_from_market_spec,
        )
        if made_network_call:
            self._live_trade_calls_made += 1
        return quote

    def _simulate_recipe(
        self,
        recipe: CraftRecipeSpec,
        *,
        price_book: PriceBook,
        raw_prices_ex: Mapping[str, float],
        unit_base_cost_ex: float,
        league: str,
        n_sims: int,
        seed: int,
        include_planner_diagnostic: bool,
    ) -> tuple[
        float,  # expected_bases_used
        float,  # expected_craft_cost_ex
        float,  # p50_ex
        float,  # p80_ex
        float,  # p95_ex
        float,  # success_prob_per_base
        list[RecipeExecutionStep],
        float | None,  # planner_naive_cost_ex
        list[str],  # warnings
    ]:
        warnings: list[str] = []
        base_entry: BaseItemEntry = self.engine.resolve_base(recipe.base_type)

        # Caller-supplied shorthand recipe with `target_mods` and no explicit `stages`
        if not recipe.stages and recipe.target_mods:
            plan = self.planner.plan_craft(
                base=base_entry.name,
                ilvl=recipe.ilvl,
                target_mods=list(recipe.target_mods),
                currency_prices_ex=dict(raw_prices_ex),
                base_cost_ex=unit_base_cost_ex,
                league=league,
                n_sims=n_sims,
                seed=seed,
            )
            p_base = max(1e-6, float(plan.success_probability_per_base or 1.0))
            exp_bases = 1.0 / p_base
            tot_exp = float(plan.expected_cost_exalted)
            base_tot = min(tot_exp, unit_base_cost_ex * exp_bases)
            craft_only = max(0.0, tot_exp - base_tot)
            eff_bases = base_tot / unit_base_cost_ex if unit_base_cost_ex > 0 else exp_bases
            steps_out = [
                RecipeExecutionStep(
                    step_index=s.step_index,
                    stage_kind="planner",
                    action=s.recommended_action,
                    instruction=f"When {s.when_state}: apply {s.recommended_action}",
                    step_unit_cost_ex=s.step_cost_exalted,
                    step_hit_probability=s.transition_probability,
                    expected_stage_cost_ex=round(
                        s.step_cost_exalted / max(1e-6, s.transition_probability), 2
                    ),
                    on_miss=s.on_miss,
                )
                for s in plan.policy_steps
            ]
            return (
                eff_bases,
                craft_only,
                float(plan.p50_cost_exalted),
                float(plan.p80_cost_exalted),
                float(plan.p95_cost_exalted),
                p_base,
                steps_out,
                tot_exp,
                list(plan.warnings),
            )

        # Optional diagnostic check showing naive CraftingPlanner cost on the primary normal target
        planner_naive_ex: float | None = None
        if include_planner_diagnostic and recipe.stages:
            s0 = recipe.stages[0]
            if (
                s0.kind == "magic_opener"
                and isinstance(s0.target_mod, str)
                and not s0.accept_any_roll
            ):
                try:
                    naive_plan = self.planner.plan_craft(
                        base=base_entry.name,
                        ilvl=recipe.ilvl,
                        target_mods=[s0.target_mod],
                        currency_prices_ex=dict(raw_prices_ex),
                        base_cost_ex=unit_base_cost_ex,
                        league=league,
                        n_sims=400,
                        seed=seed,
                    )
                    planner_naive_ex = float(naive_plan.expected_cost_exalted)
                except Exception:
                    planner_naive_ex = None

        # Build analytical execution playbook + exact per-stage transition rules
        probe_state = CraftingState(
            base=base_entry, ilvl=recipe.ilvl, rarity=recipe.starting_rarity
        )
        protected_ids: set[str] = set()
        exec_steps: list[RecipeExecutionStep] = []

        # Pre-resolve stage metadata so Monte Carlo runs in microseconds per trial
        compiled_stages: list[dict[str, Any]] = []

        for idx, stg in enumerate(recipe.stages, start=1):
            if stg.kind == "magic_opener":
                assert stg.lever is not None
                lv1 = self.engine.resolve_lever(stg.lever)
                c1 = price_book.action_cost(lv1, ())
                if c1 is None:
                    raise ValueError(f"Unpriced lever {stg.lever!r}")

                if stg.accept_any_roll or stg.target_mod is None:
                    exec_steps.append(
                        RecipeExecutionStep(
                            step_index=idx,
                            stage_kind=stg.kind,
                            action=lv1.name,
                            instruction=stg.description,
                            step_unit_cost_ex=round(c1, 3),
                            step_hit_probability=1.0,
                            expected_stage_cost_ex=round(c1, 2),
                            on_miss="none (deterministic state advance)",
                        )
                    )
                    probe_state.rarity = ItemRarity.MAGIC
                    probe_state.mods.append(
                        CraftingMod(
                            mod_id=f"__opener_{idx}__",
                            mod_type=f"__opener_{idx}__",
                            family_id=f"__opener_{idx}__",
                            families=(f"__opener_{idx}__",),
                            affix_side=AffixSide.PREFIX,
                            display_tier=7,
                            required_level=1,
                            stat_text="Disposable Magic Prefix",
                        )
                    )
                    compiled_stages.append({"kind": "magic_any", "c1": c1})
                    continue

                spec: TargetSpec = self.engine.resolve_target(
                    base_entry.poe2db_slug, stg.target_mod, recipe.ilvl
                )
                t_ids = set(spec.matching_mod_ids)
                ev1 = self.engine.evaluate_action(probe_state, t_ids, lv1.name)
                if ev1.hit_probability <= 0:
                    raise ValueError(
                        f"Stage {idx} ({lv1.name}) has 0.0% hit probability for {spec.label} "
                        f"on {base_entry.name} ilvl {recipe.ilvl} ({ev1.notes})."
                    )
                p1 = ev1.hit_probability

                # Compute exact fraction of step-1 misses that leave the target's affix side open
                elig1 = self.engine.eligible_pool(
                    probe_state,
                    source_pool="normal",
                    target_rarity=ItemRarity.MAGIC,
                    min_mod_level=lv1.min_mod_level_floor or 1,
                )
                tot_w1 = sum(w for _, w in elig1)
                opp_side = (
                    AffixSide.PREFIX if spec.affix_side == AffixSide.SUFFIX else AffixSide.SUFFIX
                )
                opp_miss_w = sum(
                    w for m, w in elig1 if m.affix_side == opp_side and m.mod_id not in t_ids
                )
                p_open_side_after_miss = (opp_miss_w / tot_w1) if tot_w1 > 0 else 0.0

                use_aug = False
                c2 = 0.0
                p2_given_open = 0.0
                lv2_name = ""
                if stg.secondary_lever:
                    lv2 = self.engine.resolve_lever(stg.secondary_lever)
                    c2_raw = price_book.action_cost(lv2, ())
                    if c2_raw is not None:
                        tmp_m = CraftingState(
                            base=base_entry,
                            ilvl=recipe.ilvl,
                            rarity=ItemRarity.MAGIC,
                            mods=[
                                CraftingMod(
                                    "__opp__",
                                    "__opp__",
                                    "__opp__",
                                    ("__opp__",),
                                    opp_side,
                                    8,
                                    1,
                                    "opp",
                                )
                            ],
                        )
                        ev2 = self.engine.evaluate_action(tmp_m, t_ids, lv2.name)
                        if ev2.hit_probability > 0:
                            fresh_eff = (unit_base_cost_ex + c1) / p1
                            aug_eff = c2_raw / ev2.hit_probability
                            if aug_eff < fresh_eff * 1.15:
                                use_aug = True
                                c2 = c2_raw
                                p2_given_open = ev2.hit_probability
                                lv2_name = lv2.name

                p_comb = p1 + p_open_side_after_miss * p2_given_open if use_aug else p1
                mean_orb_per_try = c1 + (p_open_side_after_miss * c2 if use_aug else 0.0)
                act_lbl = f"{lv1.name}" + (f" -> (if open side) {lv2_name}" if use_aug else "")

                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action=act_lbl,
                        instruction=stg.description,
                        step_unit_cost_ex=round(mean_orb_per_try, 3),
                        step_hit_probability=round(p_comb, 6),
                        expected_stage_cost_ex=round(
                            (unit_base_cost_ex + mean_orb_per_try) / p_comb, 2
                        ),
                        on_miss="abandon_magic_base_and_restart",
                    )
                )

                top_hit: ModEntry = max(
                    ev1.matching_tiers, key=lambda e: (e.weight, -e.display_tier)
                )
                probe_state.rarity = ItemRarity.MAGIC
                probe_state.mods.append(CraftingMod.from_entry(top_hit))
                protected_ids.add(top_hit.mod_id)

                compiled_stages.append(
                    {
                        "kind": "magic_target",
                        "c1": c1,
                        "p1": p1,
                        "use_aug": use_aug,
                        "c2": c2,
                        "p_open": p_open_side_after_miss,
                        "p2": p2_given_open,
                        "hit_mod": CraftingMod.from_entry(top_hit),
                        "opp_side": opp_side,
                    }
                )

            elif stg.kind == "essence_regal":
                assert stg.lever is not None
                lv = self.engine.resolve_lever(stg.lever)
                cost = price_book.action_cost(lv, ())
                if cost is None:
                    raise ValueError(f"Unpriced essence {stg.lever!r}")
                forced = self.engine._lookup_forced_mod_entry(base_entry, lv)
                if forced is None:
                    raise ValueError(f"{lv.name} does not apply to {base_entry.name}")
                ev = self.engine.evaluate_action(probe_state, {forced.mod_id}, lv.name)
                if ev.hit_probability <= 0:
                    raise ValueError(f"{lv.name} failed on {base_entry.name}: {ev.notes}")

                probe_state.rarity = ItemRarity.RARE
                f_mod = CraftingMod.from_entry(forced)
                probe_state.mods.append(f_mod)
                protected_ids.add(forced.mod_id)

                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action=lv.name,
                        instruction=f"{stg.description} [{forced.stat_text}]",
                        step_unit_cost_ex=round(cost, 3),
                        step_hit_probability=1.0,
                        expected_stage_cost_ex=round(cost, 2),
                        on_miss="deterministic (100%)",
                    )
                )
                compiled_stages.append(
                    {"kind": "fixed", "cost": cost, "add_mod": f_mod, "rare": True}
                )

            elif stg.kind == "regal_step":
                assert stg.lever is not None
                lv = self.engine.resolve_lever(stg.lever)
                om_entries = [self.engine.resolve_lever(o) for o in stg.omens]
                cost = price_book.action_cost(lv, om_entries)
                if cost is None:
                    raise ValueError(f"Unpriced regal step {stg.lever!r}")
                side = next(
                    (o.omen_side_constraint for o in om_entries if o.omen_side_constraint),
                    AffixSide.PREFIX
                    if probe_state.prefix_count <= probe_state.suffix_count
                    else AffixSide.SUFFIX,
                )
                probe_state.rarity = ItemRarity.RARE
                d_mod = CraftingMod(
                    mod_id=f"__regal_filler_{idx}__",
                    mod_type=f"__regal_filler_{idx}__",
                    family_id=f"__regal_filler_{idx}__",
                    families=(f"__regal_filler_{idx}__",),
                    affix_side=side,
                    display_tier=8,
                    required_level=1,
                    stat_text=f"Disposable {side.value} modifier",
                )
                probe_state.mods.append(d_mod)
                act_lbl = self.planner._format_action_label(lv.name, [o.name for o in om_entries])
                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action=act_lbl,
                        instruction=stg.description,
                        step_unit_cost_ex=round(cost, 3),
                        step_hit_probability=1.0,
                        expected_stage_cost_ex=round(cost, 2),
                        on_miss="deterministic rarity upgrade",
                    )
                )
                compiled_stages.append(
                    {"kind": "fixed", "cost": cost, "add_mod": d_mod, "rare": True}
                )

            elif stg.kind == "pad_mods":
                added_cost = 0.0
                added_mods: list[CraftingMod] = []
                action_parts: list[str] = []

                if probe_state.rarity == ItemRarity.MAGIC:
                    reg_lv = self.engine.resolve_lever("Regal Orb")
                    reg_om = (
                        [self.engine.resolve_lever("Omen of Sinistral Coronation")]
                        if stg.pad_side == AffixSide.PREFIX
                        else (
                            [self.engine.resolve_lever("Omen of Dextral Coronation")]
                            if stg.pad_side == AffixSide.SUFFIX
                            else []
                        )
                    )
                    rc = price_book.action_cost(reg_lv, reg_om) or 3.5
                    added_cost += rc
                    probe_state.rarity = ItemRarity.RARE
                    r_side = stg.pad_side or AffixSide.PREFIX
                    rm = CraftingMod(
                        f"__pad_reg_{idx}__",
                        f"__pad_reg_{idx}__",
                        f"__pad_reg_{idx}__",
                        (f"__pad_reg_{idx}__",),
                        r_side,
                        8,
                        1,
                        "Disposable Regal filler",
                    )
                    probe_state.mods.append(rm)
                    added_mods.append(rm)
                    action_parts.append(
                        self.planner._format_action_label(reg_lv.name, [o.name for o in reg_om])
                    )

                ex_lv = self.engine.resolve_lever("Exalted Orb")
                loop_bound = max(stg.pad_count, 4) if stg.pad_side is None else stg.pad_count
                for k_i in range(loop_bound):
                    if stg.pad_side == AffixSide.PREFIX:
                        cur_disposable = sum(
                            1
                            for m in probe_state.mods
                            if m.affix_side == AffixSide.PREFIX
                            and not m.fractured
                            and m.mod_id not in protected_ids
                        )
                        if cur_disposable >= stg.pad_count or not probe_state.has_open_prefix():
                            break
                        om_e = (
                            [self.engine.resolve_lever("Omen of Sinistral Exaltation")]
                            if probe_state.has_open_suffix()
                            else []
                        )
                        p_side = AffixSide.PREFIX
                    elif stg.pad_side == AffixSide.SUFFIX:
                        cur_disposable = sum(
                            1
                            for m in probe_state.mods
                            if m.affix_side == AffixSide.SUFFIX
                            and not m.fractured
                            and m.mod_id not in protected_ids
                        )
                        if cur_disposable >= stg.pad_count or not probe_state.has_open_suffix():
                            break
                        om_e = (
                            [self.engine.resolve_lever("Omen of Dextral Exaltation")]
                            if probe_state.has_open_prefix()
                            else []
                        )
                        p_side = AffixSide.SUFFIX
                    else:
                        if len(probe_state.mods) >= 4:
                            break
                        om_e = []
                        p_side = (
                            AffixSide.PREFIX if probe_state.has_open_prefix() else AffixSide.SUFFIX
                        )

                    sc = price_book.action_cost(ex_lv, om_e) or 1.0
                    added_cost += sc
                    pm = CraftingMod(
                        f"__pad_{idx}_{k_i}__",
                        f"__pad_{idx}_{k_i}__",
                        f"__pad_{idx}_{k_i}__",
                        (f"__pad_{idx}_{k_i}__",),
                        p_side,
                        8,
                        1,
                        f"Disposable {p_side.value} filler",
                    )
                    probe_state.mods.append(pm)
                    added_mods.append(pm)
                    action_parts.append(
                        self.planner._format_action_label(ex_lv.name, [o.name for o in om_e])
                    )

                if added_cost > 0 or added_mods:
                    exec_steps.append(
                        RecipeExecutionStep(
                            step_index=idx,
                            stage_kind=stg.kind,
                            action=" + ".join(dict.fromkeys(action_parts)) or "Exalted Orb",
                            instruction=stg.description,
                            step_unit_cost_ex=round(added_cost, 3),
                            step_hit_probability=1.0,
                            expected_stage_cost_ex=round(added_cost, 2),
                            on_miss="deterministic slot setup",
                        )
                    )
                    compiled_stages.append({"kind": "pad", "cost": added_cost, "mods": added_mods})

            elif stg.kind == "fracture_lock":
                assert stg.target_mod is not None
                frac_lv = self.engine.resolve_lever("Fracturing Orb")
                f_cost = price_book.action_cost(frac_lv, ())
                if f_cost is None:
                    raise ValueError("Unpriced Fracturing Orb")
                f_spec = self.engine.resolve_target(
                    base_entry.poe2db_slug, stg.target_mod, recipe.ilvl
                )
                f_ids = set(f_spec.matching_mod_ids)
                ev_f = self.engine.evaluate_action(probe_state, f_ids, "Fracturing Orb")
                if ev_f.hit_probability <= 0:
                    raise ValueError(f"Fracturing Orb invalid at stage {idx}: {ev_f.notes}")

                for m_i, mod_item in enumerate(probe_state.mods):
                    if mod_item.mod_id in f_ids:
                        probe_state.mods[m_i] = CraftingMod(
                            mod_id=mod_item.mod_id,
                            mod_type=mod_item.mod_type,
                            family_id=mod_item.family_id,
                            families=mod_item.families,
                            affix_side=mod_item.affix_side,
                            display_tier=mod_item.display_tier,
                            required_level=mod_item.required_level,
                            stat_text=mod_item.stat_text,
                            adds_tags=mod_item.adds_tags,
                            mod_tags=mod_item.mod_tags,
                            fractured=True,
                        )
                        break

                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action="Fracturing Orb",
                        instruction=f"{stg.description} ({ev_f.notes})",
                        step_unit_cost_ex=round(f_cost, 3),
                        step_hit_probability=round(ev_f.hit_probability, 6),
                        expected_stage_cost_ex=round(f_cost / ev_f.hit_probability, 2),
                        on_miss="abandon_missed_fracture_and_restart_from_step_1",
                    )
                )
                compiled_stages.append(
                    {"kind": "fracture", "cost": f_cost, "p": ev_f.hit_probability}
                )

            elif stg.kind == "crystallisation_swap":
                assert stg.lever is not None
                lv = self.engine.resolve_lever(stg.lever)
                om_entries = [self.engine.resolve_lever(o) for o in stg.omens]
                cost = price_book.action_cost(lv, om_entries)
                if cost is None:
                    raise ValueError(f"Unpriced swap lever {stg.lever!r}")
                forced = self.engine._lookup_forced_mod_entry(base_entry, lv)
                if forced is None:
                    raise ValueError(f"{lv.name} not applicable to {base_entry.name}")

                ev_c = self.engine.evaluate_action(
                    probe_state,
                    {forced.mod_id},
                    lv.name,
                    stg.omens,
                    protected_mod_ids=protected_ids,
                )
                if ev_c.hit_probability <= 0:
                    raise ValueError(
                        f"Crystallisation swap {lv.name} failed at stage {idx}: {ev_c.notes}"
                    )
                if ev_c.collateral_remove_probability > 0:
                    warnings.append(
                        f"Stage {idx} ({lv.name}) carries "
                        f"{ev_c.collateral_remove_probability:.1%} collateral removal risk."
                    )

                side_con = next(
                    (o.omen_side_constraint for o in om_entries if o.omen_side_constraint), None
                )
                rem_candidates = [
                    i_m
                    for i_m, m in enumerate(probe_state.mods)
                    if not m.fractured
                    and m.mod_id not in protected_ids
                    and (side_con is None or m.affix_side == side_con)
                ]
                if rem_candidates:
                    probe_state.mods.pop(rem_candidates[0])
                f_mod = CraftingMod.from_entry(forced)
                probe_state.mods.append(f_mod)
                protected_ids.add(forced.mod_id)

                act_lbl = self.planner._format_action_label(lv.name, [o.name for o in om_entries])
                forced_txt = forced.stat_text.replace("\n", " + ")
                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action=act_lbl,
                        instruction=f"{stg.description} -> {forced_txt}",
                        step_unit_cost_ex=round(cost, 3),
                        step_hit_probability=round(ev_c.hit_probability, 6),
                        expected_stage_cost_ex=round(cost / ev_c.hit_probability, 2),
                        on_miss="deterministic (100%)"
                        if ev_c.hit_probability >= 0.9999
                        else "restart_if_protected_removed",
                    )
                )
                compiled_stages.append(
                    {
                        "kind": "swap",
                        "cost": cost,
                        "p": ev_c.hit_probability,
                        "collat": ev_c.collateral_remove_probability,
                    }
                )

            elif stg.kind == "desecration_unveil":
                assert stg.lever is not None and stg.target_mod is not None
                lv = self.engine.resolve_lever(stg.lever)
                om_entries = [self.engine.resolve_lever(o) for o in stg.omens]
                cost = price_book.action_cost(lv, om_entries)
                if cost is None:
                    raise ValueError(f"Unpriced bone/omen at stage {idx}")
                d_spec = self.engine.resolve_target(
                    base_entry.poe2db_slug, stg.target_mod, recipe.ilvl
                )
                ev_d = self.engine.evaluate_action(
                    probe_state,
                    set(d_spec.matching_mod_ids),
                    lv.name,
                    stg.omens,
                    protected_mod_ids=protected_ids,
                )
                if ev_d.hit_probability <= 0:
                    raise ValueError(f"Desecration stage {idx} hit_prob=0: {ev_d.notes}")

                reset_cost = 0.0
                if ev_d.hit_probability < 0.9999 and stg.reset_with_omen_of_light:
                    annul_lv = self.engine.resolve_lever("Orb of Annulment")
                    light_om = self.engine.resolve_lever("Omen of Light")
                    rc = price_book.action_cost(annul_lv, (light_om,))
                    if rc is None:
                        raise ValueError("Unpriced Omen of Light + Orb of Annulment")
                    reset_cost = rc

                p_d = ev_d.hit_probability
                exp_d_cost = cost + ((1.0 - p_d) / p_d) * (cost + reset_cost)
                top_d = ev_d.matching_tiers[0]
                probe_state.mods.append(CraftingMod.from_entry(top_d, is_desecrated=True))
                protected_ids.add(top_d.mod_id)

                act_lbl = self.planner._format_action_label(lv.name, [o.name for o in om_entries])
                top_txt = top_d.stat_text.replace("\n", " / ")
                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action=act_lbl,
                        instruction=f"{stg.description} [{top_txt}]",
                        step_unit_cost_ex=round(cost, 3),
                        step_hit_probability=round(p_d, 6),
                        expected_stage_cost_ex=round(exp_d_cost, 2),
                        on_miss="deterministic (100% 3-choice unveil)"
                        if p_d >= 0.9999
                        else "Orb of Annulment + Omen of Light (100% safe reset) & repeat",
                    )
                )
                compiled_stages.append(
                    {"kind": "desecrate", "cost": cost, "p": p_d, "reset_cost": reset_cost}
                )

            elif stg.kind == "targeted_slam":
                assert stg.lever is not None
                lv = self.engine.resolve_lever(stg.lever)
                om_entries = [self.engine.resolve_lever(o) for o in stg.omens]
                cost = price_book.action_cost(lv, om_entries)
                if cost is None:
                    raise ValueError(f"Unpriced slam lever {stg.lever!r}")
                act_lbl = self.planner._format_action_label(lv.name, [o.name for o in om_entries])

                if stg.accept_any_roll or stg.target_mod is None:
                    exec_steps.append(
                        RecipeExecutionStep(
                            step_index=idx,
                            stage_kind=stg.kind,
                            action=act_lbl,
                            instruction=stg.description,
                            step_unit_cost_ex=round(cost, 3),
                            step_hit_probability=1.0,
                            expected_stage_cost_ex=round(cost, 2),
                            on_miss="single high-floor value slam",
                        )
                    )
                    compiled_stages.append({"kind": "fixed", "cost": cost})
                else:
                    s_spec = self.engine.resolve_target(
                        base_entry.poe2db_slug, stg.target_mod, recipe.ilvl
                    )
                    ev_s = self.engine.evaluate_action(
                        probe_state,
                        set(s_spec.matching_mod_ids),
                        lv.name,
                        stg.omens,
                        protected_mod_ids=protected_ids,
                    )
                    p_s = max(0.05, ev_s.hit_probability) if ev_s.hit_probability > 0 else 1.0
                    exec_steps.append(
                        RecipeExecutionStep(
                            step_index=idx,
                            stage_kind=stg.kind,
                            action=act_lbl,
                            instruction=f"{stg.description} (T3+ hit={ev_s.hit_probability:.1%})",
                            step_unit_cost_ex=round(cost, 3),
                            step_hit_probability=round(p_s, 6),
                            expected_stage_cost_ex=round(cost, 2),
                            on_miss="keep_rolled_tier_or_whittle",
                        )
                    )
                    if ev_s.matching_tiers:
                        probe_state.mods.append(CraftingMod.from_entry(ev_s.matching_tiers[0]))
                    compiled_stages.append({"kind": "fixed", "cost": cost})

            elif stg.kind == "chance_unique":
                assert stg.lever is not None
                c_cost = self._lookup_price_ex(price_book, stg.lever, raw_prices_ex)
                for om_n in stg.omens:
                    c_cost += self._lookup_price_ex(price_book, om_n, raw_prices_ex)
                p_ch = float(stg.fixed_probability or 0.0005)
                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action=self.planner._format_action_label(stg.lever, stg.omens),
                        instruction=stg.description,
                        step_unit_cost_ex=round(c_cost, 3),
                        step_hit_probability=round(p_ch, 6),
                        expected_stage_cost_ex=round((unit_base_cost_ex + c_cost) / p_ch, 2),
                        on_miss="base_destroyed_buy_fresh_normal_base",
                    )
                )
                compiled_stages.append({"kind": "chance", "cost": c_cost, "p": p_ch})

            elif stg.kind == "runeforge_recipe":
                assert stg.lever is not None
                rf_cost = self._lookup_price_ex(price_book, stg.lever, raw_prices_ex)
                p_rf = float(stg.runeforge_variant_prob)
                exec_steps.append(
                    RecipeExecutionStep(
                        step_index=idx,
                        stage_kind=stg.kind,
                        action=f"Verisium Anvil + {stg.lever}",
                        instruction=stg.description,
                        step_unit_cost_ex=round(rf_cost, 3),
                        step_hit_probability=round(p_rf, 6),
                        expected_stage_cost_ex=round((unit_base_cost_ex + rf_cost) / p_rf, 2),
                        on_miss="sell_other_runemastered_variant_or_re_anvil_fresh_base",
                    )
                )
                compiled_stages.append({"kind": "chance", "cost": rf_cost, "p": p_rf})

        for re_idx, step_obj in enumerate(exec_steps, start=1):
            step_obj.step_index = re_idx

        # Exact Monte Carlo over `compiled_stages` (geometric draws for low-p steps)
        rng = random.Random(seed)
        tot_costs: list[float] = []
        craft_spends: list[float] = []
        bases_counts: list[float] = []

        for _ in range(n_sims):
            bases_used = 0.0
            orb_spend = 0.0
            while True:
                bases_used += 1.0
                restarted = False
                for cs in compiled_stages:
                    ck = cs["kind"]
                    if ck == "magic_any":
                        orb_spend += cs["c1"]
                    elif ck == "magic_target":
                        p1 = cs["p1"]
                        use_aug = cs["use_aug"]
                        p_open = cs["p_open"]
                        p2 = cs["p2"]
                        p_comb = p1 + (p_open * p2 if use_aug else 0.0)
                        if p_comb < 0.08:
                            u = max(1e-12, rng.random())
                            extra_misses = int(
                                math.floor(math.log(u) / math.log(max(1e-12, 1.0 - p_comb)))
                            )
                            bases_used += extra_misses
                            mean_miss_orb = cs["c1"] + (
                                (p_open * (1.0 - p2) / max(1e-9, 1.0 - p_comb)) * cs["c2"]
                                if use_aug
                                else 0.0
                            )
                            orb_spend += extra_misses * mean_miss_orb
                            hit_via_aug_prob = (p_open * p2) / p_comb if use_aug else 0.0
                            orb_spend += cs["c1"] + (
                                cs["c2"] if rng.random() < hit_via_aug_prob else 0.0
                            )
                        else:
                            orb_spend += cs["c1"]
                            r = rng.random()
                            if r >= p1:
                                if use_aug and r < p1 + p_open:
                                    orb_spend += cs["c2"]
                                    if rng.random() >= p2:
                                        restarted = True
                                        break
                                else:
                                    restarted = True
                                    break
                    elif ck in ("fixed", "pad"):
                        orb_spend += cs["cost"]
                    elif ck == "fracture":
                        orb_spend += cs["cost"]
                        if rng.random() >= cs["p"]:
                            restarted = True
                            break
                    elif ck == "swap":
                        orb_spend += cs["cost"]
                        if cs["collat"] > 0 and rng.random() < cs["collat"]:
                            restarted = True
                            break
                    elif ck == "desecrate":
                        while True:
                            orb_spend += cs["cost"]
                            if rng.random() < cs["p"]:
                                break
                            orb_spend += cs["reset_cost"]
                    elif ck == "chance":
                        p_c = cs["p"]
                        u = max(1e-12, rng.random())
                        extra_m = int(math.floor(math.log(u) / math.log(max(1e-12, 1.0 - p_c))))
                        bases_used += extra_m
                        orb_spend += (extra_m + 1) * cs["cost"]
                if not restarted:
                    break

            tot_c = bases_used * unit_base_cost_ex + orb_spend
            tot_costs.append(tot_c)
            craft_spends.append(orb_spend)
            bases_counts.append(bases_used)

        tot_costs.sort()
        exp_bases_mean = sum(bases_counts) / len(bases_counts)
        exp_craft_mean = sum(craft_spends) / len(craft_spends)
        p50 = _percentile(tot_costs, 0.50)
        p80 = _percentile(tot_costs, 0.80)
        p95 = _percentile(tot_costs, 0.95)
        p_per_base = min(1.0, max(1e-7, 1.0 / exp_bases_mean))

        return (
            exp_bases_mean,
            exp_craft_mean,
            p50,
            p80,
            p95,
            p_per_base,
            exec_steps,
            planner_naive_ex,
            warnings,
        )

    def evaluate_recipe(
        self,
        recipe: CraftRecipeSpec,
        *,
        league: str = DEFAULT_LEAGUE,
        currency_prices_ex: Mapping[str, float] | None = None,
        divine_rate_ex: float | None = None,
        live_trade: bool = False,
        max_trade_queries: int = 8,
        trade_delay_seconds: float = 1.5,
        n_sims: int = 3000,
        seed: int = 42,
        include_planner_diagnostic: bool = False,
    ) -> CraftProfitEvaluation:
        if currency_prices_ex is None:
            prices_map, div_ex, _, _, _ = build_sanitized_crafting_prices(
                self._get_economy() if live_trade or self._economy is not None else None,
                league=league,
            )
        else:
            prices_map = dict(currency_prices_ex)
            div_ex = (
                float(divine_rate_ex)
                if divine_rate_ex and divine_rate_ex > 0
                else float(prices_map.get("Divine Orb") or 450.0)
            )

        price_book = PriceBook.build(prices_map, use_fallback_prices=True)

        base_quote = self._resolve_market_quote(
            recipe.base_market,
            league=league,
            divine_rate_ex=div_ex,
            allow_live_trade2=live_trade and recipe.query_live_base,
            max_trade_queries=max_trade_queries,
            trade_delay_seconds=trade_delay_seconds,
            is_exit=False,
        )
        exit_quote = self._resolve_market_quote(
            recipe.exit_market,
            league=league,
            divine_rate_ex=div_ex,
            allow_live_trade2=live_trade,
            max_trade_queries=max_trade_queries,
            trade_delay_seconds=trade_delay_seconds,
            is_exit=True,
        )

        unit_base_ex = base_quote.selected_price_ex
        (
            exp_bases,
            exp_craft_ex,
            p50_ex,
            p80_ex,
            p95_ex,
            p_base,
            exec_steps,
            naive_ex,
            sim_warnings,
        ) = self._simulate_recipe(
            recipe,
            price_book=price_book,
            raw_prices_ex=prices_map,
            unit_base_cost_ex=unit_base_ex,
            league=league,
            n_sims=n_sims,
            seed=seed,
            include_planner_diagnostic=include_planner_diagnostic,
        )

        return score_recipe_evaluation(
            recipe=recipe,
            resolved_base_name=self.engine.resolve_base(recipe.base_type).name,
            league=league,
            divine_rate_ex=div_ex,
            base_quote=base_quote,
            exit_quote=exit_quote,
            expected_bases_used=exp_bases,
            expected_craft_cost_ex=exp_craft_ex,
            p50_ex=p50_ex,
            p80_ex=p80_ex,
            p95_ex=p95_ex,
            success_prob_per_base=p_base,
            execution_steps=exec_steps,
            planner_naive_cost_ex=naive_ex,
            sim_warnings=sim_warnings,
        )

    def scan(
        self,
        recipes: Sequence[CraftRecipeSpec] | None = None,
        *,
        league: str = DEFAULT_LEAGUE,
        budget_tier: BudgetTier | None = None,
        max_budget_divine: float | None = None,
        live_economy: bool = True,
        live_trade: bool = True,
        max_trade_queries: int = 8,
        trade_delay_seconds: float = 1.5,
        currency_prices_ex: Mapping[str, float] | None = None,
        n_sims: int = 3000,
        seed: int = 42,
        include_planner_diagnostic: bool = False,
    ) -> CraftProfitScanReport:
        self._live_trade_calls_made = 0
        econ = (
            self._get_economy() if (live_economy and currency_prices_ex is None) else self._economy
        )

        prices_map, div_ex, chaos_ex, price_src, anomalies = build_sanitized_crafting_prices(
            econ,
            league=league,
            raw_overrides=currency_prices_ex,
        )

        candidate_recipes = list(recipes) if recipes is not None else self.default_recipes()
        candidate_recipes.sort(
            key=lambda r: (
                0 if (budget_tier is None or r.budget_tier == budget_tier) else 1,
                r.live_trade_priority,
            )
        )

        evals: list[CraftProfitEvaluation] = []
        for idx_r, rec in enumerate(candidate_recipes):
            ev = self.evaluate_recipe(
                rec,
                league=league,
                currency_prices_ex=prices_map,
                divine_rate_ex=div_ex,
                live_trade=live_trade,
                max_trade_queries=max_trade_queries,
                trade_delay_seconds=trade_delay_seconds,
                n_sims=n_sims,
                seed=seed + idx_r,
                include_planner_diagnostic=include_planner_diagnostic,
            )
            if budget_tier is not None and budget_tier not in (
                ev.budget_tier,
                ev.effective_budget_tier,
            ):
                continue
            if max_budget_divine is not None and ev.expected_cost_divine > max_budget_divine:
                continue
            evals.append(ev)

        evals.sort(
            key=lambda e: (
                1 if e.expected_profit_ex > 0 else 0,
                e.risk_adjusted_score_ex,
                e.expected_roi_pct,
            ),
            reverse=True,
        )
        for rank_idx, ev in enumerate(evals, start=1):
            ev.rank = rank_idx

        top_by_tier: dict[str, list[CraftProfitEvaluation]] = {"low": [], "mid": [], "high": []}
        for ev in evals:
            if ev.expected_profit_ex > 0:
                top_by_tier[ev.budget_tier].append(ev)

        return CraftProfitScanReport(
            league=league,
            divine_rate_ex=round(div_ex, 2),
            chaos_rate_ex=round(chaos_ex, 2),
            price_source=price_src,
            live_trade_queries_used=self._live_trade_calls_made,
            total_recipes_evaluated=len(evals),
            profitable_count=sum(1 for e in evals if e.expected_profit_ex > 0),
            top_overall=[e for e in evals if e.expected_profit_ex > 0][:5],
            top_by_tier=top_by_tier,
            evaluations=evals,
            price_anomalies_sanitized=anomalies,
        )
