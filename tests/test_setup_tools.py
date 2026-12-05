# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for zero-JSON MCP setup, core MCP profile, CN mirror fallback, doctor & uninstall."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import POB2_PINNED_COMMIT, GameRealm, get_pob2_paths, set_game_realm
from poe2brain.mcp_server import _MCP_TOOL_REGISTRY, get_mcp_server
from poe2brain.pob.bootstrap import (
    _candidate_github_urls,
    is_pob2_commit_current,
    read_pob2_manifest_commit,
)
from poe2brain.setup_tools import (
    CORE_MCP_TOOL_NAMES,
    build_mcp_server_entry,
    get_update_status,
    mark_update_notified,
    run_doctor,
    run_uninstall,
    run_update,
    setup_mcp_clients,
)


def test_core_mcp_profile_tool_subset_is_valid() -> None:
    registered_names = {fn.__name__ for fn in _MCP_TOOL_REGISTRY}
    assert CORE_MCP_TOOL_NAMES.issubset(registered_names)

    full_server = get_mcp_server("full")
    core_server = get_mcp_server("core")
    full_tools = set(full_server._tool_manager._tools.keys())
    core_tools = set(core_server._tool_manager._tools.keys())
    assert len(full_tools) >= 44
    assert core_tools == CORE_MCP_TOOL_NAMES
    assert {"poe2_filter_restyle", "poe2_filter_generate", "poe2_plan_upgrades"} <= core_tools


def test_candidate_github_urls_ordering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POE2BRAIN_GITHUB_MIRROR", raising=False)
    raw = "https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/archive/abc.zip"

    default_urls = _candidate_github_urls(raw)
    assert default_urls[0] == raw
    assert len(default_urls) >= 3

    cn_urls = _candidate_github_urls(raw, cn=True)
    assert cn_urls[0].startswith("https://ghfast.top/")
    assert cn_urls[-1] == raw

    custom_urls = _candidate_github_urls(raw, mirror="https://my-mirror.example")
    assert custom_urls == [f"https://my-mirror.example/{raw}", raw]


def test_setup_mcp_clients_and_uninstall_roundtrip(tmp_path: Path) -> None:
    fake_repo = tmp_path / "poe2brain"
    fake_repo.mkdir()
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    (fake_home / ".cursor").mkdir()
    (fake_home / ".codex").mkdir()

    cursor_cfg = fake_home / ".cursor" / "mcp.json"
    cursor_cfg.write_text(
        json.dumps({"mcpServers": {"other": {"command": "node", "args": ["x.js"]}}}),
        encoding="utf-8",
    )

    res = setup_mcp_clients(
        ["cursor", "codex", "cherry"],
        profile="core",
        repo_dir=fake_repo,
        uv_path="/usr/local/bin/uv",
        home=fake_home,
    )
    assert res["ok"] is True
    assert res["profile"] == "core"
    assert res["tool_count"] == len(CORE_MCP_TOOL_NAMES)
    assert "--profile" in res["entry"]["args"]
    assert "core" in res["entry"]["args"]

    cursor_after = json.loads(cursor_cfg.read_text(encoding="utf-8"))
    assert "other" in cursor_after["mcpServers"]
    assert cursor_after["mcpServers"]["poe2brain"]["command"] == "/usr/local/bin/uv"

    codex_cfg = fake_home / ".codex" / "config.toml"
    codex_text = codex_cfg.read_text(encoding="utf-8")
    assert "[mcp_servers.poe2brain]" in codex_text
    assert '"--profile", "core"' in codex_text

    assert "cherry" in res["clients"]
    assert "poe2brain" in res["clients"]["cherry"]["json"]
    assert "assistant_prompt_zh" in res["clients"]["cherry"]

    ag_res = setup_mcp_clients(
        ["antigravity", "windsurf"],
        profile="core",
        repo_dir=fake_repo,
        uv_path="/usr/local/bin/uv",
        home=fake_home,
    )
    assert Path(ag_res["clients"]["antigravity"]["path"]).is_file()
    assert Path(ag_res["clients"]["windsurf"]["path"]).is_file()

    setup_mcp_clients(
        ["codex"],
        profile="full",
        repo_dir=fake_repo,
        uv_path="/usr/local/bin/uv",
        home=fake_home,
    )
    codex_full = codex_cfg.read_text(encoding="utf-8")
    assert codex_full.count("[mcp_servers.poe2brain]") == 1
    assert "--profile" not in codex_full

    un = run_uninstall(remove_cache=False, remove_mcp=True, repo_dir=fake_repo, home=fake_home)
    assert un["ok"] is True
    assert str(cursor_cfg) in un["removed_mcp_configs"]
    assert str(codex_cfg) in un["removed_mcp_configs"]
    assert "poe2brain" not in json.loads(cursor_cfg.read_text(encoding="utf-8"))["mcpServers"]
    assert "other" in json.loads(cursor_cfg.read_text(encoding="utf-8"))["mcpServers"]
    assert "[mcp_servers.poe2brain]" not in codex_cfg.read_text(encoding="utf-8")


def test_build_entry_and_doctor_smoke(tmp_path: Path) -> None:
    entry = build_mcp_server_entry(repo_dir=tmp_path, profile="full", uv_path="uv")
    assert entry["args"][0] == "--directory"
    assert entry["args"][-1] == "poe2brain-mcp"

    diag = run_doctor(check_network=False, home=tmp_path)
    assert diag["patch"] == "0.5.5"
    assert "cn_mirrors" in diag
    assert "mirror.nju.edu.cn" in diag["cn_mirrors"]["python_install"]
    assert "update" in diag


def test_update_check_feature_snooze_and_patch_outdated_alert(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_NO_UPDATE_CHECK", raising=False)
    monkeypatch.delenv("NO_UPDATE_NOTIFIER", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("POE2BRAIN_VERSION_CHECK_URL", raising=False)
    set_game_realm(GameRealm.CN)

    seen_urls: list[str] = []
    remote_payload: dict[str, Any] = {
        "ok": True,
        "latest_version": "0.9.0",
        "latest_poe2_patch": "0.5.5",
        "live_poe2_patch": "0.5.5",
    }

    def _handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        return httpx.Response(200, json=remote_payload)

    transport = httpx.MockTransport(_handler)
    now = 1_700_000_000.0

    first = get_update_status(
        allow_in_tests=True,
        transport=transport,
        now_fn=lambda: now,
    )
    assert seen_urls[0].startswith("https://cn.poe2brain.clifan.com/api/version")
    assert len(seen_urls) == 1
    assert first.update_available is True
    assert first.patch_outdated is False
    assert first.should_notify is True
    assert "--cn" in first.upgrade_command

    mark_update_notified("0.9.0", now_fn=lambda: now)
    cached_within_ttl = get_update_status(
        allow_in_tests=True,
        transport=transport,
        now_fn=lambda: now + 600.0,
    )
    assert len(seen_urls) == 1
    assert cached_within_ttl.update_available is True
    assert cached_within_ttl.should_notify is False

    after_snooze = get_update_status(
        allow_in_tests=True,
        transport=transport,
        now_fn=lambda: now + 90_000.0,
    )
    assert len(seen_urls) == 2
    assert after_snooze.should_notify is True

    remote_payload.update(
        {
            "latest_version": "1.0.0",
            "latest_poe2_patch": "1.0.0",
            "live_poe2_patch": "1.0.0",
        }
    )
    patch_flip = get_update_status(
        force_refresh=True,
        allow_in_tests=True,
        transport=transport,
        now_fn=lambda: now + 90_100.0,
    )
    assert patch_flip.patch_outdated is True
    assert patch_flip.should_notify is True
    mark_update_notified("1.0.0", now_fn=lambda: now + 90_100.0)
    still_urgent = get_update_status(
        allow_in_tests=True,
        transport=transport,
        now_fn=lambda: now + 90_200.0,
    )
    assert still_urgent.patch_outdated is True
    assert still_urgent.should_notify is True


def test_update_check_toml_fallback_when_json_endpoints_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_NO_UPDATE_CHECK", raising=False)
    monkeypatch.delenv("NO_UPDATE_NOTIFIER", raising=False)
    monkeypatch.delenv("CI", raising=False)

    toml_body = (
        '[project]\nname = "poe2brain"\nversion = "1.2.0"\n'
        'description = "Agent-native Path of Exile 2 intelligence engine: Patch 1.0.0"\n'
    )

    def _handler(req: httpx.Request) -> httpx.Response:
        if str(req.url).endswith("pyproject.toml"):
            return httpx.Response(200, text=toml_body)
        return httpx.Response(503, text="unavailable")

    status = get_update_status(
        allow_in_tests=True,
        transport=httpx.MockTransport(_handler),
    )
    assert status.latest_version == "1.2.0"
    assert status.latest_poe2_patch == "1.0.0"
    assert status.update_available is True
    assert status.patch_outdated is True


def test_pob2_manifest_commit_drift_detection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pob_root = tmp_path / "pob2"
    paths = get_pob2_paths(pob_root)
    assert read_pob2_manifest_commit(paths) is None
    assert is_pob2_commit_current(paths) is None

    paths.src_dir.mkdir(parents=True)
    paths.runtime_lua_dir.mkdir(parents=True)
    paths.bin_dir.mkdir(parents=True)
    (paths.src_dir / "HeadlessWrapper.lua").write_text("-- stub\n", encoding="utf-8")
    (paths.runtime_lua_dir / "dkjson.lua").write_text("-- stub\n", encoding="utf-8")
    paths.luajit_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    paths.luajit_bin.chmod(0o755)
    paths.luautf8_lib.write_bytes(b"stub")

    (pob_root / "manifest.json").write_text(
        json.dumps({"pob2_commit": "0000000000000000000000000000000000000000"}),
        encoding="utf-8",
    )
    assert is_pob2_commit_current(paths) is False

    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(pob_root))
    diag = run_doctor(check_network=False, home=tmp_path)
    issue_codes = {i["code"] for i in diag["issues"]}
    assert "pob2_outdated" in issue_codes

    (pob_root / "manifest.json").write_text(
        json.dumps({"pob2_commit": POB2_PINNED_COMMIT}),
        encoding="utf-8",
    )
    assert is_pob2_commit_current(paths) is True


def test_archive_refresh_and_run_update_child_bootstrap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    repo_dir = tmp_path / "zip_install"
    (repo_dir / "src" / "poe2brain").mkdir(parents=True)
    (repo_dir / ".venv").mkdir(parents=True)
    (repo_dir / ".venv" / "keep.txt").write_text("keep-venv", encoding="utf-8")
    (repo_dir / "my_custom.filter").write_text("Show\n", encoding="utf-8")
    (repo_dir / "pyproject.toml").write_text(
        '[project]\nname = "poe2brain"\nversion = "0.1.0"\n', encoding="utf-8"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "poe2brain-main/pyproject.toml",
            '[project]\nname = "poe2brain"\nversion = "1.0.0"\n',
        )
        zf.writestr("poe2brain-main/src/poe2brain/__init__.py", '__version__ = "1.0.0"\n')
        zf.writestr("poe2brain-main/README.md", "# Updated 1.0\n")
    zip_bytes = buf.getvalue()

    real_client = httpx.Client

    def _mock_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(lambda _r: httpx.Response(200, content=zip_bytes))
        return real_client(*args, **kwargs)

    invoked_cmds: list[list[str]] = []

    class _FakeProc:
        def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def _fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> _FakeProc:
        invoked_cmds.append(list(cmd))
        if "bootstrap" in cmd:
            return _FakeProc(
                0,
                stdout=json.dumps(
                    {
                        "ok": True,
                        "status": {
                            "version": "1.0.0",
                            "patch": "1.0.0",
                            "pob2_runtime_ready": True,
                            "pob2_src_dir": str(tmp_path / "pob2" / "src"),
                        },
                    }
                ),
            )
        return _FakeProc(0, stdout="Audited 1 package")

    monkeypatch.setattr("poe2brain.setup_tools.httpx.Client", _mock_client)
    monkeypatch.setattr("poe2brain.setup_tools.subprocess.run", _fake_run)

    res = run_update(
        repo_dir=repo_dir,
        cn=True,
        archive_urls=["https://mirror.example/poe2brain-main.zip"],
    )
    assert res["ok"] is True
    assert res["version"] == "1.0.0"
    assert res["patch"] == "1.0.0"
    assert "MCP" in res["mcp_reload_hint"]
    assert 'version = "1.0.0"' in (repo_dir / "pyproject.toml").read_text(encoding="utf-8")
    assert (repo_dir / ".venv" / "keep.txt").read_text(encoding="utf-8") == "keep-venv"
    assert (repo_dir / "my_custom.filter").read_text(encoding="utf-8") == "Show\n"
    assert any("bootstrap" in c and "--json" in c for c in invoked_cmds)


def test_run_update_reports_dirty_files_and_real_git_stderr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo_dir = tmp_path / "git_install"
    (repo_dir / ".git").mkdir(parents=True)
    (repo_dir / "pyproject.toml").write_text('version = "0.2.5"\n', encoding="utf-8")

    class _FakeProc:
        def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def _dirty_run(cmd: list[str], **_kwargs: object) -> _FakeProc:
        if "status" in cmd:
            return _FakeProc(0, stdout=" M uv.lock\n M src/poe2brain/config.py\n")
        return _FakeProc(
            1, stderr="error: Your local changes to the following files would be overwritten"
        )

    monkeypatch.setattr("poe2brain.setup_tools.subprocess.run", _dirty_run)
    res_dirty = run_update(repo_dir=repo_dir, cn=True)
    assert res_dirty["ok"] is False
    assert res_dirty["steps"][0]["dirty_files"] == ["uv.lock", "src/poe2brain/config.py"]
    assert "uv.lock" in res_dirty["error"]
    assert "git stash && uv run poe2 update --cn" in res_dirty["error"]

    def _net_err_run(cmd: list[str], **_kwargs: object) -> _FakeProc:
        if "status" in cmd:
            return _FakeProc(0, stdout="")
        return _FakeProc(
            128,
            stderr="fatal: unable to access 'https://gitcode.com/...': Could not resolve host",
        )

    monkeypatch.setattr("poe2brain.setup_tools.subprocess.run", _net_err_run)
    res_net = run_update(repo_dir=repo_dir, cn=True)
    assert res_net["ok"] is False
    assert "dirty_files" not in res_net["steps"][0]
    assert "Could not resolve host" in res_net["error"]
    assert "local tracked edits" not in res_net["error"]


def test_cli_json_stdout_remains_pure_when_update_cached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "update_check.json").write_text(
        json.dumps(
            {
                "checked_ts": 9_999_999_999.0,
                "checked_at": "2026-11-29T00:00:00Z",
                "latest_version": "9.9.9",
                "latest_poe2_patch": "1.0.0",
                "live_poe2_patch": "1.0.0",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))

    runner = CliRunner()
    res = runner.invoke(app, ["wiki", "mechanic", "block", "--json"])
    assert res.exit_code == 0
    payload = json.loads(res.stdout)
    assert isinstance(payload["facts"], list) and len(payload["facts"]) > 0


def test_update_check_skips_stale_mirror_older_than_local_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_REALM", "cn")

    def _handler(request: httpx.Request) -> httpx.Response:
        if "cn.poe2brain.clifan.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "latest_version": "0.2.2",
                    "latest_poe2_patch": "0.5.5",
                    "live_poe2_patch": "0.5.5",
                },
            )
        return httpx.Response(
            200,
            text='[project]\nname = "poe2brain"\nversion = "9.9.9"\ndescription = "Patch 0.5.5"\n',
        )

    st = get_update_status(
        force_refresh=True,
        allow_in_tests=True,
        transport=httpx.MockTransport(_handler),
    )
    assert st.latest_version == "9.9.9"
    assert st.update_available is True


def test_auto_update_opt_outs_and_install_kind_safety_guards(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.setup.updater import (
        detect_package_manager,
        is_auto_updatable_install_kind,
        is_auto_update_disabled,
    )

    for var in (
        "POE2BRAIN_NO_UPDATE_CHECK",
        "NO_UPDATE_NOTIFIER",
        "CI",
        "POE2BRAIN_NO_AUTO_UPDATE",
        "DISABLE_AUTOUPDATER",
    ):
        monkeypatch.delenv(var, raising=False)

    # Disabled inside pytest by default, enabled with allow_in_tests=True.
    assert is_auto_update_disabled() is True
    assert is_auto_update_disabled(allow_in_tests=True) is False

    for opt_out in (
        "POE2BRAIN_NO_AUTO_UPDATE",
        "DISABLE_AUTOUPDATER",
        "POE2BRAIN_NO_UPDATE_CHECK",
        "NO_UPDATE_NOTIFIER",
        "CI",
    ):
        monkeypatch.setenv(opt_out, "1")
        assert is_auto_update_disabled(allow_in_tests=True) is True
        monkeypatch.delenv(opt_out, raising=False)

    # Package manager classification across OSes
    assert (
        detect_package_manager(
            "/Users/me/Library/Caches/uv/archive-v0/abc/bin/python",
            prefix="/Users/me/Library/Caches/uv/archive-v0/abc",
        )
        == "uvx"
    )
    assert (
        detect_package_manager(
            r"C:\Users\me\AppData\Local\uv\cache\environments-v2\poe2\Scripts\python.exe",
            prefix=r"C:\Users\me\AppData\Local\uv\cache\environments-v2\poe2",
        )
        == "uvx"
    )
    assert (
        detect_package_manager(
            "/home/me/.local/share/uv/tools/poe2brain/bin/python",
            prefix="/home/me/.local/share/uv/tools/poe2brain",
        )
        == "uv_tool"
    )
    assert (
        detect_package_manager(
            "/home/me/.local/pipx/venvs/poe2brain/bin/python",
            prefix="/home/me/.local/pipx/venvs/poe2brain",
        )
        == "pipx"
    )
    assert (
        detect_package_manager(
            "/opt/homebrew/Cellar/poe2brain/0.3.2/libexec/bin/python",
            prefix="/opt/homebrew/Cellar/poe2brain/0.3.2/libexec",
        )
        == "homebrew"
    )
    assert detect_package_manager("/tmp/venv/bin/python", prefix="/tmp/venv") == "pip"

    # Never auto-update git checkouts, homebrew, or non-writable pip prefixes
    git_dir = tmp_path / "git_checkout"
    (git_dir / ".git").mkdir(parents=True)
    assert is_auto_updatable_install_kind(repo_dir=git_dir) is False

    archive_dir = tmp_path / "archive_checkout"
    archive_dir.mkdir()
    (archive_dir / "pyproject.toml").write_text('[project]\nname = "poe2brain"\n', encoding="utf-8")
    assert is_auto_updatable_install_kind(repo_dir=archive_dir) is True

    pkg_dir = tmp_path / "pkg_install"
    pkg_dir.mkdir()
    assert (
        is_auto_updatable_install_kind(
            repo_dir=pkg_dir,
            executable="/opt/homebrew/Cellar/poe2brain/0.3.2/libexec/bin/python",
            prefix="/opt/homebrew/Cellar/poe2brain/0.3.2/libexec",
        )
        is False
    )
    assert (
        is_auto_updatable_install_kind(
            repo_dir=pkg_dir,
            executable="/Users/me/Library/Caches/uv/archive-v0/xyz/bin/python",
            prefix="/Users/me/Library/Caches/uv/archive-v0/xyz",
        )
        is True
    )
    writable_prefix = tmp_path / "writable_venv"
    writable_prefix.mkdir()
    assert (
        is_auto_updatable_install_kind(
            repo_dir=pkg_dir,
            executable=str(writable_prefix / "bin" / "python"),
            prefix=writable_prefix,
        )
        is True
    )
    missing_prefix = tmp_path / "nonexistent_prefix"
    assert (
        is_auto_updatable_install_kind(
            repo_dir=pkg_dir,
            executable=str(missing_prefix / "bin" / "python"),
            prefix=missing_prefix,
        )
        is False
    )


def test_auto_update_lockfile_and_stale_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.setup.updater import (
        AUTO_UPDATE_LOCK_STALE_SECONDS,
        _acquire_auto_update_lock,
        _release_auto_update_lock,
        get_auto_update_lock_path,
    )

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    lock_path = get_auto_update_lock_path()
    assert lock_path.name == "auto-update.lock"

    t0 = 1_700_000_000.0
    assert _acquire_auto_update_lock(lock_path, now_fn=lambda: t0) is True
    assert lock_path.is_file()
    # Fresh lock blocks concurrent acquire
    assert _acquire_auto_update_lock(lock_path, now_fn=lambda: t0 + 60.0) is False
    # Stale lock (>= 15 minutes) is recovered atomically
    assert (
        _acquire_auto_update_lock(
            lock_path, now_fn=lambda: t0 + AUTO_UPDATE_LOCK_STALE_SECONDS + 1.0
        )
        is True
    )
    _release_auto_update_lock(lock_path)
    assert not lock_path.exists()


def test_auto_update_detached_spawn_and_6h_cooldown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import subprocess as sp

    from poe2brain.models.common import UpdateStatus
    from poe2brain.setup.updater import (
        AUTO_UPDATE_RETRY_COOLDOWN_SECONDS,
        maybe_trigger_auto_update,
    )

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    for var in (
        "POE2BRAIN_NO_UPDATE_CHECK",
        "NO_UPDATE_NOTIFIER",
        "CI",
        "POE2BRAIN_NO_AUTO_UPDATE",
        "DISABLE_AUTOUPDATER",
    ):
        monkeypatch.delenv(var, raising=False)

    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    uvx_exe = "/Users/me/Library/Caches/uv/archive-v0/xyz/bin/python"
    uvx_prefix = "/Users/me/Library/Caches/uv/archive-v0/xyz"

    spawned: list[tuple[list[str], dict[str, Any]]] = []

    def _fake_popen(cmd: list[str], **kwargs: Any) -> object:
        spawned.append((list(cmd), dict(kwargs)))
        return object()

    monkeypatch.setattr("poe2brain.setup_tools.subprocess.Popen", _fake_popen)

    status = UpdateStatus(
        latest_version="9.9.9",
        update_available=True,
        install_kind="package",
        upgrade_command="uvx --refresh poe2brain@latest status",
        mcp_reload_hint="Reload MCP",
    )

    t0 = 1_700_000_000.0
    assert (
        maybe_trigger_auto_update(
            status,
            repo_dir=pkg_dir,
            allow_in_tests=True,
            executable=uvx_exe,
            prefix=uvx_prefix,
            now_fn=lambda: t0,
        )
        is True
    )
    assert len(spawned) == 1
    cmd, kwargs = spawned[0]
    assert "-m" in cmd and "poe2brain.setup.updater" in cmd and "--background-apply" in cmd
    assert "--target-version" in cmd and "9.9.9" in cmd
    assert kwargs["stdin"] == sp.DEVNULL
    assert kwargs["stdout"] == sp.DEVNULL
    assert kwargs["stderr"] == sp.DEVNULL
    assert kwargs["env"]["POE2BRAIN_NO_AUTO_UPDATE"] == "1"
    assert kwargs["env"]["POE2BRAIN_NO_UPDATE_CHECK"] == "1"
    assert kwargs["env"]["DISABLE_AUTOUPDATER"] == "1"
    assert kwargs.get("start_new_session") is True or "creationflags" in kwargs

    # Within 6h cooldown for same version -> suppressed
    assert (
        maybe_trigger_auto_update(
            status,
            repo_dir=pkg_dir,
            allow_in_tests=True,
            executable=uvx_exe,
            prefix=uvx_prefix,
            now_fn=lambda: t0 + 3600.0,
        )
        is False
    )
    assert len(spawned) == 1

    # After 6h cooldown -> retries
    assert (
        maybe_trigger_auto_update(
            status,
            repo_dir=pkg_dir,
            allow_in_tests=True,
            executable=uvx_exe,
            prefix=uvx_prefix,
            now_fn=lambda: t0 + AUTO_UPDATE_RETRY_COOLDOWN_SECONDS + 1.0,
        )
        is True
    )
    assert len(spawned) == 2

    # Opt-out env suppresses even when eligible
    monkeypatch.setenv("DISABLE_AUTOUPDATER", "1")
    assert (
        maybe_trigger_auto_update(
            status,
            repo_dir=pkg_dir,
            allow_in_tests=True,
            executable=uvx_exe,
            prefix=uvx_prefix,
            now_fn=lambda: t0 + 2 * AUTO_UPDATE_RETRY_COOLDOWN_SECONDS,
        )
        is False
    )
    assert len(spawned) == 2


def test_background_auto_update_cn_vs_global_uvx_and_error_recording(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.setup.updater import (
        CN_PYPI_INDEX_URL,
        _build_auto_update_command,
        _main,
        run_background_auto_update,
    )

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    uvx_exe = "/Users/me/Library/Caches/uv/archive-v0/xyz/bin/python"
    uvx_prefix = "/Users/me/Library/Caches/uv/archive-v0/xyz"

    cn_cmd = _build_auto_update_command("uvx", realm=GameRealm.CN)
    assert cn_cmd[1:] == [
        "--index-url",
        CN_PYPI_INDEX_URL,
        "--refresh-package",
        "poe2brain",
        "--from",
        "poe2brain",
        "poe2",
        "--version",
    ]
    global_cmd = _build_auto_update_command("uvx", realm=GameRealm.INTERNATIONAL)
    assert global_cmd[1:] == [
        "--refresh-package",
        "poe2brain",
        "--from",
        "poe2brain",
        "poe2",
        "--version",
    ]
    assert "--index-url" in _build_auto_update_command("uv_tool", realm=GameRealm.CN)
    assert "upgrade" in _build_auto_update_command("pipx", realm=GameRealm.INTERNATIONAL)
    assert "-i" in _build_auto_update_command("pip", realm=GameRealm.CN, executable="/bin/py")

    seen_cmds: list[list[str]] = []
    seen_envs: list[dict[str, str]] = []

    class _FakeProc:
        def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def _ok_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        seen_cmds.append(list(cmd))
        seen_envs.append(dict(kwargs.get("env") or {}))
        return _FakeProc(0, stdout="poe2brain 9.9.9\n")

    set_game_realm(GameRealm.CN)
    monkeypatch.setattr("poe2brain.setup_tools.subprocess.run", _ok_run)
    res_ok = run_background_auto_update(
        repo_dir=pkg_dir,
        target_version="9.9.9",
        executable=uvx_exe,
        prefix=uvx_prefix,
        now_fn=lambda: 1_700_000_000.0,
    )
    assert res_ok["ok"] is True
    assert res_ok["auto_updated_to"] == "9.9.9"
    assert "--index-url" in seen_cmds[0] and CN_PYPI_INDEX_URL in seen_cmds[0]
    assert "--refresh-package" in seen_cmds[0]
    assert seen_envs[0]["POE2BRAIN_NO_AUTO_UPDATE"] == "1"

    cache_data = json.loads((tmp_path / "cache" / "update_check.json").read_text(encoding="utf-8"))
    assert cache_data["auto_updated_to"] == "9.9.9"
    assert cache_data["auto_update_error"] is None

    # Failure records auto_update_error
    def _fail_run(cmd: list[str], **_kwargs: Any) -> _FakeProc:
        return _FakeProc(1, stderr="network unreachable")

    set_game_realm(GameRealm.INTERNATIONAL)
    monkeypatch.setattr("poe2brain.setup_tools.subprocess.run", _fail_run)
    res_fail = run_background_auto_update(
        repo_dir=pkg_dir,
        target_version="9.9.10",
        executable=uvx_exe,
        prefix=uvx_prefix,
        now_fn=lambda: 1_700_010_000.0,
    )
    assert res_fail["ok"] is False
    cache_after_fail = json.loads(
        (tmp_path / "cache" / "update_check.json").read_text(encoding="utf-8")
    )
    assert "network unreachable" in (cache_after_fail.get("auto_update_error") or "")

    # CLI --background-apply returns 0 when skipped on git checkout
    git_dir = tmp_path / "git_repo"
    (git_dir / ".git").mkdir(parents=True)
    assert _main(["--background-apply", "--repo-dir", str(git_dir)]) == 0


def test_version_stamped_skill_and_plugin_auto_sync(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain import __version__
    from poe2brain.setup.updater import maybe_sync_installed_setup_on_version_change

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    for var in (
        "POE2BRAIN_NO_UPDATE_CHECK",
        "NO_UPDATE_NOTIFIER",
        "CI",
        "POE2BRAIN_NO_AUTO_UPDATE",
        "DISABLE_AUTOUPDATER",
    ):
        monkeypatch.delenv(var, raising=False)

    # Create a non-git archive source with bundled skill + plugin
    src_root = tmp_path / "archive_src"
    (src_root / ".agents" / "skills" / "poe2brain" / "references").mkdir(parents=True)
    (src_root / "pyproject.toml").write_text('[project]\nname = "poe2brain"\n', encoding="utf-8")
    (src_root / ".agents" / "skills" / "poe2brain" / "SKILL.md").write_text(
        "# Fresh Skill vNEW\n", encoding="utf-8"
    )
    (src_root / ".agents" / "skills" / "poe2brain" / "references" / "pob2.md").write_text(
        "# Fresh Ref\n", encoding="utf-8"
    )
    (src_root / "plugin.json").write_text(
        '{"name": "poe2brain", "version": "new"}\n', encoding="utf-8"
    )

    # Fake home with ONLY ~/.agents/skills/poe2brain and ~/.gemini/config/plugins/poe2brain
    # already installed (~/.claude/skills/poe2brain is NOT installed and must NOT be created!)
    fake_home = tmp_path / "home"
    agents_skill = fake_home / ".agents" / "skills" / "poe2brain" / "SKILL.md"
    agents_skill.parent.mkdir(parents=True)
    agents_skill.write_text("# Old Skill\n", encoding="utf-8")
    gemini_plugin = fake_home / ".gemini" / "config" / "plugins" / "poe2brain" / "plugin.json"
    gemini_plugin.parent.mkdir(parents=True)
    gemini_plugin.write_text('{"name": "poe2brain", "version": "old"}\n', encoding="utf-8")

    # Skips on git checkouts
    git_src = tmp_path / "git_src"
    (git_src / ".git").mkdir(parents=True)
    assert (
        maybe_sync_installed_setup_on_version_change(
            repo_dir=git_src, home=fake_home, allow_in_tests=True
        )
        == []
    )

    synced = maybe_sync_installed_setup_on_version_change(
        repo_dir=src_root, home=fake_home, allow_in_tests=True
    )
    assert str(agents_skill) in synced
    assert str(gemini_plugin) in synced
    assert agents_skill.read_text(encoding="utf-8") == "# Fresh Skill vNEW\n"
    assert (
        agents_skill.parent / "references" / "pob2.md"
    ).read_text(encoding="utf-8") == "# Fresh Ref\n"
    assert '"version": "new"' in gemini_plugin.read_text(encoding="utf-8")
    # Uninstalled target must NOT be created
    assert not (fake_home / ".claude" / "skills" / "poe2brain" / "SKILL.md").exists()

    cache_data = json.loads((tmp_path / "cache" / "update_check.json").read_text(encoding="utf-8"))
    assert cache_data["synced_setup_version"] == __version__

    # Second call for the same version is a fast no-op even if target changed
    agents_skill.write_text("# User Edit\n", encoding="utf-8")
    assert (
        maybe_sync_installed_setup_on_version_change(
            repo_dir=src_root, home=fake_home, allow_in_tests=True
        )
        == []
    )
    assert agents_skill.read_text(encoding="utf-8") == "# User Edit\n"


def test_mcp_and_cli_auto_update_notices_and_hooks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.cli.common import _maybe_print_tty_update_notice
    from poe2brain.mcp.common import _start_mcp_background_updater, collect_runtime_notices

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    set_game_realm(GameRealm.INTERNATIONAL)

    (cache_dir / "update_check.json").write_text(
        json.dumps(
            {
                "checked_ts": 9_999_999_999.0,
                "checked_at": "2026-12-05T00:00:00Z",
                "latest_version": "9.9.9",
                "latest_poe2_patch": "0.5.5",
                "live_poe2_patch": "0.5.5",
                "auto_updated_to": "9.9.9",
                "synced_setup_version": "0.3.2",
            }
        ),
        encoding="utf-8",
    )

    notices = collect_runtime_notices()
    auto_notice = next((n for n in notices if n["code"] == "auto_updated"), None)
    assert auto_notice is not None
    assert auto_notice["auto_updated_to"] == "9.9.9"
    assert "auto-updated" in auto_notice["message"]

    # TTY CLI notice reports background auto-update
    printed: list[str] = []
    monkeypatch.setattr(
        "poe2brain.cli.common.err_console.print",
        lambda msg, **_kw: printed.append(str(msg)),
    )
    _maybe_print_tty_update_notice()
    assert any("auto-updated to v9.9.9" in line for line in printed)

    # MCP startup hook runs version-stamped sync + background check -> trigger cleanly
    events: list[str] = []
    monkeypatch.setattr(
        "poe2brain.setup_tools.maybe_sync_installed_setup_on_version_change",
        lambda: events.append("sync") or [],
    )
    monkeypatch.setattr("poe2brain.setup_tools.is_update_check_disabled", lambda: False)
    monkeypatch.setattr(
        "poe2brain.setup_tools.get_update_status",
        lambda: events.append("check") or "fake_status",
    )
    monkeypatch.setattr(
        "poe2brain.setup_tools.maybe_trigger_auto_update",
        lambda st: events.append(f"trigger:{st}") or False,
    )
    thread = _start_mcp_background_updater()
    assert thread is not None
    thread.join(timeout=2.0)
    assert events == ["sync", "check", "trigger:fake_status"]

    # Verify build_mcp_server_entry remains offline-safe (no @latest)
    entry = build_mcp_server_entry(repo_dir=tmp_path, uv_path="uv")
    assert all("@latest" not in arg for arg in entry["args"])
