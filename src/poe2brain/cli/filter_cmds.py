# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE

filter_app = typer.Typer(
    help="Start with 'restyle semi_strict' for a NeverSink-based filter (base-only by default).",
    no_args_is_help=True,
)


def _render_filter_compile_summary(data: dict[str, Any], label: str) -> None:
    val = data["validation"]
    console.print(
        f"[bold cyan]{label}[/bold cyan] — [bold]{data['filter_name']}[/bold] "
        f"(strictness={data['strictness']} | theme={data['theme_id']} | "
        f"sound={data.get('sound_pack_id') or 'builtin_poe2'})"
    )
    console.print(
        f"  Validation: valid=[bold green]{val['valid']}[/bold green] "
        f"({val['total_blocks']} blocks, {val['error_count']} errors, "
        f"{val['warning_count']} warnings)"
    )
    if data.get("game_realm") == "cn":
        console.print(f"  国服过滤器分级来源: {data['price_source']}")
    if data.get("healed_basetypes"):
        console.print(f"  Healed    : {', '.join(data['healed_basetypes'])}")
    if data.get("filter_path"):
        console.print(f"  Filter    : {data['filter_path']}")
    if data.get("sound_pack"):
        console.print(f"  Soundpack : {data['sound_pack']['pack_dir']}")
    if data.get("preview_html_path"):
        console.print(f"  Preview   : {data['preview_html_path']}")
    if data.get("installed_dir"):
        console.print(f"  Installed : {data['installed_dir']}")


@filter_app.command("presets")
def filter_presets_cmd(json_output: JsonOpt = False) -> None:
    """List PoE2 0.5.5 visual theme presets, strictness tiers, soundpack styles, and filter dir."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_presets

        return execute_filter_presets()

    def _render(data: dict[str, Any]) -> None:
        from rich.table import Table

        console.print(
            f"[bold cyan]PoE2 {data['patch']} Filter Studio Presets[/bold cyan] "
            f"{data.get('install_hint') or data['detected_poe2_filter_dir']}"
        )
        t_table = Table(title=f"Visual Themes ({data['theme_count']})")
        t_table.add_column("ID", style="cyan")
        t_table.add_column("Name", style="bold")
        t_table.add_column("S+ Contrast", justify="right")
        t_table.add_column("Description")
        for t in data["visual_themes"]:
            t_table.add_row(
                t["id"],
                t["name"],
                f"{t['s_plus_style']['contrast_ratio']}:1",
                t["description"][:78],
            )
        console.print(t_table)

        s_table = Table(title=f"Soundpack Styles ({data['sound_style_count']})")
        s_table.add_column("Style", style="magenta")
        s_table.add_column("Description")
        for s in data["sound_styles"]:
            s_table.add_row(s["id"], s["description"])
        console.print(s_table)

    _run_cli(json_output, _compute, _render)


@filter_app.command("generate")
def filter_generate_cmd(
    strictness: Annotated[
        str,
        typer.Option(
            "--strictness",
            help="Strictness: soft, regular, semi_strict, strict, very_strict, uber_strict.",
        ),
    ] = "semi_strict",
    theme: Annotated[
        str | None,
        typer.Option(
            "--theme",
            help="Visual theme preset ID (defaults to forbidden_abyss unless --look is set).",
        ),
    ] = None,
    look: Annotated[
        str | None,
        typer.Option(
            "--look",
            help=(
                "Natural-language theme/audio/CVD prompt "
                "(e.g. 'obsidian gold colorblind 2am chime')."
            ),
        ),
    ] = None,
    cvd_safe: Annotated[
        str | None,
        typer.Option(
            "--cvd-safe",
            help="Colorblind-safe mode: deuteranopia, protanopia, tritanopia, or true.",
        ),
    ] = None,
    sound_style: Annotated[
        str | None,
        typer.Option(
            "--sound-style",
            help=(
                "Sound pack style: celestial_chime, ritual_gong, cyber_synth, arcade_retro, "
                "zen_minimal, voice_callout, or none."
            ),
        ),
    ] = None,
    musical_key: Annotated[
        str, typer.Option("--musical-key", help="Musical root key for synth pack (e.g. D, F#, A).")
    ] = "D",
    scale: Annotated[
        str,
        typer.Option(
            "--scale", help="Musical scale: lydian, major, minor, pentatonic, phrygian, dorian."
        ),
    ] = "lydian",
    warm_night: Annotated[
        bool,
        typer.Option(
            "--warm-night",
            help="2 AM tinnitus-safe psychoacoustic low-pass mode (<1.5% energy >2.5kHz).",
        ),
    ] = False,
    lowpass_hz: Annotated[
        float | None,
        typer.Option("--lowpass-hz", help="Custom Butterworth low-pass cutoff frequency in Hz."),
    ] = None,
    callout: Annotated[
        list[str] | None,
        typer.Option(
            "--callout",
            help="Custom spoken tier callout as tier=text (repeatable, e.g. s_plus='Divine!').",
        ),
    ] = None,
    pob: Annotated[
        str | None,
        typer.Option("--pob", help="Optional PoB2 share code, URL, or XML for build tailoring."),
    ] = None,
    slot: Annotated[
        str | None,
        typer.Option("--slot", help="Optional persisted PoB2 slot name (e.g. main) to tailor to."),
    ] = None,
    slots: Annotated[
        str | None,
        typer.Option("--slots", help="Comma-separated persisted PoB2 slots for co-op party union."),
    ] = None,
    out_path: Annotated[
        Path | None, typer.Option("--out", "-o", help="Output .filter file path.")
    ] = None,
    sound_dir: Annotated[
        Path | None, typer.Option("--sound-dir", help="Output root directory for custom soundpack.")
    ] = None,
    preview_html: Annotated[
        Path | None,
        typer.Option("--preview-html", help="Output path for interactive HTML drop/audio preview."),
    ] = None,
    install: Annotated[
        bool, typer.Option("--install", help="Install .filter and soundpack into PoE2 folder.")
    ] = False,
    install_dir: Annotated[
        Path | None,
        typer.Option("--install-dir", help="Override target PoE2 folder when using --install."),
    ] = None,
    filter_name: Annotated[
        str | None, typer.Option("--name", help="Optional filter display/file stem.")
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use offline Patch 0.5.5 currency/unique baselines.")
    ] = False,
    include_text: Annotated[
        bool,
        typer.Option(
            "--include-text",
            help="Include inline filter_text in JSON output even when --out is set.",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Generate a native filter from scratch. For a new filter, start with restyle."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_generate

        return execute_filter_generate(
            strictness=strictness,
            theme=theme,
            look=look,
            cvd_safe=cvd_safe,
            sound_style=sound_style,
            musical_key=musical_key,
            scale=scale,
            warm_night_mode=warm_night,
            lowpass_hz=lowpass_hz,
            custom_callouts=callout,
            pob=pob,
            slot=slot,
            slots=slots,
            out_path=out_path,
            sound_dir=sound_dir,
            preview_html=preview_html,
            install=install,
            install_dir=install_dir,
            filter_name=filter_name,
            league=league,
            offline=offline,
            include_text=include_text,
        )

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_filter_compile_summary(d, "Compiled PoE2 Filter"),
    )


@filter_app.command("restyle")
def filter_restyle_cmd(
    source: Annotated[
        str,
        typer.Argument(
            help="Local .filter file path or NeverSink strictness (e.g. semi_strict, strict)."
        ),
    ],
    theme: Annotated[
        str | None,
        typer.Option(
            "--theme",
            help="Visual theme preset. --base-only keeps the original look by default.",
        ),
    ] = None,
    look: Annotated[
        str | None,
        typer.Option(
            "--look",
            help=(
                "Natural-language theme/audio/CVD prompt "
                "(e.g. 'obsidian gold colorblind 2am chime')."
            ),
        ),
    ] = None,
    cvd_safe: Annotated[
        str | None,
        typer.Option(
            "--cvd-safe",
            help="Colorblind-safe mode: deuteranopia, protanopia, tritanopia, or true.",
        ),
    ] = None,
    sound_style: Annotated[
        str | None,
        typer.Option("--sound-style", help="Sound pack style (or 'none')."),
    ] = None,
    musical_key: Annotated[
        str, typer.Option("--musical-key", help="Musical root key for synth pack.")
    ] = "D",
    scale: Annotated[str, typer.Option("--scale", help="Musical scale for synth pack.")] = "lydian",
    warm_night: Annotated[
        bool,
        typer.Option(
            "--warm-night",
            help="2 AM tinnitus-safe psychoacoustic low-pass mode (<1.5% energy >2.5kHz).",
        ),
    ] = False,
    lowpass_hz: Annotated[
        float | None,
        typer.Option("--lowpass-hz", help="Custom Butterworth low-pass cutoff frequency in Hz."),
    ] = None,
    callout: Annotated[
        list[str] | None,
        typer.Option(
            "--callout",
            help="Custom spoken tier callout as tier=text (repeatable, e.g. s_plus='Divine!').",
        ),
    ] = None,
    pob: Annotated[
        str | None,
        typer.Option("--pob", help="Optional PoB2 code/URL/file for build override injection."),
    ] = None,
    slot: Annotated[
        str | None,
        typer.Option("--slot", help="Optional persisted PoB2 slot for build override injection."),
    ] = None,
    slots: Annotated[
        str | None,
        typer.Option("--slots", help="Comma-separated persisted PoB2 slots for co-op party union."),
    ] = None,
    out_path: Annotated[
        Path | None, typer.Option("--out", "-o", help="Output .filter file path.")
    ] = None,
    sound_dir: Annotated[
        Path | None, typer.Option("--sound-dir", help="Output root directory for custom soundpack.")
    ] = None,
    preview_html: Annotated[
        Path | None,
        typer.Option("--preview-html", help="Output path for interactive HTML preview."),
    ] = None,
    install: Annotated[
        bool, typer.Option("--install", help="Install healed/restyled bundle into PoE2 folder.")
    ] = False,
    install_dir: Annotated[
        Path | None,
        typer.Option("--install-dir", help="Override target PoE2 folder when using --install."),
    ] = None,
    filter_name: Annotated[
        str | None, typer.Option("--name", help="Optional filter display/file stem.")
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use offline Patch 0.5.5 economy baselines.")
    ] = False,
    json_output: JsonOpt = False,
    base_only: Annotated[
        bool,
        typer.Option(
            "--base-only/--no-base-only",
            help=(
                "Keep the base's priorities and appearance (default). "
                "Use --no-base-only to inject 0.5.5 economy/override blocks."
            ),
        ),
    ] = True,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Allow overwriting the source .filter file in place (refused by default).",
        ),
    ] = False,
    include_text: Annotated[
        bool,
        typer.Option(
            "--include-text",
            help="Include inline filter_text in JSON output even when --out is set.",
        ),
    ] = False,
) -> None:
    """Branch from NeverSink or a local .filter (base-only by default; safe non-overwrite)."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_restyle

        return execute_filter_restyle(
            source=source,
            base_only=base_only,
            overwrite=overwrite,
            theme=theme,
            look=look,
            cvd_safe=cvd_safe,
            sound_style=sound_style,
            musical_key=musical_key,
            scale=scale,
            warm_night_mode=warm_night,
            lowpass_hz=lowpass_hz,
            custom_callouts=callout,
            pob=pob,
            slot=slot,
            slots=slots,
            out_path=out_path,
            sound_dir=sound_dir,
            preview_html=preview_html,
            install=install,
            install_dir=install_dir,
            filter_name=filter_name,
            league=league,
            offline=offline,
            include_text=include_text,
        )

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_filter_compile_summary(d, "Healed & Restyled PoE2 Filter"),
    )


@filter_app.command("validate")
def filter_validate_cmd(
    filter_file_or_text: Annotated[
        str, typer.Argument(help="Path to .filter file or inline .filter text.")
    ],
    sound_dir: Annotated[
        Path | None,
        typer.Option("--sound-dir", help="Optional directory to verify CustomAlertSound files."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Validate a PoE2 0.5.5 .filter file or text against live BaseTypes, Classes, and grammar."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_validate

        return execute_filter_validate(
            filter_file_or_text=filter_file_or_text,
            sound_dir=sound_dir,
        )

    def _render(data: dict[str, Any]) -> None:
        badge = (
            "[bold green]VALID[/bold green]" if data["valid"] else "[bold red]INVALID[/bold red]"
        )
        console.print(
            f"PoE2 {data['patch']} Filter Validation: {badge} "
            f"({data['total_blocks']} blocks | {data['error_count']} errors | "
            f"{data['warning_count']} warnings)"
        )
        for diag in data.get("diagnostics", [])[:15]:
            col = "red" if diag["severity"] == "error" else "yellow"
            console.print(
                f"  [{col}][{diag['severity'].upper()} L{diag['line']} {diag['code']}][/{col}] "
                f"{diag['message']}"
            )

    _run_cli(json_output, _compute, _render)


@filter_app.command("heal")
def filter_heal_cmd(
    filter_file_or_text: Annotated[
        str, typer.Argument(help="Path to broken PoE1/0.1 .filter file or inline .filter text.")
    ],
    out_path: Annotated[
        Path | None, typer.Option("--out", "-o", help="Optional output path for healed .filter.")
    ] = None,
    sound_dir: Annotated[
        Path | None,
        typer.Option("--sound-dir", help="Optional directory to verify CustomAlertSound files."),
    ] = None,
    include_text: Annotated[
        bool,
        typer.Option(
            "--include-text",
            help="Include inline healed_text in JSON output even when --out is set.",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Filter Doctor: auto-heal broken PoE1/0.1 .filter syntax, classes, & BaseTypes."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_heal

        return execute_filter_heal(
            filter_file_or_text=filter_file_or_text,
            out_path=out_path,
            sound_dir=sound_dir,
            include_text=include_text,
        )

    def _render(data: dict[str, Any]) -> None:
        val = data["validation"]
        badge = (
            "[bold green]HEALED (0 ERRORS)[/bold green]"
            if data["valid"]
            else "[bold red]NEEDS REVIEW[/bold red]"
        )
        console.print(
            f"PoE2 {data['patch']} Filter Doctor: {badge} "
            f"(errors {data['original_error_count']} -> {val['error_count']} | "
            f"fixes={len(data.get('fixes_applied') or [])} | pruned={data['pruned_blocks']})"
        )
        for fx in (data.get("fixes_applied") or [])[:12]:
            console.print(f"  • {fx}")
        if data.get("out_path"):
            console.print(f"  Wrote healed filter -> {data['out_path']}")

    _run_cli(json_output, _compute, _render)
