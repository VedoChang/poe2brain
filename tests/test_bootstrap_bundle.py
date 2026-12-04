# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline tests for pre-bundled PoB2 engine packaging, zero-GitHub CN bootstrap, and hardening."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import zipfile
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from poe2brain import __version__
from poe2brain.config import POB2_PINNED_COMMIT, POE2_PATCH, GameRealm, set_game_realm
from poe2brain.pob import bootstrap as boot

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_SCRIPT_PATH = REPO_ROOT / "scripts" / "package_pob2_engine.py"
RELEASE_YML_PATH = REPO_ROOT / ".github" / "workflows" / "release.yml"


def _load_packager_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("package_pob2_engine", PACKAGE_SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _create_fake_pob2_dir(root: Path, *, include_headless: bool = True) -> Path:
    """Create a realistic fake PathOfBuilding-PoE2 source directory with junk + runtime files."""
    files: dict[str, bytes] = {
        "src/Data/Gems.lua": b"return { gems = true }\n",
        "src/Modules/CalcOffence.lua": b"return {}\n",
        "src/TreeData/0_5/tree.json": b'{"nodes":{}}\n',
        "src/TreeData/0_5/tree.lua": b"return {}\n",
        "runtime/lua/dkjson.lua": b"return {}\n",
        "runtime/lua/sha1/init.lua": b"return {}\n",
        "runtime/lua51.dll": b"MZ_LUA51",
        "runtime/lua-utf8.dll": b"MZ_UTF8",
        "runtime/zlib1.dll": b"MZ_ZLIB",
        "manifest.xml": b"<PoBVersion/>\n",
        "LICENSE.md": b"MIT License\n",
        # Stripped junk directories & media/art assets:
        ".git/config": b"[core]\n",
        ".github/workflows/ci.yml": b"name: ci\n",
        "spec/Spec_spec.lua": b"-- test\n",
        "docs/README.md": b"# docs\n",
        "tests/unit.lua": b"-- unit\n",
        "src/Assets/icon.png": b"\x89PNG\r\n",
        "src/Export/Bases/bow.txt": b"export base\n",
        "src/TreeData/0_5/ascendancy-background_1500_1500_BC7.dds.zst": b"ZST_TEXTURE" * 100,
        "src/TreeData/0_5/node_frame.png": b"\x89PNG\r\n",
        "src/Data/Skills/gem-icons_64_64_BC1.dds.zst": b"ZST_GEM",
        "runtime/SimpleGraphic/gui.dll": b"MZ_GUI",
        "runtime/Update.exe": b"MZ_EXE",
        "runtime-win32.zip": b"PK_JUNK",
        "README.md": b"# PoB2\n",
        "CHANGELOG.md": b"# Changes\n",
    }
    if include_headless:
        files["src/HeadlessWrapper.lua"] = b"-- headless wrapper\n"

    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return root


def test_package_pob2_engine_deterministic_and_strips_junk(tmp_path: Path) -> None:
    pkg = _load_packager_module()
    fake_src = _create_fake_pob2_dir(tmp_path / "PathOfBuilding-PoE2")

    out_a = tmp_path / "out_a"
    out_b = tmp_path / "out_b"

    res_a = pkg.package_pob2_engine(out_dir=out_a, commit=POB2_PINNED_COMMIT, from_dir=fake_src)
    # Perturb file mtimes between builds to guarantee timestamps do not affect archive hash.
    os.utime(fake_src / "src" / "HeadlessWrapper.lua", (1_700_000_000, 1_700_000_000))
    os.utime(fake_src / "runtime" / "lua51.dll", (1_710_000_000, 1_710_000_000))
    res_b = pkg.package_pob2_engine(out_dir=out_b, commit=POB2_PINNED_COMMIT, from_dir=fake_src)

    zip_a = out_a / "pob2-engine.zip"
    zip_b = out_b / "pob2-engine.zip"
    sha_a = out_a / "pob2-engine.sha256"
    sha_b = out_b / "pob2-engine.sha256"

    assert zip_a.read_bytes() == zip_b.read_bytes()
    assert res_a["sha256"] == res_b["sha256"]
    assert sha_a.read_text(encoding="utf-8") == f"{res_a['sha256']}  pob2-engine.zip\n"
    assert sha_a.read_text(encoding="utf-8") == sha_b.read_text(encoding="utf-8")

    with zipfile.ZipFile(zip_a, "r") as zf:
        names = zf.namelist()
        assert names == sorted(names)
        for info in zf.infolist():
            assert info.date_time == (2026, 1, 1, 0, 0, 0)

        # Kept runtime files
        expected_kept = {
            "PathOfBuilding-PoE2/LICENSE.md",
            "PathOfBuilding-PoE2/manifest.xml",
            "PathOfBuilding-PoE2/poe2brain_engine_manifest.json",
            "PathOfBuilding-PoE2/runtime/lua-utf8.dll",
            "PathOfBuilding-PoE2/runtime/lua/dkjson.lua",
            "PathOfBuilding-PoE2/runtime/lua/sha1/init.lua",
            "PathOfBuilding-PoE2/runtime/lua51.dll",
            "PathOfBuilding-PoE2/runtime/zlib1.dll",
            "PathOfBuilding-PoE2/src/Data/Gems.lua",
            "PathOfBuilding-PoE2/src/HeadlessWrapper.lua",
            "PathOfBuilding-PoE2/src/Modules/CalcOffence.lua",
            "PathOfBuilding-PoE2/src/TreeData/0_5/tree.json",
            "PathOfBuilding-PoE2/src/TreeData/0_5/tree.lua",
        }
        assert set(names) == expected_kept

        manifest = json.loads(
            zf.read("PathOfBuilding-PoE2/poe2brain_engine_manifest.json").decode("utf-8")
        )
        assert manifest == {
            "built_by": "scripts/package_pob2_engine.py",
            "file_count": len(expected_kept) - 1,
            "pob2_commit": POB2_PINNED_COMMIT,
            "poe2_patch": POE2_PATCH,
        }

    # CLI --verify-only succeeds on valid bundle and fails on tampered bundle.
    assert pkg.main(["--out-dir", str(out_a), "--verify-only"]) == 0
    zip_a.write_bytes(zip_a.read_bytes() + b"tampered")
    assert pkg.main(["--out-dir", str(out_a), "--verify-only"]) == 1


def test_package_pob2_engine_enforces_size_cap_and_required_files(tmp_path: Path) -> None:
    pkg = _load_packager_module()
    assert pkg.MAX_BUNDLE_BYTES == 50 * 1024 * 1024

    # 1) Hard size-cap enforcement
    big_src = _create_fake_pob2_dir(tmp_path / "big_pob2")
    (big_src / "src" / "Data" / "incompressible.lua").write_bytes(os.urandom(8192))
    cap_out = tmp_path / "cap_out"
    with pytest.raises(ValueError, match="exceeding hard cap"):
        pkg.package_pob2_engine(out_dir=cap_out, from_dir=big_src, max_bytes=1024)
    assert not (cap_out / "pob2-engine.zip").exists()
    assert not (cap_out / "pob2-engine.sha256").exists()
    assert not list(cap_out.glob("*.staging"))

    rc_cap = pkg.main(
        ["--from-dir", str(big_src), "--out-dir", str(cap_out), "--max-bytes", "1024"]
    )
    assert rc_cap == 1

    # 2) Missing src/HeadlessWrapper.lua fails cleanly
    broken_src = _create_fake_pob2_dir(tmp_path / "broken_pob2", include_headless=False)
    broken_out = tmp_path / "broken_out"
    with pytest.raises(ValueError, match="src/HeadlessWrapper.lua"):
        pkg.package_pob2_engine(out_dir=broken_out, from_dir=broken_src)
    assert pkg.main(["--from-dir", str(broken_src), "--out-dir", str(broken_out)]) == 1


def test_cn_bundle_url_ordering_and_zero_github_requests(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_GITHUB_MIRROR", raising=False)

    expected_gc = (
        f"https://gitcode.com/lifan-builds/poe2brain/releases/download/v{__version__}/pob2-engine.zip"
    )
    expected_gh = (
        f"https://github.com/lifan-builds/poe2brain/releases/download/v{__version__}/pob2-engine.zip"
    )

    cn_urls = boot._pob2_engine_bundle_urls(__version__, cn=True)
    assert cn_urls[0] == expected_gc
    assert cn_urls[-1] == expected_gh

    # GameRealm.CN automatically activates GitCode-first ordering when cn=None.
    set_game_realm(GameRealm.CN)
    realm_urls = boot._pob2_engine_bundle_urls(__version__)
    assert realm_urls[0] == expected_gc

    # Global ordering tries GitHub Release first, then GitCode Release.
    global_urls = boot._pob2_engine_bundle_urls(__version__, cn=False)
    assert global_urls[0] == expected_gh
    assert global_urls[1] == expected_gc

    # End-to-end CN archive download from GitCode must make ZERO GitHub requests.
    pkg = _load_packager_module()
    fake_src = _create_fake_pob2_dir(tmp_path / "fake_pob2")
    assets_dir = tmp_path / "assets"
    pkg.package_pob2_engine(out_dir=assets_dir, commit=POB2_PINNED_COMMIT, from_dir=fake_src)
    bundle_bytes = (assets_dir / "pob2-engine.zip").read_bytes()
    sha_text = (assets_dir / "pob2-engine.sha256").read_text(encoding="utf-8")

    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        seen_urls.append(url)
        assert "github.com" not in url, f"CN bundle download leaked request to GitHub: {url}"
        if url.endswith("/pob2-engine.sha256"):
            return httpx.Response(200, text=sha_text)
        if url.endswith("/pob2-engine.zip"):
            return httpx.Response(200, content=bundle_bytes)
        return httpx.Response(404)

    dest_repo = tmp_path / "runtime" / "PathOfBuilding-PoE2"
    used = boot._download_pob2_archive(
        dest_repo,
        POB2_PINNED_COMMIT,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _s: None,
    )
    assert used == expected_gc
    assert (dest_repo / "src" / "HeadlessWrapper.lua").is_file()
    assert (dest_repo / "runtime" / "lua51.dll").is_file()
    assert len(seen_urls) == 2
    assert all(u.startswith("https://gitcode.com/") for u in seen_urls)


def test_sha256_verification_pass_tamper_rejection_and_sibling_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("POE2BRAIN_GITHUB_MIRROR", raising=False)
    good_payload = b"valid-pob2-archive-payload"
    bad_payload = b"corrupted-or-tampered-bytes"
    good_sha = hashlib.sha256(good_payload).hexdigest()

    # 1) Direct expected_sha256 pass
    dest_ok = tmp_path / "ok.zip"
    used_ok = boot._download_with_mirror_fallback(
        "https://mirror1.example/ok.zip",
        dest_ok,
        candidate_urls=["https://mirror1.example/ok.zip"],
        expected_sha256=good_sha.upper(),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=good_payload)),
        sleep_fn=lambda _s: None,
    )
    assert used_ok == "https://mirror1.example/ok.zip"
    assert dest_ok.read_bytes() == good_payload
    assert not dest_ok.with_name(f".{dest_ok.name}.staging").exists()

    # 2) Tampered mirror 1 rejected -> falls back cleanly to valid mirror 2
    dest_fb = tmp_path / "fallback.zip"
    seen: list[str] = []

    def tamper_then_good(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if "mirror1" in str(req.url):
            return httpx.Response(200, content=bad_payload)
        return httpx.Response(200, content=good_payload)

    used_fb = boot._download_with_mirror_fallback(
        "https://mirror1.example/fallback.zip",
        dest_fb,
        candidate_urls=[
            "https://mirror1.example/fallback.zip",
            "https://mirror2.example/fallback.zip",
        ],
        expected_sha256=good_sha,
        transport=httpx.MockTransport(tamper_then_good),
        sleep_fn=lambda _s: None,
    )
    assert used_fb == "https://mirror2.example/fallback.zip"
    assert dest_fb.read_bytes() == good_payload
    assert len(seen) == 2

    # 3) All mirrors tampered -> raises RuntimeError, preserves existing dest, leaves no .staging
    dest_keep = tmp_path / "keep.zip"
    dest_keep.write_bytes(b"original-good-file")
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        boot._download_with_mirror_fallback(
            "https://mirror1.example/keep.zip",
            dest_keep,
            candidate_urls=["https://mirror1.example/keep.zip"],
            expected_sha256=good_sha,
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=bad_payload)),
            sleep_fn=lambda _s: None,
        )
    assert dest_keep.read_bytes() == b"original-good-file"
    assert not dest_keep.with_name(f".{dest_keep.name}.staging").exists()

    # 4) Sibling pob2-engine.sha256 tamper rejection falls back from GitCode to next mirror
    pkg = _load_packager_module()
    fake_src = _create_fake_pob2_dir(tmp_path / "src_for_sibling")
    assets_dir = tmp_path / "sibling_assets"
    pkg.package_pob2_engine(out_dir=assets_dir, commit=POB2_PINNED_COMMIT, from_dir=fake_src)
    valid_zip = (assets_dir / "pob2-engine.zip").read_bytes()
    valid_sha_text = (assets_dir / "pob2-engine.sha256").read_text(encoding="utf-8")

    sibling_seen: list[str] = []

    def sibling_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        sibling_seen.append(url)
        if url.endswith(".sha256"):
            return httpx.Response(200, text=valid_sha_text)
        if url.startswith("https://gitcode.com/"):
            return httpx.Response(200, content=b"tampered-zip-payload")
        return httpx.Response(200, content=valid_zip)

    dest_repo = tmp_path / "sibling_runtime" / "PathOfBuilding-PoE2"
    used_sibling = boot._download_pob2_archive(
        dest_repo,
        POB2_PINNED_COMMIT,
        cn=True,
        transport=httpx.MockTransport(sibling_handler),
        sleep_fn=lambda _s: None,
    )
    assert not used_sibling.startswith("https://gitcode.com/")
    assert (dest_repo / "src" / "HeadlessWrapper.lua").is_file()
    assert any(u.startswith("https://gitcode.com/") and u.endswith(".zip") for u in sibling_seen)


def test_download_http_429_503_retry_after_and_mirror_fallback(tmp_path: Path) -> None:
    # 1) 429 (Retry-After: 3) -> 503 (Retry-After: 99, capped at 10.0) -> 200 on same mirror
    sleeps: list[float] = []
    attempts = {"count": 0}

    def retry_then_ok(_req: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        if attempts["count"] == 2:
            return httpx.Response(503, headers={"Retry-After": "99"})
        return httpx.Response(200, content=b"recovered-after-backoff")

    out_1 = tmp_path / "retry_ok.zip"
    used_1 = boot._download_with_mirror_fallback(
        "https://m1.example/a.zip",
        out_1,
        candidate_urls=["https://m1.example/a.zip", "https://m2.example/a.zip"],
        transport=httpx.MockTransport(retry_then_ok),
        sleep_fn=sleeps.append,
        max_retries_per_url=2,
        max_retry_after=10.0,
    )
    assert used_1 == "https://m1.example/a.zip"
    assert out_1.read_bytes() == b"recovered-after-backoff"
    assert sleeps == [3.0, 10.0]

    # 2) 429 exhausted on mirror 1 -> falls through to mirror 2
    sleeps_fb: list[float] = []
    seen_hosts: list[str] = []

    def always_429_on_m1(req: httpx.Request) -> httpx.Response:
        seen_hosts.append(req.url.host)
        if req.url.host == "m1.example":
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, content=b"from-m2")

    out_2 = tmp_path / "retry_fb.zip"
    used_2 = boot._download_with_mirror_fallback(
        "https://m1.example/b.zip",
        out_2,
        candidate_urls=["https://m1.example/b.zip", "https://m2.example/b.zip"],
        transport=httpx.MockTransport(always_429_on_m1),
        sleep_fn=sleeps_fb.append,
        max_retries_per_url=2,
        max_retry_after=10.0,
    )
    assert used_2 == "https://m2.example/b.zip"
    assert out_2.read_bytes() == b"from-m2"
    assert sleeps_fb == [2.0, 2.0]
    assert seen_hosts == ["m1.example", "m1.example", "m1.example", "m2.example"]


def test_download_atomic_staging_range_resume_and_idle_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    full_payload = b"0123456789" * 64
    split_at = 200
    full_sha = hashlib.sha256(full_payload).hexdigest()

    dest_path = tmp_path / "resumed.zip"
    staging_path = tmp_path / ".resumed.zip.staging"

    replace_calls: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def spy_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        src_p = Path(src)
        dst_p = Path(dst)
        assert src_p == staging_path
        assert dst_p == dest_path
        assert not dest_path.exists()
        replace_calls.append((src_p, dst_p))
        real_replace(src, dst)

    monkeypatch.setattr(boot.os, "replace", spy_replace)

    captured_timeouts: list[httpx.Timeout] = []
    range_headers: list[str | None] = []
    stream_attempt = {"n": 0}

    class _InterruptibleResp:
        def __init__(
            self,
            status_code: int,
            headers: dict[str, str],
            chunks: list[bytes],
            fail: bool,
        ) -> None:
            self.status_code = status_code
            self.headers = headers
            self._chunks = chunks
            self._fail = fail

        def __enter__(self) -> _InterruptibleResp:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self, chunk_size: int = 131072):
            yield from self._chunks
            if self._fail:
                raise httpx.ReadError("simulated mid-stream weak-network drop")

    class _ResumeClient:
        def __init__(self, *, headers=None, follow_redirects=True, timeout=None):
            captured_timeouts.append(timeout)

        def __enter__(self) -> _ResumeClient:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def stream(self, method: str, url: str, headers: dict[str, str] | None = None):
            assert method == "GET"
            stream_attempt["n"] += 1
            rng = headers.get("Range") if headers else None
            range_headers.append(rng)
            if stream_attempt["n"] == 1:
                assert rng is None
                return _InterruptibleResp(200, {}, [full_payload[:split_at]], fail=True)
            assert rng == f"bytes={split_at}-"
            # Dest must still not exist while partial bytes live in .staging.
            assert not dest_path.exists()
            assert staging_path.stat().st_size == split_at
            return _InterruptibleResp(
                206,
                {"Content-Range": f"bytes {split_at}-{len(full_payload) - 1}/{len(full_payload)}"},
                [full_payload[split_at:]],
                fail=False,
            )

    monkeypatch.setattr(boot.httpx, "Client", _ResumeClient)
    sleeps: list[float] = []

    used = boot._download_with_mirror_fallback(
        "https://gitcode.com/lifan-builds/poe2brain/releases/download/v0.3.1/pob2-engine.zip",
        dest_path,
        candidate_urls=[
            "https://gitcode.com/lifan-builds/poe2brain/releases/download/v0.3.1/pob2-engine.zip"
        ],
        expected_sha256=full_sha,
        sleep_fn=sleeps.append,
    )
    assert used.startswith("https://gitcode.com/")
    assert dest_path.read_bytes() == full_payload
    assert not staging_path.exists()
    assert len(replace_calls) == 1
    assert range_headers == [None, f"bytes={split_at}-"]
    assert sleeps == [1.0]

    # Verify hardened idle-read timeout profile
    assert len(captured_timeouts) == 1
    t = captured_timeouts[0]
    assert t.connect == 12.0
    assert t.read == 25.0
    assert t.write == 15.0
    assert t.pool == 15.0


def test_release_workflow_routes_bundle_only_to_github_and_gitcode() -> None:
    text = RELEASE_YML_PATH.read_text(encoding="utf-8")

    # Split into `release:` and `publish-pypi:` job sections cleanly without external YAML deps.
    m_release = re.search(r"^  release:\n(.*?)(?=^  publish-pypi:\n)", text, re.S | re.M)
    m_pypi = re.search(r"^  publish-pypi:\n(.*)$", text, re.S | re.M)
    assert m_release is not None and m_pypi is not None
    release_job = m_release.group(1)
    pypi_job = m_pypi.group(1)

    # Split release job into named steps in order.
    step_matches = list(re.finditer(r"^      - name: (.+)\n", release_job, re.M))
    steps: list[tuple[str, str]] = []
    for idx, m in enumerate(step_matches):
        start = m.end()
        end = step_matches[idx + 1].start() if idx + 1 < len(step_matches) else len(release_job)
        steps.append((m.group(1).strip(), release_job[start:end]))

    step_names = [name for name, _ in steps]
    step_map = dict(steps)

    build_idx = step_names.index("Build wheel and sdist")
    smoke_idx = next(i for i, n in enumerate(step_names) if "Smoke-test isolated wheel" in n)
    pkg_idx = next(
        i for i, (_, body) in enumerate(steps) if "scripts/package_pob2_engine.py" in body
    )
    upload_idx = step_names.index("Upload dist artifacts")
    publish_rel_idx = step_names.index("Create or update GitHub Release & CN GitCode Mirror")

    # Order: build -> smoke test -> package PoB2 engine bundle -> upload dist -> release
    assert build_idx < smoke_idx < pkg_idx < upload_idx < publish_rel_idx

    pkg_body = steps[pkg_idx][1]
    assert "uv run python scripts/package_pob2_engine.py --out-dir release-assets" in pkg_body

    # Upload dist artifacts MUST contain dist/ ONLY (never release-assets) so PyPI stays clean.
    upload_body = step_map["Upload dist artifacts"]
    assert "name: python-package-distributions" in upload_body
    assert re.search(r"^\s*path:\s*dist/\s*$", upload_body, re.M) is not None
    assert "release-assets" not in upload_body
    assert "pob2-engine" not in upload_body

    # GitHub Release AND GitCode Release BOTH receive `dist/* release-assets/*`.
    rel_body = step_map["Create or update GitHub Release & CN GitCode Mirror"]
    assert 'gh release upload "${RELEASE_TAG}" dist/* release-assets/* --clobber' in rel_body
    assert 'gh release create "${RELEASE_TAG}" dist/* release-assets/*' in rel_body
    assert "scripts/publish_gitcode_release.py" in rel_body
    gc_section = rel_body.split("scripts/publish_gitcode_release.py", 1)[1]
    assert "dist/* release-assets/*" in gc_section

    # publish-pypi downloads ONLY python-package-distributions -> dist/ and never touches bundles.
    assert "name: python-package-distributions" in pypi_job
    assert re.search(r"^\s*path:\s*dist/\s*$", pypi_job, re.M) is not None
    assert "release-assets" not in pypi_job
    assert "pob2-engine" not in pypi_job
