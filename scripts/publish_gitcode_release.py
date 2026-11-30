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
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from poe2brain.config import USER_AGENT

GITCODE_API_BASE = "https://api.gitcode.com/api/v5"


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
    get_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases/tags/{enc_tag}"
    probe = client.get(get_url, params={"access_token": token})
    if probe.status_code == 200:
        patch_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases/{enc_tag}"
        resp = client.patch(
            patch_url,
            params={"access_token": token},
            json={
                "tag_name": tag,
                "name": title,
                "body": notes,
                "prerelease": prerelease,
            },
        )
        resp.raise_for_status()
        return dict(resp.json())

    create_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases"
    resp = client.post(
        create_url,
        params={"access_token": token},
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


def upload_gitcode_asset(
    client: httpx.Client,
    *,
    owner: str,
    repo: str,
    token: str,
    tag: str,
    file_path: Path,
) -> str:
    enc_tag = quote(tag, safe="")
    meta_url = f"{GITCODE_API_BASE}/repos/{owner}/{repo}/releases/{enc_tag}/upload_url"
    meta_resp = client.get(
        meta_url,
        params={"access_token": token, "file_name": file_path.name},
    )
    meta_resp.raise_for_status()
    meta = meta_resp.json()
    put_url = str(meta.get("url") or "").strip()
    put_headers = {str(k): str(v) for k, v in (meta.get("headers") or {}).items()}
    if not put_url:
        raise RuntimeError(f"GitCode upload_url returned empty URL for {file_path.name}")

    payload = file_path.read_bytes()
    put_resp = client.put(put_url, content=payload, headers=put_headers, timeout=180.0)
    put_resp.raise_for_status()
    return f"https://gitcode.com/{owner}/{repo}/-/releases/{tag}/downloads/{file_path.name}"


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
) -> list[str]:
    uploaded_urls: list[str] = []
    with httpx.Client(
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "PRIVATE-TOKEN": token,
        },
        follow_redirects=True,
        timeout=60.0,
    ) as client:
        try:
            ensure_gitcode_release(
                client,
                owner=owner,
                repo=repo,
                token=token,
                tag=tag,
                title=title,
                notes=notes,
                target_commitish=target_commitish,
                prerelease=prerelease,
            )
            for fp in files:
                if not fp.is_file():
                    continue
                dl_url = upload_gitcode_asset(
                    client,
                    owner=owner,
                    repo=repo,
                    token=token,
                    tag=tag,
                    file_path=fp,
                )
                uploaded_urls.append(dl_url)
                print(f"[gitcode_release] Uploaded {fp.name} -> {dl_url}")
        except httpx.HTTPStatusError as exc:
            if allow_permission_skip and exc.response.status_code in {401, 403}:
                print(
                    f"::warning::GITCODE_TOKEN returned HTTP {exc.response.status_code} on "
                    "GitCode Releases API (enable 'projects/releases' scope on GitCode PAT "
                    "to mirror release attachments); continuing with GitHub Release."
                )
                return uploaded_urls
            raise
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
