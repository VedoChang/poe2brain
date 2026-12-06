# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Cross-platform PathOfBuilding-PoE2 runtime bootstrapper (Windows, macOS, Linux).

On Windows:
  - Zero C compiler required: uses MIT PathOfBuilding-PoE2's bundled x64
    `runtime/lua51.dll` + `runtime/lua-utf8.dll` + `runtime/zlib1.dll` hosted via
    `python -m poe2brain.pob.win_luajit`.
  - Auto-reuses an existing local Path of Building Community (PoE2) installation
    if present, or downloads the pinned MIT PathOfBuilding-PoE2 source archive.

On macOS / Linux:
  - Runs `scripts/bootstrap_pob2.sh` when available (fast native LuaJIT 2.1 +
    luautf8 build), or falls back to a self-contained Python POSIX builder so
    wheel/PyPI installs without `scripts/` work out of the box.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx

from poe2brain import __version__
from poe2brain.config import (
    CN_REPO_URL,
    LUAJIT_COMMIT,
    LUAUTF8_VERSION,
    POB2_PINNED_COMMIT,
    POE2_PATCH,
    REPO_ROOT,
    REPO_URL,
    USER_AGENT,
    GameRealm,
    Pob2RuntimePaths,
    get_game_realm,
    get_pob2_paths,
    get_saved_pob2_app_dir,
    set_saved_pob2_app_dir,
)
from poe2brain.setup_tools import CN_GITHUB_MIRRORS

POB2_UPSTREAM_REPO = "https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2"
POB2_UPSTREAM_GIT = f"{POB2_UPSTREAM_REPO}.git"
BOOTSTRAP_SCRIPT_PATH: Path = REPO_ROOT / "scripts" / "bootstrap_pob2.sh"
POB2_ENGINE_BUNDLE_ASSET = "pob2-engine.zip"
POB2_COMMIT_MARKER_FILENAME = ".pob2_commit"

_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_RETRYABLE_HTTP_STATUSES: frozenset[int] = frozenset({429, 503})
_DEFAULT_MAX_RETRY_AFTER: float = 10.0

_SLIM_TOP_DIRS: frozenset[str] = frozenset({".git", ".github", "spec", "docs", "tests", "Assets"})
_SLIM_TOP_FILES: frozenset[str] = frozenset({"runtime-win32.zip"})
_SLIM_SRC_SUBDIRS: frozenset[str] = frozenset({"Assets", "Export"})
_SLIM_MEDIA_SUFFIXES: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bmp",
        ".ico",
        ".webp",
        ".dds",
        ".tga",
        ".svg",
        ".psd",
        ".xcf",
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
    }
)
_SLIM_COMPOUND_SUFFIXES: tuple[str, ...] = (".dds.zst",)


def expected_pob2_ref() -> str:
    return os.environ.get("POE2BRAIN_POB2_REF", POB2_PINNED_COMMIT).strip() or POB2_PINNED_COMMIT


def _read_git_head_commit(repo_dir: Path) -> str | None:
    """Resolve the checked-out commit SHA from `.git/HEAD` without invoking `git`."""
    git_dir = repo_dir / ".git"
    if git_dir.is_file():
        try:
            ptr = git_dir.read_text(encoding="utf-8", errors="ignore").strip()
            if ptr.lower().startswith("gitdir:"):
                rel = ptr.split(":", 1)[1].strip()
                git_dir = (repo_dir / rel).resolve()
        except OSError:
            return None
    head_path = git_dir / "HEAD"
    if not head_path.is_file():
        return None
    try:
        head_raw = head_path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None
    if not head_raw:
        return None
    if head_raw.startswith("ref:"):
        ref_name = head_raw.split(":", 1)[1].strip()
        ref_file = git_dir / ref_name
        if ref_file.is_file():
            try:
                sha = ref_file.read_text(encoding="utf-8", errors="ignore").strip()
                if sha:
                    return sha
            except OSError:
                pass
        packed = git_dir / "packed-refs"
        if packed.is_file():
            try:
                for line in packed.read_text(encoding="utf-8", errors="ignore").splitlines():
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


def _read_commit_marker(marker_path: Path) -> str | None:
    """Read a verified PoB2 commit SHA from a `.pob2_commit` JSON or plain-text marker."""
    if not marker_path.is_file():
        return None
    try:
        raw = marker_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not raw:
        return None
    if raw.startswith("{"):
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
    first_line = raw.splitlines()[0].strip()
    return first_line or None


def _write_commit_marker(repo_dir: Path, commit: str, *, slim: bool = True) -> Path:
    marker_path = repo_dir / POB2_COMMIT_MARKER_FILENAME
    payload = {"pob2_commit": commit.strip(), "slim": bool(slim)}
    marker_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return marker_path


def _read_json_commit(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw = str(data.get("pob2_commit") or data.get("pob2_ref") or "").strip()
    return raw or None


def read_pob2_manifest_commit(paths: Pob2RuntimePaths | None = None) -> str | None:
    target = paths if paths is not None else get_pob2_paths()
    for candidate in (
        _read_json_commit(target.root_dir / "manifest.json"),
        _read_commit_marker(target.repo_dir / POB2_COMMIT_MARKER_FILENAME),
        _read_commit_marker(target.root_dir / POB2_COMMIT_MARKER_FILENAME),
        _read_json_commit(target.repo_dir / "poe2brain_engine_manifest.json"),
        _read_git_head_commit(target.repo_dir),
    ):
        if candidate:
            return candidate
    return None


def is_pob2_slim(paths: Pob2RuntimePaths | None = None) -> bool:
    """Return True when the cached PoB2 tree is a stripped slim installation."""
    target = paths if paths is not None else get_pob2_paths()
    if (target.repo_dir / ".git").exists():
        return False
    if (target.repo_dir / POB2_COMMIT_MARKER_FILENAME).is_file():
        return True
    manifest_path = target.root_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("slim") is True:
                return True
        except (OSError, ValueError):
            pass
    return False


def is_pob2_commit_current(paths: Pob2RuntimePaths | None = None) -> bool | None:
    actual = read_pob2_manifest_commit(paths)
    if not actual:
        return None
    expected = expected_pob2_ref().lower()
    actual_low = actual.lower()
    return actual_low.startswith(expected) or expected.startswith(actual_low)


def _expected_tree_folder(patch: str = POE2_PATCH) -> str:
    parts = [p for p in patch.strip().split(".") if p.isdigit()]
    if len(parts) >= 2:
        return f"{parts[0]}_{parts[1]}"
    return "0_5"


_OWN_GH_RELEASE_RE = f"{REPO_URL}/releases/download/"


def _gitcode_release_asset_url(raw_url: str) -> str | None:
    if not raw_url.startswith(_OWN_GH_RELEASE_RE):
        return None
    tail = raw_url[len(_OWN_GH_RELEASE_RE) :]
    parts = tail.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    tag, asset = parts
    return f"{CN_REPO_URL}/releases/download/{tag}/{asset}"


def _pob2_engine_bundle_urls(
    version: str = __version__,
    *,
    cn: bool | None = None,
    mirror: str | None = None,
    asset: str = POB2_ENGINE_BUNDLE_ASSET,
) -> list[str]:
    """Return ordered pre-bundled `pob2-engine.zip` release URLs.

    When `cn=True` (or `GameRealm.CN` is active), puts GitCode Release first so
    Mainland China users make zero GitHub requests when GitCode succeeds.
    When `cn=False`, tries GitHub Release first, then GitCode Release, before
    GitHub proxy mirrors.
    """
    eff_cn = (get_game_realm() == GameRealm.CN) if cn is None else bool(cn)
    clean_ver = version.strip().lstrip("v") or __version__
    tag = f"v{clean_ver}"
    gh_url = f"{REPO_URL}/releases/download/{tag}/{asset}"
    return _candidate_github_urls(gh_url, cn=eff_cn, mirror=mirror)


def _sibling_sha256_url(url: str) -> str:
    base, sep, query = url.partition("?")
    if base.endswith(".zip"):
        return f"{base[:-4]}.sha256{sep}{query}"
    return f"{base}.sha256{sep}{query}"


def _parse_sha256_text(text: str, *, expected_filename: str | None = None) -> str | None:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        digest = parts[0]
        if not _SHA256_HEX_RE.fullmatch(digest):
            continue
        if len(parts) == 2 and expected_filename:
            recorded = parts[1].lstrip("*").strip()
            if Path(recorded).name != Path(expected_filename).name:
                continue
        return digest.lower()
    return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(131072)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _header_get(headers: object, name: str) -> str | None:
    if headers is None:
        return None
    if hasattr(headers, "get"):
        val = headers.get(name)
        if val is not None:
            return str(val)
        low_target = name.lower()
        if hasattr(headers, "items"):
            for k, v in headers.items():
                if str(k).lower() == low_target:
                    return str(v)
    return None


def _parse_retry_after(
    header_value: str | None,
    *,
    default: float,
    cap: float = _DEFAULT_MAX_RETRY_AFTER,
) -> float:
    if header_value is None or not header_value.strip():
        return max(0.0, min(default, cap))
    raw = header_value.strip()
    try:
        secs = float(raw)
        if math.isfinite(secs):
            return max(0.0, min(secs, cap))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = (dt - datetime.now(UTC)).total_seconds()
        return max(0.0, min(delta, cap))
    except (TypeError, ValueError, OverflowError):
        return max(0.0, min(default, cap))


def _fetch_sibling_sha256(
    client: httpx.Client,
    zip_url: str,
    *,
    sleep_fn: Callable[[float], None],
    max_retries_per_url: int,
    max_retry_after: float,
) -> str | None:
    sha_url = _sibling_sha256_url(zip_url)
    expected_name = Path(zip_url.partition("?")[0]).name or POB2_ENGINE_BUNDLE_ASSET
    for attempt in range(max_retries_per_url + 1):
        try:
            with client.stream("GET", sha_url) as resp:
                status = getattr(resp, "status_code", 200)
                headers = getattr(resp, "headers", None)
                if status in _RETRYABLE_HTTP_STATUSES:
                    if attempt < max_retries_per_url:
                        delay = _parse_retry_after(
                            _header_get(headers, "retry-after"),
                            default=min(1.0 * (2**attempt), max_retry_after),
                            cap=max_retry_after,
                        )
                        sleep_fn(delay)
                        continue
                    return None
                if status != 200:
                    return None
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes(chunk_size=4096):
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= 8192:
                        break
                text = b"".join(chunks)[:8192].decode("utf-8", errors="ignore")
                return _parse_sha256_text(text, expected_filename=expected_name)
        except Exception:
            return None
    return None


def _candidate_github_urls(
    raw_url: str,
    *,
    cn: bool = False,
    mirror: str | None = None,
) -> list[str]:
    """Return ordered download URLs honoring explicit mirror, --cn, and automatic fallback."""
    explicit = (mirror or os.environ.get("POE2BRAIN_GITHUB_MIRROR", "")).strip()
    gitcode_url = _gitcode_release_asset_url(raw_url)
    urls: list[str] = []

    def _prefixed(prefix: str) -> str:
        clean = prefix.rstrip("/") + "/"
        return f"{clean}{raw_url}"

    if cn and gitcode_url:
        # Own release assets (e.g. pob2-engine.zip) always prefer GitCode in CN mode even when
        # POE2BRAIN_GITHUB_MIRROR is exported by install_cn.ps1 or user env.
        urls.append(gitcode_url)
        if explicit:
            urls.append(_prefixed(explicit))
        for m in CN_GITHUB_MIRRORS:
            urls.append(_prefixed(m))
        urls.append(raw_url)
    elif explicit:
        urls.append(_prefixed(explicit))
        if gitcode_url:
            urls.append(gitcode_url)
        if cn:
            for m in CN_GITHUB_MIRRORS:
                urls.append(_prefixed(m))
        urls.append(raw_url)
    elif cn:
        for m in CN_GITHUB_MIRRORS:
            urls.append(_prefixed(m))
        urls.append(raw_url)
    else:
        urls.append(raw_url)
        if gitcode_url:
            urls.append(gitcode_url)
        for m in CN_GITHUB_MIRRORS:
            urls.append(_prefixed(m))
    return list(dict.fromkeys(urls))


def _download_with_mirror_fallback(
    raw_url: str,
    dest_path: Path,
    *,
    cn: bool = False,
    mirror: str | None = None,
    timeout: float = 180.0,
    expected_sha256: str | None = None,
    verify_sibling_sha256: bool = False,
    candidate_urls: list[str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_retries_per_url: int = 2,
    max_retry_after: float = _DEFAULT_MAX_RETRY_AFTER,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Download an archive with mirror fallback, Range resume, 429/503 backoff, and SHA-256."""
    candidates = (
        list(dict.fromkeys(candidate_urls))
        if candidate_urls is not None
        else _candidate_github_urls(raw_url, cn=cn, mirror=mirror)
    )
    pinned_sha = expected_sha256.strip().lower() if expected_sha256 else None
    errors: list[str] = []
    # Fail fast on blocked/blackholed hosts (e.g. github.com in mainland CN) while
    # allowing slow continuous streams via per-chunk idle read timeout.
    http_timeout = httpx.Timeout(
        connect=min(12.0, timeout),
        read=min(25.0, timeout),
        write=min(15.0, timeout),
        pool=min(15.0, timeout),
    )
    client_kwargs: dict[str, object] = {
        "headers": {"User-Agent": USER_AGENT},
        "follow_redirects": True,
        "timeout": http_timeout,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    staging_path = dest_path.with_name(f".{dest_path.name}.staging")

    with httpx.Client(**client_kwargs) as client:  # type: ignore[arg-type]
        for url_idx, url in enumerate(candidates):
            if url_idx > 0:
                staging_path.unlink(missing_ok=True)

            url_expected_sha = pinned_sha
            if url_expected_sha is None and verify_sibling_sha256:
                url_expected_sha = _fetch_sibling_sha256(
                    client,
                    url,
                    sleep_fn=sleep_fn,
                    max_retries_per_url=max_retries_per_url,
                    max_retry_after=max_retry_after,
                )

            retried_fresh_after_resume_mismatch = False
            attempt = 0
            while attempt <= max_retries_per_url:
                resume_offset = staging_path.stat().st_size if staging_path.is_file() else 0
                try:
                    stream_cm = (
                        client.stream("GET", url, headers={"Range": f"bytes={resume_offset}-"})
                        if resume_offset > 0
                        else client.stream("GET", url)
                    )
                    with stream_cm as resp:
                        status = getattr(resp, "status_code", 200)
                        headers = getattr(resp, "headers", None)

                        if status in _RETRYABLE_HTTP_STATUSES:
                            if attempt < max_retries_per_url:
                                delay = _parse_retry_after(
                                    _header_get(headers, "retry-after"),
                                    default=min(1.0 * (2**attempt), max_retry_after),
                                    cap=max_retry_after,
                                )
                                sleep_fn(delay)
                                attempt += 1
                                continue
                            errors.append(f"{url} -> HTTP {status}")
                            staging_path.unlink(missing_ok=True)
                            break

                        if status == 416 and resume_offset > 0:
                            staging_path.unlink(missing_ok=True)
                            attempt += 1
                            continue

                        resp.raise_for_status()

                        write_mode = "wb"
                        used_resume = False
                        if resume_offset > 0 and status == 206:
                            content_range = _header_get(headers, "content-range")
                            if content_range and not content_range.lower().startswith(
                                f"bytes {resume_offset}-"
                            ):
                                staging_path.unlink(missing_ok=True)
                                if attempt < max_retries_per_url:
                                    attempt += 1
                                    continue
                                errors.append(
                                    f"{url} -> unexpected Content-Range {content_range!r}"
                                )
                                break
                            write_mode = "ab"
                            used_resume = True

                        with staging_path.open(write_mode) as fh:
                            for chunk in resp.iter_bytes(chunk_size=131072):
                                if chunk:
                                    fh.write(chunk)

                    if url_expected_sha is not None:
                        actual_sha = _sha256_file(staging_path)
                        if actual_sha != url_expected_sha:
                            staging_path.unlink(missing_ok=True)
                            if used_resume and not retried_fresh_after_resume_mismatch:
                                retried_fresh_after_resume_mismatch = True
                                continue
                            errors.append(
                                f"{url} -> SHA-256 mismatch "
                                f"(expected {url_expected_sha}, got {actual_sha})"
                            )
                            break

                    os.replace(staging_path, dest_path)
                    return url
                except httpx.TransportError as exc:
                    has_partial = staging_path.is_file() and staging_path.stat().st_size > 0
                    # Fail fast on connect errors to blocked hosts; retry mid-stream drops
                    # so slow weak-network transfers can resume via HTTP Range.
                    if has_partial and attempt < max_retries_per_url:
                        delay = min(1.0 * (2**attempt), max_retry_after)
                        sleep_fn(delay)
                        attempt += 1
                        continue
                    errors.append(f"{url} -> {exc}")
                    staging_path.unlink(missing_ok=True)
                    break
                except Exception as exc:
                    errors.append(f"{url} -> {exc}")
                    staging_path.unlink(missing_ok=True)
                    break

    staging_path.unlink(missing_ok=True)
    joined = "; ".join(errors)
    raise RuntimeError(
        f"Failed to download {raw_url} from all sources ({joined}). "
        "China users: retry with `uv run poe2 bootstrap pob2 --cn`, set "
        "`POE2BRAIN_GITHUB_MIRROR`, or point `POE2BRAIN_POB2_APP_DIR` to desktop PoB2."
    )


_SMOKE_LUA = r"""
local count = 1
count += 41
assert(count == 42, "LuaJIT += operator missing")
local s = "po"
s ..= "b2"
assert(s == "pob2", "LuaJIT ..= operator missing")
local utf8 = require("lua-utf8")
assert(utf8.len("流放之路2") == 5, "lua-utf8 failed")
local ffi = require("ffi")
local z = nil
for _, name in ipairs({"zlib1", "z", "libz.dylib", "libz.so.1"}) do
  local ok, lib = pcall(ffi.load, name)
  if ok and lib then z = lib; break end
end
assert(z ~= nil, "zlib FFI load failed")
ffi.cdef("const char *zlibVersion(void);")
assert(#ffi.string(z.zlibVersion()) > 0, "zlib FFI failed")
"""


def windows_registry_pob2_dirs() -> list[Path]:
    """Query Windows Uninstall registry keys for desktop Path of Building (PoE2) installs."""
    if sys.platform != "win32":
        return []
    import winreg

    found: list[Path] = []
    subkeys = (
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
        r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for subkey in subkeys:
            try:
                root_key = winreg.OpenKey(hive, subkey)
            except OSError:
                continue
            with root_key:
                idx = 0
                while True:
                    try:
                        name = winreg.EnumKey(root_key, idx)
                    except OSError:
                        break
                    idx += 1
                    try:
                        with winreg.OpenKey(root_key, name) as entry:
                            disp = str(winreg.QueryValueEx(entry, "DisplayName")[0])
                            low = disp.lower()
                            if "path of building" not in low or "poe2" not in low:
                                continue
                            for val_name in ("InstallLocation", "DisplayIcon"):
                                try:
                                    raw = str(winreg.QueryValueEx(entry, val_name)[0]).strip()
                                except OSError:
                                    continue
                                if not raw:
                                    continue
                                cleaned = raw.split(",")[0].strip().strip('"')
                                p = Path(os.path.expandvars(cleaned))
                                if val_name == "DisplayIcon" and p.suffix.lower() in {
                                    ".exe",
                                    ".ico",
                                }:
                                    p = p.parent
                                found.append(p)
                                break
                    except OSError:
                        continue
    return list(dict.fromkeys(found))


def _windows_existing_pob2_candidates(explicit_app_dir: Path | None = None) -> list[Path]:
    candidates: list[Path] = []
    if explicit_app_dir is not None:
        candidates.append(explicit_app_dir.expanduser())
    explicit = os.environ.get("POE2BRAIN_POB2_APP_DIR", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    saved = get_saved_pob2_app_dir()
    if saved is not None:
        candidates.append(saved)
    candidates.extend(windows_registry_pob2_dirs())
    for env_key in ("LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        base = os.environ.get(env_key, "").strip()
        if not base:
            continue
        b = Path(base)
        candidates.extend(
            [
                b / "Programs" / "Path of Building Community (PoE2)",
                b / "Path of Building Community (PoE2)",
                b / "Path of Building (PoE2)",
            ]
        )
    for drive in ("C:", "D:", "E:", "F:"):
        candidates.extend(
            [
                Path(f"{drive}/Path of Building Community (PoE2)"),
                Path(f"{drive}/Path of Building (PoE2)"),
                Path(f"{drive}/Games/Path of Building Community (PoE2)"),
                Path(f"{drive}/PoB2"),
            ]
        )
    return list(dict.fromkeys(candidates))


def _is_valid_windows_pob2_tree(root: Path, *, require_patch_tree: bool = False) -> bool:
    base_ok = (
        (root / "src" / "HeadlessWrapper.lua").is_file()
        and (root / "runtime" / "lua" / "dkjson.lua").is_file()
        and (root / "runtime" / "lua51.dll").is_file()
        and (root / "runtime" / "lua-utf8.dll").is_file()
    )
    if not base_ok:
        return False
    if require_patch_tree:
        return (root / "src" / "TreeData" / _expected_tree_folder()).is_dir()
    return True


def _swap_dir_atomically(staged_dir: Path, dest_dir: Path) -> None:
    """Replace `dest_dir` with sibling `staged_dir`, restoring backup if the swap fails."""
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    backup_holder: Path | None = None
    backup_dir: Path | None = None
    if dest_dir.exists() or dest_dir.is_symlink():
        backup_holder = Path(
            tempfile.mkdtemp(prefix=f".{dest_dir.name}.bak.", dir=dest_dir.parent)
        )
        backup_dir = backup_holder / dest_dir.name
        try:
            dest_dir.rename(backup_dir)
        except BaseException:
            shutil.rmtree(backup_holder, ignore_errors=True)
            raise

    try:
        staged_dir.rename(dest_dir)
    except BaseException:
        if backup_dir is not None and backup_dir.exists():
            try:
                backup_dir.rename(dest_dir)
            except OSError:
                pass
        if backup_holder is not None:
            shutil.rmtree(backup_holder, ignore_errors=True)
        raise

    if backup_holder is not None:
        shutil.rmtree(backup_holder, ignore_errors=True)


def _ref_matches_pinned(ref: str) -> bool:
    clean = ref.strip().lower()
    pinned = POB2_PINNED_COMMIT.lower()
    return bool(clean) and (pinned.startswith(clean) or clean.startswith(pinned))


def _safe_extract_zip(zip_path: Path, extract_root: Path) -> None:
    extract_root.mkdir(parents=True, exist_ok=True)
    root_resolved = extract_root.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            target = (extract_root / member.filename).resolve()
            if target != root_resolved and root_resolved not in target.parents:
                raise RuntimeError(f"Unsafe zip member path: {member.filename!r}")
        zf.extractall(extract_root)


def _extract_and_validate_pob2_zip(
    zip_path: Path,
    extract_root: Path,
    used_url: str,
    *,
    expected_ref: str | None = None,
) -> Path:
    _safe_extract_zip(zip_path, extract_root)
    top_dirs = [p for p in extract_root.iterdir() if p.is_dir()]
    if not top_dirs:
        raise RuntimeError(
            f"Downloaded PoB2 archive from {used_url} contained no root directory"
        )
    src_root = top_dirs[0]
    if not (src_root / "src" / "HeadlessWrapper.lua").is_file():
        raise RuntimeError(
            f"Downloaded PoB2 archive from {used_url} is missing src/HeadlessWrapper.lua"
        )
    manifest_path = src_root / "poe2brain_engine_manifest.json"
    if manifest_path.is_file() and expected_ref:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(
                f"Invalid poe2brain_engine_manifest.json in {used_url}: {exc}"
            ) from exc
        bundled_commit = str(manifest.get("pob2_commit") or "").strip().lower()
        exp_low = expected_ref.strip().lower()
        if bundled_commit and not (
            bundled_commit.startswith(exp_low) or exp_low.startswith(bundled_commit)
        ):
            raise RuntimeError(
                f"Pre-bundled PoB2 archive from {used_url} is pinned to "
                f"{bundled_commit[:10]}, expected {exp_low[:10]}"
            )
    return src_root


def _download_pob2_archive(
    dest_repo_dir: Path,
    ref: str,
    *,
    cn: bool | None = None,
    mirror: str | None = None,
    transport: httpx.BaseTransport | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> str:
    eff_cn = (get_game_realm() == GameRealm.CN) if cn is None else bool(cn)
    extra_dl_kwargs: dict[str, object] = {}
    if transport is not None:
        extra_dl_kwargs["transport"] = transport
    if sleep_fn is not None:
        extra_dl_kwargs["sleep_fn"] = sleep_fn

    dest_repo_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f".{dest_repo_dir.name}.stage.",
        dir=dest_repo_dir.parent,
    ) as td:
        td_path = Path(td)
        bundle_error: Exception | None = None

        # Prefer pre-bundled stripped pob2-engine.zip (GitCode first in CN = 0 GitHub requests)
        # when fetching the pinned commit; fall back to upstream GitHub archive on any failure.
        if _ref_matches_pinned(ref):
            bundle_urls = _pob2_engine_bundle_urls(__version__, cn=eff_cn, mirror=mirror)
            bundle_zip = td_path / POB2_ENGINE_BUNDLE_ASSET
            bundle_extract = td_path / "extracted_bundle"
            try:
                used_url = _download_with_mirror_fallback(
                    bundle_urls[0],
                    bundle_zip,
                    cn=eff_cn,
                    mirror=mirror,
                    timeout=180.0,
                    verify_sibling_sha256=True,
                    candidate_urls=bundle_urls,
                    **extra_dl_kwargs,  # type: ignore[arg-type]
                )
                src_root = _extract_and_validate_pob2_zip(
                    bundle_zip,
                    bundle_extract,
                    used_url,
                    expected_ref=ref,
                )
                _swap_dir_atomically(src_root, dest_repo_dir)
                return used_url
            except Exception as exc:
                bundle_error = exc
                shutil.rmtree(bundle_extract, ignore_errors=True)
                bundle_zip.unlink(missing_ok=True)

        url = f"{POB2_UPSTREAM_REPO}/archive/{ref}.zip"
        zip_path = td_path / "pob2.zip"
        try:
            used_url = _download_with_mirror_fallback(
                url,
                zip_path,
                cn=eff_cn,
                mirror=mirror,
                timeout=180.0,
                **extra_dl_kwargs,  # type: ignore[arg-type]
            )
        except Exception as exc:
            if bundle_error is not None and str(bundle_error) != str(exc):
                raise RuntimeError(
                    f"{exc} (pre-bundled engine fallback error: {bundle_error})"
                ) from exc
            raise

        extract_root = td_path / "extracted"
        src_root = _extract_and_validate_pob2_zip(zip_path, extract_root, used_url)
        _swap_dir_atomically(src_root, dest_repo_dir)
    return used_url


def _smoke_test_windows_runtime(paths: Pob2RuntimePaths) -> bool:
    if not paths.is_ready:
        return False
    env = os.environ.copy()
    env["POB2_RUNTIME_DIR"] = str(paths.runtime_dir)
    env["LUA_CPATH"] = f"{paths.runtime_dir}\\?.dll;{paths.bin_dir}\\?.dll;;"
    cmd = (
        [str(paths.luajit_bin), "-e", _SMOKE_LUA]
        if paths.luajit_bin.is_file()
        else [sys.executable, "-m", "poe2brain.pob.win_luajit", "-e", _SMOKE_LUA]
    )
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30, check=False)
    return proc.returncode == 0


def _smoke_test_posix_runtime(paths: Pob2RuntimePaths) -> bool:
    if not (paths.luajit_bin.is_file() and paths.luautf8_lib.is_file()):
        return False
    env = os.environ.copy()
    env["LUA_CPATH"] = f"{paths.bin_dir}/?.so;;"
    proc = subprocess.run(
        [str(paths.luajit_bin), "-e", _SMOKE_LUA],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return proc.returncode == 0


def _bootstrap_windows(
    paths: Pob2RuntimePaths,
    *,
    force: bool = False,
    cn: bool = False,
    mirror: str | None = None,
    pob2_app_dir: Path | None = None,
) -> Pob2RuntimePaths:
    paths.root_dir.mkdir(parents=True, exist_ok=True)
    paths.bin_dir.mkdir(parents=True, exist_ok=True)
    drift = is_pob2_commit_current(paths) is False

    if not force and not drift and _smoke_test_windows_runtime(paths):
        return paths

    ref = expected_pob2_ref()
    source_note = "github_archive"

    if force or drift or not _is_valid_windows_pob2_tree(paths.repo_dir):
        try:
            from poe2brain.pob.daemon import stop_background_daemon

            stop_background_daemon()
        except Exception:
            pass
        reused = False
        if not force:
            for cand in _windows_existing_pob2_candidates(explicit_app_dir=pob2_app_dir):
                if _is_valid_windows_pob2_tree(cand, require_patch_tree=True):
                    with tempfile.TemporaryDirectory(
                        prefix=f".{paths.repo_dir.name}.stage.",
                        dir=paths.root_dir,
                    ) as td:
                        staged = Path(td) / paths.repo_dir.name
                        shutil.copytree(cand, staged)
                        _swap_dir_atomically(staged, paths.repo_dir)
                    source_note = f"local_pob2:{cand}"
                    reused = True
                    break
        if not reused:
            used_url = _download_pob2_archive(paths.repo_dir, ref, cn=cn, mirror=mirror)
            source_note = f"archive:{used_url}"

    for dll_name in ("lua51.dll", "lua-utf8.dll", "zlib1.dll"):
        src_dll = paths.runtime_dir / dll_name
        if src_dll.is_file():
            shutil.copy2(src_dll, paths.bin_dir / dll_name)

    if not _smoke_test_windows_runtime(paths):
        raise RuntimeError(
            f"Windows PoB2 runtime smoke test failed at {paths.repo_dir} "
            f"(lua51.dll={paths.win_lua_dll.is_file()}, "
            f"lua-utf8.dll={paths.win_luautf8_dll.is_file()})"
        )

    manifest = {
        "platform": "windows",
        "luajit_host": "win_luajit_ctypes_lua51_dll",
        "pob2_upstream": POB2_UPSTREAM_GIT,
        "pob2_license": "MIT",
        "pob2_commit": ref,
        "pob2_ref": ref,
        "source": source_note,
        "pob2_repo_dir": str(paths.repo_dir),
        "pob2_src_dir": str(paths.src_dir),
        "pob2_runtime_dir": str(paths.runtime_dir),
    }
    (paths.root_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return paths


def _bootstrap_posix_python(
    paths: Pob2RuntimePaths,
    *,
    force: bool = False,
    timeout: float = 240.0,
    cn: bool = False,
    mirror: str | None = None,
) -> Pob2RuntimePaths:
    paths.root_dir.mkdir(parents=True, exist_ok=True)
    paths.bin_dir.mkdir(parents=True, exist_ok=True)

    if force or not _smoke_test_posix_runtime(paths):
        with tempfile.TemporaryDirectory(prefix="p2b_luajit_") as td:
            td_path = Path(td)
            lj_tar = td_path / "luajit.tar.gz"
            u8_tar = td_path / "luautf8.tar.gz"
            for url, dst in (
                (f"https://github.com/LuaJIT/LuaJIT/archive/{LUAJIT_COMMIT}.tar.gz", lj_tar),
                (
                    f"https://github.com/starwing/luautf8/archive/refs/tags/{LUAUTF8_VERSION}.tar.gz",
                    u8_tar,
                ),
            ):
                _download_with_mirror_fallback(url, dst, cn=cn, mirror=mirror, timeout=120.0)

            lj_dir = td_path / "luajit"
            u8_dir = td_path / "luautf8"
            lj_dir.mkdir()
            u8_dir.mkdir()
            with tarfile.open(lj_tar) as tf:
                tf.extractall(lj_dir)
            with tarfile.open(u8_tar) as tf:
                tf.extractall(u8_dir)
            lj_src = next(lj_dir.iterdir()) / "src"
            u8_src = next(u8_dir.iterdir())

            env = os.environ.copy()
            jobs = str(os.cpu_count() or 4)
            if sys.platform == "darwin":
                env.setdefault("MACOSX_DEPLOYMENT_TARGET", "11.0")
            subprocess.run(
                ["make", "-C", str(lj_src), f"-j{jobs}", "BUILDMODE=static", "amalg"],
                env=env,
                check=True,
                timeout=timeout,
            )
            shutil.copy2(lj_src / "luajit", paths.luajit_bin)
            os.chmod(paths.luajit_bin, 0o755)

            cc = os.environ.get("CC", "cc")
            shared_flags = (
                ["-bundle", "-undefined", "dynamic_lookup"]
                if sys.platform == "darwin"
                else ["-shared"]
            )
            subprocess.run(
                [
                    cc,
                    "-O2",
                    "-fPIC",
                    *shared_flags,
                    f"-I{lj_src}",
                    str(u8_src / "lutf8lib.c"),
                    "-o",
                    str(paths.luautf8_lib),
                ],
                env=env,
                check=True,
                timeout=timeout,
            )

    ref = expected_pob2_ref()
    drift = is_pob2_commit_current(paths) is False
    if force or drift or not (paths.src_dir / "HeadlessWrapper.lua").is_file():
        try:
            from poe2brain.pob.daemon import stop_background_daemon

            stop_background_daemon()
        except Exception:
            pass
        _download_pob2_archive(paths.repo_dir, ref, cn=cn, mirror=mirror)

    for link_name, rel_target in (
        ("src", "PathOfBuilding-PoE2/src"),
        ("runtime", "PathOfBuilding-PoE2/runtime"),
    ):
        link_path = paths.root_dir / link_name
        if link_path.is_symlink() or not link_path.exists():
            link_path.unlink(missing_ok=True)
            link_path.symlink_to(rel_target)

    if not paths.is_ready:
        raise RuntimeError(
            f"POSIX PoB2 bootstrap did not produce a ready runtime at {paths.root_dir}"
        )
    manifest = {
        "luajit_commit": LUAJIT_COMMIT,
        "luautf8_version": LUAUTF8_VERSION,
        "pob2_upstream": POB2_UPSTREAM_GIT,
        "pob2_license": "MIT",
        "pob2_commit": ref,
        "pob2_ref": ref,
        "luajit_bin": str(paths.luajit_bin),
        "luautf8_lib": str(paths.luautf8_lib),
        "pob2_repo_dir": str(paths.repo_dir),
        "pob2_src_dir": str(paths.src_dir),
    }
    (paths.root_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return paths


def _dir_usage(path: Path) -> tuple[int, int]:
    """Return `(file_count, total_bytes)` under `path`."""
    files = 0
    total_bytes = 0
    for root, _dirs, filenames in os.walk(path, followlinks=False):
        root_p = Path(root)
        for fn in filenames:
            fp = root_p / fn
            try:
                if not fp.is_symlink():
                    total_bytes += fp.stat().st_size
                files += 1
            except OSError:
                continue
    return files, total_bytes


def slim_pob2_tree(repo_dir: Path, *, commit: str | None = None) -> dict[str, int]:
    """Strip `.git` history and GUI-only image/font assets from a cached PoB2 tree.

    Preserves all Lua engine scripts, `src/HeadlessWrapper.lua`, `src/TreeData/*/tree.lua`,
    `src/TreeData/*/tree.json`, `src/Data/*`, `runtime/lua/*`, and native DLL/SO binaries,
    and writes a compact `.pob2_commit` marker when a commit SHA is known.
    """
    if not (repo_dir / "src" / "HeadlessWrapper.lua").is_file():
        raise RuntimeError(
            f"Refusing to slim {repo_dir}: missing src/HeadlessWrapper.lua"
        )

    resolved_commit = (
        (commit.strip() if isinstance(commit, str) and commit.strip() else None)
        or _read_git_head_commit(repo_dir)
        or _read_commit_marker(repo_dir / POB2_COMMIT_MARKER_FILENAME)
        or _read_json_commit(repo_dir.parent / "manifest.json")
        or _read_json_commit(repo_dir / "poe2brain_engine_manifest.json")
    )

    dirs_removed = 0
    files_removed = 0
    bytes_freed = 0

    def _remove_dir(target: Path) -> None:
        nonlocal dirs_removed, files_removed, bytes_freed
        if not target.exists() or target.is_symlink():
            return
        if not target.is_dir():
            return
        f_cnt, b_cnt = _dir_usage(target)
        shutil.rmtree(target)
        dirs_removed += 1
        files_removed += f_cnt
        bytes_freed += b_cnt

    def _remove_file(target: Path) -> None:
        nonlocal files_removed, bytes_freed
        if not target.is_file() or target.is_symlink():
            return
        try:
            size = target.stat().st_size
        except OSError:
            size = 0
        target.unlink(missing_ok=True)
        files_removed += 1
        bytes_freed += size

    for top_dir in sorted(_SLIM_TOP_DIRS):
        _remove_dir(repo_dir / top_dir)
    for top_file in sorted(_SLIM_TOP_FILES):
        _remove_file(repo_dir / top_file)

    src_dir = repo_dir / "src"
    for sub in sorted(_SLIM_SRC_SUBDIRS):
        _remove_dir(src_dir / sub)

    tree_data_dir = src_dir / "TreeData"
    if tree_data_dir.is_dir():
        for version_dir in sorted(tree_data_dir.iterdir()):
            if not version_dir.is_dir() or version_dir.is_symlink():
                continue
            for child in sorted(version_dir.iterdir()):
                if child.is_dir() and not child.is_symlink():
                    if child.name.lower().startswith("assets"):
                        _remove_dir(child)

    for root, dirs, filenames in os.walk(repo_dir, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
        root_p = Path(root)
        for fn in filenames:
            low = fn.lower()
            if any(low.endswith(sfx) for sfx in _SLIM_COMPOUND_SUFFIXES) or (
                Path(low).suffix in _SLIM_MEDIA_SUFFIXES
            ):
                _remove_file(root_p / fn)

    if resolved_commit:
        _write_commit_marker(repo_dir, resolved_commit, slim=True)

    return {
        "dirs_removed": dirs_removed,
        "files_removed": files_removed,
        "bytes_freed": bytes_freed,
    }


def _verify_headless_pob2_smoke(paths: Pob2RuntimePaths) -> bool:
    if not paths.is_ready or not (paths.src_dir / "HeadlessWrapper.lua").is_file():
        return False
    if os.name == "nt":
        return _smoke_test_windows_runtime(paths)
    return _smoke_test_posix_runtime(paths)


def _apply_slim_after_verify(paths: Pob2RuntimePaths) -> dict[str, int]:
    if not _verify_headless_pob2_smoke(paths):
        raise RuntimeError(
            f"Headless PoB2 runtime smoke test failed before --slim strip at {paths.root_dir}"
        )
    repo_resolved = paths.repo_dir.resolve()
    root_resolved = paths.root_dir.resolve()
    if repo_resolved != root_resolved and root_resolved not in repo_resolved.parents:
        raise RuntimeError(
            f"Refusing to slim PoB2 repo outside cache root: {paths.repo_dir}"
        )
    commit_sha = read_pob2_manifest_commit(paths) or expected_pob2_ref()
    stats = slim_pob2_tree(paths.repo_dir, commit=commit_sha)
    if not _verify_headless_pob2_smoke(paths):
        raise RuntimeError(
            f"Headless PoB2 runtime smoke test failed after --slim strip at {paths.root_dir}"
        )
    manifest_path = paths.root_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        if isinstance(manifest, dict):
            manifest.setdefault("pob2_commit", commit_sha)
            manifest["slim"] = True
            manifest["slim_bytes_freed"] = int(stats["bytes_freed"])
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return stats


def bootstrap_pob2_runtime(
    *,
    pob2_dir: Path | None = None,
    pob2_app_dir: Path | None = None,
    force: bool = False,
    timeout: float = 240.0,
    cn: bool | None = None,
    mirror: str | None = None,
    slim: bool = False,
) -> Pob2RuntimePaths:
    """Provision the headless PathOfBuilding-PoE2 runtime on Windows, macOS, or Linux."""
    if pob2_app_dir is not None:
        set_saved_pob2_app_dir(pob2_app_dir)
    eff_cn = (get_game_realm() == GameRealm.CN) if cn is None else bool(cn)
    paths = get_pob2_paths(pob2_dir)
    commit_match = is_pob2_commit_current(paths)
    if not force and paths.is_ready and commit_match is not False:
        if slim:
            _apply_slim_after_verify(paths)
        return paths

    if os.name == "nt":
        refreshed = _bootstrap_windows(
            paths, force=force, cn=eff_cn, mirror=mirror, pob2_app_dir=pob2_app_dir
        )
        if slim:
            _apply_slim_after_verify(refreshed)
        return refreshed

    use_mirror = eff_cn or bool(mirror or os.environ.get("POE2BRAIN_GITHUB_MIRROR", "").strip())
    if BOOTSTRAP_SCRIPT_PATH.is_file() and not use_mirror:
        env = os.environ.copy()
        env["POE2BRAIN_POB2_DIR"] = str(paths.root_dir)
        env["POE2BRAIN_POB2_REF"] = expected_pob2_ref()
        if pob2_dir is not None:
            env["POE2BRAIN_CACHE_DIR"] = str(pob2_dir.parent)
        args = ["bash", str(BOOTSTRAP_SCRIPT_PATH)]
        if force:
            args.append("--force")
        proc = subprocess.run(
            args,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        refreshed = get_pob2_paths(pob2_dir)
        if proc.returncode != 0 or not refreshed.is_ready:
            detail = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(f"bootstrap_pob2.sh failed (rc={proc.returncode}): {detail}")
        if slim:
            _apply_slim_after_verify(refreshed)
        return refreshed

    refreshed = _bootstrap_posix_python(
        paths, force=force, timeout=timeout, cn=eff_cn, mirror=mirror
    )
    if slim:
        _apply_slim_after_verify(refreshed)
    return refreshed
