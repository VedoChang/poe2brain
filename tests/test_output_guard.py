# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.output_guard import (
    OutputControls,
    compact_prune,
    project_fields,
    serialize_json_payload,
)


def test_project_fields_nested_dicts_and_lists() -> None:
    payload = {
        "slot": "main",
        "stats": {"effective_dps": 123456.0, "total_ehp": 45000.0, "noise": "ignore"},
        "matches": [
            {"name": "Alpha", "dps_delta": 1000.0, "extra": True},
            {"name": "Beta", "dps_delta": 500.0, "extra": False},
        ],
    }
    projected = project_fields(
        payload,
        ["slot", "stats.effective_dps", "matches.name", "matches.dps_delta"],
    )
    assert projected == {
        "slot": "main",
        "stats": {"effective_dps": 123456.0},
        "matches": [
            {"name": "Alpha", "dps_delta": 1000.0},
            {"name": "Beta", "dps_delta": 500.0},
        ],
    }


def test_compact_prune_preserves_top_level_and_strips_nested_empty() -> None:
    payload = {
        "top_empty_list": [],
        "top_none": None,
        "nested": {
            "keep": 42,
            "drop_none": None,
            "drop_empty_str": "",
            "drop_empty_list": [],
            "drop_empty_dict": {},
            "items": [{"a": 1, "b": None}, {}, None],
        },
    }
    pruned = compact_prune(payload)
    assert "top_empty_list" in pruned
    assert "top_none" in pruned
    assert pruned["nested"] == {"keep": 42, "items": [{"a": 1}]}


def test_serialize_json_out_and_max_bytes_spill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    big = {"items": [{"idx": i, "text": "x" * 120} for i in range(40)], "count": 40}

    out_file = tmp_path / "out" / "result.json"
    env_str = serialize_json_payload(big, OutputControls(json_out=out_file, compact=True))
    env = json.loads(env_str)
    assert Path(env["written_to"]) == out_file.resolve()
    assert env["bytes"] > 2000
    assert json.loads(out_file.read_text(encoding="utf-8"))["count"] == 40

    spill_str = serialize_json_payload(big, OutputControls(max_bytes=500))
    spill = json.loads(spill_str)
    assert spill["truncated"] is True
    assert spill["max_bytes"] == 500
    assert spill["schema_summary"]["items"] == "list[40]"
    assert Path(spill["full_output_path"]).is_file()
    assert json.loads(Path(spill["full_output_path"]).read_text(encoding="utf-8"))["count"] == 40

    # --full bypasses env cap
    monkeypatch.setenv("POE2BRAIN_MAX_JSON_BYTES", "500")
    full_str = serialize_json_payload(big, OutputControls(full=True))
    full_parsed = json.loads(full_str)
    assert full_parsed["count"] == 40
    assert "truncated" not in full_parsed


def test_cli_universal_output_flags_before_and_after_subcommand(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    runner = CliRunner()

    # Trailing flags (after subcommand)
    res_trailing = runner.invoke(
        app,
        [
            "wiki",
            "search",
            "block",
            "--limit",
            "3",
            "--json",
            "--compact",
            "--fields",
            "count,results.title",
        ],
    )
    assert res_trailing.exit_code == 0, res_trailing.output
    assert "\n" not in res_trailing.stdout.strip()
    data = json.loads(res_trailing.stdout)
    assert set(data.keys()) == {"count", "results"}
    assert data["count"] > 0
    assert all(set(r.keys()) == {"title"} for r in data["results"])

    # Leading flags + --max-bytes spill
    res_spill = runner.invoke(
        app,
        ["--max-bytes", "120", "wiki", "search", "block", "--limit", "4", "--json"],
    )
    assert res_spill.exit_code == 0, res_spill.output
    spilled = json.loads(res_spill.stdout)
    assert spilled["truncated"] is True
    assert Path(spilled["full_output_path"]).is_file()

    # --json-out writes full file cleanly
    out_path = tmp_path / "search.json"
    res_out = runner.invoke(
        app,
        ["wiki", "search", "block", "--limit", "2", "--json", "--json-out", str(out_path)],
    )
    assert res_out.exit_code == 0, res_out.output
    out_env = json.loads(res_out.stdout)
    assert Path(out_env["written_to"]) == out_path.resolve()
    assert json.loads(out_path.read_text(encoding="utf-8"))["count"] >= 1

    # wiki mechanic's own --compact still works and minifies JSON
    res_mech = runner.invoke(app, ["wiki", "mechanic", "block", "--compact", "--json"])
    assert res_mech.exit_code == 0, res_mech.output
    assert "\n" not in res_mech.stdout.strip()
    mech_data = json.loads(res_mech.stdout)
    assert len(mech_data["facts"]) > 0
