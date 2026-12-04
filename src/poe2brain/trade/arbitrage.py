# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from poe2brain.config import BUNDLED_DATA_DIR, DEFAULT_LEAGUE, get_gamedata_db_path
from poe2brain.knowledge.db import GamedataDB
from poe2brain.trade.arbitrage_orderbook import (
    DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
    SPLINTER_OR_SHARD_SLUGS,
    ArbitrageMechanism,
    ArbitrageOpportunity,
    ArbitrageScanReport,
    ArbitrageTrapWarning,
    CompoundingLadderReport,
    CompoundingRung,
    OrderBookQuote,
    compute_profit_per_10k_gold,
    estimate_alva_gold_per_unit,
    estimate_leg_gold,
    unit_exalted,
)
from poe2brain.trade.arbitrage_orderbook import (
    _divine_exalted as _divine_exalted,
)
from poe2brain.trade.arbitrage_orderbook import (
    _meets_volume_floor as _meets_volume_floor,
)
from poe2brain.trade.arbitrage_orderbook import (
    _positive_rate as _positive_rate,
)
from poe2brain.trade.arbitrage_orderbook import (
    _select_clean_offer as _select_clean_offer,
)
from poe2brain.trade.arbitrage_orderbook import (
    _spread_pct as _spread_pct,
)
from poe2brain.trade.arbitrage_orderbook import (
    build_compounding_ladder as _build_compounding_ladder,
)
from poe2brain.trade.arbitrage_orderbook import (
    scan_alva_spread_making as _scan_alva_spread_making,
)
from poe2brain.trade.arbitrage_orderbook import (
    scan_live_order_books_and_triangles as _scan_live_order_books_and_triangles,
)
from poe2brain.trade.arbitrage_recipes import (
    EMPIRICAL_CATALYST_REFORGE_WEIGHTS,
    TIERED_RUNE_BASES,
    load_emotion_ladder_slugs,
    resolve_entry_slug,
    scan_kalguuran_remnant_recipes,
)
from poe2brain.trade.arbitrage_recipes import (
    _deduplicate_traps as _deduplicate_traps,
)
from poe2brain.trade.arbitrage_recipes import (
    scan_cross_denomination_spreads as _scan_cross_denomination_spreads,
)
from poe2brain.trade.arbitrage_recipes import (
    scan_deterministic_conversions as _scan_deterministic_conversions,
)
from poe2brain.trade.arbitrage_recipes import (
    scan_fragment_and_splinter_sets as _scan_fragment_and_splinter_sets,
)
from poe2brain.trade.economy import EconomyService, _LeagueSnapshot
from poe2brain.trade.trade2_client import Trade2Client

__all__ = [
    "DEFAULT_EXCHANGE_TRIANGLE_PAIRS",
    "EMPIRICAL_CATALYST_REFORGE_WEIGHTS",
    "SPLINTER_OR_SHARD_SLUGS",
    "TIERED_RUNE_BASES",
    "ArbitrageMechanism",
    "ArbitrageOpportunity",
    "ArbitrageScanReport",
    "ArbitrageScanner",
    "ArbitrageTrapWarning",
    "CompoundingLadderReport",
    "CompoundingRung",
    "OrderBookQuote",
    "compute_profit_per_10k_gold",
    "estimate_alva_gold_per_unit",
    "estimate_leg_gold",
]


class ArbitrageScanner:
    """Executable PoE2 Currency Exchange & Conversion Arbitrage Scanner (Patch 0.5.5).

    Fixes the core flaws of naive `poe2scout` vs `poe.ninja` spread comparisons:
    1. Strips numeraire index lag (`scout_divine_exalted` vs `ninja_divine_exalted`) before
       evaluating cross-denomination spreads, flagging illusory timestamp-lag spreads.
    2. Filters live `/api/trade2/exchange` offers to online/stocked accounts
       (`status_option="online"`), rejecting misclick stash tags and wide-spread shark traps.
    3. Accounts for Alva's per-unit Currency Exchange Gold tax (`gold_per_cycle_est` and
       `profit_ex_per_10k_gold`) so high-unit Exalted/Splinter churn is penalized accurately
       relative to low-unit Divine/Chaos/Omen/Key legs.
    4. Evaluates verified Patch 0.5.5 deterministic & weighted-EV conversions against
       `data/poe2_0.5.5.sqlite` (`base_items`, `augments`, `runeforge_recipes`) and
       `data/ee2/ee2_remnants.json` while blocking impossible or legacy traps.
    """

    def __init__(
        self,
        *,
        economy: EconomyService | None = None,
        trade2: Trade2Client | None = None,
        db: GamedataDB | Path | str | None = None,
        remnants_path: Path | None = None,
    ) -> None:
        self._owns_economy = economy is None
        self._owns_trade2 = trade2 is None
        self.economy = economy or EconomyService()
        self.trade2 = trade2 or Trade2Client(economy=self.economy)
        self.db = db if isinstance(db, GamedataDB) else GamedataDB(db or get_gamedata_db_path())
        self.remnants_path = remnants_path or (BUNDLED_DATA_DIR / "ee2" / "ee2_remnants.json")

    def close(self) -> None:
        if self._owns_trade2:
            self.trade2.close()
        if self._owns_economy:
            self.economy.close()

    def __enter__(self) -> ArbitrageScanner:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def scan(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 2.0,
        min_roi_pct: float = 5.0,
        max_investment_divine: float | None = None,
        max_gold_per_cycle: int | None = None,
        include_live_exchange: bool = True,
        exchange_pairs: Sequence[tuple[str, str]] = DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
        verify_pair_history_top_n: int = 3,
        include_encounter_gated: bool = True,
        limit: int = 25,
        force_refresh: bool = False,
    ) -> ArbitrageScanReport:
        """Primary entrypoint for scanning executable PoE2 arbitrage opportunities with optional
        `max_investment_divine` capital ceiling and `max_gold_per_cycle` Gold tax cap.
        """
        return self.scan_all(
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            include_live_exchange=include_live_exchange,
            exchange_pairs=exchange_pairs,
            verify_pair_history_top_n=verify_pair_history_top_n,
            include_encounter_gated=include_encounter_gated,
            limit=limit,
            force_refresh=force_refresh,
        )

    def scan_all(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 2.0,
        min_roi_pct: float = 5.0,
        max_investment_divine: float | None = None,
        max_gold_per_cycle: int | None = None,
        include_live_exchange: bool = True,
        exchange_pairs: Sequence[tuple[str, str]] = DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
        verify_pair_history_top_n: int = 3,
        include_encounter_gated: bool = True,
        limit: int = 25,
        force_refresh: bool = False,
    ) -> ArbitrageScanReport:
        snap = self.economy._ensure_snapshot(league, force_refresh=force_refresh)
        rates = snap.rates
        div_ex = _divine_exalted(snap)
        max_cost_ex = max_investment_divine * div_ex if max_investment_divine is not None else None

        div_entry = snap.entries_by_id.get("divine")
        scout_div_ex = (
            div_entry.scout_exalted
            if (div_entry is not None and _positive_rate(div_entry.scout_exalted))
            else rates.divine_exalted
        )
        ninja_div_ex = (
            div_entry.ninja_exalted
            if (div_entry is not None and _positive_rate(div_entry.ninja_exalted))
            else (
                rates.ninja_divine_exalted if _positive_rate(rates.ninja_divine_exalted) else div_ex
            )
        )
        lag_pct = _spread_pct(scout_div_ex, ninja_div_ex)

        opportunities: list[ArbitrageOpportunity] = []
        order_books: list[OrderBookQuote] = []
        traps: list[ArbitrageTrapWarning] = []

        # (A) + (B1): Live trade2/exchange order books, Alva market-making & triangular cycles
        if include_live_exchange and exchange_pairs:
            ob_quotes, ob_opps, ob_traps = self.scan_live_order_books_and_triangles(
                league=league,
                pairs=exchange_pairs,
                min_volume_divine=min_volume_divine,
                snap=snap,
            )
            order_books.extend(ob_quotes)
            opportunities.extend(ob_opps)
            traps.extend(ob_traps)

        alva_vol_floor = (
            max(8.0, min_volume_divine)
            if (max_investment_divine is not None and max_investment_divine < 3.0)
            else max(25.0, min_volume_divine)
        )
        mm_opps, mm_traps = self.scan_alva_spread_making(
            league=league,
            min_volume_divine=alva_vol_floor,
            include_low_capital=(max_investment_divine is not None and max_investment_divine < 3.0),
            snap=snap,
        )
        opportunities.extend(mm_opps)
        traps.extend(mm_traps)

        # (B2): Numeraire-adjusted cross-denomination spreads + pair history verification
        cd_vol_floor = (
            max(2.0, min_volume_divine)
            if (max_investment_divine is not None and max_investment_divine < 3.0)
            else max(10.0, min_volume_divine)
        )
        cd_opps, cd_traps = self.scan_cross_denomination_spreads(
            league=league,
            min_volume_divine=cd_vol_floor,
            min_spread_pct=max(12.0, min_roi_pct),
            verify_pair_history_top_n=verify_pair_history_top_n,
            snap=snap,
        )
        opportunities.extend(cd_opps)
        traps.extend(cd_traps)

        # (C): Deterministic & empirical-weighted 3-to-1 / Socket Extraction / Runeforge conversions
        conv_opps, conv_traps = self.scan_deterministic_conversions(
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            include_encounter_gated=include_encounter_gated,
            snap=snap,
        )
        opportunities.extend(conv_opps)
        traps.extend(conv_traps)

        # (D): Bulk Splinter-Stack & Pinnacle Set Assembly
        frag_opps, frag_traps = self.scan_fragment_and_splinter_sets(
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            snap=snap,
        )
        opportunities.extend(frag_opps)
        traps.extend(frag_traps)

        filtered = [
            opp
            for opp in opportunities
            if opp.roi_pct >= min_roi_pct
            and opp.gross_profit_exalted > 0
            and (min_volume_divine <= 0 or opp.min_leg_volume_divine >= min_volume_divine)
            and (include_encounter_gated or opp.executable_in_hideout)
            and (max_cost_ex is None or opp.input_cost_exalted <= max_cost_ex + 1e-6)
            and (max_gold_per_cycle is None or opp.gold_per_cycle_est <= max_gold_per_cycle)
        ]

        # Rank by hideout executability -> determinism -> liquidity-weighted Gold & Exalted profit
        def _rank_key(opp: ArbitrageOpportunity) -> tuple[int, float]:
            tier = (
                2
                if (opp.executable_in_hideout and opp.is_deterministic)
                else (1 if opp.executable_in_hideout else 0)
            )
            eff_vol = max(opp.min_leg_volume_divine, opp.min_leg_units_traded * 0.25)
            liq_factor = min(1.0, math.log10(max(1.2, eff_vol + 1.0)) / 1.3)
            gold_eff_bonus = min(opp.gross_profit_exalted, opp.profit_ex_per_10k_gold * 0.5)
            score = (opp.gross_profit_exalted * 0.7 + gold_eff_bonus * 0.3) * max(0.25, liq_factor)
            return (tier, round(score, 4))

        filtered.sort(key=_rank_key, reverse=True)
        deduped_traps = _deduplicate_traps(traps)

        rules = [
            (
                f"Never trade raw poe2scout vs poe.ninja Exalted spreads: poe2scout's Divine "
                f"index ({scout_div_ex:.1f} Ex) and poe.ninja's ({ninja_div_ex:.1f} Ex) currently "
                f"differ by {lag_pct or 0.0:+.1f}% due to VWAP window lag, creating fake spreads "
                f"on Divine-quoted items."
            ),
            (
                f"Price and execute high-value flips in Divine or Chaos (1 Div = {div_ex:.1f} Ex = "
                f"{rates.chaos_per_divine:.2f} Chaos), NOT Exalted stacks: flipping 1 Div <-> "
                f"{int(round(div_ex))} Ex burns "
                f"~{estimate_leg_gold('exalted', div_ex, 1.0) + estimate_leg_gold('divine', 1.0, div_ex):,} "  # noqa: E501
                "Gold per round-trip, "
                f"whereas 1-to-3 unit Omen/Key/Perfect-Rune trades cost ~2,000–5,000 Gold total."
            ),
            (
                "Avoid public /api/trade2/exchange taker orders without comparing against Alva's "
                "in-game Currency Exchange: 99%+ of PoE2 currency volume sits on Alva, while "
                "public stash-tab exchange offers are thin and dominated by shark spreads (e.g. "
                "100 Ex bid / 480 Ex ask per Divine) and misclick tags."
            ),
            (
                "Amortize Orb of Extraction across 2-socket (or 3-socket) trash bases when "
                "upgrading Greater Runes with Masterwork Runes: Orb of Extraction retrieves ALL "
                "socketed Perfect Runes simultaneously while destroying the disposable host item."
            ),
            (
                "Require real poe.ninja exchange volume (volumePrimaryValue >= 2–5 Div) on BOTH "
                "input and output legs before committing capital; zero-volume items fall back to "
                "single-listing poe2scout outliers (e.g. 414 Ex Transmutation Shards)."
            ),
        ]

        return ArbitrageScanReport(
            league=league,
            divine_exalted=round(rates.divine_exalted, 4),
            chaos_exalted=round(rates.chaos_exalted, 4),
            chaos_per_divine=round(rates.chaos_per_divine, 4),
            scout_divine_exalted=round(scout_div_ex, 4),
            ninja_divine_exalted=round(ninja_div_ex, 4),
            numeraire_lag_pct=lag_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            opportunities=filtered[: max(1, limit)],
            order_books=order_books,
            trap_warnings=deduped_traps,
            execution_rules=rules,
        )

    def scan_live_order_books_and_triangles(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        pairs: Sequence[tuple[str, str]] = DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
        min_stock: int = 2,
        min_volume_divine: float = 0.0,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[OrderBookQuote], list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_live_order_books_and_triangles(
            self.economy,
            self.trade2,
            league=league,
            pairs=pairs,
            min_stock=min_stock,
            min_volume_divine=min_volume_divine,
            snap=snap,
        )

    def scan_alva_spread_making(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 150.0,
        assumed_maker_capture_pct: float = 6.0,
        include_low_capital: bool = False,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_alva_spread_making(
            self.economy,
            league=league,
            min_volume_divine=min_volume_divine,
            assumed_maker_capture_pct=assumed_maker_capture_pct,
            include_low_capital=include_low_capital,
            snap=snap,
        )

    def scan_cross_denomination_spreads(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 15.0,
        min_spread_pct: float = 15.0,
        verify_pair_history_top_n: int = 3,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_cross_denomination_spreads(
            self.economy,
            league=league,
            min_volume_divine=min_volume_divine,
            min_spread_pct=min_spread_pct,
            verify_pair_history_top_n=verify_pair_history_top_n,
            snap=snap,
        )

    def scan_deterministic_conversions(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 0.2,
        min_roi_pct: float = 8.0,
        include_encounter_gated: bool = True,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_deterministic_conversions(
            self.economy,
            self.db,
            self.remnants_path,
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            include_encounter_gated=include_encounter_gated,
            snap=snap,
        )

    def scan_fragment_and_splinter_sets(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 1.0,
        min_roi_pct: float = 5.0,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_fragment_and_splinter_sets(
            self.economy,
            self.db,
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            snap=snap,
        )

    def build_compounding_ladder(
        self,
        starting_exalted: float,
        gold_budget: int,
        target_divine: float,
        *,
        league: str = DEFAULT_LEAGUE,
        min_volume_divine: float = 0.8,
        deterministic_only: bool = False,
        include_live_exchange: bool = False,
        max_rungs: int = 10,
        force_refresh: bool = False,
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

        snap = self.economy._ensure_snapshot(league, force_refresh=force_refresh)
        div_ex = _divine_exalted(snap)

        # Gather full spectrum of hideout-executable opportunities from micro (<0.5 Div) to high
        full_scan = self.scan_all(
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=4.0,
            include_live_exchange=include_live_exchange,
            include_encounter_gated=False,
            limit=200,
            force_refresh=False,
        )
        micro_mm, _ = self.scan_alva_spread_making(
            league=league,
            min_volume_divine=max(5.0, min_volume_divine),
            include_low_capital=True,
            snap=snap,
        )
        return _build_compounding_ladder(
            (*full_scan.opportunities, *micro_mm),
            starting_exalted=starting_exalted,
            gold_budget=gold_budget,
            target_divine=target_divine,
            divine_exalted=div_ex,
            chaos_exalted=snap.rates.chaos_exalted,
            league=league,
            deterministic_only=deterministic_only,
            max_rungs=max_rungs,
        )

    def _unit_exalted(self, currency: str, snap: _LeagueSnapshot) -> float | None:
        return unit_exalted(currency, snap)

    def _resolve_entry_slug(self, item_name: str, snap: _LeagueSnapshot) -> str | None:
        return resolve_entry_slug(item_name, snap)

    def _load_emotion_ladder_slugs(self, metadata_prefix: str) -> list[str]:
        return load_emotion_ladder_slugs(self.db, metadata_prefix)

    def _scan_kalguuran_remnant_recipes(
        self,
        snap: _LeagueSnapshot,
        *,
        min_volume_divine: float = 1.0,
    ) -> list[ArbitrageOpportunity]:
        return scan_kalguuran_remnant_recipes(
            self.db, self.remnants_path, snap, min_volume_divine=min_volume_divine
        )
