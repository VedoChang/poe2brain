# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-JSON MCP setup, domestic mirror helpers, environment doctor, update & uninstall."""

from __future__ import annotations

from poe2brain.setup.doctor import run_doctor
from poe2brain.setup.mcp_clients import (
    CORE_MCP_TOOL_NAMES,
    SUPPORTED_MCP_CLIENTS,
    SUPPORTED_MCP_PROFILES,
    build_mcp_server_entry,
    detect_installed_clients,
    resolve_uv_executable,
    setup_mcp_clients,
)
from poe2brain.setup.uninstall import run_uninstall
from poe2brain.setup.updater import (
    CN_GITHUB_MIRRORS,
    CN_PYPI_FALLBACK_URL,
    CN_PYPI_INDEX_URL,
    CN_PYTHON_INSTALL_MIRROR,
    MCP_RELOAD_HINT,
    UPDATE_CHECK_TTL_SECONDS,
    UPDATE_FAILURE_BACKOFF_SECONDS,
    UPDATE_NOTIFY_SNOOZE_SECONDS,
    clear_update_check_cache,
    detect_install_kind,
    format_upgrade_command,
    get_update_status,
    is_update_check_disabled,
    mark_update_notified,
    parse_version_tuple,
    run_update,
)

__all__ = [
    "CN_GITHUB_MIRRORS",
    "CN_PYPI_FALLBACK_URL",
    "CN_PYPI_INDEX_URL",
    "CN_PYTHON_INSTALL_MIRROR",
    "CORE_MCP_TOOL_NAMES",
    "MCP_RELOAD_HINT",
    "SUPPORTED_MCP_CLIENTS",
    "SUPPORTED_MCP_PROFILES",
    "UPDATE_CHECK_TTL_SECONDS",
    "UPDATE_FAILURE_BACKOFF_SECONDS",
    "UPDATE_NOTIFY_SNOOZE_SECONDS",
    "build_mcp_server_entry",
    "clear_update_check_cache",
    "detect_install_kind",
    "detect_installed_clients",
    "format_upgrade_command",
    "get_update_status",
    "is_update_check_disabled",
    "mark_update_notified",
    "parse_version_tuple",
    "resolve_uv_executable",
    "run_doctor",
    "run_uninstall",
    "run_update",
    "setup_mcp_clients",
]
