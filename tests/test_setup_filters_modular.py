# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Public contract tests for modularized `poe2brain.setup` and `poe2brain.filters.theme_presets`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from poe2brain import setup as setup_pkg
from poe2brain import setup_tools
from poe2brain.config import GameRealm
from poe2brain.filters import theme_presets, themes
from poe2brain.filters.theme_presets import (
    CVD_AUDIT_TIERS,
    CVD_PROMPT_KEYWORDS,
    CVD_SAFE_COLOR_REMAP,
    LOOK_CVD_KEYWORDS,
    LOOK_SOUND_STYLE_KEYWORDS,
    LOOK_WARM_NIGHT_KEYWORDS,
    LOOK_ZH_VOICE_KEYWORDS,
    NAMED_SWATCHES,
    POE_COLOR_PALETTE,
    PROMPT_PRESET_KEYWORDS,
    THEME_PRESETS,
    TIER_ALIASES,
    TIER_HIERARCHY,
    ThemePresetSpec,
    TierPresetSpec,
    build_builtin_presets,
)
from poe2brain.filters.themes import (
    BUILTIN_THEME_PRESETS,
    audit_theme_cvd,
    compose_theme,
    compute_cie_delta_e,
    compute_wcag_contrast,
    ensure_wcag_contrast,
    get_visual_theme,
    list_visual_themes,
    parse_look_intent,
    simulate_cvd_color,
)
from poe2brain.models.filters import ColorVisionDeficiency, RgbaColor
from poe2brain.setup import doctor, mcp_clients, uninstall, updater


def test_setup_package_and_facade_symbol_identity() -> None:
    expected_from_mcp = (
        "CORE_MCP_TOOL_NAMES",
        "SUPPORTED_MCP_CLIENTS",
        "SUPPORTED_MCP_PROFILES",
        "build_mcp_server_entry",
        "detect_installed_clients",
        "resolve_uv_executable",
        "setup_mcp_clients",
    )
    for name in expected_from_mcp:
        assert getattr(setup_pkg, name) is getattr(mcp_clients, name)
        assert getattr(setup_tools, name) is getattr(mcp_clients, name)

    expected_from_updater = (
        "AUTO_UPDATE_LOCK_FILENAME",
        "AUTO_UPDATE_LOCK_STALE_SECONDS",
        "AUTO_UPDATE_RETRY_COOLDOWN_SECONDS",
        "CN_GITHUB_MIRRORS",
        "CN_PYPI_FALLBACK_URL",
        "CN_PYPI_INDEX_URL",
        "CN_PYTHON_INSTALL_MIRROR",
        "MCP_RELOAD_HINT",
        "UPDATE_CHECK_TTL_SECONDS",
        "UPDATE_FAILURE_BACKOFF_SECONDS",
        "UPDATE_NOTIFY_SNOOZE_SECONDS",
        "clear_update_check_cache",
        "detect_install_kind",
        "detect_package_manager",
        "format_upgrade_command",
        "get_auto_update_lock_path",
        "get_update_status",
        "is_auto_updatable_install_kind",
        "is_auto_update_disabled",
        "is_update_check_disabled",
        "mark_update_notified",
        "maybe_sync_installed_setup_on_version_change",
        "maybe_trigger_auto_update",
        "parse_version_tuple",
        "resolve_uvx_executable",
        "run_background_auto_update",
        "run_update",
    )
    for name in expected_from_updater:
        assert getattr(setup_pkg, name) is getattr(updater, name)
        assert getattr(setup_tools, name) is getattr(updater, name)

    assert setup_pkg.run_doctor is doctor.run_doctor
    assert setup_tools.run_doctor is doctor.run_doctor
    assert setup_pkg.run_uninstall is uninstall.run_uninstall
    assert setup_tools.run_uninstall is uninstall.run_uninstall
    assert setup_tools._pull_git_checkout is updater._pull_git_checkout
    assert setup_tools._refresh_archive_checkout is updater._refresh_archive_checkout


def test_setup_mcp_clients_and_uninstall_via_submodules(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)

    entry = mcp_clients.build_mcp_server_entry(repo_dir=repo, profile="core", uv_path="/bin/uv")
    assert entry["command"] == "/bin/uv"
    assert entry["args"][-2:] == ["--profile", "core"]

    with pytest.raises(ValueError, match="Unsupported MCP profile"):
        mcp_clients.build_mcp_server_entry(repo_dir=repo, profile="invalid")

    res = mcp_clients.setup_mcp_clients(
        ["cursor"], profile="full", repo_dir=repo, uv_path="/bin/uv", home=home
    )
    assert res["ok"] is True
    detected = mcp_clients.detect_installed_clients(home=home)
    assert detected["cursor"]["detected"] is True
    assert detected["cursor"]["configured"] is True

    removed = uninstall.run_uninstall(
        remove_cache=False, remove_mcp=True, repo_dir=repo, home=home
    )
    assert removed["ok"] is True
    assert len(removed["removed_mcp_configs"]) == 1
    assert mcp_clients.detect_installed_clients(home=home)["cursor"]["configured"] is False


def test_setup_updater_helpers_and_facade_monkeypatch_propagation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert updater.parse_version_tuple("0.2.6") == (0, 2, 6)
    assert updater.parse_version_tuple("1.0") == (1, 0, 0)
    assert updater.parse_version_tuple(None) == (0, 0, 0)

    git_repo = tmp_path / "git_repo"
    (git_repo / ".git").mkdir(parents=True)
    assert updater.detect_install_kind(git_repo) == "git"

    archive_repo = tmp_path / "archive_repo"
    archive_repo.mkdir()
    (archive_repo / "pyproject.toml").write_text(
        '[project]\nname = "poe2brain"\n', encoding="utf-8"
    )
    assert updater.detect_install_kind(archive_repo) == "archive"

    pkg_dir = tmp_path / "pkg_only"
    pkg_dir.mkdir()
    assert updater.detect_install_kind(pkg_dir) == "package"
    assert "--index-url" in updater.format_upgrade_command(
        pkg_dir, realm=GameRealm.CN, install_kind="package"
    )
    assert "uvx --refresh" in updater.format_upgrade_command(
        pkg_dir, realm=GameRealm.INTERNATIONAL, install_kind="package"
    )

    # Monkeypatches applied to `poe2brain.setup_tools.subprocess.run` and `.httpx.Client`
    # must reach `poe2brain.setup.updater`.
    seen_cmds: list[list[str]] = []

    class _FakeProc:
        def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def _fake_run(cmd: list[str], **_kwargs: Any) -> _FakeProc:
        seen_cmds.append(list(cmd))
        return _FakeProc(0, stdout="")

    monkeypatch.setattr("poe2brain.setup_tools.subprocess.run", _fake_run)
    ok, _out, _err, dirty = updater._pull_git_checkout(git_repo, cn=False)
    assert ok is True
    assert dirty == []
    assert any("pull" in c for c in seen_cmds)

    real_client = httpx.Client
    seen_urls: list[str] = []

    def _mock_client(*args: Any, **kwargs: Any) -> httpx.Client:
        def _handler(req: httpx.Request) -> httpx.Response:
            seen_urls.append(str(req.url))
            return httpx.Response(
                200,
                text=json.dumps(
                    {
                        "latest_version": "0.9.9",
                        "latest_poe2_patch": "0.5.5",
                        "live_poe2_patch": "0.5.5",
                    }
                ),
            )

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr("poe2brain.setup_tools.httpx.Client", _mock_client)
    status = updater.get_update_status(force_refresh=True, allow_in_tests=True)
    assert status.latest_version == "0.9.9"
    assert len(seen_urls) == 1

    updater.clear_update_check_cache()


def test_setup_doctor_submodule_contract(tmp_path: Path) -> None:
    report = doctor.run_doctor(check_network=False, home=tmp_path)
    assert report["patch"] == "0.5.5"
    assert isinstance(report["clients"], dict)
    assert isinstance(report["issues"], list)
    assert report["network"] is None


def test_theme_presets_static_contracts_and_tables() -> None:
    expected_presets = {
        "forbidden_abyss",
        "solaris_gold",
        "vaal_blood",
        "cyberpunk_neon",
        "darkmode_obsidian",
        "cobalt_arcane",
        "zen_minimal",
        "colorblind_safe",
    }
    expected_tiers = {
        "s_plus",
        "s",
        "a",
        "b",
        "c",
        "d",
        "build_upgrade",
        "waystone_high",
        "waystone_prog",
        "chancing",
        "gold_high",
        "gold_low",
    }
    assert set(THEME_PRESETS) == expected_presets
    assert set(BUILTIN_THEME_PRESETS) == expected_presets

    for preset_id, spec in THEME_PRESETS.items():
        assert isinstance(spec, ThemePresetSpec)
        assert spec.id == preset_id
        assert set(spec.tiers) == expected_tiers
        for tier_spec in spec.tiers.values():
            assert isinstance(tier_spec, TierPresetSpec)

    assert len(POE_COLOR_PALETTE) == 11
    assert "gold" in NAMED_SWATCHES and "金色" in NAMED_SWATCHES
    assert "deuteranopia" in CVD_PROMPT_KEYWORDS and "色盲" in CVD_PROMPT_KEYWORDS
    assert len(PROMPT_PRESET_KEYWORDS) >= 7
    assert TIER_ALIASES["divine"] == "s_plus" and TIER_ALIASES["引路石"] == "waystone_high"
    assert len(CVD_AUDIT_TIERS) == 11
    assert CVD_SAFE_COLOR_REMAP == {"Red": "Orange", "Green": "Cyan"}
    assert len(TIER_HIERARCHY) == 6
    assert len(LOOK_CVD_KEYWORDS) == 4
    assert "2am" in LOOK_WARM_NIGHT_KEYWORDS and "护耳" in LOOK_WARM_NIGHT_KEYWORDS
    assert len(LOOK_SOUND_STYLE_KEYWORDS) == 6
    assert "中文语音" in LOOK_ZH_VOICE_KEYWORDS

    rebuilt = build_builtin_presets(themes._mk_tier)
    assert set(rebuilt) == expected_presets
    for pid in expected_presets:
        assert rebuilt[pid].model_dump() == BUILTIN_THEME_PRESETS[pid].model_dump()


def test_themes_reexports_color_math_and_look_parsing() -> None:
    assert themes.THEME_PRESETS is theme_presets.THEME_PRESETS
    assert themes.TIER_HIERARCHY is theme_presets.TIER_HIERARCHY
    assert themes.build_builtin_presets is theme_presets.build_builtin_presets
    assert len(list_visual_themes()) == len(THEME_PRESETS)

    cb = get_visual_theme("colorblind_safe")
    audit = audit_theme_cvd(cb, require_unique_shapes=True)
    assert audit.cvd_safe is True

    white = RgbaColor(r=255, g=255, b=255, a=255)
    black = RgbaColor(r=0, g=0, b=0, a=255)
    assert compute_wcag_contrast(white, black) == 21.0
    adjusted, ratio = ensure_wcag_contrast(RgbaColor(r=40, g=40, b=40, a=255), black, min_ratio=4.5)
    assert ratio >= 4.5
    assert adjusted.r > 40

    sim = simulate_cvd_color((235, 45, 55), ColorVisionDeficiency.DEUTERANOPIA)
    assert compute_cie_delta_e((235, 45, 55), sim) > 0.0

    composed = compose_theme("cyberpunk neon with hot pink and cyan, huge text on divines")
    assert composed.base_preset == "cyberpunk_neon"
    assert composed.tiers["s_plus"].font_size == 45
    assert all(st.contrast_ratio >= 4.5 for st in composed.tiers.values())

    intent_en = parse_look_intent("red-green colorblind safe, 2am warm night ritual gong")
    assert intent_en == {
        "cvd_safe": "deuteranopia",
        "warm_night_mode": True,
        "sound_style": "ritual_gong",
        "voice_language": "en",
    }
    intent_zh = parse_look_intent("护耳模式，中文语音大货播报，蓝黄色盲")
    assert intent_zh == {
        "cvd_safe": "tritanopia",
        "warm_night_mode": True,
        "sound_style": "voice_callout",
        "voice_language": "zh",
    }
