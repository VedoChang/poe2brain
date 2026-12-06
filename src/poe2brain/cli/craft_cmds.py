# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer
from rich.table import Table

from poe2brain.cli.common import JsonOpt, _read_item_input, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.mcp_server import (
    execute_craft_next,
    execute_craft_odds,
    execute_craft_omens,
    execute_craft_plan,
    execute_craft_sweetspot,
    execute_scan_craft_profit,
)
from poe2brain.output_guard import get_output_controls

craft_app = typer.Typer(
    help="Pillar 4: Exact PoE2 0.5.5 mod-pool odds and expected-cost crafting planner.",
    no_args_is_help=True,
)


@craft_app.command("odds")
def craft_odds_cmd(
    base: Annotated[
        str,
        typer.Option(
            "--base",
            help="PoE2 base item name or class slug (e.g. 'Attuned Wand', 'Hexer\\'s Robe').",
        ),
    ],
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level.")] = 82,
    lever: Annotated[
        str | None, typer.Option("--lever", help="Crafting orb, essence, alloy, or bone name.")
    ] = None,
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target", help="Target modifier text, family, or 'T1 Spell Damage' (repeatable)."
        ),
    ] = None,
    omen: Annotated[
        list[str] | None,
        typer.Option("--omen", help="Active Ritual/Abyssal Omen modifier (repeatable)."),
    ] = None,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional starting item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Optional starting item Ctrl+C file.")
    ] = None,
    protect_existing: Annotated[
        bool,
        typer.Option(
            "--protect-existing/--no-protect-existing",
            help="Auto-protect existing high-tier mods on --item-text against collateral bricks.",
        ),
    ] = True,
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use reference Patch 0.5.5 prices without network."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Compute exact PoE2 0.5.5 conditional mod-pool hit odds and expected step cost."""

    def _compute() -> dict[str, Any]:
        raw_item = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_craft_odds(
            base=base,
            ilvl=ilvl,
            lever=lever,
            target=target,
            omen=omen,
            item_text=raw_item,
            protect_existing_targets=protect_existing,
            league=league,
            offline_prices=offline_prices,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]Crafting Odds — {data['base_type']} "
            f"(ilvl {data['ilvl']}, {data['assumed_rarity']})[/bold cyan] "
            f"[dim]({data['price_source']})[/dim]"
        )
        table = Table()
        table.add_column("Action", style="bold")
        table.add_column("Hit %", justify="right")
        table.add_column("Step (Ex)", justify="right")
        table.add_column("E[Cost] (Ex)", justify="right")
        table.add_column("Weights (Hit/Pool)", justify="right")
        table.add_column("Notes")
        for ev in data.get("evaluations", [])[:10]:
            ec = (
                f"{ev['expected_cost_to_hit_exalted']:,.1f}"
                if ev.get("expected_cost_to_hit_exalted") is not None
                else "-"
            )
            sc = (
                f"{ev['step_cost_exalted']:,.2f}"
                if ev.get("step_cost_exalted") is not None
                else "-"
            )
            table.add_row(
                ev["action_label"],
                f"{ev['hit_probability'] * 100:.2f}%",
                sc,
                ec,
                f"{ev['target_weight']}/{ev['eligible_pool_weight']}",
                str(ev.get("notes") or ""),
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


def _render_craft_plan(data: dict[str, Any]) -> None:
    div_s = (
        f" (~{data['expected_cost_divine']:.2f} Div)"
        if data.get("expected_cost_divine") is not None
        else ""
    )
    solver_tag = " [Hypergraph SSP v2]" if data.get("solver") == "hypergraph_ssp_v2" else ""
    console.print(
        f"[bold cyan]Crafting Plan{solver_tag} — {data['base_type']} "
        f"(ilvl {data['item_level']})[/bold cyan] "
        f"[dim]({data.get('price_source')})[/dim]"
    )
    console.print(f"  Targets       : {', '.join(data['target_descriptions'])}")
    jp_credit = data.get("expected_jackpot_credit_exalted") or 0.0
    jp_note = (
        f" (gross={data['gross_expected_cost_exalted']:,.1f} Ex, "
        f"jackpot=-{jp_credit:,.1f} Ex)"
        if jp_credit > 0
        else ""
    )
    console.print(
        f"  Expected Cost : "
        f"[bold green]{data['expected_cost_exalted']:,.1f} Ex[/bold green]{div_s}{jp_note} "
        f"(p50={data['p50_cost_exalted']:,.1f} Ex | "
        f"p80={data['p80_cost_exalted']:,.1f} Ex | "
        f"p95={data['p95_cost_exalted']:,.1f} Ex)"
    )
    profiles = data.get("profiles")
    if isinstance(profiles, dict) and profiles:
        ptbl = Table(title="Risk & Ergonomics Profiles")
        ptbl.add_column("Profile", style="bold")
        ptbl.add_column("Net EV (Ex)", justify="right")
        ptbl.add_column("P50 / P80 / P95 (Ex)", justify="right")
        ptbl.add_column("Clicks", justify="right")
        ptbl.add_column("Restarts", justify="right")
        ptbl.add_column("P(succ)/base", justify="right")
        for pname in ("optimal_ev", "safe_steady", "low_click"):
            prof = profiles.get(pname)
            if not prof:
                continue
            ptbl.add_row(
                pname,
                f"{prof['expected_cost_ex']:,.1f}",
                f"{prof['p50_ex']:,.0f} / {prof['p80_ex']:,.0f} / {prof['p95_ex']:,.0f}",
                f"{prof['expected_clicks']:,.1f}",
                f"{prof['expected_restarts']:,.1f}",
                f"{prof['success_probability_per_base'] * 100:.2f}%",
            )
        console.print(ptbl)
    for st in data.get("policy_steps", []):
        prob_pct = st["transition_probability"] * 100
        console.print(
            f"  Step {st['step_index']}: When [{st['when_state']}] -> "
            f"[bold]{st['recommended_action']}[/bold] "
            f"(cost={st['step_cost_exalted']:.2f} Ex, p={prob_pct:.2f}%)"
        )
    for jp in data.get("jackpots") or []:
        console.print(
            f"  [magenta]Jackpot:[/magenta] {jp['label']} "
            f"(resale={jp['resale_ex']:,.1f} Ex [{jp['pricing_source']}], "
            f"p={jp['hit_probability_per_base'] * 100:.2f}%/base, "
            f"E[credit]={jp['expected_credit_ex']:,.1f} Ex)"
        )
    tvc = data.get("trade_vs_craft")
    if tvc:
        rec_up = tvc["recommendation"].upper()
        console.print(f"  [bold yellow]Verdict ({rec_up}):[/bold yellow] {tvc['rationale']}")


@craft_app.command("plan")
def craft_plan_cmd(
    base: Annotated[
        str | None,
        typer.Option(
            "--base",
            help="PoE2 base item name or class slug (optional w/ --auto-target-slot).",
        ),
    ] = None,
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target",
            "--want",
            help="Conjunctive target modifier text, family, or 'T1 ...' (repeatable).",
        ),
    ] = None,
    flex: Annotated[
        list[str] | None,
        typer.Option(
            "--flex",
            help=(
                "Disjunctive M-of-N flex target, e.g. "
                "'2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance' (repeatable)."
            ),
        ),
    ] = None,
    jackpot: Annotated[
        list[str] | None,
        typer.Option(
            "--jackpot",
            help=(
                "Alternative jackpot hit with optional resale Ex, "
                "e.g. 'T1 Chaos Resistance:150' (repeatable)."
            ),
        ),
    ] = None,
    v2: Annotated[
        bool,
        typer.Option(
            "--v2",
            help="Use Hypergraph SSP v2 solver with optimal_ev / safe_steady / low_click profiles.",
        ),
    ] = False,
    auto_target_slot: Annotated[
        str | None,
        typer.Option(
            "--auto-target-slot",
            help="Derive crafting targets & base automatically from loaded PoB2 slot stat weights.",
        ),
    ] = None,
    pob_slot: Annotated[
        str, typer.Option("--pob-slot", help="Loaded PoB2 build slot for --auto-target-slot.")
    ] = "main",
    max_targets: Annotated[
        int, typer.Option("--max-targets", help="Max auto-derived targets (1..3).")
    ] = 2,
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level.")] = 82,
    buy_exalted: Annotated[
        float | None,
        typer.Option(
            "--buy-exalted", help="Market buy price in Exalted for buy-vs-craft comparison."
        ),
    ] = None,
    base_cost_exalted: Annotated[
        float,
        typer.Option(
            "--base-cost-exalted",
            "--base-cost",
            help="Cost of each clean/fractured starting base in Exalted.",
        ),
    ] = 0.0,
    sims: Annotated[
        int,
        typer.Option("--sims", help="Monte Carlo trial count for p50/p80/p95 cost percentiles."),
    ] = 3000,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional starting item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None,
        typer.Option("--file", "--item-file", help="Optional starting item Ctrl+C file."),
    ] = None,
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use reference Patch 0.5.5 prices without network."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Solve PoE2 0.5.5 crafting policy (v1 MDP or Hypergraph SSP v2 with --flex/--jackpot)."""

    def _compute() -> dict[str, Any]:
        raw_item = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_craft_plan(
            base=base,
            ilvl=ilvl,
            target=target,
            flex=flex,
            jackpot=jackpot,
            v2=v2,
            buy_exalted=buy_exalted,
            sims=sims,
            base_cost_exalted=base_cost_exalted,
            item_text=raw_item,
            league=league,
            offline_prices=offline_prices,
            auto_target_slot=auto_target_slot,
            pob_slot=pob_slot,
            max_targets=max_targets,
        )

    _run_cli(json_output, _compute, _render_craft_plan)


@craft_app.command("plan-v2")
def craft_plan_v2_cmd(
    base: Annotated[
        str,
        typer.Option("--base", help="PoE2 base item name or class slug."),
    ],
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--want",
            "--target",
            help="Conjunctive target modifier text, family, or 'T1 ...' (repeatable).",
        ),
    ] = None,
    flex: Annotated[
        list[str] | None,
        typer.Option(
            "--flex",
            help=(
                "Disjunctive M-of-N flex target, e.g. "
                "'2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance' (repeatable)."
            ),
        ),
    ] = None,
    jackpot: Annotated[
        list[str] | None,
        typer.Option(
            "--jackpot",
            help=(
                "Alternative jackpot hit with optional resale Ex, "
                "e.g. 'T1 Chaos Resistance:150' (repeatable)."
            ),
        ),
    ] = None,
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level.")] = 82,
    buy_exalted: Annotated[
        float | None,
        typer.Option(
            "--buy-exalted", help="Market buy price in Exalted for buy-vs-craft comparison."
        ),
    ] = None,
    base_cost_exalted: Annotated[
        float,
        typer.Option(
            "--base-cost-exalted",
            "--base-cost",
            help="Cost of each clean starting base in Exalted.",
        ),
    ] = 0.0,
    sims: Annotated[
        int,
        typer.Option("--sims", help="Monte Carlo trial count for p50/p80/p95 cost percentiles."),
    ] = 3000,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional starting item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None,
        typer.Option("--file", "--item-file", help="Optional starting item Ctrl+C file."),
    ] = None,
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use reference Patch 0.5.5 prices without network."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Hypergraph SSP v2 crafting planner: --want, --flex M-of-N, --jackpot, and 3 risk profiles."""

    def _compute() -> dict[str, Any]:
        raw_item = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_craft_plan(
            base=base,
            ilvl=ilvl,
            target=target,
            flex=flex,
            jackpot=jackpot,
            v2=True,
            buy_exalted=buy_exalted,
            sims=sims,
            base_cost_exalted=base_cost_exalted,
            item_text=raw_item,
            league=league,
            offline_prices=offline_prices,
        )

    _run_cli(json_output, _compute, _render_craft_plan)


@craft_app.command("profit")
def craft_profit_cmd(
    budget: Annotated[
        str,
        typer.Option("--budget", help="Budget tier filter: all, low (<5d), mid (5-40d), or high."),
    ] = "all",
    max_divine: Annotated[
        float | None,
        typer.Option("--max-divine", help="Optional maximum expected craft cost in Divines."),
    ] = None,
    live_trade: Annotated[
        bool,
        typer.Option(
            "--live-trade/--no-live-trade",
            help="Query live trade2 Instant Buyout (securable) exit & base quotes.",
        ),
    ] = True,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use offline Patch 0.5.5 reference quotes."),
    ] = False,
    max_trade_queries: Annotated[
        int, typer.Option("--max-trade-queries", help="Max paced live trade2 queries per scan.")
    ] = 8,
    sims: Annotated[
        int, typer.Option("--sims", help="Monte Carlo trial count for p50/p80/p95 drawdowns.")
    ] = 3000,
    full: Annotated[
        bool,
        typer.Option(
            "--full",
            help="Include per-step execution playbooks, market quotes, and trade URLs.",
        ),
    ] = False,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Scan & rank profitable PoE2 0.5.5 crafts (slim default; pass --full for playbooks)."""

    def _compute() -> dict[str, Any]:
        effective_full = bool(full or get_output_controls().full)
        return execute_scan_craft_profit(
            budget=budget,
            max_budget_divine=max_divine,
            live_trade=live_trade,
            offline_prices=offline_prices,
            max_trade_queries=max_trade_queries,
            sims=sims,
            league=league,
            full=effective_full,
        )

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=(
                f"Profitable Crafts — {data['league']} "
                f"(1 Div = {data['divine_rate_ex']:.1f} Ex | "
                f"profitable={data['profitable_count']}/{data['total_recipes_evaluated']})"
            )
        )
        table.add_column("#", justify="right", style="dim")
        table.add_column("Tier", style="cyan")
        table.add_column("Craft", style="bold")
        table.add_column("Cost (Div)", justify="right")
        table.add_column("Exit (Div)", justify="right")
        table.add_column("Net (Div)", justify="right", style="green")
        table.add_column("ROI %", justify="right")
        table.add_column("Comp")
        for ev in data.get("evaluations", []):
            table.add_row(
                str(ev["rank"]),
                str(ev["budget_tier"]),
                str(ev["name"])[:54],
                f"{ev['expected_cost_divine']:.2f}",
                f"{ev['exit_price_divine']:.2f}",
                f"{ev['profit_divine']:+.2f}",
                f"{ev['expected_roi_pct']:+.1f}%",
                str(ev.get("competition_level") or "-"),
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@craft_app.command("next")
def craft_next_cmd(
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target",
            "--want",
            help="Conjunctive target modifier text, family, or 'T1 ...' (repeatable).",
        ),
    ] = None,
    flex: Annotated[
        list[str] | None,
        typer.Option(
            "--flex",
            help=(
                "Disjunctive M-of-N flex target, e.g. "
                "'2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance' (repeatable)."
            ),
        ),
    ] = None,
    jackpot: Annotated[
        list[str] | None,
        typer.Option(
            "--jackpot",
            help=(
                "Alternative jackpot hit with optional resale Ex, "
                "e.g. 'T1 Chaos Resistance:150' (repeatable)."
            ),
        ),
    ] = None,
    v2: Annotated[
        bool,
        typer.Option("--v2", help="Force Hypergraph SSP v2 solver for continue-vs-restart EV."),
    ] = False,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Half-crafted item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None,
        typer.Option("--file", "--item-file", help="Path to half-crafted item Ctrl+C file."),
    ] = None,
    buy_exalted: Annotated[
        float | None,
        typer.Option("--buy-exalted", help="Market buy price in Exalted for stop-loss comparison."),
    ] = None,
    base_cost_exalted: Annotated[
        float | None,
        typer.Option(
            "--base-cost-exalted",
            "--base-cost",
            help="Replacement base cost in Exalted.",
        ),
    ] = None,
    protect_existing: Annotated[
        bool,
        typer.Option(
            "--protect-existing/--no-protect-existing",
            help="Penalize actions that risk removing already-hit target mods.",
        ),
    ] = True,
    max_options: Annotated[
        int, typer.Option("--max-options", help="Maximum candidate actions to return.")
    ] = 8,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use reference Patch 0.5.5 prices without network."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Recommend optimal next orb/omen and exact continue-vs-restart stop-loss EV."""

    def _compute() -> dict[str, Any]:
        raw = _read_item_input(file_path=file_path, text=item_text)
        assert raw is not None
        return execute_craft_next(
            item_text=raw,
            target=target,
            flex=flex,
            jackpot=jackpot,
            v2=v2,
            buy_exalted=buy_exalted,
            base_cost_exalted=base_cost_exalted,
            protect_existing=protect_existing,
            max_options=max_options,
            league=league,
            offline_prices=offline_prices,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]Craft Next — {data['base_type']} "
            f"(ilvl {data['item_level']}, {data['rarity']})[/bold cyan] "
            f"verdict=[bold yellow]{data['stop_loss_verdict']}[/bold yellow]"
        )
        console.print(
            f"  Slots: {data['prefix_count']}/{data['max_prefixes']}P "
            f"{data['suffix_count']}/{data['max_suffixes']}S | "
            f"Hit={len(data['matched_targets'])} Missing={len(data['missing_targets'])}"
        )
        cont_ev = data.get("continue_ev_ex")
        rest_ev = data.get("restart_ev_ex")
        if cont_ev is not None and rest_ev is not None:
            console.print(
                f"  Stop-Loss EV: continue=[bold]{cont_ev:,.1f} Ex[/bold] vs "
                f"restart=[bold]{rest_ev:,.1f} Ex[/bold] "
                f"(savings={rest_ev - cont_ev:+.1f} Ex)"
            )
        if data.get("sell_jackpot_ev_ex") is not None:
            console.print(
                f"  [magenta]Sell-Jackpot EV:[/magenta] {data['sell_jackpot_ev_ex']:,.1f} Ex "
                f"(recommended={data.get('sell_jackpot_recommended')})"
            )
        rec = data.get("recommended_option")
        if rec:
            console.print(
                f"  [green]Best next:[/green] {rec['action_label']} "
                f"(cost={rec['action_cost_ex']:.2f} Ex, p={rec['hit_probability'] * 100:.2f}%, "
                f"brick={rec['collateral_brick_prob'] * 100:.1f}%)"
            )
        if data.get("stop_loss_rationale"):
            console.print(f"  Rationale: {data['stop_loss_rationale']}")

    _run_cli(json_output, _compute, _render)


@craft_app.command("sweetspot")
def craft_sweetspot_cmd(
    base: Annotated[str, typer.Option("--base", help="PoE2 base item name or class slug.")],
    target: Annotated[
        list[str],
        typer.Option("--target", help="Target modifier text, family, or 'T1 ...' (repeatable)."),
    ],
    lever: Annotated[
        str,
        typer.Option(
            "--lever", help="Orb/lever to evaluate (e.g. 'Exalted Orb', 'Perfect Exalted Orb')."
        ),
    ] = "Exalted Orb",
    min_ilvl: Annotated[int, typer.Option("--min-ilvl", help="Minimum ilvl to consider.")] = 1,
    max_ilvl: Annotated[int, typer.Option("--max-ilvl", help="Maximum ilvl to consider.")] = 84,
    json_output: JsonOpt = False,
) -> None:
    """Find the optimal item level (ilvl) unlocking target mods with minimal pool dilution."""

    def _compute() -> dict[str, Any]:
        return execute_craft_sweetspot(
            base=base,
            target=target,
            lever=lever,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]Craft Sweetspot — {data['base_type']}[/bold cyan] ({data['lever_name']})"
        )
        console.print(
            f"  Optimal ilvl : [bold green]{data['optimal_ilvl']}[/bold green] "
            f"(unlock={data['unlock_ilvl']}, p={data['optimal_hit_probability_pct']:.2f}%, "
            f"~{data['optimal_expected_attempts']:.1f} tries)"
        )
        console.print(
            f"  vs ilvl 82   : {data['improvement_vs_ilvl82_pct']:+.1f}% | "
            f"vs ilvl 84: {data['improvement_vs_ilvl84_pct']:+.1f}%"
        )
        for trap in (data.get("dilution_traps_avoided") or [])[:5]:
            console.print(
                f"  Avoids ilvl {trap['unlock_ilvl']}+ dilution: {trap['family_id']} "
                f"(w={trap['avoided_weight']})"
            )

    _run_cli(json_output, _compute, _render)


@craft_app.command("omens")
def craft_omens_cmd(
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option(
            "--offline-prices/--live-prices",
            help="Use offline Patch 0.5.5 reference prices (default) or fetch live quotes.",
        ),
    ] = True,
    include_legacy: Annotated[
        bool,
        typer.Option("--include-legacy/--active-only", help="Include legacy/removed omens."),
    ] = True,
    json_output: JsonOpt = False,
) -> None:
    """List every Patch 0.5.5 crafting Omen with modeled/unmodeled status, reason, and price."""

    def _compute() -> dict[str, Any]:
        return execute_craft_omens(
            league=league,
            offline_prices=offline_prices,
            include_legacy=include_legacy,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]PoE2 {data['patch']} Crafting Omens[/bold cyan] "
            f"({data['modeled_count']} modeled / {data['unmodeled_count']} unmodeled, "
            f"{data['price_source']})"
        )
        table = Table()
        table.add_column("Omen", style="bold")
        table.add_column("Modeled")
        table.add_column("Price (Ex)", justify="right")
        table.add_column("Reason / Operators")
        for row in data.get("omens") or []:
            px = f"{row['price_exalted']:,.2f}" if row.get("price_exalted") is not None else "-"
            status = "[green]yes[/green]" if row["modeled"] else "[dim]no[/dim]"
            table.add_row(row["name"], status, px, str(row.get("reason") or ""))
        console.print(table)

    _run_cli(json_output, _compute, _render)
