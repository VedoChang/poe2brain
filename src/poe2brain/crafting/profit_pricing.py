# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Callable, Mapping
from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting.planner import PriceBook, get_reference_crafting_prices
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.crafting.pool_catalog import _norm_key
from poe2brain.crafting.profit_specs import (
    BudgetTier,
    CraftProfitEvaluation,
    CraftRecipeSpec,
    MarketQuerySpec,
    MarketQuoteSummary,
    RecipeExecutionStep,
)
from poe2brain.http import get_cached_json
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import resolve_slot_or_category
from poe2brain.trade.stat_matcher import (
    MatchedStat,
    cap_unauth_stat_groups,
    resolve_natural_stat,
)
from poe2brain.trade.trade2_client import DetailedPriceCheckResult, Trade2Client

MIN_TRUSTED_EXCHANGE_VOLUME_DIV: float = 0.08

_TIER_ORDER_CHAINS: tuple[tuple[str, ...], ...] = (
    (
        "Orb of Transmutation",
        "Greater Orb of Transmutation",
        "Perfect Orb of Transmutation",
    ),
    (
        "Orb of Augmentation",
        "Greater Orb of Augmentation",
        "Perfect Orb of Augmentation",
    ),
    ("Regal Orb", "Greater Regal Orb", "Perfect Regal Orb"),
    ("Exalted Orb", "Greater Exalted Orb", "Perfect Exalted Orb"),
    ("Chaos Orb", "Greater Chaos Orb", "Perfect Chaos Orb"),
)


def classify_budget_tier(cost_divine: float) -> BudgetTier:
    if cost_divine < 5.0:
        return "low"
    if cost_divine < 40.0:
        return "mid"
    return "high"


def build_sanitized_crafting_prices(
    economy: EconomyService | None,
    league: str = DEFAULT_LEAGUE,
    *,
    raw_overrides: Mapping[str, float] | None = None,
) -> tuple[dict[str, float], float, float, str, list[str]]:
    """Build a liquidity-sanitized `{currency_key: exalted_price}` map.

    Filters out sub-0.08 Div single-unit dust/RMT price distortions on `poe.ninja` /
    `poe2scout` (e.g. 0.09 Ex Boss Omens or 448 Ex Lesser Essences) while never pricing
    missing/unavailable items at 0.0.
    """
    anomalies: list[str] = []
    ref_prices = get_reference_crafting_prices()
    prices: dict[str, float] = {k: float(v) for k, v in ref_prices.items() if v > 0}
    div_ex = prices.get("Divine Orb", 1.0)
    chaos_ex = prices.get("Chaos Orb", 1.0)
    source_label = "fallback_reference_0.5.5"

    vol_by_norm: dict[str, float | None] = {}

    if economy is not None:
        rates = economy.get_reference_rates(league)
        if rates.divine_exalted > 0:
            div_ex = float(rates.divine_exalted)
        if rates.chaos_exalted > 0:
            chaos_ex = float(rates.chaos_exalted)
        bulk = economy.get_bulk_crafting_prices(league)
        source_label = f"live_economy:{league}"

        for slug, quote in bulk.items():
            if quote is None or quote.exalted <= 0:
                continue
            live_ex = float(quote.exalted)
            vol = quote.volume_primary
            norm_name = _norm_key(quote.name)
            vol_by_norm[norm_name] = vol

            ref_ex = ref_prices.get(quote.name)
            is_illiquid = vol is None or vol < MIN_TRUSTED_EXCHANGE_VOLUME_DIV

            # Guard 1: Illiquid dust lowballs (<25% of ref baseline or <5 Ex on Alloys/Perfects)
            if is_illiquid and ref_ex is not None and live_ex < 0.25 * ref_ex:
                anomalies.append(
                    f"Floored illiquid lowball {quote.name}: {live_ex:.2f} Ex "
                    f"(vol={vol} Div) -> {ref_ex:.2f} Ex"
                )
                live_ex = ref_ex
            elif (
                is_illiquid
                and ref_ex is None
                and live_ex < 5.0
                and ("Alloy" in quote.name or quote.name.startswith("Perfect Essence"))
            ):
                cat_floor = 25.0 if "Alloy" in quote.name else 15.0
                anomalies.append(
                    f"Floored illiquid category lowball {quote.name}: {live_ex:.2f} Ex "
                    f"(vol={vol} Div) -> {cat_floor:.2f} Ex"
                )
                live_ex = cat_floor
            # Guard 2: Illiquid RMT spikes on basic/lesser currencies (>8x reference on thin volume)
            elif is_illiquid and ref_ex is not None and live_ex > 8.0 * ref_ex and ref_ex <= 10.0:
                anomalies.append(
                    f"Capped illiquid spike {quote.name}: {live_ex:.2f} Ex "
                    f"(vol={vol} Div) -> {ref_ex:.2f} Ex"
                )
                live_ex = ref_ex

            prices[slug] = live_ex
            prices[quote.name] = live_ex

        prices["Exalted Orb"] = 1.0
        prices["Divine Orb"] = div_ex
        prices["Chaos Orb"] = chaos_ex

        # Guard 3: Enforce tier monotonicity when a lower orb is illiquidly misquoted
        for low_name, mid_name, high_name in _TIER_ORDER_CHAINS:
            p_low = prices.get(low_name)
            p_mid = prices.get(mid_name)
            p_high = prices.get(high_name)
            v_mid = vol_by_norm.get(_norm_key(mid_name))
            if p_low is not None and p_mid is not None and p_mid < p_low:
                if v_mid is None or v_mid < 0.5:
                    fixed = round(max(p_low * 1.15, ref_prices.get(mid_name, p_low)), 4)
                    anomalies.append(
                        f"Monotonicity fix {mid_name}: {p_mid:.2f} Ex < {low_name} "
                        f"({p_low:.2f} Ex, vol={v_mid}) -> {fixed:.2f} Ex"
                    )
                    prices[mid_name] = fixed
                    prices[_norm_key(mid_name)] = fixed
                    p_mid = fixed
            if p_mid is not None and p_high is not None and p_high < p_mid:
                v_high = vol_by_norm.get(_norm_key(high_name))
                if v_high is None or v_high < 0.5:
                    fixed_h = round(max(p_mid * 1.5, ref_prices.get(high_name, p_mid)), 4)
                    anomalies.append(
                        f"Monotonicity fix {high_name}: {p_high:.2f} Ex < {mid_name} "
                        f"({p_mid:.2f} Ex, vol={v_high}) -> {fixed_h:.2f} Ex"
                    )
                    prices[high_name] = fixed_h
                    prices[_norm_key(high_name)] = fixed_h

    if raw_overrides:
        for k, v in raw_overrides.items():
            if v is None or float(v) <= 0:
                raise ValueError(f"Invalid non-positive crafting price override for {k!r}: {v!r}")
            prices[k] = float(v)
        if "Divine Orb" in raw_overrides:
            div_ex = float(raw_overrides["Divine Orb"])
        if "Chaos Orb" in raw_overrides:
            chaos_ex = float(raw_overrides["Chaos Orb"])
        if economy is None:
            source_label = "custom_overrides"

    return prices, div_ex, chaos_ex, source_label, anomalies


def build_trade_query_from_market_spec(
    spec: MarketQuerySpec,
    *,
    securable_only: bool = True,
    bundle: EE2Bundle | None = None,
) -> dict[str, Any]:
    """Compile a `MarketQuerySpec` into an official `/api/trade2/search` JSON payload.

    Strips `#` placeholders before stat resolution and optionally expands `explicit`
    affix checks into `count min: 1` groups across `explicit` + `fractured` + `desecrated`
    domains so fractured/desecrated crafted items are included in exit market checks.
    """
    ee2 = bundle or get_default_bundle()
    status_opt = "securable" if securable_only else "available"
    trade_cat = resolve_slot_or_category(spec.category) if spec.category else None

    filters_block: dict[str, Any] = {}

    def _set_filter(group: str, key: str, val: Any) -> None:
        filters_block.setdefault(group, {"filters": {}})["filters"][key] = val

    if trade_cat:
        _set_filter("type_filters", "category", {"option": trade_cat})
    if spec.rarity:
        _set_filter("type_filters", "rarity", {"option": spec.rarity})
    if spec.min_ilvl is not None:
        _set_filter("type_filters", "ilvl", {"min": spec.min_ilvl})
    if spec.min_es is not None:
        _set_filter("equipment_filters", "es", {"min": spec.min_es})
    if spec.min_spirit is not None:
        _set_filter("equipment_filters", "spirit", {"min": spec.min_spirit})
    if spec.min_rune_sockets is not None:
        _set_filter("equipment_filters", "rune_sockets", {"min": spec.min_rune_sockets})

    _set_filter("misc_filters", "corrupted", {"option": "false"})
    _set_filter("misc_filters", "mirrored", {"option": "false"})

    and_filters: list[dict[str, Any]] = []
    extra_groups: list[dict[str, Any]] = []

    for raw_q, min_v, max_v in spec.stat_filters:
        clean_q = raw_q.replace("#%", "").replace("+#", "").replace("#", "").strip()
        cands = resolve_natural_stat(clean_q, category=trade_cat, limit=1, bundle=ee2)
        if not cands:
            raise ValueError(f"Could not resolve PoE2 trade2 stat filter: {raw_q!r}")
        best = cands[0]
        if best.equipment_filter_key:
            vr: dict[str, Any] = {}
            if min_v is not None:
                vr["min"] = min_v
            if max_v is not None:
                vr["max"] = max_v
            _set_filter("equipment_filters", best.equipment_filter_key, vr)
            continue

        trade_ids = list(best.trade_ids)
        if spec.match_any_explicit_domain and best.domain == "explicit":
            st_obj = ee2.stat_by_ref.get(best.ref)
            ids_map = (st_obj.get("trade") or {}).get("ids") if st_obj else None
            if isinstance(ids_map, Mapping):
                expanded: list[str] = []
                for dom_name in ("explicit", "fractured", "desecrated"):
                    for tid in ids_map.get(dom_name) or []:
                        if tid not in expanded:
                            expanded.append(tid)
                if expanded:
                    trade_ids = expanded

        ms = MatchedStat(
            ref=best.ref,
            domain=best.domain,
            trade_ids=trade_ids,
            ambiguous_local_global=len(trade_ids) > 1,
        )
        built = ms.to_trade_stat_group(min_override=min_v, max_override=max_v)
        if built["kind"] == "single":
            and_filters.append(built["filter"])
        else:
            extra_groups.append(built["group"])

    cap_unauth_stat_groups(and_filters, extra_groups)
    stats_list: list[dict[str, Any]] = [{"type": "and", "filters": and_filters}, *extra_groups]
    query: dict[str, Any] = {"status": {"option": status_opt}, "stats": stats_list}
    if spec.unique_name:
        query["name"] = spec.unique_name
    if spec.base_type:
        query["type"] = spec.base_type
    if filters_block:
        query["filters"] = filters_block

    return {"query": query, "sort": {"price": "asc"}}


def lookup_crafting_input_price_ex(
    engine: ModPoolEngine,
    price_book: PriceBook,
    item_name: str,
    raw_map: Mapping[str, float],
) -> float:
    direct = (
        raw_map.get(item_name)
        or raw_map.get(_norm_key(item_name))
        or raw_map.get(item_name.lower().replace(" ", "-"))
    )
    if direct is not None and direct > 0:
        return float(direct)
    try:
        lv = engine.resolve_lever(item_name)
        p = price_book.price_of(lv, use_category_fallback=True)
        if p is not None and p > 0:
            return float(p)
    except ValueError:
        pass
    raise ValueError(f"Missing positive market quote for crafting input {item_name!r}")


def resolve_market_quote(
    spec: MarketQuerySpec,
    *,
    economy: EconomyService | None,
    trade2_instance: Trade2Client | None,
    get_trade2: Callable[[], Trade2Client],
    bundle: EE2Bundle,
    league: str,
    allow_live_trade2: bool,
    live_trade_calls_made: int,
    max_trade_queries: int,
    trade_delay_seconds: float,
    trade_cache_ttl_seconds: float,
    is_exit: bool,
    sleep_fn: Callable[[float], None] = time.sleep,
    query_builder: Callable[..., dict[str, Any]] = build_trade_query_from_market_spec,
) -> tuple[MarketQuoteSummary, bool]:
    """Resolve a market quote from EconomyService, live Trade2, or fallback benchmark."""
    # 1. EconomyService fast path (e.g. Unique Headhunter, Runes, Stackables)
    if spec.economy_query and economy is not None:
        uq_hits = []
        if spec.rarity == "unique":
            for ucat in ("accessory", "armour", "weapon", "flask", "jewel"):
                for uq in economy.get_uniques_by_category(ucat, league):
                    if uq.name.lower() == spec.economy_query.lower():
                        uq_hits.append(uq)
                        break
                if uq_hits:
                    break
        if uq_hits:
            u0 = uq_hits[0]
            return (
                MarketQuoteSummary(
                    source="economy_service",
                    selected_price_ex=round(u0.exalted, 2),
                    securable_min_ex=round(u0.exalted, 2),
                    securable_p10_ex=round(u0.exalted, 2),
                    securable_median_ex=round(u0.exalted, 2),
                    overall_min_ex=round(u0.exalted, 2),
                    total_active_listings=int(u0.quantity or spec.fallback_liquidity_count),
                    securable_count_fetched=1,
                ),
                False,
            )
        q_obj = economy.get_price(spec.economy_query, league=league)
        if q_obj is not None and q_obj.exalted > 0:
            return (
                MarketQuoteSummary(
                    source="economy_service",
                    selected_price_ex=round(q_obj.exalted, 2),
                    securable_min_ex=round(q_obj.exalted, 2),
                    securable_p10_ex=round(q_obj.exalted, 2),
                    securable_median_ex=round(q_obj.exalted, 2),
                    overall_min_ex=round(q_obj.exalted, 2),
                    total_active_listings=spec.fallback_liquidity_count,
                    securable_count_fetched=1,
                ),
                False,
            )

    # 2. Live Trade2Client Instant Buyout (`securable`) lookup with disk TTL cache & pacing
    if allow_live_trade2 and live_trade_calls_made < max_trade_queries:
        payload = query_builder(spec, securable_only=True, bundle=bundle)
        payload_sig = hashlib.sha256(
            json.dumps({"league": league, "payload": payload}, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        cache_key = f"craft_profit_trade2_{league}_{payload_sig}"

        network_hit = False

        def _fetch_live() -> dict[str, Any]:
            nonlocal network_hit
            if live_trade_calls_made > 0 and trade_delay_seconds > 0:
                sleep_fn(trade_delay_seconds)
            network_hit = True
            res: DetailedPriceCheckResult = get_trade2().price_check(
                payload,
                league=league,
                securable_only=True,
                max_fetch=20,
            )
            return res.model_dump(mode="json")

        # Bypass disk cache when a non-Trade2Client test double is injected
        if trade2_instance is not None and not isinstance(trade2_instance, Trade2Client):
            raw_res = _fetch_live()
        else:
            raw_res = get_cached_json(
                cache_key,
                ttl_seconds=trade_cache_ttl_seconds,
                fetcher=_fetch_live,
                force_refresh=(trade_cache_ttl_seconds <= 0),
                allow_stale_on_error=(trade_cache_ttl_seconds > 0),
            )

        dist = raw_res.get("distribution") or {}
        sec_cnt = int(dist.get("count_securable") or 0)
        tot_matches = int(raw_res.get("total_matches") or 0)
        sec_min = raw_res.get("min_exalted") or dist.get("securable_min_exalted")
        sec_p10 = raw_res.get("p10_exalted") or sec_min
        sec_med = raw_res.get("median_exalted") or dist.get("securable_median_exalted")

        if sec_cnt > 0 and sec_min is not None and float(sec_min) > 0:
            if is_exit:
                chosen = float(sec_p10) if (sec_cnt >= 4 and sec_p10) else float(sec_min)
            else:
                chosen = float(sec_p10) if (sec_cnt >= 3 and sec_p10) else float(sec_min)
            return (
                MarketQuoteSummary(
                    source="live_trade2_securable",
                    selected_price_ex=round(chosen, 2),
                    securable_min_ex=round(float(sec_min), 2),
                    securable_p10_ex=round(float(sec_p10), 2) if sec_p10 is not None else None,
                    securable_median_ex=round(float(sec_med), 2) if sec_med is not None else None,
                    overall_min_ex=round(float(sec_min), 2),
                    total_active_listings=tot_matches,
                    securable_count_fetched=sec_cnt,
                    trade_url=raw_res.get("trade_url"),
                    fixer_warnings=list(raw_res.get("fixer_warnings") or []),
                ),
                network_hit,
            )

        return (
            MarketQuoteSummary(
                source="live_trade2_securable",
                selected_price_ex=round(spec.fallback_price_ex, 2),
                total_active_listings=0,
                securable_count_fetched=0,
                trade_url=raw_res.get("trade_url"),
                fixer_warnings=[
                    "0 active Instant Buyout (securable) listings matched on live trade2; "
                    "using conservative fallback benchmark and applying illiquidity penalty."
                ],
            ),
            network_hit,
        )

    return (
        MarketQuoteSummary(
            source="reference_benchmark",
            selected_price_ex=round(spec.fallback_price_ex, 2),
            securable_min_ex=round(spec.fallback_price_ex, 2),
            securable_p10_ex=round(spec.fallback_price_ex, 2),
            securable_median_ex=round(spec.fallback_price_ex, 2),
            overall_min_ex=round(spec.fallback_price_ex, 2),
            total_active_listings=spec.fallback_liquidity_count,
            securable_count_fetched=0,
        ),
        False,
    )


def score_recipe_evaluation(
    *,
    recipe: CraftRecipeSpec,
    resolved_base_name: str,
    league: str,
    divine_rate_ex: float,
    base_quote: MarketQuoteSummary,
    exit_quote: MarketQuoteSummary,
    expected_bases_used: float,
    expected_craft_cost_ex: float,
    p50_ex: float,
    p80_ex: float,
    p95_ex: float,
    success_prob_per_base: float,
    execution_steps: list[RecipeExecutionStep],
    planner_naive_cost_ex: float | None,
    sim_warnings: list[str],
) -> CraftProfitEvaluation:
    """Compute EV, ROI, tail drawdown, liquidity/competition multipliers, and evaluation model."""
    unit_base_ex = base_quote.selected_price_ex
    base_cost_total_ex = round(unit_base_ex * expected_bases_used, 2)
    craft_cost_ex = round(expected_craft_cost_ex, 2)
    total_expected_ex = round(base_cost_total_ex + craft_cost_ex, 2)
    total_expected_div = round(total_expected_ex / divine_rate_ex, 3)

    exit_ex = round(exit_quote.selected_price_ex, 2)
    exit_div = round(exit_ex / divine_rate_ex, 3)

    profit_ex = round(exit_ex - base_cost_total_ex - craft_cost_ex, 2)
    profit_div = round(profit_ex / divine_rate_ex, 3)
    roi_pct = round((profit_ex / total_expected_ex) * 100.0, 2) if total_expected_ex > 0 else 0.0

    p80_r = round(p80_ex, 2)
    p80_overrun = round(max(0.0, p80_r - total_expected_ex), 2)
    p80_profit = round(exit_ex - p80_r, 2)

    mean_attempt_cost_ex = total_expected_ex * success_prob_per_base
    breakeven_rate = round(mean_attempt_cost_ex / max(exit_ex, 1e-6), 6)

    active_cnt = exit_quote.total_active_listings
    if exit_quote.source == "live_trade2_securable" and active_cnt == 0:
        liq_mult = 0.10
    else:
        liq_mult = min(1.0, math.log1p(max(1, active_cnt)) / math.log1p(12))

    raw_risk_adj = profit_ex - 0.20 * p80_overrun
    risk_score = round(
        raw_risk_adj * liq_mult if raw_risk_adj > 0 else raw_risk_adj,
        2,
    )

    if active_cnt <= 5:
        competition_level: Literal["low", "medium", "high"] = "low"
        comp_mult = 1.35 if active_cnt >= 1 else 0.35
    elif active_cnt <= 25:
        competition_level = "medium"
        comp_mult = 1.0
    else:
        competition_level = "high"
        comp_mult = 0.7

    if profit_ex <= 0:
        margin_tier: Literal["high_margin", "solid", "thin", "negative"] = "negative"
    elif roi_pct >= 60.0:
        margin_tier = "high_margin"
    elif roi_pct >= 20.0:
        margin_tier = "solid"
    else:
        margin_tier = "thin"

    niche_score = round(
        max(0.0, roi_pct * comp_mult * liq_mult) if profit_ex > 0 else 0.0,
        2,
    )

    all_warnings = [*sim_warnings, *exit_quote.fixer_warnings]
    if recipe.notes:
        all_warnings.append(f"Playbook: {recipe.notes}")

    eff_tier = classify_budget_tier(total_expected_div)

    return CraftProfitEvaluation(
        recipe_id=recipe.recipe_id,
        name=recipe.name,
        budget_tier=recipe.budget_tier,
        effective_budget_tier=eff_tier,
        archetype=recipe.archetype,
        base_type=resolved_base_name,
        ilvl=recipe.ilvl,
        league=league,
        divine_rate_ex=round(divine_rate_ex, 2),
        unit_base_cost_ex=round(unit_base_ex, 2),
        expected_bases_used=round(expected_bases_used, 3),
        base_cost_ex=base_cost_total_ex,
        expected_craft_cost_ex=craft_cost_ex,
        expected_cost_exalted=total_expected_ex,
        expected_cost_divine=total_expected_div,
        p50_ex=round(p50_ex, 2),
        p80_ex=p80_r,
        p95_ex=round(p95_ex, 2),
        p80_drawdown_ex=p80_r,
        p80_overrun_ex=p80_overrun,
        p80_profit_ex=p80_profit,
        exit_price_ex=exit_ex,
        exit_price_divine=exit_div,
        expected_profit_ex=profit_ex,
        profit_divine=profit_div,
        expected_roi_pct=roi_pct,
        success_probability_per_base=round(success_prob_per_base, 6),
        breakeven_hit_rate=breakeven_rate,
        risk_adjusted_score_ex=risk_score,
        competition_level=competition_level,
        niche_score=niche_score,
        margin_tier=margin_tier,
        base_market_quote=base_quote,
        exit_market_quote=exit_quote,
        planner_naive_cost_ex=(
            round(planner_naive_cost_ex, 2) if planner_naive_cost_ex is not None else None
        ),
        execution_steps=execution_steps,
        warnings=all_warnings,
    )
