# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

# Keep the suite hermetic: tests must not fire real impersonated network calls.
# Individual impersonation tests opt back in via monkeypatch.setenv(..., "1").
os.environ.setdefault("POE2BRAIN_BROWSER_IMPERSONATION", "0")

import poe2brain.filters as filters_pkg
import poe2brain.filters.preview as filter_preview_mod
import poe2brain.mcp.filter_tools as filter_tools_mod
from poe2brain import mcp_server as mcp_mod
from poe2brain.config import CN_FILTER_DIR_HELP, GameRealm, get_game_realm
from poe2brain.pob import BuildService, Pob2Bridge, Pob2SocketDaemon
from poe2brain.pob.bridge import _close_live_bridges, close_default_pob2_bridge
from poe2brain.pob.daemon import _close_live_daemons
from poe2brain.pob.service import _close_default_build_service

_REAL_DETECT_POE2_FILTER_DIR = filter_preview_mod.detect_poe2_filter_dir
_REAL_RESOLVE_FILTER_INSTALL_DIR = filter_preview_mod.resolve_filter_install_dir
_REAL_POE2_FILTER_DIR = _REAL_DETECT_POE2_FILTER_DIR().expanduser().resolve()


@pytest.fixture(autouse=True)
def _guard_real_poe2_filter_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """Redirect and guard PoE2 filter dirs into a temp dir so tests never touch user filters."""
    guarded_dir = (tmp_path / "_poe2_filter_dir_guard").resolve()

    def _guarded_detect(
        *,
        platform_override: str | None = None,
        home_dir: Path | None = None,
    ) -> Path:
        if home_dir is not None:
            return _REAL_DETECT_POE2_FILTER_DIR(
                platform_override=platform_override,
                home_dir=home_dir,
            )
        return guarded_dir

    def _guarded_resolve(target_dir: str | Path | None) -> Path:
        if target_dir is None and get_game_realm() == GameRealm.CN:
            raise ValueError(CN_FILTER_DIR_HELP)
        effective_target = guarded_dir if target_dir is None else target_dir
        dest_dir = _REAL_RESOLVE_FILTER_INSTALL_DIR(effective_target)
        if dest_dir == _REAL_POE2_FILTER_DIR or _REAL_POE2_FILTER_DIR in dest_dir.parents:
            raise RuntimeError(
                f"Blocked test write to real PoE2 filter directory ({dest_dir}); "
                "use a temporary directory in tests."
            )
        return dest_dir

    monkeypatch.setattr(filter_preview_mod, "detect_poe2_filter_dir", _guarded_detect)
    monkeypatch.setattr(filters_pkg, "detect_poe2_filter_dir", _guarded_detect)
    monkeypatch.setattr(filter_tools_mod, "detect_poe2_filter_dir", _guarded_detect)
    monkeypatch.setattr(filter_preview_mod, "resolve_filter_install_dir", _guarded_resolve)
    monkeypatch.setattr(filter_tools_mod, "resolve_filter_install_dir", _guarded_resolve)
    yield guarded_dir


@pytest.fixture(scope="session")
def pob_daemon_socket() -> Iterator[Path]:
    """Share one warm local Unix-socket PoB2 LuaJIT daemon across cross-process tests."""
    with Pob2SocketDaemon(lazy=True) as daemon:
        yield daemon.socket_path


@pytest.fixture(scope="session")
def shared_pob_service(pob_daemon_socket: Path) -> Iterator[BuildService]:
    """Session-wide BuildService connected to the shared warm PoB2 daemon."""
    with BuildService(
        bridge=Pob2Bridge(socket_path=pob_daemon_socket), owns_bridge=True
    ) as svc:
        yield svc


@pytest.fixture(scope="session")
def build_service(shared_pob_service: BuildService) -> BuildService:
    return shared_pob_service


@pytest.fixture(scope="session", autouse=True)
def _reap_all_pob2_processes_at_session_end() -> Iterator[None]:
    """Ensure zero LuaJIT processes remain running when pytest finishes."""
    try:
        yield
    finally:
        mcp_mod.close_services()
        _close_default_build_service()
        close_default_pob2_bridge()
        _close_live_daemons()
        _close_live_bridges()
