# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Package a stripped, deterministic PathOfBuilding-PoE2 runtime bundle for Releases.

Produces `pob2-engine.zip` (<= 50 MiB, compatible with GitCode's 51 MB attachment cap)
and `pob2-engine.sha256` (`<hex>  pob2-engine.zip`) inside `--out-dir` (default
`release-assets`). Rebuilds are byte-for-byte deterministic (sorted entries, fixed
timestamp `(2026, 1, 1, 0, 0, 0)`, normalized POSIX permissions).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from poe2brain.config import POB2_PINNED_COMMIT, POE2_PATCH

MAX_BUNDLE_BYTES: int = 50 * 1024 * 1024  # 50 MiB (GitCode 51 MB attachment ceiling)
DETERMINISTIC_ZIP_DATE_TIME: tuple[int, int, int, int, int, int] = (2026, 1, 1, 0, 0, 0)
BUNDLE_FILENAME: str = "pob2-engine.zip"
SHA256_FILENAME: str = "pob2-engine.sha256"
MANIFEST_FILENAME: str = "poe2brain_engine_manifest.json"
ARCHIVE_ROOT_DIR: str = "PathOfBuilding-PoE2"
BUILT_BY: str = "scripts/package_pob2_engine.py"

POB2_UPSTREAM_REPO: str = "https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2"

REQUIRED_RUNTIME_FILES: tuple[str, ...] = (
    "src/HeadlessWrapper.lua",
    "runtime/lua/dkjson.lua",
)

FORBIDDEN_TOP_DIRS: frozenset[str] = frozenset(
    {".git", ".github", "spec", "docs", "tests"}
)

STRIPPED_SRC_SUBDIRS: frozenset[str] = frozenset({"Assets", "Export"})

NON_RUNTIME_MEDIA_SUFFIXES: frozenset[str] = frozenset(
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
        ".mp3",
        ".wav",
        ".ogg",
        ".flac",
        ".mp4",
        ".webm",
        ".avi",
        ".mov",
        ".md",
    }
)

NON_RUNTIME_COMPOUND_SUFFIXES: tuple[str, ...] = (".dds.zst",)

IGNORED_BASENAMES: frozenset[str] = frozenset({".ds_store", "thumbs.db"})

_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def should_include_relpath(rel_posix: str) -> bool:
    """Return True if a PathOfBuilding-PoE2 relative path belongs in the headless bundle."""
    clean = rel_posix.strip("/")
    if not clean:
        return False
    parts = clean.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return False

    name = parts[-1]
    low_name = name.lower()
    if low_name in IGNORED_BASENAMES:
        return False

    top = parts[0]
    if top in FORBIDDEN_TOP_DIRS:
        return False

    if len(parts) == 1:
        return name == "manifest.xml" or name.upper().startswith("LICENSE")

    if top == "src":
        if parts[1] in STRIPPED_SRC_SUBDIRS:
            return False
        if any(low_name.endswith(sfx) for sfx in NON_RUNTIME_COMPOUND_SUFFIXES):
            return False
        if Path(low_name).suffix in NON_RUNTIME_MEDIA_SUFFIXES:
            return False
        return True

    if top == "runtime":
        if parts[1] == "lua":
            if Path(low_name).suffix in NON_RUNTIME_MEDIA_SUFFIXES:
                return False
            return True
        # Keep top-level Windows runtime DLLs needed by win_luajit.py (and transitive CRTs).
        return len(parts) == 2 and low_name.endswith(".dll")

    return False


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(131072)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def parse_sha256_file(sha_path: Path, expected_filename: str = BUNDLE_FILENAME) -> str:
    text = sha_path.read_text(encoding="utf-8")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        digest = parts[0]
        if not _SHA256_HEX_RE.fullmatch(digest):
            continue
        if len(parts) == 2:
            recorded_name = parts[1].lstrip("*").strip()
            if recorded_name != expected_filename:
                raise ValueError(
                    f"Checksum file {sha_path} targets {recorded_name!r}, "
                    f"expected {expected_filename!r}"
                )
        return digest.lower()
    raise ValueError(f"No valid SHA-256 digest found in {sha_path}")


def _write_deterministic_entry(zf: zipfile.ZipFile, arcname: str, payload: bytes) -> None:
    info = zipfile.ZipInfo(filename=arcname, date_time=DETERMINISTIC_ZIP_DATE_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3  # Unix
    info.external_attr = 0o644 << 16
    zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _fetch_upstream_pob2(commit: str, extract_dir: Path) -> Path:
    from poe2brain.pob.bootstrap import _download_with_mirror_fallback

    archive_url = f"{POB2_UPSTREAM_REPO}/archive/{commit}.zip"
    zip_path = extract_dir / "upstream_pob2.zip"
    _download_with_mirror_fallback(archive_url, zip_path, timeout=240.0)

    unpacked = extract_dir / "unpacked"
    unpacked.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(unpacked)
    top_dirs = [p for p in unpacked.iterdir() if p.is_dir()]
    if not top_dirs:
        raise RuntimeError(f"Upstream archive from {archive_url} contained no root directory")
    return top_dirs[0]


def verify_bundle(
    out_dir: Path,
    *,
    max_bytes: int = MAX_BUNDLE_BYTES,
    expected_commit: str | None = None,
) -> dict[str, Any]:
    """Verify `pob2-engine.zip` and `pob2-engine.sha256` inside `out_dir`."""
    zip_path = out_dir / BUNDLE_FILENAME
    sha_path = out_dir / SHA256_FILENAME

    if not zip_path.is_file():
        raise FileNotFoundError(f"Missing bundle archive: {zip_path}")
    if not sha_path.is_file():
        raise FileNotFoundError(f"Missing bundle checksum: {sha_path}")

    size_bytes = zip_path.stat().st_size
    if size_bytes > max_bytes:
        raise ValueError(
            f"{zip_path.name} size {size_bytes} bytes exceeds cap of {max_bytes} bytes"
        )

    recorded_sha = parse_sha256_file(sha_path, expected_filename=BUNDLE_FILENAME)
    actual_sha = compute_sha256(zip_path)
    if actual_sha != recorded_sha:
        raise ValueError(
            f"SHA-256 mismatch for {zip_path.name}: "
            f"recorded={recorded_sha}, actual={actual_sha}"
        )

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            raise ValueError(f"Corrupt zip entry in {zip_path.name}: {bad_member}")

        names = zf.namelist()
        if names != sorted(names):
            raise ValueError(f"Archive entries in {zip_path.name} are not lexicographically sorted")

        name_set = set(names)
        for req in REQUIRED_RUNTIME_FILES:
            expected_arc = f"{ARCHIVE_ROOT_DIR}/{req}"
            if expected_arc not in name_set:
                raise ValueError(f"Missing required runtime file in bundle: {expected_arc}")

        manifest_arc = f"{ARCHIVE_ROOT_DIR}/{MANIFEST_FILENAME}"
        if manifest_arc not in name_set:
            raise ValueError(f"Missing {manifest_arc} inside {zip_path.name}")

        for member in names:
            rel = member.removeprefix(f"{ARCHIVE_ROOT_DIR}/")
            top = rel.split("/", 1)[0]
            if top in FORBIDDEN_TOP_DIRS:
                raise ValueError(f"Forbidden directory entry leaked into bundle: {member}")

        manifest = json.loads(zf.read(manifest_arc).decode("utf-8"))
        for key in ("pob2_commit", "poe2_patch", "built_by", "file_count"):
            if key not in manifest:
                raise ValueError(f"Bundle manifest missing required key {key!r}")
        if expected_commit and str(manifest["pob2_commit"]).lower() != expected_commit.lower():
            raise ValueError(
                f"Bundle manifest commit {manifest['pob2_commit']!r} "
                f"!= expected {expected_commit!r}"
            )

    return {
        "zip_path": str(zip_path),
        "sha256_path": str(sha_path),
        "sha256": actual_sha,
        "size_bytes": size_bytes,
        "manifest": manifest,
    }


def package_pob2_engine(
    *,
    out_dir: Path,
    commit: str = POB2_PINNED_COMMIT,
    poe2_patch: str = POE2_PATCH,
    from_dir: Path | None = None,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> dict[str, Any]:
    """Package a PathOfBuilding-PoE2 directory (or pinned GitHub commit) into `pob2-engine.zip`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / BUNDLE_FILENAME
    sha_path = out_dir / SHA256_FILENAME

    if from_dir is not None:
        source_dir = from_dir.expanduser().resolve()
        if not source_dir.is_dir():
            raise FileNotFoundError(
                f"--from-dir does not exist or is not a directory: {source_dir}"
            )
        return _build_from_source_dir(
            source_dir=source_dir,
            zip_path=zip_path,
            sha_path=sha_path,
            commit=commit,
            poe2_patch=poe2_patch,
            max_bytes=max_bytes,
        )

    with tempfile.TemporaryDirectory(prefix="p2b_pkg_engine_") as td:
        source_dir = _fetch_upstream_pob2(commit, Path(td))
        return _build_from_source_dir(
            source_dir=source_dir,
            zip_path=zip_path,
            sha_path=sha_path,
            commit=commit,
            poe2_patch=poe2_patch,
            max_bytes=max_bytes,
        )


def _build_from_source_dir(
    *,
    source_dir: Path,
    zip_path: Path,
    sha_path: Path,
    commit: str,
    poe2_patch: str,
    max_bytes: int,
) -> dict[str, Any]:
    included: list[tuple[str, Path]] = []
    for path in source_dir.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        rel_posix = path.relative_to(source_dir).as_posix()
        if should_include_relpath(rel_posix):
            included.append((rel_posix, path))

    included.sort(key=lambda pair: pair[0])
    included_set = {rel for rel, _ in included}

    missing = [req for req in REQUIRED_RUNTIME_FILES if req not in included_set]
    if missing:
        raise ValueError(
            f"Source PoB2 tree {source_dir} is missing required runtime file(s): "
            f"{', '.join(missing)}"
        )

    manifest = {
        "built_by": BUILT_BY,
        "file_count": len(included),
        "pob2_commit": commit,
        "poe2_patch": poe2_patch,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")

    entries: list[tuple[str, Path | bytes]] = [
        (f"{ARCHIVE_ROOT_DIR}/{rel}", file_path) for rel, file_path in included
    ]
    entries.append((f"{ARCHIVE_ROOT_DIR}/{MANIFEST_FILENAME}", manifest_bytes))
    entries.sort(key=lambda item: item[0])

    staging_zip = zip_path.with_name(f".{zip_path.name}.staging")
    staging_sha = sha_path.with_name(f".{sha_path.name}.staging")
    try:
        with zipfile.ZipFile(
            staging_zip,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as zf:
            for arcname, source in entries:
                payload = source if isinstance(source, bytes) else source.read_bytes()
                _write_deterministic_entry(zf, arcname, payload)

        size_bytes = staging_zip.stat().st_size
        if size_bytes > max_bytes:
            raise ValueError(
                f"Packaged {BUNDLE_FILENAME} is {size_bytes} bytes "
                f"({size_bytes / (1024 * 1024):.2f} MiB), exceeding hard cap of "
                f"{max_bytes} bytes ({max_bytes / (1024 * 1024):.2f} MiB)"
            )

        digest = compute_sha256(staging_zip)
        staging_sha.write_text(f"{digest}  {BUNDLE_FILENAME}\n", encoding="utf-8")

        os.replace(staging_zip, zip_path)
        os.replace(staging_sha, sha_path)
    except BaseException:
        staging_zip.unlink(missing_ok=True)
        staging_sha.unlink(missing_ok=True)
        raise

    return verify_bundle(zip_path.parent, max_bytes=max_bytes, expected_commit=commit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("release-assets"),
        help="Output directory for pob2-engine.zip and .sha256 (default: release-assets)",
    )
    parser.add_argument(
        "--commit",
        default=POB2_PINNED_COMMIT,
        help="PathOfBuilding-PoE2 commit SHA to package (default: POB2_PINNED_COMMIT)",
    )
    parser.add_argument(
        "--from-dir",
        type=Path,
        default=None,
        help="Package from an existing local PathOfBuilding-PoE2 directory instead of downloading",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=MAX_BUNDLE_BYTES,
        help=f"Maximum allowed zip size in bytes (default: {MAX_BUNDLE_BYTES})",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify existing pob2-engine.zip + pob2-engine.sha256 in --out-dir without rebuilding",
    )
    args = parser.parse_args(argv)

    try:
        if args.verify_only:
            result = verify_bundle(args.out_dir, max_bytes=args.max_bytes)
        else:
            result = package_pob2_engine(
                out_dir=args.out_dir,
                commit=args.commit,
                from_dir=args.from_dir,
                max_bytes=args.max_bytes,
            )
    except Exception as exc:
        print(f"[package_pob2_engine] ERROR: {exc}", file=sys.stderr)
        return 1

    size_mib = result["size_bytes"] / (1024 * 1024)
    print(
        f"[package_pob2_engine] OK: {result['zip_path']} "
        f"({size_mib:.2f} MiB, files={result['manifest']['file_count']}, "
        f"sha256={result['sha256']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
