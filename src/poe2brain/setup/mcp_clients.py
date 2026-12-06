# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-JSON MCP client config discovery, entry builders, and installers."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from poe2brain.config import REPO_ROOT

CORE_MCP_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "poe2_status",
        "poe2_init",
        "poe2_search_knowledge",
        "poe2_explain_mechanic",
        "poe2_regex",
        "poe2_pob_import_local",
        "poe2_pob_load",
        "poe2_pob_export",
        "poe2_pob_audit",
        "poe2_pob_supports",
        "poe2_pob_optimize_runes",
        "poe2_currency_price",
        "poe2_parse_item",
        "poe2_trade_link",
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

_CODEX_SECTION_RE = re.compile(r"(?ms)^\[mcp_servers\.poe2brain\]\r?\n(?:^(?!\[).*?(?:\r?\n|\Z))*")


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
