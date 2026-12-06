# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Round 3 Track 1 (`r3-fast-cli`) tests:
1. Sub-60ms pure-stdlib fast-paths (zero typer/click/rich/pydantic imports) + exact JSON parity.
2. S10 structured `error_code` envelopes + fast-reject for PoE1 XML / malformed codes / bad slots.
3. Compact <=340B human/Markdown `poe2 pob stats` output.
4. Default `--slim` on `poe2 bootstrap pob2` (`--full-repo` opt-in) + `.pob2_commit` + doctor.
"""

from __future__ import annotations

import base64
import gzip
import json
import os
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli.common import classify_error_code
from poe2brain.config import POB2_PINNED_COMMIT, get_pob2_paths
from poe2brain.pob import bootstrap as pob_bootstrap
from poe2brain.pob.slim import format_build_stats_compact
from poe2brain.setup.doctor import run_doctor


def _encode_share_code(xml: str) -> str:
    return base64.urlsafe_b64encode(zlib.compress(xml.encode("utf-8"))).decode("ascii")


def test_stdlib_fast_path_loads_zero_heavy_deps(tmp_path: Path) -> None:
    """Hot read-only CLI invocations must not import typer, click, rich, pydantic, or httpx."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "realm").write_text("international\n", encoding="utf-8")

    forbidden = ["typer", "click", "rich", "pydantic", "httpx", "poe2brain.mcp_server"]
    env = {
        **os.environ,
        "POE2BRAIN_CACHE_DIR": str(cache_dir),
        "POE2BRAIN_NO_UPDATE_CHECK": "1",
    }

    for argv in (
        ["--version"],
        ["version", "--json"],
        ["status", "--json"],
        ["pob", "slots", "--json"],
        ["pob", "daemon", "status", "--json"],
        ["wiki", "mechanic", "energy shield", "--json"],
        ["wiki", "companion", "--tameable", "--limit", "3", "--json"],
        ["pob", "load", "not-a-valid-code", "--json"],
        ["pob", "load", "<PathOfBuilding><Build/></PathOfBuilding>", "--json"],
    ):
        probe = (
            "import json, sys; "
            f"sys.argv = ['poe2', *{argv!r}]; "
            "from poe2brain.cli import main; "
            "rc = 0\n"
            "try:\n"
            "    main()\n"
            "except SystemExit as e:\n"
            "    rc = int(e.code or 0)\n"
            f"leaked = [m for m in {forbidden!r} if m in sys.modules]\n"
            "sys.stderr.write('PROBE_META::' + json.dumps({'rc': rc, 'leaked': leaked}) + '\\n')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        meta_line = next(
            ln for ln in proc.stderr.splitlines() if ln.startswith("PROBE_META::")
        )
        meta = json.loads(meta_line.split("::", 1)[1])
        assert meta["leaked"] == [], f"Heavy modules leaked on {argv}: {meta['leaked']}"
        expected_rc = 1 if argv[0] == "pob" and argv[1] == "load" else 0
        assert meta["rc"] == expected_rc, f"Unexpected rc on {argv}: {proc.stdout}"


def test_stdlib_fast_path_exact_json_parity_with_typer(tmp_path: Path) -> None:
    """Fast-path stdout JSON matches Typer CliRunner output identically."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "realm").write_text("international\n", encoding="utf-8")
    slots_dir = cache_dir / "pob_slots"
    slots_dir.mkdir()
    (slots_dir / "alpha.xml").write_text("<PathOfBuilding2/>", encoding="utf-8")
    (slots_dir / "beta.xml").write_text("<PathOfBuilding2/>", encoding="utf-8")

    env = {
        **os.environ,
        "POE2BRAIN_CACHE_DIR": str(cache_dir),
        "POE2BRAIN_NO_UPDATE_CHECK": "1",
    }

    cases = [
        ["version", "--json"],
        ["version", "--json", "--compact", "--fields", "version,patch,pob2_runtime_ready"],
        ["pob", "slots", "--json"],
        ["pob", "daemon", "status", "--json"],
        ["wiki", "mechanic", "energy shield", "--json"],
        ["wiki", "mechanic", "energy shield", "--compact", "--json"],
        ["wiki", "companion", "--tameable", "--limit", "5", "--json"],
        ["wiki", "companion", "turtle", "--limit", "3", "--json"],
    ]

    for args in cases:
        fast_proc = subprocess.run(
            [sys.executable, "-m", "poe2brain.cli", *args],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        typer_probe = (
            "import json; from typer.testing import CliRunner; from poe2brain.cli import app; "
            f"res = CliRunner().invoke(app, {args!r}); "
            "assert res.exit_code == 0, res.output; "
            "print(res.stdout, end='')"
        )
        typer_proc = subprocess.run(
            [sys.executable, "-c", typer_probe],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        assert json.loads(fast_proc.stdout) == json.loads(typer_proc.stdout), f"Mismatch on {args}"


def test_s10_structured_error_codes_fast_and_typer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """S10 fast-reject + Typer error envelopes emit stable machine-readable `error_code`."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "realm").write_text("international\n", encoding="utf-8")
    env = {
        **os.environ,
        "POE2BRAIN_CACHE_DIR": str(cache_dir),
        "POE2BRAIN_NO_UPDATE_CHECK": "1",
    }

    # 1. PoE1 XML inline -> POE2_CROSS_GAME_XML
    poe1_xml = "<PathOfBuilding><Build level='90' className='Witch'/></PathOfBuilding>"
    p1 = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "pob", "load", poe1_xml, "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p1.returncode == 1
    d1 = json.loads(p1.stdout)
    assert d1["ok"] is False
    assert d1["error_code"] == "POE2_CROSS_GAME_XML"
    assert d1["error_type"] == "ValueError"
    assert "PathOfBuilding2" in d1["error"]

    # 2. PoE1 XML file -> POE2_CROSS_GAME_XML
    poe1_file = tmp_path / "poe1_build.xml"
    poe1_file.write_text(poe1_xml, encoding="utf-8")
    p2 = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "pob", "load", str(poe1_file), "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p2.returncode == 1
    d2 = json.loads(p2.stdout)
    assert d2["error_code"] == "POE2_CROSS_GAME_XML"

    # 3. PoE1 share code (valid base64+zlib wrapping PoE1 XML) -> POE2_CROSS_GAME_XML
    poe1_code = _encode_share_code(poe1_xml)
    p3 = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "pob", "load", poe1_code, "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p3.returncode == 1
    assert json.loads(p3.stdout)["error_code"] == "POE2_CROSS_GAME_XML"

    # 4. Malformed share code -> POE2_MALFORMED_CODE
    p4 = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "pob", "load", "!!!not_a_share_code!!!", "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p4.returncode == 1
    d4 = json.loads(p4.stdout)
    assert d4["error_code"] == "POE2_MALFORMED_CODE"
    assert d4["error_type"] == "ValueError"

    # 5. Invalid slot name & unloaded slot -> POE2_INVALID_SLOT
    p5 = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "pob", "stats", "--slot", "../bad", "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p5.returncode == 1
    assert json.loads(p5.stdout)["error_code"] == "POE2_INVALID_SLOT"

    p6 = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "pob", "stats", "--slot", "nonexistent", "--json"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p6.returncode == 1
    assert json.loads(p6.stdout)["error_code"] == "POE2_INVALID_SLOT"

    # 6. Typer CliRunner path also attaches `error_code` without breaking `error_type`/`error`
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    runner = CliRunner()
    res = runner.invoke(app, ["pob", "stats", "--slot", "missing_slot", "--json"])
    assert res.exit_code == 1
    err = json.loads(res.stdout)
    assert err["ok"] is False
    assert err["error_type"] == "ValueError"
    assert err["error_code"] == "POE2_INVALID_SLOT"

    # 7. Unit checks on classify_error_code
    assert (
        classify_error_code(error_type="RemovedLeverError", message="old")
        == "POE2_REMOVED_LEVER"
    )
    assert (
        classify_error_code(error_type="ValueError", message="Invalid base64 PoB2 share code")
        == "POE2_MALFORMED_CODE"
    )
    assert (
        classify_error_code(
            error_type="ValueError",
            message="Unsupported root XML tag <PathOfBuilding>; expected <PathOfBuilding2>",
        )
        == "POE2_CROSS_GAME_XML"
    )
    assert classify_error_code(ValueError("generic bad input")) == "POE2_INVALID_INPUT"


def test_compact_human_build_stats_under_340_bytes() -> None:
    """Compact human summary is <= 340 B and keeps DPS, EHP, pools, Spirit, Res, Max Hits."""
    sample = {
        "slot": "main",
        "level": 97,
        "class_name": "Huntress",
        "ascendancy_name": "Amazon",
        "main_skill": "Ice Shot",
        "calculated_skill_group": 9,
        "source_skill_group": 9,
        "weapon_set": 1,
        "effective_dps": 237_993.11,
        "total_dps": 237_993.11,
        "total_ehp": 20_521.16,
        "life": 1824.0,
        "energy_shield": 200.0,
        "mana": 683.0,
        "spirit_calculated": True,
        "spirit_reserved": 100,
        "spirit_total": 139,
        "spirit_unreserved": 39,
        "fire_resist": 75.0,
        "cold_resist": 75.0,
        "lightning_resist": 75.0,
        "chaos_resist": 21.0,
        "chaos_immune": False,
        "phys_max_hit": 3340.0,
        "fire_max_hit": 11296.0,
        "cold_max_hit": 11296.0,
        "lightning_max_hit": 11296.0,
        "chaos_max_hit": 3877.0,
        "evasion": 12818.0,
        "armour": 587.0,
        "block_chance": 0.0,
        "deflection_chance": 91.0,
        "movement_speed_mod": 1.75,
        "attack_cast_speed": 2.27,
        "empty_slots_summary": "All core slots equipped",
    }
    rendered = format_build_stats_compact(sample)
    byte_len = len(rendered.encode("utf-8"))
    assert byte_len <= 340, f"Expected <= 340 B, got {byte_len} B:\n{rendered}"
    for expected_token in (
        "Lv97 Huntress/Amazon [main]",
        "Ice Shot",
        "DPS 237,993",
        "EHP 20,521",
        "Life 1,824",
        "ES 200",
        "Spirit 100/139 (+39)",
        "Res 75/75/75/21%",
        "MaxHit Phys 3,340 / Ele 11,296 / Chaos 3,877",
    ):
        assert expected_token in rendered, f"Missing {expected_token!r} in:\n{rendered}"


def test_slim_default_bootstrap_and_pob2_commit_marker_for_doctor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`slim_pob2_tree` writes `.pob2_commit`; doctor & version read it when `.git` is stripped;
    `poe2 bootstrap pob2` defaults to `--slim` with `--full-repo` opt-in.
    """
    pob2_root = tmp_path / "pob2"
    repo_dir = pob2_root / "PathOfBuilding-PoE2"
    src_dir = repo_dir / "src"
    runtime_dir = repo_dir / "runtime"
    bin_dir = pob2_root / "bin"

    (src_dir / "HeadlessWrapper.lua").parent.mkdir(parents=True, exist_ok=True)
    (src_dir / "HeadlessWrapper.lua").write_text("-- headless\n", encoding="utf-8")
    (runtime_dir / "lua").mkdir(parents=True, exist_ok=True)
    (runtime_dir / "lua" / "dkjson.lua").write_text("return {}\n", encoding="utf-8")
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "luajit").write_bytes(b"fake-luajit")
    os.chmod(bin_dir / "luajit", 0o755)
    (bin_dir / "lua-utf8.so").write_bytes(b"fake-utf8")

    # Seed .git/HEAD pointing to the pinned commit (NO manifest.json!)
    (repo_dir / ".git" / "objects").mkdir(parents=True, exist_ok=True)
    (repo_dir / ".git" / "HEAD").write_text(f"{POB2_PINNED_COMMIT}\n", encoding="utf-8")
    (repo_dir / ".git" / "objects" / "pack.bin").write_bytes(b"X" * 40_000)
    (src_dir / "Assets").mkdir(parents=True, exist_ok=True)
    (src_dir / "Assets" / "bg.png").write_bytes(b"P" * 10_000)

    monkeypatch.setattr(
        pob_bootstrap,
        "_verify_headless_pob2_smoke",
        lambda paths: (paths.src_dir / "HeadlessWrapper.lua").is_file(),
    )
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(pob2_root))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    # 1. Default `poe2 bootstrap pob2 --json` (NO --slim flag) defaults to slim=True!
    runner = CliRunner()
    res_default = runner.invoke(app, ["bootstrap", "pob2", "--json"])
    assert res_default.exit_code == 0, res_default.output
    data_default = json.loads(res_default.stdout)
    assert data_default["ok"] is True
    assert data_default["slim"] is True
    assert not (repo_dir / ".git").exists()
    assert not (src_dir / "Assets").exists()

    # 2. `.pob2_commit` marker was written inside repo_dir with the verified commit SHA
    marker = repo_dir / pob_bootstrap.POB2_COMMIT_MARKER_FILENAME
    assert marker.is_file()
    marker_data = json.loads(marker.read_text(encoding="utf-8"))
    assert marker_data["pob2_commit"] == POB2_PINNED_COMMIT
    assert marker_data["slim"] is True

    # 3. Even with NO manifest.json and NO .git, bootstrap/doctor/version all report pinned match!
    assert not (pob2_root / "manifest.json").exists()
    paths = get_pob2_paths(pob2_root)
    assert pob_bootstrap.read_pob2_manifest_commit(paths) == POB2_PINNED_COMMIT
    assert pob_bootstrap.is_pob2_commit_current(paths) is True
    assert pob_bootstrap.is_pob2_slim(paths) is True

    diag = run_doctor(check_network=False, home=tmp_path)
    assert diag["pob2_runtime_ready"] is True
    assert diag["pob2_commit"] == POB2_PINNED_COMMIT
    assert diag["pob2_commit_matches_pinned"] is True
    assert diag["pob2_slim"] is True
    issue_codes = {i["code"] for i in diag["issues"]}
    assert "pob2_outdated" not in issue_codes
    assert "pob2_missing" not in issue_codes

    # 4. `--full-repo` opt-in keeps full mode (`slim: False`)
    called_full: list[bool] = []
    import poe2brain.cli.setup_cmds as setup_cmds

    def _fake_full_bootstrap(**_kw: Any) -> dict[str, Any]:
        called_full.append(True)
        return {"ok": True, "output": "full repo ready", "status": {}}

    monkeypatch.setattr(setup_cmds, "run_bootstrap_script", _fake_full_bootstrap)
    res_full = runner.invoke(app, ["bootstrap", "pob2", "--full-repo", "--json"])
    assert res_full.exit_code == 0, res_full.output
    data_full = json.loads(res_full.stdout)
    assert data_full["ok"] is True
    assert data_full["slim"] is False
    assert called_full == [True]


def test_real_daemon_fast_pob_stats_parity_and_compact(tmp_path: Path) -> None:
    """Live warm-daemon smoke test: fast-path `pob stats` matches Typer & stays <=340B human."""
    fixture_path = Path(__file__).parent / "fixtures" / "sample_builds_0.5.5.json.gz"
    with gzip.open(fixture_path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    code_a = next(
        r["pob_code"]
        for r in rows
        if r["fixture_id"] == "ninja-2026-10-11-huntress-amazon-ice-shot-182e794cb5d9"
    )

    poe2_bin = Path(sys.executable).parent / "poe2"
    if not poe2_bin.is_file():
        pytest.skip("poe2 console script not present alongside sys.executable")

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "realm").write_text("international\n", encoding="utf-8")
    env = {
        **os.environ,
        "POE2BRAIN_CACHE_DIR": str(cache_dir),
        "POE2BRAIN_POB2_DIR": str(get_pob2_paths().root_dir),
        "POE2BRAIN_NO_UPDATE_CHECK": "1",
    }

    try:
        subprocess.run(
            [str(poe2_bin), "pob", "daemon", "start", "--json"],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [str(poe2_bin), "pob", "load", code_a, "--slot", "t_fast", "--json"],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        # Warm LRU
        r_slim = subprocess.run(
            [str(poe2_bin), "pob", "stats", "--slot", "t_fast", "--json"],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        r_full = subprocess.run(
            [str(poe2_bin), "pob", "stats", "--slot", "t_fast", "--full", "--json"],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        r_human = subprocess.run(
            [str(poe2_bin), "pob", "stats", "--slot", "t_fast"],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

        slim_data = json.loads(r_slim.stdout)
        full_data = json.loads(r_full.stdout)
        assert slim_data["_payload_mode"] == "slim"
        assert "_payload_mode" not in full_data
        assert full_data["fire_resist_overcap"] == pytest.approx(13.0, abs=0.5)
        assert full_data["effective_dps"] > 200_000
        assert len(r_human.stdout.encode("utf-8")) <= 340
    finally:
        subprocess.run(
            [str(poe2_bin), "pob", "daemon", "stop", "--json"],
            env=env,
            capture_output=True,
            text=True,
        )
