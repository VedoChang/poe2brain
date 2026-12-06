# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from poe2brain.output_guard import OutputControls

# ---------------------------------------------------------------------------
# Ultra-lean pure-stdlib fast-paths (<45ms wall clock!)
# Top-level imports ONLY `os` and `sys` (already loaded by Python startup).
# Zero typer/click/rich/pydantic/httpx/pathlib/re/socket/sqlite3 at import!
# ---------------------------------------------------------------------------

_LARGE_PAYLOAD_THRESHOLD_BYTES = 16_384
_DEFAULT_LEAGUE_FALLBACK = "Forbidden Rites"
_DEFAULT_PATCH_FALLBACK = "0.5.5"
_POB2_PINNED_COMMIT_FALLBACK = "97b8e1d340ec2a498ac15818885033a1c6370236"
_UPDATE_CHECK_TTL_SECONDS: float = 43200.0
_UPDATE_FAILURE_BACKOFF_SECONDS: float = 1800.0
_UPDATE_NOTIFY_SNOOZE_SECONDS: float = 86400.0
_MCP_RELOAD_HINT: str = (
    "Restart or toggle the poe2brain MCP server in your AI client so the updated version loads."
)
_CN_PYPI_INDEX_URL = "https://mirrors.aliyun.com/pypi/simple/"

_LANGUAGE_ALIASES: dict[str, str] = {
    "en": "en",
    "en-us": "en",
    "us": "en",
    "zh": "zh-CN",
    "cn": "zh-CN",
    "zh-cn": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "tw": "zh-TW",
    "zh-tw": "zh-TW",
    "zh_tw": "zh-TW",
    "zh-hant": "zh-TW",
}

_FTS_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "be",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "how",
        "does",
        "do",
        "what",
        "why",
        "can",
        "poe",
        "poe1",
        "poe2",
        "work",
        "works",
    }
)

_SPELLING_SYNONYMS: dict[str, str] = {
    "armor": "armour",
    "armour": "armor",
    "defense": "defence",
    "defence": "defense",
    "defenses": "defences",
    "defences": "defenses",
    "homogenizing": "homogenising",
    "homogenising": "homogenizing",
    "homogenize": "homogenise",
    "homogenise": "homogenize",
    "crystallization": "crystallisation",
    "crystallisation": "crystallization",
    "catalyzing": "catalysing",
    "catalysing": "catalyzing",
    "scepter": "sceptre",
    "sceptre": "scepter",
    "scepters": "sceptres",
    "sceptres": "sceptres",
    "jeweler": "jeweller",
    "jeweller": "jeweler",
    "jewelers": "jewellers",
    "jewellers": "jewelers",
    "color": "colour",
    "colour": "color",
}

_TOPIC_ABBREVIATIONS: dict[str, str] = {
    "ci": "Chaos Inoculation",
    "eb": "Eldritch Battery",
    "mom": "Mind Over Matter",
    "aof": "Avatar of Fire",
    "es": "Energy Shield",
    "coc": "Cast on Critical meta energy",
    "6l": "uncut gems jewellers sockets",
    "6-link": "uncut gems jewellers sockets",
    "six-link": "uncut gems jewellers sockets",
}

_DEFAULT_TAME_BEAST_RULE: str = (
    "Tame Beast captures Rare Beast-category monsters as a Reviving Companion "
    "(reserves % Spirit; default limit 1 Companion). Bind Spectre binds any "
    "non-unique Spectre-eligible monster for flat Spirit."
)


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _fast_repo_root() -> str:
    # __file__ is <repo>/src/poe2brain/cli/__init__.py -> parents[3] is <repo>
    return os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    )


def _fast_bundled_data_dir() -> str:
    pkg_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    dev_dir = os.path.join(_fast_repo_root(), "data")
    if os.path.isdir(dev_dir):
        return dev_dir
    return os.path.join(pkg_dir, "_data")


def _fast_patch() -> str:
    return os.environ.get("POE2BRAIN_PATCH", "").strip() or _DEFAULT_PATCH_FALLBACK


def _fast_default_league() -> str:
    return os.environ.get("POE2BRAIN_LEAGUE", _DEFAULT_LEAGUE_FALLBACK)


def _fast_cache_dir() -> str:
    override = os.environ.get("POE2BRAIN_CACHE_DIR")
    if override:
        return os.path.realpath(os.path.expanduser(override))
    return os.path.realpath(os.path.join(os.path.expanduser("~"), ".cache", "poe2brain"))


def _fast_game_realm() -> str | None:
    path = os.path.join(_fast_cache_dir(), "realm")
    try:
        with open(path, encoding="utf-8") as fh:
            val = fh.read().strip()
        return val if val in ("international", "cn") else None
    except OSError:
        return None


def _fast_preferred_lang() -> str:
    env_lang = os.environ.get("POE2BRAIN_LANG", "").strip().lower()
    if env_lang in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[env_lang]
    path = os.path.join(_fast_cache_dir(), "lang")
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read().strip().lower()
        if raw in _LANGUAGE_ALIASES:
            return _LANGUAGE_ALIASES[raw]
    except OSError:
        pass
    if _fast_game_realm() == "cn":
        return "zh-CN"
    return "en"


def _fast_pob2_root_dir() -> str:
    override = os.environ.get("POE2BRAIN_POB2_DIR")
    if override:
        return os.path.realpath(os.path.expanduser(override))
    return os.path.join(_fast_cache_dir(), "pob2")


def _fast_slots_dir() -> str:
    base = os.path.join(_fast_cache_dir(), "pob_slots")
    return os.path.join(base, "cn") if _fast_game_realm() == "cn" else base


def _fast_gamedata_db_path() -> str:
    data_dir = _fast_bundled_data_dir()
    exact = os.path.join(data_dir, f"poe2_{_fast_patch()}.sqlite")
    if os.path.isfile(exact):
        return exact
    try:
        names = [
            n
            for n in os.listdir(data_dir)
            if n.startswith("poe2_")
            and n.endswith(".sqlite")
            and os.path.isfile(os.path.join(data_dir, n))
        ]
    except OSError:
        return exact
    if not names:
        return exact

    def _ver_key(name: str) -> tuple[int, tuple[int, ...], str]:
        mid = name[5:-7]
        parts = mid.split(".")
        if parts and all(p.isdigit() for p in parts):
            return (1, tuple(int(p) for p in parts), name)
        return (0, (), name)

    names.sort(key=_ver_key, reverse=True)
    return os.path.join(data_dir, names[0])


def _fast_is_valid_slot_name(slot: str) -> bool:
    if not slot:
        return False
    for ch in slot:
        code = ord(ch)
        if code >= 0x80:
            continue
        if ch.isalnum() or ch in "._-":
            continue
        return False
    return True


def _fast_has_cjk(text: str) -> bool:
    return any(0x3400 <= ord(ch) <= 0x9FFF for ch in text)


def _parse_version_tuple_fast(raw: str | None) -> tuple[int, ...]:
    if not raw:
        return (0, 0, 0)
    nums: list[int] = []
    cur = ""
    for ch in raw:
        if ch.isdigit():
            cur += ch
        elif cur:
            nums.append(int(cur))
            cur = ""
    if cur:
        nums.append(int(cur))
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _read_json_commit_fast_str(path: str) -> str | None:
    if not os.path.isfile(path):
        return None
    import json

    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw = str(data.get("pob2_commit") or data.get("commit") or data.get("pob2_ref") or "").strip()
    return raw or None


def _read_commit_marker_fast_str(marker_path: str) -> str | None:
    if not os.path.isfile(marker_path):
        return None
    try:
        with open(marker_path, encoding="utf-8") as fh:
            raw = fh.read().strip()
    except OSError:
        return None
    if not raw:
        return None
    if raw.startswith("{"):
        import json

        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if isinstance(data, dict):
            val = str(
                data.get("pob2_commit") or data.get("commit") or data.get("pob2_ref") or ""
            ).strip()
            return val or None
        return None
    return raw.splitlines()[0].strip() or None


def _read_git_head_fast_str(repo_dir: str) -> str | None:
    git_dir = os.path.join(repo_dir, ".git")
    if os.path.isfile(git_dir):
        try:
            with open(git_dir, encoding="utf-8", errors="ignore") as fh:
                ptr = fh.read().strip()
            if ptr.lower().startswith("gitdir:"):
                git_dir = os.path.realpath(os.path.join(repo_dir, ptr.split(":", 1)[1].strip()))
        except OSError:
            return None
    head_path = os.path.join(git_dir, "HEAD")
    if not os.path.isfile(head_path):
        return None
    try:
        with open(head_path, encoding="utf-8", errors="ignore") as fh:
            head_raw = fh.read().strip()
    except OSError:
        return None
    if not head_raw:
        return None
    if head_raw.startswith("ref:"):
        ref_name = head_raw.split(":", 1)[1].strip()
        ref_file = os.path.join(git_dir, ref_name)
        if os.path.isfile(ref_file):
            try:
                with open(ref_file, encoding="utf-8", errors="ignore") as fh:
                    sha = fh.read().strip()
                if sha:
                    return sha
            except OSError:
                pass
        packed = os.path.join(git_dir, "packed-refs")
        if os.path.isfile(packed):
            try:
                with open(packed, encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        s = line.strip()
                        if not s or s.startswith("#") or s.startswith("^"):
                            continue
                        parts = s.split()
                        if len(parts) >= 2 and parts[1] == ref_name:
                            return parts[0]
            except OSError:
                pass
        return None
    return head_raw


def _read_pob2_manifest_commit_fast(root_dir: Path | str) -> str | None:
    root_s = os.fspath(root_dir)
    repo_s = os.path.join(root_s, "PathOfBuilding-PoE2")
    for candidate in (
        _read_json_commit_fast_str(os.path.join(root_s, "manifest.json")),
        _read_commit_marker_fast_str(os.path.join(repo_s, ".pob2_commit")),
        _read_commit_marker_fast_str(os.path.join(root_s, ".pob2_commit")),
        _read_json_commit_fast_str(os.path.join(repo_s, "poe2brain_engine_manifest.json")),
        _read_git_head_fast_str(repo_s),
    ):
        if candidate:
            return candidate
    return None


def _fast_impersonation_enabled() -> bool:
    raw = os.environ.get("POE2BRAIN_BROWSER_IMPERSONATION", "").strip().lower()
    if raw:
        return raw in {"1", "true", "yes", "on"}
    import importlib.util

    return importlib.util.find_spec("curl_cffi") is not None


def _fast_default_daemon_socket_path_str() -> str:
    override = os.environ.get("POE2BRAIN_POB_SOCKET", "").strip()
    if override:
        return os.path.expanduser(override)
    cache_dir = _fast_cache_dir()
    if os.name == "nt":
        return os.path.join(cache_dir, "pob2_daemon.tcp.json")
    cand = os.path.join(cache_dir, "pob2_daemon.sock")
    if len(cand.encode("utf-8")) > 96 and os.path.isdir("/tmp"):
        import hashlib

        tag = hashlib.sha256(cache_dir.encode("utf-8")).hexdigest()[:12]
        return f"/tmp/p2b-{tag}.sock"
    return cand


def _fast_pid_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _extract_fast_controls_raw(
    args: list[str],
) -> tuple[bool, bool, list[str], str | None, int | None, list[str]] | None:
    """Zero-import universal output flag extractor. Returns None to fall back to Typer."""
    compact = False
    full = False
    fields_raw: list[str] = []
    json_out: str | None = None
    max_bytes: int | None = None
    cleaned: list[str] = []

    i = 0
    n = len(args)
    while i < n:
        tok = args[i]
        if tok in ("--", "--help", "-h", "--open-browser"):
            return None
        if tok == "--compact":
            compact = True
            i += 1
            continue
        if tok == "--full":
            full = True
            i += 1
            continue
        if tok == "--fields":
            if i + 1 >= n:
                return None
            fields_raw.append(args[i + 1])
            i += 2
            continue
        if tok.startswith("--fields="):
            fields_raw.append(tok.split("=", 1)[1])
            i += 1
            continue
        if tok == "--json-out":
            if i + 1 >= n:
                return None
            json_out = args[i + 1]
            i += 2
            continue
        if tok.startswith("--json-out="):
            json_out = tok.split("=", 1)[1]
            i += 1
            continue
        if tok == "--max-bytes":
            if i + 1 >= n:
                return None
            try:
                parsed = int(args[i + 1])
            except ValueError:
                return None
            if parsed <= 0:
                return None
            max_bytes = parsed
            i += 2
            continue
        if tok.startswith("--max-bytes="):
            try:
                parsed = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            if parsed <= 0:
                return None
            max_bytes = parsed
            i += 1
            continue
        cleaned.append(tok)
        i += 1

    return compact, full, fields_raw, json_out, max_bytes, cleaned


def _fast_attach_runtime_notices(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Attach runtime notices via pure stdlib, or return None if patch/update notice needs Typer."""
    from poe2brain import __version__

    cache_path = os.path.join(_fast_cache_dir(), "update_check.json")
    if os.path.isfile(cache_path):
        import json

        try:
            with open(cache_path, encoding="utf-8") as fh:
                cached = json.load(fh)
        except (OSError, ValueError):
            cached = {}
        if isinstance(cached, dict):
            live = str(
                cached.get("live_poe2_patch") or cached.get("latest_poe2_patch") or ""
            ).strip()
            if live and _parse_version_tuple_fast(live) > _parse_version_tuple_fast(_fast_patch()):
                return None
            auto_to = str(cached.get("auto_updated_to") or "").strip()
            if auto_to and _parse_version_tuple_fast(auto_to) > _parse_version_tuple_fast(
                __version__
            ):
                return None

    if _fast_game_realm() is None:
        return {
            **payload,
            "_runtime_notices": [
                {
                    "code": "game_realm_unset",
                    "message": (
                        "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                        "国际服 (international), then call poe2_init "
                        "(or `poe2 init <cn|international>`)."
                    ),
                    "action": "poe2_init",
                }
            ],
        }
    return payload


def _emit_fast_json_raw(
    payload: Any,
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
    include_runtime_notices: bool = True,
) -> bool:
    import json

    if include_runtime_notices and isinstance(payload, dict):
        attached = _fast_attach_runtime_notices(payload)
        if attached is None:
            return False
        payload = attached

    env_limit = "" if full else os.environ.get("POE2BRAIN_MAX_JSON_BYTES", "").strip()
    needs_guard = bool(
        compact or fields_raw or json_out is not None or max_bytes is not None or env_limit
    )
    if needs_guard:
        from pathlib import Path

        from poe2brain.output_guard import (
            OutputControls,
            parse_fields_spec,
            serialize_json_payload,
        )

        controls = OutputControls(
            compact=compact,
            fields=parse_fields_spec(fields_raw),
            json_out=Path(json_out) if json_out is not None else None,
            max_bytes=max_bytes,
            full=full,
        )
        serialized = serialize_json_payload(payload, controls)
    else:
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)

    sys.stdout.write(serialized + "\n")
    sys.stdout.flush()
    if not full and len(serialized.encode("utf-8")) > _LARGE_PAYLOAD_THRESHOLD_BYTES:
        kb = len(serialized.encode("utf-8")) / 1024.0
        sys.stderr.write(
            f"[poe2-hint] JSON output is {kb:.1f} KB — "
            "narrow with --fields, --compact, --json-out <file>, or pass --full to silence.\n"
        )
        sys.stderr.flush()
    return True


def _emit_fast_error_raw(
    *,
    error_code: str,
    error_type: str,
    message: str,
    hint: str,
    json_output: bool,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int:
    if json_output:
        payload = {
            "ok": False,
            "error": message,
            "error_type": error_type,
            "error_code": error_code,
            "hint": hint,
        }
        _emit_fast_json_raw(
            payload,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
            include_runtime_notices=False,
        )
    else:
        sys.stderr.write(f"Error ({error_type}): {message}\n")
        if hint:
            sys.stderr.write(f"Hint: {hint}\n")
        sys.stderr.flush()
    return 1


def _fast_build_update_status_dict() -> dict[str, Any] | None:
    import json
    import time

    from poe2brain import __version__

    realm = _fast_game_realm()
    patch = _fast_patch()
    now_ts = time.time()
    cache_path = os.path.join(_fast_cache_dir(), "update_check.json")
    cached: dict[str, Any] = {}
    if os.path.isfile(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                cached = raw
        except (OSError, ValueError):
            cached = {}

    checked_ts = float(cached.get("checked_ts") or 0.0)
    failed_ts = float(cached.get("failed_ts") or 0.0)
    cached_latest = str(cached.get("latest_version") or "").strip()
    cached_for_ver = str(cached.get("checked_for_version") or "").strip()
    cache_stale_for_upgrade = bool(
        cached_latest
        and _parse_version_tuple_fast(cached_latest) < _parse_version_tuple_fast(__version__)
        and cached_for_ver != __version__
    )
    cache_fresh = (
        checked_ts > 0
        and (now_ts - checked_ts) < _UPDATE_CHECK_TTL_SECONDS
        and not cache_stale_for_upgrade
    )
    in_backoff = failed_ts > 0 and (now_ts - failed_ts) < _UPDATE_FAILURE_BACKOFF_SECONDS
    checks_disabled = (
        _truthy_env("POE2BRAIN_NO_UPDATE_CHECK")
        or _truthy_env("NO_UPDATE_NOTIFIER")
        or _truthy_env("CI")
        or bool(os.environ.get("PYTEST_CURRENT_TEST"))
    )
    if not (checks_disabled or cache_fresh or in_backoff):
        return None

    root = _fast_repo_root()
    if os.path.exists(os.path.join(root, ".git")):
        kind = "git"
    elif os.path.isfile(os.path.join(root, "pyproject.toml")):
        kind = "archive"
    else:
        kind = "package"

    if kind == "package":
        if realm == "cn":
            upgrade_cmd = f"uvx --index-url {_CN_PYPI_INDEX_URL} --refresh poe2brain@latest status"
        else:
            upgrade_cmd = "uvx --refresh poe2brain@latest status"
    else:
        root_str = root.replace("\\", "/") if os.name != "nt" else root
        cn_flag = " --cn" if realm == "cn" else ""
        upgrade_cmd = f'uv --directory "{root_str}" run poe2 update{cn_flag}'

    latest_ver = str(cached.get("latest_version") or "").strip() or None
    latest_patch = str(cached.get("latest_poe2_patch") or "").strip() or None
    live_patch = str(cached.get("live_poe2_patch") or "").strip() or latest_patch
    checked_at = str(cached.get("checked_at") or "").strip() or None

    update_available = bool(
        latest_ver
        and _parse_version_tuple_fast(latest_ver) > _parse_version_tuple_fast(__version__)
    )
    remote_patch = live_patch or latest_patch
    patch_outdated = bool(
        remote_patch
        and _parse_version_tuple_fast(remote_patch) > _parse_version_tuple_fast(patch)
    )

    last_notified_ver = str(cached.get("last_notified_version") or "").strip()
    last_notified_ts = float(cached.get("last_notified_ts") or 0.0)
    if patch_outdated:
        should_notify = True
    elif update_available and latest_ver:
        should_notify = (
            last_notified_ver != latest_ver
            or (now_ts - last_notified_ts) >= _UPDATE_NOTIFY_SNOOZE_SECONDS
        )
    else:
        should_notify = False

    auto_updated_raw = str(cached.get("auto_updated_to") or "").strip() or None
    auto_updated_to = (
        auto_updated_raw
        if auto_updated_raw
        and _parse_version_tuple_fast(auto_updated_raw) > _parse_version_tuple_fast(__version__)
        else None
    )
    synced_setup_version = str(cached.get("synced_setup_version") or "").strip() or None

    auto_disabled = (
        checks_disabled
        or _truthy_env("POE2BRAIN_NO_AUTO_UPDATE")
        or _truthy_env("DISABLE_AUTOUPDATER")
    )
    if auto_disabled or kind == "git":
        auto_update_enabled = False
    elif kind == "archive":
        auto_update_enabled = os.path.isdir(root) and os.access(root, os.W_OK)
    else:
        return None

    return {
        "checked_at": checked_at,
        "latest_version": latest_ver,
        "latest_poe2_patch": latest_patch,
        "live_poe2_patch": live_patch,
        "update_available": update_available,
        "patch_outdated": patch_outdated,
        "should_notify": should_notify,
        "install_kind": kind,
        "upgrade_command": upgrade_cmd,
        "mcp_reload_hint": _MCP_RELOAD_HINT,
        "auto_update_enabled": auto_update_enabled,
        "auto_updated_to": auto_updated_to,
        "synced_setup_version": synced_setup_version,
    }


def _fast_version_json(
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    from poe2brain import ATTRIBUTION, LICENSE_SPDX, __version__

    update_dict = _fast_build_update_status_dict()
    if update_dict is None:
        return None

    pob2_root = _fast_pob2_root_dir()
    bin_dir = os.path.join(pob2_root, "bin")
    repo_dir = os.path.join(pob2_root, "PathOfBuilding-PoE2")
    src_dir = os.path.join(repo_dir, "src")
    runtime_dir = os.path.join(repo_dir, "runtime")
    luajit_bin = os.path.join(bin_dir, "luajit.exe" if os.name == "nt" else "luajit")
    luautf8_lib = os.path.join(bin_dir, "lua-utf8.dll" if os.name == "nt" else "lua-utf8.so")
    win_lua_dll = os.path.join(runtime_dir, "lua51.dll")
    win_luautf8_dll = os.path.join(runtime_dir, "lua-utf8.dll")

    pob_files_ok = os.path.isfile(os.path.join(src_dir, "HeadlessWrapper.lua")) and os.path.isfile(
        os.path.join(runtime_dir, "lua", "dkjson.lua")
    )
    if not pob_files_ok:
        pob_ready = False
    elif os.name == "nt":
        pob_ready = (os.path.isfile(luajit_bin) and os.path.isfile(luautf8_lib)) or (
            os.path.isfile(win_lua_dll) and os.path.isfile(win_luautf8_dll)
        )
    else:
        pob_ready = (
            os.path.isfile(luajit_bin)
            and os.access(luajit_bin, os.X_OK)
            and os.path.isfile(luautf8_lib)
        )

    db_path = _fast_gamedata_db_path()
    realm = _fast_game_realm()
    actual_commit = _read_pob2_manifest_commit_fast(pob2_root)
    expected_ref = (
        os.environ.get("POE2BRAIN_POB2_REF", _POB2_PINNED_COMMIT_FALLBACK).strip()
        or _POB2_PINNED_COMMIT_FALLBACK
    )
    matches_pinned: bool | None = None
    if actual_commit:
        act_low = actual_commit.lower()
        exp_low = expected_ref.lower()
        matches_pinned = act_low.startswith(exp_low) or exp_low.startswith(act_low)

    payload: dict[str, Any] = {
        "version": __version__,
        "attribution": ATTRIBUTION,
        "license": LICENSE_SPDX,
        "patch": _fast_patch(),
        "default_league": None if realm == "cn" else _fast_default_league(),
        "game_realm": realm,
        "cache_dir": _fast_cache_dir(),
        "bundled_data_dir": _fast_bundled_data_dir(),
        "gamedata_db_ready": os.path.isfile(db_path),
        "pob2_runtime_ready": pob_ready,
        "pob2_luajit_path": (
            luajit_bin
            if os.path.isfile(luajit_bin)
            else (win_lua_dll if os.path.isfile(win_lua_dll) else None)
        ),
        "pob2_src_dir": src_dir if os.path.isdir(src_dir) else None,
        "pob2_commit": actual_commit,
        "pob2_commit_matches_pinned": matches_pinned,
        "browser_impersonation": _fast_impersonation_enabled(),
        "update": update_dict,
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=False,
    ):
        return None
    return 0


def _fast_parse_int_stat(val: Any, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return int(round(float(val)))
    if isinstance(val, str):
        import re

        cleaned = re.sub(r"\^x[0-9A-Fa-f]{6}|\^\d", "", val)
        m = re.search(r"-?\d+", cleaned)
        if m:
            return int(m.group(0))
    return default


def _fast_parse_resist_overcap(stats_dict: Mapping[str, Any], elem: str) -> float | None:
    raw_val = stats_dict.get(f"{elem.lower()}_resist_overcap")
    if raw_val is None:
        raw_val = stats_dict.get(f"{elem}ResistOverCap")
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        return round(float(raw_val), 1)
    total_raw = stats_dict.get(f"{elem}ResistTotal")
    cap_raw = stats_dict.get(f"{elem}ResistMax")
    if (
        isinstance(total_raw, (int, float))
        and not isinstance(total_raw, bool)
        and isinstance(cap_raw, (int, float))
        and not isinstance(cap_raw, bool)
    ):
        return round(max(0.0, float(total_raw) - float(cap_raw)), 1)
    return None


def _fast_active_skill_names(
    skills_block: Mapping[str, Any] | None, calculated_group: int | None
) -> tuple[str | None, str | None, list[str]]:
    if not isinstance(skills_block, dict):
        return None, None, []
    main_skill: str | None = None
    source_skill: str | None = None
    source_group = skills_block.get("sourceSocketGroup")
    names: list[str] = []
    for grp in skills_block.get("socketGroups") or []:
        if not isinstance(grp, dict):
            continue
        act_name = grp.get("mainActiveSkillName")
        if isinstance(act_name, str) and act_name:
            group_names = [act_name]
        else:
            group_names = [
                gem["name"]
                for gem in grp.get("gems") or []
                if isinstance(gem, dict)
                and gem.get("enabled", True)
                and not gem.get("isSupport")
                and isinstance(gem.get("name"), str)
            ]
        if not group_names:
            continue
        if source_group is not None and grp.get("index") == source_group:
            source_skill = group_names[0]
        if grp.get("enabled", True):
            for name in group_names:
                if name not in names:
                    names.append(name)
            if grp.get("index") == calculated_group:
                main_skill = group_names[0]
    return main_skill, source_skill, names


def _fast_float(stats_dict: Mapping[str, Any], *keys: str, default: float = 0.0) -> float:
    for k in keys:
        if k in stats_dict and stats_dict[k] is not None:
            return float(stats_dict[k])
    return default


def _fast_opt_float(stats_dict: Mapping[str, Any], *keys: str) -> float | None:
    for k in keys:
        if k in stats_dict and stats_dict[k] is not None:
            return float(stats_dict[k])
    return None


def _fast_opt_int(stats_dict: Mapping[str, Any], *keys: str) -> int | None:
    for k in keys:
        if k in stats_dict and stats_dict[k] is not None:
            return int(stats_dict[k])
    return None


def _summary_to_build_stats_dict(summary: Mapping[str, Any], slot: str) -> dict[str, Any]:
    """Pure-stdlib exact parity port of `pob.stats._to_build_stats(...).model_dump(mode='json')`."""
    from poe2brain.pob.slim import _has_passive_name, compute_empty_slots_summary

    stats_dict: Mapping[str, Any] = summary.get("stats") or {}
    character: Mapping[str, Any] | None = summary.get("character")
    skills: Mapping[str, Any] | None = summary.get("skills")
    tree: Mapping[str, Any] | None = summary.get("tree")
    config: Mapping[str, Any] | None = summary.get("config")
    items: Sequence[Any] | Mapping[str, Any] | None = summary.get("items")

    calc_skill_group = _fast_opt_int(stats_dict, "calculated_skill_group", "CalculatedSkillGroup")
    main_skill, source_skill, active_skills = _fast_active_skill_names(skills, calc_skill_group)
    alloc_count = 0
    if isinstance(tree, dict) and isinstance(tree.get("allocatedCount"), int):
        alloc_count = int(tree["allocatedCount"])
    elif isinstance(character, dict) and isinstance(character.get("passivePointsUsed"), int):
        alloc_count = int(character["passivePointsUsed"])

    keystones: list[str] = []
    notables: list[str] = []
    ascendancy_notables: list[str] = []
    if isinstance(tree, dict):
        notables = list(dict.fromkeys(n["name"] for n in tree.get("notables", []) if n.get("name")))
        ascendancy_notables = list(
            dict.fromkeys(
                n["name"]
                for n in tree.get("ascendancyNodes", [])
                if n.get("name") and (n.get("type") == "Notable" or n.get("isMultipleChoiceOption"))
            )
        )
        for ks in tree.get("keystones") or []:
            if isinstance(ks, dict) and ks.get("name"):
                ks_name = str(ks["name"])
                if ks_name not in keystones:
                    keystones.append(ks_name)
    if stats_dict.get("ChaosInoculation") is True and "Chaos Inoculation" not in keystones:
        keystones.append("Chaos Inoculation")

    deflect_val = float(
        stats_dict.get(
            "deflect_chance",
            stats_dict.get(
                "deflection_chance",
                stats_dict.get("DeflectChance", stats_dict.get("Deflection", 0.0)),
            ),
        )
        or 0.0
    )
    eff_block = float(
        stats_dict.get(
            "effective_block_chance",
            stats_dict.get("EffectiveBlockChance", stats_dict.get("BlockChance", 0.0)),
        )
        or 0.0
    )
    block_max = float(
        stats_dict.get("block_chance_max", stats_dict.get("BlockChanceMax", 50.0)) or 50.0
    )

    full_dps = float(stats_dict.get("FullDPS", stats_dict.get("full_dps", 0.0)) or 0.0)
    total_dps = float(stats_dict.get("TotalDPS", stats_dict.get("total_dps", 0.0)) or 0.0)
    comb_dps = float(stats_dict.get("CombinedDPS", stats_dict.get("combined_dps", 0.0)) or 0.0)
    eff_dps = float(
        stats_dict.get("EffectiveDPS", stats_dict.get("effective_dps", 0.0))
        or (full_dps if full_dps > 0 else (comb_dps if comb_dps > 0 else total_dps))
    )

    life_val = float(stats_dict.get("Life", stats_dict.get("life", 0.0)) or 0.0)
    life_unres = float(
        stats_dict.get("LifeUnreserved", stats_dict.get("life_unreserved", life_val)) or life_val
    )
    es_val = float(stats_dict.get("EnergyShield", stats_dict.get("energy_shield", 0.0)) or 0.0)
    mana_val = float(stats_dict.get("Mana", stats_dict.get("mana", 0.0)) or 0.0)
    mana_unres = float(
        stats_dict.get("ManaUnreserved", stats_dict.get("mana_unreserved", mana_val)) or mana_val
    )
    mana_regen = float(
        stats_dict.get("ManaRegenRecovery", stats_dict.get("mana_regen", 0.0)) or 0.0
    )
    mana_cost = float(stats_dict.get("ManaCost", stats_dict.get("mana_cost", 0.0)) or 0.0)
    mana_ps_cost = float(
        stats_dict.get("ManaPerSecondCost", stats_dict.get("mana_per_second_cost", 0.0)) or 0.0
    )
    es_protects_mana = bool(stats_dict.get("EnergyShieldProtectsMana"))
    payable_pool = mana_unres + (es_val if es_protects_mana else 0.0)
    mana_warn = bool(stats_dict.get("ManaCostWarning"))
    mana_payable = (mana_cost <= 0.0) or ((payable_pool >= mana_cost) and not mana_warn)
    is_totem_cast = (
        float(stats_dict.get("ActiveTotemLimit") or 0.0) > 0.0
        and float(stats_dict.get("TotemPlacementTime") or 0.0) > 0.0
    )
    mana_sustainable = mana_payable and (
        is_totem_cast or mana_ps_cost <= 0.0 or mana_regen >= mana_ps_cost
    )

    str_tot = _fast_parse_int_stat(stats_dict.get("Str", stats_dict.get("str_total", 0)))
    dex_tot = _fast_parse_int_stat(stats_dict.get("Dex", stats_dict.get("dex_total", 0)))
    int_tot = _fast_parse_int_stat(stats_dict.get("Int", stats_dict.get("int_total", 0)))
    req_str = _fast_parse_int_stat(
        stats_dict.get("ReqStr", stats_dict.get("ReqStrString", stats_dict.get("req_str", 0)))
    )
    req_dex = _fast_parse_int_stat(
        stats_dict.get("ReqDex", stats_dict.get("ReqDexString", stats_dict.get("req_dex", 0)))
    )
    req_int = _fast_parse_int_stat(
        stats_dict.get("ReqInt", stats_dict.get("ReqIntString", stats_dict.get("req_int", 0)))
    )
    attrs_met = (str_tot >= req_str) and (dex_tot >= req_dex) and (int_tot >= req_int)

    chaos_immune = (stats_dict.get("ChaosInoculation") is True) or (
        "Chaos Inoculation" in keystones
    )
    ms_mod = float(
        stats_dict.get(
            "movement_speed_mod",
            stats_dict.get(
                "EffectiveMovementSpeedMod",
                stats_dict.get("MovementSpeedMod", 1.0),
            ),
        )
        or 1.0
    )
    ms_skill = float(
        stats_dict.get(
            "movement_speed_while_using_skill",
            stats_dict.get("MovementSpeedWhileUsingSkill", 0.0),
        )
        or 0.0
    )
    atk_cast_spd = float(stats_dict.get("attack_cast_speed", stats_dict.get("Speed", 0.0)) or 0.0)
    crit_ch = float(stats_dict.get("crit_chance", stats_dict.get("CritChance", 0.0)) or 0.0)
    crit_mult = float(
        stats_dict.get("crit_multiplier", stats_dict.get("CritMultiplier", 0.0)) or 0.0
    )
    raw_iir_mod = stats_dict.get("EffectiveLootRarityMod")
    if "item_rarity_pct" in stats_dict and stats_dict["item_rarity_pct"] is not None:
        iir_pct = float(stats_dict["item_rarity_pct"])
    elif raw_iir_mod is not None and float(raw_iir_mod) != 0.0:
        iir_pct = (float(raw_iir_mod) - 1.0) * 100.0
    else:
        iir_pct = 0.0

    unresolved_eq = [str(x) for x in ((skills or {}).get("unresolvedEquipment") or [])]
    unplaced_chakra = [str(x) for x in ((skills or {}).get("unplacedChakraRunes") or [])]
    filled_chakra = int((skills or {}).get("filledChakraSlots") or 0)
    empty_chakra = int((skills or {}).get("emptyChakraSlots") or 0)
    ambiguous_grants = [str(x) for x in ((skills or {}).get("ambiguousGrantedSkills") or [])]
    import_warnings: list[str] = []
    if unresolved_eq:
        import_warnings.append(
            f"Planner slots without full PoB item text ({', '.join(unresolved_eq)}) were left "
            "empty; passives, skills, and valid equipment are loaded."
        )
    if unplaced_chakra:
        import_warnings.append(
            f"Chakra runes without slot coordinates ({', '.join(unplaced_chakra)}) have "
            "slot-dependent effects or exceed open Chakra slots and were omitted from stats."
        )
    elif empty_chakra > 0 and filled_chakra == 0 and "Runic Meridians" in ascendancy_notables:
        import_warnings.append(
            f"Runic Meridians unlocks {empty_chakra} body-tattoo Rune sockets, all currently "
            "empty (external/WeGame share APIs often omit tattooed body runes, causing lower "
            "ES/Evasion/Recharge/Move Speed than in-game)."
        )
    if ambiguous_grants:
        import_warnings.append(
            f"Skill(s) {', '.join(ambiguous_grants)} appear on equipped item/passive grants and "
            "as standalone socket groups — both remain enabled (check for duplicate Spirit "
            "reservation if you only use the item-granted version)."
        )

    source_skill_group = (
        int(skills["sourceSocketGroup"])
        if isinstance(skills, dict) and skills.get("sourceSocketGroup") is not None
        else None
    )
    skill_group_confirmed = bool(skills and skills.get("skillGroupConfirmed"))
    resolved_main_skill = stats_dict.get("CalculatedSkillName") or main_skill
    if (
        not skill_group_confirmed
        and source_skill_group is not None
        and calc_skill_group is not None
        and source_skill_group != calc_skill_group
    ):
        import_warnings.append(
            f"skill_group_mismatch: Saved build selected skill group #{source_skill_group} "
            f"({source_skill}), while PoB2 calculated group #{calc_skill_group} "
            f"({resolved_main_skill}). Confirm the intended skill with skill_group=<N>."
        )

    if isinstance(config, dict):
        cfg_input = config.get("input") if isinstance(config.get("input"), dict) else config
        enemy_boss = cfg_input.get("enemyIsBoss")
        custom_mods = str(config.get("customMods") or cfg_input.get("customMods") or "").strip()
        dewater_reasons: list[str] = []
        if enemy_boss not in ("Pinnacle", "Uber"):
            boss_lbl = str(enemy_boss) if enemy_boss else "None"
            dewater_reasons.append(f"enemyIsBoss={boss_lbl!r}")
        if custom_mods:
            dewater_reasons.append("non-empty customMods")
        if dewater_reasons:
            import_warnings.append(
                f"dewater_recommended: Build config has {', '.join(dewater_reasons)} — "
                "run poe2_pob_audit / audit_build for sustainable Pinnacle Boss numbers."
            )

    resolved_items: Sequence[Any] | Mapping[str, Any] | None = items
    if resolved_items is None:
        if "equipped_items" in stats_dict:
            resolved_items = stats_dict["equipped_items"]
        elif "items" in stats_dict:
            resolved_items = stats_dict["items"]

    asc_name = (
        character.get("ascendancyName") or character.get("ascendancy_name")
        if isinstance(character, dict)
        else stats_dict.get("ascendancy_name")
    )
    empty_slots_summary: str | None = None
    if resolved_items is not None:
        passive_pool: list[Any] = [*keystones, *notables, *ascendancy_notables]
        for pkey in ("keystones", "notables", "ascendancy_notables"):
            extra = stats_dict.get(pkey)
            if isinstance(extra, (list, tuple)):
                passive_pool.extend(extra)
        has_giants_blood = _has_passive_name(passive_pool, "giants blood")
        is_ritualist = (
            str(asc_name or "").strip().lower() == "ritualist"
            or _has_passive_name(passive_pool, "unfurled finger")
        )
        empty_slots_summary = compute_empty_slots_summary(
            resolved_items,
            has_giants_blood=has_giants_blood,
            is_ritualist=is_ritualist,
        ).summary
    elif isinstance(stats_dict.get("empty_slots_summary"), str):
        empty_slots_summary = stats_dict["empty_slots_summary"]

    eff_dps_src = stats_dict.get("effective_dps_source", stats_dict.get("EffectiveDPSSource"))
    if eff_dps_src not in ("full_dps", "player", "minion", "none", None):
        eff_dps_src = None

    skill_groups_json = {
        str(int(group["index"])): str(group["mainActiveSkillName"])
        for group in (skills or {}).get("socketGroups", [])
        if isinstance(group, dict)
        and group.get("enabled", True)
        and group.get("mainActiveSkillName")
        and group.get("index") is not None
    }

    return {
        "class_name": character.get("className") if isinstance(character, dict) else None,
        "ascendancy_name": (
            character.get("ascendancyName") if isinstance(character, dict) else None
        ),
        "level": int(character.get("level", 1)) if isinstance(character, dict) else 1,
        "main_skill": resolved_main_skill,
        "source_skill_group": source_skill_group,
        "source_main_skill": source_skill,
        "skill_group_confirmed": skill_group_confirmed,
        "skill_groups": skill_groups_json,
        "calculated_skill_group": calc_skill_group,
        "weapon_set": _fast_opt_int(stats_dict, "weapon_set", "CalculatedWeaponSet"),
        "item_tab_weapon_set": (
            int(skills["itemTabWeaponSet"])
            if isinstance(skills, dict) and skills.get("itemTabWeaponSet") is not None
            else None
        ),
        "stats_source": "pob2_calculation",
        "full_dps": full_dps,
        "total_dps": total_dps,
        "combined_dps": comb_dps,
        "effective_dps": eff_dps,
        "effective_dps_source": eff_dps_src,
        "player_skill_dps": _fast_opt_float(stats_dict, "player_skill_dps", "PlayerSkillDPS"),
        "minion_skill_dps": _fast_opt_float(stats_dict, "minion_skill_dps", "MinionSkillDPS"),
        "total_ehp": _fast_float(stats_dict, "total_ehp", "TotalEHP"),
        "life": life_val,
        "life_unreserved": life_unres,
        "life_regen": _fast_float(stats_dict, "life_regen", "LifeRegenRecovery"),
        "energy_shield": es_val,
        "es_recharge": _fast_float(stats_dict, "es_recharge", "EnergyShieldRecharge"),
        "mana": mana_val,
        "mana_unreserved": mana_unres,
        "mana_regen": mana_regen,
        "mana_cost": mana_cost,
        "mana_per_second_cost": mana_ps_cost,
        "mana_net_sustain": round(mana_regen - mana_ps_cost, 2),
        "mana_payable": mana_payable,
        "mana_sustainable": mana_sustainable,
        "spirit_calculated": bool(
            stats_dict.get("spirit_calculated", stats_dict.get("SpiritCalculated", False))
        ),
        "spirit_total": int(round(float(stats_dict.get("Spirit", 0) or 0))),
        "spirit_reserved": int(round(float(stats_dict.get("SpiritReserved", 0) or 0))),
        "spirit_unreserved": int(round(float(stats_dict.get("SpiritUnreserved", 0) or 0))),
        "fire_resist": _fast_float(stats_dict, "fire_resist", "FireResist"),
        "cold_resist": _fast_float(stats_dict, "cold_resist", "ColdResist"),
        "lightning_resist": _fast_float(stats_dict, "lightning_resist", "LightningResist"),
        "fire_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Fire"),
        "cold_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Cold"),
        "lightning_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Lightning"),
        "missing_fire_resist": _fast_float(
            stats_dict, "missing_fire_resist", "MissingFireResist"
        ),
        "missing_cold_resist": _fast_float(
            stats_dict, "missing_cold_resist", "MissingColdResist"
        ),
        "missing_lightning_resist": _fast_float(
            stats_dict, "missing_lightning_resist", "MissingLightningResist"
        ),
        "chaos_resist": _fast_float(stats_dict, "chaos_resist", "ChaosResist"),
        "chaos_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Chaos"),
        "chaos_immune": chaos_immune,
        "phys_max_hit": _fast_float(stats_dict, "phys_max_hit", "PhysicalMaximumHitTaken"),
        "fire_max_hit": _fast_float(stats_dict, "fire_max_hit", "FireMaximumHitTaken"),
        "cold_max_hit": _fast_float(stats_dict, "cold_max_hit", "ColdMaximumHitTaken"),
        "lightning_max_hit": _fast_float(
            stats_dict, "lightning_max_hit", "LightningMaximumHitTaken"
        ),
        "chaos_max_hit": _fast_float(stats_dict, "chaos_max_hit", "ChaosMaximumHitTaken"),
        "block_chance": eff_block,
        "effective_block_chance": eff_block,
        "block_chance_max": block_max,
        "spell_block_chance": _fast_float(
            stats_dict,
            "spell_block_chance",
            "EffectiveSpellBlockChance",
            "SpellBlockChance",
        ),
        "deflection_chance": deflect_val,
        "deflect_chance": deflect_val,
        "evade_chance": _fast_float(stats_dict, "evade_chance", "EvadeChance"),
        "evasion": _fast_float(stats_dict, "evasion", "Evasion"),
        "armour": _fast_float(stats_dict, "armour", "Armour"),
        "physical_damage_reduction": _fast_float(
            stats_dict, "physical_damage_reduction", "PhysicalDamageReduction"
        ),
        "str_total": str_tot,
        "dex_total": dex_tot,
        "int_total": int_tot,
        "req_str": req_str,
        "req_dex": req_dex,
        "req_int": req_int,
        "attributes_met": attrs_met,
        "movement_speed_mod": round(ms_mod, 4),
        "movement_speed_while_using_skill": round(ms_skill, 4),
        "item_rarity_pct": round(iir_pct, 1),
        "attack_cast_speed": round(atk_cast_spd, 4),
        "crit_chance": round(crit_ch, 2),
        "crit_multiplier": round(crit_mult, 4),
        "allocated_nodes": alloc_count,
        "active_skills": active_skills,
        "keystones": keystones,
        "notables": notables,
        "ascendancy_notables": ascendancy_notables,
        "unresolved_equipment_slots": unresolved_eq,
        "import_warnings": import_warnings,
        "empty_slots_summary": empty_slots_summary,
        "slot": slot,
    }


def _fast_pob_stats(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """Sub-55ms AF_UNIX socket fast-path for `poe2 pob stats` hitting the warm daemon LRU."""
    if _fast_preferred_lang() != "en":
        return None

    slot = "main"
    json_output = False
    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--slot":
            if i + 1 >= n:
                return None
            slot = rest[i + 1]
            i += 2
        elif tok.startswith("--slot="):
            slot = tok.split("=", 1)[1]
            i += 1
        else:
            return None

    if not _fast_is_valid_slot_name(slot):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=f"Invalid PoB2 slot name {slot!r}.",
            hint="Use alphanumeric, dot, underscore, hyphen, or Unicode slot names.",
            json_output=json_output,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
        )

    snap_path = os.path.join(_fast_slots_dir(), f"{slot}.xml")
    if not os.path.isfile(snap_path):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=(
                f"No PoB2 build loaded in slot {slot!r}. Load one first via "
                f"poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
            ),
            hint="Verify input parameters against 'poe2 wiki' or SKILL.md.",
            json_output=json_output,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
        )

    if (
        not json_output
        and sys.stdin.isatty()
        and sys.stderr.isatty()
        and _fast_game_realm() is None
    ):
        return None

    if os.name == "nt":
        return None
    sock_path = _fast_default_daemon_socket_path_str()
    if not os.path.exists(sock_path):
        return None

    import hashlib
    import json
    import socket

    if not hasattr(socket, "AF_UNIX"):
        return None

    try:
        with open(snap_path, encoding="utf-8") as fh:
            xml_text = fh.read()
    except OSError:
        return None
    tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()

    def _rpc(
        conn: socket.socket,
        rfile: Any,
        req_id: int,
        method: str,
        params: dict[str, Any],
    ) -> dict[str, Any] | None:
        wire = (
            json.dumps(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        conn.sendall(wire)
        line = rfile.readline()
        if not line:
            return None
        resp = json.loads(line)
        if not isinstance(resp, dict) or "error" in resp:
            return None
        res = resp.get("result")
        return res if isinstance(res, dict) else None

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(15.0)
            conn.connect(sock_path)
            rfile = conn.makefile("r", encoding="utf-8", errors="replace")
            try:
                state = _rpc(conn, rfile, 1, "slot_sync_tag", {"slot": slot})
                if state is None:
                    return None
                if not (state.get("exists") and state.get("syncTag") == tag):
                    loaded = _rpc(
                        conn,
                        rfile,
                        2,
                        "load_build_xml",
                        {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag},
                    )
                    if loaded is None:
                        return None
                summary = _rpc(
                    conn,
                    rfile,
                    3,
                    "get_build_summary",
                    {"slot": slot, "includeItemRaw": False},
                )
                if summary is None:
                    return None
            finally:
                try:
                    rfile.close()
                except OSError:
                    pass
    except (OSError, ValueError):
        return None

    from poe2brain.pob.slim import format_build_stats_compact, project_pob_stats

    out = _summary_to_build_stats_dict(summary, slot)
    if json_output:
        projected = project_pob_stats(out, full=full)
        if not _emit_fast_json_raw(
            projected,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
            include_runtime_notices=True,
        ):
            return None
        return 0

    sys.stdout.write(format_build_stats_compact(out) + "\n")
    sys.stdout.flush()
    return 0


def _fast_pob_slots(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    if rest != ["--json"] or _fast_preferred_lang() != "en":
        return None
    slots_dir = _fast_slots_dir()
    saved: list[str] = []
    if os.path.isdir(slots_dir):
        try:
            saved = sorted(n[:-4] for n in os.listdir(slots_dir) if n.endswith(".xml"))
        except OSError:
            saved = []
    payload = {"persisted_slots": saved, "slots_dir": slots_dir}
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0


def _fast_pob_daemon_status(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    if rest not in (["--json"], ["status", "--json"]) or _fast_preferred_lang() != "en":
        return None
    import socket

    sock = _fast_default_daemon_socket_path_str()
    base, _ext = os.path.splitext(sock)
    pid_path = base + ".pid"
    pid: int | None = None
    if os.path.isfile(pid_path):
        try:
            with open(pid_path, encoding="utf-8") as fh:
                pid = int(fh.read().strip())
        except (OSError, ValueError):
            pid = None
    running = False
    if os.path.exists(sock):
        use_tcp = os.name == "nt" or not hasattr(socket, "AF_UNIX")
        try:
            if use_tcp:
                import json

                with open(sock, encoding="utf-8") as fh:
                    meta = json.load(fh)
                with socket.create_connection(
                    (str(meta.get("host") or "127.0.0.1"), int(meta["port"])), timeout=0.25
                ):
                    running = True
            else:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(0.25)
                    s.connect(sock)
                    running = True
        except (OSError, ValueError, KeyError, TypeError):
            running = False
    payload = {
        "running": running,
        "socket_path": sock,
        "pid": pid,
        "pid_alive": _fast_pid_alive(pid),
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0


def _fast_try_decode_share_code(raw: str) -> tuple[str | None, str | None]:
    import base64
    import zlib

    compact = "".join(raw.split())
    if not compact:
        return None, "POE2_MALFORMED_CODE"
    pad = "=" * ((4 - len(compact) % 4) % 4)
    try:
        compressed = base64.urlsafe_b64decode(compact + pad)
    except Exception:
        return None, "POE2_MALFORMED_CODE"
    try:
        xml_bytes = zlib.decompress(compressed)
    except zlib.error:
        try:
            xml_bytes = zlib.decompress(compressed, 16 + zlib.MAX_WBITS)
        except zlib.error:
            return None, "POE2_MALFORMED_CODE"
    xml_text = xml_bytes.decode("utf-8", errors="replace").strip()
    if not xml_text or "<" not in xml_text:
        return None, "POE2_MALFORMED_CODE"
    return xml_text, None


def _fast_pob_load_guard(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """S10 fast-reject provably invalid PoE1 XML, malformed share codes, and bad slot names."""
    if _fast_preferred_lang() != "en":
        return None

    source: str | None = None
    slot = "main"
    json_output = False
    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--slot":
            if i + 1 >= n:
                return None
            slot = rest[i + 1]
            i += 2
        elif tok.startswith("--slot="):
            slot = tok.split("=", 1)[1]
            i += 1
        elif tok in ("--level", "--skill-group"):
            if i + 1 >= n:
                return None
            i += 2
        elif tok.startswith(("--level=", "--skill-group=")):
            i += 1
        elif tok.startswith("-"):
            return None
        elif source is None:
            source = tok
            i += 1
        else:
            return None

    err_kw: dict[str, Any] = {
        "json_output": json_output,
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }

    if not _fast_is_valid_slot_name(slot):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=f"Invalid PoB2 slot name {slot!r}.",
            hint="Use alphanumeric, dot, underscore, hyphen, or Unicode slot names.",
            **err_kw,
        )

    if source is None:
        return None

    raw = source.strip()
    if not raw:
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_INPUT",
            error_type="ValueError",
            message="Build source cannot be empty",
            hint=(
                "Pass a PoB2 eN... share code, pobb.in URL, <PathOfBuilding2> XML file, "
                "or GGG .build JSON."
            ),
            **err_kw,
        )

    low = raw.lower()
    if low.startswith(("http://", "https://")) or raw == "-":
        return None

    text_to_check = raw
    if "\n" not in raw and len(raw) < 512:
        cand = os.path.expanduser(raw)
        if os.path.isfile(cand):
            try:
                with open(cand, encoding="utf-8", errors="replace") as fh:
                    text_to_check = fh.read().strip()
            except OSError:
                return None
            if not text_to_check:
                return _emit_fast_error_raw(
                    error_code="POE2_MALFORMED_CODE",
                    error_type="ValueError",
                    message=f"Build file {cand} is empty.",
                    hint="Provide a valid PoB2 share code or <PathOfBuilding2> XML export.",
                    **err_kw,
                )

    if text_to_check.startswith("{"):
        return None

    head = text_to_check[:500]
    if text_to_check.startswith("<") or "<PathOfBuilding" in head:
        if "<PathOfBuilding2" not in head and "<PathOfBuilding" in head:
            return _emit_fast_error_raw(
                error_code="POE2_CROSS_GAME_XML",
                error_type="ValueError",
                message=(
                    "Unsupported root XML tag <PathOfBuilding>; expected <PathOfBuilding2> "
                    "(Path of Exile 1 builds are not compatible with Path of Exile 2)."
                ),
                hint=(
                    "Export the build from Path of Building Community (PoE2) "
                    "with a <PathOfBuilding2> root."
                ),
                **err_kw,
            )
        return None

    xml_text, err_code = _fast_try_decode_share_code(text_to_check)
    if err_code is not None or xml_text is None:
        return _emit_fast_error_raw(
            error_code="POE2_MALFORMED_CODE",
            error_type="ValueError",
            message="Invalid PoB2 share code (base64url/zlib decode failed).",
            hint=(
                "Pass a valid PoB2 eN... share code, pobb.in URL, <PathOfBuilding2> XML file, "
                "or GGG .build JSON."
            ),
            **err_kw,
        )

    xml_head = xml_text[:500]
    if "<PathOfBuilding2" not in xml_head and "<PathOfBuilding" in xml_head:
        return _emit_fast_error_raw(
            error_code="POE2_CROSS_GAME_XML",
            error_type="ValueError",
            message=(
                "Decoded share code contains PoE1 <PathOfBuilding> XML; expected <PathOfBuilding2> "
                "(Path of Exile 1 builds are not compatible with Path of Exile 2)."
            ),
            hint="Export the build from Path of Building Community (PoE2) instead of PoE1 PoB.",
            **err_kw,
        )
    if "<PathOfBuilding2" not in xml_head:
        return _emit_fast_error_raw(
            error_code="POE2_MALFORMED_CODE",
            error_type="ValueError",
            message="Decoded share code does not contain a <PathOfBuilding2> root element.",
            hint="Export a valid PoB2 share code from Path of Building Community (PoE2).",
            **err_kw,
        )
    return None


def _fast_extract_query_tokens(query: str) -> list[str]:
    import re

    normalized = query.replace("\u2019", "'").replace("\u2018", "'")
    depossessed = re.sub(r"['\u2019]s\b", "", normalized, flags=re.IGNORECASE)
    raw_tokens = re.findall(r"[A-Za-z0-9]+", depossessed)
    expanded: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in _TOPIC_ABBREVIATIONS and len(raw_tokens) <= 3:
            expanded.extend(re.findall(r"[A-Za-z0-9]+", _TOPIC_ABBREVIATIONS[low]))
        else:
            expanded.append(tok)
    return expanded


def _fast_sanitize_fts5_query(query: str, *, operator: str = "AND") -> str:
    op = "OR" if operator.upper() == "OR" else "AND"
    tokens = _fast_extract_query_tokens(query)
    if not tokens:
        return ""
    filtered = [t for t in tokens if t.lower() not in _FTS_STOPWORDS]
    active_tokens = filtered if filtered else tokens
    clauses: list[str] = []
    seen: set[str] = set()
    for tok in active_tokens:
        low = tok.lower()
        if low in seen:
            continue
        seen.add(low)
        alt = _SPELLING_SYNONYMS.get(low)
        if alt and alt != low:
            seen.add(alt)
            clauses.append(f'("{low}" OR "{alt}")')
        else:
            clauses.append(f'"{low}"')
    return f" {op} ".join(clauses)


def _fast_truncate_text(text: str, max_chars: int = 360) -> str:
    compact = " ".join(text.split())
    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 1].rstrip() + "…"


def _fast_wiki_mechanic(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """Direct stdlib SQLite fast-path for `poe2 wiki mechanic <topic> [--limit N] --json`."""
    if _fast_preferred_lang() != "en":
        return None

    topic: str | None = None
    limit = 4
    json_output = False
    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok in ("--limit", "-n"):
            if i + 1 >= n:
                return None
            try:
                limit = int(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--limit="):
            try:
                limit = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok == "--verify" or tok.startswith("-"):
            return None
        elif topic is None:
            topic = tok
            i += 1
        else:
            return None

    if not json_output or not topic or not topic.strip():
        return None
    q_raw = topic.strip()
    if _fast_has_cjk(q_raw):
        return None

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return None

    import json
    import sqlite3

    compact_mode = compact
    low_raw = q_raw.lower()
    expanded_topic = _TOPIC_ABBREVIATIONS.get(low_raw, q_raw)
    and_expr = _fast_sanitize_fts5_query(expanded_topic, operator="AND")
    or_expr = _fast_sanitize_fts5_query(expanded_topic, operator="OR")

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return None

    try:
        all_facts = conn.execute("SELECT * FROM mechanics_facts").fetchall()
        tokens = [
            t.lower()
            for t in _fast_extract_query_tokens(expanded_topic)
            if t.lower() not in _FTS_STOPWORDS
        ]
        if not tokens:
            tokens = [t.lower() for t in _fast_extract_query_tokens(expanded_topic)]

        expanded_tokens: list[set[str]] = []
        for tok in tokens:
            alts = {tok}
            if tok in _SPELLING_SYNONYMS:
                alts.add(_SPELLING_SYNONYMS[tok])
            if len(tok) >= 5:
                alts.add(tok[:5])
            expanded_tokens.append(alts)

        fact_scores: dict[str, float] = {}
        for row in all_facts:
            slug = str(row["slug"])
            title = str(row["title"]).lower()
            tags = [str(x).lower() for x in json.loads(row["tags_json"])]
            header_hay = f"{slug} {title} {' '.join(tags)}".lower()
            body_hay = f"{row['poe2_live_rule']} {row['poe1_or_stale_trap']}".lower()
            hay = f"{header_hay} {body_hay}"
            pts = 0.0
            if slug == low_raw.replace(" ", "_"):
                pts += 70.0
            if low_raw in title or any(low_raw == tg for tg in tags):
                pts += 55.0
            header_groups = sum(1 for grp in expanded_tokens if any(a in header_hay for a in grp))
            matched_groups = sum(1 for grp in expanded_tokens if any(a in hay for a in grp))
            if expanded_tokens and header_groups == len(expanded_tokens):
                pts += 32.0 + header_groups * 6.0
            elif header_groups > 0:
                pts += header_groups * 14.0
            if expanded_tokens and matched_groups == len(expanded_tokens):
                pts += 12.0 + matched_groups * 2.0
            elif matched_groups > 0:
                pts += matched_groups * 3.0
            if pts > 0:
                fact_scores[slug] = pts

        for expr, weight in ((and_expr, 18.0), (or_expr, 6.0)):
            if not expr:
                continue
            fts_rows = conn.execute(
                """
                SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.5, 1.5) AS rscore
                FROM knowledge_fts
                WHERE knowledge_fts MATCH ? AND doc_type = 'mechanic_fact'
                ORDER BY rscore ASC
                LIMIT ?
                """,
                (expr, max(limit * 2, 10)),
            ).fetchall()
            for r in fts_rows:
                slug = str(r["doc_id"])
                add_pts = max(1.0, -float(r["rscore"])) + weight
                fact_scores[slug] = fact_scores.get(slug, 0.0) + add_pts

        sorted_fact_slugs = sorted(fact_scores.keys(), key=lambda s: -fact_scores[s])
        if len(sorted_fact_slugs) > 1:
            top_score = fact_scores[sorted_fact_slugs[0]]
            if top_score >= 65.0:
                cutoff = top_score * 0.50
                pruned = [s for s in sorted_fact_slugs if fact_scores[s] >= cutoff]
                sorted_fact_slugs = pruned or sorted_fact_slugs[:1]
        ranked_slugs = sorted_fact_slugs[:limit]
        fact_by_slug = {str(r["slug"]): r for r in all_facts}

        facts: list[dict[str, Any]] = []
        trap_warnings: list[str] = []
        for slug in ranked_slugs:
            r = fact_by_slug[slug]
            poe1_trap = str(r["poe1_or_stale_trap"])
            facts.append(
                {
                    "slug": slug,
                    "title": str(r["title"]),
                    "category": str(r["category"]),
                    "poe1_trap": poe1_trap,
                    "poe2_live_rule": str(r["poe2_live_rule"]),
                    "formula_expr": r["formula_expr"],
                    "source_ref": str(r["source_ref"]),
                    "patch_verified": str(r["patch_verified"]),
                }
            )
            if not compact_mode:
                trap_warnings.append(f"[{slug}] AVOID TRAP: {poe1_trap}")

        keywords: list[dict[str, Any]] = []
        if not compact_mode:
            kw_scores: dict[str, tuple[float, sqlite3.Row]] = {}
            exact_kw = conn.execute(
                "SELECT * FROM keywords WHERE lower(term) = ? OR lower(id) = ? LIMIT 4",
                (expanded_topic.lower(), expanded_topic.lower()),
            ).fetchall()
            for r in exact_kw:
                kw_scores[str(r["id"])] = (50.0, r)
            for expr, bonus in ((and_expr, 15.0), (or_expr, 4.0)):
                if not expr or len(kw_scores) >= limit:
                    continue
                kw_fts = conn.execute(
                    """
                    SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.0, 1.0) AS rscore
                    FROM knowledge_fts
                    WHERE knowledge_fts MATCH ? AND doc_type = 'keyword'
                    ORDER BY rscore ASC
                    LIMIT ?
                    """,
                    (expr, limit),
                ).fetchall()
                for hit in kw_fts:
                    kid = str(hit["doc_id"])
                    if kid in kw_scores:
                        continue
                    krow = conn.execute("SELECT * FROM keywords WHERE id = ?", (kid,)).fetchone()
                    if krow is not None:
                        kw_scores[kid] = (max(0.5, -float(hit["rscore"])) + bonus, krow)
            sorted_kws = sorted(kw_scores.values(), key=lambda x: -x[0])
            if len(sorted_kws) > 1 and sorted_kws[0][0] >= 25.0:
                kw_cutoff = sorted_kws[0][0] * 0.35
                sorted_kws = [item for item in sorted_kws if item[0] >= kw_cutoff] or sorted_kws[:1]
            sorted_kws = sorted_kws[: min(limit, 4)]
            keywords = [
                {
                    "id": str(kr["id"]),
                    "term": str(kr["term"]),
                    "category": str(kr["category"]),
                    "definition": _fast_truncate_text(str(kr["definition_clean"]), 360),
                }
                for _sc, kr in sorted_kws
            ]
    except (sqlite3.Error, ValueError):
        return None
    finally:
        conn.close()

    payload: dict[str, Any] = {
        "topic": q_raw,
        "patch": _fast_patch(),
        "facts": facts,
        "keywords": keywords,
        "trap_warnings": trap_warnings,
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0


def _fast_wiki_companion(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """Direct stdlib SQLite fast-path for `poe2 wiki companion ... --json`."""
    if _fast_preferred_lang() != "en":
        return None

    query: str | None = None
    tameable = False
    category: str | None = None
    max_spirit: int | None = None
    max_spirit_pct: float | None = None
    limit = 15
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--tameable":
            tameable = True
            i += 1
        elif tok in ("--category", "-c"):
            if i + 1 >= n:
                return None
            category = rest[i + 1]
            i += 2
        elif tok.startswith("--category="):
            category = tok.split("=", 1)[1]
            i += 1
        elif tok == "--max-spirit":
            if i + 1 >= n:
                return None
            try:
                max_spirit = int(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--max-spirit="):
            try:
                max_spirit = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok == "--max-spirit-pct":
            if i + 1 >= n:
                return None
            try:
                max_spirit_pct = float(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--max-spirit-pct="):
            try:
                max_spirit_pct = float(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok in ("--limit", "-n"):
            if i + 1 >= n:
                return None
            try:
                limit = int(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--limit="):
            try:
                limit = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok.startswith("-"):
            return None
        elif query is None:
            query = tok
            i += 1
        else:
            return None

    if not json_output:
        return None
    clean_q = query.strip() if (query and query.strip()) else None
    if clean_q and _fast_has_cjk(clean_q):
        return None
    clean_cat = category.strip() if (category and category.strip()) else None

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return None

    import json
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return None

    def _row_to_comp(row: sqlite3.Row) -> dict[str, Any]:
        cat = str(row["monster_category"] or "")
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "monster_category": cat,
            "is_tameable_beast": cat.lower() == "beast",
            "spectre_spirit": (
                int(row["spectre_spirit"]) if row["spectre_spirit"] is not None else None
            ),
            "companion_spirit_pct": (
                float(row["companion_spirit_pct"])
                if row["companion_spirit_pct"] is not None
                else None
            ),
            "life_mult": float(row["life_mult"] or 1.0),
            "damage_mult": float(row["damage_mult"] or 1.0),
            "attack_time": float(row["attack_time"] or 1.5),
            "move_speed": int(row["move_speed"] or 0),
            "resists": json.loads(row["resists_json"]) if row["resists_json"] else {},
            "spawn_locations": (
                json.loads(row["spawn_locations_json"]) if row["spawn_locations_json"] else []
            ),
            "monster_tags": (
                json.loads(row["monster_tags_json"]) if row["monster_tags_json"] else []
            ),
            "skills": json.loads(row["skills_json"]) if row["skills_json"] else [],
            "source_ref": "PoB2 Data/Spectres.lua",
        }

    patch = _fast_patch()
    try:
        total_row = conn.execute("SELECT COUNT(*) AS c FROM spectres").fetchone()
        beasts_row = conn.execute(
            "SELECT COUNT(*) AS c FROM spectres WHERE lower(monster_category) = 'beast'"
        ).fetchone()
        total_catalog = int(total_row["c"]) if total_row is not None else 0
        total_beasts = int(beasts_row["c"]) if beasts_row is not None else 0

        if limit <= 0:
            payload: dict[str, Any] = {
                "patch": patch,
                "query": clean_q,
                "tameable_only": tameable,
                "category": clean_cat,
                "total_catalog": total_catalog,
                "total_tameable_beasts": total_beasts,
                "matched_count": 0,
                "count": 0,
                "companions": [],
                "tame_beast_rule": _DEFAULT_TAME_BEAST_RULE,
            }
            if not _emit_fast_json_raw(
                payload,
                compact=compact,
                full=full,
                fields_raw=fields_raw,
                json_out=json_out,
                max_bytes=max_bytes,
                include_runtime_notices=True,
            ):
                return None
            return 0

        where_clauses: list[str] = []
        params: list[Any] = []
        if tameable:
            where_clauses.append("lower(monster_category) = 'beast'")
        elif clean_cat:
            where_clauses.append("lower(monster_category) = lower(?)")
            params.append(clean_cat)
        if max_spirit is not None:
            where_clauses.append("spectre_spirit IS NOT NULL AND spectre_spirit <= ?")
            params.append(int(max_spirit))
        if max_spirit_pct is not None:
            where_clauses.append("companion_spirit_pct IS NOT NULL AND companion_spirit_pct <= ?")
            params.append(float(max_spirit_pct))

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        rows = conn.execute(f"SELECT * FROM spectres {where_sql}", params).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        if clean_q:
            q_low = clean_q.lower()
            q_tokens = [
                t.lower()
                for t in _fast_extract_query_tokens(clean_q)
                if t.lower() not in _FTS_STOPWORDS
            ]
            if not q_tokens:
                q_tokens = [q_low]
            for r in rows:
                name_low = str(r["name"] or "").lower()
                cat_low = str(r["monster_category"] or "").lower()
                loc_low = str(r["spawn_locations_json"] or "").lower()
                tags_low = str(r["monster_tags_json"] or "").lower()
                skills_low = str(r["skills_json"] or "").lower()
                id_low = str(r["id"] or "").lower()
                hay = f"{name_low} {cat_low} {loc_low} {tags_low} {skills_low} {id_low}"
                if not all(tok in hay for tok in q_tokens):
                    continue
                pts = 0.0
                if name_low == q_low:
                    pts += 100.0
                elif name_low.startswith(q_low):
                    pts += 65.0
                elif q_low in name_low:
                    pts += 45.0
                if all(tok in name_low for tok in q_tokens):
                    pts += 30.0
                if any(tok in loc_low for tok in q_tokens):
                    pts += 18.0
                if any(tok in tags_low or tok in skills_low for tok in q_tokens):
                    pts += 12.0
                comp = _row_to_comp(r)
                if comp["spawn_locations"]:
                    pts += 5.0
                pts += comp["damage_mult"] * 2.0 + comp["life_mult"]
                scored.append((pts, comp))
            scored.sort(
                key=lambda x: (
                    -x[0],
                    -(1 if x[1]["spawn_locations"] else 0),
                    x[1]["companion_spirit_pct"] or 999.0,
                    x[1]["name"],
                )
            )
        else:
            for r in rows:
                comp = _row_to_comp(r)
                has_spawn = 1.0 if comp["spawn_locations"] else 0.0
                score = has_spawn * 100.0 + comp["damage_mult"] * 10.0 + comp["life_mult"] * 4.0
                scored.append((score, comp))
            scored.sort(
                key=lambda x: (
                    -x[0],
                    x[1]["companion_spirit_pct"] or 999.0,
                    x[1]["spectre_spirit"] or 999,
                    x[1]["name"],
                )
            )

        matched_count = len(scored)
        top_companions = [comp for _sc, comp in scored[:limit]]

        tame_row = conn.execute(
            "SELECT description FROM gems "
            "WHERE lower(name) = 'tame beast' AND description IS NOT NULL LIMIT 1"
        ).fetchone()
        tame_rule = (
            str(tame_row["description"])
            if tame_row is not None and tame_row["description"]
            else _DEFAULT_TAME_BEAST_RULE
        )
    except (sqlite3.Error, ValueError):
        return None
    finally:
        conn.close()

    payload = {
        "patch": patch,
        "query": clean_q,
        "tameable_only": tameable,
        "category": clean_cat,
        "total_catalog": total_catalog,
        "total_tameable_beasts": total_beasts,
        "matched_count": matched_count,
        "count": len(top_companions),
        "companions": top_companions,
        "tame_beast_rule": tame_rule,
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0


def _try_stdlib_fast_path(argv: list[str]) -> int | None:
    """Dispatch hot read-only CLI invocations in pure stdlib (<55ms); return None to fall back."""
    if not argv:
        return None
    if argv in (["--version"], ["-V"]):
        from poe2brain import ATTRIBUTION, LICENSE_SUMMARY, __version__

        sys.stdout.write(f"poe2brain {__version__}\n{ATTRIBUTION}\nLicense: {LICENSE_SUMMARY}\n")
        sys.stdout.flush()
        return 0

    parsed = _extract_fast_controls_raw(argv)
    if parsed is None:
        return None
    compact, full, fields_raw, json_out, max_bytes, cleaned = parsed
    if not cleaned:
        return None

    ctrl_kw: dict[str, Any] = {
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }

    if cleaned in (["version", "--json"], ["status", "--json"]):
        return _fast_version_json(**ctrl_kw)

    if len(cleaned) >= 2 and cleaned[0] == "pob":
        sub = cleaned[1]
        rest = cleaned[2:]
        if sub == "stats":
            return _fast_pob_stats(rest, **ctrl_kw)
        if sub == "slots":
            return _fast_pob_slots(rest, **ctrl_kw)
        if sub == "daemon":
            return _fast_pob_daemon_status(rest, **ctrl_kw)
        if sub == "load":
            return _fast_pob_load_guard(rest, **ctrl_kw)

    if len(cleaned) >= 2 and cleaned[0] == "wiki":
        sub = cleaned[1]
        rest = cleaned[2:]
        if sub == "mechanic":
            return _fast_wiki_mechanic(rest, **ctrl_kw)
        if sub == "companion":
            return _fast_wiki_companion(rest, **ctrl_kw)

    return None


# ---------------------------------------------------------------------------
# Lazy Typer CLI construction (loaded only when fast-path is not eligible
# or when callers import `app` directly, e.g. via CliRunner)
# ---------------------------------------------------------------------------


def collect_engine_status() -> Any:
    """Collect runtime readiness status without importing heavy PoB/filter/ninja modules."""
    from poe2brain import ATTRIBUTION, LICENSE_SPDX, __version__
    from poe2brain.config import (
        BUNDLED_DATA_DIR,
        DEFAULT_LEAGUE,
        POB2_PINNED_COMMIT,
        POE2_PATCH,
        GameRealm,
        get_cache_dir,
        get_game_realm,
        get_gamedata_db_path,
        get_pob2_paths,
    )
    from poe2brain.impersonate import impersonation_enabled
    from poe2brain.models.common import EngineStatus
    from poe2brain.setup.updater import get_update_status

    pob2 = get_pob2_paths()
    db_path = get_gamedata_db_path()
    realm = get_game_realm()
    actual_commit = _read_pob2_manifest_commit_fast(pob2.root_dir)
    expected_ref = (
        os.environ.get("POE2BRAIN_POB2_REF", POB2_PINNED_COMMIT).strip() or POB2_PINNED_COMMIT
    )
    matches_pinned: bool | None = None
    if actual_commit:
        act_low = actual_commit.lower()
        exp_low = expected_ref.lower()
        matches_pinned = act_low.startswith(exp_low) or exp_low.startswith(act_low)

    return EngineStatus(
        game_realm=realm,
        version=__version__,
        attribution=ATTRIBUTION,
        license=LICENSE_SPDX,
        patch=POE2_PATCH,
        default_league=None if realm == GameRealm.CN else DEFAULT_LEAGUE,
        cache_dir=str(get_cache_dir()),
        bundled_data_dir=str(BUNDLED_DATA_DIR),
        gamedata_db_ready=db_path.is_file(),
        pob2_runtime_ready=pob2.is_ready,
        pob2_luajit_path=(
            str(pob2.luajit_bin)
            if pob2.luajit_bin.is_file()
            else (str(pob2.win_lua_dll) if pob2.win_lua_dll.is_file() else None)
        ),
        pob2_src_dir=str(pob2.src_dir) if pob2.src_dir.is_dir() else None,
        pob2_commit=actual_commit,
        pob2_commit_matches_pinned=matches_pinned,
        browser_impersonation=impersonation_enabled(),
        update=get_update_status(),
    )


def _version_flag_callback(value: bool) -> None:
    if value:
        import typer

        from poe2brain import ATTRIBUTION, LICENSE_SUMMARY, __version__

        typer.echo(f"poe2brain {__version__}")
        typer.echo(ATTRIBUTION)
        typer.echo(f"License: {LICENSE_SUMMARY}")
        raise typer.Exit()


_TYPER_APP: Any = None


def _build_typer_app() -> Any:
    global _TYPER_APP
    if _TYPER_APP is not None:
        return _TYPER_APP

    import importlib
    from pathlib import Path
    from typing import Annotated

    import typer
    from typer.core import TyperCommand, TyperGroup

    from poe2brain.cli.common import (
        JsonOpt,
        _choose_first_realm,
        _run_cli,
        set_open_browser,
    )
    from poe2brain.output_guard import (
        OutputControls,
        parse_fields_spec,
        reset_output_controls,
        set_output_controls,
    )

    # Expose annotation names in module globals for PEP 563 (`from __future__ import annotations`)
    # evaluation by Typer's `inspect.signature(..., eval_str=True)`.
    globals().update(
        {
            "Annotated": Annotated,
            "JsonOpt": JsonOpt,
            "typer": typer,
        }
    )

    def _parse_positive_max_bytes(raw_val: str, ctx: typer.Context | None = None) -> int:
        try:
            parsed = int(raw_val)
        except ValueError as exc:
            raise typer.BadParameter(
                f"Invalid integer for --max-bytes: {raw_val!r}",
                ctx=ctx,
                param_hint="'--max-bytes'",
            ) from exc
        if parsed <= 0:
            raise typer.BadParameter(
                f"--max-bytes must be a positive integer (> 0), got {parsed}.",
                ctx=ctx,
                param_hint="'--max-bytes'",
            )
        return parsed

    def _extract_output_controls(
        args: list[str],
        ctx: typer.Context | None = None,
    ) -> tuple[OutputControls, list[str]]:
        """Hoist universal JSON output flags from anywhere in argv (before or after subcommands)."""
        compact = False
        full = False
        fields_raw: list[str] = []
        json_out: Path | None = None
        max_bytes: int | None = None

        cleaned: list[str] = []
        tail_after_dashdash: list[str] = []
        i = 0
        n = len(args)
        while i < n:
            tok = args[i]
            if tok == "--":
                tail_after_dashdash = args[i:]
                break
            if tok == "--compact":
                compact = True
                i += 1
                continue
            if tok == "--full":
                full = True
                i += 1
                continue
            if tok == "--fields":
                if i + 1 >= n:
                    raise typer.BadParameter(
                        "Option '--fields' requires a comma-separated value.",
                        ctx=ctx,
                        param_hint="'--fields'",
                    )
                fields_raw.append(args[i + 1])
                i += 2
                continue
            if tok.startswith("--fields="):
                fields_raw.append(tok.split("=", 1)[1])
                i += 1
                continue
            if tok == "--json-out":
                if i + 1 >= n:
                    raise typer.BadParameter(
                        "Option '--json-out' requires a file path.",
                        ctx=ctx,
                        param_hint="'--json-out'",
                    )
                json_out = Path(args[i + 1])
                i += 2
                continue
            if tok.startswith("--json-out="):
                json_out = Path(tok.split("=", 1)[1])
                i += 1
                continue
            if tok == "--max-bytes":
                if i + 1 >= n:
                    raise typer.BadParameter(
                        "Option '--max-bytes' requires an integer byte limit.",
                        ctx=ctx,
                        param_hint="'--max-bytes'",
                    )
                max_bytes = _parse_positive_max_bytes(args[i + 1], ctx=ctx)
                i += 2
                continue
            if tok.startswith("--max-bytes="):
                max_bytes = _parse_positive_max_bytes(tok.split("=", 1)[1], ctx=ctx)
                i += 1
                continue
            cleaned.append(tok)
            i += 1

        if tail_after_dashdash:
            cleaned.extend(tail_after_dashdash)

        controls = OutputControls(
            compact=compact,
            fields=parse_fields_spec(fields_raw),
            json_out=json_out,
            max_bytes=max_bytes,
            full=full,
        )
        return controls, cleaned

    def _command_accepts_option(cmd: Any, opt_name: str) -> bool:
        for param in getattr(cmd, "params", ()):
            if opt_name in getattr(param, "opts", ()):
                return True
        return False

    def _option_takes_value(cmd: Any, tok: str) -> bool:
        if "=" in tok:
            return False
        for param in getattr(cmd, "params", ()):
            if tok in getattr(param, "opts", ()) or tok in getattr(param, "secondary_opts", ()):
                return not getattr(param, "is_flag", False)
        return False

    def _unwrap_lazy_command(cmd: Any) -> Any:
        if cmd is None:
            return None
        loader = getattr(cmd, "_load", None)
        if callable(loader):
            return loader()
        return cmd

    class _PoE2CliGroup(TyperGroup):
        """Typer group supporting universal token-governance flags on every subcommand."""

        def _resolve_target_command(self, ctx: Any, cleaned: list[str]) -> Any:
            cur: Any = self
            i = 0
            n = len(cleaned)
            while i < n:
                tok = cleaned[i]
                if tok == "--":
                    break
                if tok.startswith("-"):
                    i += 2 if _option_takes_value(cur, tok) else 1
                    continue
                get_cmd = getattr(cur, "get_command", None)
                if callable(get_cmd):
                    nxt = get_cmd(ctx, tok)
                    if nxt is None:
                        return cur
                    cur = _unwrap_lazy_command(nxt) or nxt
                    i += 1
                    if not callable(getattr(cur, "get_command", None)):
                        return cur
                else:
                    return cur
            return cur if cur is not self else None

        def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
            controls, cleaned = _extract_output_controls(list(args), ctx=ctx)
            ctx.meta["poe2_output_controls"] = controls
            if controls.full or controls.compact:
                leaf = self._resolve_target_command(ctx, cleaned)
                if leaf is not None:
                    insert_idx = cleaned.index("--") if "--" in cleaned else len(cleaned)
                    if (
                        controls.full
                        and _command_accepts_option(leaf, "--full")
                        and "--full" not in cleaned[:insert_idx]
                    ):
                        cleaned.insert(insert_idx, "--full")
                        insert_idx += 1
                    if (
                        controls.compact
                        and _command_accepts_option(leaf, "--compact")
                        and "--compact" not in cleaned[:insert_idx]
                    ):
                        cleaned.insert(insert_idx, "--compact")
            return super().parse_args(ctx, cleaned)

        def invoke(self, ctx: Any) -> Any:
            controls = ctx.meta.get("poe2_output_controls") or OutputControls()
            token = set_output_controls(controls)
            try:
                return super().invoke(ctx)
            finally:
                reset_output_controls(token)

    def _make_lazy_subapp(
        name: str,
        module_path: str,
        attr_name: str,
        help_text: str,
    ) -> typer.Typer:
        class _LazySubAppGroup(TyperGroup):
            _cached_group: Any = None

            def _load(self) -> Any:
                if self._cached_group is None:
                    mod = importlib.import_module(module_path)
                    sub_typer = getattr(mod, attr_name)
                    loaded = typer.main.get_group(sub_typer)
                    loaded.name = self.name
                    self._cached_group = loaded
                return self._cached_group

            def list_commands(self, ctx: Any) -> list[str]:
                return self._load().list_commands(ctx)

            def get_command(self, ctx: Any, cmd_name: str) -> Any:
                return self._load().get_command(ctx, cmd_name)

            def make_context(
                self,
                info_name: str | None,
                args: list[str],
                parent: Any = None,
                **extra: Any,
            ) -> Any:
                return self._load().make_context(info_name, args, parent=parent, **extra)

            def invoke(self, ctx: Any) -> Any:
                return self._load().invoke(ctx)

            def format_help(self, ctx: Any, formatter: Any) -> None:
                self._load().format_help(ctx, formatter)

        return typer.Typer(
            name=name,
            cls=_LazySubAppGroup,
            help=help_text,
            no_args_is_help=True,
        )

    def _register_lazy_command(
        root_app: typer.Typer,
        cmd_name: str,
        module_path: str,
        target_attr: str,
        help_text: str,
        *,
        is_registrar: bool = False,
    ) -> None:
        class _LazyCmd(TyperCommand):
            _cached_cmd: Any = None

            def _load(self) -> Any:
                if self._cached_cmd is None:
                    mod = importlib.import_module(module_path)
                    target = getattr(mod, target_attr)
                    tmp_app = typer.Typer()
                    if is_registrar:
                        target(tmp_app)
                    else:
                        tmp_app.command(cmd_name)(target)
                    group = typer.main.get_group(tmp_app)
                    loaded = group.commands[cmd_name]
                    loaded.name = cmd_name
                    self._cached_cmd = loaded
                return self._cached_cmd

            def make_context(
                self,
                info_name: str | None,
                args: list[str],
                parent: Any = None,
                **extra: Any,
            ) -> Any:
                return self._load().make_context(info_name, args, parent=parent, **extra)

            def invoke(self, ctx: Any) -> Any:
                return self._load().invoke(ctx)

            def format_help(self, ctx: Any, formatter: Any) -> None:
                self._load().format_help(ctx, formatter)

        def _placeholder() -> None:
            pass

        root_app.command(cmd_name, cls=_LazyCmd, help=help_text)(_placeholder)

    def _root_callback(
        ctx: typer.Context,
        version: Annotated[
            bool,
            typer.Option(
                "--version",
                "-V",
                callback=_version_flag_callback,
                is_eager=True,
                help="Show version, attribution, and license notice and exit.",
            ),
        ] = False,
        open_browser: Annotated[
            bool,
            typer.Option(
                "--open-browser",
                help=(
                    "Open the verification URL in the system browser if Cloudflare "
                    "challenges a call."
                ),
            ),
        ] = False,
    ) -> None:
        """Path of Exile 2 intelligence engine for AI agents and power users."""
        set_open_browser(open_browser)
        if ctx.invoked_subcommand is None:
            _choose_first_realm()
            typer.echo(ctx.get_help())

    def _fast_version_cmd(json_output: JsonOpt = False) -> None:
        """Show poe2brain version, target PoE2 patch, default league, and runtime readiness."""
        if not json_output:
            from poe2brain.cli.setup_cmds import version_cmd as _setup_version_cmd

            _setup_version_cmd(json_output=False)
            return

        cli_pkg = sys.modules.get("poe2brain.cli")
        status_fn = (
            getattr(cli_pkg, "collect_engine_status", collect_engine_status)
            if cli_pkg is not None
            else collect_engine_status
        )
        _run_cli(
            True,
            status_fn,
            lambda _: None,
            suppress_update_notice=True,
            include_runtime_notices=False,
        )

    built = typer.Typer(
        name="poe2",
        cls=_PoE2CliGroup,
        help=(
            "poe2brain — Path of Exile 2 (0.5.5 / Forbidden Rites) intelligence CLI.\n\n"
            "Universal --json output flags (accepted on any command): "
            "--compact | --fields <dot.paths> | --json-out <file> | --max-bytes <N> | --full "
            "(env: POE2BRAIN_MAX_JSON_BYTES)."
        ),
        invoke_without_command=True,
    )
    built.callback()(_root_callback)

    lazy_subapps: tuple[tuple[str, str, str, str], ...] = (
        (
            "wiki",
            "poe2brain.cli.wiki_cmds",
            "wiki_app",
            (
                "Pillar 1: Grounded PoE2 0.5.5 gamedata, mechanics, gems, bases, "
                "tablets, relics, & regex."
            ),
        ),
        (
            "pob",
            "poe2brain.cli.pob_cmds",
            "pob_app",
            "Pillar 2: Headless PoB2 calculation, audit, optimizers, tree, supports, & what-if.",
        ),
        (
            "econ",
            "poe2brain.cli.trade_cmds",
            "econ_app",
            "Pillar 3a: Live PoE2 currency & unique economy (Exalted = 1.0).",
        ),
        (
            "trade",
            "poe2brain.cli.trade_cmds",
            "trade_app",
            "Pillar 3b: PoE2 Ctrl+C item parser, price-checker, and live upgrade finder.",
        ),
        (
            "craft",
            "poe2brain.cli.craft_cmds",
            "craft_app",
            "Pillar 4: Patch 0.5.5 crafting odds, Bellman MDP planner, omens, & craft profit.",
        ),
        (
            "ninja",
            "poe2brain.cli.ninja_cmds",
            "ninja_app",
            "Pillar 5: poe.ninja ladder search, character import, & time-machine timeline.",
        ),
        (
            "filter",
            "poe2brain.cli.filter_cmds",
            "filter_app",
            "Start with 'restyle semi_strict' for a NeverSink-based filter (base-only by default).",
        ),
        (
            "auth",
            "poe2brain.cli.setup_cmds",
            "auth_app",
            "Official GGG OAuth 2.1 PKCE login for private/Day-1 PoE2 character imports.",
        ),
        (
            "sync",
            "poe2brain.cli.setup_cmds",
            "sync_app",
            "Rebuild bundled deterministic PoE2 gamedata artifacts.",
        ),
        (
            "bootstrap",
            "poe2brain.cli.setup_cmds",
            "bootstrap_app",
            "Bootstrap local headless runtimes.",
        ),
    )

    for sub_name, sub_mod, sub_attr, sub_help in lazy_subapps:
        built.add_typer(_make_lazy_subapp(sub_name, sub_mod, sub_attr, sub_help), name=sub_name)

    built.command("status")(_fast_version_cmd)
    built.command("version")(_fast_version_cmd)

    lazy_top_commands: tuple[tuple[str, str, str, str, bool], ...] = (
        (
            "init",
            "poe2brain.cli.setup_cmds",
            "init_cmd",
            "Choose or switch the game realm shared by the CLI and MCP.",
            False,
        ),
        (
            "lang",
            "poe2brain.cli.setup_cmds",
            "lang_cmd",
            "View or persist the default output language (en, zh-CN, zh-TW) across CLI and MCP.",
            False,
        ),
        (
            "doctor",
            "poe2brain.cli.setup_cmds",
            "doctor_cmd",
            "Verify PoB2 runtime, LuaJIT, SQLite gamedata DB, and MCP readiness.",
            False,
        ),
        (
            "setup-mcp",
            "poe2brain.cli.setup_cmds",
            "setup_mcp_cmd",
            "Configure poe2brain MCP server for AI clients.",
            False,
        ),
        (
            "update",
            "poe2brain.cli.setup_cmds",
            "update_cmd",
            "Check for and install poe2brain updates.",
            False,
        ),
        (
            "uninstall",
            "poe2brain.cli.setup_cmds",
            "uninstall_cmd",
            "Uninstall poe2brain MCP entries and caches.",
            False,
        ),
        (
            "translate",
            "poe2brain.cli.translate_cmds",
            "register_translate_command",
            (
                "Translate PoE2 entities, modifiers, prose, or .srt captions "
                "across en / zh-CN / zh-TW."
            ),
            True,
        ),
        (
            "audit-card",
            "poe2brain.cli.web_cmds",
            "register_web_commands",
            "Audit a PoB2 build for ranked Top 3 DPS/EHP-per-Divine upgrades & HTML share card.",
            True,
        ),
        (
            "web",
            "poe2brain.cli.web_cmds",
            "register_web_commands",
            "Launch the local interactive PoE2 Build Upgrade Auditor web studio ('GET /').",
            True,
        ),
    )

    for cmd_name, cmd_mod, cmd_attr, cmd_help, cmd_is_reg in lazy_top_commands:
        _register_lazy_command(
            built,
            cmd_name,
            cmd_mod,
            cmd_attr,
            cmd_help,
            is_registrar=cmd_is_reg,
        )

    _TYPER_APP = built
    globals()["app"] = built
    return built


def _close_loaded_services() -> None:
    mcp_common = sys.modules.get("poe2brain.mcp.common")
    if mcp_common is not None:
        mcp_common.close_services()


def main() -> None:
    os.environ.setdefault("POE2BRAIN_POB_AUTO_DAEMON", "1")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    fast_rc = _try_stdlib_fast_path(sys.argv[1:])
    if fast_rc is not None:
        if fast_rc != 0:
            raise SystemExit(fast_rc)
        return

    import signal
    import threading

    is_main_thread = threading.current_thread() is threading.main_thread()
    prev_sigterm: Any = None
    if is_main_thread:

        def _handle_sigterm(signum: int, _frame: object) -> None:
            _close_loaded_services()
            raise SystemExit(128 + signum)

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        _build_typer_app()()
    finally:
        _close_loaded_services()
        if is_main_thread and prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)


_LAZY_ATTR_EXPORTS: dict[str, tuple[str, str]] = {
    "BuildLangOpt": ("poe2brain.cli.common", "BuildLangOpt"),
    "JsonOpt": ("poe2brain.cli.common", "JsonOpt"),
    "_choose_first_realm": ("poe2brain.cli.common", "_choose_first_realm"),
    "_display_effective_dps": ("poe2brain.cli.common", "_display_effective_dps"),
    "_display_pob_selection": ("poe2brain.cli.common", "_display_pob_selection"),
    "_emit_json": ("poe2brain.cli.common", "_emit_json"),
    "_maybe_print_tty_update_notice": ("poe2brain.cli.common", "_maybe_print_tty_update_notice"),
    "_prompt_realm": ("poe2brain.cli.common", "_prompt_realm"),
    "_read_item_input": ("poe2brain.cli.common", "_read_item_input"),
    "_render_audited_spirit": ("poe2brain.cli.common", "_render_audited_spirit"),
    "_render_build_stats": ("poe2brain.cli.common", "_render_build_stats"),
    "_run_cli": ("poe2brain.cli.common", "_run_cli"),
    "auth_app": ("poe2brain.cli.setup_cmds", "auth_app"),
    "bootstrap_app": ("poe2brain.cli.setup_cmds", "bootstrap_app"),
    "classify_error_code": ("poe2brain.cli.common", "classify_error_code"),
    "console": ("poe2brain.cli.common", "console"),
    "craft_app": ("poe2brain.cli.craft_cmds", "craft_app"),
    "doctor_cmd": ("poe2brain.cli.setup_cmds", "doctor_cmd"),
    "econ_app": ("poe2brain.cli.trade_cmds", "econ_app"),
    "err_console": ("poe2brain.cli.common", "err_console"),
    "filter_app": ("poe2brain.cli.filter_cmds", "filter_app"),
    "init_cmd": ("poe2brain.cli.setup_cmds", "init_cmd"),
    "ninja_app": ("poe2brain.cli.ninja_cmds", "ninja_app"),
    "pob_app": ("poe2brain.cli.pob_cmds", "pob_app"),
    "set_open_browser": ("poe2brain.cli.common", "set_open_browser"),
    "setup_mcp_cmd": ("poe2brain.cli.setup_cmds", "setup_mcp_cmd"),
    "sync_app": ("poe2brain.cli.setup_cmds", "sync_app"),
    "trade_app": ("poe2brain.cli.trade_cmds", "trade_app"),
    "uninstall_cmd": ("poe2brain.cli.setup_cmds", "uninstall_cmd"),
    "update_cmd": ("poe2brain.cli.setup_cmds", "update_cmd"),
    "version_cmd": ("poe2brain.cli.setup_cmds", "version_cmd"),
    "wiki_app": ("poe2brain.cli.wiki_cmds", "wiki_app"),
}


def __getattr__(name: str) -> Any:
    if name == "app":
        return _build_typer_app()
    spec = _LAZY_ATTR_EXPORTS.get(name)
    if spec is not None:
        import importlib

        mod_path, attr_name = spec
        val = getattr(importlib.import_module(mod_path), attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BuildLangOpt",
    "JsonOpt",
    "_choose_first_realm",
    "_display_effective_dps",
    "_display_pob_selection",
    "_emit_json",
    "_maybe_print_tty_update_notice",
    "_prompt_realm",
    "_read_item_input",
    "_render_audited_spirit",
    "_render_build_stats",
    "_run_cli",
    "app",
    "auth_app",
    "bootstrap_app",
    "classify_error_code",
    "collect_engine_status",
    "console",
    "craft_app",
    "doctor_cmd",
    "econ_app",
    "err_console",
    "filter_app",
    "init_cmd",
    "main",
    "ninja_app",
    "pob_app",
    "setup_mcp_cmd",
    "sync_app",
    "sys",
    "trade_app",
    "uninstall_cmd",
    "update_cmd",
    "version_cmd",
    "wiki_app",
]
