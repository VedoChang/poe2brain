# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pillar 3: Live PoE2 economy, item clipboard parser, stat matcher, and trade2 client."""

from __future__ import annotations

import importlib
from typing import Any

_MODULE_EXPORTS: dict[str, tuple[str, ...]] = {
    "poe2brain.trade.advisor": (
        "DumpTriageBucket",
        "DumpTriageEntry",
        "DumpTriageReport",
        "TradeAdvisor",
    ),
    "poe2brain.trade.arbitrage": (
        "ArbitrageMechanism",
        "ArbitrageOpportunity",
        "ArbitrageScanner",
        "ArbitrageScanReport",
        "ArbitrageTrapWarning",
        "CompoundingLadderReport",
        "CompoundingRung",
        "OrderBookQuote",
        "compute_profit_per_10k_gold",
        "estimate_alva_gold_per_unit",
        "estimate_leg_gold",
    ),
    "poe2brain.trade.economy": (
        "EconomyService",
        "LeagueEconomySummary",
        "MarketOpportunity",
        "PriceHistoryPoint",
        "ReferenceRates",
        "UniqueMarketQuote",
        "normalize_market_slug",
    ),
    "poe2brain.trade.ee2_bundle": (
        "DEFAULT_EE2_DATA_DIR",
        "EE2Bundle",
        "get_default_bundle",
    ),
    "poe2brain.trade.farming": (
        "FarmingFocus",
        "LeagueStage",
        "recommend_farming_strategies",
    ),
    "poe2brain.trade.item_parser": (
        "extract_stack_size",
        "extract_unrevealed_desecrated_sides",
        "parse_clipboard_item",
        "parsed_item_to_pob2_text",
        "resolve_slot_or_category",
        "resolve_trade_category",
        "split_multi_item_clipboard_dump",
        "strip_wiki_markup",
        "trade2_fetch_to_pob2_text",
    ),
    "poe2brain.trade.link_builder": (
        "TRADE_LINK_PRESETS",
        "ResolvedStatFilter",
        "TradeLinkPreset",
        "TradeLinkResult",
        "TradeLinkSampleListing",
        "TradePresetSummary",
        "TradeStatSearchHit",
        "build_exchange_trade_url",
        "build_prefilled_trade_url",
        "build_trade_link",
        "list_trade_presets",
        "search_trade_stats",
    ),
    "poe2brain.trade.stat_matcher": (
        "MatchedStat",
        "NaturalStatCandidate",
        "build_item_trade_query",
        "build_natural_trade_query",
        "match_mod_line",
        "resolve_natural_stat",
    ),
    "poe2brain.trade.trade2_client": (
        "DetailedPriceCheckResult",
        "ExchangeOffer",
        "Trade2Client",
        "TradeExchangeResponse",
        "TradeSearchResponse",
        "build_trade_url",
        "deduplicate_listings_by_account",
        "summarize_price_check",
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
