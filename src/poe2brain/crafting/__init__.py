# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib
from typing import Any

_MODULE_EXPORTS: dict[str, tuple[str, ...]] = {
    "poe2brain.crafting.hypergraph": (
        "FlexGroupSpec",
        "HypergraphPlanSolution",
        "HypergraphSspSolver",
        "HyperState",
        "JackpotSpec",
        "parse_flex_expression",
        "parse_jackpot_expression",
        "plan_craft_v2",
    ),
    "poe2brain.crafting.next_step": (
        "CraftNextOption",
        "CraftNextReport",
        "CraftSweetspotReport",
        "DilutionTrap",
        "IlvlBreakpoint",
        "StopLossVerdict",
        "find_craft_sweetspot",
        "recommend_craft_next",
    ),
    "poe2brain.crafting.planner": (
        "CraftingPlanner",
        "PriceBook",
        "get_reference_crafting_prices",
    ),
    "poe2brain.crafting.pool": (
        "BaseItemEntry",
        "CraftingMod",
        "CraftingState",
        "LeverEntry",
        "ModEntry",
        "ModPoolEngine",
        "PoolEvalResult",
        "RemovedLeverError",
        "TargetSpec",
        "exact_three_choice_unveil_prob",
    ),
    "poe2brain.crafting.profit": (
        "BudgetTier",
        "CraftProfitEvaluation",
        "CraftProfitScanner",
        "CraftProfitScanReport",
        "CraftRecipeSpec",
        "CraftStageSpec",
        "MarketQuerySpec",
        "MarketQuoteSummary",
        "RecipeExecutionStep",
        "build_sanitized_crafting_prices",
        "build_trade_query_from_market_spec",
        "default_curated_recipes",
        "format_craft_profit_slim",
    ),
}

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    name: (mod_name, name)
    for mod_name, names in _MODULE_EXPORTS.items()
    for name in names
}

__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
