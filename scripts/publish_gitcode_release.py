#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Publish or update a GitCode Release and upload release attachments (Huawei Cloud OBS).

Mirrors GitHub Release artifacts (`build-index`, `market-data`, `vX.Y.Z` wheels) onto
`https://gitcode.com/lifan-builds/poe2brain/releases` so Mainland China users and
`cn.poe2brain.clifan.com` download directly over domestic CDN without GFW bottlenecks.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from poe2brain.config import USER_AGENT

GITCODE_API_BASE = "https://api.gitcode.com/api/v5"
DEFAULT_VERIFY_POLL_DELAYS: tuple[float, ...] = (1.0, 2.0, 3.0, 4.0, 5.0)


def _api_headers(token: str) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "PRIVATE-TOKEN": token,
    }


def _normalize_sha256(digest: Any) -> str:
    text = str(digest or "").strip().lower()
    if text.startswith("sha256:"):
        text = text[7:]
    return text


def _extract_attach_assets(release: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    by_name: dict[str, list[dict[str, Any]]] = {}
    for asset in release.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        asset_type = asset.get("type")
        if asset_type is not None and asset_type != "attach":
            continue
        if asset_type is None and asset.get("id") is None:
            continue
        name = str(asset.get("name") or "").strip()
        if name:
            by_name.setdefault(name, []).append(asset)
    return by_name


def get_gitcode_release(
    client: httpx.Client,
    *,
    owner: str,
    repo: str,
    token: str,
    tag: str,
) -> dict[str, Any] | None:
    enc_tag = quote(tag, safe="")
    get_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases/tags/{enc_tag}"
    resp = client.get(
        get_url,
        params={"access_token": token},
        headers=_api_headers(token),
    )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return dict(resp.json())


def ensure_gitcode_release(
    client: httpx.Client,
    *,
    owner: str,
    repo: str,
    token: str,
    tag: str,
    title: str,
    notes: str,
    target_commitish: str = "main",
    prerelease: bool = False,
) -> dict[str, Any]:
    enc_tag = quote(tag, safe="")
    existing = get_gitcode_release(
        client,
        owner=owner,
        repo=repo,
        token=token,
        tag=tag,
    )
    if existing is not None:
        patch_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases/{enc_tag}"
        resp = client.patch(
            patch_url,
            params={"access_token": token},
            headers=_api_headers(token),
            json={
                "tag_name": tag,
                "name": title,
                "body": notes,
                "prerelease": prerelease,
            },
        )
        resp.raise_for_status()
        updated = dict(resp.json())
        if "assets" not in updated and "assets" in existing:
            updated["assets"] = existing["assets"]
        return updated

    create_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases"
    resp = client.post(
        create_url,
        params={"access_token": token},
        headers=_api_headers(token),
        json={
            "tag_name": tag,
            "name": title,
            "body": notes,
            "target_commitish": target_commitish,
            "prerelease": prerelease,
            "release_status": "pre" if prerelease else "latest",
        },
    )
    resp.raise_for_status()
    return dict(resp.json())


def delete_gitcode_asset(
    client: httpx.Client,
    *,
    owner: str,
    repo: str,
    token: str,
    tag: str,
    attach_file_id: int | str,
) -> None:
    enc_tag = quote(tag, safe="")
    del_url = (
        f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases/{enc_tag}/attach_files/{attach_file_id}"
    )
    resp = client.delete(
        del_url,
        params={"access_token": token},
        headers=_api_headers(token),
    )
    if resp.status_code == 404:
        return
    resp.raise_for_status()


def upload_gitcode_asset(
    client: httpx.Client,
    *,
    owner: str,
    repo: str,
    token: str,
    tag: str,
    file_path: Path,
    payload: bytes | None = None,
) -> str:
    enc_tag = quote(tag, safe="")
    meta_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases/{enc_tag}/upload_url"
    meta_resp = client.get(
        meta_url,
        params={"access_token": token, "file_name": file_path.name},
        headers=_api_headers(token),
    )
    meta_resp.raise_for_status()
    meta = meta_resp.json()
    put_url = str(meta.get("url") or "").strip()
    put_headers = {str(k): str(v) for k, v in (meta.get("headers") or {}).items()}
    if not put_url:
        raise RuntimeError(f"GitCode upload_url returned empty URL for {file_path.name}")

    body = payload if payload is not None else file_path.read_bytes()
    put_resp = client.put(put_url, content=body, headers=put_headers, timeout=180.0)
    put_resp.raise_for_status()
    return f"https://gitcode.com/{owner}/{repo}/releases/download/{tag}/{file_path.name}"


def verify_gitcode_release_assets(
    client: httpx.Client,
    *,
    owner: str,
    repo: str,
    token: str,
    tag: str,
    expected_files: dict[str, tuple[str, int]],
    poll_delays: tuple[float, ...] = DEFAULT_VERIFY_POLL_DELAYS,
) -> dict[str, dict[str, Any]]:
    last_mismatches: list[str] = []
    for attempt in range(len(poll_delays) + 1):
        release = get_gitcode_release(
            client,
            owner=owner,
            repo=repo,
            token=token,
            tag=tag,
        )
        assets_by_name = _extract_attach_assets(release or {})
        verified: dict[str, dict[str, Any]] = {}
        mismatches: list[str] = []

        for name, (expected_sha, expected_size) in expected_files.items():
            matches = assets_by_name.get(name, [])
            if not matches:
                mismatches.append(f"{name}: missing from release assets")
                continue
            matched_asset = next(
                (
                    asset
                    for asset in matches
                    if _normalize_sha256(asset.get("digest")) == expected_sha
                    and (asset.get("size") is None or int(asset["size"]) == expected_size)
                ),
                None,
            )
            if matched_asset is None:
                actual_digests = [str(a.get("digest") or "<none>") for a in matches]
                actual_sizes = [a.get("size") for a in matches]
                mismatches.append(
                    f"{name}: expected sha256:{expected_sha} ({expected_size} B), "
                    f"got digest={actual_digests} size={actual_sizes}"
                )
            else:
                verified[name] = matched_asset

        if not mismatches:
            return verified

        last_mismatches = mismatches
        if attempt < len(poll_delays):
            delay = poll_delays[attempt]
            if delay > 0:
                time.sleep(delay)

    raise RuntimeError(
        f"GitCode release {tag!r} post-upload asset verification failed: "
        + "; ".join(last_mismatches)
    )


def publish_gitcode_release(
    *,
    owner: str = "lifan-builds",
    repo: str = "poe2brain",
    token: str,
    tag: str,
    title: str,
    notes: str,
    files: list[Path],
    target_commitish: str = "main",
    prerelease: bool = False,
    allow_permission_skip: bool = False,
    client: httpx.Client | None = None,
    verify_poll_delays: tuple[float, ...] = DEFAULT_VERIFY_POLL_DELAYS,
) -> list[str]:
    uploaded_urls: list[str] = []
    owns_client = client is None
    http_client = client or httpx.Client(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=60.0,
    )
    try:
        try:
            release = ensure_gitcode_release(
                http_client,
                owner=owner,
                repo=repo,
                token=token,
                tag=tag,
                title=title,
                notes=notes,
                target_commitish=target_commitish,
                prerelease=prerelease,
            )
            current_release = (
                get_gitcode_release(
                    http_client,
                    owner=owner,
                    repo=repo,
                    token=token,
                    tag=tag,
                )
                or release
            )
            existing_by_name = _extract_attach_assets(current_release)
            expected_files: dict[str, tuple[str, int]] = {}

            for fp in files:
                if not fp.is_file():
                    continue
                payload = fp.read_bytes()
                local_sha = hashlib.sha256(payload).hexdigest()
                expected_files[fp.name] = (local_sha, len(payload))
                existing_matches = existing_by_name.get(fp.name, [])
                dl_url = f"https://gitcode.com/{owner}/{repo}/releases/download/{tag}/{fp.name}"

                if (
                    len(existing_matches) == 1
                    and _normalize_sha256(existing_matches[0].get("digest")) == local_sha
                    and (
                        existing_matches[0].get("size") is None
                        or int(existing_matches[0]["size"]) == len(payload)
                    )
                ):
                    uploaded_urls.append(dl_url)
                    print(
                        f"[gitcode_release] Unchanged {fp.name} "
                        f"(sha256:{local_sha[:12]}), skipping re-upload."
                    )
                    continue

                # GitCode v5 upload_url does not overwrite existing same-named release
                # attachments; remove stale attachment records before uploading.
                for stale in existing_matches:
                    attach_id = stale.get("id")
                    if attach_id is not None:
                        delete_gitcode_asset(
                            http_client,
                            owner=owner,
                            repo=repo,
                            token=token,
                            tag=tag,
                            attach_file_id=attach_id,
                        )
                        print(
                            f"[gitcode_release] Deleted stale {fp.name} "
                            f"(id={attach_id}, digest={stale.get('digest')})"
                        )

                dl_url = upload_gitcode_asset(
                    http_client,
                    owner=owner,
                    repo=repo,
                    token=token,
                    tag=tag,
                    file_path=fp,
                    payload=payload,
                )
                uploaded_urls.append(dl_url)
                print(
                    f"[gitcode_release] Uploaded {fp.name} "
                    f"(sha256:{local_sha[:12]}, {len(payload):,} B) -> {dl_url}"
                )

            if expected_files:
                verified = verify_gitcode_release_assets(
                    http_client,
                    owner=owner,
                    repo=repo,
                    token=token,
                    tag=tag,
                    expected_files=expected_files,
                    poll_delays=verify_poll_delays,
                )
                print(
                    f"[gitcode_release] Verified {len(verified)} asset(s) on {tag} "
                    "(SHA-256 & size match)."
                )
        except httpx.HTTPStatusError as exc:
            if allow_permission_skip and exc.response.status_code in {401, 403}:
                print(
                    f"::warning::GITCODE_TOKEN returned HTTP {exc.response.status_code} on "
                    "GitCode Releases API (enable 'projects/releases' scope on GitCode PAT "
                    "to mirror release attachments); continuing with GitHub Release."
                )
                return uploaded_urls
            raise
    finally:
        if owns_client:
            http_client.close()
    return uploaded_urls


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", default="lifan-builds")
    parser.add_argument("--repo", default="poe2brain")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--notes", default="")
    parser.add_argument("--notes-file", type=Path, default=None)
    parser.add_argument("--target", default="main")
    parser.add_argument("--prerelease", action="store_true")
    parser.add_argument("--skip-if-no-token", action="store_true")
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args()

    token = os.environ.get("GITCODE_TOKEN", "").strip()
    if not token:
        if args.skip_if_no_token:
            print("[gitcode_release] GITCODE_TOKEN unset; skipping CN release upload.")
            return
        print(
            "[gitcode_release] Error: GITCODE_TOKEN environment variable is required.",
            file=sys.stderr,
        )
        sys.exit(1)

    notes = (
        args.notes_file.read_text(encoding="utf-8")
        if args.notes_file is not None and args.notes_file.is_file()
        else args.notes
    )
    publish_gitcode_release(
        owner=args.owner,
        repo=args.repo,
        token=token,
        tag=args.tag,
        title=args.title,
        notes=notes,
        files=list(args.files),
        target_commitish=args.target,
        prerelease=args.prerelease,
        allow_permission_skip=args.skip_if_no_token,
    )


if __name__ == "__main__":
    main()
