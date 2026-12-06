# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Local environment, PoB2 runtime, AI client, and optional CN network diagnostics."""

from __future__ import annotations

import platform
import shutil
import sys
from pathlib import Path
from typing import Any

import httpx

from poe2brain import __version__
from poe2brain.config import (
    CN_REPO_URL,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    REPO_ROOT,
    USER_AGENT,
    GameRealm,
    get_cache_dir,
    get_game_realm,
    get_gamedata_db_path,
    get_pob2_paths,
)
from poe2brain.setup.mcp_clients import detect_installed_clients, resolve_uv_executable
from poe2brain.setup.updater import (
    CN_PYPI_INDEX_URL,
    CN_PYTHON_INSTALL_MIRROR,
    detect_package_manager,
    format_upgrade_command,
    get_update_status,
)


def _probe_url(url: str, timeout: float = 5.0) -> dict[str, Any]:
    try:
        with httpx.Client(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=timeout,
        ) as client:
            r = client.head(url)
            return {"ok": r.status_code < 500, "status": r.status_code}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def run_doctor(
    *,
    repo_dir: Path | None = None,
    check_network: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    """Diagnose local poe2brain paths, uv, PoB2 runtime, AI clients, and optional CN network."""
    from poe2brain.pob.bootstrap import (
        is_pob2_commit_current,
        is_pob2_slim,
        read_pob2_manifest_commit,
    )

    root = (repo_dir or REPO_ROOT).resolve()
    cwd = Path.cwd().resolve()
    cache_dir = get_cache_dir()
    db_path = get_gamedata_db_path()
    pob_paths = get_pob2_paths()
    pob_commit = read_pob2_manifest_commit(pob_paths)
    pob_commit_ok = is_pob2_commit_current(pob_paths)
    pob_slim = is_pob2_slim(pob_paths)
    realm = get_game_realm()
    upgrade_cmd = format_upgrade_command(root, realm=realm)
    uv_exe = resolve_uv_executable()
    uv_found = uv_exe != "uv" or shutil.which("uv") is not None

    issues: list[dict[str, str]] = []
    if not (cwd / "pyproject.toml").is_file() and (root / "pyproject.toml").is_file():
        issues.append(
            {
                "code": "cwd_not_repo_root",
                "message": f"Current directory ({cwd}) is not the poe2brain root ({root}).",
                "fix": f'cd "{root}"  # or use uv --directory "{root}" run poe2 ...',
            }
        )
    if not uv_found:
        issues.append(
            {
                "code": "uv_missing",
                "message": "`uv` executable was not found on PATH.",
                "fix": f"python -m pip install -i {CN_PYPI_INDEX_URL} uv",
            }
        )
    if not db_path.is_file():
        issues.append(
            {
                "code": "gamedata_missing",
                "message": f"Gamedata SQLite DB missing at {db_path}.",
                "fix": "uv run poe2 sync gamedata",
            }
        )
    if not pob_paths.is_ready:
        issues.append(
            {
                "code": "pob2_missing",
                "message": (
                    f"Headless PoB2 runtime not initialized at {pob_paths.root_dir} "
                    "(one-time auto-download of MIT PathOfBuilding-PoE2, or pass "
                    "--pob2-app-dir to reuse a custom desktop PoB2 install)."
                ),
                "fix": "uv run poe2 bootstrap pob2 --cn",
            }
        )
    elif pob_commit_ok is False:
        issues.append(
            {
                "code": "pob2_outdated",
                "message": (
                    f"Headless PoB2 runtime commit ({(pob_commit or '')[:10]}) does not match "
                    "the engine's pinned PoB2 commit."
                ),
                "fix": "uv run poe2 bootstrap pob2",
            }
        )

    update_info = get_update_status(
        repo_dir=root,
        force_refresh=check_network,
        allow_in_tests=check_network,
    )
    if update_info.patch_outdated:
        issues.append(
            {
                "code": "patch_outdated",
                "message": (
                    f"Local gamedata targets PoE2 {POE2_PATCH}, while PoE2 "
                    f"{update_info.live_poe2_patch or update_info.latest_poe2_patch} is live."
                ),
                "fix": upgrade_cmd,
            }
        )

    network: dict[str, Any] | None = None
    if check_network:
        network = {
            "github": _probe_url("https://github.com/lifan-builds/poe2brain"),
            "gitcode": _probe_url(CN_REPO_URL),
            "aliyun_pypi": _probe_url(CN_PYPI_INDEX_URL),
            "nju_python_mirror": _probe_url(CN_PYTHON_INSTALL_MIRROR),
        }
        if not network["github"]["ok"] and not network["gitcode"]["ok"]:
            issues.append(
                {
                    "code": "github_unreachable",
                    "message": "Both github.com and gitcode.com timed out or failed.",
                    "fix": (
                        f"Set UV_INDEX_URL={CN_PYPI_INDEX_URL} & "
                        f"UV_PYTHON_INSTALL_MIRROR={CN_PYTHON_INSTALL_MIRROR}, "
                        "then run: uv run poe2 bootstrap pob2 --cn"
                    ),
                }
            )

    return {
        "version": __version__,
        "game_realm": realm,
        "ok": len(issues) == 0,
        "patch": POE2_PATCH,
        "default_league": None if realm == GameRealm.CN else DEFAULT_LEAGUE,
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "repo_dir": str(root),
        "cwd": str(cwd),
        "pyproject_in_cwd": (cwd / "pyproject.toml").is_file(),
        "uv_path": uv_exe if uv_found else None,
        "gamedata_db_ready": db_path.is_file(),
        "pob2_runtime_ready": pob_paths.is_ready,
        "pob2_commit": pob_commit,
        "pob2_commit_matches_pinned": pob_commit_ok,
        "pob2_slim": pob_slim,
        "cache_dir": str(cache_dir),
        "cache_size_mb": round(_dir_size_bytes(cache_dir) / (1024 * 1024), 2),
        "clients": detect_installed_clients(home=home),
        "cn_mirrors": {
            "pypi": CN_PYPI_INDEX_URL,
            "python_install": CN_PYTHON_INSTALL_MIRROR,
            "git_repo": f"{CN_REPO_URL}.git",
        },
        "package_manager": (
            detect_package_manager() if update_info.install_kind == "package" else None
        ),
        "update": update_info.model_dump(mode="json"),
        "network": network,
        "issues": issues,
    }
