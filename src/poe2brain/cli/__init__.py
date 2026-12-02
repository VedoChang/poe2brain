# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import sys

import typer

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

app = typer.Typer(
    name="poe2",
    help="poe2brain — Path of Exile 2 (0.5.5 / Forbidden Rites) intelligence CLI.",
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
