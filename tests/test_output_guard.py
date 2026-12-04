# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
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

    # Leading value-bearing flag before subcommand preserves wiki mechanic --compact
    res_leading_val = runner.invoke(
        app,
        ["--max-bytes", "4000", "wiki", "mechanic", "spark", "--compact", "--json"],
    )
    assert res_leading_val.exit_code == 0, res_leading_val.output
    assert "\n" not in res_leading_val.stdout.strip()
    lead_data = json.loads(res_leading_val.stdout)
    assert lead_data.get("keywords") == []

    # Leading --compact before subcommand also routes cleanly into wiki mechanic
    res_lead_compact = runner.invoke(
        app,
        ["--compact", "--max-bytes", "4000", "wiki", "mechanic", "block", "--json"],
    )
    assert res_lead_compact.exit_code == 0, res_lead_compact.output
    assert "\n" not in res_lead_compact.stdout.strip()

    # Non-positive --max-bytes rejected cleanly
    for bad_limit in ("0", "-10"):
        res_bad = runner.invoke(app, ["--max-bytes", bad_limit, "version", "--json"])
        assert res_bad.exit_code != 0
        plain_err = re.sub(r"\x1b\[[0-9;]*m", "", res_bad.output)
        assert "--max-bytes" in plain_err


def test_project_fields_preserves_empty_lists_and_deep_nested_list_shapes() -> None:
    assert project_fields({"a": {"tags": []}}, ["a.tags"]) == {"a": {"tags": []}}
    assert project_fields({"a": {"items": []}}, ["a.items.name"]) == {"a": {"items": []}}

    nested = {
        "a": {
            "items": [
                {"x": 1, "y": 2, "noise": "drop"},
                {"x": 3, "y": 4, "noise": "drop"},
            ]
        },
        "groups": [
            {
                "label": "Main",
                "gems": [
                    {"name": "Spark", "level": 20, "extra": True},
                    {"name": "Arcane Tempo", "level": 1, "extra": False},
                ],
            }
        ],
    }
    projected = project_fields(
        nested,
        ["a.items.x", "a.items.y", "groups.label", "groups.gems.name"],
    )
    assert projected == {
        "a": {"items": [{"x": 1, "y": 2}, {"x": 3, "y": 4}]},
        "groups": [
            {
                "label": "Main",
                "gems": [{"name": "Spark"}, {"name": "Arcane Tempo"}],
            }
        ],
    }


def test_spill_preview_handles_int_dict_keys_and_mcp_guard_skips_json_roundtrip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.mcp.common import _wrap_mcp_output_guard

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))

    # Int dict keys inside nested dicts / lists must not raise KeyError in _trim_scalar
    int_key_payload = {
        "revives": {0: 5, 1: 5, 2: 4, 3: 3},
        "rows": [{0: "zero", 1: "one", "nested": [1, 2]}],
        "blob": "z" * 1000,
    }
    spilled_str = serialize_json_payload(int_key_payload, OutputControls(max_bytes=180))
    spilled = json.loads(spilled_str)
    assert spilled["truncated"] is True
    assert spilled["preview"]["revives"] == {"0": 5, "1": 5, "2": 4, "3": 3}
    assert spilled["preview"]["rows"]["head"][0] == {"0": "zero", "1": "one"}

    # _wrap_mcp_output_guard under budget must NOT call json.dumps or json.loads
    monkeypatch.setenv("POE2BRAIN_MCP_MAX_BYTES", "65536")
    dumps_calls = 0
    loads_calls = 0
    real_dumps = json.dumps
    real_loads = json.loads

    def _spy_dumps(*args: object, **kwargs: object) -> str:
        nonlocal dumps_calls
        dumps_calls += 1
        return real_dumps(*args, **kwargs)  # type: ignore[arg-type]

    def _spy_loads(*args: object, **kwargs: object) -> object:
        nonlocal loads_calls
        loads_calls += 1
        return real_loads(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(json, "dumps", _spy_dumps)
    monkeypatch.setattr(json, "loads", _spy_loads)

    small_payload = {"ok": True, "items": [{"name": "Spark", "dps": 12000.0}]}
    guarded = _wrap_mcp_output_guard(lambda: small_payload)
    assert guarded() is small_payload
    assert dumps_calls == 0
    assert loads_calls == 0

    # Over-budget MCP tool output spills cleanly with zero json.loads calls
    monkeypatch.setenv("POE2BRAIN_MCP_MAX_BYTES", "120")
    huge_guarded = _wrap_mcp_output_guard(
        lambda: {"items": [{"idx": i, "text": "a" * 80} for i in range(10)]}
    )
    trunc_out = huge_guarded()
    assert trunc_out["truncated"] is True
    assert loads_calls == 0
    assert Path(trunc_out["full_output_path"]).is_file()
