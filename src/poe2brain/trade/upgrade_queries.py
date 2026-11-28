# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
from copy import deepcopy
from typing import Any

from poe2brain.browser_handoff import BrowserVerificationRequired
from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
from poe2brain.models.trade import TradeListing
from poe2brain.trade.trade2_client import TRADE2_MAX_FETCH_BATCH, Trade2Client, TradeSearchResponse


def _minimum_roll(stat: StatWeightEntry, fraction: float) -> float:
    assert stat.roll_min is not None and stat.roll_max is not None
    return min(stat.roll_max, math.ceil(stat.roll_min + (stat.roll_max - stat.roll_min) * fraction))


def targeted_upgrade_queries(
    weights: SlotStatWeights, *, resistance_floors: dict[str, int] | None = None
) -> list[tuple[str, dict[str, Any]]]:
    """Search for high rolls and for mid rolls paired with the build's other needs."""
    # PoB2 orders weights by measured gain at the slot's typical roll, across stat units.
    stats = [
        stat
        for stat in weights.weights
        if stat.weight > 0
        and stat.roll_min is not None
        and stat.roll_max is not None
        and stat.roll_max > 0
    ]
    if not stats:
        return []
    anchor = stats[0]
    resistance_filters = [
        {"id": f"pseudo.pseudo_total_{element}_resistance", "value": {"min": amount}}
        for element, amount in (resistance_floors or {}).items()
    ]
    levels = (
        [s for s in stats[1:] if "to Level of all" in s.stat_label]
        if ("to Level of all" in anchor.stat_label)
        else []
    )
    companion = next((s for s in stats[1:] if s not in levels), None)
    queries = []
    strategies = []
    if (
        weights.equipped_physical_dps
        and weights.objective != "TotalEHP"
        and anchor.stat_id in {"explicit.stat_1509134228", "explicit.stat_1940865751"}
    ):
        payload = deepcopy(weights.trade2_weighted_filter)
        equipment = payload["query"]["filters"].setdefault("equipment_filters", {"filters": {}})
        pdps = equipment["filters"].setdefault("pdps", {})
        pdps["min"] = max(round(weights.equipped_physical_dps, 1), pdps.get("min", 0))
        if pdps["min"] <= pdps.get("max", math.inf):
            payload["query"]["stats"] = []
            payload["sort"] = {"price": "asc"}
            queries.append(("physical_dps", payload))
    else:
        strategies.append(("high_impact_affix", 0.75, None))
    if resistance_filters or companion:
        strategy = "resistance_preserving" if resistance_filters else "paired_affixes"
        strategies.append((strategy, 0.5, companion))

    for strategy, fraction, secondary in strategies:
        minimum = _minimum_roll(anchor, fraction)
        alternatives = [{"id": anchor.stat_id, "value": {"min": minimum}}]
        # A projectile spell can benefit from either skill-level affix on one item.
        for level in levels:
            required = math.ceil(minimum * (anchor.weight / level.weight))
            if level.roll_max is not None and required <= level.roll_max:
                alternatives.append({"id": level.stat_id, "value": {"min": required}})
        groups: list[dict[str, Any]] = []
        required_filters = []
        if len(alternatives) > 1:
            groups.append({"type": "count", "value": {"min": 1}, "filters": alternatives})
        else:
            required_filters.extend(alternatives)
        if secondary:
            required_filters.append(
                {"id": secondary.stat_id, "value": {"min": _minimum_roll(secondary, 0.25)}}
            )
        if strategy == "resistance_preserving":
            required_filters.extend(resistance_filters)
        if required_filters:
            groups.append({"type": "and", "filters": required_filters})
        payload = deepcopy(weights.trade2_weighted_filter)
        payload["query"]["stats"] = groups
        payload["sort"] = {"price": "asc"}
        queries.append((strategy, payload))
    return queries


def search_upgrade_listings(
    trade: Trade2Client,
    queries: list[tuple[str, dict[str, Any]]],
    *,
    league: str,
    securable_only: bool,
    both_price_ends: bool = False,
    fetch_limit: int = TRADE2_MAX_FETCH_BATCH,
) -> tuple[list[tuple[str, str, TradeSearchResponse]], dict[str, str], list[TradeListing], int]:
    """Fetch each sampled listing once and retain the search URL that found it."""
    _, broad_query = queries[0]
    direction = "asc" if both_price_ends else broad_query["sort"]["price"]
    first = trade.search(
        broad_query, league=league, securable_only=securable_only, sort={"price": direction}
    )
    pages = [("broad", direction, first)]
    if both_price_ends and (first.inexact or first.total > len(first.result)):
        last = trade.search(
            broad_query, league=league, securable_only=securable_only, sort={"price": "desc"}
        )
        pages.append(("broad", "desc", last))
    url_by_id = {}
    per_page = fetch_limit // len(pages)
    for _, _, page in pages:
        ids = page.result[:per_page]
        if both_price_ends and len(page.result) > per_page:
            ids = [
                page.result[round(i * (len(page.result) - 1) / (per_page - 1))]
                for i in range(per_page)
            ]
        url_by_id.update(dict.fromkeys(ids, page.trade_url))
    for strategy, query in queries[1:]:
        page = trade.search(
            query, league=league, securable_only=securable_only, sort={"price": "asc"}
        )
        pages.append((strategy, "asc", page))
        url_by_id.update(dict.fromkeys(page.result[:TRADE2_MAX_FETCH_BATCH], page.trade_url))
    try:
        raw = trade.fetch(list(url_by_id)) if url_by_id else []
    except BrowserVerificationRequired as exc:
        exc.browser_url = first.trade_url
        raise
    listings = trade.parse_listings(raw, league=league) if raw else []
    return pages, url_by_id, listings, len(raw)
