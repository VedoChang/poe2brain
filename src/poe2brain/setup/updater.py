# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Update checks, domestic mirror constants, git/archive refresh, and one-command upgrade."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from poe2brain import __version__
from poe2brain.config import (
    CN_REPO_URL,
    CN_VERSION_MANIFEST_URL,
    GLOBAL_VERSION_MANIFEST_URL,
    POE2_PATCH,
    REPO_ROOT,
    REPO_URL,
    USER_AGENT,
    GameRealm,
    get_game_realm,
    get_pob2_paths,
    get_update_check_cache_path,
)
from poe2brain.models.common import UpdateStatus
from poe2brain.setup.mcp_clients import _posix_path_str, resolve_uv_executable

CN_PYPI_INDEX_URL = "https://mirrors.aliyun.com/pypi/simple/"
CN_PYPI_FALLBACK_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"
CN_PYTHON_INSTALL_MIRROR = (
    "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/"
)
CN_GITHUB_MIRRORS: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
)

UPDATE_CHECK_TTL_SECONDS: float = 43200.0
UPDATE_FAILURE_BACKOFF_SECONDS: float = 1800.0
UPDATE_NOTIFY_SNOOZE_SECONDS: float = 86400.0
AUTO_UPDATE_RETRY_COOLDOWN_SECONDS: float = 21600.0
AUTO_UPDATE_LOCK_STALE_SECONDS: float = 900.0
AUTO_UPDATE_LOCK_FILENAME: str = "auto-update.lock"
MCP_RELOAD_HINT: str = (
    "Restart or toggle the poe2brain MCP server in your AI client so the updated version loads."
)

_TRACKED_ARCHIVE_DIRS: tuple[str, ...] = (
    "src",
    "data",
    "scripts",
    "docs",
    "benchmarks",
    ".agents",
    ".claude-plugin",
    ".devin",
)
_TRACKED_ARCHIVE_FILES: tuple[str, ...] = (
    "pyproject.toml",
    "uv.lock",
    "plugin.json",
    ".mcp.json",
    "README.md",
    "README_ZH.md",
    "AGENTS.md",
    "ATTRIBUTION.md",
    "CLA.md",
    "CONTRIBUTING.md",
    "LICENSE",
)


def parse_version_tuple(raw: str | None) -> tuple[int, ...]:
    if not raw:
        return (0, 0, 0)
    nums = [int(x) for x in re.findall(r"\d+", raw)]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def detect_install_kind(repo_dir: Path | None = None) -> str:
    root = (repo_dir or REPO_ROOT).resolve()
    if (root / ".git").exists():
        return "git"
    if (root / "pyproject.toml").is_file():
        return "archive"
    return "package"


def detect_package_manager(
    executable: str | Path | None = None,
    *,
    prefix: str | Path | None = None,
) -> str:
    """Classify a package install as `uvx`, `uv_tool`, `pipx`, `homebrew`, or `pip`."""
    exe_val = executable if executable is not None else sys.executable
    exe_norm = str(exe_val).replace("\\", "/").lower()
    prefix_val = prefix if prefix is not None else sys.prefix
    prefix_norm = str(prefix_val).replace("\\", "/").lower()
    combined = f"{exe_norm}\n{prefix_norm}"

    if ("/uv/" in combined or "/uv-cache/" in combined) and (
        "/archive-v" in combined or "/environments-v" in combined
    ):
        return "uvx"
    if "/uv/tools/" in combined:
        return "uv_tool"
    if "/pipx/venvs/" in combined:
        return "pipx"
    if (
        "/cellar/" in combined
        or "/homebrew/" in prefix_norm
        or "/linuxbrew/" in prefix_norm
        or "/opt/homebrew/opt/" in prefix_norm
    ):
        return "homebrew"
    return "pip"


def _is_writable_prefix(prefix: str | Path | None = None) -> bool:
    base = Path(prefix) if prefix is not None else Path(sys.prefix)
    if not base.exists() or not os.access(base, os.W_OK):
        return False
    for sub in (base / "lib", base / "Lib" / "site-packages"):
        if sub.exists():
            return os.access(sub, os.W_OK)
    return True


def is_auto_updatable_install_kind(
    repo_dir: Path | None = None,
    *,
    executable: str | Path | None = None,
    prefix: str | Path | None = None,
) -> bool:
    """Return True when background auto-update is safe for this installation kind."""
    kind = detect_install_kind(repo_dir)
    if kind == "git":
        return False
    if kind == "archive":
        root = (repo_dir or REPO_ROOT).resolve()
        return root.is_dir() and os.access(root, os.W_OK)
    if kind == "package":
        pm = detect_package_manager(executable=executable, prefix=prefix)
        if pm == "homebrew":
            return False
        if pm in {"uvx", "uv_tool", "pipx"}:
            return True
        if pm == "pip":
            return _is_writable_prefix(prefix)
    return False


def resolve_uvx_executable(explicit: str | None = None) -> str:
    """Resolve an executable path for `uvx`, checking alongside `uv` as a fallback."""
    if explicit:
        return explicit
    found = shutil.which("uvx")
    if found:
        return Path(found).resolve().as_posix() if os.name != "nt" else str(Path(found).resolve())
    uv_exe = resolve_uv_executable()
    if uv_exe != "uv":
        sibling = Path(uv_exe).with_name("uvx.exe" if os.name == "nt" else "uvx")
        if sibling.is_file():
            return sibling.resolve().as_posix() if os.name != "nt" else str(sibling.resolve())
    return "uvx"


def format_upgrade_command(
    repo_dir: Path | None = None,
    *,
    realm: GameRealm | None = None,
    install_kind: str | None = None,
) -> str:
    eff_realm = realm if realm is not None else get_game_realm()
    kind = install_kind or detect_install_kind(repo_dir)
    if kind == "package":
        if eff_realm == GameRealm.CN:
            return f"uvx --index-url {CN_PYPI_INDEX_URL} --refresh poe2brain@latest status"
        return "uvx --refresh poe2brain@latest status"
    root = (repo_dir or REPO_ROOT).resolve()
    cn_flag = " --cn" if eff_realm == GameRealm.CN else ""
    return f'uv --directory "{_posix_path_str(root)}" run poe2 update{cn_flag}'


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def is_update_check_disabled(*, allow_in_tests: bool = False) -> bool:
    if (
        _truthy_env("POE2BRAIN_NO_UPDATE_CHECK")
        or _truthy_env("NO_UPDATE_NOTIFIER")
        or _truthy_env("CI")
    ):
        return True
    return not allow_in_tests and bool(os.environ.get("PYTEST_CURRENT_TEST"))


def is_auto_update_disabled(*, allow_in_tests: bool = False) -> bool:
    return (
        is_update_check_disabled(allow_in_tests=allow_in_tests)
        or _truthy_env("POE2BRAIN_NO_AUTO_UPDATE")
        or _truthy_env("DISABLE_AUTOUPDATER")
    )


def _candidate_version_urls(realm: GameRealm | None = None) -> list[str]:
    override = os.environ.get("POE2BRAIN_VERSION_CHECK_URL", "").strip()
    if override:
        return [override]
    raw_gh = "https://raw.githubusercontent.com/lifan-builds/poe2brain/main/pyproject.toml"
    raw_cn = f"{CN_REPO_URL}/raw/main/pyproject.toml"
    if realm == GameRealm.CN:
        return [CN_VERSION_MANIFEST_URL, GLOBAL_VERSION_MANIFEST_URL, raw_cn, raw_gh]
    return [GLOBAL_VERSION_MANIFEST_URL, CN_VERSION_MANIFEST_URL, raw_gh, raw_cn]


def _parse_remote_version_payload(text: str) -> dict[str, str | None] | None:
    stripped = text.strip()
    if not stripped:
        return None
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            data = None
        if isinstance(data, dict):
            latest_ver = str(
                data.get("latest_version") or data.get("engine_latest_version") or ""
            ).strip()
            if latest_ver:
                latest_patch = (
                    str(data.get("latest_poe2_patch") or data.get("patch") or "").strip() or None
                )
                live_patch = str(data.get("live_poe2_patch") or "").strip() or latest_patch
                return {
                    "latest_version": latest_ver,
                    "latest_poe2_patch": latest_patch,
                    "live_poe2_patch": live_patch,
                }
    try:
        parsed_toml = tomllib.loads(stripped)
    except ValueError:
        return None
    proj = parsed_toml.get("project") if isinstance(parsed_toml, dict) else None
    if not isinstance(proj, dict):
        return None
    ver = str(proj.get("version") or "").strip()
    if not ver:
        return None
    desc = str(proj.get("description") or "")
    patch_m = re.search(r"Patch\s+(\d+\.\d+(?:\.\d+)?)", desc)
    patch_str = patch_m.group(1) if patch_m else None
    return {
        "latest_version": ver,
        "latest_poe2_patch": patch_str,
        "live_poe2_patch": patch_str,
    }


def _read_update_cache_file(cache_path: Path) -> dict[str, Any]:
    if not cache_path.is_file():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_update_cache_file(cache_path: Path, data: dict[str, Any]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", dir=cache_path.parent, delete=False, encoding="utf-8"
        ) as tmp:
            json.dump(data, tmp, indent=2, ensure_ascii=False)
            tmp.write("\n")
        Path(tmp.name).replace(cache_path)
    except OSError:
        return


def _build_update_status_from_cache(
    cache_data: dict[str, Any],
    *,
    repo_dir: Path | None,
    realm: GameRealm | None,
    now_ts: float,
    allow_in_tests: bool = False,
) -> UpdateStatus:
    kind = detect_install_kind(repo_dir)
    upgrade_cmd = format_upgrade_command(repo_dir, realm=realm, install_kind=kind)
    latest_ver = str(cache_data.get("latest_version") or "").strip() or None
    latest_patch = str(cache_data.get("latest_poe2_patch") or "").strip() or None
    live_patch = str(cache_data.get("live_poe2_patch") or "").strip() or latest_patch
    checked_at = str(cache_data.get("checked_at") or "").strip() or None

    update_available = bool(
        latest_ver and parse_version_tuple(latest_ver) > parse_version_tuple(__version__)
    )
    remote_patch = live_patch or latest_patch
    patch_outdated = bool(
        remote_patch and parse_version_tuple(remote_patch) > parse_version_tuple(POE2_PATCH)
    )

    last_notified_ver = str(cache_data.get("last_notified_version") or "").strip()
    last_notified_ts = float(cache_data.get("last_notified_ts") or 0.0)
    if patch_outdated:
        should_notify = True
    elif update_available and latest_ver:
        should_notify = (
            last_notified_ver != latest_ver
            or (now_ts - last_notified_ts) >= UPDATE_NOTIFY_SNOOZE_SECONDS
        )
    else:
        should_notify = False

    auto_updated_raw = str(cache_data.get("auto_updated_to") or "").strip() or None
    auto_updated_to = (
        auto_updated_raw
        if auto_updated_raw
        and parse_version_tuple(auto_updated_raw) > parse_version_tuple(__version__)
        else None
    )
    synced_setup_version = str(cache_data.get("synced_setup_version") or "").strip() or None
    auto_update_enabled = not is_auto_update_disabled(
        allow_in_tests=allow_in_tests
    ) and is_auto_updatable_install_kind(repo_dir)

    return UpdateStatus(
        checked_at=checked_at,
        latest_version=latest_ver,
        latest_poe2_patch=latest_patch,
        live_poe2_patch=live_patch,
        update_available=update_available,
        patch_outdated=patch_outdated,
        should_notify=should_notify,
        install_kind=kind,
        upgrade_command=upgrade_cmd,
        mcp_reload_hint=MCP_RELOAD_HINT,
        auto_update_enabled=auto_update_enabled,
        auto_updated_to=auto_updated_to,
        synced_setup_version=synced_setup_version,
    )


def get_update_status(
    *,
    repo_dir: Path | None = None,
    cached_only: bool = False,
    force_refresh: bool = False,
    allow_in_tests: bool = False,
    transport: httpx.BaseTransport | None = None,
    now_fn: Callable[[], float] = time.time,
) -> UpdateStatus:
    """Return cached or freshly checked `poe2brain` version and PoE2 patch freshness."""
    realm = get_game_realm()
    now_ts = now_fn()
    cache_path = get_update_check_cache_path()
    cached = _read_update_cache_file(cache_path)

    checked_ts = float(cached.get("checked_ts") or 0.0)
    failed_ts = float(cached.get("failed_ts") or 0.0)
    cached_latest = str(cached.get("latest_version") or "").strip()
    cached_for_ver = str(cached.get("checked_for_version") or "").strip()
    cache_stale_for_upgrade = bool(
        cached_latest
        and parse_version_tuple(cached_latest) < parse_version_tuple(__version__)
        and cached_for_ver != __version__
    )
    cache_fresh = (
        checked_ts > 0
        and (now_ts - checked_ts) < UPDATE_CHECK_TTL_SECONDS
        and not cache_stale_for_upgrade
    )
    in_backoff = failed_ts > 0 and (now_ts - failed_ts) < UPDATE_FAILURE_BACKOFF_SECONDS

    if not force_refresh and (
        cached_only
        or is_update_check_disabled(allow_in_tests=allow_in_tests)
        or cache_fresh
        or in_backoff
    ):
        return _build_update_status_from_cache(
            cached,
            repo_dir=repo_dir,
            realm=realm,
            now_ts=now_ts,
            allow_in_tests=allow_in_tests,
        )

    fetched: dict[str, str | None] | None = None
    local_tuple = parse_version_tuple(__version__)
    with httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/plain;q=0.9"},
        follow_redirects=True,
        timeout=httpx.Timeout(1.5, connect=1.0),
        transport=transport,
    ) as client:
        for url in _candidate_version_urls(realm):
            try:
                resp = client.get(url)
                if resp.status_code >= 400:
                    continue
                parsed = _parse_remote_version_payload(resp.text)
                if parsed is None:
                    continue
                if fetched is None or parse_version_tuple(
                    parsed.get("latest_version") or ""
                ) > parse_version_tuple(fetched.get("latest_version") or ""):
                    fetched = parsed
                # Stop immediately once a source is at least as fresh as our local install;
                # otherwise keep probing fallback URLs in case an edge manifest lags behind.
                if parse_version_tuple(fetched.get("latest_version") or "") >= local_tuple:
                    break
            except httpx.HTTPError:
                continue

    if fetched is not None:
        iso_now = datetime.fromtimestamp(now_ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        updated_cache = {
            **cached,
            "checked_ts": now_ts,
            "checked_at": iso_now,
            "checked_for_version": __version__,
            "failed_ts": 0.0,
            "latest_version": fetched["latest_version"],
            "latest_poe2_patch": fetched["latest_poe2_patch"],
            "live_poe2_patch": fetched["live_poe2_patch"],
        }
        _write_update_cache_file(cache_path, updated_cache)
        return _build_update_status_from_cache(
            updated_cache,
            repo_dir=repo_dir,
            realm=realm,
            now_ts=now_ts,
            allow_in_tests=allow_in_tests,
        )

    _write_update_cache_file(cache_path, {**cached, "failed_ts": now_ts})
    return _build_update_status_from_cache(
        cached,
        repo_dir=repo_dir,
        realm=realm,
        now_ts=now_ts,
        allow_in_tests=allow_in_tests,
    )


def mark_update_notified(
    latest_version: str,
    *,
    now_fn: Callable[[], float] = time.time,
) -> None:
    cache_path = get_update_check_cache_path()
    cached = _read_update_cache_file(cache_path)
    cached["last_notified_version"] = latest_version
    cached["last_notified_ts"] = now_fn()
    _write_update_cache_file(cache_path, cached)


def clear_update_check_cache() -> None:
    get_update_check_cache_path().unlink(missing_ok=True)


def _refresh_archive_checkout(
    root: Path,
    *,
    cn: bool = False,
    mirror: str | None = None,
    archive_urls: list[str] | None = None,
) -> str:
    """Refresh a non-git ZIP installation in-place while preserving `.venv` and user files."""
    from poe2brain.pob.bootstrap import _candidate_github_urls

    gh_zip = f"{REPO_URL}/archive/refs/heads/main.zip"
    cn_zip = f"{CN_REPO_URL}/-/archive/main/poe2brain-main.zip"
    if archive_urls is not None:
        candidates = archive_urls
    elif cn:
        candidates = [cn_zip, *_candidate_github_urls(gh_zip, cn=True, mirror=mirror)]
    else:
        candidates = [*_candidate_github_urls(gh_zip, cn=False, mirror=mirror), cn_zip]

    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="p2b_update_") as td:
        td_path = Path(td)
        zip_path = td_path / "repo.zip"
        used_url: str | None = None
        with httpx.Client(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=120.0,
        ) as client:
            for url in dict.fromkeys(candidates):
                try:
                    with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        with zip_path.open("wb") as fh:
                            for chunk in resp.iter_bytes(chunk_size=131072):
                                fh.write(chunk)
                    used_url = url
                    break
                except Exception as exc:
                    errors.append(f"{url} -> {exc}")
                    zip_path.unlink(missing_ok=True)

        if used_url is None:
            raise RuntimeError(f"Archive download failed from all sources ({'; '.join(errors)})")

        extract_dir = td_path / "extracted"
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(extract_dir)

        top_dirs = [p for p in extract_dir.iterdir() if p.is_dir()]
        src_root = top_dirs[0] if len(top_dirs) == 1 else extract_dir
        if not (src_root / "pyproject.toml").is_file() or not (src_root / "src").is_dir():
            raise RuntimeError(f"Downloaded archive from {used_url} is missing pyproject.toml/src")

        swapped: list[tuple[Path, Path | None, Path | None]] = []
        try:
            for dname in _TRACKED_ARCHIVE_DIRS:
                src_d = src_root / dname
                if not src_d.is_dir():
                    continue
                dst_d = root / dname
                stage_holder = Path(tempfile.mkdtemp(prefix=f".{dname}.stage.", dir=root))
                staged_d = stage_holder / dname
                shutil.copytree(src_d, staged_d)
                backup_holder: Path | None = None
                backup_d: Path | None = None
                if dst_d.exists():
                    backup_holder = Path(tempfile.mkdtemp(prefix=f".{dname}.bak.", dir=root))
                    backup_d = backup_holder / dname
                    dst_d.rename(backup_d)
                staged_d.rename(dst_d)
                shutil.rmtree(stage_holder, ignore_errors=True)
                swapped.append((dst_d, backup_d, backup_holder))

            for fname in _TRACKED_ARCHIVE_FILES:
                src_f = src_root / fname
                if src_f.is_file():
                    shutil.copy2(src_f, root / fname)
        except PermissionError as exc:
            for dst_d, backup_d, backup_holder in reversed(swapped):
                try:
                    if dst_d.exists():
                        shutil.rmtree(dst_d, ignore_errors=True)
                    if backup_d is not None and backup_d.exists():
                        backup_d.rename(dst_d)
                except OSError:
                    pass
                if backup_holder is not None:
                    shutil.rmtree(backup_holder, ignore_errors=True)
            raise RuntimeError(
                f"File locked during upgrade ({exc}). Toggle off or restart the poe2brain "
                "MCP server in Cherry Studio / Cursor / Trae, then re-run `uv run poe2 update`."
            ) from exc
        except BaseException:
            for dst_d, backup_d, backup_holder in reversed(swapped):
                try:
                    if dst_d.exists():
                        shutil.rmtree(dst_d, ignore_errors=True)
                    if backup_d is not None and backup_d.exists():
                        backup_d.rename(dst_d)
                except OSError:
                    pass
                if backup_holder is not None:
                    shutil.rmtree(backup_holder, ignore_errors=True)
            raise
        else:
            for _dst_d, _backup_d, backup_holder in swapped:
                if backup_holder is not None:
                    shutil.rmtree(backup_holder, ignore_errors=True)

        return used_url


def _pull_git_checkout(
    root: Path,
    *,
    cn: bool = False,
    mirror: str | None = None,
) -> tuple[bool, str, str, list[str]]:
    from poe2brain.pob.bootstrap import _candidate_github_urls

    dirty = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    dirty_files = [
        ln[3:].strip() for ln in dirty.stdout.splitlines() if len(ln) >= 4 and ln[3:].strip()
    ]
    has_dirty_tracked = bool(dirty_files)

    remotes_to_try: list[list[str]] = []
    if cn:
        remotes_to_try.append([f"{CN_REPO_URL}.git", "main"])
        remotes_to_try.append([])
        for cand in _candidate_github_urls(f"{REPO_URL}.git", cn=True, mirror=mirror):
            remotes_to_try.append([cand, "main"])
    else:
        remotes_to_try.append([])
        remotes_to_try.append([f"{CN_REPO_URL}.git", "main"])

    last_out = ""
    last_err = ""
    for extra_args in remotes_to_try:
        pull = subprocess.run(
            ["git", "-C", str(root), "pull", "--ff-only", *extra_args],
            capture_output=True,
            text=True,
            check=False,
            timeout=60 if extra_args else (30 if cn else 120),
        )
        last_out = pull.stdout.strip()
        last_err = pull.stderr.strip()
        if pull.returncode == 0:
            return True, last_out, last_err, []
        if has_dirty_tracked:
            break

    return False, last_out, last_err, dirty_files


def run_update(
    *,
    repo_dir: Path | None = None,
    cn: bool = False,
    mirror: str | None = None,
    force_pob2: bool = False,
    archive_urls: list[str] | None = None,
) -> dict[str, Any]:
    """One-command upgrade (git pull or archive sync, `uv sync`, child-process `bootstrap pob2`)."""
    root = (repo_dir or REPO_ROOT).resolve()
    use_cn = cn or (get_game_realm() == GameRealm.CN)
    steps: list[dict[str, Any]] = []

    try:
        from poe2brain.pob.daemon import stop_background_daemon

        stop_background_daemon()
    except Exception:
        pass

    if (root / ".git").exists() and shutil.which("git"):
        ok_pull, out_pull, err_pull, dirty_files = _pull_git_checkout(
            root, cn=use_cn, mirror=mirror
        )
        pull_step: dict[str, Any] = {
            "step": "git_pull",
            "ok": ok_pull,
            "stdout": out_pull,
            "stderr": err_pull,
        }
        if dirty_files:
            pull_step["dirty_files"] = dirty_files
        steps.append(pull_step)
        if not ok_pull:
            retry_cmd = "uv run poe2 update --cn" if use_cn else "uv run poe2 update"
            if dirty_files:
                shown = ", ".join(dirty_files[:5])
                if len(dirty_files) > 5:
                    shown += f" (+{len(dirty_files) - 5} more)"
                err_msg = (
                    f"git pull --ff-only blocked by local tracked edits ({shown}). "
                    f"Run `git stash && {retry_cmd}` (or `git checkout -- . && {retry_cmd}`)."
                )
            else:
                detail = err_pull.splitlines()[-1] if err_pull else "unknown git error"
                err_msg = (
                    f"git pull --ff-only failed ({detail}). "
                    f"Retry with `--cn` or check network/branch state."
                )
            return {
                "ok": False,
                "repo_dir": str(root),
                "steps": steps,
                "error": err_msg,
            }
    elif (root / "pyproject.toml").is_file():
        try:
            used_archive = _refresh_archive_checkout(
                root, cn=use_cn, mirror=mirror, archive_urls=archive_urls
            )
            steps.append({"step": "archive_sync", "ok": True, "source": used_archive})
        except Exception as exc:
            steps.append({"step": "archive_sync", "ok": False, "stderr": str(exc)})
            return {
                "ok": False,
                "repo_dir": str(root),
                "steps": steps,
                "error": f"Archive update failed: {exc}",
            }
    else:
        return {
            "ok": False,
            "repo_dir": str(root),
            "steps": steps,
            "error": (
                "Package-managed install detected; upgrade via "
                f"`{format_upgrade_command(root, install_kind='package')}`."
            ),
        }

    uv_exe = resolve_uv_executable()
    env = os.environ.copy()
    if use_cn:
        env.setdefault("UV_INDEX_URL", CN_PYPI_INDEX_URL)
        env.setdefault("UV_PYTHON_INSTALL_MIRROR", CN_PYTHON_INSTALL_MIRROR)

    sync = subprocess.run(
        [uv_exe, "--directory", str(root), "sync"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    if sync.returncode != 0 and use_cn:
        fallback_env = {**env, "UV_INDEX_URL": CN_PYPI_FALLBACK_URL}
        sync = subprocess.run(
            [uv_exe, "--directory", str(root), "sync"],
            env=fallback_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    steps.append(
        {
            "step": "uv_sync",
            "ok": sync.returncode == 0,
            "stdout": sync.stdout.strip()[-400:],
            "stderr": sync.stderr.strip()[-400:],
        }
    )
    if sync.returncode != 0:
        return {
            "ok": False,
            "repo_dir": str(root),
            "steps": steps,
            "error": "uv sync failed; retry with --cn for Aliyun/Tsinghua/NJU mirrors.",
        }

    boot_cmd = [uv_exe, "--directory", str(root), "run", "poe2", "bootstrap", "pob2", "--json"]
    if force_pob2:
        boot_cmd.append("--force")
    if use_cn:
        boot_cmd.append("--cn")
    if mirror:
        boot_cmd.extend(["--mirror", mirror])

    boot = subprocess.run(
        boot_cmd,
        env={**env, "POE2BRAIN_NO_UPDATE_CHECK": "1", "POE2BRAIN_NO_AUTO_UPDATE": "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    boot_payload: dict[str, Any] = {}
    if boot.returncode == 0 and boot.stdout.strip():
        try:
            boot_payload = json.loads(boot.stdout)
        except ValueError:
            boot_payload = {}
    child_status = boot_payload.get("status") if isinstance(boot_payload, dict) else None
    boot_ok = boot.returncode == 0 and bool(
        isinstance(child_status, dict) and child_status.get("pob2_runtime_ready")
    )
    steps.append(
        {
            "step": "bootstrap_pob2",
            "ok": boot_ok,
            "pob2_dir": (
                child_status.get("pob2_src_dir")
                if isinstance(child_status, dict)
                else str(get_pob2_paths().root_dir)
            ),
            "stderr": boot.stderr.strip()[-400:] if not boot_ok else "",
        }
    )
    clear_update_check_cache()
    new_version = (
        str(child_status.get("version"))
        if isinstance(child_status, dict) and child_status.get("version")
        else __version__
    )
    new_patch = (
        str(child_status.get("patch"))
        if isinstance(child_status, dict) and child_status.get("patch")
        else POE2_PATCH
    )
    return {
        "ok": boot_ok,
        "version": new_version,
        "patch": new_patch,
        "repo_dir": str(root),
        "cn": use_cn,
        "mcp_reload_hint": MCP_RELOAD_HINT,
        "steps": steps,
        **(
            {}
            if boot_ok
            else {
                "error": boot.stderr.strip()[-400:]
                or boot.stdout.strip()[-400:]
                or "poe2 bootstrap pob2 failed."
            }
        ),
    }


def get_auto_update_lock_path() -> Path:
    return get_update_check_cache_path().parent / AUTO_UPDATE_LOCK_FILENAME


def _read_lock_timestamp(lock_path: Path) -> float:
    try:
        raw = lock_path.read_text(encoding="utf-8").strip()
        if raw.startswith("{"):
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("ts") is not None:
                return float(parsed["ts"])
    except (OSError, ValueError, TypeError):
        pass
    try:
        return lock_path.stat().st_mtime
    except OSError:
        return 0.0


def _is_auto_update_lock_fresh(
    lock_path: Path, *, now_fn: Callable[[], float] = time.time
) -> bool:
    if not lock_path.exists():
        return False
    lock_ts = _read_lock_timestamp(lock_path)
    return lock_ts > 0 and (now_fn() - lock_ts) < AUTO_UPDATE_LOCK_STALE_SECONDS


def _acquire_auto_update_lock(
    lock_path: Path, *, now_fn: Callable[[], float] = time.time
) -> bool:
    """Acquire atomic auto-update lockfile with 15-minute stale-lock recovery."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps({"pid": os.getpid(), "ts": now_fn()}) + "\n").encode("utf-8")

    def _try_create() -> bool:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
        return True

    try:
        return _try_create()
    except FileExistsError:
        if _is_auto_update_lock_fresh(lock_path, now_fn=now_fn):
            return False
        try:
            lock_path.unlink(missing_ok=True)
            return _try_create()
        except OSError:
            return False
    except OSError:
        return False


def _release_auto_update_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _background_child_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    env["POE2BRAIN_NO_AUTO_UPDATE"] = "1"
    env["POE2BRAIN_NO_UPDATE_CHECK"] = "1"
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


def _build_auto_update_command(
    package_manager: str,
    *,
    realm: GameRealm | None = None,
    executable: str | Path | None = None,
) -> list[str]:
    use_cn = (realm if realm is not None else get_game_realm()) == GameRealm.CN
    if package_manager == "uvx":
        uvx_exe = resolve_uvx_executable()
        if use_cn:
            return [
                uvx_exe,
                "--index-url",
                CN_PYPI_INDEX_URL,
                "--refresh-package",
                "poe2brain",
                "--from",
                "poe2brain",
                "poe2",
                "--version",
            ]
        return [
            uvx_exe,
            "--refresh-package",
            "poe2brain",
            "--from",
            "poe2brain",
            "poe2",
            "--version",
        ]
    if package_manager == "uv_tool":
        uv_exe = resolve_uv_executable()
        if use_cn:
            return [uv_exe, "tool", "upgrade", "--index-url", CN_PYPI_INDEX_URL, "poe2brain"]
        return [uv_exe, "tool", "upgrade", "poe2brain"]
    if package_manager == "pipx":
        pipx_exe = shutil.which("pipx") or "pipx"
        return [pipx_exe, "upgrade", "poe2brain"]
    py_exe = str(executable if executable is not None else sys.executable)
    if use_cn:
        return [
            py_exe,
            "-m",
            "pip",
            "install",
            "-U",
            "--quiet",
            "-i",
            CN_PYPI_INDEX_URL,
            "poe2brain",
        ]
    return [py_exe, "-m", "pip", "install", "-U", "--quiet", "poe2brain"]


def maybe_trigger_auto_update(
    status: UpdateStatus | None = None,
    *,
    repo_dir: Path | None = None,
    allow_in_tests: bool = False,
    executable: str | Path | None = None,
    prefix: str | Path | None = None,
    now_fn: Callable[[], float] = time.time,
) -> bool:
    """Spawn a detached background updater if a newer release is available and allowed."""
    if is_auto_update_disabled(allow_in_tests=allow_in_tests):
        return False

    eff_status = status or get_update_status(
        repo_dir=repo_dir,
        cached_only=True,
        allow_in_tests=allow_in_tests,
        now_fn=now_fn,
    )
    if not eff_status.update_available or not eff_status.latest_version:
        return False
    if not is_auto_updatable_install_kind(
        repo_dir=repo_dir, executable=executable, prefix=prefix
    ):
        return False

    cache_path = get_update_check_cache_path()
    cached = _read_update_cache_file(cache_path)
    latest_ver = eff_status.latest_version

    already_updated = str(cached.get("auto_updated_to") or "").strip()
    if already_updated and parse_version_tuple(already_updated) >= parse_version_tuple(latest_ver):
        return False

    now_ts = now_fn()
    attempted_ver = str(cached.get("auto_update_attempted_version") or "").strip()
    attempted_ts = float(cached.get("auto_update_attempted_ts") or 0.0)
    if (
        attempted_ver == latest_ver
        and attempted_ts > 0
        and (now_ts - attempted_ts) < AUTO_UPDATE_RETRY_COOLDOWN_SECONDS
    ):
        return False

    lock_path = get_auto_update_lock_path()
    if _is_auto_update_lock_fresh(lock_path, now_fn=now_fn):
        return False

    updated_cache = {
        **cached,
        "auto_update_attempted_version": latest_ver,
        "auto_update_attempted_ts": now_ts,
    }
    _write_update_cache_file(cache_path, updated_cache)

    cmd = [sys.executable, "-m", "poe2brain.setup.updater", "--background-apply"]
    if repo_dir is not None:
        cmd.extend(["--repo-dir", str(Path(repo_dir).resolve())])
    cmd.extend(["--target-version", latest_ver])

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": _background_child_env(),
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
        ) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    else:
        popen_kwargs["start_new_session"] = True
        popen_kwargs["close_fds"] = True

    try:
        subprocess.Popen(cmd, **popen_kwargs)
    except OSError:
        return False
    return True


def run_background_auto_update(
    *,
    repo_dir: Path | None = None,
    target_version: str | None = None,
    executable: str | Path | None = None,
    prefix: str | Path | None = None,
    now_fn: Callable[[], float] = time.time,
) -> dict[str, Any]:
    """Execute the detached auto-update under an atomic lockfile and record outcome."""
    kind = detect_install_kind(repo_dir)
    if not is_auto_updatable_install_kind(
        repo_dir=repo_dir, executable=executable, prefix=prefix
    ):
        return {
            "ok": False,
            "skipped": True,
            "install_kind": kind,
            "reason": "install_kind_not_auto_updatable",
        }

    cache_path = get_update_check_cache_path()
    lock_path = get_auto_update_lock_path()
    if not _acquire_auto_update_lock(lock_path, now_fn=now_fn):
        return {"ok": False, "skipped": True, "install_kind": kind, "reason": "lock_held"}

    try:
        cached = _read_update_cache_file(cache_path)
        latest_ver = (target_version or str(cached.get("latest_version") or "")).strip() or None
        now_ts = now_fn()
        cached["auto_update_attempted_version"] = latest_ver
        cached["auto_update_attempted_ts"] = now_ts
        _write_update_cache_file(cache_path, cached)

        realm = get_game_realm()
        use_cn = realm == GameRealm.CN
        child_env = _background_child_env()
        if use_cn:
            child_env.setdefault("UV_INDEX_URL", CN_PYPI_INDEX_URL)
            child_env.setdefault("UV_PYTHON_INSTALL_MIRROR", CN_PYTHON_INSTALL_MIRROR)
            child_env.setdefault("PIP_INDEX_URL", CN_PYPI_INDEX_URL)

        ok = False
        err_text = ""
        cmd_used: list[str] = []

        if kind == "package":
            pm = detect_package_manager(executable=executable, prefix=prefix)
            cmd_used = _build_auto_update_command(pm, realm=realm, executable=executable)
            try:
                proc = subprocess.run(
                    cmd_used,
                    env=child_env,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=180,
                )
                ok = proc.returncode == 0
                if not ok:
                    err_text = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[
                        -400:
                    ]
            except Exception as exc:
                ok = False
                err_text = str(exc)[-400:]
        elif kind == "archive":
            root = (repo_dir or REPO_ROOT).resolve()
            try:
                _refresh_archive_checkout(root, cn=use_cn)
                uv_exe = resolve_uv_executable()
                cmd_used = [uv_exe, "--directory", str(root), "sync"]
                proc = subprocess.run(
                    cmd_used,
                    env=child_env,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=300,
                )
                if proc.returncode != 0 and use_cn:
                    proc = subprocess.run(
                        cmd_used,
                        env={**child_env, "UV_INDEX_URL": CN_PYPI_FALLBACK_URL},
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=300,
                    )
                ok = proc.returncode == 0
                if not ok:
                    err_text = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[
                        -400:
                    ]
            except Exception as exc:
                ok = False
                err_text = str(exc)[-400:]

        latest_cache = _read_update_cache_file(cache_path)
        latest_cache["auto_update_attempted_version"] = latest_ver
        latest_cache["auto_update_attempted_ts"] = now_ts
        if ok:
            latest_cache["auto_updated_to"] = latest_ver
            latest_cache["auto_update_error"] = None
            _write_update_cache_file(cache_path, latest_cache)
            return {
                "ok": True,
                "install_kind": kind,
                "auto_updated_to": latest_ver,
                "command": cmd_used,
            }
        latest_cache["auto_update_error"] = err_text or "background auto-update failed"
        _write_update_cache_file(cache_path, latest_cache)
        return {
            "ok": False,
            "install_kind": kind,
            "error": latest_cache["auto_update_error"],
            "command": cmd_used,
        }
    finally:
        _release_auto_update_lock(lock_path)


def _resolve_bundled_skill_dir(repo_dir: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if repo_dir is not None:
        candidates.append(repo_dir.resolve() / ".agents" / "skills" / "poe2brain")
    candidates.append(REPO_ROOT / ".agents" / "skills" / "poe2brain")
    candidates.append(Path(__file__).resolve().parents[1] / "_bundled" / "skills" / "poe2brain")
    for cand in candidates:
        if (cand / "SKILL.md").is_file():
            return cand
    return None


def _resolve_bundled_plugin_json(repo_dir: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if repo_dir is not None:
        candidates.append(repo_dir.resolve() / "plugin.json")
    candidates.append(REPO_ROOT / "plugin.json")
    candidates.append(Path(__file__).resolve().parents[1] / "_bundled" / "plugin.json")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _copy_file_if_changed(src: Path, dst: Path) -> bool:
    src_bytes = src.read_bytes()
    try:
        if dst.is_file() and dst.read_bytes() == src_bytes:
            return False
    except OSError:
        pass
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="wb", dir=dst.parent, delete=False) as tmp:
        tmp.write(src_bytes)
    Path(tmp.name).replace(dst)
    return True


def maybe_sync_installed_setup_on_version_change(
    *,
    repo_dir: Path | None = None,
    home: Path | None = None,
    allow_in_tests: bool = False,
) -> list[str]:
    """Refresh existing skill/plugin files once per installed version (<1ms steady state)."""
    if is_auto_update_disabled(allow_in_tests=allow_in_tests):
        return []
    if detect_install_kind(repo_dir) == "git":
        return []

    cache_path = get_update_check_cache_path()
    cached = _read_update_cache_file(cache_path)
    if str(cached.get("synced_setup_version") or "").strip() == __version__:
        return []

    user_home = (home or Path.home()).resolve()
    src_skill_dir = _resolve_bundled_skill_dir(repo_dir)
    src_plugin_json = _resolve_bundled_plugin_json(repo_dir)
    synced: list[str] = []

    if src_skill_dir is not None:
        src_skill_md = src_skill_dir / "SKILL.md"
        src_refs_dir = src_skill_dir / "references"
        for target_skill_dir in (
            user_home / ".agents" / "skills" / "poe2brain",
            user_home / ".claude" / "skills" / "poe2brain",
        ):
            target_skill_md = target_skill_dir / "SKILL.md"
            if not target_skill_md.is_file():
                continue
            if target_skill_dir.is_symlink() or target_skill_md.is_symlink():
                continue
            try:
                if target_skill_dir.resolve() == src_skill_dir.resolve():
                    continue
                if _copy_file_if_changed(src_skill_md, target_skill_md):
                    synced.append(str(target_skill_md))
                if src_refs_dir.is_dir():
                    dst_refs_dir = target_skill_dir / "references"
                    for ref_file in sorted(src_refs_dir.glob("*.md")):
                        dst_ref = dst_refs_dir / ref_file.name
                        if not dst_ref.is_symlink() and _copy_file_if_changed(ref_file, dst_ref):
                            synced.append(str(dst_ref))
            except OSError:
                continue

    if src_plugin_json is not None:
        plugin_target = user_home / ".gemini" / "config" / "plugins" / "poe2brain" / "plugin.json"
        if (
            plugin_target.is_file()
            and not plugin_target.is_symlink()
            and not plugin_target.parent.is_symlink()
        ):
            try:
                if plugin_target.resolve() != src_plugin_json.resolve():
                    if _copy_file_if_changed(src_plugin_json, plugin_target):
                        synced.append(str(plugin_target))
            except OSError:
                pass

    cached["synced_setup_version"] = __version__
    _write_update_cache_file(cache_path, cached)
    return synced


def _main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="poe2brain.setup.updater")
    parser.add_argument(
        "--background-apply",
        action="store_true",
        help="Run a locked background auto-update for package/archive installs.",
    )
    parser.add_argument("--repo-dir", type=Path, default=None)
    parser.add_argument("--target-version", type=str, default=None)
    parsed = parser.parse_args(argv)
    if parsed.background_apply:
        res = run_background_auto_update(
            repo_dir=parsed.repo_dir,
            target_version=parsed.target_version,
        )
        return 0 if res.get("ok") or res.get("skipped") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
