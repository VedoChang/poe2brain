# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-JSON MCP setup, domestic mirror helpers, environment doctor, update & uninstall."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from poe2brain import __version__
from poe2brain.config import (
    CN_REPO_URL,
    CN_VERSION_MANIFEST_URL,
    DEFAULT_LEAGUE,
    GLOBAL_VERSION_MANIFEST_URL,
    POE2_PATCH,
    REPO_ROOT,
    REPO_URL,
    USER_AGENT,
    GameRealm,
    get_cache_dir,
    get_game_realm,
    get_gamedata_db_path,
    get_pob2_paths,
    get_update_check_cache_path,
)
from poe2brain.models.common import UpdateStatus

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
MCP_RELOAD_HINT: str = (
    "Restart or toggle the poe2brain MCP server in your AI client so the updated version loads."
)

CORE_MCP_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "poe2_status",
        "poe2_init",
        "poe2_search_knowledge",
        "poe2_explain_mechanic",
        "poe2_waystone_regex",
        "poe2_pob_import_local",
        "poe2_pob_load",
        "poe2_pob_export",
        "poe2_pob_audit",
        "poe2_pob_supports",
        "poe2_pob_optimize_runes",
        "poe2_currency_price",
        "poe2_parse_item",
        "poe2_find_upgrades",
        "poe2_plan_upgrades",
        "poe2_triage_dump",
        "poe2_craft_plan",
        "poe2_ninja_search",
        "poe2_filter_generate",
        "poe2_filter_restyle",
        "poe2_filter_validate",
    }
)

SUPPORTED_MCP_CLIENTS: tuple[str, ...] = (
    "cursor",
    "trae",
    "claude",
    "codex",
    "antigravity",
    "windsurf",
    "cherry",
)
SUPPORTED_MCP_PROFILES: tuple[str, ...] = ("full", "core")


def resolve_uv_executable(explicit: str | None = None) -> str:
    """Resolve an absolute `uv` executable path so GUI MCP clients never hit ENOENT."""
    if explicit:
        return explicit
    found = shutil.which("uv")
    if found:
        return Path(found).resolve().as_posix() if os.name != "nt" else str(Path(found).resolve())

    home = Path.home()
    candidates = (
        [
            home / ".local" / "bin" / "uv.exe",
            home / ".cargo" / "bin" / "uv.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "uv" / "uv.exe",
        ]
        if os.name == "nt"
        else [
            home / ".local" / "bin" / "uv",
            home / ".cargo" / "bin" / "uv",
            Path("/opt/homebrew/bin/uv"),
            Path("/usr/local/bin/uv"),
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return str(cand.resolve())
    return "uv"


def _posix_path_str(path: Path) -> str:
    """Return forward-slash absolute path (safe inside JSON/TOML on Windows & POSIX)."""
    return path.resolve().as_posix()


def build_mcp_server_entry(
    repo_dir: Path | None = None,
    *,
    profile: str = "full",
    uv_path: str | None = None,
) -> dict[str, Any]:
    """Build a canonical STDIO MCP server definition for `poe2brain`."""
    if profile not in SUPPORTED_MCP_PROFILES:
        raise ValueError(
            f"Unsupported MCP profile {profile!r}; choose from {SUPPORTED_MCP_PROFILES}"
        )
    root = (repo_dir or REPO_ROOT).resolve()
    uv_cmd = resolve_uv_executable(uv_path)
    if os.name == "nt":
        uv_cmd = Path(uv_cmd).as_posix() if "\\" in uv_cmd else uv_cmd
    args = ["--directory", _posix_path_str(root), "run", "poe2brain-mcp"]
    if profile != "full":
        args.extend(["--profile", profile])
    return {
        "command": uv_cmd,
        "args": args,
    }


def _client_config_paths(home: Path | None = None) -> dict[str, list[Path]]:
    """Return known MCP config file paths per AI client on the current OS."""
    h = (home or Path.home()).resolve()
    is_win = os.name == "nt"
    is_mac = sys.platform == "darwin"
    appdata = Path(os.environ.get("APPDATA", str(h / "AppData" / "Roaming")))

    if is_win:
        trae_paths = [
            appdata / "Trae" / "User" / "mcp.json",
            appdata / "Trae CN" / "User" / "mcp.json",
        ]
    elif is_mac:
        app_sup = h / "Library" / "Application Support"
        trae_paths = [
            app_sup / "Trae" / "User" / "mcp.json",
            app_sup / "Trae CN" / "User" / "mcp.json",
        ]
    else:
        trae_paths = [
            h / ".config" / "Trae" / "User" / "mcp.json",
            h / ".config" / "Trae CN" / "User" / "mcp.json",
        ]

    return {
        "cursor": [h / ".cursor" / "mcp.json"],
        "trae": trae_paths,
        "claude": [h / ".claude.json"],
        "codex": [h / ".codex" / "config.toml"],
        "antigravity": [h / ".gemini" / "antigravity" / "mcp_config.json"],
        "windsurf": [h / ".codeium" / "windsurf" / "mcp_config.json"],
    }


def _merge_json_mcp_file(
    path: Path, entry: dict[str, Any], *, dry_run: bool = False
) -> dict[str, Any]:
    existing: dict[str, Any] = {}
    if path.is_file():
        raw = path.read_text(encoding="utf-8").strip()
        if raw:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError(f"{path} is not a JSON object")
            existing = parsed

    servers = existing.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        existing["mcpServers"] = servers
    servers["poe2brain"] = entry

    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"path": str(path), "written": not dry_run, "format": "json"}


def _remove_json_mcp_entry(path: Path, *, dry_run: bool = False) -> bool:
    if not path.is_file():
        return False
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict) or "poe2brain" not in servers:
        return False
    del servers["poe2brain"]
    if not dry_run:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


_CODEX_SECTION_RE = re.compile(r"(?ms)^\[mcp_servers\.poe2brain\]\r?\n(?:^(?!\[).*?(?:\r?\n|\Z))*")


def _format_codex_toml_block(entry: dict[str, Any]) -> str:
    cmd = json.dumps(entry["command"])
    args = ", ".join(json.dumps(a) for a in entry["args"])
    return f"[mcp_servers.poe2brain]\ncommand = {cmd}\nargs = [{args}]\n"


def _merge_codex_toml_file(
    path: Path, entry: dict[str, Any], *, dry_run: bool = False
) -> dict[str, Any]:
    block = _format_codex_toml_block(entry)
    content = path.read_text(encoding="utf-8") if path.is_file() else ""
    if _CODEX_SECTION_RE.search(content):
        updated = _CODEX_SECTION_RE.sub(block, content, count=1)
    else:
        sep = "\n" if content and not content.endswith("\n") else ""
        blank = "\n" if content.strip() else ""
        updated = f"{content}{sep}{blank}{block}"
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return {"path": str(path), "written": not dry_run, "format": "toml"}


def _remove_codex_toml_entry(path: Path, *, dry_run: bool = False) -> bool:
    if not path.is_file():
        return False
    content = path.read_text(encoding="utf-8")
    if not _CODEX_SECTION_RE.search(content):
        return False
    updated = _CODEX_SECTION_RE.sub("", content).strip()
    if updated:
        updated += "\n"
    if not dry_run:
        path.write_text(updated, encoding="utf-8")
    return True


def _copy_to_clipboard(text: str) -> bool:
    if os.name == "nt":
        cmd = ["clip"]
    elif sys.platform == "darwin":
        cmd = ["pbcopy"]
    elif shutil.which("wl-copy"):
        cmd = ["wl-copy"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard"]
    else:
        return False
    try:
        proc = subprocess.run(cmd, input=text, text=True, check=False, timeout=5)
        return proc.returncode == 0
    except Exception:
        return False


def detect_installed_clients(home: Path | None = None) -> dict[str, dict[str, Any]]:
    """Detect which AI clients have config directories present on this machine."""
    paths_map = _client_config_paths(home)
    out: dict[str, dict[str, Any]] = {}
    for client, paths in paths_map.items():
        matched = [str(p) for p in paths if p.is_file() or p.parent.is_dir()]
        configured = False
        for p in paths:
            if not p.is_file():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            if "poe2brain" in text:
                configured = True
                break
        out[client] = {
            "detected": bool(matched),
            "configured": configured,
            "paths": matched or [str(paths[0])],
        }
    return out


def setup_mcp_clients(
    clients: list[str],
    *,
    profile: str = "full",
    repo_dir: Path | None = None,
    uv_path: str | None = None,
    home: Path | None = None,
    dry_run: bool = False,
    copy_clipboard: bool = False,
) -> dict[str, Any]:
    """Configure one or more AI clients to connect to `poe2brain-mcp` with zero manual JSON."""
    normalized: list[str] = []
    for raw in clients:
        name = raw.strip().lower()
        if name == "cherry-studio":
            name = "cherry"
        if name == "all":
            normalized.extend(
                ["cursor", "trae", "claude", "codex", "antigravity", "windsurf", "cherry"]
            )
        elif name in SUPPORTED_MCP_CLIENTS:
            normalized.append(name)
        else:
            raise ValueError(
                f"Unknown client {raw!r}. Supported: {', '.join(SUPPORTED_MCP_CLIENTS)}, all"
            )
    deduped = list(dict.fromkeys(normalized))
    if not deduped:
        deduped = ["cursor", "cherry"]

    entry = build_mcp_server_entry(repo_dir=repo_dir, profile=profile, uv_path=uv_path)
    json_snippet = json.dumps({"mcpServers": {"poe2brain": entry}}, indent=2, ensure_ascii=False)
    paths_map = _client_config_paths(home)
    results: dict[str, Any] = {}

    for client in deduped:
        if client == "cherry":
            copied = _copy_to_clipboard(json_snippet) if (copy_clipboard and not dry_run) else False
            results["cherry"] = {
                "mode": "paste_json_import",
                "copied_to_clipboard": copied,
                "steps_zh": [
                    "打开 Cherry Studio → 设置 → MCP 服务器 → 添加服务器 → 从 JSON 导入",
                    "粘贴下方（或已复制的）JSON 并保存开启开关",
                    "回到聊天窗口，点亮输入框下方的「MCP 工具/小锤子」图标并勾选 poe2brain",
                ],
                "assistant_prompt_zh": (
                    "流放之路2机制、连法、配装、做装与市集价格必须先调 poe2brain 核实，"
                    "绝不凭记忆按一代老机制答；中文对话传 lang='zh'，"
                    "并先核对抗性上限、精魂与双武器组。"
                ),
                "json": json_snippet,
            }
            continue

        target_paths = paths_map[client]
        if client == "trae":
            existing_dirs = [p for p in target_paths if p.parent.is_dir() or p.is_file()]
            chosen = existing_dirs or [target_paths[0]]
        else:
            chosen = [target_paths[0]]

        written_list = []
        for p in chosen:
            if client == "codex":
                written_list.append(_merge_codex_toml_file(p, entry, dry_run=dry_run))
            else:
                written_list.append(_merge_json_mcp_file(p, entry, dry_run=dry_run))
        results[client] = written_list[0] if len(written_list) == 1 else written_list

    clipboard_ok = False
    if copy_clipboard and not dry_run and "cherry" not in results:
        clipboard_ok = _copy_to_clipboard(json_snippet)

    from poe2brain.mcp_server import _MCP_TOOL_REGISTRY

    return {
        "ok": True,
        "profile": profile,
        "tool_count": len(CORE_MCP_TOOL_NAMES) if profile == "core" else len(_MCP_TOOL_REGISTRY),
        "dry_run": dry_run,
        "entry": entry,
        "json_snippet": json_snippet,
        "copied_to_clipboard": clipboard_ok
        or results.get("cherry", {}).get("copied_to_clipboard", False),
        "clients": results,
    }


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
                live_patch = (
                    str(data.get("live_poe2_patch") or "").strip() or latest_patch
                )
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
    cache_fresh = checked_ts > 0 and (now_ts - checked_ts) < UPDATE_CHECK_TTL_SECONDS
    in_backoff = failed_ts > 0 and (now_ts - failed_ts) < UPDATE_FAILURE_BACKOFF_SECONDS

    if not force_refresh and (
        cached_only
        or is_update_check_disabled(allow_in_tests=allow_in_tests)
        or cache_fresh
        or in_backoff
    ):
        return _build_update_status_from_cache(
            cached, repo_dir=repo_dir, realm=realm, now_ts=now_ts
        )

    fetched: dict[str, str | None] | None = None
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
                if parsed is not None:
                    fetched = parsed
                    break
            except httpx.HTTPError:
                continue

    if fetched is not None:
        iso_now = datetime.fromtimestamp(now_ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        updated_cache = {
            **cached,
            "checked_ts": now_ts,
            "checked_at": iso_now,
            "failed_ts": 0.0,
            "latest_version": fetched["latest_version"],
            "latest_poe2_patch": fetched["latest_poe2_patch"],
            "live_poe2_patch": fetched["live_poe2_patch"],
        }
        _write_update_cache_file(cache_path, updated_cache)
        return _build_update_status_from_cache(
            updated_cache, repo_dir=repo_dir, realm=realm, now_ts=now_ts
        )

    _write_update_cache_file(cache_path, {**cached, "failed_ts": now_ts})
    return _build_update_status_from_cache(cached, repo_dir=repo_dir, realm=realm, now_ts=now_ts)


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
    from poe2brain.pob.bootstrap import is_pob2_commit_current, read_pob2_manifest_commit

    root = (repo_dir or REPO_ROOT).resolve()
    cwd = Path.cwd().resolve()
    cache_dir = get_cache_dir()
    db_path = get_gamedata_db_path()
    pob_paths = get_pob2_paths()
    pob_commit = read_pob2_manifest_commit(pob_paths)
    pob_commit_ok = is_pob2_commit_current(pob_paths)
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
        "cache_dir": str(cache_dir),
        "cache_size_mb": round(_dir_size_bytes(cache_dir) / (1024 * 1024), 2),
        "clients": detect_installed_clients(home=home),
        "cn_mirrors": {
            "pypi": CN_PYPI_INDEX_URL,
            "python_install": CN_PYTHON_INSTALL_MIRROR,
            "git_repo": f"{CN_REPO_URL}.git",
        },
        "update": update_info.model_dump(mode="json"),
        "network": network,
        "issues": issues,
    }


_TRACKED_ARCHIVE_DIRS: tuple[str, ...] = (
    "src",
    "data",
    "scripts",
    "docs",
    "benchmarks",
    ".agents",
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

        for dname in _TRACKED_ARCHIVE_DIRS:
            src_d = src_root / dname
            if not src_d.is_dir():
                continue
            dst_d = root / dname
            if dst_d.exists():
                shutil.rmtree(dst_d)
            shutil.copytree(src_d, dst_d)

        for fname in _TRACKED_ARCHIVE_FILES:
            src_f = src_root / fname
            if src_f.is_file():
                shutil.copy2(src_f, root / fname)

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
        env={**env, "POE2BRAIN_NO_UPDATE_CHECK": "1"},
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
