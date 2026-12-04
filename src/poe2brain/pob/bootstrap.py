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

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

import httpx

from poe2brain.config import (
    LUAJIT_COMMIT,
    LUAUTF8_VERSION,
    POB2_PINNED_COMMIT,
    POE2_PATCH,
    REPO_ROOT,
    USER_AGENT,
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


def expected_pob2_ref() -> str:
    return os.environ.get("POE2BRAIN_POB2_REF", POB2_PINNED_COMMIT).strip() or POB2_PINNED_COMMIT


def read_pob2_manifest_commit(paths: Pob2RuntimePaths | None = None) -> str | None:
    target = paths if paths is not None else get_pob2_paths()
    manifest_path = target.root_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw = str(data.get("pob2_commit") or data.get("pob2_ref") or "").strip()
    return raw or None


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


_OWN_GH_RELEASE_RE = "https://github.com/lifan-builds/poe2brain/releases/download/"


def _gitcode_release_asset_url(raw_url: str) -> str | None:
    if not raw_url.startswith(_OWN_GH_RELEASE_RE):
        return None
    tail = raw_url[len(_OWN_GH_RELEASE_RE) :]
    parts = tail.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    tag, asset = parts
    return f"https://gitcode.com/lifan-builds/poe2brain/releases/download/{tag}/{asset}"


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

    if explicit:
        urls.append(_prefixed(explicit))
        if gitcode_url:
            urls.append(gitcode_url)
        urls.append(raw_url)
    elif cn:
        if gitcode_url:
            urls.append(gitcode_url)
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
) -> str:
    """Download a GitHub archive with automatic mirror fallback on network errors."""
    candidates = _candidate_github_urls(raw_url, cn=cn, mirror=mirror)
    errors: list[str] = []
    # Fail fast on blocked/blackholed hosts (e.g. github.com in mainland CN) so
    # mirror fallback kicks in quickly instead of hanging an AI shell for 180s.
    http_timeout = httpx.Timeout(
        connect=min(12.0, timeout),
        read=min(30.0, timeout),
        write=min(15.0, timeout),
        pool=min(15.0, timeout),
    )
    with httpx.Client(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=http_timeout,
    ) as client:
        for url in candidates:
            try:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    with dest_path.open("wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=131072):
                            fh.write(chunk)
                return url
            except Exception as exc:
                errors.append(f"{url} -> {exc}")
                if dest_path.exists():
                    dest_path.unlink(missing_ok=True)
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


def _download_pob2_archive(
    dest_repo_dir: Path,
    ref: str,
    *,
    cn: bool = False,
    mirror: str | None = None,
) -> str:
    url = f"{POB2_UPSTREAM_REPO}/archive/{ref}.zip"
    dest_repo_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f".{dest_repo_dir.name}.stage.",
        dir=dest_repo_dir.parent,
    ) as td:
        zip_path = Path(td) / "pob2.zip"
        used_url = _download_with_mirror_fallback(
            url, zip_path, cn=cn, mirror=mirror, timeout=180.0
        )

        extract_root = Path(td) / "extracted"
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(extract_root)

        top_dirs = [p for p in extract_root.iterdir() if p.is_dir()]
        if not top_dirs:
            raise RuntimeError(
                f"Downloaded PoB2 archive from {used_url} contained no root directory"
            )
        src_root = top_dirs[0]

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
        reused = False
        if not force and not drift:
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


def bootstrap_pob2_runtime(
    *,
    pob2_dir: Path | None = None,
    pob2_app_dir: Path | None = None,
    force: bool = False,
    timeout: float = 240.0,
    cn: bool | None = None,
    mirror: str | None = None,
) -> Pob2RuntimePaths:
    """Provision the headless PathOfBuilding-PoE2 runtime on Windows, macOS, or Linux."""
    if pob2_app_dir is not None:
        set_saved_pob2_app_dir(pob2_app_dir)
    eff_cn = (get_game_realm() == "cn") if cn is None else bool(cn)
    paths = get_pob2_paths(pob2_dir)
    commit_match = is_pob2_commit_current(paths)
    if not force and paths.is_ready and commit_match is not False:
        return paths

    if os.name == "nt":
        return _bootstrap_windows(
            paths, force=force, cn=eff_cn, mirror=mirror, pob2_app_dir=pob2_app_dir
        )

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
        return refreshed

    return _bootstrap_posix_python(paths, force=force, timeout=timeout, cn=eff_cn, mirror=mirror)
