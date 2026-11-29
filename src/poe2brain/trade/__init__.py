# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pillar 3: Live PoE2 economy, item clipboard parser, stat matcher, and trade2 client."""

from __future__ import annotations

from poe2brain.trade.advisor import (
    DumpTriageBucket,
    DumpTriageEntry,
    DumpTriageReport,
    TradeAdvisor,
)
from poe2brain.trade.arbitrage import (
    ArbitrageMechanism,
    ArbitrageOpportunity,
    ArbitrageScanner,
    ArbitrageScanReport,
    ArbitrageTrapWarning,
    CompoundingLadderReport,
    CompoundingRung,
    OrderBookQuote,
    compute_profit_per_10k_gold,
    estimate_alva_gold_per_unit,
    estimate_leg_gold,
)
from poe2brain.trade.economy import (
    EconomyService,
    LeagueEconomySummary,
    MarketOpportunity,
    PriceHistoryPoint,
    ReferenceRates,
    UniqueMarketQuote,
    normalize_market_slug,
)
from poe2brain.trade.ee2_bundle import DEFAULT_EE2_DATA_DIR, EE2Bundle, get_default_bundle
from poe2brain.trade.farming import FarmingFocus, LeagueStage, recommend_farming_strategies
from poe2brain.trade.item_parser import (
    extract_stack_size,
    extract_unrevealed_desecrated_sides,
    parse_clipboard_item,
    parsed_item_to_pob2_text,
    resolve_slot_or_category,
    resolve_trade_category,
    split_multi_item_clipboard_dump,
    strip_wiki_markup,
    trade2_fetch_to_pob2_text,
)
from poe2brain.trade.stat_matcher import (
    MatchedStat,
    NaturalStatCandidate,
    build_item_trade_query,
    build_natural_trade_query,
    match_mod_line,
    resolve_natural_stat,
)
from poe2brain.trade.trade2_client import (
    DetailedPriceCheckResult,
    ExchangeOffer,
    Trade2Client,
    TradeExchangeResponse,
    TradeSearchResponse,
    build_trade_url,
    deduplicate_listings_by_account,
    summarize_price_check,
)

__all__ = [
    "ArbitrageMechanism",
    "ArbitrageOpportunity",
    "ArbitrageScanReport",
    "ArbitrageScanner",
    "ArbitrageTrapWarning",
    "CompoundingLadderReport",
    "CompoundingRung",
    "DEFAULT_EE2_DATA_DIR",
    "DetailedPriceCheckResult",
    "DumpTriageBucket",
    "DumpTriageEntry",
    "DumpTriageReport",
    "EE2Bundle",
    "EconomyService",
    "ExchangeOffer",
    "LeagueEconomySummary",
    "MarketOpportunity",
    "MatchedStat",
    "NaturalStatCandidate",
    "OrderBookQuote",
    "FarmingFocus",
    "LeagueStage",
    "PriceHistoryPoint",
    "ReferenceRates",
    "Trade2Client",
    "TradeAdvisor",
    "TradeExchangeResponse",
    "TradeSearchResponse",
    "UniqueMarketQuote",
    "build_item_trade_query",
    "build_natural_trade_query",
    "build_trade_url",
    "compute_profit_per_10k_gold",
    "deduplicate_listings_by_account",
    "estimate_alva_gold_per_unit",
    "estimate_leg_gold",
    "extract_stack_size",
    "extract_unrevealed_desecrated_sides",
    "get_default_bundle",
    "match_mod_line",
    "normalize_market_slug",
    "parse_clipboard_item",
    "parsed_item_to_pob2_text",
    "recommend_farming_strategies",
    "resolve_natural_stat",
    "resolve_slot_or_category",
    "resolve_trade_category",
    "split_multi_item_clipboard_dump",
    "strip_wiki_markup",
    "summarize_price_check",
    "trade2_fetch_to_pob2_text",
]
