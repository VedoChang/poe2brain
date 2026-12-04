# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer
from rich.table import Table

from poe2brain.cli.common import JsonOpt, _read_item_input, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.knowledge.relic import RelicToolMode
from poe2brain.knowledge.tablet import TabletBudget, TabletToolMode
from poe2brain.mcp_server import (
    execute_inspect_ascendancy,
    execute_meta_ladder,
    execute_relic_plan,
    execute_tablet_plan,
    execute_waystone_regex,
    get_knowledge_service,
)

wiki_app = typer.Typer(
    help="Pillar 1: PoE2 0.5.5 game knowledge, mechanics, gems, bases, uniques, augments.",
    no_args_is_help=True,
)


@wiki_app.command("search")
def wiki_search_cmd(
    query: Annotated[str, typer.Argument(help="Search query across PoE2 0.5.5 gamedata.")],
    category: Annotated[
        str | None,
        typer.Option(
            "--category",
            "-c",
            help="Filter category (mechanic, keyword, gem, unique, base, augment, lever).",
        ),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max results to return.")] = 12,
    json_output: JsonOpt = False,
) -> None:
    """FTS5 + exact search across PoE2 mechanics, keywords, gems, uniques, bases, and levers."""

    def _compute() -> dict[str, Any]:
        records = get_knowledge_service().search(query, category=category, limit=limit)
        return {
            "query": query,
            "category": category,
            "count": len(records),
            "results": [r.model_dump(mode="json") for r in records],
        }

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=f"PoE2 Knowledge Search: {query!r} ({data['count']} hits)")
        table.add_column("Kind", style="cyan")
        table.add_column("Title", style="bold")
        table.add_column("Summary")
        for row in data["results"]:
            table.add_row(str(row["kind"]), str(row["title"]), str(row["summary"])[:120])
        console.print(table)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("mechanic")
def wiki_mechanic_cmd(
    topic: Annotated[
        str,
        typer.Argument(
            help="Mechanic topic or abbreviation (e.g. conversion, block, CI, ES, support)."
        ),
    ],
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max facts/keywords to return.")] = 4,
    compact: Annotated[
        bool,
        typer.Option("--compact", help="Omit verbose keyword popups and duplicate trap warnings."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Explain a PoE2 0.5.5 mechanic with anti-hallucination trap warnings and exact formulas."""

    def _compute() -> dict[str, Any]:
        return (
            get_knowledge_service()
            .explain_mechanic(topic, limit=limit, compact=compact)
            .model_dump(mode="json")
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(f"[bold cyan]PoE2 0.5.5 Mechanic:[/bold cyan] {topic}")
        for f in data.get("facts", []):
            console.print(f"\n[bold]{f['title']}[/bold] ({f['slug']})")
            console.print(f"  [red]PoE1/0.1 Trap :[/red] {f['poe1_trap']}")
            console.print(f"  [green]0.5.5 Rule    :[/green] {f['poe2_live_rule']}")
            if f.get("formula_expr"):
                console.print(f"  [cyan]Formula       :[/cyan] {f['formula_expr']}")
        for kw in data.get("keywords", [])[:3]:
            console.print(f"\n[dim][Keyword] {kw['term']}: {kw['definition']}[/dim]")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("gem")
def wiki_gem_cmd(
    name: Annotated[
        str, typer.Argument(help="Active, Spirit, Meta, Support, or Lineage Support gem name.")
    ],
    json_output: JsonOpt = False,
) -> None:
    """Inspect a PoE2 gem, tiered support variants (I/II/III), and Lineage 1-per-char limits."""

    def _compute() -> dict[str, Any]:
        return get_knowledge_service().inspect_gem(name).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        limit_str = (
            f"max {data['max_copies_per_char']}/char"
            if data.get("max_copies_per_char")
            else "unlimited across skills"
        )
        console.print(f"[bold cyan]{data['name']}[/bold cyan] [{data['gem_kind']}] ({limit_str})")
        if data.get("spirit_cost"):
            console.print(f"  Spirit Cost: {data['spirit_cost']}")
        if data.get("tags"):
            console.print(f"  Tags       : {', '.join(data['tags'])}")
        for ln in data.get("stat_lines", [])[:8]:
            console.print(f"  • {ln}")
        for w in data.get("warnings", []):
            console.print(f"  [yellow]Warning:[/yellow] {w}")
        for bn in data.get("bottlenecks", []):
            console.print(f"  [magenta]Bottleneck:[/magenta] {bn}")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("base")
def wiki_base_cmd(
    name: Annotated[str, typer.Argument(help="PoE2 base item name or class slug.")],
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level for T1 affix pool check.")] = 82,
    json_output: JsonOpt = False,
) -> None:
    """Inspect a PoE2 base item, implicits, T1 affixes at ilvl, and PoE1/'Expert' trap warnings."""

    def _compute() -> dict[str, Any]:
        return get_knowledge_service().inspect_base_item(name, ilvl=ilvl).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        status = "LIVE 0.5.5" if data.get("is_live_poe2") else "TRAP / INACTIVE"
        slug_val = data.get("poe2db_slug")
        console.print(
            f"[bold cyan]{data['name']}[/bold cyan] "
            f"({data['item_class']} | slug={slug_val} | {status})"
        )
        if data.get("warning"):
            console.print(f"  [yellow]Trap Warning:[/yellow] {data['warning']}")
        if data.get("suggested_bases"):
            console.print(
                f"  [green]Suggested 0.5.5 Bases:[/green] {', '.join(data['suggested_bases'][:6])}"
            )
        for imp in data.get("implicits", []):
            console.print(f"  Implicit: {imp}")
        for side_key, label in (
            ("top_prefixes", "Top T1 Prefixes"),
            ("top_suffixes", "Top T1 Suffixes"),
        ):
            entries = data.get(side_key) or []
            if entries:
                console.print(f"  [bold]{label} @ ilvl {ilvl}:[/bold]")
                for m in entries[:5]:
                    console.print(
                        f"    [T{m['display_tier']}] (ilvl {m['required_level']}, "
                        f"w={m['weight']}) {m['stat_text']}"
                    )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("unique")
def wiki_unique_cmd(
    name: Annotated[str, typer.Argument(help="PoE2 Unique item name.")],
    json_output: JsonOpt = False,
) -> None:
    """Inspect a PoE2 Unique item's base type, implicits, explicits, and chanceability."""

    def _compute() -> dict[str, Any]:
        return get_knowledge_service().inspect_unique(name).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold magenta]{data['name']}[/bold magenta] — {data['base_type']} "
            f"(chanceable={data.get('is_chanceable')})"
        )
        for imp in data.get("implicits", []):
            console.print(f"  [dim]{imp}[/dim]")
        for exp in data.get("explicits", []):
            console.print(f"  • {exp}")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("augment")
def wiki_augment_cmd(
    query: Annotated[
        str, typer.Argument(help="Rune, Soul Core, Azmeri Idol, or Shaman Bonded query.")
    ],
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max results to return.")] = 8,
    json_output: JsonOpt = False,
) -> None:
    """Inspect Runes, Soul Cores, Idols, Shaman Bonded effects, and Verisium/Remnant recipes."""

    def _compute() -> dict[str, Any]:
        svc = get_knowledge_service()
        augments = svc.inspect_augment(query, limit=limit)
        recipes = svc.search_runeforge(query, limit=limit)
        return {
            "query": query,
            "augments": [a.model_dump(mode="json") for a in augments],
            "runeforge_recipes": [r.model_dump(mode="json") for r in recipes],
        }

    def _render(data: dict[str, Any]) -> None:
        for aug in data.get("augments", []):
            overw = aug.get("can_overwrite_in_socket")
            console.print(f"[bold cyan]{aug['name']}[/bold cyan] (overwritable={overw})")
            for k, v in (aug.get("slot_effects") or {}).items():
                console.print(f"  [{k}] {', '.join(v) if isinstance(v, list) else v}")
            for k, v in (aug.get("shaman_bonded_effects") or {}).items():
                console.print(f"  [Bonded {k}] {', '.join(v) if isinstance(v, list) else v}")
        for rec in data.get("runeforge_recipes", [])[:5]:
            console.print(f"[green][Runeforge][/green] {rec['output_item']} ({rec['category']})")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("runeforge")
def wiki_runeforge_cmd(
    query: Annotated[str, typer.Argument(help="Verisium Anvil or Kalguuran Remnant recipe query.")],
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max recipes to return.")] = 12,
    json_output: JsonOpt = False,
) -> None:
    """Search Patch 0.5 Verisium Anvil base transforms and Kalguuran Remnant rune recipes."""

    def _compute() -> dict[str, Any]:
        recipes = get_knowledge_service().search_runeforge(query, limit=limit)
        return {
            "query": query,
            "count": len(recipes),
            "recipes": [r.model_dump(mode="json") for r in recipes],
        }

    def _render(data: dict[str, Any]) -> None:
        for rec in data.get("recipes", []):
            console.print(
                f"[bold cyan]{rec['output_item']}[/bold cyan] "
                f"({rec['category']}): {rec.get('inputs')}"
            )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("ascendancy")
def wiki_ascendancy_cmd(
    name_or_class: Annotated[
        str | None,
        typer.Argument(
            help="Ascendancy or base class name (omit to list all 23 PoE2 0.5.5 Ascendancies)."
        ),
    ] = None,
    class_filter: Annotated[
        str | None,
        typer.Option("--class", "-c", help="Optional base class filter when listing Ascendancies."),
    ] = None,
    blind: Annotated[
        bool,
        typer.Option(
            "--blind",
            help="Day-0 blinded mode: strip curated post-launch summaries and meta archetypes.",
        ),
    ] = False,
    diff_from: Annotated[
        str | None,
        typer.Option(
            "--diff-from",
            help="Previous TreeData version (e.g. '0_4') for exact notable patch diffs.",
        ),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """List 23 PoE2 0.5.5 Ascendancies or inspect notables, prereqs, choices, and diffs."""

    def _compute() -> dict[str, Any]:
        return execute_inspect_ascendancy(
            name_or_class=name_or_class,
            class_filter=class_filter,
            blind=blind,
            diff_from=diff_from,
        )

    def _render(data: dict[str, Any]) -> None:
        if data.get("mode") == "list":
            table = Table(title=f"PoE2 {data.get('patch')} Ascendancies ({data['count']})")
            table.add_column("Class", style="cyan")
            table.add_column("Ascendancy", style="bold")
            table.add_column("Summary")
            for asc in data.get("ascendancies", []):
                summary_txt = str(asc.get("archetype_summary") or asc.get("summary") or "")
                table.add_row(
                    str(asc.get("class_name")),
                    str(asc.get("name")),
                    summary_txt[:96],
                )
            console.print(table)
            return

        for asc in data.get("ascendancies", []):
            console.print(
                f"[bold cyan]{asc['name']}[/bold cyan] ({asc['class_name']}) — "
                f"{len(asc.get('notables', []))} notables"
            )
            summary_txt = asc.get("archetype_summary") or asc.get("summary")
            if summary_txt:
                console.print(f"  [dim]{summary_txt}[/dim]")
            for nt in asc.get("notables", []):
                stats_str = "; ".join(nt.get("stats") or [])
                console.print(f"  • [bold]{nt['name']}[/bold]: {stats_str}")
                for opt in nt.get("choice_options") or []:
                    opt_stats = "; ".join(opt.get("stats") or [])
                    console.print(f"      ↳ [cyan]{opt['name']}[/cyan]: {opt_stats}")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("meta")
def wiki_meta_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    top_n: Annotated[
        int, typer.Option("--top-n", help="Top ladder characters to inspect when available.")
    ] = 200,
    no_economy: Annotated[
        bool, typer.Option("--no-economy", help="Skip live chase item demand signal enrichment.")
    ] = False,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Bypass 30-minute ladder telemetry cache.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Show live PoE2 SC/HC/SSF/HCSSF ladder shares, Ascendancy tier rankings, and chase demand."""

    def _compute() -> dict[str, Any]:
        return execute_meta_ladder(
            league=league,
            top_n=top_n,
            include_economy_signals=not no_economy,
            force_refresh=refresh,
        )

    def _render(data: dict[str, Any]) -> None:
        div_s = f" | 1 Div = {data['divine_exalted']:.1f} Ex" if data.get("divine_exalted") else ""
        table = Table(title=f"PoE2 {data['patch']} Ladder Meta — {data['league']}{div_s}")
        table.add_column("#", justify="right", style="dim")
        table.add_column("Tier", style="bold yellow")
        table.add_column("Ascendancy", style="bold cyan")
        table.add_column("Class")
        table.add_column("SC %", justify="right")
        table.add_column("HC %", justify="right")
        table.add_column("SSF %", justify="right")
        table.add_column("Score", justify="right")
        for row in data.get("ascendancy_rankings", [])[:15]:
            table.add_row(
                str(row["rank"]),
                str(row["tier"]),
                str(row["ascendancy_name"]),
                str(row["class_name"]),
                f"{row['sc_share_pct']:.2f}%",
                f"{row['hc_share_pct']:.2f}%",
                f"{row['ssf_share_pct']:.2f}%",
                f"{row['composite_score']:.1f}",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("regex")
def wiki_regex_cmd(
    slot: Annotated[
        str | None,
        typer.Option("--slot", help="Optional persisted PoB2 slot to auto-detect build hazards."),
    ] = None,
    archetype: Annotated[
        list[str] | None,
        typer.Option(
            "--archetype",
            help="Explicit archetype CSV/tags (ci, archmage_mom, leech, crit, hybrid_es_life).",
        ),
    ] = None,
    avoid: Annotated[
        list[str] | None,
        typer.Option("--avoid", help="Waystone mod keywords to treat as bricks (CSV/repeatable)."),
    ] = None,
    want: Annotated[
        list[str] | None,
        typer.Option("--want", help="Desired Waystone juicing keywords (CSV/repeatable)."),
    ] = None,
    tablet_want: Annotated[
        list[str] | None,
        typer.Option(
            "--tablet-want", help="Desired Precursor Tablet mod keywords (CSV/repeatable)."
        ),
    ] = None,
    tablet_preset: Annotated[
        str | None,
        typer.Option(
            "--tablet-preset",
            help=(
                "Tablet preset (expedition_verisium, ritual_nameless, breach_juice, "
                "delirium_splinters, boss_irradiated, abyss_farm, temple_farm)."
            ),
        ),
    ] = None,
    vendor_preset: Annotated[
        str | None,
        typer.Option(
            "--vendor-preset",
            help=(
                "Vendor regex preset (campaign_caster, campaign_attack, campaign_minion, "
                "boots_ms, salvage_sockets)."
            ),
        ),
    ] = None,
    vendor_want: Annotated[
        list[str] | None,
        typer.Option("--vendor-want", help="Custom NPC vendor search tokens (CSV/repeatable)."),
    ] = None,
    relic_preset: Annotated[
        str | None,
        typer.Option(
            "--relic-preset",
            help=(
                "Sekhema Relic preset (sekhema_starter, sekhema_quant_farm, sekhema_speed_carry)."
            ),
        ),
    ] = None,
    relic_want: Annotated[
        list[str] | None,
        typer.Option("--relic-want", help="Custom Sekhema Relic mod keywords (CSV/repeatable)."),
    ] = None,
    stash_want: Annotated[
        list[str] | None,
        typer.Option(
            "--stash-want",
            help="General PoE2 stash/vendor/crafting desired mod/base keywords (CSV/repeatable).",
        ),
    ] = None,
    stash_avoid: Annotated[
        list[str] | None,
        typer.Option(
            "--stash-avoid",
            help="General PoE2 stash/vendor/crafting unwanted mod keywords to exclude (CSV).",
        ),
    ] = None,
    stash_base: Annotated[
        str | None,
        typer.Option(
            "--stash-base",
            help="Optional item base/class filter for --stash-want (e.g. Boots, Wands, Bows).",
        ),
    ] = None,
    min_waystone_drop: Annotated[
        int, typer.Option("--min-waystone-drop", help="Minimum +Waystone Drop Chance %.")
    ] = 120,
    min_pack_size: Annotated[
        int | None, typer.Option("--min-pack-size", help="Minimum +Pack Size % (or omit).")
    ] = 20,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional Waystone Ctrl+C text to inspect.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Optional Waystone Ctrl+C file to inspect.")
    ] = None,
    include_dangerous: Annotated[
        bool, typer.Option("--include-dangerous", help="Include dangerous non-brick mods in regex.")
    ] = False,
    max_chars: Annotated[
        int, typer.Option("--max-chars", help="Maximum PoE2 Stash Search regex length (<= 50).")
    ] = 50,
    json_output: JsonOpt = False,
) -> None:
    """Compile <=50-char PoE2 Waystone, Tablet, Vendor Shopping & Sekhema Relic regexes."""

    def _compute() -> dict[str, Any]:
        raw_ws = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_waystone_regex(
            slot=slot,
            archetypes=archetype,
            avoid_keywords=avoid,
            want_keywords=want,
            tablet_want_keywords=tablet_want,
            tablet_preset=tablet_preset,
            vendor_preset=vendor_preset,
            vendor_want_keywords=vendor_want,
            relic_preset=relic_preset,
            relic_want_keywords=relic_want,
            stash_want_keywords=stash_want,
            stash_avoid_keywords=stash_avoid,
            stash_base_group=stash_base,
            min_waystone_drop_pct=min_waystone_drop,
            min_pack_size_pct=min_pack_size,
            item_text=raw_ws,
            include_dangerous=include_dangerous,
            max_chars=max_chars,
        )

    def _render(data: dict[str, Any]) -> None:
        arch_s = ", ".join(data.get("detected_archetypes") or []) or "default_mapper"
        console.print(f"[bold cyan]PoE2 0.5.5 Stash Regex Plan[/bold cyan] (archetypes: {arch_s})")
        for key, label in (
            ("custom_stash_regex", "Custom Stash"),
            ("vendor_regex", "Vendor Shopping"),
            ("tablet_regex", "Tablet Rolling"),
            ("relic_regex", "Sekhema Relics"),
            ("juicing_regex", "Waystone Juicing"),
            ("safe_runnable_regex", "Safe Runnable"),
            ("brick_regex", "Brick Highlight"),
        ):
            rx = data.get(key)
            if not rx:
                continue
            console.print(
                f"  [bold]{label:<17}[/bold]: [green]{rx['regex']}[/green] "
                f"({rx['char_length']}/{rx['max_chars']} chars)"
            )
        if data.get("item_check"):
            ic = data["item_check"]
            verdict = "[red]BRICK[/red]" if ic["is_brick"] else "[green]SAFE[/green]"
            console.print(
                f"  Item Check       : {ic['waystone_name']} -> {verdict} "
                f"(revives={ic['revives_available']})"
            )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("tablet")
def wiki_tablet_cmd(
    mode: Annotated[
        TabletToolMode,
        typer.Option("--mode", "-m", help="Mode: plan, inspect, or regex."),
    ] = "plan",
    goal: Annotated[
        str,
        typer.Option(
            "--goal",
            "-g",
            help=(
                "Farming goal for plan mode (currency, breach, delirium, expedition, "
                "ritual, boss_rush, abyss, temple, xp, ssf)."
            ),
        ),
    ] = "currency",
    slots: Annotated[int, typer.Option("--slots", help="Map Device tablet slots (1-3).")] = 3,
    budget: Annotated[
        TabletBudget, typer.Option("--budget", help="Budget tier: starter, mid, or juice.")
    ] = "mid",
    avoid_mechanics: Annotated[
        list[str] | None,
        typer.Option("--avoid-mechanic", help="Mechanics to exclude from plan (CSV/repeatable)."),
    ] = None,
    tablet: Annotated[
        str | None,
        typer.Option(
            "--tablet", "-t", help="Tablet base/alias for inspect mode (e.g. breach, 裂隙)."
        ),
    ] = None,
    tablets: Annotated[
        list[str] | None,
        typer.Option("--tablets", help="Tablet bases for regex mode (CSV/repeatable)."),
    ] = None,
    want: Annotated[
        list[str] | None,
        typer.Option("--want", help="Desired tablet mod keywords for regex mode (CSV/repeatable)."),
    ] = None,
    avoid: Annotated[
        list[str] | None,
        typer.Option(
            "--avoid", help="Unwanted tablet mod keywords for regex mode (CSV/repeatable)."
        ),
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset", help="Named tablet regex preset (e.g. breach_juice, ritual_nameless)."
        ),
    ] = None,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional Tablet Ctrl+C text for inspect.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Optional Tablet Ctrl+C file for inspect.")
    ] = None,
    max_chars: Annotated[
        int, typer.Option("--max-chars", help="Maximum PoE2 Stash Search regex length (<= 50).")
    ] = 50,
    json_output: JsonOpt = False,
) -> None:
    """Plan, inspect, or compile <=50-char stash regexes for PoE2 0.5.5 Precursor Tablets."""

    def _compute() -> dict[str, Any]:
        raw_tab = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_tablet_plan(
            mode=mode,
            goal=goal,
            slots=slots,
            budget=budget,
            avoid_mechanics=avoid_mechanics,
            tablet=tablet,
            item_text=raw_tab,
            tablets=tablets,
            want=want,
            avoid=avoid,
            preset=preset,
            max_chars=max_chars,
        )

    def _render(data: dict[str, Any]) -> None:
        if "slots" in data:
            console.print(
                f"[bold cyan]PoE2 0.5.5 Tablet Plan[/bold cyan] "
                f"(goal={data['goal']}, slots={data['effective_slots']}, budget={data['budget']})"
            )
            for slot_row in data["slots"]:
                console.print(
                    f"  Slot {slot_row['slot']}: [bold]{slot_row['tablet_base']}[/bold] "
                    f"— {slot_row['role']} "
                    f"(1P+1S hit={slot_row['combined_1p1s_probability_pct']:.1f}%)"
                )
            rx = data.get("stash_regex")
            if rx:
                console.print(
                    f"  [bold]Stash Regex[/bold]: [green]{rx['regex']}[/green] "
                    f"({rx['char_length']}/{rx['max_chars']} chars)"
                )
        elif "want_regex" in data:
            rx = data["want_regex"]
            console.print(
                f"[bold cyan]Tablet Stash Regex[/bold cyan]: [green]{rx['regex']}[/green] "
                f"({rx['char_length']}/{rx['max_chars']} chars)"
            )
            if data.get("avoid_regex"):
                av = data["avoid_regex"]
                console.print(
                    f"  [bold]Avoid Regex[/bold]: [yellow]{av['regex']}[/yellow] "
                    f"({av['char_length']}/{av['max_chars']} chars)"
                )
        else:
            p_cnt = len(data.get("prefixes", []))
            s_cnt = len(data.get("suffixes", []))
            console.print(
                f"[bold cyan]{data.get('tablet_base', 'Tablet')}[/bold cyan] "
                f"({p_cnt} prefixes, {s_cnt} suffixes)"
            )
            ev = data.get("item_evaluation")
            if ev:
                console.print(
                    f"  Verdict: [bold]{ev['verdict']}[/bold] "
                    f"(matched={len(ev.get('matched_mods', []))})"
                )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("relic")
def wiki_relic_cmd(
    mode: Annotated[
        RelicToolMode, typer.Option("--mode", "-m", help="Mode: plan, pack, or inspect.")
    ] = "plan",
    goal: Annotated[
        str,
        typer.Option(
            "--goal",
            "-g",
            help="Sekhema goal: honour_cap, boss_carry, quant_farm, speed_run, balanced.",
        ),
    ] = "honour_cap",
    altar: Annotated[
        str, typer.Option("--altar", help="Altar preset: full (6x4), floor2 (4x4), starter (4x3).")
    ] = "full",
    cols: Annotated[int | None, typer.Option("--cols", help="Custom altar columns.")] = None,
    rows: Annotated[int | None, typer.Option("--rows", help="Custom altar rows.")] = None,
    honour_res_cap: Annotated[
        float, typer.Option("--honour-res-cap", help="Honour Resistance cap % (default 75).")
    ] = 75.0,
    relic: Annotated[
        str | None,
        typer.Option("--relic", "-r", help="Relic base/alias for inspect mode (e.g. urn, 古瓮)."),
    ] = None,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Multi-relic Ctrl+C text for pack mode.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Multi-relic Ctrl+C file for pack mode.")
    ] = None,
    max_chars: Annotated[
        int, typer.Option("--max-chars", help="Max PoE2 Stash Search regex length (<= 50).")
    ] = 50,
    json_output: JsonOpt = False,
) -> None:
    """Plan, exact-pack (2D altar grid), or inspect Sekhema Relics + <=50c stash regex."""

    def _compute() -> dict[str, Any]:
        raw_txt = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_relic_plan(
            mode=mode,
            goal=goal,
            altar=altar,
            cols=cols,
            rows=rows,
            honour_res_cap=honour_res_cap,
            item_text=raw_txt,
            relic=relic,
            max_chars=max_chars,
        )

    def _render(data: dict[str, Any]) -> None:
        pack = data.get("pack") if "pack" in data else (data if "placed" in data else None)
        if pack:
            tot = pack.get("totals") or {}
            console.print(
                f"[bold cyan]Sekhema Relic Altar ({pack['cols']}x{pack['rows']})[/bold cyan] "
                f"placed={len(pack.get('placed', []))} "
                f"cells={pack['cells_used']}/{pack['cells_total']} "
                f"HR={tot.get('honour_resistance_capped', 0):.0f}% "
                f"MS=+{tot.get('movement_speed_pct', 0):.0f}% "
                f"Quant=+{tot.get('relic_quantity_pct', 0):.0f}%"
            )
            for row_s in pack.get("grid_preview") or []:
                console.print(f"  {row_s}")
            rx = data.get("stash_regex")
            if rx:
                console.print(
                    f"  [bold]Stash Regex[/bold]: [green]{rx['regex']}[/green] "
                    f"({rx['char_length']}/{rx['max_chars']} chars)"
                )
        else:
            console.print(
                f"[bold cyan]{data.get('name', 'Relic')}[/bold cyan] "
                f"({data.get('width')}x{data.get('height')}, "
                f"{len(data.get('prefixes', []))}P / {len(data.get('suffixes', []))}S)"
            )

    _run_cli(json_output, _compute, _render)
