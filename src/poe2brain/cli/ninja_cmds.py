# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Annotated, Any

import typer
from rich.table import Table

from poe2brain.cli.common import (
    BuildLangOpt,
    FullOpt,
    JsonOpt,
    _render_audited_spirit,
    _render_build_stats,
    _run_cli,
    console,
)
from poe2brain.config import DEFAULT_LEAGUE, get_preferred_language
from poe2brain.i18n.resolver import _normalize_locale, is_zh_language
from poe2brain.knowledge.zh_aliases import format_audit_zh
from poe2brain.mcp_server import (
    execute_ninja_character,
    execute_ninja_search,
    execute_ninja_snapshots,
    execute_ninja_sync,
)

ninja_app = typer.Typer(
    help="Pillar 5: PoE Ninja PoE2 builds search, snapshots, and live PoB2 character import.",
    no_args_is_help=True,
)


@ninja_app.command("sync")
def ninja_sync_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    force: Annotated[
        bool,
        typer.Option("--force/--no-force", help="Force re-check remote manifest ignoring TTL."),
    ] = True,
    json_output: JsonOpt = False,
) -> None:
    """Sync the local runtime SQLite BuildStore from the rolling build-index release."""

    def _compute() -> dict[str, Any]:
        return execute_ninja_sync(league=league, force_refresh=force)

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]BuildStore Sync[/bold cyan] ({data['status']}) — "
            f"synced={data['synced_builds']}, total={data['total_store_builds']}"
        )
        console.print(f"  Store      : {data['store_path']}")
        console.print(f"  Manifest   : {data.get('manifest_url') or '-'}")
        console.print(f"  Updated At : {data.get('index_updated_at') or '-'}")
        for note in data.get("notes") or []:
            console.print(f"  [yellow]Note:[/yellow] {note}")

    _run_cli(json_output, _compute, _render)


@ninja_app.command("snapshots")
def ninja_snapshots_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Bypass snapshot telemetry cache.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Show live poe.ninja PoE2 build-index-state & snapshot-versions across SC/HC/SSF/HCSSF."""

    def _compute() -> dict[str, Any]:
        return execute_ninja_snapshots(league=league, force_refresh=refresh)

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=f"poe.ninja PoE2 {data['patch']} Build Snapshots ({data['requested_league']})"
        )
        table.add_column("Mode", style="cyan")
        table.add_column("League", style="bold")
        table.add_column("Indexed", justify="right", style="green")
        table.add_column("Overview Slug")
        table.add_column("Tree")
        table.add_column("Time Machine")
        for mode_key, snap in (data.get("modes") or {}).items():
            tms = snap.get("time_machine_labels") or []
            tm_summary = f"{len(tms)} ({tms[0]}..{tms[-1]})" if len(tms) >= 2 else ", ".join(tms)
            table.add_row(
                mode_key,
                str(snap.get("league_name")),
                f"{snap.get('total_characters', 0):,}",
                str(snap.get("snapshot_name") or "-"),
                str(snap.get("passive_tree") or "-"),
                tm_summary or "-",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@ninja_app.command("search")
def ninja_search_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset",
            help="Intent preset: sleeper, zoom_mapper, league_start, boss_killer, or hc_tank.",
        ),
    ] = None,
    class_name: Annotated[
        str | None,
        typer.Option("--class", help="Base class or Ascendancy filter (supports !Negation)."),
    ] = None,
    ascendancy: Annotated[
        str | None,
        typer.Option("--ascendancy", help="Ascendancy filter (CSV, supports !Negation)."),
    ] = None,
    skill: Annotated[
        str | None,
        typer.Option("--skill", help="Main or active skill gem filter (supports !Negation)."),
    ] = None,
    support: Annotated[
        str | None,
        typer.Option("--support", help="Support or Lineage gem filter (supports !Negation)."),
    ] = None,
    unique: Annotated[
        str | None,
        typer.Option("--unique", help="Equipped Unique filter (CSV, supports !Negation)."),
    ] = None,
    exclude_unique: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude-unique",
            help="Exclude builds equipping these Uniques (CSV/repeatable, e.g. Temporalis).",
        ),
    ] = None,
    max_uniques: Annotated[
        int | None,
        typer.Option("--max-uniques", help="Maximum total equipped Uniques per build."),
    ] = None,
    keystone: Annotated[
        str | None,
        typer.Option("--keystone", help="Allocated Keystone or notable (supports !Negation)."),
    ] = None,
    weapon: Annotated[
        str | None,
        typer.Option("--weapon", help="Weapon/offhand filter (e.g. Quarterstaff, !Bow)."),
    ] = None,
    min_dps: Annotated[
        float | None, typer.Option("--min-dps", help="Minimum Effective DPS floor.")
    ] = None,
    min_ehp: Annotated[
        float | None, typer.Option("--min-ehp", help="Minimum Total EHP floor.")
    ] = None,
    sort_by: Annotated[
        str | None,
        typer.Option(
            "--sort",
            help="Sort metric: dps, ehp, level, es, life, sleeper, or mobility.",
        ),
    ] = None,
    ssf_viable: Annotated[
        bool,
        typer.Option("--ssf-viable", help="Prioritize SSF-achievable low-unique builds first."),
    ] = False,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max build rows to return.")] = 15,
    refresh_live: Annotated[
        int,
        typer.Option(
            "--refresh-live",
            help="Live-refresh top N matched characters via poe.ninja PoB endpoint.",
        ),
    ] = 0,
    include_pob_code: Annotated[
        bool, typer.Option("--include-pob-code", help="Include full eN... PoB2 code per build row.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Search PoE2 Forbidden Rites poe.ninja builds with presets, !negation, and PoB2 metrics."""

    def _compute() -> dict[str, Any]:
        return execute_ninja_search(
            league=league,
            preset=preset,
            class_name=class_name,
            ascendancy=ascendancy,
            skill=skill,
            support_gem=support,
            unique_item=unique,
            exclude_uniques=exclude_unique,
            max_uniques=max_uniques,
            keystone=keystone,
            weapon_type=weapon,
            min_dps=min_dps,
            min_ehp=min_ehp,
            sort_by=sort_by,
            ssf_viable_first=ssf_viable,
            limit=limit,
            refresh_live_top=refresh_live,
            include_pob_code=include_pob_code,
        )

    def _render(data: dict[str, Any]) -> None:
        preset_tag = f" | preset={data['preset']}" if data.get("preset") else ""
        table = Table(
            title=(
                f"poe.ninja Builds — {data['league']} "
                f"(matched {data['matched_builds']}/{data['corpus_total_builds']}"
                f"{preset_tag} | sort={data['sort_by']})"
            )
        )
        table.add_column("Character", style="bold cyan")
        table.add_column("Ascendancy")
        table.add_column("Lv", justify="right")
        table.add_column("Main Skill")
        table.add_column("DPS", justify="right", style="green")
        table.add_column("EHP", justify="right")
        table.add_column("Move", justify="right")
        for b in data.get("builds", []):
            dps_v = b.get("dewatered_dps") or b["effective_dps"]
            ehp_v = b.get("dewatered_ehp") or b["total_ehp"]
            ms_v = f"{b['movement_speed_mod']:.2f}x" if b.get("movement_speed_mod") else "-"
            table.add_row(
                f"{b['character']} ({b['account']})",
                str(b.get("ascendancy_name") or b["class_name"]),
                str(b["level"]),
                str(b.get("main_skill") or "-"),
                f"{dps_v:,.0f}",
                f"{ehp_v:,.0f}",
                ms_v,
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@ninja_app.command("character")
def ninja_character_cmd(
    account_or_url: Annotated[
        str,
        typer.Argument(
            help="poe.ninja character URL, PoB share URL (ninja/poe2db/maxroll/pobb.in), or acct."
        ),
    ],
    name: Annotated[
        str | None,
        typer.Option("--name", "--character", help="Character name when passing account tag."),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    timemachine: Annotated[
        str | None,
        typer.Option("--timemachine", help="Optional time-machine label (e.g. week-3, day-5)."),
    ] = None,
    probe_timeline: Annotated[
        bool,
        typer.Option(
            "--probe-timeline",
            help="Binary-search available weekly time-machine snapshots for this character.",
        ),
    ] = False,
    load_pob: Annotated[
        bool,
        typer.Option("--load-pob", help="Load imported character into persistent PoB2 --slot."),
    ] = False,
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot name.")] = "main",
    audit: Annotated[
        bool,
        typer.Option("--audit", help="Run headless PoB2 dewatering audit on the character."),
    ] = False,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Bypass 30-minute character PoB cache.")
    ] = False,
    full: FullOpt = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Import a live poe.ninja character, probe time-machine timeline, or load/audit in PoB2."""

    def _compute() -> dict[str, Any]:
        return execute_ninja_character(
            account_or_url=account_or_url,
            character=name,
            league=league,
            timemachine=timemachine,
            probe_timeline=probe_timeline,
            load_into_pob=load_pob,
            slot=slot,
            audit=audit,
            force_refresh=refresh,
            full=full or not json_output,
        )

    def _render(data: dict[str, Any]) -> None:
        if "probed_points" in data:
            console.print(
                f"[bold cyan]poe.ninja Character Timeline[/bold cyan] — "
                f"{data['character']} ({data['account']}) | "
                f"earliest={data.get('earliest_available_label')} | "
                f"latest={data.get('latest_available_label')}"
            )
            for pt in data.get("probed_points", []):
                asc_or_cls = pt.get("ascendancy_name") or pt.get("class_name")
                status_s = (
                    f"[green]Lv{pt.get('level')} {asc_or_cls}[/green]"
                    if pt["available"]
                    else f"[dim]absent ({pt.get('http_status')})[/dim]"
                )
                console.print(f"  • {pt['label']:<10}: {status_s}")
            if data.get("stepping_stone_note"):
                console.print(f"  [yellow]Stepping Stone:[/yellow] {data['stepping_stone_note']}")
            return
        cls_lbl = f"{data['class_name']}/{data.get('ascendancy_name') or 'None'}"
        ident = (
            f"{data['character']} ({data['account']})"
            if data.get("character")
            else data["requested_source"]
        )
        eff_lang = lang if lang is not None else get_preferred_language()
        if is_zh_language(eff_lang):
            typer.echo(ident)
            if data.get("pob_stats"):
                _render_build_stats({**data["pob_stats"], "slot": slot}, lang=eff_lang)
            else:
                cls = " / ".join(filter(None, (data["class_name"], data["ascendancy_name"])))
                typer.echo(f"{data['level']} 级 {cls}，存档技能 {data['main_skill'] or '未知'}")
                for key, label in (
                    ("active_skills", "主动技能"), ("keystones", "核心天赋"),
                    ("ascendancy_notables", "升华天赋"),
                ):
                    if data[key]:
                        typer.echo(f"{label}　" + "、".join(data[key]))
            if data.get("class_notables"):
                typer.echo("职业天赋　" + "、".join(data["class_notables"]))
            if data.get("unique_items"):
                typer.echo("传奇装备　" + "、".join(data["unique_items"]))
            if data.get("dewatered_audit"):
                typer.echo(
                    format_audit_zh(data["dewatered_audit"], locale=_normalize_locale(eff_lang))
                )
            return
        console.print(
            f"[bold cyan]{ident}[/bold cyan] — Lv{data['level']} {cls_lbl} "
            f"(Saved skill: {data.get('main_skill') or 'None'} | src: {data['source_kind']})"
        )
        if data.get("unique_items"):
            console.print(f"  Uniques  : {', '.join(data['unique_items'][:8])}")
        if data.get("keystones"):
            console.print(f"  Keystones: {', '.join(data['keystones'][:8])}")
        if data.get("pob_stats"):
            _render_build_stats(
                {**data["pob_stats"], "slot": data.get("pob_slot") or slot},
                "Headless PoB2 Stats",
                lang,
            )
        if data.get("dewatered_audit"):
            aud = data["dewatered_audit"]
            _render_audited_spirit(aud)
            console.print(
                f"  Audit    : DPS inflation +{aud['dps_inflation_pct']:.1f}% | "
                f"EHP inflation +{aud['ehp_inflation_pct']:.1f}%"
            )

    _run_cli(json_output, _compute, _render, lang=lang, full_output=full)
