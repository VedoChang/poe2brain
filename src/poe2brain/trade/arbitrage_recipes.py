# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.knowledge.db import GamedataDB
from poe2brain.trade.arbitrage_orderbook import (
    ArbitrageMechanism,
    ArbitrageOpportunity,
    ArbitrageTrapWarning,
    _divine_exalted,
    _meets_volume_floor,
    _positive_rate,
    compute_profit_per_10k_gold,
    estimate_leg_gold,
)
from poe2brain.trade.economy import (
    POENINJA_EXCHANGE_TYPES,
    EconomyService,
    _LeagueSnapshot,
    _MergedMarketEntry,
    normalize_market_slug,
)

TIERED_RUNE_BASES: tuple[str, ...] = (
    "desert",
    "glacial",
    "storm",
    "iron",
    "body",
    "mind",
    "rebirth",
    "inspiration",
    "stone",
    "vision",
    "robust",
    "adept",
    "resolve",
    "ward",
    "charging",
)

# Verified 15,000-sample PoE2 Reforging Bench Catalyst drop weights (non-uniform).
EMPIRICAL_CATALYST_REFORGE_WEIGHTS: dict[str, float] = {
    "neural": 13.58,
    "carapace": 13.26,
    "flesh": 13.16,
    "adaptive": 11.08,
    "necrotic": 8.50,
    "tuls": 8.40,
    "eshs": 8.32,
    "xophs": 8.04,
    "uul-netols": 6.90,
    "sibilant": 5.70,
    "reaver": 4.78,
    "chayulas": 4.08,
    "skittering": 2.70,
}


def resolve_entry_slug(item_name: str, snap: _LeagueSnapshot) -> str | None:
    norm = normalize_market_slug(item_name)
    if norm in snap.entries_by_id:
        return norm
    return snap.alias_to_id.get(norm)


def load_emotion_ladder_slugs(db: GamedataDB, metadata_prefix: str) -> list[str]:
    rows = db.query_all(
        "SELECT id, name FROM base_items WHERE id LIKE ? AND is_live_poe2 = 1",
        (f"{metadata_prefix}%",),
    )
    numbered: list[tuple[int, str]] = []
    for r in rows:
        mid = str(r["id"])
        suffix = mid[len(metadata_prefix) :]
        if suffix.isdigit():
            numbered.append((int(suffix), normalize_market_slug(str(r["name"]))))
    numbered.sort(key=lambda pair: pair[0])
    return [slug for _, slug in numbered]


def _deduplicate_traps(traps: Sequence[ArbitrageTrapWarning]) -> list[ArbitrageTrapWarning]:
    seen: set[tuple[str, str]] = set()
    out: list[ArbitrageTrapWarning] = []
    for t in traps:
        key = (t.kind, t.item_or_pair)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def _sell_proceeds_gold(
    out_ex: float,
    div_ex: float,
    chaos_ex: float,
    preferred_denom: str | None = None,
) -> int:
    """Alva Gold fee for selling an output (charged strictly on RECEIVED currency)."""
    if out_ex <= 0:
        return 0
    pref = (preferred_denom or "").strip().lower()
    if pref == "divine" or (
        pref not in ("chaos", "exalted") and _positive_rate(div_ex) and out_ex >= div_ex
    ):
        return estimate_leg_gold("divine", out_ex / div_ex, div_ex)
    if pref == "chaos" or (
        pref != "exalted" and _positive_rate(chaos_ex) and out_ex >= chaos_ex * 2.0
    ):
        return estimate_leg_gold("chaos", out_ex / chaos_ex, chaos_ex)
    return estimate_leg_gold("exalted", out_ex, 1.0)


# ------------------------------------------------------------------
# Numeraire-Adjusted Cross-Denomination Arbitrage & Index-Lag Filter
# ------------------------------------------------------------------


def scan_cross_denomination_spreads(
    economy: EconomyService,
    league: str = DEFAULT_LEAGUE,
    *,
    min_volume_divine: float = 15.0,
    min_spread_pct: float = 15.0,
    verify_pair_history_top_n: int = 3,
    snap: _LeagueSnapshot | None = None,
) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
    resolved_snap = snap or economy._ensure_snapshot(league)
    div_ex = _divine_exalted(resolved_snap)
    chaos_ex = resolved_snap.rates.chaos_exalted

    div_entry = resolved_snap.entries_by_id.get("divine")
    scout_div_ex = (
        div_entry.scout_exalted
        if (div_entry is not None and _positive_rate(div_entry.scout_exalted))
        else div_ex
    )
    ninja_div_ex = (
        div_entry.ninja_exalted
        if (div_entry is not None and _positive_rate(div_entry.ninja_exalted))
        else div_ex
    )

    # Map poe.ninja maxVolumeRate for exact quote-leg inspection
    ninja_line_by_id: dict[str, Mapping[str, Any]] = {}
    for ext in POENINJA_EXCHANGE_TYPES:
        try:
            ov = economy.get_exchange_overview(ext, league=league, force_refresh=False)
            for line in ov.get("lines") or []:
                if isinstance(line, Mapping) and line.get("id"):
                    ninja_line_by_id[str(line["id"]).strip().lower()] = line
        except Exception:
            continue

    opportunities: list[ArbitrageOpportunity] = []
    traps: list[ArbitrageTrapWarning] = []
    genuine_candidates: list[tuple[float, _MergedMarketEntry, float, float, float]] = []

    for cid, entry in resolved_snap.entries_by_id.items():
        if cid in ("exalted", "divine", "chaos") or entry.quote is None:
            continue
        vol = entry.volume_divine or 0.0
        if (
            not _meets_volume_floor(min_volume_divine, entry.volume_divine)
            or not _positive_rate(entry.scout_exalted)
            or not _positive_rate(entry.ninja_exalted)
        ):
            continue

        raw_low = min(entry.scout_exalted, entry.ninja_exalted)
        raw_high = max(entry.scout_exalted, entry.ninja_exalted)
        raw_spread_pct = ((raw_high / raw_low) - 1.0) * 100.0
        if not math.isfinite(raw_spread_pct):
            continue

        # Normalize BOTH sources into their own contemporaneous Divine numeraire!
        scout_in_div = entry.scout_exalted / scout_div_ex
        ninja_in_div = entry.ninja_exalted / ninja_div_ex
        if not _positive_rate(scout_in_div) or not _positive_rate(ninja_in_div):
            continue
        div_low = min(scout_in_div, ninja_in_div)
        div_high = max(scout_in_div, ninja_in_div)
        true_div_spread_pct = ((div_high / div_low) - 1.0) * 100.0
        if not math.isfinite(true_div_spread_pct):
            continue

        if raw_spread_pct >= 12.0 and true_div_spread_pct < 4.0:
            traps.append(
                ArbitrageTrapWarning(
                    kind="numeraire_index_lag",
                    item_or_pair=entry.name,
                    naive_apparent_spread_pct=round(raw_spread_pct, 2),
                    true_executable_spread_pct=round(true_div_spread_pct, 2),
                    explanation=(
                        f"Illusory {raw_spread_pct:.1f}% Exalted spread on {entry.name}: "
                        f"poe.ninja ({ninja_in_div:.3f} Div @ {ninja_div_ex:.1f} Ex/Div) vs "
                        f"poe2scout ({scout_in_div:.3f} Div @ {scout_div_ex:.1f} Ex/Div) is "
                        f"only {true_div_spread_pct:.2f}% in Divine terms (Ex/Div index lag)."
                    ),
                )
            )
            continue

        if min_spread_pct <= true_div_spread_pct <= 120.0:
            est_units = vol / max(0.001, ninja_in_div)
            if ninja_in_div > 30.0 or est_units < 10.0:
                traps.append(
                    ArbitrageTrapWarning(
                        kind="illiquid_quote_trap",
                        item_or_pair=entry.name,
                        naive_apparent_spread_pct=round(raw_spread_pct, 2),
                        true_executable_spread_pct=round(true_div_spread_pct, 2),
                        explanation=(
                            f"{entry.name} ({ninja_in_div:.1f} Div) traded ~{est_units:.1f} "
                            f"units ({vol:.0f} Div vol) and has no liquid Exalted/Chaos book — "
                            f"divergence is low-count VWAP lag, not cross-denom arbitrage."
                        ),
                    )
                )
                continue
            genuine_candidates.append(
                (
                    vol,
                    entry,
                    true_div_spread_pct,
                    scout_in_div,
                    ninja_in_div,
                )
            )

    genuine_candidates.sort(key=lambda row: (row[0], row[2]), reverse=True)

    for idx, (vol, entry, true_spread_pct, scout_div, ninja_div) in enumerate(
        genuine_candidates[:8]
    ):
        # Optional pair-history confirmation on top N candidates
        history_note: str | None = None
        if idx < verify_pair_history_top_n:
            try:
                ph = economy.get_pair_history(
                    entry.id, "divine", league=league, limit=4, force_refresh=False
                )
                if ph:
                    latest_rel = float(ph[0].get("relative_price") or 0.0)
                    if _positive_rate(latest_rel):
                        scout_div = latest_rel
                        div_low = min(scout_div, ninja_div)
                        div_high = max(scout_div, ninja_div)
                        true_spread_pct = ((div_high / div_low) - 1.0) * 100.0
                        history_note = (
                            f"Verified against latest poe2scout pair history "
                            f"({latest_rel:.3f} Div/unit)."
                        )
            except Exception:
                pass

        if not math.isfinite(true_spread_pct) or true_spread_pct < min_spread_pct:
            continue

        line = ninja_line_by_id.get(entry.id, {})
        mvc = str(line.get("maxVolumeCurrency") or entry.max_volume_currency or "divine")
        mvr = line.get("maxVolumeRate")

        # Buy in the cheaper denomination book (`Exalted`/`Chaos` vs `Divine`) and sell richer
        low_div = min(scout_div, ninja_div)
        high_div = max(scout_div, ninja_div)
        # Apply 40% haircut on aggregator-derived cross-denomination spreads for bid/ask slip
        executable_low_ex = low_div * div_ex
        executable_high_ex = executable_low_ex + 0.60 * ((high_div - low_div) * div_ex)
        prof_ex = executable_high_ex - executable_low_ex
        if prof_ex <= 5.0:
            continue

        cheaper_leg = "Exalted/Chaos book" if scout_div < ninja_div else f"{mvc.title()} book"
        richer_leg = f"{mvc.title()} book" if scout_div < ninja_div else "Exalted/Chaos book"

        # Alva charges Gold strictly on the RECEIVED item on each leg:
        # Leg 1 (buy 1x item): receive 1x entry.id -> gold_per_unit(entry.id)
        # Leg 2 (sell 1x item on richer book): receive sell proceeds in Divine / Chaos / Exalted
        alt_denom = (
            "chaos" if _positive_rate(chaos_ex) and executable_low_ex >= chaos_ex * 2 else "exalted"
        )
        alt_unit_ex = chaos_ex if alt_denom == "chaos" else 1.0
        if scout_div < ninja_div:
            sell_denom = mvc if mvc in ("divine", "chaos", "exalted") else "divine"
            sell_unit_ex = (
                div_ex
                if sell_denom == "divine"
                else (chaos_ex if sell_denom == "chaos" and _positive_rate(chaos_ex) else 1.0)
            )
            sell_qty = executable_high_ex / sell_unit_ex
            gold_est = estimate_leg_gold(entry.id, 1.0, executable_low_ex) + estimate_leg_gold(
                sell_denom, sell_qty, sell_unit_ex
            )
            units = 1 + max(1, int(math.ceil(sell_qty)))
        else:
            sell_qty = executable_high_ex / alt_unit_ex
            gold_est = estimate_leg_gold(entry.id, 1.0, executable_low_ex) + estimate_leg_gold(
                alt_denom, sell_qty, alt_unit_ex
            )
            units = 1 + max(1, int(math.ceil(sell_qty)))

        notes = [
            (
                f"Numeraire-adjusted spread is {true_spread_pct:.1f}% ({scout_div:.3f} Div "
                f"Ex-implied vs {ninja_div:.3f} Div {mvc} VWAP; 40% slippage haircut applied)."
            ),
            (
                "Always check Alva's live in-game ratio preview across all 3 quote tabs "
                "(Divine, Chaos, Exalted) before placing the order."
            ),
        ]
        if history_note:
            notes.insert(0, history_note)

        rate_hint = f" (poe.ninja {mvc} rate={mvr})" if mvr else ""
        opportunities.append(
            ArbitrageOpportunity(
                id=f"cross_denom:{entry.id}",
                title=f"Cross-Denomination Spread: {entry.name} ({cheaper_leg} -> {richer_leg})",
                mechanism=ArbitrageMechanism.CROSS_DENOMINATION,
                executable_in_hideout=True,
                is_deterministic=True,
                inputs=[f"1x {entry.name} via {cheaper_leg} (~{low_div:.3f} Div eq)"],
                outputs=[
                    f"Sell 1x {entry.name} via {richer_leg} (~{high_div:.3f} Div eq{rate_hint})"
                ],
                input_cost_exalted=round(executable_low_ex, 2),
                output_value_exalted=round(executable_high_ex, 2),
                gross_profit_exalted=round(prof_ex, 2),
                gross_profit_divine=round(prof_ex / div_ex, 4),
                roi_pct=round((prof_ex / executable_low_ex) * 100.0, 2),
                units_traded_per_cycle=units,
                gold_per_cycle_est=gold_est,
                profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                min_leg_volume_divine=round(vol, 2),
                primary_denomination=mvc,
                steps=[
                    f"Inspect {entry.name} on Alva across Exalted, Chaos, and Divine pairs.",
                    (
                        f"Acquire 1x {entry.name} on the discounted {cheaper_leg} "
                        f"(~{executable_low_ex:.1f} Ex eq)."
                    ),
                    (
                        f"List/sell 1x {entry.name} on the liquid {richer_leg} "
                        f"({vol:.1f} Div volume)."
                    ),
                ],
                risk_notes=notes,
            )
        )

    return opportunities, traps


# ------------------------------------------------------------------
# Deterministic & Weighted-EV Conversions (Bench / Runes / Remnants)
# ------------------------------------------------------------------


def scan_kalguuran_remnant_recipes(
    db: GamedataDB,
    remnants_path: Path,
    snap: _LeagueSnapshot,
    *,
    min_volume_divine: float = 1.0,
) -> list[ArbitrageOpportunity]:
    if not remnants_path.is_file():
        return []
    try:
        rem_data = json.loads(remnants_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []

    rewards = rem_data.get("rewards")
    if not isinstance(rewards, list) or not rewards:
        return []

    # Read `kalguuran_remnant_recipe` rows from `poe2_0.5.5.sqlite` `runeforge_recipes`
    db_rows = db.query_all(
        "SELECT recipe_id, inputs_json, output_item FROM runeforge_recipes "
        "WHERE category = 'kalguuran_remnant_recipe'"
    )
    runeshapes_by_reward_idx: dict[int, list[str]] = defaultdict(list)
    slots_by_reward_idx: dict[int, int] = {}

    for r in db_rows:
        rid = str(r["recipe_id"])  # e.g. "remnant:Adaptive|1|6"
        raw_key = rid.split(":", 1)[-1]
        parts = raw_key.split("|")
        if len(parts) != 3:
            continue
        glyph_name, min_cnt_str, total_slots_str = parts
        if not (min_cnt_str.isdigit() and total_slots_str.isdigit()):
            continue
        total_slots = int(total_slots_str)
        inp = json.loads(r["inputs_json"])
        for ridx in inp.get("rune_sequence_ids") or []:
            if isinstance(ridx, int) and 0 <= ridx < len(rewards):
                prev_slots = slots_by_reward_idx.get(ridx)
                if prev_slots is None or total_slots < prev_slots:
                    slots_by_reward_idx[ridx] = total_slots
                    runeshapes_by_reward_idx[ridx] = [f"{min_cnt_str}x {glyph_name}"]
                elif total_slots == prev_slots:
                    spec = f"{min_cnt_str}x {glyph_name}"
                    if spec not in runeshapes_by_reward_idx[ridx]:
                        runeshapes_by_reward_idx[ridx].append(spec)

    div_ex = _divine_exalted(snap)
    ver_entry = snap.entries_by_id.get("verisium")
    liq_ver_entry = snap.entries_by_id.get("liquid-verisium")
    if not (ver_entry and ver_entry.quote and liq_ver_entry and liq_ver_entry.quote):
        return []
    if not _meets_volume_floor(
        min_volume_divine, ver_entry.volume_divine, liq_ver_entry.volume_divine
    ):
        return []
    ver_unit_ex = ver_entry.quote.exalted
    liq_ver_ex = liq_ver_entry.quote.exalted

    best_by_slug: dict[str, ArbitrageOpportunity] = {}
    for ridx, specs in runeshapes_by_reward_idx.items():
        rw = rewards[ridx]
        if not isinstance(rw, Mapping):
            continue
        reward_name = str(rw.get("refReward") or "").strip()
        count = int(rw.get("count") or 1)
        gem_lvl = int(rw.get("gemLevel") or 0)
        slots = slots_by_reward_idx.get(ridx, 4)
        if not reward_name or slots > 7:
            continue
        if (
            reward_name
            in ("Uncut Skill Gem", "Uncut Support Gem", "Uncut Spirit Gem", "Thaumaturgic Flux")
            and gem_lvl < 19
        ):
            continue
        slug = resolve_entry_slug(reward_name, snap)
        if not slug:
            continue
        out_e = snap.entries_by_id.get(slug)
        if not (out_e and out_e.quote):
            continue
        vol = out_e.volume_divine or 0.0
        est_out_units = (vol * div_ex) / max(0.1, out_e.quote.exalted)
        if (
            not _meets_volume_floor(max(2.0, min_volume_divine), out_e.volume_divine)
            or est_out_units < 5.0
        ):
            continue

        out_ex = count * out_e.quote.exalted
        # Verisium activation + expected ~2x Liquid Verisium rerolls to align Remnant sockets
        verisium_qty = slots * 250
        cost_ex = verisium_qty * ver_unit_ex + 2.0 * liq_ver_ex
        prof_ex = out_ex - cost_ex
        if out_ex < div_ex * 1.5 or prof_ex <= div_ex:
            continue

        gold_est = estimate_leg_gold("liquid-verisium", 2, liq_ver_ex) + _sell_proceeds_gold(
            out_ex, div_ex, snap.rates.chaos_exalted, "divine"
        )
        opp = ArbitrageOpportunity(
            id=f"kalguuran_remnant:{slug}:{slots}slot",
            title=f"Kalguuran {slots}-Slot Remnant Recipe -> {count}x {out_e.name}",
            mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
            executable_in_hideout=False,
            is_deterministic=True,
            inputs=[
                f"{slots}-Slot Ezomyte Remnant ({' + '.join(specs)})",
                f"~{verisium_qty}x Verisium + ~2x Liquid Verisium ({cost_ex:.1f} Ex)",
            ],
            outputs=[f"{count}x {out_e.name} ({out_ex / div_ex:.2f} Div = {out_ex:.1f} Ex)"],
            input_cost_exalted=round(cost_ex, 2),
            output_value_exalted=round(out_ex, 2),
            gross_profit_exalted=round(prof_ex, 2),
            gross_profit_divine=round(prof_ex / div_ex, 4),
            roi_pct=round(((out_ex / cost_ex) - 1.0) * 100.0, 2),
            units_traded_per_cycle=2 + count,
            gold_per_cycle_est=gold_est,
            profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
            min_leg_volume_divine=round(
                min(vol, ver_entry.volume_divine or 0.0, liq_ver_entry.volume_divine or 0.0), 2
            ),
            primary_denomination=out_e.max_volume_currency or "divine",
            steps=[
                (
                    f"Roll/select a {slots}-socket Ezomyte Remnant in maps using Liquid "
                    f"Verisium (~{liq_ver_ex:.1f} Ex)."
                ),
                (
                    f"Slot Runeshapes ({' + '.join(specs)}) and power with Verisium to lock "
                    f"{count}x {out_e.name}."
                ),
                (
                    f"Complete the Remnant encounter and sell {count}x {out_e.name} on Alva "
                    f"({vol:.1f} Div vol)."
                ),
            ],
            risk_notes=[
                "Encounter-gated: Runeshapes are earned/slotted in-map rather than bought "
                "loose on Alva (`executable_in_hideout=False`)."
            ],
        )
        prev = best_by_slug.get(slug)
        if prev is None or opp.gross_profit_exalted > prev.gross_profit_exalted:
            best_by_slug[slug] = opp

    ranked = sorted(best_by_slug.values(), key=lambda x: x.gross_profit_exalted, reverse=True)
    return ranked[:3]


def scan_deterministic_conversions(
    economy: EconomyService,
    db: GamedataDB,
    remnants_path: Path,
    league: str = DEFAULT_LEAGUE,
    *,
    min_volume_divine: float = 0.2,
    min_roi_pct: float = 8.0,
    include_encounter_gated: bool = True,
    snap: _LeagueSnapshot | None = None,
) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
    resolved_snap = snap or economy._ensure_snapshot(league)
    div_ex = _divine_exalted(resolved_snap)

    opportunities: list[ArbitrageOpportunity] = []
    traps: list[ArbitrageTrapWarning] = []

    # 1. Perfect Rune Socket-Upgrade + Orb of Extraction (`Greater + Masterwork + Extraction`)
    traps.append(
        ArbitrageTrapWarning(
            kind="impossible_or_gated_recipe",
            item_or_pair="3x Greater Rune -> Perfect Rune",
            naive_apparent_spread_pct=5000.0,
            true_executable_spread_pct=None,
            explanation=(
                "Reforging Bench 3-to-1 upgrades Lesser -> Normal -> Greater Runes ONLY; "
                "3x Greater Runes CANNOT reforge into a Perfect Rune. Perfect Runes require "
                "socketing a Greater Rune into disposable gear, overwriting with a Masterwork "
                "Rune (100% deterministic), and extracting all sockets via Orb of Extraction."
            ),
        )
    )

    mw_entry = resolved_snap.entries_by_id.get("masterwork-rune")
    ext_entry = resolved_snap.entries_by_id.get("orb-of-extraction")
    art_entry = resolved_snap.entries_by_id.get("artificers")

    if (
        mw_entry
        and mw_entry.quote
        and ext_entry
        and ext_entry.quote
        and art_entry
        and art_entry.quote
        and _meets_volume_floor(
            min_volume_divine,
            mw_entry.volume_divine,
            ext_entry.volume_divine,
            art_entry.volume_divine,
        )
    ):
        mw_ex = mw_entry.quote.exalted
        ext_ex = ext_entry.quote.exalted
        art_ex = art_entry.quote.exalted

        for rb in TIERED_RUNE_BASES:
            g_entry = resolved_snap.entries_by_id.get(f"greater-{rb}-rune")
            p_entry = resolved_snap.entries_by_id.get(f"perfect-{rb}-rune")
            if not (g_entry and g_entry.quote and p_entry and p_entry.quote):
                continue
            g_vol = g_entry.volume_divine or 0.0
            p_vol = p_entry.volume_divine or 0.0
            g_units = (g_vol * div_ex) / max(0.1, g_entry.quote.exalted)
            p_units = (p_vol * div_ex) / max(0.1, p_entry.quote.exalted)
            if (
                not _meets_volume_floor(
                    min_volume_divine, g_entry.volume_divine, p_entry.volume_divine
                )
                or p_vol < 2.0
            ):
                continue

            # 2-socket amortized batch (1x Orb of Extraction extracts BOTH Perfect Runes!)
            batch_sockets = 2
            cost_ex = (
                batch_sockets * g_entry.quote.exalted
                + batch_sockets * mw_ex
                + ext_ex
                + batch_sockets * art_ex
            )
            out_ex = batch_sockets * p_entry.quote.exalted
            prof_ex = out_ex - cost_ex
            roi_pct = ((out_ex / cost_ex) - 1.0) * 100.0 if cost_ex > 0 else 0.0
            if roi_pct < min_roi_pct or prof_ex <= 0:
                continue

            units = batch_sockets * 3 + 1 + batch_sockets
            gold_est = (
                estimate_leg_gold(g_entry.id, batch_sockets, g_entry.quote.exalted)
                + estimate_leg_gold("masterwork-rune", batch_sockets, mw_ex)
                + estimate_leg_gold("orb-of-extraction", 1, ext_ex)
                + estimate_leg_gold("artificers", batch_sockets, art_ex)
                + _sell_proceeds_gold(out_ex, div_ex, resolved_snap.rates.chaos_exalted, "divine")
            )
            raw_min_vol = min(
                g_vol,
                art_entry.volume_divine or 0.0,
                mw_entry.volume_divine or 0.0,
                ext_entry.volume_divine or 0.0,
                p_vol,
            )
            est_g_units = int(round((g_vol * div_ex) / max(1.0, g_entry.quote.exalted)))
            opportunities.append(
                ArbitrageOpportunity(
                    id=f"perfect_rune_extract:{rb}:2sock",
                    title=(
                        f"2-Socket Masterwork + Extraction: 2x {g_entry.name} -> 2x {p_entry.name}"
                    ),
                    mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
                    executable_in_hideout=True,
                    is_deterministic=True,
                    inputs=[
                        f"2x {g_entry.name} ({2 * g_entry.quote.exalted:.1f} Ex)",
                        f"2x Masterwork Rune ({2 * mw_ex / div_ex:.2f} Div)",
                        f"1x Orb of Extraction ({ext_ex / div_ex:.2f} Div)",
                        f"1x Trash 2-Socket Armour/Weapon (~{2 * art_ex:.1f} Ex)",
                    ],
                    outputs=[f"2x {p_entry.name} ({out_ex / div_ex:.2f} Div = {out_ex:.1f} Ex)"],
                    input_cost_exalted=round(cost_ex, 2),
                    output_value_exalted=round(out_ex, 2),
                    gross_profit_exalted=round(prof_ex, 2),
                    gross_profit_divine=round(prof_ex / div_ex, 4),
                    roi_pct=round(roi_pct, 2),
                    units_traded_per_cycle=units,
                    gold_per_cycle_est=gold_est,
                    profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                    min_leg_volume_divine=round(raw_min_vol, 2),
                    min_leg_units_traded=round(min(g_units, p_units), 1),
                    primary_denomination="divine",
                    steps=[
                        (
                            "Take any disposable 2-socket Martial Weapon or Body Armour "
                            "(or apply 2x Artificer's Orb)."
                        ),
                        (
                            f"Socket 2x {g_entry.name}, then overwrite each socket with 1x "
                            f"Masterwork Rune to deterministically upgrade to {p_entry.name}."
                        ),
                        (
                            f"Apply 1x Orb of Extraction to destroy the trash base and recover "
                            f"BOTH loose {p_entry.name}s; sell in Divine ({p_vol:.1f} Div vol)."
                        ),
                    ],
                    risk_notes=[
                        f"Greater Rune exchange volume is {g_vol:.2f} Div (~{est_g_units} "
                        f"units); use limit buy orders if instant stock thins."
                    ],
                )
            )

    # 2. Lesser -> Normal -> Greater Rune 3-to-1 Reforging Bench Ladder
    for rb in TIERED_RUNE_BASES:
        for src_slug, dst_slug in (
            (f"lesser-{rb}-rune", f"{rb}-rune"),
            (f"{rb}-rune", f"greater-{rb}-rune"),
        ):
            src_e = resolved_snap.entries_by_id.get(src_slug)
            dst_e = resolved_snap.entries_by_id.get(dst_slug)
            if src_e is not None:
                src_vol_raw = src_e.volume_divine or 0.0
                if src_e.scout_exalted and src_e.scout_exalted > 100.0 and src_vol_raw < 0.05:
                    traps.append(
                        ArbitrageTrapWarning(
                            kind="illiquid_quote_trap",
                            item_or_pair=src_e.name,
                            naive_apparent_spread_pct=None,
                            true_executable_spread_pct=None,
                            explanation=(
                                f"{src_e.name} shows {src_e.scout_exalted:.1f} Ex on poe2scout "
                                f"with {src_vol_raw:.2f} Div poe.ninja exchange volume — "
                                f"single-listing outlier, not a liquid market price."
                            ),
                        )
                    )
            if not (src_e and src_e.quote and dst_e and dst_e.quote):
                continue
            src_vol = src_e.volume_divine or 0.0
            dst_vol = dst_e.volume_divine or 0.0
            if not _meets_volume_floor(min_volume_divine, src_e.volume_divine, dst_e.volume_divine):
                continue
            cost_ex = 3.0 * src_e.quote.exalted
            out_ex = dst_e.quote.exalted
            prof_ex = out_ex - cost_ex
            roi_pct = ((out_ex / cost_ex) - 1.0) * 100.0 if cost_ex > 0 else 0.0
            if roi_pct >= min_roi_pct and prof_ex > 1.0:
                gold_est = estimate_leg_gold(
                    src_slug, 3, src_e.quote.exalted
                ) + _sell_proceeds_gold(
                    out_ex, div_ex, resolved_snap.rates.chaos_exalted, dst_e.max_volume_currency
                )
                opportunities.append(
                    ArbitrageOpportunity(
                        id=f"reforge_rune:{src_slug}",
                        title=f"Reforging Bench 3-to-1: 3x {src_e.name} -> 1x {dst_e.name}",
                        mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
                        executable_in_hideout=True,
                        is_deterministic=True,
                        inputs=[f"3x {src_e.name} ({cost_ex:.1f} Ex)"],
                        outputs=[f"1x {dst_e.name} ({out_ex:.1f} Ex)"],
                        input_cost_exalted=round(cost_ex, 2),
                        output_value_exalted=round(out_ex, 2),
                        gross_profit_exalted=round(prof_ex, 2),
                        gross_profit_divine=round(prof_ex / div_ex, 4),
                        roi_pct=round(roi_pct, 2),
                        units_traded_per_cycle=4,
                        gold_per_cycle_est=gold_est,
                        profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                        min_leg_volume_divine=round(min(src_vol, dst_vol), 2),
                        primary_denomination=dst_e.max_volume_currency or "exalted",
                        steps=[
                            f"Buy 3x {src_e.name} on Alva Currency Exchange.",
                            (
                                f"Combine 3-to-1 at the hideout Reforging Bench into 1x "
                                f"{dst_e.name} and sell."
                            ),
                        ],
                        risk_notes=[],
                    )
                )

    # 3. Verified 10-Step Liquid Emotion Ladder (`DistilledEmotion1..10`)
    traps.append(
        ArbitrageTrapWarning(
            kind="impossible_or_gated_recipe",
            item_or_pair="Potent Liquid Melancholy -> Potent Liquid Ferocity",
            naive_apparent_spread_pct=2689.7,
            true_executable_spread_pct=None,
            explanation=(
                "Potent Liquid Melancholy / Ferocity / Contempt (EndgameDistilledEmotion1..3, "
                "drop_level=65) are separate endgame Delirium boss drops and are NOT part of "
                "the 10-tier DistilledEmotion1..10 Reforging Bench 3-to-1 ladder (which "
                "terminates at Concentrated Liquid Isolation)."
            ),
        )
    )

    for id_prefix, label_prefix in (
        ("Metadata/Items/Currency/DistilledEmotion", "Liquid Emotion"),
        ("Metadata/Items/Currency/DistilledEmotionTimeLost", "Ancient Liquid Emotion"),
    ):
        ladder_slugs = load_emotion_ladder_slugs(db, id_prefix)
        for idx in range(len(ladder_slugs) - 1):
            src_slug = ladder_slugs[idx]
            dst_slug = ladder_slugs[idx + 1]
            src_e = resolved_snap.entries_by_id.get(src_slug)
            dst_e = resolved_snap.entries_by_id.get(dst_slug)
            if not (src_e and src_e.quote and dst_e and dst_e.quote):
                continue
            src_vol = src_e.volume_divine or 0.0
            dst_vol = dst_e.volume_divine or 0.0
            if not _meets_volume_floor(min_volume_divine, src_e.volume_divine, dst_e.volume_divine):
                continue
            cost_ex = 3.0 * src_e.quote.exalted
            out_ex = dst_e.quote.exalted
            prof_ex = out_ex - cost_ex
            roi_pct = ((out_ex / cost_ex) - 1.0) * 100.0 if cost_ex > 0 else 0.0
            if roi_pct >= min_roi_pct and prof_ex > 5.0:
                gold_est = estimate_leg_gold(
                    src_slug, 3, src_e.quote.exalted
                ) + _sell_proceeds_gold(
                    out_ex, div_ex, resolved_snap.rates.chaos_exalted, dst_e.max_volume_currency
                )
                opportunities.append(
                    ArbitrageOpportunity(
                        id=f"reforge_emotion:{src_slug}->{dst_slug}",
                        title=(
                            f"Reforging Bench {label_prefix}: 3x {src_e.name} -> 1x {dst_e.name}"
                        ),
                        mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
                        executable_in_hideout=True,
                        is_deterministic=True,
                        inputs=[f"3x {src_e.name} ({cost_ex:.1f} Ex)"],
                        outputs=[f"1x {dst_e.name} ({out_ex:.1f} Ex = {out_ex / div_ex:.2f} Div)"],
                        input_cost_exalted=round(cost_ex, 2),
                        output_value_exalted=round(out_ex, 2),
                        gross_profit_exalted=round(prof_ex, 2),
                        gross_profit_divine=round(prof_ex / div_ex, 4),
                        roi_pct=round(roi_pct, 2),
                        units_traded_per_cycle=4,
                        gold_per_cycle_est=gold_est,
                        profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                        min_leg_volume_divine=round(min(src_vol, dst_vol), 2),
                        primary_denomination=dst_e.max_volume_currency or "divine",
                        steps=[
                            (
                                f"Buy 3x {src_e.name} (~{src_e.quote.exalted:.1f} Ex each, "
                                f"{src_vol:.2f} Div vol) on Alva."
                            ),
                            (
                                f"Reforge 3-to-1 at the hideout Reforging Bench into 1x "
                                f"{dst_e.name}."
                            ),
                            (
                                f"Sell 1x {dst_e.name} for ~{out_ex / div_ex:.2f} Div "
                                f"({dst_vol:.1f} Div vol)."
                            ),
                        ],
                        risk_notes=[],
                    )
                )

        # Check 2-step 9-to-1 chain (`DistilledEmotion8 -> 9 -> 10`)
        if len(ladder_slugs) >= 3:
            s8, s9, s10 = ladder_slugs[-3], ladder_slugs[-2], ladder_slugs[-1]
            e8 = resolved_snap.entries_by_id.get(s8)
            e10 = resolved_snap.entries_by_id.get(s10)
            if (
                e8
                and e8.quote
                and e10
                and e10.quote
                and _meets_volume_floor(max(0.5, min_volume_divine), e8.volume_divine)
                and _meets_volume_floor(min_volume_divine, e10.volume_divine)
            ):
                cost_9 = 9.0 * e8.quote.exalted
                out_10 = e10.quote.exalted
                prof_9 = out_10 - cost_9
                roi_9 = ((out_10 / cost_9) - 1.0) * 100.0 if cost_9 > 0 else 0.0
                if roi_9 >= min_roi_pct * 2 and prof_9 > 25.0:
                    gold_9 = estimate_leg_gold(s8, 9, e8.quote.exalted) + _sell_proceeds_gold(
                        out_10, div_ex, resolved_snap.rates.chaos_exalted, e10.max_volume_currency
                    )
                    e9_name = (
                        resolved_snap.entries_by_id[s9].name
                        if s9 in resolved_snap.entries_by_id
                        else s9
                    )
                    opportunities.append(
                        ArbitrageOpportunity(
                            id=f"reforge_emotion_chain:{s8}->{s10}",
                            title=(
                                f"2-Step Reforge Chain: "
                                f"9x {e8.name} -> 3x {e9_name} -> 1x {e10.name}"
                            ),
                            mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
                            executable_in_hideout=True,
                            is_deterministic=True,
                            inputs=[f"9x {e8.name} ({cost_9:.1f} Ex)"],
                            outputs=[
                                f"1x {e10.name} ({out_10:.1f} Ex = {out_10 / div_ex:.2f} Div)"
                            ],
                            input_cost_exalted=round(cost_9, 2),
                            output_value_exalted=round(out_10, 2),
                            gross_profit_exalted=round(prof_9, 2),
                            gross_profit_divine=round(prof_9 / div_ex, 4),
                            roi_pct=round(roi_9, 2),
                            units_traded_per_cycle=10,
                            gold_per_cycle_est=gold_9,
                            profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_9, gold_9),
                            min_leg_volume_divine=round(
                                min(e8.volume_divine or 0.0, e10.volume_divine or 0.0), 2
                            ),
                            primary_denomination=e10.max_volume_currency or "divine",
                            steps=[
                                f"Buy 9x {e8.name} on Alva (~{e8.quote.exalted:.1f} Ex each).",
                                (
                                    f"Reforge 9x {e8.name} -> 3x {e9_name} -> 1x {e10.name} "
                                    f"at the Reforging Bench."
                                ),
                                f"Sell 1x {e10.name} on Alva (~{out_10 / div_ex:.2f} Div).",
                            ],
                            risk_notes=[],
                        )
                    )

    # 4. Empirical Drop-Weighted Catalyst & Refined Catalyst 3-to-1 Reforging EV
    for prefix, min_cat_vol, min_pool_vol in (
        ("refined-", max(5.0, min_volume_divine), 1.0),
        ("", max(0.5, min_volume_divine), 0.15),
    ):
        pool: dict[str, tuple[_MergedMarketEntry, float]] = {}
        for key, weight in EMPIRICAL_CATALYST_REFORGE_WEIGHTS.items():
            slug = f"{prefix}{key}-catalyst"
            entry = resolved_snap.entries_by_id.get(slug)
            if (
                entry
                and entry.quote
                and _meets_volume_floor(max(min_volume_divine, min_pool_vol), entry.volume_divine)
            ):
                pool[key] = (entry, weight)
        if len(pool) < 8:
            continue

        ordered_inputs = sorted(pool.items(), key=lambda kv: kv[1][0].quote.exalted)  # type: ignore[union-attr]
        for key_in, (entry_in, _w_in) in ordered_inputs[:3]:
            assert entry_in.quote is not None
            in_vol = entry_in.volume_divine or 0.0
            if in_vol < min_cat_vol:
                continue
            other_total_w = sum(w for k, (_, w) in pool.items() if k != key_in)
            if other_total_w <= 0:
                continue
            ev_out_ex = sum(
                e.quote.exalted * (w / other_total_w)  # type: ignore[union-attr]
                for k, (e, w) in pool.items()
                if k != key_in
            )
            jackpot_prob = sum(
                (w / other_total_w)
                for k, (e, w) in pool.items()
                if k != key_in and e.quote.exalted > 3.0 * entry_in.quote.exalted  # type: ignore[union-attr]
            )
            cost_ex = 3.0 * entry_in.quote.exalted
            prof_ex = ev_out_ex - cost_ex
            roi_pct = ((ev_out_ex / cost_ex) - 1.0) * 100.0 if cost_ex > 0 else 0.0
            if roi_pct >= max(25.0, min_roi_pct) and prof_ex > 15.0:
                gold_est = estimate_leg_gold(
                    entry_in.id, 3, entry_in.quote.exalted
                ) + _sell_proceeds_gold(
                    ev_out_ex,
                    div_ex,
                    resolved_snap.rates.chaos_exalted,
                    entry_in.max_volume_currency,
                )
                cat_label = prefix.title().rstrip("-")
                cat_suffix = f"{cat_label} Catalyst" if cat_label else "Catalyst"
                opportunities.append(
                    ArbitrageOpportunity(
                        id=f"weighted_catalyst_ev:{entry_in.id}",
                        title=(
                            f"Weighted 3-to-1 Catalyst EV: "
                            f"3x {entry_in.name} -> Random {cat_suffix}"
                        ),
                        mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
                        executable_in_hideout=True,
                        is_deterministic=False,
                        inputs=[f"3x {entry_in.name} ({cost_ex:.1f} Ex)"],
                        outputs=[
                            f"1x Weighted Random Catalyst "
                            f"(EV {ev_out_ex:.1f} Ex = {ev_out_ex / div_ex:.2f} Div)"
                        ],
                        input_cost_exalted=round(cost_ex, 2),
                        output_value_exalted=round(ev_out_ex, 2),
                        gross_profit_exalted=round(prof_ex, 2),
                        gross_profit_divine=round(prof_ex / div_ex, 4),
                        roi_pct=round(roi_pct, 2),
                        units_traded_per_cycle=4,
                        gold_per_cycle_est=gold_est,
                        profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                        min_leg_volume_divine=round(
                            min(e.volume_divine or 0.0 for e, _ in pool.values()), 2
                        ),
                        primary_denomination=entry_in.max_volume_currency or "chaos",
                        steps=[
                            (
                                f"Acquire {entry_in.name} in bulk "
                                f"(~{entry_in.quote.exalted:.1f} Ex ea, {in_vol:.1f} Div vol)."
                            ),
                            (
                                "Reforge 3-to-1 at the hideout Reforging Bench (keep Sibilant/"
                                "Reaver hits; re-feed cheap Flesh/Carapace/Neural misses!)."
                            ),
                        ],
                        risk_notes=[
                            (
                                f"Computed using empirical non-uniform Reforging Bench weights "
                                f"(Sibilant 5.7%, Reaver 4.8%, Flesh/Carapace/Neural ~13.3% "
                                f"each; ~{jackpot_prob * 100:.1f}% jackpot rate — run >= 20–30 "
                                f"rolls to smooth variance)."
                            )
                        ],
                    )
                )

    # 5. Kalguuran Remnant Runeforge Recipes (`runeforge_recipes` + `ee2_remnants.json`)
    if include_encounter_gated:
        opportunities.extend(
            scan_kalguuran_remnant_recipes(
                db, remnants_path, resolved_snap, min_volume_divine=min_volume_divine
            )
        )

    return opportunities, traps


# ------------------------------------------------------------------
# Bulk Splinter-Stack & Pinnacle Fragment-Set Assembly
# ------------------------------------------------------------------


def scan_fragment_and_splinter_sets(
    economy: EconomyService,
    db: GamedataDB,
    league: str = DEFAULT_LEAGUE,
    *,
    min_volume_divine: float = 1.0,
    min_roi_pct: float = 5.0,
    snap: _LeagueSnapshot | None = None,
) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
    resolved_snap = snap or economy._ensure_snapshot(league)
    div_ex = _divine_exalted(resolved_snap)

    opportunities: list[ArbitrageOpportunity] = []
    traps: list[ArbitrageTrapWarning] = []

    # 1. Origin Tower Pinnacle Key Assembly (`Origin Spark + Origin Cradle -> Origin Core`)
    spark = resolved_snap.entries_by_id.get("origin-spark")
    cradle = resolved_snap.entries_by_id.get("origin-cradle")
    core = resolved_snap.entries_by_id.get("origin-core")
    if (
        spark
        and spark.quote
        and cradle
        and cradle.quote
        and core
        and core.quote
        and _meets_volume_floor(
            min_volume_divine, spark.volume_divine, cradle.volume_divine, core.volume_divine
        )
    ):
        cost_ex = spark.quote.exalted + cradle.quote.exalted
        out_ex = core.quote.exalted
        prof_ex = out_ex - cost_ex
        roi_pct = ((out_ex / cost_ex) - 1.0) * 100.0 if cost_ex > 0 else 0.0
        if roi_pct >= min_roi_pct and prof_ex > 0:
            gold_est = (
                estimate_leg_gold("origin-spark", 1, spark.quote.exalted)
                + estimate_leg_gold("origin-cradle", 1, cradle.quote.exalted)
                + _sell_proceeds_gold(out_ex, div_ex, resolved_snap.rates.chaos_exalted, "divine")
            )
            min_vol = min(
                spark.volume_divine or 0.0,
                cradle.volume_divine or 0.0,
                core.volume_divine or 0.0,
            )
            opportunities.append(
                ArbitrageOpportunity(
                    id="set_assembly:origin_core",
                    title="Pinnacle Key Assembly: Origin Spark + Origin Cradle -> Origin Core",
                    mechanism=ArbitrageMechanism.FRAGMENT_SET_ASSEMBLY,
                    executable_in_hideout=True,
                    is_deterministic=True,
                    inputs=[
                        (
                            f"1x Origin Spark ({spark.quote.exalted / div_ex:.2f} Div = "
                            f"{spark.quote.exalted:.1f} Ex)"
                        ),
                        (
                            f"1x Origin Cradle ({cradle.quote.exalted / div_ex:.2f} Div = "
                            f"{cradle.quote.exalted:.1f} Ex)"
                        ),
                    ],
                    outputs=[f"1x Origin Core ({out_ex / div_ex:.2f} Div = {out_ex:.1f} Ex)"],
                    input_cost_exalted=round(cost_ex, 2),
                    output_value_exalted=round(out_ex, 2),
                    gross_profit_exalted=round(prof_ex, 2),
                    gross_profit_divine=round(prof_ex / div_ex, 4),
                    roi_pct=round(roi_pct, 2),
                    units_traded_per_cycle=3 + int(math.ceil(cost_ex / div_ex)),
                    gold_per_cycle_est=gold_est,
                    profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                    min_leg_volume_divine=round(min_vol, 2),
                    primary_denomination="divine",
                    steps=[
                        (
                            f"Buy 1x Origin Spark (~{spark.quote.exalted / div_ex:.2f} Div, "
                            f"{spark.volume_divine:.1f} Div vol) and 1x Origin Cradle "
                            f"(~{cradle.quote.exalted / div_ex:.2f} Div, "
                            f"{cradle.volume_divine:.1f} Div vol) on Alva."
                        ),
                        (
                            "Combine them at the Precursor Reactor / Origin Tower Engine into "
                            "a tradeable Origin Core (no boss kill required to forge)."
                        ),
                        (
                            f"Sell 1x Origin Core on Alva for ~{out_ex / div_ex:.2f} Div "
                            f"({core.volume_divine:.1f} Div vol)."
                        ),
                    ],
                    risk_notes=[
                        "Requires unlocked Atlas access to the Origin Tower Precursor Reactor "
                        "to combine the two halves."
                    ],
                )
            )

    # 2. Inspect `full_stack_turns_into` stackable conversions from `poe2_0.5.5.sqlite`
    id_to_name = {
        str(r["id"]): str(r["name"]) for r in db.query_all("SELECT id, name FROM base_items")
    }
    stack_rows = db.query_all(
        """
        SELECT id, name, properties_json
        FROM base_items
        WHERE is_live_poe2 = 1 AND properties_json LIKE '%full_stack_turns_into%'
        """
    )

    for row in stack_rows:
        src_name = str(row["name"])
        props = json.loads(row["properties_json"])
        stack_size = int(props.get("stack_size") or 0)
        target_mid = str(props.get("full_stack_turns_into") or "")
        dst_name = id_to_name.get(target_mid, "")
        if stack_size <= 0 or not dst_name:
            continue

        src_slug = resolve_entry_slug(src_name, resolved_snap)
        dst_slug = resolve_entry_slug(dst_name, resolved_snap)
        src_e = resolved_snap.entries_by_id.get(src_slug) if src_slug else None
        dst_e = resolved_snap.entries_by_id.get(dst_slug) if dst_slug else None

        # Patch 0.5.5 trap: 300x Breach Splinter -> Revelatory Wombgift (NOT Breachstone!)
        if src_slug == "breach-splinter":
            bs_e = resolved_snap.entries_by_id.get("breachstone")
            naive_pct: float | None = None
            if src_e and src_e.quote and bs_e and bs_e.quote:
                naive_pct = round(
                    ((bs_e.quote.exalted / (300.0 * src_e.quote.exalted)) - 1.0) * 100.0, 2
                )
            traps.append(
                ArbitrageTrapWarning(
                    kind="impossible_or_gated_recipe",
                    item_or_pair="300x Breach Splinter -> Breachstone",
                    naive_apparent_spread_pct=naive_pct,
                    true_executable_spread_pct=None,
                    explanation=(
                        "In PoE2 0.5.5, 300x Breach Splinters combine into a 'Revelatory "
                        "Wombgift', NOT directly into a Breachstone! Maturing a Revelatory "
                        "Wombgift into a Breachstone at The Genesis Tree requires spending "
                        "non-tradeable Hiveblood (plus ~9,000+ Gold for 300 splinter units)."
                    ),
                )
            )
            continue

        if src_e is not None and dst_e is not None and dst_e.quote is not None:
            raw_src_ex = (src_e.quote.exalted if src_e.quote else None) or src_e.scout_exalted
            raw_src_vol = src_e.volume_divine or 0.0
            if (
                raw_src_ex is not None
                and raw_src_ex * stack_size > dst_e.quote.exalted * 5
                and raw_src_vol < 0.05
            ):
                traps.append(
                    ArbitrageTrapWarning(
                        kind="illiquid_quote_trap",
                        item_or_pair=f"{stack_size}x {src_name} -> {dst_name}",
                        naive_apparent_spread_pct=None,
                        true_executable_spread_pct=None,
                        explanation=(
                            f"{src_name} has near-zero exchange liquidity ({raw_src_vol:.4f} "
                            f"Div vol) with a stale quote ({raw_src_ex:.2f} Ex vs "
                            f"{dst_name} {dst_e.quote.exalted:.2f} Ex)."
                        ),
                    )
                )

        if not (src_e and src_e.quote and dst_e and dst_e.quote):
            continue

        src_vol = src_e.volume_divine or 0.0
        dst_vol = dst_e.volume_divine or 0.0
        if not _meets_volume_floor(min_volume_divine, src_e.volume_divine, dst_e.volume_divine):
            continue

        cost_ex = stack_size * src_e.quote.exalted
        out_ex = dst_e.quote.exalted
        prof_ex = out_ex - cost_ex
        roi_pct = ((out_ex / cost_ex) - 1.0) * 100.0 if cost_ex > 0 else 0.0
        if roi_pct >= min_roi_pct and prof_ex > 5.0:
            gold_est = estimate_leg_gold(
                src_e.id, stack_size, src_e.quote.exalted
            ) + _sell_proceeds_gold(
                out_ex, div_ex, resolved_snap.rates.chaos_exalted, dst_e.max_volume_currency
            )
            opportunities.append(
                ArbitrageOpportunity(
                    id=f"stack_combine:{src_e.id}",
                    title=f"Bulk Stack Assembly: {stack_size}x {src_e.name} -> 1x {dst_e.name}",
                    mechanism=ArbitrageMechanism.FRAGMENT_SET_ASSEMBLY,
                    executable_in_hideout=True,
                    is_deterministic=True,
                    inputs=[
                        (
                            f"{stack_size}x {src_e.name} "
                            f"({src_e.quote.exalted:.2f} Ex ea = {cost_ex:.1f} Ex)"
                        )
                    ],
                    outputs=[f"1x {dst_e.name} ({out_ex:.1f} Ex = {out_ex / div_ex:.2f} Div)"],
                    input_cost_exalted=round(cost_ex, 2),
                    output_value_exalted=round(out_ex, 2),
                    gross_profit_exalted=round(prof_ex, 2),
                    gross_profit_divine=round(prof_ex / div_ex, 4),
                    roi_pct=round(roi_pct, 2),
                    units_traded_per_cycle=stack_size + 1,
                    gold_per_cycle_est=gold_est,
                    profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                    min_leg_volume_divine=round(min(src_vol, dst_vol), 2),
                    primary_denomination=dst_e.max_volume_currency or "divine",
                    steps=[
                        (
                            f"Post a Divine-denominated limit buy order on Alva for "
                            f"{stack_size}x {src_e.name} (~{cost_ex / div_ex:.2f} Div total)."
                        ),
                        (
                            f"Stack {stack_size}x {src_e.name} in inventory (unstack/restack "
                            f"299+1 if auto-combine pauses) to form 1x {dst_e.name}."
                        ),
                        (
                            f"Sell 1x {dst_e.name} on Alva for ~{out_ex / div_ex:.2f} Div "
                            f"({dst_vol:.1f} Div vol)."
                        ),
                    ],
                    risk_notes=[
                        f"Moving {stack_size} splinters burns ~{gold_est:,} Gold per "
                        f"assembled {dst_e.name}; buy splinters in Divine rather than Exalted "
                        f"to avoid a second high-unit Gold leg."
                    ],
                )
            )

    return opportunities, traps
