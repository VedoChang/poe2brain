# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Clean uninstallation of `poe2brain` MCP configs and local caches."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from poe2brain.config import REPO_ROOT, get_cache_dir
from poe2brain.setup.mcp_clients import (
    _client_config_paths,
    _remove_codex_toml_entry,
    _remove_json_mcp_entry,
)


def run_uninstall(
    *,
    remove_cache: bool = True,
    remove_mcp: bool = True,
    repo_dir: Path | None = None,
    home: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Cleanly remove `poe2brain` MCP entries and local cache (never touches Windows registry)."""
    root = (repo_dir or REPO_ROOT).resolve()
    removed_mcp: list[str] = []
    if remove_mcp:
        paths_map = _client_config_paths(home)
        for client, paths in paths_map.items():
            for p in paths:
                changed = (
                    _remove_codex_toml_entry(p, dry_run=dry_run)
                    if client == "codex"
                    else _remove_json_mcp_entry(p, dry_run=dry_run)
                )
                if changed:
                    removed_mcp.append(str(p))

    cache_dir = get_cache_dir()
    cache_existed = cache_dir.exists()
    cache_removed = False
    if remove_cache and cache_existed:
        if not dry_run:
            shutil.rmtree(cache_dir, ignore_errors=True)
        cache_removed = not dry_run

    delete_cmd = f'Remove-Item -Recurse -Force "{root}"' if os.name == "nt" else f'rm -rf "{root}"'
    return {
        "ok": True,
        "dry_run": dry_run,
        "removed_mcp_configs": removed_mcp,
        "cache_dir": str(cache_dir),
        "cache_existed": cache_existed,
        "cache_removed": cache_removed,
        "final_step_delete_repo": delete_cmd,
    }
