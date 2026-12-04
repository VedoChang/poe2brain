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
