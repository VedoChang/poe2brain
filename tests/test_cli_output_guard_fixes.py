# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.mcp.filter_tools import (
    execute_filter_generate,
    execute_filter_heal,
    execute_filter_restyle,
)
from poe2brain.output_guard import (
    OutputControls,
    guard_mcp_payload,
    serialize_json_payload,
)
from poe2brain.trade.item_parser import parse_clipboard_item


def test_p0_1_full_flag_reaches_subcommands_and_bypasses_truncation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_MAX_JSON_BYTES", "200")

    import poe2brain.cli.pob_cmds as pob_cmds
    from poe2brain.models.builds import BuildStats

    fake_stats = BuildStats(
        class_name="Huntress",
        ascendancy_name="Amazon",
        level=95,
        main_skill="Ice Shot",
        effective_dps=237_993.1,
        total_dps=237_993.1,
        total_ehp=20_521.2,
        life=1824.0,
        energy_shield=200.0,
        evade_chance=39.69,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        chaos_resist=50.0,
        fire_max_hit=11_296.0,
        cold_max_hit=11_296.0,
        lightning_max_hit=11_296.0,
        req_str=137,
        req_dex=180,
        req_int=80,
        str_total=166,
        dex_total=240,
        int_total=88,
        attributes_met=True,
        notables=[f"Notable {i}" for i in range(15)],
    )

    class _FakeSvc:
        def get_stats(self, slot: str = "main") -> BuildStats:
            return fake_stats

    monkeypatch.setattr(pob_cmds, "get_build_service", lambda: _FakeSvc())
    monkeypatch.setattr(pob_cmds, "ensure_pob_slot_loaded", lambda *a, **kw: None)

    runner = CliRunner()

    # Without --full: payload is slim and subject to POE2BRAIN_MAX_JSON_BYTES=200
    res_trunc = runner.invoke(app, ["pob", "stats", "--slot", "s1", "--json"])
    assert res_trunc.exit_code == 0, res_trunc.output
    trunc_data = json.loads(res_trunc.stdout)
    assert trunc_data["truncated"] is True

    # With trailing --full: bypasses truncation AND reaches pob stats (full payload!)
    res_full = runner.invoke(app, ["pob", "stats", "--slot", "s1", "--full", "--json"])
    assert res_full.exit_code == 0, res_full.output
    full_data = json.loads(res_full.stdout)
    assert "truncated" not in full_data
    assert "_payload_mode" not in full_data
    assert full_data["evade_chance"] == pytest.approx(39.69)
    assert full_data["fire_max_hit"] == pytest.approx(11_296.0)
    assert full_data["req_str"] == 137
    assert len(full_data["notables"]) == 15

    # With leading --full: identical behavior
    res_lead = runner.invoke(app, ["--full", "pob", "stats", "--slot", "s1", "--json"])
    assert res_lead.exit_code == 0, res_lead.output
    assert json.loads(res_lead.stdout) == full_data

    # On a command that does NOT declare --full: succeeds and still bypasses truncation
    res_ver = runner.invoke(app, ["version", "--full", "--json"])
    assert res_ver.exit_code == 0, res_ver.output
    ver_data = json.loads(res_ver.stdout)
    assert "truncated" not in ver_data
    assert "version" in ver_data


def test_p0_5a_filter_restyle_generate_heal_omit_inline_text_when_out_path_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    valid_filter = (
        'Show\n\tBaseType == "Divine Orb"\n\tSetFontSize 45\n'
        'Show\n\tBaseType == "Exalted Orb"\n\tSetFontSize 40\n'
    )
    src_file = tmp_path / "src.filter"
    src_file.write_text(valid_filter, encoding="utf-8")

    # 1. restyle with out_path omits inline filter_text and writes full file to disk
    out_restyle = tmp_path / "restyled.filter"
    res_restyle = execute_filter_restyle(
        source=str(src_file),
        out_path=out_restyle,
        offline=True,
        base_only=True,
    )
    assert "filter_text" not in res_restyle
    assert res_restyle["out_path"] == str(out_restyle)
    assert res_restyle["filter_bytes"] == len(out_restyle.read_bytes())
    assert res_restyle["line_count"] == len(out_restyle.read_text(encoding="utf-8").splitlines())
    assert res_restyle["validation"]["valid"] is True

    # restyle with include_text=True includes inline text alongside out_path
    out_restyle_inc = tmp_path / "restyled_inc.filter"
    res_restyle_inc = execute_filter_restyle(
        source=str(src_file),
        out_path=out_restyle_inc,
        offline=True,
        base_only=True,
        include_text=True,
    )
    assert res_restyle_inc["filter_text"] == out_restyle_inc.read_text(encoding="utf-8")
    assert res_restyle_inc["out_path"] == str(out_restyle_inc)

    # restyle WITHOUT out_path preserves inline filter_text
    res_restyle_inline = execute_filter_restyle(
        source=str(src_file),
        offline=True,
        base_only=True,
    )
    assert "filter_text" in res_restyle_inline
    assert "Divine Orb" in res_restyle_inline["filter_text"]

    # 2. generate with out_path omits inline filter_text
    out_gen = tmp_path / "generated.filter"
    res_gen = execute_filter_generate(
        strictness="strict",
        out_path=out_gen,
        offline=True,
    )
    assert "filter_text" not in res_gen
    assert res_gen["out_path"] == str(out_gen)
    assert res_gen["filter_bytes"] == len(out_gen.read_bytes())
    assert res_gen["line_count"] > 50
    assert len(json.dumps(res_gen).encode("utf-8")) < 5_000

    # 3. heal with out_path omits inline healed_text; CLI --include-text opts back in
    broken_filter = (
        'Show\n\tClass == "Body Armor"\n\tBaseType == "Expert Hexer\'s Robe"\n'
        "\tSetFontSize 42\n"
    )
    broken_file = tmp_path / "broken.filter"
    broken_file.write_text(broken_filter, encoding="utf-8")

    out_healed = tmp_path / "healed.filter"
    res_heal = execute_filter_heal(filter_file_or_text=str(broken_file), out_path=out_healed)
    assert "healed_text" not in res_heal
    assert res_heal["out_path"] == str(out_healed)
    assert res_heal["filter_bytes"] == len(out_healed.read_bytes())
    assert res_heal["line_count"] == len(out_healed.read_text(encoding="utf-8").splitlines())

    res_heal_inline = execute_filter_heal(filter_file_or_text=str(broken_file))
    assert "healed_text" in res_heal_inline

    runner = CliRunner()
    cli_out = tmp_path / "cli_restyled.filter"
    r_cli = runner.invoke(
        app,
        ["filter", "restyle", str(src_file), "--offline", "--out", str(cli_out), "--json"],
    )
    assert r_cli.exit_code == 0, r_cli.output
    cli_data = json.loads(r_cli.stdout)
    assert "filter_text" not in cli_data
    assert cli_data["out_path"] == str(cli_out)
    assert cli_data["filter_bytes"] == len(cli_out.read_bytes())

    cli_out_inc = tmp_path / "cli_restyled_inc.filter"
    r_cli_inc = runner.invoke(
        app,
        [
            "filter",
            "restyle",
            str(src_file),
            "--offline",
            "--out",
            str(cli_out_inc),
            "--include-text",
            "--json",
        ],
    )
    assert r_cli_inc.exit_code == 0, r_cli_inc.output
    cli_data_inc = json.loads(r_cli_inc.stdout)
    assert cli_data_inc["filter_text"] == cli_out_inc.read_text(encoding="utf-8")


@pytest.mark.parametrize("limit", [2000, 1000, 600, 350, 250])
def test_p0_5b_max_bytes_strictly_bounds_truncation_envelope(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, limit: int
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "c"))
    huge_payload: dict[str, Any] = {
        f"section_{i}": [
            {"id": j, "name": f"Long Entry Name {i}-{j}", "desc": "d" * 140} for j in range(10)
        ]
        for i in range(24)
    }
    encoded = serialize_json_payload(huge_payload, OutputControls(max_bytes=limit))
    encoded_bytes = len(encoded.encode("utf-8"))
    assert encoded_bytes <= limit, f"Expected <= {limit} bytes, got {encoded_bytes}: {encoded}"
    parsed = json.loads(encoded)
    assert parsed["truncated"] is True
    assert parsed["max_bytes"] == limit
    spill_path = Path(parsed["full_output_path"])
    assert spill_path.is_file()
    restored = json.loads(spill_path.read_text(encoding="utf-8"))
    assert len(restored) == 24

    # Compact mode also strictly obeys budget and stays single-line
    encoded_compact = serialize_json_payload(
        huge_payload, OutputControls(max_bytes=limit, compact=True)
    )
    assert "\n" not in encoded_compact
    assert len(encoded_compact.encode("utf-8")) <= limit

    # MCP guard envelope respects indent=2 byte budget when limit is realistic (>= 600)
    if limit >= 600:
        mcp_env = guard_mcp_payload(huge_payload, max_bytes=limit)
        assert mcp_env["truncated"] is True
        mcp_bytes = len(json.dumps(mcp_env, ensure_ascii=False, indent=2).encode("utf-8"))
        assert mcp_bytes <= limit


def test_p1_6_trade_parse_stale_base_and_unrecognized_mod_guardrails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    s10_item = """Item Class: Body Armours
Rarity: Rare
Phantom Shroud
Expert Hexer's Robe
--------
Quality: +20% (augmented)
Energy Shield: 310 (augmented)
--------
Requires: Level 72, 130 Int
--------
Item Level: 82
--------
+95 to maximum Energy Shield
+41% to Cold Resistance
Grants 999% increased Quantum Resonance on Tuesdays
"""
    parsed = parse_clipboard_item(s10_item)
    assert len(parsed.stale_base_warnings) == 1
    assert "Expert" in parsed.stale_base_warnings[0]
    assert "Hexer's Robe" in parsed.stale_base_warnings[0]
    assert parsed.unrecognized_mods == ["Grants 999% increased Quantum Resonance on Tuesdays"]

    # CLI JSON output exposes both guardrail arrays
    runner = CliRunner()
    res = runner.invoke(app, ["trade", "parse", "--text", s10_item, "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["stale_base_warnings"] == parsed.stale_base_warnings
    assert data["unrecognized_mods"] == ["Grants 999% increased Quantum Resonance on Tuesdays"]

    # Legacy Advanced Dualstring Bow suggests Gemini Bow
    adv_bow = """Item Class: Bows
Rarity: Rare
Gale String
Advanced Dualstring Bow
--------
Item Level: 82
--------
+30% to Fire Resistance
"""
    p_bow = parse_clipboard_item(adv_bow)
    assert len(p_bow.stale_base_warnings) == 1
    assert "Advanced" in p_bow.stale_base_warnings[0]
    assert "Gemini Bow" in p_bow.stale_base_warnings[0]
    assert p_bow.unrecognized_mods == []

    # Retired SQLite base (is_live_poe2 = 0)
    retired_armour = """Item Class: Body Armours
Rarity: Rare
Old Shell
Golden Plate
--------
Item Level: 80
--------
+80 to maximum Life
"""
    p_ret = parse_clipboard_item(retired_armour)
    assert len(p_ret.stale_base_warnings) == 1
    assert "Golden Plate" in p_ret.stale_base_warnings[0]
    assert p_ret.unrecognized_mods == []

    # Valid live 0.5.5 item has zero false-positive warnings
    valid_ring = """Item Class: Rings
Rarity: Rare
Vortex Finger
Prismatic Ring
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+145 to maximum Life
+38% to Fire Resistance
"""
    p_ok = parse_clipboard_item(valid_ring)
    assert p_ok.stale_base_warnings == []
    assert p_ok.unrecognized_mods == []

    # Chinese clipboard item should not false-positive on English stat matcher
    zh_bow = """物品类别: 弓
稀有度: 稀有
雷鸣之弦
狂热之弓
--------
物品等级: 82
--------
该装备的物理伤害提高 145%
+27% 火焰抗性
"""
    p_zh = parse_clipboard_item(zh_bow)
    assert p_zh.stale_base_warnings == []
    assert p_zh.unrecognized_mods == []


def test_p2_1_lazy_cli_imports_and_compact_fields_projection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    heavy_modules = [
        "poe2brain.cli.pob_cmds",
        "poe2brain.cli.craft_cmds",
        "poe2brain.cli.filter_cmds",
        "poe2brain.cli.trade_cmds",
        "poe2brain.cli.wiki_cmds",
        "poe2brain.cli.ninja_cmds",
        "poe2brain.cli.setup_cmds",
        "poe2brain.cli.translate_cmds",
        "poe2brain.cli.web_cmds",
        "poe2brain.mcp_server",
    ]
    probe = (
        "import json, sys, poe2brain.cli; "
        f"print(json.dumps([m for m in {heavy_modules!r} if m in sys.modules]))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(proc.stdout) == []

    # Running version --json should not import mcp_server or other subcommand modules
    probe_ver = (
        "import json, sys; "
        "from typer.testing import CliRunner; "
        "from poe2brain.cli import app; "
        "res = CliRunner().invoke(app, ['version', '--json', '--compact', '--fields', "
        "'version,patch,pob2_runtime_ready']); "
        "assert res.exit_code == 0, res.output; "
        f"leaked = [m for m in {heavy_modules!r} if m in sys.modules]; "
        "print(json.dumps({'out': res.stdout.strip(), 'leaked': leaked}))"
    )
    proc_ver = subprocess.run(
        [sys.executable, "-c", probe_ver],
        capture_output=True,
        text=True,
        check=True,
        env={
            **subprocess.os.environ,
            "POE2BRAIN_CACHE_DIR": str(tmp_path / "cache"),
            "POE2BRAIN_NO_UPDATE_CHECK": "1",
        },
    )
    info = json.loads(proc_ver.stdout)
    assert info["leaked"] == []
    assert "\n" not in info["out"]
    assert len(info["out"].encode("utf-8")) <= 300
    projected = json.loads(info["out"])
    assert set(projected.keys()) == {"version", "patch", "pob2_runtime_ready"}
