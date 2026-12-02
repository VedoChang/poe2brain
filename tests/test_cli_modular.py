# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib
import json
import subprocess
import sys

import pytest
import typer
from typer.testing import CliRunner

import poe2brain.cli as cli_pkg
from poe2brain.cli import app, console, main

TOP_LEVEL_COMMANDS = (
    "init",
    "status",
    "version",
    "doctor",
    "setup-mcp",
    "update",
    "uninstall",
    "translate",
    "audit-card",
    "web",
)

SUB_APPS = (
    "wiki",
    "pob",
    "econ",
    "trade",
    "craft",
    "ninja",
    "filter",
    "auth",
    "sync",
    "bootstrap",
)

EXPECTED_SUBMODULES = (
    "poe2brain.cli.common",
    "poe2brain.cli.setup_cmds",
    "poe2brain.cli.wiki_cmds",
    "poe2brain.cli.pob_cmds",
    "poe2brain.cli.trade_cmds",
    "poe2brain.cli.craft_cmds",
    "poe2brain.cli.ninja_cmds",
    "poe2brain.cli.filter_cmds",
    "poe2brain.cli.translate_cmds",
    "poe2brain.cli.web_cmds",
)


def test_cli_package_entrypoint_and_exports() -> None:
    assert isinstance(app, typer.Typer)
    assert callable(main)
    assert console is cli_pkg.console
    assert callable(cli_pkg.collect_engine_status)
    assert callable(cli_pkg._choose_first_realm)
    assert callable(cli_pkg._prompt_realm)
    for mod_name in EXPECTED_SUBMODULES:
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_cli_registered_commands_and_subapps() -> None:
    registered_commands = {cmd.name for cmd in app.registered_commands}
    registered_groups = {grp.name for grp in app.registered_groups}
    for name in TOP_LEVEL_COMMANDS:
        assert name in registered_commands, f"Missing top-level command: {name}"
    for name in SUB_APPS:
        assert name in registered_groups, f"Missing sub-app group: {name}"


@pytest.mark.parametrize("target", [*TOP_LEVEL_COMMANDS, *SUB_APPS])
def test_cli_help_for_every_command_and_subapp(target: str) -> None:
    runner = CliRunner()
    res = runner.invoke(app, [target, "--help"])
    assert res.exit_code == 0, f"`poe2 {target} --help` failed: {res.output}"
    assert "Usage:" in res.stdout


def test_cli_root_help_and_version_json() -> None:
    runner = CliRunner()
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    for name in (*TOP_LEVEL_COMMANDS, *SUB_APPS):
        assert name in help_res.stdout

    ver_res = runner.invoke(app, ["version", "--json"])
    assert ver_res.exit_code == 0, ver_res.output
    payload = json.loads(ver_res.stdout)
    assert "version" in payload
    assert "patch" in payload


def test_cli_module_invocation_version_json() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "version", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert "version" in payload
    assert "patch" in payload


def test_cli_translate_entity_and_srt(tmp_path) -> None:
    runner = CliRunner()
    res = runner.invoke(app, ["translate", "鹰隼雕像", "--to", "en,zh-TW", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["mode"] == "entity"
    assert data["translations"]["en"] == "Hawk Idol"
    assert data["translations"]["zh-TW"]

    srt = tmp_path / "sample.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n流放之路2用神圣石买鹰隼雕像\n",
        encoding="utf-8",
    )
    out_srt = tmp_path / "out.srt"
    res2 = runner.invoke(
        app,
        [
            "translate",
            "--file",
            str(srt),
            "--from",
            "zh-CN",
            "--to",
            "zh-TW",
            "--output",
            str(out_srt),
            "--json",
        ],
    )
    assert res2.exit_code == 0, res2.output
    written = out_srt.read_text(encoding="utf-8")
    assert "00:00:01,000 --> 00:00:03,000" in written
    assert "流亡黯道" in written or "神聖石" in written
