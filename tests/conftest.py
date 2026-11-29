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

from poe2brain import mcp_server as mcp_mod
from poe2brain.pob import BuildService, Pob2Bridge, Pob2SocketDaemon
from poe2brain.pob.bridge import _close_live_bridges, close_default_pob2_bridge
from poe2brain.pob.daemon import _close_live_daemons
from poe2brain.pob.service import _close_default_build_service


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
