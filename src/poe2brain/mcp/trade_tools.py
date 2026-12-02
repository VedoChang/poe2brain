# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE, require_international
from poe2brain.knowledge.zh_aliases import require_text_for_socket_query
from poe2brain.mcp import common
from poe2brain.pob import LiveSlotUpgradeReport
from poe2brain.pob.budget import BudgetObjective, BudgetOffer, plan_budget_upgrades
from poe2brain.trade import (
    parse_clipboard_item,
    parsed_item_to_pob2_text,
    split_multi_item_clipboard_dump,
)
from poe2brain.trade.budget_offers import CN_PLAN_HINT, discover_budget_offers


def execute_find_upgrades(
    *,
    equip_slot: str,
    max_exalted: float | None = 50.0,
    min_spirit: int = 0,
    securable_only: bool = True,
    slot: str = "main",
    build_source: str | None = None,
    objective: str = "FullDPS",
    stat_filters: list[str] | None = None,
    no_pob: bool = False,
    normalize_craft_topoff: bool = True,
    limit: int = 10,
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    require_international("Live trade upgrades")
    svc = common.get_build_service()
    if build_source:
        svc.load_build(build_source, slot=slot)
        common.save_pob_slot_snapshot(svc, slot)

    has_build = (not no_pob) and common.ensure_pob_slot_loaded(
        svc, slot=slot, require_existing=False
    )

    if has_build:
        metric = common.normalize_pob_objective(objective)
        report: LiveSlotUpgradeReport = svc.find_live_slot_upgrades(
            equip_slot,
            build_slot=slot,
            metric=metric,
            league=league,
            max_price_exalted=max_exalted,
            min_spirit=min_spirit,
            stat_filters=stat_filters,
            securable_only=securable_only,
            candidate_limit=limit,
            normalize_craft_topoff=normalize_craft_topoff,
        )
        return report.model_dump(mode="json")

    advisor = common.get_trade_advisor()
    pc_res = advisor.find_trade_candidates(
        league=league,
        slot_or_category=equip_slot,
        stat_filters_or_weights=stat_filters or None,
        max_price_exalted=max_exalted,
        min_spirit=min_spirit if min_spirit > 0 else None,
        securable_only=securable_only,
        limit=limit,
    )
    out = pc_res.model_dump(mode="json")
    out["mode"] = "trade_only"
    out["equipment_slot"] = equip_slot
    return out


def _resolve_plan_budgets_exalted(
    budgets: Sequence[float | str] | float | str, *, league: str
) -> list[float]:
    raw_items = [budgets] if isinstance(budgets, (int, float, str)) else list(budgets)
    if not raw_items:
        raise ValueError("Provide at least one budget ceiling.")
    resolved: list[float] = []
    div_rate: float | None = None
    for item in raw_items:
        if isinstance(item, str):
            s = item.strip().lower()
            if s.endswith(("d", "div", "divine")):
                num_str = re.sub(r"(?:divine|div|d)$", "", s).strip()
                amt = float(num_str)
                if div_rate is None:
                    rates = common.get_economy_service().get_reference_rates(league)
                    if rates.divine_exalted <= 0:
                        raise ValueError(
                            f"Live Divine->Exalted rate unavailable in {league!r}; "
                            "pass Exalted budgets directly."
                        )
                    div_rate = float(rates.divine_exalted)
                resolved.append(round(amt * div_rate, 4))
                continue
            if s.endswith(("e", "ex", "exalted")):
                s = re.sub(r"(?:exalted|ex|e)$", "", s).strip()
            resolved.append(float(s))
        else:
            resolved.append(float(item))
    return resolved


def execute_plan_upgrades(
    *,
    budgets: Sequence[float | str] | float | str,
    offers: list[BudgetOffer] | None = None,
    equip_slots: list[str] | None = None,
    slot: str = "main",
    objective: BudgetObjective = "dps",
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    ex_budgets = _resolve_plan_budgets_exalted(budgets, league=league)
    if offers is None:
        if not equip_slots:
            raise ValueError("Supply an offers array or equipment slots for a live search.")
        require_international("Live budget upgrade listings", CN_PLAN_HINT)
    elif equip_slots:
        raise ValueError("Choose one candidate source: offers or equip_slots.")
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot)
    if offers is None:
        offers, source = discover_budget_offers(
            svc,
            common.get_trade2_client(),
            slot=slot,
            equip_slots=equip_slots or [],
            budgets=ex_budgets,
            objective=objective,
            league=league,
        )
    else:
        offers = [
            offer.model_copy(
                update={"item_text": common.normalize_item_text_for_pob2(offer.item_text)}
            )
            for offer in offers
        ]
        source = {"kind": "supplied"}
    report = plan_budget_upgrades(
        svc, slot=slot, offers=offers, budgets=ex_budgets, objective=objective
    )
    return {**report.model_dump(mode="json"), "offer_source": source}


@common._mcp_tool
def poe2_currency_price(
    query: str,
    league: str = DEFAULT_LEAGUE,
    category: str | None = None,
) -> dict[str, Any]:
    """Get live PoE2 CurrencyQuote in {exalted, chaos, divine} (Exalted=1.0) with trend & volume."""

    def _run() -> dict[str, Any]:
        require_text_for_socket_query(query)
        econ = common.get_economy_service()
        rates = econ.get_reference_rates(league)
        if query.strip().lower() in ("rates", "reference", "all"):
            return rates.model_dump(mode="json")
        quote = econ.get_price(query, league=league, category=category)
        if quote is None:
            matches = econ.search_prices(query, league=league, category=category, limit=5)
            if not matches:
                raise KeyError(f"No market quote found for {query!r} in {league!r}.")
            quote = matches[0]
        out = quote.model_dump(mode="json")
        out["reference_rates"] = {
            "exalted": 1.0,
            "chaos_exalted": rates.chaos_exalted,
            "divine_exalted": rates.divine_exalted,
        }
        return out

    return common._safe_tool_call(_run)


@common._mcp_tool
def poe2_market_scan(
    category: str | None = None,
    min_volume_divine: float = 5.0,
    league: str = DEFAULT_LEAGUE,
    limit: int = 20,
) -> dict[str, Any]:
    """Scan high-liquidity PoE2 exchange movers, cross-source spreads, and chanceable Uniques."""

    def _run() -> dict[str, Any]:
        econ = common.get_economy_service()
        rates = econ.get_reference_rates(league)
        opps = econ.scan_market_opportunities(
            league=league,
            category=category,
            min_volume_divine=min_volume_divine,
            limit=limit,
        )
        return {
            "league": league,
            "category": category,
            "min_volume_divine": min_volume_divine,
            "divine_exalted": rates.divine_exalted,
            "chaos_exalted": rates.chaos_exalted,
            "count": len(opps),
            "opportunities": [o.model_dump(mode="json") for o in opps],
        }

    return common._safe_tool_call(_run)


@common._mcp_tool
def poe2_boss_ev(
    league: str = DEFAULT_LEAGUE,
    encounter: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Compare live PoE2 0.5.5 Pinnacle Boss & Trial entry costs vs chase unique drops."""

    def _run() -> dict[str, Any]:
        econ = common.get_economy_service()
        return econ.compare_boss_ev(
            league=league,
            encounter=encounter,
            force_refresh=force_refresh,
        )

    return common._safe_tool_call(_run)


def execute_farming_strategy(
    *,
    stage: str = "early",
    budget: str | float | int | None = None,
    focus: str = "balanced",
    slot: str | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    from poe2brain.trade.farming import recommend_farming_strategies

    norm_stage = stage.strip().lower()
    if norm_stage not in ("day1", "early", "mid", "endgame"):
        raise ValueError(f"Unsupported stage {stage!r}; expected day1|early|mid|endgame.")
    norm_focus = focus.strip().lower()
    if norm_focus not in ("balanced", "steady", "jackpot", "speed"):
        raise ValueError(f"Unsupported focus {focus!r}; expected balanced|steady|jackpot|speed.")

    econ = common.get_economy_service()
    budget_ex: float | None = None
    if budget is not None:
        parsed = common.parse_unified_budget(budget)
        if parsed is not None:
            amt, unit = parsed
            if unit == "div":
                rates = econ.get_reference_rates(league, force_refresh=force_refresh)
                if rates.divine_exalted <= 0:
                    raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
                budget_ex = amt * float(rates.divine_exalted)
            else:
                budget_ex = amt

    b_stats = None
    if slot:
        b_svc = common.get_build_service()
        common.ensure_pob_slot_loaded(b_svc, slot=slot, require_existing=True)
        b_stats = b_svc.audit_build(slot=slot).sustainable_pinnacle_stats

    return recommend_farming_strategies(
        econ,
        league=league,
        stage=norm_stage,  # type: ignore[arg-type]
        budget_exalted=budget_ex,
        focus=norm_focus,  # type: ignore[arg-type]
        build_stats=b_stats,
        slot_name=slot,
        force_refresh=force_refresh,
    )


@common._mcp_tool
def poe2_farming_strategy(
    stage: Literal["day1", "early", "mid", "endgame"] = "early",
    budget: str | float | int | None = None,
    focus: Literal["balanced", "steady", "jackpot", "speed"] = "balanced",
    slot: str | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Rank Patch 0.5.5 league-start & endgame Atlas farming loops with live prices,
    Atlas Masters, Tablet/Waystone setups, and optional PoB2 build-fit scoring.
    """
    return common._safe_tool_call(
        lambda: execute_farming_strategy(
            stage=stage,
            budget=budget,
            focus=focus,
            slot=slot,
            league=league,
            force_refresh=force_refresh,
        )
    )


def execute_scan_arbitrage(
    *,
    budget: str | float | None = None,
    gold: int | None = None,
    min_volume_divine: float = 2.0,
    min_roi_pct: float = 5.0,
    max_investment_divine: float | None = None,
    max_gold_per_cycle: int | None = None,
    starting_exalted: float | None = None,
    gold_budget: int | None = None,
    target_divine: float | None = None,
    live_books: bool = True,
    include_encounter_gated: bool = True,
    limit: int = 25,
    force_refresh: bool = False,
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    scanner = common.get_arbitrage_scanner()
    parsed_budget = common.parse_unified_budget(budget)
    is_ladder = starting_exalted is not None or gold_budget is not None or target_divine is not None

    if is_ladder:
        eff_start_ex = starting_exalted
        if eff_start_ex is None and parsed_budget is not None:
            amt, unit = parsed_budget
            if unit == "div":
                rates = scanner.economy.get_reference_rates(league)
                div_ex = float(rates.divine_exalted) if rates.divine_exalted > 0 else 450.0
                eff_start_ex = amt * div_ex
            else:
                eff_start_ex = amt
        if eff_start_ex is None:
            eff_start_ex = 250.0
        eff_gold = (
            gold_budget if gold_budget is not None else (gold if gold is not None else 80_000)
        )
        eff_target_div = target_divine if target_divine is not None else 50.0
        ladder = scanner.build_compounding_ladder(
            starting_exalted=eff_start_ex,
            gold_budget=eff_gold,
            target_divine=eff_target_div,
            league=league,
            min_volume_divine=min(min_volume_divine, 0.8),
            include_live_exchange=False,
            force_refresh=force_refresh,
        )
        return ladder.model_dump(mode="json")

    eff_max_inv_div = max_investment_divine
    if eff_max_inv_div is None and parsed_budget is not None:
        amt, unit = parsed_budget
        if unit == "div":
            eff_max_inv_div = amt
        else:
            rates = scanner.economy.get_reference_rates(league)
            div_ex = float(rates.divine_exalted) if rates.divine_exalted > 0 else 450.0
            eff_max_inv_div = round(amt / div_ex, 4)

    eff_max_gold = max_gold_per_cycle if max_gold_per_cycle is not None else gold

    report = scanner.scan_all(
        league=league,
        min_volume_divine=min_volume_divine,
        min_roi_pct=min_roi_pct,
        max_investment_divine=eff_max_inv_div,
        max_gold_per_cycle=eff_max_gold,
        include_live_exchange=live_books,
        include_encounter_gated=include_encounter_gated,
        limit=limit,
        force_refresh=force_refresh,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_scan_arbitrage(
    budget: str | float | None = None,
    gold: int | None = None,
    min_volume_divine: float = 2.0,
    min_roi_pct: float = 5.0,
    max_investment_divine: float | None = None,
    max_gold_per_cycle: int | None = None,
    starting_exalted: float | None = None,
    gold_budget: int | None = None,
    target_divine: float | None = None,
    live_books: bool = True,
    include_encounter_gated: bool = True,
    limit: int = 25,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Scan PoE2 0.5.5 arbitrage plays or build a Gold ladder (unified budget '500'/'5d' + gold)."""
    return common._safe_tool_call(
        lambda: execute_scan_arbitrage(
            budget=budget,
            gold=gold,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            starting_exalted=starting_exalted,
            gold_budget=gold_budget,
            target_divine=target_divine,
            live_books=live_books,
            include_encounter_gated=include_encounter_gated,
            limit=limit,
            league=league,
            force_refresh=force_refresh,
        ),
        open_browser=open_browser or None,
    )


@common._mcp_tool
def poe2_parse_item(item_text: str) -> dict[str, Any]:
    """Parse PoE2 Ctrl+C / Ctrl+Alt+C clipboard text into ParsedItem plus PoB2-ready item text."""

    def _run() -> dict[str, Any]:
        parsed = parse_clipboard_item(item_text)
        out = parsed.model_dump(mode="json")
        out["pob_item_text"] = parsed_item_to_pob2_text(parsed)
        return out

    return common._safe_tool_call(_run)


@common._mcp_tool
def poe2_price_check(
    item_text: str,
    securable_only: bool = True,
    league: str = DEFAULT_LEAGUE,
    roll_tolerance: float = 0.9,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Price-check a PoE2 item across live exchange and trade2 listings with fixer warnings."""

    def _run() -> dict[str, Any]:
        require_text_for_socket_query(item_text)
        res = common.get_trade_advisor().price_check_item(
            item_text,
            league=league,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
        )
        return res.model_dump(mode="json")

    return common._safe_tool_call(_run, open_browser=open_browser or None)


@common._mcp_tool
def poe2_find_upgrades(
    equip_slot: str,
    max_exalted: float | None = 50.0,
    min_spirit: int = 0,
    securable_only: bool = True,
    slot: str = "main",
    build_source: str | None = None,
    objective: str = "FullDPS",
    league: str = DEFAULT_LEAGUE,
    limit: int = 10,
    no_pob: bool = False,
    normalize_craft_topoff: bool = True,
    stat_filters: list[str] | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Find live trade2 slot upgrades and rank via headless PoB2 GetMiscCalculator()."""
    return common._safe_tool_call(
        lambda: execute_find_upgrades(
            equip_slot=equip_slot,
            max_exalted=max_exalted,
            min_spirit=min_spirit,
            securable_only=securable_only,
            slot=slot,
            build_source=build_source,
            objective=objective,
            stat_filters=stat_filters,
            no_pob=no_pob,
            normalize_craft_topoff=normalize_craft_topoff,
            limit=limit,
            league=league,
        ),
        open_browser=open_browser or None,
    )


@common._mcp_tool
def poe2_plan_upgrades(
    budgets: list[float | str] | str,
    offers: list[BudgetOffer] | None = None,
    equip_slots: list[str] | None = None,
    slot: str = "main",
    objective: BudgetObjective = "dps",
    league: str = DEFAULT_LEAGUE,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Plan gear in PoB2 per Exalted budget using supplied offers or live international buyouts."""
    return common._safe_tool_call(
        lambda: execute_plan_upgrades(
            budgets=budgets,
            offers=offers,
            equip_slots=equip_slots,
            slot=slot,
            objective=objective,
            league=league,
        ),
        open_browser=open_browser or None,
    )


def execute_triage_dump(
    *,
    items: Sequence[str] | str,
    min_exalted: float = 5.0,
    roll_tolerance: float = 0.9,
    securable_only: bool = True,
    live_trade: bool = True,
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    split_list = split_multi_item_clipboard_dump(items)
    report = common.get_trade_advisor().triage_clipboard_dump(
        split_list,
        league=league,
        min_sell_exalted=min_exalted,
        roll_tolerance=roll_tolerance,
        securable_only=securable_only,
        live_trade=live_trade,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_triage_dump(
    items: list[str] | str,
    min_exalted: float = 5.0,
    securable_only: bool = True,
    live_trade: bool = True,
    roll_tolerance: float = 0.9,
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    """Batch price-check & classify multi-item PoE2 Ctrl+C dump into sell/craft/unveil/salvage."""
    return common._safe_tool_call(
        lambda: execute_triage_dump(
            items=items,
            min_exalted=min_exalted,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
            live_trade=live_trade,
            league=league,
        )
    )
