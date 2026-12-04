# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import (
    get_preferred_language,
    normalize_language_code,
    set_preferred_language,
)
from poe2brain.i18n.resolver import chinese_build_report, format_audit_zh
from poe2brain.knowledge.meta import MetaService
from poe2brain.models.builds import BuildStats
from poe2brain.pob.audit import _detect_unmodeled_poe2_mechanics
from poe2brain.pob.daemon import (
    Pob2SocketDaemon,
    daemon_status,
    is_daemon_alive,
    stop_background_daemon,
)


def test_blood_mage_sanguimancy_is_free_entry_0_points() -> None:
    bm = MetaService().inspect_ascendancy("Blood Mage").ascendancies[0]
    by_name = {n.name: n for n in bm.notables}
    assert by_name["Sanguimancy"].is_free_entry is True
    assert by_name["Sanguimancy"].min_points == 0
    assert by_name["Sunder the Flesh"].is_free_entry is False
    assert by_name["Sunder the Flesh"].min_points == 2
    assert by_name["Gore Spike"].min_points == 4

    # Other ascendancies do NOT get false free-entry markers
    gemling = MetaService().inspect_ascendancy("Gemling Legionnaire").ascendancies[0]
    assert all(not n.is_free_entry for n in gemling.notables)


def test_unmodeled_poe2_skill_warning_gate() -> None:
    stats = BuildStats(
        main_skill="Tempest Bell",
        active_skills=["Tempest Bell", "Cast on Critical", "Infernal Cry"],
        keystones=["Hollow Palm Technique"],
    )
    warnings = _detect_unmodeled_poe2_mechanics(stats, None, has_headhunter=True)
    codes = {w.code for w in warnings}
    assert "unmodeled_tempest_bell" in codes
    assert "unmodeled_meta_trigger_energy" in codes
    assert "unmodeled_infernal_cry_empower" in codes
    assert "unmodeled_fists_of_stone_combo" in codes
    assert "unmodeled_headhunter_buffs" in codes


def test_persistent_trilingual_language_and_zh_tw_localization(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    assert get_preferred_language() == "en"
    assert normalize_language_code("tw") == "zh-TW"
    assert normalize_language_code("zh") == "zh-CN"

    runner = CliRunner()
    res_set = runner.invoke(app, ["lang", "zh-TW", "--json"])
    assert res_set.exit_code == 0, res_set.output
    data = json.loads(res_set.stdout)
    assert data["language"] == "zh-TW"
    assert data["changed"] is True
    assert get_preferred_language() == "zh-TW"

    sample = {"class_name": "Witch", "ascendancy_name": "Blood Mage", "active_skills": ["Spark"]}
    localized_tw = chinese_build_report(sample, display=False, locale="zh-TW")
    assert "names_zh" in localized_tw
    assert "class" in localized_tw["names_zh"]
    # Traditional Chinese audit prose converts simplified characters (e.g. 能量护盾 -> 能量護盾)
    audit_dict = {
        "configured_boss": "None",
        "audited_boss": "Pinnacle",
        "dps_inflation_pct": 0.0,
        "ehp_inflation_pct": 0.0,
        "raw_stats": BuildStats().model_dump(mode="json"),
        "sustainable_pinnacle_stats": BuildStats(energy_shield=5000.0).model_dump(mode="json"),
        "warning_codes": [],
        "bottleneck_codes": [],
        "weapon_swap_audit": None,
        "hc_rip_risks": [],
        "stripped_flags": [],
        "unparsed_modifiers": [],
        "unmodeled_mechanics": [
            {
                "code": "unmodeled_tempest_bell",
                "skill_or_item": "Tempest Bell",
                "severity": "high",
                "reason": "Combo pulses unmodeled.",
            }
        ],
    }
    zh_tw_text = format_audit_zh(audit_dict, locale="zh-TW")
    assert "能量護盾" in zh_tw_text
    assert "Tempest Bell" in zh_tw_text

    # Reset back to en
    set_preferred_language("en")
    assert get_preferred_language() == "en"


def test_pob_socket_daemon_idle_auto_shutdown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "very_long_cache_dir_for_af_unix"))
    from poe2brain.pob.daemon import default_daemon_socket_path

    sock = default_daemon_socket_path()
    daemon = Pob2SocketDaemon(socket_path=sock, lazy=True, idle_shutdown_seconds=0.3)
    daemon.start()
    try:
        assert is_daemon_alive(sock) is True
        st = daemon_status(sock)
        assert st["running"] is True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and daemon.is_running:
            time.sleep(0.05)
        assert daemon.is_running is False
    finally:
        daemon.close()
    res = stop_background_daemon(sock)
    assert res["stopped"] is True


def test_ritualist_parallel_entry_bridges_annotated_and_enumerated() -> None:
    svc = MetaService()
    rit = svc.inspect_ascendancy("Ritualist", blind=True).primary
    assert rit is not None
    unfurled = next(n for n in rit.notables if n.name == "Unfurled Finger")
    assert len(unfurled.entry_small_choices) == 3
    joined_choices = " | ".join(unfurled.entry_small_choices)
    assert "Reduced Resistances" in joined_choices
    assert "Reduced Spirit" in joined_choices
    assert "Reduced Mana" in joined_choices

    tagged_smalls = [s for s in rit.small_passives if s.exclusive_entry_for == "Unfurled Finger"]
    assert len(tagged_smalls) == 3

    # Identical duplicate small passives on Invoker should NOT be flagged as distinct-stat choices
    inv = svc.inspect_ascendancy("Invoker", blind=True).primary
    assert inv is not None
    assert all(not n.entry_small_choices for n in inv.notables)

    from poe2brain.pob.day0_probe import _all_shortest_notable_paths

    paths = _all_shortest_notable_paths(svc._resolve_tree_data_dict(), "Ritualist")
    assert len(paths["Unfurled Finger"]) == 3
    assert len(paths["Mystic Attunement"]) == 3


def test_bootstrap_auto_cn_mirror_and_fast_connect_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import httpx

    import poe2brain.pob.bootstrap as boot
    from poe2brain.config import GameRealm, set_game_realm

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.CN)

    seen_cn: list[bool] = []

    def fake_posix(paths, *, force=False, timeout=240.0, cn=False, mirror=None):
        seen_cn.append(cn)
        return paths

    def fake_win(paths, *, force=False, cn=False, mirror=None, pob2_app_dir=None):
        seen_cn.append(cn)
        return paths

    monkeypatch.setattr(boot, "_bootstrap_posix_python", fake_posix)
    monkeypatch.setattr(boot, "_bootstrap_windows", fake_win)
    monkeypatch.setattr(boot, "BOOTSTRAP_SCRIPT_PATH", tmp_path / "missing.sh")

    boot.bootstrap_pob2_runtime(pob2_dir=tmp_path / "pob2", force=True)
    assert seen_cn == [True]

    boot.bootstrap_pob2_runtime(pob2_dir=tmp_path / "pob2", force=True, cn=False)
    assert seen_cn == [True, False]

    # Verify fail-fast connect timeout in _download_with_mirror_fallback
    captured_timeouts: list[httpx.Timeout] = []

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_bytes(self, chunk_size=131072):
            yield b"ok"

    class _FakeClient:
        def __init__(self, *, headers=None, follow_redirects=True, timeout=None):
            captured_timeouts.append(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url):
            return _FakeResp()

    monkeypatch.setattr(boot.httpx, "Client", _FakeClient)
    out_file = tmp_path / "test.zip"
    boot._download_with_mirror_fallback("https://github.com/org/repo/archive/abc.zip", out_file)
    assert len(captured_timeouts) == 1
    assert isinstance(captured_timeouts[0], httpx.Timeout)
    assert captured_timeouts[0].connect is not None and captured_timeouts[0].connect <= 12.0
