# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import os
import socket
import stat
import threading
from pathlib import Path
from typing import TextIO
from unittest.mock import Mock

import pytest

from poe2brain.pob.bridge import (
    Pob2Bridge,
    Pob2BridgeError,
    close_default_pob2_bridge,
    get_default_pob2_bridge,
)
from poe2brain.pob.daemon import Pob2SocketDaemon


@pytest.mark.parametrize(
    "failure",
    [
        Pob2BridgeError("snapshot failed"),
        {},
        {"slots": []},
        {"slots": {"candidate": {"xml": ""}}},
    ],
)
def test_failed_hibernation_preserves_build(
    monkeypatch: pytest.MonkeyPatch, failure: object
) -> None:
    snapshot = (
        Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(return_value=failure)
    )
    with Pob2Bridge(use_daemon=False, idle_timeout_seconds=0.0) as bridge:
        bridge.call("switch_slot", {"slot": "candidate"})
        proc = bridge._proc
        activity = bridge._last_activity_ts - 1.0
        bridge._last_activity_ts = activity
        epoch = bridge.state_epoch
        with monkeypatch.context() as patch:
            patch.setattr(bridge, "_send_and_recv_locked", snapshot)
            assert bridge.hibernate() is False
        assert bridge._proc is proc
        assert bridge.is_running
        assert bridge.state_epoch == epoch
        assert bridge._last_activity_ts > activity
        assert bridge.ping()["activeSlot"] == "candidate"


def test_snapshot_timeout_drains_late_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    with Pob2Bridge(use_daemon=False, idle_timeout_seconds=0.0) as bridge:
        bridge.call("switch_slot", {"slot": "candidate"})
        proc = bridge._proc
        assert proc is not None and proc.stdout is not None
        readline = proc.stdout.readline
        read_with_timeout = bridge._readline_with_timeout
        release = threading.Event()

        def delayed_readline() -> str:
            assert release.wait(timeout=5.0)
            return readline()

        with monkeypatch.context() as patch:
            patch.setattr(proc.stdout, "readline", delayed_readline)
            patch.setattr(
                bridge, "_readline_with_timeout", lambda child, _: read_with_timeout(child, 0)
            )
            try:
                assert bridge.hibernate() is False
                with pytest.raises(Pob2BridgeError, match="Timeout"):
                    bridge.call("ping", timeout=0, retry_on_crash=False)
            finally:
                release.set()

        assert bridge._proc is proc
        assert bridge.ping()["activeSlot"] == "candidate"


def test_idle_watchdog_retries_failed_hibernation(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge = Pob2Bridge(use_daemon=False, idle_timeout_seconds=0.05)
    snapshot = Mock(side_effect=[Pob2BridgeError("snapshot failed"), {"slots": {}}])
    monkeypatch.setattr(bridge, "_send_and_recv_locked", snapshot)
    with bridge:
        assert bridge._idle_thread is not None
        bridge._idle_thread.join(timeout=3.0)
        assert snapshot.call_count == 2
        assert bridge.is_hibernated


def test_hibernate_cleans_up_exited_child() -> None:
    with Pob2Bridge(use_daemon=False, idle_timeout_seconds=0.0) as bridge:
        proc = bridge._proc
        assert proc is not None
        proc.kill()
        proc.wait(timeout=3.0)
        assert bridge.hibernate() is False
        assert bridge._proc is None


def test_default_bridge_routes_to_selected_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    first = Pob2SocketDaemon(socket_path=tmp_path / "first.json")
    second = Pob2SocketDaemon(socket_path=tmp_path / "second.json")
    first._use_tcp = second._use_tcp = True
    monkeypatch.setattr(first.bridge, "call", Mock(return_value={"daemon": "first"}))
    monkeypatch.setattr(second.bridge, "call", Mock(return_value={"daemon": "second"}))
    with first, second:
        try:
            monkeypatch.setenv("POE2BRAIN_POB_SOCKET", str(first.socket_path))
            previous = get_default_pob2_bridge()
            assert previous.ping() == {"daemon": "first"}
            monkeypatch.setenv("POE2BRAIN_POB_SOCKET", str(second.socket_path))
            current = get_default_pob2_bridge()
            assert current.ping() == {"daemon": "second"}
            assert not previous.is_running
            monkeypatch.setenv("POE2BRAIN_POB_SOCKET", second.socket_path.name)
            assert current is get_default_pob2_bridge()
            monkeypatch.delenv("POE2BRAIN_POB_SOCKET")
            assert get_default_pob2_bridge().socket_path is None
            assert not current.is_running
        finally:
            close_default_pob2_bridge()


def test_default_bridge_tracks_resolved_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("POE2BRAIN_POB_SOCKET", raising=False)
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", "one")
    try:
        previous = get_default_pob2_bridge()
        monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path / "one"))
        assert get_default_pob2_bridge() is previous
        monkeypatch.setenv("POE2BRAIN_POB2_DIR", "two")
        current = get_default_pob2_bridge()
        assert current is not previous
        assert current.paths.root_dir == (tmp_path / "two").resolve()
        assert previous.paths.root_dir == (tmp_path / "one").resolve()
    finally:
        close_default_pob2_bridge()


def test_tcp_descriptor_published_privately_and_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    descriptor = tmp_path / "daemon.json"
    descriptor.write_text("old descriptor", encoding="utf-8")
    old_inode = descriptor.stat().st_ino
    daemon = Pob2SocketDaemon(socket_path=descriptor)
    daemon._use_tcp = True
    dump = json.dump
    replace = os.replace
    write_modes = []
    publications = []

    def check_dump(data: object, handle: TextIO) -> None:
        write_modes.append(stat.S_IMODE(os.fstat(handle.fileno()).st_mode))
        dump(data, handle)

    def check_replace(source: str | Path, target: str | Path) -> None:
        pending = Path(source)
        assert pending.parent == descriptor.parent
        assert Path(target) == descriptor
        assert descriptor.stat().st_ino == old_inode
        if os.name != "nt":
            assert stat.S_IMODE(pending.stat().st_mode) == 0o600
        publications.append(pending)
        replace(source, target)

    monkeypatch.setattr(json, "dump", check_dump)
    monkeypatch.setattr(os, "replace", check_replace)
    with daemon:
        if os.name != "nt":
            assert write_modes == [0o600]
        assert len(publications) == 1
        assert list(tmp_path.iterdir()) == [descriptor]


@pytest.mark.parametrize("transport", ["tcp"] if os.name == "nt" else ["tcp", "unix"])
def test_eager_start_failure_rolls_back_listener_and_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    monkeypatch.chdir(tmp_path)
    daemon = Pob2SocketDaemon(socket_path="daemon", lazy=False)
    daemon._use_tcp = transport == "tcp"
    listener = socket.socket(socket.AF_INET if daemon._use_tcp else socket.AF_UNIX)
    monkeypatch.setattr(socket, "socket", Mock(return_value=listener))

    def fail_start() -> None:
        assert daemon.socket_path.exists()
        raise Pob2BridgeError("startup failed")

    monkeypatch.setattr(daemon.bridge, "ensure_started", fail_start)
    with pytest.raises(Pob2BridgeError, match="startup failed"):
        daemon.start()
    assert listener.fileno() == -1
    assert list(tmp_path.iterdir()) == []
    assert daemon._accept_thread is None
    assert not daemon.is_running


def test_bridge_drains_large_stderr_without_deadlock(tmp_path: Path) -> None:
    noisy_lua = tmp_path / "noisy_stderr.lua"
    noisy_lua.write_text(
        "local line = io.stdin:read('*l')\n"
        "local chunk = string.rep('E', 512)\n"
        "for i = 1, 320 do\n"
        "  io.stderr:write(string.format('%s [%03d]\\n', chunk, i))\n"
        "end\n"
        "io.stderr:flush()\n"
        "io.stdout:write('{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"ok\":true}}\\n')\n"
        "io.stdout:flush()\n",
        encoding="utf-8",
    )
    with Pob2Bridge(
        bridge_lua_path=noisy_lua,
        use_daemon=False,
        request_timeout=5.0,
        idle_timeout_seconds=0.0,
    ) as bridge:
        assert bridge.ping() == {"ok": True}
        assert bridge._proc is not None
        # Drain thread may still be consuming the final buffered line on POSIX; wait briefly.
        import time

        deadline = time.monotonic() + 2.0
        tail = ""
        while time.monotonic() < deadline:
            tail = bridge._read_stderr_tail(bridge._proc)
            if "[320]" in tail:
                break
            time.sleep(0.01)
        assert "[320]" in tail


@pytest.mark.parametrize("transport", ["tcp"] if os.name == "nt" else ["tcp", "unix"])
def test_daemon_socket_timeout_does_not_replay_mutating_rpc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    monkeypatch.chdir(tmp_path)
    daemon = Pob2SocketDaemon(socket_path=f"slow_{transport}.sock")
    daemon._use_tcp = transport == "tcp"
    calls: list[str] = []
    started = threading.Event()
    release = threading.Event()

    def slow_call(method: str, params: object = None, **_kwargs: object) -> dict[str, object]:
        calls.append(method)
        if method == "mutate_build":
            started.set()
            assert release.wait(timeout=5.0)
            return {"mutated": len(calls)}
        return {"ok": True}

    monkeypatch.setattr(daemon.bridge, "call", slow_call)
    with daemon:
        bridge = Pob2Bridge(
            socket_path=daemon.socket_path,
            request_timeout=0.15,
            idle_timeout_seconds=0.0,
        )
        try:
            assert bridge.ping() == {"ok": True}
            with pytest.raises(Pob2BridgeError, match="Timeout") as exc_info:
                bridge.call("mutate_build", {"slot": "main"}, timeout=0.15, retry_on_crash=True)
            assert exc_info.value.timed_out is True
            assert started.is_set()
            assert calls == ["ping", "mutate_build"]
        finally:
            release.set()
            bridge.close()


@pytest.mark.parametrize("transport", ["tcp"] if os.name == "nt" else ["tcp", "unix"])
def test_daemon_close_does_not_unlink_replacement_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    monkeypatch.chdir(tmp_path)
    endpoint = Path(f"shared_{transport}.sock")
    first = Pob2SocketDaemon(socket_path=endpoint)
    second = Pob2SocketDaemon(socket_path=endpoint)
    first._use_tcp = second._use_tcp = transport == "tcp"
    monkeypatch.setattr(first.bridge, "call", Mock(return_value={"owner": "first"}))
    monkeypatch.setattr(second.bridge, "call", Mock(return_value={"owner": "second"}))

    first.start()
    second.start()
    try:
        # Closing the superseded daemon (or its __del__) must leave replacement intact.
        first.close()
        assert endpoint.exists()
        with Pob2Bridge(socket_path=endpoint, idle_timeout_seconds=0.0) as client:
            assert client.ping() == {"owner": "second"}
    finally:
        second.close()
    assert not endpoint.exists()


def test_bootstrap_force_preserves_working_repo_on_download_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.config import get_pob2_paths
    from poe2brain.pob import bootstrap as boot

    paths = get_pob2_paths(tmp_path / "custom_pob")
    (paths.src_dir).mkdir(parents=True, exist_ok=True)
    (paths.runtime_lua_dir).mkdir(parents=True, exist_ok=True)
    sentinel = paths.src_dir / "HeadlessWrapper.lua"
    sentinel.write_text("-- existing working install\n", encoding="utf-8")
    (paths.runtime_lua_dir / "dkjson.lua").write_text("return {}\n", encoding="utf-8")
    (paths.runtime_dir / "lua51.dll").write_bytes(b"dll")
    (paths.runtime_dir / "lua-utf8.dll").write_bytes(b"dll")

    def fail_download(*_args: object, **_kwargs: object) -> str:
        raise RuntimeError("network offline")

    monkeypatch.setattr(boot, "_download_with_mirror_fallback", fail_download)
    monkeypatch.setattr(boot, "_smoke_test_posix_runtime", lambda _p: True)
    (paths.root_dir / "manifest.json").write_text(
        json.dumps({"pob2_commit": "0000000000000000000000000000000000000000"}),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="network offline"):
        boot._bootstrap_posix_python(paths, force=False)
    assert sentinel.read_text(encoding="utf-8") == "-- existing working install\n"

    with pytest.raises(RuntimeError, match="network offline"):
        boot._bootstrap_posix_python(paths, force=True)
    assert sentinel.read_text(encoding="utf-8") == "-- existing working install\n"

    with pytest.raises(RuntimeError, match="network offline"):
        boot._bootstrap_windows(paths, force=True)
    assert sentinel.read_text(encoding="utf-8") == "-- existing working install\n"
    assert not list(paths.root_dir.glob("*.stage.*"))
    assert not list(paths.root_dir.glob("*.bak.*"))


def test_bootstrap_download_archive_stages_and_swaps_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile

    from poe2brain.pob import bootstrap as boot

    root = tmp_path / "pob_root"
    repo_dir = root / "PathOfBuilding-PoE2"
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "HeadlessWrapper.lua").write_text("-- old\n", encoding="utf-8")

    def fake_download(_url: str, dest_path: Path, **_kwargs: object) -> str:
        # Must download inside a sibling staging dir while old repo_dir is still intact.
        assert dest_path.parent.parent == root
        assert (repo_dir / "src" / "HeadlessWrapper.lua").read_text(encoding="utf-8") == "-- old\n"
        with zipfile.ZipFile(dest_path, "w") as zf:
            zf.writestr("PathOfBuilding-PoE2-new/src/HeadlessWrapper.lua", "-- new\n")
        return "https://example.invalid/new.zip"

    monkeypatch.setattr(boot, "_download_with_mirror_fallback", fake_download)
    used = boot._download_pob2_archive(repo_dir, "deadbeef")
    assert used == "https://example.invalid/new.zip"
    assert (repo_dir / "src" / "HeadlessWrapper.lua").read_text(encoding="utf-8") == "-- new\n"
    assert [p.name for p in root.iterdir()] == ["PathOfBuilding-PoE2"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX bootstrap_pob2.sh path")
def test_bootstrap_passes_pob2_dir_and_ref_to_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.config import get_pob2_paths
    from poe2brain.pob import bootstrap as boot

    custom_dir = tmp_path / "custom_named_runtime"
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(custom_dir))
    monkeypatch.setenv("POE2BRAIN_POB2_REF", "abc1234567890")
    monkeypatch.delenv("POE2BRAIN_GITHUB_MIRROR", raising=False)

    captured_env: dict[str, str] = {}

    def fake_run(args: list[str], *, env: dict[str, str], **_kwargs: object) -> object:
        captured_env.update(env)
        paths = get_pob2_paths()
        paths.bin_dir.mkdir(parents=True, exist_ok=True)
        paths.src_dir.mkdir(parents=True, exist_ok=True)
        paths.runtime_lua_dir.mkdir(parents=True, exist_ok=True)
        paths.luajit_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        paths.luajit_bin.chmod(0o755)
        paths.luautf8_lib.write_bytes(b"so")
        (paths.src_dir / "HeadlessWrapper.lua").write_text("", encoding="utf-8")
        (paths.runtime_lua_dir / "dkjson.lua").write_text("", encoding="utf-8")
        return Mock(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(boot.subprocess, "run", fake_run)
    refreshed = boot.bootstrap_pob2_runtime(force=True)
    assert refreshed.root_dir == custom_dir.resolve()
    assert captured_env["POE2BRAIN_POB2_DIR"] == str(custom_dir.resolve())
    assert captured_env["POE2BRAIN_POB2_REF"] == "abc1234567890"


def test_win_luajit_uses_loadbuffer_for_unicode_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.pob import win_luajit

    runtime_dir = tmp_path / "运行库"
    runtime_dir.mkdir()
    (runtime_dir / "lua51.dll").write_bytes(b"fake")

    script_dir = tmp_path / "用户_张三"
    script_dir.mkdir()
    script_path = script_dir / "脚本.lua"
    script_path.write_bytes(b"\xef\xbb\xbf#!/usr/bin/env luajit\nreturn 42\n")

    calls: list[tuple[object, ...]] = []

    class FakeCDLL:
        def __init__(self, _path: str) -> None:
            self.luaL_newstate = Mock(return_value=1234)
            self.luaL_openlibs = Mock()
            self.lua_close = Mock()
            self.lua_createtable = Mock()
            self.lua_pushstring = Mock()
            self.lua_rawseti = Mock()
            self.lua_setfield = Mock()
            self.luaL_loadbuffer = Mock(side_effect=self._loadbuffer)
            self.lua_pcall = Mock(return_value=0)
            self.lua_tolstring = Mock(return_value=b"")

        def _loadbuffer(self, state: int, buf: bytes, sz: int, name: bytes) -> int:
            calls.append((state, buf, sz, name))
            return 0

    monkeypatch.setenv("POB2_RUNTIME_DIR", str(runtime_dir))
    monkeypatch.setattr(win_luajit.ctypes, "CDLL", FakeCDLL)

    rc = win_luajit.run_lua([str(script_path), "hello"])
    assert rc == 0
    assert len(calls) == 1
    state, buf, sz, name = calls[0]
    assert state == 1234
    assert buf == b"\nreturn 42\n"
    assert sz == len(b"\nreturn 42\n")
    assert name == f"@{script_path.resolve()}".encode()


def test_default_build_service_attaches_to_auto_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.pob import daemon as pob_daemon
    from poe2brain.pob.service import BuildService

    daemon = Pob2SocketDaemon(socket_path=tmp_path / "auto_daemon.json")
    daemon._use_tcp = True
    monkeypatch.setattr(daemon.bridge, "call", Mock(return_value={"ok": True, "auto_daemon": True}))

    monkeypatch.delenv("POE2BRAIN_POB_SOCKET", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("POE2BRAIN_POB_AUTO_DAEMON", "1")
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_POB2_DIR", raising=False)

    ensure_calls: list[int] = []

    def fake_ensure_daemon() -> Path:
        ensure_calls.append(1)
        return daemon.socket_path

    monkeypatch.setattr(pob_daemon, "ensure_background_daemon", fake_ensure_daemon)
    close_default_pob2_bridge()

    with daemon:
        try:
            svc = BuildService()
            assert svc.bridge.socket_path == daemon.socket_path
            assert ensure_calls == [1]
            assert svc.bridge.ping() == {"ok": True, "auto_daemon": True}

            custom_bridge = Pob2Bridge(pob2_dir=tmp_path / "custom_non_default_runtime")
            assert custom_bridge.socket_path is None
        finally:
            close_default_pob2_bridge()
