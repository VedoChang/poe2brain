# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import difflib
import os
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from poe2brain.config import (
    DEFAULT_LEAGUE,
    POE2_PATCH,  # noqa: F401
    POE2SCOUT_API_BASE_URL,
    POENINJA_POE2_BASE_URL,
    GameRealm,
    get_game_realm,
    get_http_cache_dir,
    get_market_snapshot_manifest_url,
    normalize_league_name,
)
from poe2brain.http import Poe2HttpClient, get_cached_json
from poe2brain.models.trade import CurrencyQuote
from poe2brain.trade.economy_bosses import (
    ENDGAME_BOSS_SPECS,
    calculate_boss_ev,
    drop_pricing_note,
)
from poe2brain.trade.economy_sources import (
    _APOSTROPHE_RE,  # noqa: F401
    _NINJA_ITEM_TYPE_TO_CATEGORY,  # noqa: F401
    _NINJA_TYPE_TO_CATEGORY,  # noqa: F401
    _NON_ALNUM_RE,  # noqa: F401
    _SHARD_PARENT_ORBS,  # noqa: F401
    _TIERED_ORB_SLUG_CHAINS,  # noqa: F401
    CRAFTING_CATEGORIES,
    DEFAULT_ECONOMY_TTL_SECONDS,
    DIRECT_SLUG_ALIASES,
    POE2SCOUT_UNIQUE_CATEGORIES,
    POENINJA_EXCHANGE_TYPES,
    POENINJA_STASH_ITEM_TYPES,
    REQUIRED_CRAFTING_SLUGS,
    LeagueEconomySummary,
    MarketOpportunity,
    PriceHistoryPoint,
    ReferenceRates,
    UniqueMarketQuote,
    _build_league_snapshot,
    _build_quote,  # noqa: F401
    _candidate_alias_slugs,
    _compute_7d_change_from_logs,  # noqa: F401
    _extract_ninja_exalted_price,  # noqa: F401
    _is_placeholder_item_name,  # noqa: F401
    _LeagueSnapshot,
    _matches_category,
    _MergedMarketEntry,  # noqa: F401
    _normalize_category_filter,
    _pick_exalted_price,  # noqa: F401
    _positive_float,  # noqa: F401
    build_ninja_url,
    build_scout_url,
    export_snapshot_dict,
    fetch_live_source_payloads,
    fetch_remote_market_snapshot,
    is_reliquary_key_item,
    load_snapshot_from_dict,
    normalize_market_slug,
    parse_scout_currencies_by_category,
    parse_scout_item_history,
    parse_scout_leagues,
    parse_scout_uniques_by_category,
    query_wants_reliquary,
    sanitize_bulk_crafting_prices,
)

__all__ = [
    "CRAFTING_CATEGORIES",
    "DEFAULT_ECONOMY_TTL_SECONDS",
    "DIRECT_SLUG_ALIASES",
    "ENDGAME_BOSS_SPECS",
    "EconomyService",
    "LeagueEconomySummary",
    "MarketOpportunity",
    "POE2SCOUT_UNIQUE_CATEGORIES",
    "POENINJA_EXCHANGE_TYPES",
    "POENINJA_STASH_ITEM_TYPES",
    "PriceHistoryPoint",
    "REQUIRED_CRAFTING_SLUGS",
    "ReferenceRates",
    "UniqueMarketQuote",
    "build_ninja_url",
    "build_scout_url",
    "calculate_boss_ev",
    "drop_pricing_note",
    "export_snapshot_dict",
    "fetch_live_source_payloads",
    "fetch_remote_market_snapshot",
    "is_reliquary_key_item",
    "load_snapshot_from_dict",
    "normalize_market_slug",
    "query_wants_reliquary",
    "sanitize_bulk_crafting_prices",
]


class EconomyService:
    """PoE2 Tier-1 Economy & Exchange service (`poe2scout` + `poe.ninja` + `market-data`).

    Exalted Orb (`exalted = 1.0`) is the unit currency in Path of Exile 2.
    Never calls `poe.ninja`'s PoE1-only `/stash/current/currency/` endpoints.
    """

    def __init__(
        self,
        *,
        http_client: Poe2HttpClient | None = None,
        client: Poe2HttpClient | None = None,
        cache_dir: Path | None = None,
        ttl_seconds: float = DEFAULT_ECONOMY_TTL_SECONDS,
        poe2scout_base_url: str = POE2SCOUT_API_BASE_URL,
        poeninja_base_url: str = POENINJA_POE2_BASE_URL,
        ninja_exchange_types: Sequence[str] = POENINJA_EXCHANGE_TYPES,
        ninja_item_types: Sequence[str] = (),
        remote_snapshot_manifest_url: str | None = None,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        injected = http_client or client
        self._owns_client = injected is None
        self.http_client = injected or Poe2HttpClient()
        self.cache_dir = cache_dir
        self.ttl_seconds = ttl_seconds
        self.poe2scout_base_url = poe2scout_base_url.rstrip("/")
        self.poeninja_base_url = poeninja_base_url.rstrip("/")
        self.ninja_exchange_types = tuple(ninja_exchange_types)
        self.ninja_item_types = tuple(ninja_item_types)
        if remote_snapshot_manifest_url is not None:
            self.remote_snapshot_manifest_url = remote_snapshot_manifest_url.strip() or None
        else:
            auto_remote = (
                (injected is None or injected._sync_transport is None)
                and self.poe2scout_base_url == POE2SCOUT_API_BASE_URL.rstrip("/")
                and self.poeninja_base_url == POENINJA_POE2_BASE_URL.rstrip("/")
                and os.environ.get("POE2BRAIN_REMOTE_MARKET_SYNC", "1").strip().lower()
                not in {"0", "false", "no", "off"}
            )
            self.remote_snapshot_manifest_url = (
                get_market_snapshot_manifest_url() if auto_remote else None
            )
        self._now_fn = now_fn
        self._snapshots: dict[str, _LeagueSnapshot] = {}

    def close(self) -> None:
        if self._owns_client:
            self.http_client.close()

    def __enter__(self) -> EconomyService:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _scout_url(self, path: str) -> str:
        return build_scout_url(self.poe2scout_base_url, path)

    def _ninja_url(self, path: str) -> str:
        return build_ninja_url(self.poeninja_base_url, path)

    def _cached_get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        force_refresh: bool = False,
    ) -> Any:
        return get_cached_json(
            url,
            params=params,
            ttl_seconds=self.ttl_seconds,
            cache_dir=self.cache_dir,
            client=self.http_client,
            force_refresh=force_refresh,
            allow_stale_on_error=True,
            now_fn=self._now_fn,
        )

    def list_leagues(self, *, force_refresh: bool = False) -> list[LeagueEconomySummary]:
        raw = self._cached_get(self._scout_url("/poe2/Leagues"), force_refresh=force_refresh)
        return parse_scout_leagues(raw)

    def get_exchange_overview(
        self,
        exchange_type: str = "Currency",
        league: str = DEFAULT_LEAGUE,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if exchange_type not in POENINJA_EXCHANGE_TYPES:
            raise ValueError(
                f"Unsupported poe.ninja PoE2 exchange type {exchange_type!r}; "
                f"expected one of {POENINJA_EXCHANGE_TYPES}"
            )
        url = self._ninja_url("/economy/exchange/current/overview")
        league = normalize_league_name(league)
        data = self._cached_get(
            url,
            params={"league": league, "type": exchange_type},
            force_refresh=force_refresh,
        )
        return dict(data) if isinstance(data, Mapping) else {}

    def get_item_overview(
        self,
        item_type: str = "UniqueJewels",
        league: str = DEFAULT_LEAGUE,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if item_type not in POENINJA_STASH_ITEM_TYPES:
            raise ValueError(
                f"Unsupported poe.ninja PoE2 stash item type {item_type!r}; "
                f"expected one of {POENINJA_STASH_ITEM_TYPES}"
            )
        url = self._ninja_url("/economy/stash/current/item/overview")
        league = normalize_league_name(league)
        data = self._cached_get(
            url,
            params={"league": league, "type": item_type},
            force_refresh=force_refresh,
        )
        return dict(data) if isinstance(data, Mapping) else {}

    def get_reference_rates(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        force_refresh: bool = False,
    ) -> ReferenceRates:
        snap = self._ensure_snapshot(league, force_refresh=force_refresh)
        return snap.rates

    def convert_to_exalted(
        self,
        amount: float,
        currency: str,
        league: str = DEFAULT_LEAGUE,
    ) -> float | None:
        if amount < 0:
            return None
        if amount == 0:
            return 0.0
        norm = currency.strip().lower()
        if norm in ("exalted", "ex", "exalt", "exalted-orb"):
            return float(amount)

        rates = self.get_reference_rates(league)
        for cand in _candidate_alias_slugs(currency):
            unit = rates.rates_in_exalted.get(cand)
            if unit is not None and unit > 0:
                return float(amount) * unit

        quote_obj = self.get_price(currency, league=league)
        if quote_obj is not None and quote_obj.exalted > 0:
            return float(amount) * quote_obj.exalted
        return None

    def get_price(
        self,
        query_or_id: str,
        league: str = DEFAULT_LEAGUE,
        *,
        category: str | None = None,
        force_refresh: bool = False,
    ) -> CurrencyQuote | None:
        from poe2brain.knowledge.zh_aliases import translate_zh_query

        query_clean = translate_zh_query(query_or_id.strip())
        if not query_clean:
            return None

        snap = self._ensure_snapshot(league, force_refresh=force_refresh)
        cat_filter = _normalize_category_filter(category)

        # 1. Exact ID or alias lookup
        matched_unpriced_unique = False
        for cand in _candidate_alias_slugs(query_clean):
            canonical_id = snap.alias_to_id.get(cand) or (
                cand if cand in snap.entries_by_id else None
            )
            if canonical_id:
                entry = snap.entries_by_id.get(canonical_id)
                if entry is not None and _matches_category(entry.category, cat_filter):
                    if entry.quote is not None:
                        return entry.quote
                    if entry.category in POE2SCOUT_UNIQUE_CATEGORIES:
                        matched_unpriced_unique = True
                        break
                    return None

        # 2. Normalized token/prefix lookup (reject low-score edit-distance substitutions)
        min_score = 0.99 if matched_unpriced_unique else 0.78
        matches = self.search_prices(
            query_clean,
            league=league,
            category=category,
            limit=1,
            force_refresh=False,
            min_score=min_score,
        )
        return matches[0] if matches else None

    def search_prices(
        self,
        query: str,
        league: str = DEFAULT_LEAGUE,
        *,
        category: str | None = None,
        limit: int = 10,
        force_refresh: bool = False,
        min_score: float = 0.0,
    ) -> list[CurrencyQuote]:
        from poe2brain.knowledge.zh_aliases import translate_zh_query

        query_slug = normalize_market_slug(translate_zh_query(query))
        if not query_slug:
            return []

        snap = self._ensure_snapshot(league, force_refresh=force_refresh)
        cat_filter = _normalize_category_filter(category)
        query_tokens = [t for t in query_slug.split("-") if t]
        wants_reliquary = query_wants_reliquary(query_slug)
        exact_non_vault_entry = snap.entries_by_id.get(query_slug)
        if exact_non_vault_entry is not None and exact_non_vault_entry.category == "vaultkeys":
            exact_non_vault_entry = None

        scored: list[tuple[float, float, CurrencyQuote]] = []
        for entry in snap.entries_by_id.values():
            if entry.quote is None or not _matches_category(entry.category, cat_filter):
                continue
            if (
                not wants_reliquary
                and exact_non_vault_entry is not None
                and is_reliquary_key_item(entry.name, category=entry.category)
            ):
                continue

            name_slug = normalize_market_slug(entry.name)
            full_slug = (
                normalize_market_slug(f"{entry.name} {entry.base_type}")
                if entry.base_type
                else name_slug
            )
            id_slug = normalize_market_slug(entry.id)

            score = 0.0
            if query_slug in (id_slug, name_slug, full_slug):
                score = 1.0
            elif name_slug.startswith(query_slug) or id_slug.startswith(query_slug):
                score = 0.93 - min(0.1, (len(name_slug) - len(query_slug)) * 0.003)
            else:
                hay_tokens = set(full_slug.split("-")) | set(id_slug.split("-"))
                if query_tokens and all(qt in hay_tokens for qt in query_tokens):
                    score = 0.88 - min(0.12, max(0, len(hay_tokens) - len(query_tokens)) * 0.02)
                elif query_slug in full_slug or query_slug in id_slug:
                    score = 0.80
                else:
                    ratio = max(
                        difflib.SequenceMatcher(None, query_slug, name_slug).ratio(),
                        difflib.SequenceMatcher(None, query_slug, id_slug).ratio(),
                    )
                    if ratio >= 0.74:
                        score = ratio * 0.78

            if score > 0:
                liquidity_tiebreak = entry.volume_divine or 0.0
                scored.append((score, liquidity_tiebreak, entry.quote))

        scored.sort(key=lambda row: (row[0], row[1], row[2].exalted), reverse=True)
        has_exact = any(row[0] >= 0.99 for row in scored)
        if not has_exact and not wants_reliquary:
            probe_cats: list[str] = []
            if cat_filter in POE2SCOUT_UNIQUE_CATEGORIES:
                probe_cats = [cat_filter]
            elif (
                exact_non_vault_entry is not None
                and exact_non_vault_entry.category in POE2SCOUT_UNIQUE_CATEGORIES
            ):
                probe_cats = [exact_non_vault_entry.category]
            elif cat_filter in (None, "unique", "uniques") and (
                not scored or all("reliquary-key" in r[2].id for r in scored)
            ):
                probe_cats = ["jewel"]
            for ucat in probe_cats:
                try:
                    uqs = self.get_uniques_by_category(
                        ucat, league=league, page=1, per_page=250, force_refresh=False
                    )
                except (httpx.HTTPError, OSError, AssertionError):
                    continue
                for uq in uqs:
                    uq_slug = normalize_market_slug(uq.name)
                    if query_slug in (
                        uq_slug,
                        normalize_market_slug(f"{uq.name} {uq.base_type or ''}"),
                    ):
                        scored.append((1.0, float(uq.quantity or 0), uq))
                    elif query_slug in uq_slug:
                        scored.append((0.85, float(uq.quantity or 0), uq))
                scored.sort(key=lambda row: (row[0], row[1], row[2].exalted), reverse=True)

        return [row[2] for row in scored if row[0] >= min_score][: max(1, limit)]

    def get_bulk_crafting_prices(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        force_refresh: bool = False,
    ) -> dict[str, CurrencyQuote | None]:
        """Return `{currency_slug: CurrencyQuote | None}` for the crafting engine.

        Invariants:
        - `exalted` is always `1.0`.
        - Unpriced (`<= 0`) or unavailable/removed crafting orbs are NEVER returned as `0`;
          they are explicitly mapped to `None`.
        - Thin-volume (`< 0.08 Div`) dust/RMT outliers are floored/capped and Basic <= Greater
          <= Perfect orb monotonicity is enforced.
        """
        snap = self._ensure_snapshot(league, force_refresh=force_refresh)
        return sanitize_bulk_crafting_prices(snap)

    def get_currencies_by_category(
        self,
        category: str,
        league: str = DEFAULT_LEAGUE,
        *,
        page: int = 1,
        per_page: int = 250,
        force_refresh: bool = False,
    ) -> list[CurrencyQuote]:
        rates = self.get_reference_rates(league, force_refresh=force_refresh)
        snap = self._ensure_snapshot(league, force_refresh=False)
        enc_league = quote(league, safe="")
        raw = self._cached_get(
            self._scout_url(f"/poe2/Leagues/{enc_league}/Currencies/ByCategory"),
            params={
                "category": category.strip().lower(),
                "page": page,
                "perPage": per_page,
                "referenceCurrency": "exalted",
            },
            force_refresh=force_refresh,
        )
        return parse_scout_currencies_by_category(
            raw, category=category, league=league, rates=rates, snap=snap
        )

    def get_uniques_by_category(
        self,
        category: str,
        league: str = DEFAULT_LEAGUE,
        *,
        page: int = 1,
        per_page: int = 250,
        force_refresh: bool = False,
    ) -> list[UniqueMarketQuote]:
        rates = self.get_reference_rates(league, force_refresh=force_refresh)
        enc_league = quote(league, safe="")
        raw = self._cached_get(
            self._scout_url(f"/poe2/Leagues/{enc_league}/Uniques/ByCategory"),
            params={
                "category": category.strip().lower(),
                "page": page,
                "perPage": per_page,
            },
            force_refresh=force_refresh,
        )
        return parse_scout_uniques_by_category(raw, category=category, league=league, rates=rates)

    def get_item_history(
        self,
        item_id_or_query: int | str,
        league: str = DEFAULT_LEAGUE,
        *,
        log_count: int = 168,
        force_refresh: bool = False,
    ) -> list[PriceHistoryPoint]:
        resolved_id = self._resolve_scout_item_id(item_id_or_query, league=league)
        enc_league = quote(league, safe="")
        raw = self._cached_get(
            self._scout_url(f"/poe2/Leagues/{enc_league}/Items/{resolved_id}/History"),
            params={"logCount": log_count},
            force_refresh=force_refresh,
        )
        return parse_scout_item_history(raw)

    def get_pair_history(
        self,
        currency_one: int | str,
        currency_two: int | str,
        league: str = DEFAULT_LEAGUE,
        *,
        limit: int = 168,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        id_one = self._resolve_scout_currency_item_id(currency_one, league=league)
        id_two = self._resolve_scout_currency_item_id(currency_two, league=league)
        enc_league = quote(league, safe="")
        raw = self._cached_get(
            self._scout_url(
                f"/poe2/Leagues/{enc_league}/Currencies/Pairs/{id_one}/{id_two}/History"
            ),
            params={"limit": limit},
            force_refresh=force_refresh,
        )
        history = raw.get("History", []) if isinstance(raw, Mapping) else []
        rows = [dict(item) for item in history if isinstance(item, Mapping)]
        if rows:
            return rows

        # When poe2scout returns empty pair buckets on a fresh league, derive ratio series
        # from the two items' 7-day `/Items/{itemId}/History` series.
        hist_one = self.get_item_history(
            currency_one, league=league, log_count=limit, force_refresh=force_refresh
        )
        if str(currency_two).strip().lower() in ("exalted", "ex", "exalted-orb"):
            return [
                {
                    "timestamp": pt.timestamp,
                    "relative_price": pt.price_exalted,
                    "quantity": pt.quantity,
                    "source": "poe2scout_item_history",
                }
                for pt in hist_one[:limit]
            ]

        hist_two = self.get_item_history(
            currency_two, league=league, log_count=limit, force_refresh=force_refresh
        )
        by_hour_two = {
            str(pt.timestamp)[:13]: pt.price_exalted for pt in hist_two if pt.price_exalted > 0
        }
        derived: list[dict[str, Any]] = []
        for pt in hist_one:
            denom = by_hour_two.get(str(pt.timestamp)[:13])
            if denom and denom > 0:
                derived.append(
                    {
                        "timestamp": pt.timestamp,
                        "relative_price": round(pt.price_exalted / denom, 6),
                        "quantity": pt.quantity,
                        "source": "poe2scout_item_history",
                    }
                )
        return derived[:limit]

    def scan_market_opportunities(
        self,
        league: str = DEFAULT_LEAGUE,
        category: str | None = None,
        min_volume_divine: float = 5.0,
        *,
        limit: int = 25,
        force_refresh: bool = False,
    ) -> list[MarketOpportunity]:
        snap = self._ensure_snapshot(league, force_refresh=force_refresh)
        rates = snap.rates
        cat_filter = _normalize_category_filter(category)
        opportunities: list[MarketOpportunity] = []

        div_entry = snap.entries_by_id.get("divine")
        scout_div_ex = (
            div_entry.scout_exalted
            if (div_entry is not None and div_entry.scout_exalted and div_entry.scout_exalted > 0)
            else rates.divine_exalted
        )
        ninja_div_ex = (
            div_entry.ninja_exalted
            if (div_entry is not None and div_entry.ninja_exalted and div_entry.ninja_exalted > 0)
            else (rates.ninja_divine_exalted or rates.divine_exalted)
        )

        for entry in snap.entries_by_id.values():
            if entry.quote is None or not _matches_category(entry.category, cat_filter):
                continue

            vol_div = entry.volume_divine or 0.0
            chg_7d = entry.change_7d_pct

            # 1. High-liquidity exchange movers (7d trend + real exchange volume)
            if vol_div >= min_volume_divine and chg_7d is not None and abs(chg_7d) >= 10.0:
                direction = "surging" if chg_7d > 0 else "cooling"
                opportunities.append(
                    MarketOpportunity(
                        id=entry.id,
                        name=entry.name,
                        category=entry.category,
                        kind="high_volume_mover",
                        exalted=entry.quote.exalted,
                        divine=entry.quote.divine,
                        volume_divine=vol_div,
                        max_volume_currency=entry.max_volume_currency,
                        change_7d_pct=chg_7d,
                        scout_exalted=entry.scout_exalted,
                        ninja_exalted=entry.ninja_exalted,
                        rationale=(
                            f"Liquid exchange {direction} ({chg_7d:+.1f}% 7d, "
                            f"{vol_div:.1f} Divine volume via "
                            f"{entry.max_volume_currency or 'exchange'})."
                        ),
                    )
                )

            # 2. Numeraire-normalized cross-source spread (eliminating Ex/Div VWAP lag)
            if (
                entry.id not in ("divine", "exalted")
                and vol_div >= min_volume_divine
                and entry.scout_exalted is not None
                and entry.ninja_exalted is not None
                and entry.scout_exalted > 0
                and entry.ninja_exalted > 0
                and scout_div_ex > 0
                and ninja_div_ex > 0
            ):
                scout_in_div = entry.scout_exalted / scout_div_ex
                ninja_in_div = entry.ninja_exalted / ninja_div_ex
                est_units = vol_div / max(0.001, ninja_in_div)
                low_div = min(scout_in_div, ninja_in_div)
                high_div = max(scout_in_div, ninja_in_div)
                spread_pct = ((high_div / low_div) - 1.0) * 100.0
                if 12.0 <= spread_pct <= 400.0 and est_units >= 5.0:
                    opportunities.append(
                        MarketOpportunity(
                            id=entry.id,
                            name=entry.name,
                            category=entry.category,
                            kind="cross_source_spread",
                            exalted=entry.quote.exalted,
                            divine=entry.quote.divine,
                            volume_divine=vol_div,
                            max_volume_currency=entry.max_volume_currency,
                            change_7d_pct=chg_7d,
                            spread_pct=round(spread_pct, 2),
                            scout_exalted=entry.scout_exalted,
                            ninja_exalted=entry.ninja_exalted,
                            rationale=(
                                f"{spread_pct:.1f}% Divine-normalized divergence "
                                f"(poe.ninja {ninja_in_div:.3f} Div vs "
                                f"poe2scout {scout_in_div:.3f} Div; {vol_div:.1f} Div vol)."
                            ),
                        )
                    )

        # 3. High-value chanceable & meta uniques (from poe2scout Uniques/ByCategory)
        unique_cats_to_scan: list[str] = []
        if cat_filter is None or cat_filter in ("unique", "uniques"):
            unique_cats_to_scan = ["accessory", "flask", "jewel"]
        elif cat_filter in POE2SCOUT_UNIQUE_CATEGORIES:
            unique_cats_to_scan = [cat_filter]

        for ucat in unique_cats_to_scan:
            try:
                uniques = self.get_uniques_by_category(
                    ucat, league=league, page=1, per_page=60, force_refresh=False
                )
            except httpx.HTTPError:
                continue

            for uq in uniques:
                qty = uq.quantity or 0
                div_val = uq.divine or (uq.exalted / rates.divine_exalted)
                if qty < 5 or div_val < 1.0:
                    continue
                if uq.is_chanceable and div_val >= 2.0:
                    opportunities.append(
                        MarketOpportunity(
                            id=uq.id,
                            name=uq.name,
                            category=uq.category,
                            kind="chanceable_unique",
                            exalted=uq.exalted,
                            divine=uq.divine,
                            change_7d_pct=uq.change_7d_pct,
                            scout_exalted=uq.exalted,
                            is_chanceable=True,
                            base_type=uq.base_type,
                            rationale=(
                                f"High-value chanceable unique on {uq.base_type or 'base'} "
                                f"({div_val:.1f} Divine, {qty} active listings)."
                            ),
                        )
                    )
                elif div_val >= 15.0:
                    opportunities.append(
                        MarketOpportunity(
                            id=uq.id,
                            name=uq.name,
                            category=uq.category,
                            kind="high_value_meta",
                            exalted=uq.exalted,
                            divine=uq.divine,
                            change_7d_pct=uq.change_7d_pct,
                            scout_exalted=uq.exalted,
                            is_chanceable=uq.is_chanceable,
                            base_type=uq.base_type,
                            rationale=(
                                f"Liquid meta chase unique ({div_val:.1f} Divine, "
                                f"{qty} active listings)."
                            ),
                        )
                    )

        opportunities.sort(
            key=lambda opp: (
                1 if opp.kind == "chanceable_unique" else 0,
                opp.volume_divine or (opp.divine or 0.0),
                abs(opp.change_7d_pct or opp.spread_pct or 0.0),
            ),
            reverse=True,
        )
        return opportunities[: max(1, limit)]

    def compare_boss_ev(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        encounter: str | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Compare live PoE2 0.5.5 Pinnacle Boss & Trial entry costs against chase unique drops."""
        rates = self.get_reference_rates(league, force_refresh=force_refresh)
        return calculate_boss_ev(
            league,
            divine_exalted=float(rates.divine_exalted or 450.0),
            get_price_fn=lambda name: self.get_price(name, league=league, force_refresh=False),
            encounter=encounter,
        )

    def get_category_market_summary(
        self,
        categories: Sequence[str],
        league: str = DEFAULT_LEAGUE,
        *,
        token_filter: Sequence[str] | None = None,
        entry_tokens: Sequence[str] | None = None,
        min_volume_divine: float = 0.25,
        top_n: int = 5,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Dynamically aggregate live priced items, liquidity, and 7d momentum by category."""
        snap = self._ensure_snapshot(league, force_refresh=force_refresh)
        div_ex = max(1.0, float(snap.rates.divine_exalted or 450.0))
        cat_set = {c.strip().lower() for c in categories if c and c.strip()}
        toks = tuple(t.strip().lower() for t in (token_filter or ()) if t and t.strip())
        ent_toks = tuple(t.strip().lower() for t in (entry_tokens or ()) if t and t.strip())

        matched_all: list[Any] = []
        entry_rows: list[dict[str, Any]] = []
        seen_entry_ids: set[str] = set()

        for entry in snap.entries_by_id.values():
            if entry.quote is None or entry.quote.exalted <= 0:
                continue
            name_low = entry.name.lower()
            if "reliquary key" in name_low or entry.category == "vaultkeys":
                continue

            if ent_toks and any(et in name_low for et in ent_toks):
                if entry.id not in seen_entry_ids:
                    seen_entry_ids.add(entry.id)
                    entry_rows.append(
                        {
                            "id": entry.id,
                            "name": entry.name,
                            "category": entry.category,
                            "exalted": round(entry.quote.exalted, 2),
                            "divine": round(entry.quote.exalted / div_ex, 3),
                            "volume_divine": (
                                round(entry.volume_divine, 2)
                                if entry.volume_divine is not None
                                else None
                            ),
                        }
                    )

            if entry.category not in cat_set:
                continue
            if toks and not any(tok in name_low for tok in toks):
                continue
            matched_all.append(entry)

        # Prefer liquid items (avoid 0-volume / RMT dust outliers); fall back to all priced if
        # a category comes from poe2scout uniques without poe.ninja exchange volume telemetry.
        liquid = [
            e
            for e in matched_all
            if (e.volume_divine is not None and e.volume_divine >= min_volume_divine)
        ]
        pool = liquid if liquid else matched_all

        total_vol = sum(float(e.volume_divine or 0.0) for e in matched_all)
        weighted_chg_num = 0.0
        weighted_chg_den = 0.0
        for e in matched_all:
            if e.change_7d_pct is not None and abs(e.change_7d_pct) <= 300.0:
                w = max(0.1, float(e.volume_divine or 0.1))
                weighted_chg_num += float(e.change_7d_pct) * w
                weighted_chg_den += w
        avg_chg_7d = (
            round(weighted_chg_num / weighted_chg_den, 2) if weighted_chg_den > 0 else None
        )

        # Cap extreme non-exchange unique outliers (e.g. The Last Flame / 1-listing relics)
        # when computing median/p90 payout percentiles by sorting raw divine prices.
        div_vals = sorted(e.quote.exalted / div_ex for e in pool if e.quote)
        median_div = round(div_vals[len(div_vals) // 2], 3) if div_vals else 0.0
        p90_idx = min(len(div_vals) - 1, int(len(div_vals) * 0.90)) if div_vals else 0
        p90_div = round(div_vals[p90_idx], 3) if div_vals else 0.0

        pool.sort(
            key=lambda e: (
                e.quote.exalted if e.quote else 0.0,
                float(e.volume_divine or 0.0),
            ),
            reverse=True,
        )
        top_items = [
            {
                "id": e.id,
                "name": e.name,
                "category": e.category,
                "exalted": round(e.quote.exalted, 2),
                "divine": round(e.quote.exalted / div_ex, 3),
                "volume_divine": (
                    round(e.volume_divine, 2) if e.volume_divine is not None else None
                ),
                "change_7d_pct": e.change_7d_pct,
            }
            for e in pool[: max(1, top_n)]
            if e.quote is not None
        ]
        entry_rows.sort(key=lambda r: (r["volume_divine"] or 0.0, r["exalted"]), reverse=True)

        return {
            "categories": sorted(cat_set),
            "priced_count": len(matched_all),
            "liquid_count": len(liquid),
            "total_volume_divine": round(total_vol, 2),
            "volume_weighted_change_7d_pct": avg_chg_7d,
            "median_liquid_divine": median_div,
            "p90_liquid_divine": p90_div,
            "top_liquid_items": top_items,
            "entry_tickets": entry_rows[:5],
        }

    def _resolve_scout_currency_item_id(self, item_id_or_query: int | str, *, league: str) -> int:
        if isinstance(item_id_or_query, int):
            return item_id_or_query
        text = str(item_id_or_query).strip()
        if text.isdigit():
            return int(text)

        snap = self._ensure_snapshot(league, force_refresh=False)
        api_id: str | None = None
        for cand in _candidate_alias_slugs(text):
            cid = snap.alias_to_id.get(cand) or (cand if cand in snap.entries_by_id else None)
            if cid:
                api_id = cid
                break

        if api_id:
            enc_league = quote(league, safe="")
            try:
                raw_curr = self._cached_get(
                    self._scout_url(
                        f"/poe2/Leagues/{enc_league}/Currencies/{quote(api_id, safe='')}"
                    )
                )
                if isinstance(raw_curr, Mapping) and isinstance(
                    raw_curr.get("CurrencyItemId"), int
                ):
                    return int(raw_curr["CurrencyItemId"])
            except (httpx.HTTPError, OSError):
                pass

        return self._resolve_scout_item_id(item_id_or_query, league=league)

    def _resolve_scout_item_id(self, item_id_or_query: int | str, *, league: str) -> int:
        if isinstance(item_id_or_query, int):
            return item_id_or_query
        text = str(item_id_or_query).strip()
        if text.isdigit():
            return int(text)

        snap = self._ensure_snapshot(league, force_refresh=False)
        for cand in _candidate_alias_slugs(text):
            cid = snap.alias_to_id.get(cand) or (cand if cand in snap.entries_by_id else None)
            if cid and snap.entries_by_id[cid].item_id is not None:
                return int(snap.entries_by_id[cid].item_id)  # type: ignore[arg-type]

        norm = normalize_market_slug(text)
        for entry in snap.entries_by_id.values():
            if entry.item_id is not None and normalize_market_slug(entry.name) == norm:
                return entry.item_id

        raise KeyError(f"Could not resolve poe2scout ItemId for {item_id_or_query!r} in {league!r}")

    def _try_load_remote_snapshot(self, league: str) -> _LeagueSnapshot | None:
        base_cache = self.cache_dir if self.cache_dir is not None else get_http_cache_dir()
        prefer_cn = get_game_realm() == GameRealm.CN
        return fetch_remote_market_snapshot(
            manifest_url=self.remote_snapshot_manifest_url,
            league=league,
            base_cache=base_cache,
            ttl_seconds=self.ttl_seconds,
            http_client=self.http_client,
            now_fn=self._now_fn,
            prefer_cn=prefer_cn,
            load_snapshot_fn=load_snapshot_from_dict,
        )

    def _ensure_snapshot(self, league: str, *, force_refresh: bool = False) -> _LeagueSnapshot:
        league = normalize_league_name(league)
        now = self._now_fn()
        cached = self._snapshots.get(league)
        if (
            not force_refresh
            and cached is not None
            and (now - cached.fetched_at) <= self.ttl_seconds
        ):
            return cached

        if not force_refresh and self.remote_snapshot_manifest_url:
            remote_snap = self._try_load_remote_snapshot(league)
            if remote_snap is not None:
                self._snapshots[league] = remote_snap
                return remote_snap

        scout_refs, scout_items, ninja_payloads, ninja_item_payloads = fetch_live_source_payloads(
            league=league,
            http_client=self.http_client,
            cached_get_fn=self._cached_get,
            scout_url_fn=self._scout_url,
            get_exchange_overview_fn=self.get_exchange_overview,
            get_item_overview_fn=self.get_item_overview,
            ninja_exchange_types=self.ninja_exchange_types,
            ninja_item_types=self.ninja_item_types,
            force_refresh=force_refresh,
        )

        snap = _build_league_snapshot(
            league=league,
            fetched_at=self._now_fn(),
            scout_refs=scout_refs,
            scout_items=scout_items,
            ninja_payloads=ninja_payloads,
            ninja_item_payloads=ninja_item_payloads,
        )
        self._snapshots[league] = snap
        return snap
