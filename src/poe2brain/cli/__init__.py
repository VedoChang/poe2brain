# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import click
import typer
from typer.core import TyperGroup

from poe2brain.cli.common import (
    BuildLangOpt,
    JsonOpt,
    _choose_first_realm,
    _display_effective_dps,
    _display_pob_selection,
    _emit_json,
    _maybe_print_tty_update_notice,
    _prompt_realm,
    _read_item_input,
    _render_audited_spirit,
    _render_build_stats,
    _run_cli,
    console,
    err_console,
)
from poe2brain.cli.craft_cmds import craft_app
from poe2brain.cli.filter_cmds import filter_app
from poe2brain.cli.ninja_cmds import ninja_app
from poe2brain.cli.pob_cmds import pob_app
from poe2brain.cli.setup_cmds import (
    auth_app,
    bootstrap_app,
    doctor_cmd,
    init_cmd,
    register_setup_commands,
    setup_mcp_cmd,
    sync_app,
    uninstall_cmd,
    update_cmd,
    version_cmd,
)
from poe2brain.cli.trade_cmds import econ_app, trade_app
from poe2brain.cli.translate_cmds import register_translate_command
from poe2brain.cli.web_cmds import register_web_commands
from poe2brain.cli.wiki_cmds import wiki_app
from poe2brain.mcp_server import collect_engine_status, run_with_service_cleanup
from poe2brain.output_guard import (
    OutputControls,
    parse_fields_spec,
    reset_output_controls,
    set_output_controls,
)


def _extract_output_controls(args: list[str]) -> tuple[OutputControls, list[str]]:
    """Hoist universal JSON output flags from anywhere in argv (before or after subcommands)."""
    compact = False
    full = False
    fields_raw: list[str] = []
    json_out: Path | None = None
    max_bytes: int | None = None

    positionals = [a for a in args if not a.startswith("-")]
    is_wiki_mechanic = (
        len(positionals) >= 2 and positionals[0] == "wiki" and (positionals[1] == "mechanic")
    )

    cleaned: list[str] = []
    i = 0
    n = len(args)
    while i < n:
        tok = args[i]
        if tok == "--":
            cleaned.extend(args[i:])
            break
        if tok == "--compact":
            compact = True
            if is_wiki_mechanic:
                cleaned.append(tok)
            i += 1
            continue
        if tok == "--full":
            full = True
            i += 1
            continue
        if tok == "--fields":
            if i + 1 >= n:
                raise click.UsageError("Option '--fields' requires a comma-separated value.")
            fields_raw.append(args[i + 1])
            i += 2
            continue
        if tok.startswith("--fields="):
            fields_raw.append(tok.split("=", 1)[1])
            i += 1
            continue
        if tok == "--json-out":
            if i + 1 >= n:
                raise click.UsageError("Option '--json-out' requires a file path.")
            json_out = Path(args[i + 1])
            i += 2
            continue
        if tok.startswith("--json-out="):
            json_out = Path(tok.split("=", 1)[1])
            i += 1
            continue
        if tok == "--max-bytes":
            if i + 1 >= n:
                raise click.UsageError("Option '--max-bytes' requires an integer byte limit.")
            try:
                max_bytes = int(args[i + 1])
            except ValueError as exc:
                raise click.BadParameter(
                    f"Invalid integer for --max-bytes: {args[i + 1]!r}"
                ) from exc
            i += 2
            continue
        if tok.startswith("--max-bytes="):
            raw_mb = tok.split("=", 1)[1]
            try:
                max_bytes = int(raw_mb)
            except ValueError as exc:
                raise click.BadParameter(f"Invalid integer for --max-bytes: {raw_mb!r}") from exc
            i += 1
            continue
        cleaned.append(tok)
        i += 1

    controls = OutputControls(
        compact=compact,
        fields=parse_fields_spec(fields_raw),
        json_out=json_out,
        max_bytes=max_bytes,
        full=full,
    )
    return controls, cleaned


class _PoE2CliGroup(TyperGroup):
    """Typer group supporting universal token-governance flags on every subcommand."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        controls, cleaned = _extract_output_controls(list(args))
        ctx.meta["poe2_output_controls"] = controls
        return super().parse_args(ctx, cleaned)

    def invoke(self, ctx: click.Context) -> Any:
        controls = ctx.meta.get("poe2_output_controls") or OutputControls()
        token = set_output_controls(controls)
        try:
            return super().invoke(ctx)
        finally:
            reset_output_controls(token)


app = typer.Typer(
    name="poe2",
    cls=_PoE2CliGroup,
    help=(
        "poe2brain — Path of Exile 2 (0.5.5 / Forbidden Rites) intelligence CLI.\n\n"
        "Universal --json output flags (accepted on any command): "
        "--compact | --fields <dot.paths> | --json-out <file> | --max-bytes <N> | --full "
        "(env: POE2BRAIN_MAX_JSON_BYTES)."
    ),
    invoke_without_command=True,
)

app.add_typer(wiki_app, name="wiki")
app.add_typer(pob_app, name="pob")
app.add_typer(econ_app, name="econ")
app.add_typer(trade_app, name="trade")
app.add_typer(craft_app, name="craft")
app.add_typer(ninja_app, name="ninja")
app.add_typer(filter_app, name="filter")
app.add_typer(auth_app, name="auth")
app.add_typer(sync_app, name="sync")
app.add_typer(bootstrap_app, name="bootstrap")

register_setup_commands(app)
register_translate_command(app)
register_web_commands(app)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    run_with_service_cleanup(app)


__all__ = [
    "BuildLangOpt",
    "JsonOpt",
    "_choose_first_realm",
    "_display_effective_dps",
    "_display_pob_selection",
    "_emit_json",
    "_maybe_print_tty_update_notice",
    "_prompt_realm",
    "_read_item_input",
    "_render_audited_spirit",
    "_render_build_stats",
    "_run_cli",
    "app",
    "auth_app",
    "bootstrap_app",
    "collect_engine_status",
    "console",
    "craft_app",
    "doctor_cmd",
    "econ_app",
    "err_console",
    "filter_app",
    "init_cmd",
    "main",
    "ninja_app",
    "pob_app",
    "setup_mcp_cmd",
    "sync_app",
    "sys",
    "trade_app",
    "uninstall_cmd",
    "update_cmd",
    "version_cmd",
    "wiki_app",
]
