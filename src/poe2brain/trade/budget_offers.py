# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction
from itertools import combinations, islice, product, zip_longest
from math import prod
from typing import Any

from poe2brain.config import CN_MARKET_URL
from poe2brain.pob.budget import (
    MAX_BUDGET_COMBINATIONS,
    MAX_BUDGET_SLOTS,
    BudgetObjective,
    BudgetOffer,
    _assignments,
    _rejection,
)
from poe2brain.pob.service import BuildService, _to_build_stats
from poe2brain.trade.stat_matcher import validate_trade_budget
from poe2brain.trade.trade2_client import TRADE2_MAX_FETCH_BATCH, Trade2Client
from poe2brain.trade.upgrade_queries import search_upgrade_listings, targeted_upgrade_queries

CN_PLAN_HINT = (
    f"请在国服市集 {CN_MARKET_URL} 获取装备与崇高价格，"
    "然后用 poe2 trade plan --offers 或 poe2_plan_upgrades 的 offers 在本地计算。"
)


def _over_combination_limit(groups: list[list[BudgetOffer]], budget: Fraction) -> bool:
    if prod(len(group) + 1 for group in groups) <= MAX_BUDGET_COMBINATIONS + 1:
        return False
    affordable = _assignments(groups, budget)
    return next(islice(affordable, MAX_BUDGET_COMBINATIONS, None), None) is not None


def _headroom(stats: dict[str, Any]) -> tuple[float, ...]:
    return (
        *(
            stats[f"{element}Resist"] + stats[f"{element}ResistOverCap"]
            for element in ("Fire", "Cold", "Lightning", "Chaos")
        ),
        *(stats[attr] - stats[f"Req{attr}"] for attr in ("Str", "Dex", "Int")),
        stats["SpiritUnreserved"],
    )


def _shortlist(
    svc: BuildService,
    slot: str,
    groups: list[list[BudgetOffer]],
    budgets: Sequence[float],
    objective: BudgetObjective,
) -> list[list[BudgetOffer]]:
    metric = "EffectiveDPS" if objective == "dps" else "TotalEHP"
    gains: dict[tuple[int, str], float] = {}
    individually_valid: set[tuple[int, str]] = set()
    margin_deltas: dict[tuple[int, str], tuple[float, ...]] = {}
    baseline_margins: tuple[float, ...] = ()
    for index, group in enumerate(groups):
        items = [{"id": o.listing_id, "targetSlot": o.slot, "itemText": o.item_text} for o in group]
        if not items:
            continue
        results = svc.bridge.call("diff_items_batch", {"slot": slot, "items": items})["results"]
        for result in results:
            if not result["ok"]:
                continue
            key = (index, result["id"])
            before, after = result["before"], result["after"]
            gains[key] = after[metric] - before[metric]
            margins = _headroom(before)
            if not baseline_margins:
                baseline_margins = (
                    *(
                        before[f"{element}ResistOverCap"]
                        for element in ("Fire", "Cold", "Lightning", "Chaos")
                    ),
                    *(max(0, m) for m in margins[4:]),
                )
            margin_deltas[key] = tuple(
                a - b for a, b in zip(_headroom(after), margins, strict=True)
            )
            if _rejection(_to_build_stats(before), _to_build_stats(after)) is None:
                individually_valid.add(key)

    by_key = {(index, o.listing_id): o for index, group in enumerate(groups) for o in group}
    prices = {key: Fraction(str(offer.price_exalted)) for key, offer in by_key.items()}
    slot_keys = [
        [(i, o.listing_id) for o in group if (i, o.listing_id) in gains]
        for i, group in enumerate(groups)
    ]
    ranked = [sorted(keys, key=lambda k: (-gains[k], prices[k])) for keys in slot_keys]
    caps = sorted({Fraction(str(budget)) for budget in budgets})
    ceiling = caps[-1]
    pairs = []
    for left, right in combinations(slot_keys, 2):
        for a, b in product(left, right):
            cost = prices[a] + prices[b]
            if a[1] == b[1] or cost > ceiling:
                continue
            # Preserve potential repairs of resistance, attribute or Spirit losses for joint PoB2.
            if all(
                base + da + db >= 0
                for base, da, db in zip(
                    baseline_margins, margin_deltas[a], margin_deltas[b], strict=True
                )
            ):
                pairs.append((gains[a] + gains[b], cost, a, b))
    pairs.sort(key=lambda p: (-p[0], p[1]))

    priorities: list[list[tuple[int, str]]] = [[] for _ in groups]
    for cap in [ceiling, *caps[:-1]]:
        for index, keys in enumerate(ranked):
            winner = next(
                (k for k in keys if k in individually_valid and gains[k] > 0 and prices[k] <= cap),
                None,
            )
            if winner:
                priorities[index].append(winner)
        pair = next((p for p in pairs if p[0] > 0 and p[1] <= cap), None)
        if pair:
            for k in pair[2:]:
                priorities[k[0]].append(k)
    for index, keys in enumerate(ranked):
        by_value = sorted(keys, key=lambda k: -gains[k] / float(prices[k]))
        for by_gain, per_exalted in zip(keys, by_value, strict=True):
            priorities[index].extend((by_gain, per_exalted))
        priorities[index] = list(dict.fromkeys(priorities[index]))

    selected: list[list[BudgetOffer]] = [[] for _ in groups]
    for layer in zip_longest(*priorities):
        for key in layer:
            if key is None:
                continue
            group = selected[key[0]]
            group.append(by_key[key])
            if _over_combination_limit(selected, ceiling):
                group.pop()
    return selected


def discover_budget_offers(
    svc: BuildService,
    trade: Trade2Client,
    *,
    slot: str,
    equip_slots: Sequence[str],
    budgets: Sequence[float],
    objective: BudgetObjective,
    league: str,
) -> tuple[list[BudgetOffer], dict[str, Any]]:
    slots = list(dict.fromkeys(equip_slots))
    if not 1 <= len(slots) <= MAX_BUDGET_SLOTS:
        raise ValueError(f"Choose 1 to {MAX_BUDGET_SLOTS} equipment slots for live discovery.")
    if not budgets:
        raise ValueError("Provide at least one budget in Exalted.")
    for budget in budgets:
        validate_trade_budget(budget)
    max_price = max(budgets)
    level = svc.get_stats(slot).level
    groups: list[list[BudgetOffer]] = []
    searches = []
    for equip_slot in slots:
        weights = svc.compute_slot_trade_weights(
            equip_slot,
            build_slot=slot,
            metric="FullDPS" if objective == "dps" else "TotalEHP",
            league=league,
            max_price_exalted=max_price,
            securable_only=True,
        )
        query = weights.trade2_weighted_filter
        if not query:
            raise ValueError(f"PoB2 could not generate a trade query for {equip_slot!r}.")
        requirements = query["query"]["filters"].setdefault("req_filters", {"filters": {}})
        requirements["filters"]["lvl"] = {"max": level}
        floors = svc.slot_resistance_floors(equip_slot, build_slot=slot) if len(slots) == 1 else {}
        pages, url_by_id, listings, fetched = search_upgrade_listings(
            trade,
            [("broad", query), *targeted_upgrade_queries(weights, resistance_floors=floors)],
            league=league,
            securable_only=True,
            both_price_ends=True,
        )
        cheapest = pages[0][2]
        eligible = sorted(
            (
                row
                for row in listings
                if row.is_instant_buyout
                and row.price_exalted <= max_price
                and (row.required_level is None or row.required_level <= level)
                and row.listing_id in url_by_id
                and row.pob_item_text
            ),
            key=lambda row: (row.price_exalted, row.listing_id),
        )
        offers = []
        for item in eligible:
            offers.append(
                BudgetOffer(
                    slot=equip_slot,
                    listing_id=item.listing_id,
                    label=" ".join(filter(None, (item.item_name, item.base_type))),
                    price_exalted=item.price_exalted,
                    price_amount=item.price_amount,
                    price_currency=item.price_currency,
                    item_text=item.pob_item_text,
                    required_level=item.required_level,
                    gold_fee=item.fee,
                    trade_url=url_by_id[item.listing_id],
                )
            )
        groups.append(offers)
        searches.append(
            {
                "slot": equip_slot,
                "market_matches": cheapest.total,
                "market_matches_inexact": cheapest.inexact,
                "queries": [
                    {
                        "strategy": strategy,
                        "price_sort": direction,
                        "market_matches": page.total,
                        "query_id": page.id,
                        "trade_url": page.trade_url,
                        "returned_ids": len(page.result),
                    }
                    for strategy, direction, page in pages
                ],
                "listings_fetched": fetched,
                "eligible_buyouts": len(eligible),
            }
        )
    pruned = _over_combination_limit(groups, Fraction(str(max_price)))
    if pruned:
        groups = _shortlist(svc, slot, groups, budgets, objective)
    for search, group in zip(searches, groups, strict=True):
        search["offers_sampled"] = len(group)
    offers = [offer for group in groups for offer in group]
    return offers, {
        "kind": "international_trade2",
        "league": league,
        "max_price_exalted": max_price,
        "character_level": level,
        "max_listings_fetched_per_slot": 3 * TRADE2_MAX_FETCH_BATCH,
        "max_offers_per_slot": 3 * TRADE2_MAX_FETCH_BATCH,
        "shortlisted_for_combination_limit": pruned,
        "sampling": "Both price extremes of the broad search and the cheapest buyouts matching "
        "PoB2's targeted affixes. Oversized pools are shortlisted by native single-item "
        "comparisons before complete gear combinations are measured.",
        "searches": searches,
        "offers": [offer.model_dump(mode="json") for offer in offers],
    }
