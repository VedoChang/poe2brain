# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import math
from collections.abc import Sequence
from enum import StrEnum
from functools import lru_cache
from typing import TypeGuard

from pydantic import Field

from poe2brain.config import BUNDLED_DATA_DIR, DEFAULT_LEAGUE
from poe2brain.models.common import Poe2Model
from poe2brain.trade.economy import (
    EconomyService,
    _LeagueSnapshot,
    _MergedMarketEntry,
    normalize_market_slug,
)
from poe2brain.trade.trade2_client import ExchangeOffer, Trade2Client

DEFAULT_EXCHANGE_TRIANGLE_PAIRS: tuple[tuple[str, str], ...] = (
    ("divine", "exalted"),
    ("divine", "chaos"),
    ("chaos", "exalted"),
)

SPLINTER_OR_SHARD_SLUGS: frozenset[str] = frozenset(
    {
        "simulacrum-splinter",
        "breach-splinter",
        "petition-splinter",
        "runic-splinter",
        "artificers-shard",
        "regal-shard",
        "chance-shard",
        "transmutation-shard",
        "raven-touched-shard",
        "verisium",
    }
)


class ArbitrageMechanism(StrEnum):
    ORDER_BOOK_SPREAD = "order_book_spread"
    TRIANGULAR_CYCLE = "triangular_cycle"
    CROSS_DENOMINATION = "cross_denomination"
    DETERMINISTIC_CONVERSION = "deterministic_conversion"
    FRAGMENT_SET_ASSEMBLY = "fragment_set_assembly"


class ArbitrageTrapWarning(Poe2Model):
    kind: str
    item_or_pair: str
    naive_apparent_spread_pct: float | None = None
    true_executable_spread_pct: float | None = None
    explanation: str


class OrderBookQuote(Poe2Model):
    pair: str
    base_currency: str
    quote_currency: str
    best_bid_quote_per_base: float | None = None
    best_ask_quote_per_base: float | None = None
    bid_stock: int = 0
    ask_stock: int = 0
    bid_account: str | None = None
    ask_account: str | None = None
    crossed_taker_profit_pct: float | None = None
    maker_spread_pct: float | None = None
    alva_vwap_quote_per_base: float | None = None
    flags: list[str] = Field(default_factory=list)


class ArbitrageOpportunity(Poe2Model):
    id: str
    title: str
    mechanism: ArbitrageMechanism
    executable_in_hideout: bool = True
    is_deterministic: bool = True
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    input_cost_exalted: float
    output_value_exalted: float
    gross_profit_exalted: float
    gross_profit_divine: float
    roi_pct: float
    units_traded_per_cycle: int
    gold_per_cycle_est: int
    profit_ex_per_10k_gold: float
    min_leg_volume_divine: float
    min_leg_units_traded: float = 0.0
    primary_denomination: str = "divine"
    steps: list[str] = Field(default_factory=list)
    risk_notes: list[str] = Field(default_factory=list)


class ArbitrageScanReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    divine_exalted: float
    chaos_exalted: float
    chaos_per_divine: float
    scout_divine_exalted: float | None = None
    ninja_divine_exalted: float | None = None
    numeraire_lag_pct: float | None = None
    max_investment_divine: float | None = None
    max_gold_per_cycle: int | None = None
    opportunities: list[ArbitrageOpportunity] = Field(default_factory=list)
    order_books: list[OrderBookQuote] = Field(default_factory=list)
    trap_warnings: list[ArbitrageTrapWarning] = Field(default_factory=list)
    execution_rules: list[str] = Field(default_factory=list)


class CompoundingRung(Poe2Model):
    rung_index: int
    opportunity_id: str
    title: str
    mechanism: ArbitrageMechanism
    is_deterministic: bool
    unit_cost_exalted: float
    unit_profit_exalted: float
    unit_gold_est: int
    cycles_executed: int
    starting_bankroll_exalted: float
    starting_bankroll_divine: float
    ending_bankroll_exalted: float
    ending_bankroll_divine: float
    gold_spent_on_rung: int
    remaining_gold_after_rung: int
    profit_ex_per_10k_gold: float
    primary_denomination: str = "divine"
    steps: list[str] = Field(default_factory=list)
    rationale: str = ""


class CompoundingLadderReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    divine_exalted: float
    chaos_exalted: float
    starting_exalted: float
    starting_divine: float
    gold_budget: int
    target_divine: float
    target_exalted: float
    final_bankroll_exalted: float
    final_bankroll_divine: float
    total_profit_exalted: float
    total_profit_divine: float
    total_gold_spent: int
    remaining_gold: int
    target_reached: bool
    estimated_extra_gold_needed: int = 0
    rungs: list[CompoundingRung] = Field(default_factory=list)
    skipped_high_capital_or_gold_plays: list[str] = Field(default_factory=list)
    strategy_notes: list[str] = Field(default_factory=list)


def _positive_rate(value: float | None) -> TypeGuard[float]:
    return value is not None and math.isfinite(value) and value > 0


def _spread_pct(value: float, reference: float) -> float | None:
    ratio = value / reference
    pct = (ratio - 1.0) * 100.0
    return round(pct, 2) if _positive_rate(ratio) and math.isfinite(pct) else None


def _divine_exalted(snap: _LeagueSnapshot) -> float:
    rate = snap.rates.divine_exalted
    if not _positive_rate(rate):
        raise ValueError("divine_exalted must be finite and positive")
    return rate


def _meets_volume_floor(floor: float, *volumes: float | None) -> bool:
    return all(v is not None and math.isfinite(v) and v >= floor for v in volumes)


@lru_cache(maxsize=1)
def _load_alva_gold_fees() -> dict[str, int]:
    """Load exact per-unit PoE2 Currency Exchange Gold fees keyed by normalized slug."""
    path = BUNDLED_DATA_DIR / "alva_gold_fees.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    fees = raw.get("fees_by_slug") if isinstance(raw, dict) else None
    if not isinstance(fees, dict):
        return {}
    return {normalize_market_slug(str(k)): int(v) for k, v in fees.items() if int(v) > 0}


def estimate_alva_gold_per_unit(slug: str, unit_exalted: float = 1.0) -> int:
    """Return Alva's Currency Exchange Gold fee per RECEIVED unit in PoE2 0.5.5.

    In PoE2, Alva charges Gold strictly on the item you RECEIVE (left-side / bought item),
    multiplied by the received quantity (`received_qty * gold_per_unit(received_slug)`).
    Uses exact per-currency game fees from `data/alva_gold_fees.json` (e.g. Exalted=120,
    Chaos=160, Vaal Cultivation Orb=250, Divine=800, Annul/Fracturing=1000, Lock=6000,
    Mirror=25000, Splinters=3), falling back to calibrated brackets only for unlisted slugs.
    """
    norm = normalize_market_slug(slug)
    fees = _load_alva_gold_fees()
    exact = fees.get(norm)
    if exact is not None:
        return exact
    if norm in SPLINTER_OR_SHARD_SLUGS or norm.endswith("-splinter") or norm.endswith("-shard"):
        return 3
    if unit_exalted >= 25_000.0:
        return 2500
    if unit_exalted >= 1_000.0:
        return 1000
    if unit_exalted >= 150.0:
        return 500
    if unit_exalted >= 15.0:
        return 250
    return 120


def estimate_leg_gold(
    received_slug: str,
    received_quantity: float,
    received_unit_exalted: float = 1.0,
) -> int:
    """Compute Alva Gold fee for a swap leg based strictly on the RECEIVED item and quantity."""
    if received_quantity <= 0:
        return 0
    return max(
        1,
        int(
            math.ceil(
                received_quantity
                * estimate_alva_gold_per_unit(received_slug, received_unit_exalted)
            )
        ),
    )


def compute_profit_per_10k_gold(profit_exalted: float, gold_cost: int) -> float:
    if gold_cost <= 0:
        return 0.0
    return round((profit_exalted / gold_cost) * 10_000.0, 2)


def unit_exalted(currency: str, snap: _LeagueSnapshot) -> float | None:
    norm = currency.strip().lower()
    if norm in ("exalted", "ex", "exalt", "exalted-orb"):
        return 1.0
    if norm in ("divine", "div", "divine-orb"):
        return snap.rates.divine_exalted
    if norm in ("chaos", "c", "chaos-orb"):
        return snap.rates.chaos_exalted
    cid = snap.alias_to_id.get(normalize_market_slug(norm)) or norm
    entry = snap.entries_by_id.get(cid)
    if entry and entry.quote:
        return entry.quote.exalted
    return snap.rates.rates_in_exalted.get(norm)


def _select_clean_offer(
    offers: Sequence[ExchangeOffer],
    *,
    side: str,
    alva_quote_per_base: float | None,
    min_stock: int,
) -> tuple[ExchangeOffer | None, list[str]]:
    """Filter `/api/trade2/exchange` offers to online, stocked listings while stripping
    obvious misclick tags (e.g. `15 divine -> 1 exalted` when Alva is `448 exalted / divine`).
    """
    flags: list[str] = []
    seen_accounts: set[str] = set()
    valid: list[ExchangeOffer] = []

    for off in offers:
        if (
            not off.online
            or off.stock < min_stock
            or not _positive_rate(off.have_amount)
            or not _positive_rate(off.want_amount)
        ):
            continue
        acct_key = off.account_name.strip().lower()
        if acct_key in seen_accounts:
            continue

        directed_rate = off.want_amount / off.have_amount
        quote_per_base = directed_rate if side == "sell_base" else off.have_amount / off.want_amount
        if not _positive_rate(directed_rate) or not _positive_rate(quote_per_base):
            continue

        if alva_quote_per_base and not (
            0.08 * alva_quote_per_base <= quote_per_base <= 8.0 * alva_quote_per_base
        ):
            flags.append("misclick_outlier_filtered")
            continue

        seen_accounts.add(acct_key)
        valid.append(off)

    if not valid:
        return None, flags

    if side == "sell_base":
        valid.sort(key=lambda o: o.want_amount / o.have_amount, reverse=True)
    else:
        valid.sort(key=lambda o: o.have_amount / o.want_amount)
    return valid[0], flags


def scan_live_order_books_and_triangles(
    economy: EconomyService,
    trade2: Trade2Client,
    league: str = DEFAULT_LEAGUE,
    *,
    pairs: Sequence[tuple[str, str]] = DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
    min_stock: int = 2,
    min_volume_divine: float = 0.0,
    snap: _LeagueSnapshot | None = None,
) -> tuple[list[OrderBookQuote], list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
    """Inspect online `/api/trade2/exchange` books, crossed spreads, Stash-to-Alva
    discounts, and 3-leg triangular currency cycles.
    """
    resolved_snap = snap or economy._ensure_snapshot(league)
    div_ex = _divine_exalted(resolved_snap)

    quotes: list[OrderBookQuote] = []
    opportunities: list[ArbitrageOpportunity] = []
    traps: list[ArbitrageTrapWarning] = []

    # Directed rate map: (from_curr, to_curr) -> (to_received_per_1_from_spent, stock, account)
    directed_rates: dict[tuple[str, str], tuple[float, int, str]] = {}

    currency_unit_exalted: dict[str, float] = {}
    for currency in {currency for pair in pairs for currency in pair}:
        unit = unit_exalted(currency, resolved_snap)
        if _positive_rate(unit):
            currency_unit_exalted[currency] = unit

    for base_c, quote_c in pairs:
        base_unit_ex = currency_unit_exalted.get(base_c)
        quote_unit_ex = currency_unit_exalted.get(quote_c)
        alva_ref = base_unit_ex / quote_unit_ex if base_unit_ex and quote_unit_ex else None
        if not _positive_rate(alva_ref):
            alva_ref = None

        # Sell 1 `base_c` for `quote_c` (`have=base_c, want=quote_c`) -> Bid for base_c
        sell_resp = trade2.exchange(
            have=base_c,
            want=quote_c,
            league=league,
            status_option="online",
        )
        # Buy 1 `base_c` paying `quote_c` (`have=quote_c, want=base_c`) -> Ask for base_c
        buy_resp = trade2.exchange(
            have=quote_c,
            want=base_c,
            league=league,
            status_option="online",
        )

        flags = [
            f"unpriced_currency:{c}" for c in (base_c, quote_c) if c not in currency_unit_exalted
        ]
        bid_offer, bid_flags = _select_clean_offer(
            sell_resp.offers,
            side="sell_base",
            alva_quote_per_base=alva_ref,
            min_stock=min_stock,
        )
        ask_offer, ask_flags = _select_clean_offer(
            buy_resp.offers,
            side="buy_base",
            alva_quote_per_base=alva_ref,
            min_stock=min_stock,
        )
        for fl in (*bid_flags, *ask_flags):
            if fl not in flags:
                flags.append(fl)

        best_bid: float | None = None
        bid_stock = 0
        bid_acct: str | None = None
        if bid_offer is not None:
            best_bid = bid_offer.want_amount / bid_offer.have_amount
            bid_stock = bid_offer.stock
            bid_acct = bid_offer.account_name
            directed_rates[(base_c, quote_c)] = (best_bid, bid_stock, bid_acct)

        best_ask: float | None = None
        ask_stock = 0
        ask_acct: str | None = None
        if ask_offer is not None:
            best_ask = ask_offer.have_amount / ask_offer.want_amount
            ask_stock = ask_offer.stock
            ask_acct = ask_offer.account_name
            directed_rates[(quote_c, base_c)] = (
                ask_offer.want_amount / ask_offer.have_amount,
                ask_stock,
                ask_acct,
            )

        if not sell_resp.offers or not buy_resp.offers:
            flags.append("one_or_both_sides_empty_on_public_stash_exchange")

        if bid_acct and ask_acct and bid_acct.lower() == ask_acct.lower():
            flags.append("same_account_two_sided_maker")

        crossed_pct: float | None = None
        maker_pct: float | None = None
        if best_bid is not None and best_ask is not None:
            crossed_pct = _spread_pct(best_bid, best_ask)
            maker_pct = _spread_pct(best_ask, best_bid)

            if alva_ref and best_bid < 0.5 * alva_ref:
                flags.append("shark_bid_trap")
                traps.append(
                    ArbitrageTrapWarning(
                        kind="shark_or_misclick_book",
                        item_or_pair=f"{base_c}/{quote_c}",
                        naive_apparent_spread_pct=maker_pct,
                        true_executable_spread_pct=crossed_pct,
                        explanation=(
                            f"Public /api/trade2/exchange best bid for {base_c}->{quote_c} is "
                            f"only {best_bid:g} {quote_c} (account {bid_acct!r}) vs Alva "
                            f"Currency Exchange VWAP {alva_ref:.2f} {quote_c} — never sell "
                            f"into public stash shark bids; route through Alva."
                        ),
                    )
                )

            # Executable crossed order book (`best_bid > best_ask`)
            if crossed_pct is not None and crossed_pct > 1.5 and alva_ref:
                assert base_unit_ex is not None and quote_unit_ex is not None
                cost_ex = best_ask * quote_unit_ex
                out_ex = best_bid * quote_unit_ex
                prof_ex = out_ex - cost_ex
                gold_est = estimate_leg_gold(base_c, 1.0, base_unit_ex) + estimate_leg_gold(
                    quote_c, best_bid, quote_unit_ex
                )
                units = int(math.ceil(best_ask)) + 1
                min_liq_div = min(bid_stock * quote_unit_ex, ask_stock * base_unit_ex) / div_ex
                if (
                    _positive_rate(cost_ex)
                    and _positive_rate(prof_ex)
                    and (
                        min_volume_divine <= 0
                        or _meets_volume_floor(min_volume_divine, min_liq_div)
                    )
                ):
                    opportunities.append(
                        ArbitrageOpportunity(
                            id=f"book_cross:{base_c}_{quote_c}",
                            title=(
                                f"Crossed Live Exchange Book: {quote_c} -> {base_c} -> {quote_c}"
                            ),
                            mechanism=ArbitrageMechanism.ORDER_BOOK_SPREAD,
                            executable_in_hideout=True,
                            is_deterministic=True,
                            inputs=[f"{best_ask:g}x {quote_c}"],
                            outputs=[f"{best_bid:g}x {quote_c}"],
                            input_cost_exalted=round(cost_ex, 2),
                            output_value_exalted=round(out_ex, 2),
                            gross_profit_exalted=round(prof_ex, 2),
                            gross_profit_divine=round(prof_ex / div_ex, 4),
                            roi_pct=crossed_pct,
                            units_traded_per_cycle=units,
                            gold_per_cycle_est=gold_est,
                            profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                            min_leg_volume_divine=round(min_liq_div, 2),
                            primary_denomination=base_c,
                            steps=[
                                (
                                    f"Buy 1 {base_c} for {best_ask:g} {quote_c} from "
                                    f"{ask_acct} (stock {ask_stock})."
                                ),
                                (
                                    f"Sell 1 {base_c} for {best_bid:g} {quote_c} to "
                                    f"{bid_acct} (stock {bid_stock})."
                                ),
                            ],
                            risk_notes=[
                                "Public stash exchange whispers require online counterparty "
                                "response; verify stock before whispering."
                            ],
                        )
                    )

        # Check Stash-to-Alva discount (`best_ask < alva_ref * 0.94`)
        if alva_ref and best_ask is not None and best_ask < alva_ref * 0.94:
            assert base_unit_ex is not None and quote_unit_ex is not None
            cost_ex = best_ask * quote_unit_ex
            out_ex = base_unit_ex
            prof_ex = out_ex - cost_ex
            gold_est = estimate_leg_gold(quote_c, alva_ref, quote_unit_ex)
            min_liq_div = (ask_stock * base_unit_ex) / div_ex
            if (
                _positive_rate(cost_ex)
                and prof_ex > 1.0
                and (min_volume_divine <= 0 or _meets_volume_floor(min_volume_divine, min_liq_div))
            ):
                opportunities.append(
                    ArbitrageOpportunity(
                        id=f"stash_to_alva:{base_c}_{quote_c}",
                        title=(
                            f"Stash-to-Alva Discount: Buy {base_c} in {quote_c} -> Sell on Alva"
                        ),
                        mechanism=ArbitrageMechanism.ORDER_BOOK_SPREAD,
                        executable_in_hideout=True,
                        is_deterministic=True,
                        inputs=[f"{best_ask:g}x {quote_c}"],
                        outputs=[f"{alva_ref:.2f}x {quote_c} (via Alva)"],
                        input_cost_exalted=round(cost_ex, 2),
                        output_value_exalted=round(out_ex, 2),
                        gross_profit_exalted=round(prof_ex, 2),
                        gross_profit_divine=round(prof_ex / div_ex, 4),
                        roi_pct=round(((out_ex / cost_ex) - 1.0) * 100.0, 2),
                        units_traded_per_cycle=int(math.ceil(best_ask)) + 1,
                        gold_per_cycle_est=gold_est,
                        profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                        min_leg_volume_divine=round(min_liq_div, 2),
                        primary_denomination=quote_c,
                        steps=[
                            (
                                f"Buy 1 {base_c} for {best_ask:g} {quote_c} on trade2/exchange "
                                f"({ask_acct}, stock {ask_stock})."
                            ),
                            (
                                f"Flip 1 {base_c} on Alva's Currency Exchange at "
                                f"~{alva_ref:.2f} {quote_c}."
                            ),
                        ],
                        risk_notes=[
                            "Confirm seller replies on public trade2/exchange before scaling."
                        ],
                    )
                )

        quotes.append(
            OrderBookQuote(
                pair=f"{base_c}/{quote_c}",
                base_currency=base_c,
                quote_currency=quote_c,
                best_bid_quote_per_base=best_bid,
                best_ask_quote_per_base=best_ask,
                bid_stock=bid_stock,
                ask_stock=ask_stock,
                bid_account=bid_acct,
                ask_account=ask_acct,
                crossed_taker_profit_pct=crossed_pct,
                maker_spread_pct=maker_pct,
                alva_vwap_quote_per_base=round(alva_ref, 4) if alva_ref else None,
                flags=flags,
            )
        )

    # Evaluate 3-leg Triangular Cycles anchored on the highest-denomination currency (`1x div`)
    currencies = sorted(
        currency_unit_exalted,
        key=currency_unit_exalted.__getitem__,
        reverse=True,
    )
    if len(currencies) >= 3:
        c0, c1, c2 = currencies[0], currencies[1], currencies[2]
        for cycle in ((c0, c1, c2), (c0, c2, c1)):
            a, b, c = cycle
            leg1 = directed_rates.get((a, b))
            leg2 = directed_rates.get((b, c))
            leg3 = directed_rates.get((c, a))
            if not (leg1 and leg2 and leg3):
                continue
            mult = leg1[0] * leg2[0] * leg3[0]
            roi_pct = _spread_pct(mult, 1.0)
            if roi_pct is None:
                continue
            a_unit_ex = currency_unit_exalted[a]
            b_unit_ex = currency_unit_exalted[b]
            c_unit_ex = currency_unit_exalted[c]
            amt_b = leg1[0]
            amt_c = amt_b * leg2[0]
            amt_a_out = amt_c * leg3[0]
            gold_est = (
                estimate_leg_gold(b, amt_b, b_unit_ex)
                + estimate_leg_gold(c, amt_c, c_unit_ex)
                + estimate_leg_gold(a, amt_a_out, a_unit_ex)
            )
            units = 1 + int(math.ceil(amt_b)) + int(math.ceil(amt_c))
            prof_ex = (amt_a_out - 1.0) * a_unit_ex
            if roi_pct > 1.5 and prof_ex > 0:
                min_liq_div = min(
                    (leg1[1] * b_unit_ex) / div_ex,
                    (leg2[1] * c_unit_ex) / div_ex,
                    (leg3[1] * a_unit_ex) / div_ex,
                )
                if min_volume_divine > 0 and not _meets_volume_floor(
                    min_volume_divine, min_liq_div
                ):
                    continue
                opportunities.append(
                    ArbitrageOpportunity(
                        id=f"triangle:{a}_{b}_{c}",
                        title=f"Triangular Exchange Cycle: {a} -> {b} -> {c} -> {a}",
                        mechanism=ArbitrageMechanism.TRIANGULAR_CYCLE,
                        executable_in_hideout=True,
                        is_deterministic=True,
                        inputs=[f"1x {a}"],
                        outputs=[f"{amt_a_out:.4f}x {a}"],
                        input_cost_exalted=round(a_unit_ex, 2),
                        output_value_exalted=round(amt_a_out * a_unit_ex, 2),
                        gross_profit_exalted=round(prof_ex, 2),
                        gross_profit_divine=round(prof_ex / div_ex, 4),
                        roi_pct=roi_pct,
                        units_traded_per_cycle=units,
                        gold_per_cycle_est=gold_est,
                        profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                        min_leg_volume_divine=round(min_liq_div, 2),
                        primary_denomination=a,
                        steps=[
                            f"Leg 1: Trade 1 {a} -> {amt_b:.3f} {b} ({leg1[2]}).",
                            f"Leg 2: Trade {amt_b:.3f} {b} -> {amt_c:.3f} {c} ({leg2[2]}).",
                            f"Leg 3: Trade {amt_c:.3f} {c} -> {amt_a_out:.4f} {a} ({leg3[2]}).",
                        ],
                        risk_notes=[
                            f"Cycle moves {units} currency units "
                            f"(~{gold_est:,} Gold if routed on Alva)."
                        ],
                    )
                )

    return quotes, opportunities, traps


def scan_alva_spread_making(
    economy: EconomyService,
    league: str = DEFAULT_LEAGUE,
    *,
    min_volume_divine: float = 150.0,
    assumed_maker_capture_pct: float = 6.0,
    include_low_capital: bool = False,
    snap: _LeagueSnapshot | None = None,
) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
    """Evaluate Gold-efficient asynchronous limit-order market-making on Alva's Currency
    Exchange, contrasting high-denomination items (`Divine`/`Chaos` pairs) against the
    high-Gold-burn `Divine <-> Exalted` trap.
    """
    resolved_snap = snap or economy._ensure_snapshot(league)
    div_ex = _divine_exalted(resolved_snap)
    chaos_per_div = resolved_snap.rates.chaos_per_divine

    opportunities: list[ArbitrageOpportunity] = []
    traps: list[ArbitrageTrapWarning] = []

    # Explicitly quantify the Exalted Gold-burn trap on 1 Divine <-> N Exalted
    ex_roundtrip_gold = estimate_leg_gold("exalted", div_ex, 1.0) + estimate_leg_gold(
        "divine", 1.0, div_ex
    )
    ex_spread_profit = div_ex * 0.02  # typical tight ~2% spread on Div/Ex
    ex_per_10k = compute_profit_per_10k_gold(ex_spread_profit, ex_roundtrip_gold)
    traps.append(
        ArbitrageTrapWarning(
            kind="gold_burn_trap",
            item_or_pair="divine/exalted",
            naive_apparent_spread_pct=2.0,
            true_executable_spread_pct=round((ex_spread_profit / div_ex) * 100.0, 2),
            explanation=(
                f"Flipping 1 Divine <-> {div_ex:.0f} Exalted moves ~{int(round(div_ex)) + 1} "
                f"currency units and burns ~{ex_roundtrip_gold:,} Gold per round-trip "
                f"(only ~{ex_per_10k:.1f} Ex per 10k Gold at a 2% spread). Flip Divine <-> "
                f"Chaos ({chaos_per_div:.1f} units) or 5–30 Div Ritual Omens / Abyssal Bones "
                f"/ Refined Catalysts instead."
            ),
        )
    )

    # High-liquidity single-unit items priced between 3 Div and 60 Div traded in Divine/Chaos
    candidates: list[_MergedMarketEntry] = []
    micro_candidates: list[_MergedMarketEntry] = []
    for entry in resolved_snap.entries_by_id.values():
        if (
            entry.quote is None
            or not _meets_volume_floor(min_volume_divine, entry.volume_divine)
            or entry.max_volume_currency not in ("divine", "chaos", "exalted")
            or entry.id in ("divine", "chaos", "exalted")
        ):
            continue
        val_div = entry.quote.divine or (entry.quote.exalted / div_ex)
        if 3.0 <= val_div <= 60.0 and entry.max_volume_currency in ("divine", "chaos"):
            candidates.append(entry)
        elif include_low_capital and 0.12 <= val_div < 3.0:
            micro_candidates.append(entry)

    candidates.sort(key=lambda e: e.volume_divine or 0.0, reverse=True)
    micro_candidates.sort(key=lambda e: e.volume_divine or 0.0, reverse=True)
    selected_entries = [*candidates[:4], *micro_candidates[:4]]
    for entry in selected_entries:
        assert entry.quote is not None
        val_ex = entry.quote.exalted
        val_div = entry.quote.divine or (val_ex / div_ex)
        raw_mvc = entry.max_volume_currency or "divine"
        denom = (
            "chaos"
            if (val_div < 1.0 and raw_mvc in ("divine", "exalted"))
            else (raw_mvc if raw_mvc in ("divine", "chaos") else "chaos")
        )
        denom_unit_ex = div_ex if denom == "divine" else resolved_snap.rates.chaos_exalted
        if not _positive_rate(denom_unit_ex):
            continue
        denom_qty = val_ex / denom_unit_ex
        if not _positive_rate(denom_qty):
            continue
        # Posting fractional integer ratio bid (e.g. -3%) and ask (+3%) on Alva limit book
        buy_ex = val_ex * (1.0 - assumed_maker_capture_pct / 200.0)
        sell_ex = val_ex * (1.0 + assumed_maker_capture_pct / 200.0)
        prof_ex = sell_ex - buy_ex
        sell_qty = sell_ex / denom_unit_ex
        gold_est = estimate_leg_gold(entry.id, 1.0, val_ex) + estimate_leg_gold(
            denom, sell_qty, denom_unit_ex
        )
        units = int(math.ceil(denom_qty)) + 1
        opportunities.append(
            ArbitrageOpportunity(
                id=f"alva_mm:{entry.id}",
                title=f"Alva Limit-Order Spread Capture: {entry.name} <-> {denom.title()}",
                mechanism=ArbitrageMechanism.ORDER_BOOK_SPREAD,
                executable_in_hideout=True,
                is_deterministic=True,
                inputs=[f"~{buy_ex / denom_unit_ex:.2f}x {denom} (limit bid)"],
                outputs=[f"~{sell_ex / denom_unit_ex:.2f}x {denom} (limit ask)"],
                input_cost_exalted=round(buy_ex, 2),
                output_value_exalted=round(sell_ex, 2),
                gross_profit_exalted=round(prof_ex, 2),
                gross_profit_divine=round(prof_ex / div_ex, 4),
                roi_pct=round((prof_ex / buy_ex) * 100.0, 2),
                units_traded_per_cycle=units,
                gold_per_cycle_est=gold_est,
                profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                min_leg_volume_divine=round(entry.volume_divine or 0.0, 2),
                primary_denomination=denom,
                steps=[
                    (
                        f"Open Alva Currency Exchange: post limit BUY for 1x {entry.name} at "
                        f"~{buy_ex / denom_unit_ex:.2f} {denom} (below {val_div:.2f} Div mid)."
                    ),
                    (
                        f"Once filled asynchronously, post limit SELL for 1x {entry.name} at "
                        f"~{sell_ex / denom_unit_ex:.2f} {denom} (capturing "
                        f"~{assumed_maker_capture_pct:.1f}% integer-ratio maker spread)."
                    ),
                ],
                risk_notes=[
                    f"7d trend is {entry.change_7d_pct or 0.0:+.1f}%; size inventory <= 2–3 "
                    f"units on cooling items so mid-price drift does not eat maker spread."
                ],
            )
        )

    return opportunities, traps


def build_compounding_ladder(
    opportunities: Sequence[ArbitrageOpportunity],
    *,
    starting_exalted: float,
    gold_budget: int,
    target_divine: float,
    divine_exalted: float,
    chaos_exalted: float,
    league: str = DEFAULT_LEAGUE,
    deterministic_only: bool = False,
    max_rungs: int = 10,
) -> CompoundingLadderReport:
    """Chain executable hideout arbitrage & conversion rungs from a small starting bankroll
    (e.g. `250 Ex` = `~0.55 Div` + `80,000 Gold`) up to `target_divine` (e.g. `50+ Div`)
    while strictly respecting both per-step capital affordability AND Alva Gold tax limits.
    """
    if starting_exalted <= 0:
        raise ValueError("starting_exalted must be > 0")
    if gold_budget < 0:
        raise ValueError("gold_budget must be >= 0")
    if target_divine <= 0:
        raise ValueError("target_divine must be > 0")
    if not _positive_rate(divine_exalted):
        raise ValueError("divine_exalted must be finite and positive")

    div_ex = divine_exalted
    chaos_ex = chaos_exalted
    target_ex = target_divine * div_ex

    by_id: dict[str, ArbitrageOpportunity] = {}
    for opp in opportunities:
        if not opp.executable_in_hideout or opp.gross_profit_exalted <= 0:
            continue
        if deterministic_only and not opp.is_deterministic:
            continue
        by_id[opp.id] = opp

    all_opps = sorted(by_id.values(), key=lambda o: o.input_cost_exalted)

    # Document why high-ticket flips & Exalted-stack churn are blocked at t=0
    skipped: list[str] = []
    ex_roundtrip_gold = estimate_leg_gold("exalted", div_ex, 1.0) + estimate_leg_gold(
        "divine", 1.0, div_ex
    )
    skipped.append(
        f"Blocked 1 Divine <-> {div_ex:.0f} Exalted churn (~{ex_roundtrip_gold:,} Gold/cycle "
        f"burns {ex_roundtrip_gold / max(1, gold_budget) * 100:.0f}% of total Gold budget per "
        f"round-trip)."
    )
    for un_opp in sorted(
        [o for o in all_opps if o.input_cost_exalted > starting_exalted * 2.0],
        key=lambda o: o.input_cost_exalted,
        reverse=True,
    )[:3]:
        skipped.append(
            f"Deferred {un_opp.title} at t=0: requires {un_opp.input_cost_exalted:.0f} Ex "
            f"({un_opp.input_cost_exalted / div_ex:.2f} Div) > "
            f"starting {starting_exalted:.0f} Ex."
        )

    def _max_sustainable_cycles(opp: ArbitrageOpportunity) -> int:
        vol_ex = max(opp.min_leg_volume_divine * div_ex, opp.input_cost_exalted * 4.0)
        return max(3, min(40, int(math.ceil((vol_ex * 0.45) / max(1.0, opp.input_cost_exalted)))))

    def _min_bankroll_multiple(opp: ArbitrageOpportunity) -> float:
        if opp.is_deterministic:
            return 1.0
        # Weighted 3-to-1 Catalyst reforging outputs a tradeable Catalyst (~30% max loss)
        return 1.35

    def _opp_utility(
        opp: ArbitrageOpportunity, bankroll_ex: float, rem_gold_now: int, rem_need_ex: float
    ) -> float:
        if bankroll_ex + 1e-6 < _min_bankroll_multiple(opp) * opp.input_cost_exalted:
            return -1.0
        req_ex_per_10k = max(25.0, (rem_need_ex / max(1, rem_gold_now)) * 10_000.0)
        liq_weight = min(1.0, math.log10(max(1.4, opp.min_leg_volume_divine + 1.0)) / 1.3)
        det_mult = 1.15 if opp.is_deterministic else 0.90
        # Penalize Gold-inefficient churn when Gold is the binding constraint to target
        gold_eff_ratio = opp.profit_ex_per_10k_gold / req_ex_per_10k
        gold_factor = min(2.5, gold_eff_ratio**1.35)
        return (
            (opp.gross_profit_exalted * 0.55 + opp.profit_ex_per_10k_gold * 0.45)
            * max(0.30, liq_weight)
            * det_mult
            * max(0.01, gold_factor)
        )

    cur_ex = float(starting_exalted)
    rem_gold = int(gold_budget)
    exhausted_ids: set[str] = set()
    rungs: list[CompoundingRung] = []

    while cur_ex + 1e-6 < target_ex and rem_gold > 0 and len(rungs) < max_rungs:
        need_ex = target_ex - cur_ex
        req_eff = (need_ex / max(1, rem_gold)) * 10_000.0
        affordable = [
            o
            for o in all_opps
            if o.id not in exhausted_ids
            and o.input_cost_exalted <= cur_ex + 1e-6
            and o.gold_per_cycle_est <= rem_gold
            and _opp_utility(o, cur_ex, rem_gold, need_ex) > 0
        ]
        # Do not force rotation into a Gold-burning filler if all unexhausted options are <35%
        # of required Gold efficiency while a previously used high-efficiency play is available.
        if not affordable or max(o.profit_ex_per_10k_gold for o in affordable) < 0.35 * req_eff:
            all_affordable = [
                o
                for o in all_opps
                if o.input_cost_exalted <= cur_ex + 1e-6
                and o.gold_per_cycle_est <= rem_gold
                and _opp_utility(o, cur_ex, rem_gold, need_ex) > 0
            ]
            if all_affordable and (
                not affordable
                or max(o.profit_ex_per_10k_gold for o in all_affordable)
                > 2.0 * max(o.profit_ex_per_10k_gold for o in affordable)
            ):
                affordable = all_affordable
        if not affordable:
            break

        chosen = max(affordable, key=lambda o: _opp_utility(o, cur_ex, rem_gold, need_ex))
        chosen_util = _opp_utility(chosen, cur_ex, rem_gold, need_ex)

        # Find the lowest capital threshold above `cur_ex` that unlocks a strictly stronger play
        higher_unlocks = [
            o.input_cost_exalted * _min_bankroll_multiple(o)
            for o in all_opps
            if o.input_cost_exalted * _min_bankroll_multiple(o) > cur_ex + 1e-6
            and o.input_cost_exalted <= target_ex
            and o.gold_per_cycle_est <= rem_gold
            and _opp_utility(
                o,
                max(cur_ex * 2.0, o.input_cost_exalted * _min_bankroll_multiple(o) * 1.1),
                rem_gold,
                need_ex,
            )
            > chosen_util * 1.20
        ]
        rung_goal_ex = min([target_ex, *higher_unlocks]) if higher_unlocks else target_ex

        cycles_to_goal = max(
            1, int(math.ceil((rung_goal_ex - cur_ex) / chosen.gross_profit_exalted))
        )
        # Reserve Gold for higher-efficiency upper rungs when stepping across bridge tiers
        gold_cap_for_rung = (
            max(chosen.gold_per_cycle_est, int(rem_gold * 0.40)) if higher_unlocks else rem_gold
        )
        max_gold_cycles = max(1, gold_cap_for_rung // max(1, chosen.gold_per_cycle_est))
        liq_cap = _max_sustainable_cycles(chosen)
        cycles = max(1, min(cycles_to_goal, max_gold_cycles, liq_cap))

        start_ex = cur_ex
        gold_used = cycles * chosen.gold_per_cycle_est
        profit_gained = cycles * chosen.gross_profit_exalted
        cur_ex = start_ex + profit_gained
        rem_gold -= gold_used
        exhausted_ids.add(chosen.id)

        unlocked_note = (
            f"reaches {target_divine:.1f} Div goal!"
            if cur_ex >= target_ex
            else f"unlocks next capital tier (~{cur_ex / div_ex:.2f} Div bankroll)."
        )
        rungs.append(
            CompoundingRung(
                rung_index=len(rungs) + 1,
                opportunity_id=chosen.id,
                title=chosen.title,
                mechanism=chosen.mechanism,
                is_deterministic=chosen.is_deterministic,
                unit_cost_exalted=chosen.input_cost_exalted,
                unit_profit_exalted=chosen.gross_profit_exalted,
                unit_gold_est=chosen.gold_per_cycle_est,
                cycles_executed=cycles,
                starting_bankroll_exalted=round(start_ex, 2),
                starting_bankroll_divine=round(start_ex / div_ex, 4),
                ending_bankroll_exalted=round(cur_ex, 2),
                ending_bankroll_divine=round(cur_ex / div_ex, 4),
                gold_spent_on_rung=gold_used,
                remaining_gold_after_rung=rem_gold,
                profit_ex_per_10k_gold=chosen.profit_ex_per_10k_gold,
                primary_denomination=chosen.primary_denomination,
                steps=list(chosen.steps),
                rationale=(
                    f"Affordable at {start_ex:.1f} Ex ({start_ex / div_ex:.2f} Div) with "
                    f"{chosen.profit_ex_per_10k_gold:.1f} Ex / 10k Gold efficiency; "
                    f"{cycles}x cycles (+{profit_gained:.1f} Ex, -{gold_used:,} Gold) "
                    f"{unlocked_note}"
                ),
            )
        )

    reached = cur_ex + 1e-6 >= target_ex
    extra_gold = 0
    if not reached and all_opps:
        best_gold_eff = (
            max(o.profit_ex_per_10k_gold for o in all_opps if o.input_cost_exalted <= cur_ex)
            if any(o.input_cost_exalted <= cur_ex for o in all_opps)
            else 500.0
        )
        shortfall_ex = max(0.0, target_ex - cur_ex)
        extra_gold = max(
            0, int(math.ceil((shortfall_ex / max(1.0, best_gold_eff)) * 10_000.0)) - rem_gold
        )

    notes = [
        (
            f"Compounded {starting_exalted:.0f} Ex ({starting_exalted / div_ex:.2f} Div) -> "
            f"{cur_ex:.0f} Ex ({cur_ex / div_ex:.2f} Div) across {len(rungs)} hideout rung(s), "
            f"spending {gold_budget - rem_gold:,} / {gold_budget:,} Gold "
            f"({rem_gold:,} Gold remaining)."
        ),
        (
            f"Switch quote denomination from Exalted -> Chaos ({chaos_ex:.1f} Ex) -> Divine "
            f"({div_ex:.1f} Ex) as bankroll crosses 1 Div and 6 Div to keep Gold tax under "
            "~6k–13k Gold per cycle."
        ),
    ]
    if extra_gold > 0:
        notes.append(
            f"Gold budget exhausted before {target_divine:.1f} Div: farm ~{extra_gold:,} "
            "additional Gold (~1–2 juiced T15 Waystones) to finish the final rung."
        )

    return CompoundingLadderReport(
        league=league,
        divine_exalted=round(div_ex, 4),
        chaos_exalted=round(chaos_ex, 4),
        starting_exalted=round(starting_exalted, 2),
        starting_divine=round(starting_exalted / div_ex, 4),
        gold_budget=gold_budget,
        target_divine=round(target_divine, 4),
        target_exalted=round(target_ex, 2),
        final_bankroll_exalted=round(cur_ex, 2),
        final_bankroll_divine=round(cur_ex / div_ex, 4),
        total_profit_exalted=round(cur_ex - starting_exalted, 2),
        total_profit_divine=round((cur_ex - starting_exalted) / div_ex, 4),
        total_gold_spent=gold_budget - rem_gold,
        remaining_gold=rem_gold,
        target_reached=reached,
        estimated_extra_gold_needed=extra_gold,
        rungs=rungs,
        skipped_high_capital_or_gold_plays=skipped,
        strategy_notes=notes,
    )
