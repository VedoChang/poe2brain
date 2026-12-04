# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for GitHub Actions data pipelines, remote market bundles, and CN release mirrors."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from poe2brain.config import REPO_ROOT
from poe2brain.http import Poe2HttpClient
from poe2brain.pob.bootstrap import _candidate_github_urls
from poe2brain.trade.economy import (
    EconomyService,
    export_snapshot_dict,
    load_snapshot_from_dict,
)

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _gz_bytes(payload: dict[str, Any]) -> bytes:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=6, mtime=0) as gz:
        gz.write(raw)
    return buf.getvalue()


def test_gitcode_release_mirror_priority_for_own_releases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POE2BRAIN_GITHUB_MIRROR", raising=False)
    gh_asset = "https://github.com/lifan-builds/poe2brain/releases/download/market-data/manifest.json"
    expected_gc = (
        "https://gitcode.com/lifan-builds/poe2brain/releases/download/market-data/manifest.json"
    )

    cn_urls = _candidate_github_urls(gh_asset, cn=True)
    assert cn_urls[0] == expected_gc
    assert cn_urls[-1] == gh_asset

    global_urls = _candidate_github_urls(gh_asset, cn=False)
    assert global_urls[0] == gh_asset
    assert global_urls[1] == expected_gc


def test_economy_stash_item_overview_and_remote_bundle_sync(tmp_path: Path) -> None:
    scout_refs = [
        {"ApiId": "exalted", "RelativePrice": 1.0},
        {"ApiId": "divine", "RelativePrice": 400.0},
        {"ApiId": "chaos", "RelativePrice": 32.0},
    ]
    scout_items = [
        {
            "ItemId": 101,
            "Name": "Against the Darkness",
            "Text": "Against the Darkness",
            "Type": "Time-Lost Diamond",
            "CategoryApiId": "jewel",
            "CurrentPrice": 1800.0,
        }
    ]
    ninja_currency = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "items": [{"id": "divine", "name": "Divine Orb", "detailsId": "divine-orb"}],
        "lines": [{"id": "divine", "primaryValue": 1.0, "volumePrimaryValue": 12000.0}],
    }
    ninja_charms = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "lines": [
            {
                "id": 366,
                "name": "Rite of Passage",
                "baseType": "Golden Charm",
                "detailsId": "rite-of-passage-golden-charm",
                "primaryValue": 7.0,
                "listingCount": 500,
                "corrupted": False,
                "sparkLine": {"totalChange": 15.0},
            },
            {
                "id": 999,
                "name": "Price Fixed Junk",
                "baseType": "Bronze Charm",
                "detailsId": "price-fixed-junk",
                "primaryValue": 9999.0,
                "listingCount": 1,
                "corrupted": False,
            },
        ],
    }
    ninja_jewels = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "lines": [
            {
                "id": 700,
                "name": "Against the Darkness",
                "baseType": "Time-Lost Diamond",
                "detailsId": "against-the-darkness-corrupted",
                "primaryValue": 80.0,
                "listingCount": 25,
                "corrupted": True,
                "sparkLine": {"totalChange": -5.0},
            }
        ],
    }
    ninja_tablets = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "lines": [
            {
                "id": 735,
                "name": "Abyss Tablet",
                "baseType": "Abyss Tablet",
                "variant": "Rare",
                "detailsId": "abyss-tablet-abyss-tablet-rare",
                "primaryValue": 0.8,
                "listingCount": 2000,
                "corrupted": False,
                "sparkLine": {"totalChange": 8.0},
            }
        ],
    }

    def upstream_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/ReferenceCurrencies"):
            return httpx.Response(200, json=scout_refs)
        if path.endswith("/Items"):
            return httpx.Response(200, json=scout_items)
        if path.endswith("/economy/exchange/current/overview"):
            return httpx.Response(200, json=ninja_currency)
        if path.endswith("/economy/stash/current/item/overview"):
            itype = request.url.params.get("type")
            if itype == "UniqueCharms":
                return httpx.Response(200, json=ninja_charms)
            if itype == "UniqueJewels":
                return httpx.Response(200, json=ninja_jewels)
            if itype == "PrecursorTablets":
                return httpx.Response(200, json=ninja_tablets)
            return httpx.Response(200, json={"core": ninja_currency["core"], "lines": []})
        raise AssertionError(f"Unexpected upstream request: {request.url}")

    up_http = Poe2HttpClient(sync_transport=httpx.MockTransport(upstream_handler))
    try:
        with EconomyService(
            http_client=up_http,
            cache_dir=tmp_path / "up_cache",
            ninja_exchange_types=("Currency",),
            ninja_item_types=("UniqueCharms", "UniqueJewels", "PrecursorTablets"),
        ) as builder_econ:
            charm = builder_econ.get_price("Rite of Passage", "Forbidden Rites")
            assert charm is not None and charm.exalted == pytest.approx(2800.0)
            assert charm.change_7d_pct == pytest.approx(15.0)

            # 1-listing price-fixer outlier rejected
            assert builder_econ.get_price("Price Fixed Junk", "Forbidden Rites") is None

            # Uncorrupted poe2scout floor preserved over corrupted ninja variant
            atd = builder_econ.get_price("Against the Darkness", "Forbidden Rites")
            assert atd is not None and atd.exalted == pytest.approx(1800.0)
            assert atd.change_7d_pct == pytest.approx(-5.0)

            # Precursor tablet variant indexed
            tab = builder_econ.get_price("abyss-tablet-rare", "Forbidden Rites")
            assert tab is not None and tab.exalted == pytest.approx(320.0)

            snap = builder_econ._ensure_snapshot("Forbidden Rites")
            exported = export_snapshot_dict(snap, updated_at="2026-11-30T01:00:00Z")
    finally:
        up_http.close()

    # Verify lossless round-trip and 1-request remote bundle consumption (0 upstream calls)
    gz_slice = _gz_bytes(exported)
    slice_sha = hashlib.sha256(gz_slice).hexdigest()
    manifest = {
        "schema_version": 1,
        "patch": "0.5.5",
        "updated_at": "2026-11-30T01:00:00Z",
        "slices": [
            {
                "league": "Forbidden Rites",
                "league_slug": "forbiddenrites",
                "mode": "sc",
                "asset": "economy_forbiddenrites_sc.json.gz",
                "sha256": slice_sha,
            }
        ],
    }

    remote_calls: list[str] = []

    def bundle_only_handler(request: httpx.Request) -> httpx.Response:
        remote_calls.append(str(request.url))
        if request.url.path.endswith("/manifest.json"):
            return httpx.Response(200, json=manifest)
        if request.url.path.endswith("/economy_forbiddenrites_sc.json.gz"):
            return httpx.Response(200, content=gz_slice)
        raise AssertionError(f"Should not hit upstream API when bundle matches: {request.url}")

    loaded = load_snapshot_from_dict(exported, fetched_at=500.0)
    assert loaded.rates.divine_exalted == pytest.approx(400.0)

    bundle_http = Poe2HttpClient(sync_transport=httpx.MockTransport(bundle_only_handler))
    try:
        with EconomyService(
            http_client=bundle_http,
            cache_dir=tmp_path / "client_cache",
            remote_snapshot_manifest_url="https://bundle.local/market-data/manifest.json",
        ) as client_econ:
            q = client_econ.get_price("Rite of Passage", "Forbidden Rites")
            assert q is not None and q.exalted == pytest.approx(2800.0)
            item_id = client_econ._resolve_scout_item_id(
                "Against the Darkness", league="Forbidden Rites"
            )
            assert item_id == 101
            assert len(remote_calls) == 2
    finally:
        bundle_http.close()


def test_sync_build_index_skips_closed_ninja_urls_and_exports_multimode(tmp_path: Path) -> None:
    import sync_build_index as sbi

    assert sbi._is_closed_batch_build_url("https://poe.ninja/poe2/builds/char/a/b") is True
    assert sbi._is_closed_batch_build_url("https://pobb.in/abc123") is False
    assert sbi._is_closed_batch_build_url("https://poe2db.tw/pob/xyz789") is False

    fixture_xml = (REPO_ROOT / "benchmarks" / "fixtures" / "amazon_ice_shot_0_5_5.xml").read_text(
        encoding="utf-8"
    )
    feed_file = tmp_path / "submissions.json"
    feed_file.write_text(
        json.dumps(
            {
                "submissions": [
                    {
                        "url": "https://poe.ninja/poe2/builds/forbiddenrites/character/a/b",
                    },
                    {
                        "account": "hc_tester",
                        "character": "IronAmazon",
                        "league": "HC Forbidden Rites",
                        "mode": "hc_trade",
                        "pob_code": fixture_xml,
                        "url": "https://pobb.in/hcamazon",
                    },
                    {
                        "account": "sc_tester",
                        "character": "GlassAmazon",
                        "league": "Forbidden Rites",
                        "mode": "sc_trade",
                        "pob_code": fixture_xml,
                        "url": "https://poe2db.tw/pob/scamazon",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    manifest_path = sbi.sync_build_index(
        league="Forbidden Rites",
        out_dir=out_dir,
        previous_manifest_url="",
        community_feeds=[str(feed_file)],
        skip_pob_audit=True,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    modes = {s["mode"]: s["build_count"] for s in manifest["slices"]}
    assert modes == {"hc_trade": 1, "sc_trade": 1}

    web_builds = json.loads((out_dir / "web_builds.json").read_text(encoding="utf-8"))
    assert len(web_builds["builds"]) == 2
    assert {b["mode"] for b in web_builds["builds"]} == {"sc_trade", "hc_trade"}


def test_canary_and_upstream_markdown_formatters() -> None:
    import check_upstreams as cu
    import run_canary as rc

    canary_md = rc.format_markdown_summary(
        {
            "ok": True,
            "detected_league": "Forbidden Rites",
            "required_passed": 2,
            "required_total": 2,
            "advisory_warnings": 0,
            "checks": [
                {
                    "name": "poe.ninja /economy/leagues",
                    "required": True,
                    "ok": True,
                    "latency_ms": 42.0,
                    "detail": "6 leagues",
                }
            ],
        }
    )
    assert "HEALTHY" in canary_md
    assert "poe.ninja /economy/leagues" in canary_md

    up_md = cu.format_upstream_markdown(
        {
            "checked_at": "2026-11-30T01:00:00Z",
            "patch": "0.5.5",
            "default_league": "Forbidden Rites",
            "detected_active_league": "Forbidden Rites",
            "drift_detected": True,
            "drift_reasons": ["New PoB2 TreeData folder(s) detected: `1_0`"],
            "upstreams": {
                "pob2": {
                    "pinned_sha": "601768bd1058",
                    "latest_sha": "abcdef123456",
                    "changed": True,
                    "tree_versions": ["0_5", "1_0"],
                },
                "ee2": {
                    "pinned_sha": "cca30662bf31",
                    "latest_sha": "cca30662bf31",
                    "changed": False,
                },
                "repoe": {
                    "db_generated_at": "2026-11-30T00:00:00Z",
                    "latest_sha": "4eb0262760c8",
                    "latest_date": "2026-11-29T13:42:38Z",
                    "changed": False,
                },
            },
            "count_diffs": [{"metric": "gems_count", "before": 1711, "after": 1750, "delta": 39}],
        }
    )
    assert "DRIFT DETECTED" in up_md
    assert "+39" in up_md


def test_publish_gitcode_release_deletes_stale_assets_and_verifies_sha256(
    tmp_path: Path,
) -> None:
    import publish_gitcode_release as pgr

    web_file = tmp_path / "web_builds.json"
    web_bytes = b'{"updated_at":"2026-12-04T23:55:00Z","builds":[]}\n'
    web_file.write_bytes(web_bytes)
    new_web_sha = hashlib.sha256(web_bytes).hexdigest()

    manifest_file = tmp_path / "manifest.json"
    manifest_bytes = b'{"updated_at":"2026-12-04T23:55:00Z"}\n'
    manifest_file.write_bytes(manifest_bytes)
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()

    state: dict[str, Any] = {
        "assets": [
            {
                "name": "build-index.zip",
                "type": "source",
                "browser_download_url": "https://raw.gitcode.com/lifan-builds/poe2brain/archive/refs/heads/build-index.zip",
            },
            {
                "id": 379473,
                "name": "web_builds.json",
                "type": "attach",
                "size": 12,
                "digest": "sha256:" + ("0" * 64),
            },
            {
                "id": 379470,
                "name": "manifest.json",
                "type": "attach",
                "size": len(manifest_bytes),
                "digest": f"sha256:{manifest_sha}",
            },
        ],
        "pending_web_asset": None,
        "verify_polls_after_put": 0,
    }
    events: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        path = request.url.path
        if request.method == "GET" and path.endswith("/releases/tags/build-index"):
            assert request.headers.get("PRIVATE-TOKEN") == "tok-secret"
            if state["pending_web_asset"] is not None:
                state["verify_polls_after_put"] += 1
                # Simulate brief Huawei OBS x-obs-callback delay on first verification poll
                if state["verify_polls_after_put"] >= 2:
                    state["assets"].append(state["pending_web_asset"])
                    state["pending_web_asset"] = None
            return httpx.Response(200, json={"tag_name": "build-index", "assets": state["assets"]})

        if request.method == "PATCH" and path.endswith("/releases/build-index"):
            events.append("PATCH")
            return httpx.Response(200, json={"tag_name": "build-index", "assets": state["assets"]})

        if request.method == "DELETE" and "/releases/build-index/attach_files/" in path:
            attach_id = int(path.rsplit("/", 1)[-1])
            events.append(f"DELETE:{attach_id}")
            state["assets"] = [a for a in state["assets"] if a.get("id") != attach_id]
            return httpx.Response(204)

        if request.method == "GET" and path.endswith("/releases/build-index/upload_url"):
            fname = request.url.params["file_name"]
            events.append(f"UPLOAD_URL:{fname}")
            return httpx.Response(
                200,
                json={
                    "url": f"https://obs.example.invalid/releases/new_uuid/{fname}",
                    "headers": {
                        "Content-Type": "application/octet-stream",
                        "x-obs-callback": "cb-token",
                    },
                },
            )

        if request.method == "PUT" and url.startswith("https://obs.example.invalid/"):
            assert "PRIVATE-TOKEN" not in request.headers
            assert request.headers.get("x-obs-callback") == "cb-token"
            fname = path.rsplit("/", 1)[-1]
            events.append(f"PUT:{fname}")
            digest = hashlib.sha256(request.content).hexdigest()
            state["pending_web_asset"] = {
                "id": 999001,
                "name": fname,
                "type": "attach",
                "size": len(request.content),
                "digest": f"sha256:{digest}",
            }
            return httpx.Response(200)

        raise AssertionError(f"Unexpected request: {request.method} {url}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        urls = pgr.publish_gitcode_release(
            token="tok-secret",
            tag="build-index",
            title="PoE2 Build Index",
            notes="notes",
            files=[web_file, manifest_file],
            prerelease=True,
            client=client,
            verify_poll_delays=(0.0, 0.0),
        )

    assert events == [
        "PATCH",
        "DELETE:379473",
        "UPLOAD_URL:web_builds.json",
        "PUT:web_builds.json",
    ]
    assert urls == [
        "https://gitcode.com/lifan-builds/poe2brain/releases/download/build-index/web_builds.json",
        "https://gitcode.com/lifan-builds/poe2brain/releases/download/build-index/manifest.json",
    ]
    final_web = next(a for a in state["assets"] if a.get("name") == "web_builds.json")
    assert final_web["id"] == 999001
    assert final_web["digest"] == f"sha256:{new_web_sha}"


def test_publish_gitcode_release_raises_when_post_upload_digest_stays_stale(
    tmp_path: Path,
) -> None:
    import publish_gitcode_release as pgr

    web_file = tmp_path / "web_builds.json"
    web_file.write_bytes(b'{"updated_at":"2026-12-04T23:55:00Z"}\n')
    stale_asset = {
        "id": 379473,
        "name": "web_builds.json",
        "type": "attach",
        "size": 38,
        "digest": "sha256:" + ("f" * 64),
    }

    def stale_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/releases/tags/build-index"):
            return httpx.Response(200, json={"tag_name": "build-index", "assets": [stale_asset]})
        if request.method == "PATCH" and path.endswith("/releases/build-index"):
            return httpx.Response(200, json={"tag_name": "build-index", "assets": [stale_asset]})
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.method == "GET" and path.endswith("/upload_url"):
            return httpx.Response(200, json={"url": "https://obs.example.invalid/web_builds.json"})
        if request.method == "PUT":
            return httpx.Response(200)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    with httpx.Client(transport=httpx.MockTransport(stale_handler)) as client:
        with pytest.raises(RuntimeError, match="post-upload asset verification failed.*web_builds"):
            pgr.publish_gitcode_release(
                token="tok-secret",
                tag="build-index",
                title="PoE2 Build Index",
                notes="notes",
                files=[web_file],
                client=client,
                verify_poll_delays=(0.0,),
            )
