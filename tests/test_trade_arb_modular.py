# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import ast
import inspect
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from poe2brain.models.trade import CurrencyQuote
from poe2brain.trade import arbitrage, arbitrage_orderbook, arbitrage_recipes
from poe2brain.trade.arbitrage import (
    DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
    EMPIRICAL_CATALYST_REFORGE_WEIGHTS,
    SPLINTER_OR_SHARD_SLUGS,
    TIERED_RUNE_BASES,
    ArbitrageMechanism,
    ArbitrageOpportunity,
    ArbitrageScanner,
    ArbitrageScanReport,
    ArbitrageTrapWarning,
    CompoundingLadderReport,
    CompoundingRung,
    OrderBookQuote,
    _deduplicate_traps,
    _divine_exalted,
    _meets_volume_floor,
    _positive_rate,
    _select_clean_offer,
    _spread_pct,
    compute_profit_per_10k_gold,
    estimate_alva_gold_per_unit,
    estimate_leg_gold,
)
from poe2brain.trade.economy import (
    EconomyService,
    ReferenceRates,
    _LeagueSnapshot,
    _MergedMarketEntry,
)
from poe2brain.trade.trade2_client import ExchangeOffer, Trade2Client


@pytest.mark.parametrize(
    "module_name",
    [
        "poe2brain.trade.arbitrage",
        "poe2brain.trade.arbitrage_recipes",
        "poe2brain.trade.arbitrage_orderbook",
        "poe2brain.trade",
    ],
)
def test_cold_imports_succeed_in_fresh_process(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Failed importing {module_name}: {proc.stderr}"


def test_submodules_do_not_import_arbitrage_orchestrator() -> None:
    for mod in (arbitrage_orderbook, arbitrage_recipes):
        source = Path(inspect.getfile(mod)).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "poe2brain.trade.arbitrage"
            elif isinstance(node, ast.ImportFrom):
                target = node.module or ""
                assert target != "poe2brain.trade.arbitrage"
                assert not (node.level > 0 and target == "arbitrage")


def test_reexport_identity_parity() -> None:
    orderbook_exports = (
        ("DEFAULT_EXCHANGE_TRIANGLE_PAIRS", DEFAULT_EXCHANGE_TRIANGLE_PAIRS),
        ("SPLINTER_OR_SHARD_SLUGS", SPLINTER_OR_SHARD_SLUGS),
        ("ArbitrageMechanism", ArbitrageMechanism),
        ("ArbitrageTrapWarning", ArbitrageTrapWarning),
        ("OrderBookQuote", OrderBookQuote),
        ("ArbitrageOpportunity", ArbitrageOpportunity),
        ("ArbitrageScanReport", ArbitrageScanReport),
        ("CompoundingRung", CompoundingRung),
        ("CompoundingLadderReport", CompoundingLadderReport),
        ("_positive_rate", _positive_rate),
        ("_spread_pct", _spread_pct),
        ("_divine_exalted", _divine_exalted),
        ("_meets_volume_floor", _meets_volume_floor),
        ("estimate_alva_gold_per_unit", estimate_alva_gold_per_unit),
        ("estimate_leg_gold", estimate_leg_gold),
        ("compute_profit_per_10k_gold", compute_profit_per_10k_gold),
        ("_select_clean_offer", _select_clean_offer),
    )
    for name, symbol in orderbook_exports:
        assert getattr(arbitrage, name) is symbol
        assert getattr(arbitrage_orderbook, name) is symbol

    recipe_exports = (
        ("TIERED_RUNE_BASES", TIERED_RUNE_BASES),
        ("EMPIRICAL_CATALYST_REFORGE_WEIGHTS", EMPIRICAL_CATALYST_REFORGE_WEIGHTS),
        ("_deduplicate_traps", _deduplicate_traps),
    )
    for name, symbol in recipe_exports:
        assert getattr(arbitrage, name) is symbol
        assert getattr(arbitrage_recipes, name) is symbol


def test_orderbook_helpers_and_direct_compounding_ladder() -> None:
    offers = [
        ExchangeOffer(
            listing_id="misclick",
            account_name="Oops#1",
            online=True,
            stock=10,
            have_currency="divine",
            have_amount=15.0,
            want_currency="exalted",
            want_amount=1.0,
            have_per_want=15.0,
        ),
        ExchangeOffer(
            listing_id="valid",
            account_name="Trader#2",
            online=True,
            stock=10,
            have_currency="divine",
            have_amount=1.0,
            want_currency="exalted",
            want_amount=440.0,
            have_per_want=1 / 440.0,
        ),
    ]
    best, flags = arbitrage_orderbook._select_clean_offer(
        offers, side="sell_base", alva_quote_per_base=450.0, min_stock=2
    )
    assert best is not None
    assert best.listing_id == "valid"
    assert "misclick_outlier_filtered" in flags

    micro_opp = ArbitrageOpportunity(
        id="reforge_rune:lesser-iron-rune",
        title="Micro Iron Reforge",
        mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
        executable_in_hideout=True,
        is_deterministic=True,
        input_cost_exalted=100.0,
        output_value_exalted=200.0,
        gross_profit_exalted=100.0,
        gross_profit_divine=round(100.0 / 450.0, 4),
        roi_pct=100.0,
        units_traded_per_cycle=4,
        gold_per_cycle_est=500,
        profit_ex_per_10k_gold=compute_profit_per_10k_gold(100.0, 500),
        min_leg_volume_divine=20.0,
    )
    high_opp = ArbitrageOpportunity(
        id="perfect_rune_extract:iron:2sock",
        title="High Perfect Iron",
        mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
        executable_in_hideout=True,
        is_deterministic=True,
        input_cost_exalted=1000.0,
        output_value_exalted=2200.0,
        gross_profit_exalted=1200.0,
        gross_profit_divine=round(1200.0 / 450.0, 4),
        roi_pct=120.0,
        units_traded_per_cycle=9,
        gold_per_cycle_est=3000,
        profit_ex_per_10k_gold=compute_profit_per_10k_gold(1200.0, 3000),
        min_leg_volume_divine=80.0,
    )

    ladder = arbitrage_orderbook.build_compounding_ladder(
        [micro_opp, high_opp],
        starting_exalted=250.0,
        gold_budget=40_000,
        target_divine=20.0,
        divine_exalted=450.0,
        chaos_exalted=36.0,
    )
    assert isinstance(ladder, CompoundingLadderReport)
    assert ladder.target_reached is True
    assert ladder.final_bankroll_divine >= 20.0
    assert ladder.total_gold_spent <= 40_000
    assert [r.opportunity_id for r in ladder.rungs] == [
        "reforge_rune:lesser-iron-rune",
        "perfect_rune_extract:iron:2sock",
    ]


def test_recipes_helpers_and_trap_deduplication() -> None:
    assert "iron" in arbitrage_recipes.TIERED_RUNE_BASES
    assert len(arbitrage_recipes.EMPIRICAL_CATALYST_REFORGE_WEIGHTS) == 13
    assert all(w > 0 for w in arbitrage_recipes.EMPIRICAL_CATALYST_REFORGE_WEIGHTS.values())
    assert sum(arbitrage_recipes.EMPIRICAL_CATALYST_REFORGE_WEIGHTS.values()) == pytest.approx(
        108.5, abs=0.1
    )

    snap = _LeagueSnapshot(
        fetched_at=0.0,
        rates=ReferenceRates(divine_exalted=450.0, chaos_exalted=36.0, chaos_per_divine=12.5),
        entries_by_id={
            "simulacrum-splinter": _MergedMarketEntry(
                id="simulacrum-splinter",
                name="Simulacrum Splinter",
                category="delirium",
                league="Forbidden Rites",
                item_id=None,
                base_type=None,
                scout_exalted=4.5,
                ninja_exalted=4.6,
                volume_divine=5.0,
                max_volume_currency="divine",
                change_7d_pct=0.0,
                quote=CurrencyQuote(
                    id="simulacrum-splinter", name="Simulacrum Splinter", exalted=4.6
                ),
            )
        },
        alias_to_id={"sim-splinter": "simulacrum-splinter"},
    )
    assert (
        arbitrage_recipes.resolve_entry_slug("Simulacrum Splinter", snap) == "simulacrum-splinter"
    )
    assert arbitrage_recipes.resolve_entry_slug("Sim Splinter", snap) == "simulacrum-splinter"
    assert arbitrage_recipes.resolve_entry_slug("Unknown Orb", snap) is None

    traps = [
        ArbitrageTrapWarning(kind="gold_burn_trap", item_or_pair="divine/exalted", explanation="a"),
        ArbitrageTrapWarning(kind="gold_burn_trap", item_or_pair="divine/exalted", explanation="b"),
        ArbitrageTrapWarning(
            kind="impossible_or_gated_recipe",
            item_or_pair="3x Greater Rune -> Perfect Rune",
            explanation="c",
        ),
    ]
    deduped = arbitrage_recipes._deduplicate_traps(traps)
    assert len(deduped) == 2
    assert deduped[0].explanation == "a"


def test_arbitrage_scanner_api_parity() -> None:
    expected_methods = (
        "close",
        "scan",
        "scan_all",
        "scan_live_order_books_and_triangles",
        "scan_alva_spread_making",
        "scan_cross_denomination_spreads",
        "scan_deterministic_conversions",
        "scan_fragment_and_splinter_sets",
        "build_compounding_ladder",
        "_unit_exalted",
        "_resolve_entry_slug",
        "_load_emotion_ladder_slugs",
        "_scan_kalguuran_remnant_recipes",
    )
    for method_name in expected_methods:
        assert callable(getattr(ArbitrageScanner, method_name))

    economy = Mock(spec=EconomyService)
    snap = _LeagueSnapshot(
        fetched_at=0.0,
        rates=ReferenceRates(divine_exalted=450.0, chaos_exalted=36.0, chaos_per_divine=12.5),
        entries_by_id={},
        alias_to_id={},
    )
    economy._ensure_snapshot.return_value = snap
    with ArbitrageScanner(economy=economy, trade2=Mock(spec=Trade2Client)) as scanner:
        assert scanner._unit_exalted("divine", snap) == 450.0
        assert scanner._unit_exalted("chaos", snap) == 36.0
        assert scanner._unit_exalted("exalted", snap) == 1.0
        emotion_slugs = scanner._load_emotion_ladder_slugs(
            "Metadata/Items/Currency/DistilledEmotion"
        )
        assert len(emotion_slugs) == 10
        with pytest.raises(ValueError, match="starting_exalted must be > 0"):
            scanner.build_compounding_ladder(0.0, 10_000, 10.0)
