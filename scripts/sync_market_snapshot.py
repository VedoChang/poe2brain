#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Hourly PoE2 market, boss-EV, and NeverSink filter bundle publisher for GitHub Actions.

Implements `poe.ninja/docs/api`'s backend-proxy caching guideline: aggregates all 14
PoE2 `exchange/current/overview` categories + all 9 `stash/current/item/overview`
categories + `api.poe2scout.com` + optional GGG OAuth `currency-exchange` + validated
`NeverSink-Filter-for-PoE2` base filters once per hour on GitHub Actions, publishing a
compact SHA256-verified bundle to the rolling `market-data` Release (and CN GitCode
Releases) so end-user CLI/MCP installations and `poe2brain.clifan.com` read a single
cached snapshot with zero per-user API fan-out or Cloudflare friction.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from poe2brain.config import (
    DEFAULT_LEAGUE,
    GGG_API_BASE_URL,
    GGG_OAUTH_TOKEN_URL,
    POE2_PATCH,
    POENINJA_POE2_BASE_URL,
    USER_AGENT,
)
from poe2brain.filters.neversink import (
    NEVERSINK_RAW_BASE_URL,
    STRICTNESS_TO_NEVERSINK_FILE,
)
from poe2brain.http import Poe2HttpClient
from poe2brain.ninja.store import normalize_league_slug, utc_now_iso
from poe2brain.trade.economy import (
    POENINJA_EXCHANGE_TYPES,
    POENINJA_STASH_ITEM_TYPES,
    EconomyService,
    export_snapshot_dict,
)


def _write_deterministic_gzip_json(path: Path, payload: Mapping[str, Any]) -> str:
    raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=9, mtime=0) as gz:
        gz.write(raw_json)
    blob = buf.getvalue()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return hashlib.sha256(blob).hexdigest()


def discover_active_economy_leagues(
    client: Poe2HttpClient,
    *,
    explicit_league: str | None = None,
) -> list[tuple[str, str]]:
    """Return `[(league_name, mode_tag), ...]` for current SC and HC challenge leagues."""
    base = (explicit_league or "").strip()
    if not base:
        try:
            leagues = client.get_json(f"{POENINJA_POE2_BASE_URL}/economy/leagues")
            if isinstance(leagues, list) and leagues:
                first_id = str(leagues[0].get("id") or "").strip()
                if first_id:
                    base = first_id
        except Exception as exc:
            print(f"[sync_market_snapshot] Falling back to DEFAULT_LEAGUE ({exc})")
    if not base:
        base = DEFAULT_LEAGUE
    return [(base, "sc"), (f"HC {base}", "hc")]


def _fetch_optional_ggg_cx_digest(client: Poe2HttpClient) -> dict[str, Any] | None:
    cid = os.environ.get("GGG_OAUTH_CLIENT_ID", "").strip()
    csec = os.environ.get("GGG_OAUTH_CLIENT_SECRET", "").strip()
    if not (cid and csec):
        return None
    try:
        tok_resp = client.sync_client.post(
            GGG_OAUTH_TOKEN_URL,
            data={
                "client_id": cid,
                "client_secret": csec,
                "grant_type": "client_credentials",
                "scope": "service:cxapi",
            },
            headers={"User-Agent": USER_AGENT},
        )
        tok_resp.raise_for_status()
        token = str(tok_resp.json().get("access_token") or "").strip()
        if not token:
            return None
        cx = client.get_json(
            f"{GGG_API_BASE_URL}/currency-exchange",
            params={"realm": "poe2"},
            headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
        )
        return dict(cx) if isinstance(cx, Mapping) else None
    except Exception as exc:
        print(f"[sync_market_snapshot] Optional GGG service:cxapi skipped: {exc}")
        return None


def _bundle_neversink_filters(
    client: Poe2HttpClient,
    *,
    updated_at: str,
) -> dict[str, Any]:
    filters_out: dict[str, str] = {}
    for tier, fname in STRICTNESS_TO_NEVERSINK_FILE.items():
        url = f"{NEVERSINK_RAW_BASE_URL}/{quote(fname)}"
        resp = client.get_response(url)
        resp.raise_for_status()
        if "Show" not in resp.text or len(resp.text) < 1000:
            raise RuntimeError(f"Malformed NeverSink filter {fname!r}")
        filters_out[tier.value] = resp.text
    return {
        "schema_version": 1,
        "patch": POE2_PATCH,
        "updated_at": updated_at,
        "source_repo": "https://github.com/NeverSinkDev/NeverSink-Filter-for-PoE2",
        "filters": filters_out,
    }


def _build_web_economy_payload(
    econ: EconomyService,
    *,
    league: str,
    updated_at: str,
) -> dict[str, Any]:
    rates = econ.get_reference_rates(league)
    div_ex = max(1.0, float(rates.divine_exalted))

    core_slugs = (
        "divine",
        "chaos",
        "greater-exalted-orb",
        "perfect-exalted-orb",
        "greater-chaos-orb",
        "perfect-chaos-orb",
        "fracturing-orb",
        "annul",
        "chance",
        "vaal",
        "greater-jewellers-orb",
        "perfect-jewellers-orb",
        "mirror",
        "hinekoras-lock",
    )
    core_rows: list[dict[str, Any]] = []
    for slug in core_slugs:
        q = econ.get_price(slug, league=league)
        if q is None:
            continue
        core_rows.append(
            {
                "id": q.id,
                "name": q.name,
                "exalted": round(q.exalted, 2),
                "divine": round(q.exalted / div_ex, 4),
                "volume_divine": round(q.volume_primary, 1) if q.volume_primary else None,
                "change_7d_pct": q.change_7d_pct,
            }
        )

    def _top_category_rows(cat: str, limit: int = 12, min_ex: float = 5.0) -> list[dict[str, Any]]:
        quotes = econ.get_currencies_by_category(cat, league=league)
        filtered = [q for q in quotes if q.exalted >= min_ex]
        filtered.sort(key=lambda q: (q.exalted, q.volume_primary or 0.0), reverse=True)
        return [
            {
                "id": q.id,
                "name": q.name,
                "category": q.category,
                "exalted": round(q.exalted, 2),
                "divine": round(q.exalted / div_ex, 3),
                "volume_divine": round(q.volume_primary, 1) if q.volume_primary else None,
                "change_7d_pct": q.change_7d_pct,
            }
            for q in filtered[:limit]
        ]

    snap = econ._ensure_snapshot(league, force_refresh=False)
    chase_uniques: list[dict[str, Any]] = []
    for entry in snap.entries_by_id.values():
        if entry.quote is None or entry.category not in {
            "accessory",
            "armour",
            "flask",
            "jewel",
            "weapon",
            "sanctum",
        }:
            continue
        if entry.quote.exalted < div_ex * 2.0:
            continue
        chase_uniques.append(
            {
                "id": entry.id,
                "name": entry.name,
                "base_type": entry.base_type,
                "category": entry.category,
                "exalted": round(entry.quote.exalted, 1),
                "divine": round(entry.quote.exalted / div_ex, 2),
                "change_7d_pct": entry.change_7d_pct,
            }
        )
    chase_uniques.sort(key=lambda r: r["exalted"], reverse=True)

    opps = [
        o.model_dump(mode="json")
        for o in econ.scan_market_opportunities(league, min_volume_divine=5.0, limit=15)
    ]
    boss_ev = econ.compare_boss_ev(league)

    return {
        "schema_version": 1,
        "patch": POE2_PATCH,
        "league": league,
        "updated_at": updated_at,
        "rates": {
            "exalted": 1.0,
            "divine_exalted": round(rates.divine_exalted, 2),
            "chaos_exalted": round(rates.chaos_exalted, 2),
            "chaos_per_divine": round(rates.chaos_per_divine, 2),
        },
        "priced_item_count": sum(1 for e in snap.entries_by_id.values() if e.quote is not None),
        "core_currencies": core_rows,
        "crafting_omens": _top_category_rows("ritual", limit=12, min_ex=10.0),
        "lineage_gems": _top_category_rows("lineagesupportgems", limit=12, min_ex=20.0),
        "precursor_tablets": _top_category_rows("precursortablets", limit=10, min_ex=1.0),
        "chase_uniques": chase_uniques[:20],
        "boss_ev": boss_ev.get("encounters", []),
        "opportunities": opps,
    }


def sync_market_snapshot(
    *,
    out_dir: Path,
    league: str | None = None,
    skip_neversink: bool = False,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    updated_at = utc_now_iso()
    client = Poe2HttpClient(timeout=25.0)
    try:
        league_targets = discover_active_economy_leagues(client, explicit_league=league)
        primary_league = league_targets[0][0]
        primary_slug = normalize_league_slug(primary_league)

        manifest_slices: list[dict[str, Any]] = []
        web_payload: dict[str, Any] | None = None

        with tempfile.TemporaryDirectory() as td:
            with EconomyService(
                http_client=client,
                cache_dir=Path(td),
                ninja_exchange_types=POENINJA_EXCHANGE_TYPES,
                ninja_item_types=POENINJA_STASH_ITEM_TYPES,
                remote_snapshot_manifest_url="",
            ) as econ:
                for lg_name, mode_tag in league_targets:
                    try:
                        snap = econ._ensure_snapshot(lg_name, force_refresh=True)
                    except Exception as exc:
                        if mode_tag == "sc":
                            raise
                        print(f"[sync_market_snapshot] Skipped {lg_name!r}: {exc}")
                        continue

                    priced_cnt = sum(1 for e in snap.entries_by_id.values() if e.quote is not None)
                    if mode_tag == "sc" and (snap.rates.divine_exalted <= 1.0 or priced_cnt < 100):
                        raise RuntimeError(
                            f"Sanity check failed for {lg_name!r}: "
                            f"divine_exalted={snap.rates.divine_exalted}, priced={priced_cnt}"
                        )
                    if priced_cnt < 10:
                        continue

                    asset_name = f"economy_{primary_slug}_{mode_tag}.json.gz"
                    exported = export_snapshot_dict(snap, patch=POE2_PATCH, updated_at=updated_at)
                    sha = _write_deterministic_gzip_json(out_dir / asset_name, exported)
                    manifest_slices.append(
                        {
                            "league": lg_name,
                            "league_slug": primary_slug,
                            "mode": mode_tag,
                            "asset": asset_name,
                            "sha256": sha,
                            "priced_count": priced_cnt,
                            "divine_exalted": round(snap.rates.divine_exalted, 2),
                            "chaos_exalted": round(snap.rates.chaos_exalted, 2),
                            "updated_at": updated_at,
                        }
                    )
                    print(
                        f"[sync_market_snapshot] Built {asset_name}: "
                        f"{priced_cnt} priced items (1 Div = {snap.rates.divine_exalted:.1f} Ex)."
                    )

                    if mode_tag == "sc":
                        web_payload = _build_web_economy_payload(
                            econ, league=lg_name, updated_at=updated_at
                        )

        if not manifest_slices or web_payload is None:
            raise RuntimeError("No valid economy slices produced.")

        web_path = out_dir / "web_economy.json"
        web_path.write_text(
            json.dumps(web_payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        print(
            f"[sync_market_snapshot] Wrote {web_path} "
            f"({web_path.stat().st_size / 1024:.1f} KB)."
        )

        neversink_asset: str | None = None
        neversink_sha: str | None = None
        if not skip_neversink:
            ns_bundle = _bundle_neversink_filters(client, updated_at=updated_at)
            neversink_asset = "neversink_filters.json.gz"
            neversink_sha = _write_deterministic_gzip_json(out_dir / neversink_asset, ns_bundle)
            print(
                f"[sync_market_snapshot] Bundled {len(ns_bundle['filters'])} NeverSink filters "
                f"-> {neversink_asset}."
            )

        cx_digest = _fetch_optional_ggg_cx_digest(client)
        cx_asset: str | None = None
        cx_sha: str | None = None
        if cx_digest is not None:
            cx_asset = "ggg_cx_digest.json.gz"
            cx_sha = _write_deterministic_gzip_json(out_dir / cx_asset, cx_digest)
            print(f"[sync_market_snapshot] Bundled GGG OAuth currency-exchange -> {cx_asset}.")

        manifest: dict[str, Any] = {
            "schema_version": 1,
            "patch": POE2_PATCH,
            "updated_at": updated_at,
            "default_league": primary_league,
            "default_league_slug": primary_slug,
            "web_economy_asset": "web_economy.json",
            "slices": manifest_slices,
        }
        if neversink_asset and neversink_sha:
            manifest["neversink_asset"] = neversink_asset
            manifest["neversink_sha256"] = neversink_sha
        if cx_asset and cx_sha:
            manifest["ggg_cx_asset"] = cx_asset
            manifest["ggg_cx_sha256"] = cx_sha

        manifest_path = out_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[sync_market_snapshot] Wrote {manifest_path}.")
        return manifest_path
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", default=None)
    parser.add_argument("--out-dir", type=Path, default=Path("dist/market-data"))
    parser.add_argument("--skip-neversink", action="store_true")
    args = parser.parse_args()

    try:
        sync_market_snapshot(
            out_dir=args.out_dir,
            league=args.league,
            skip_neversink=args.skip_neversink,
        )
    except Exception as exc:
        print(f"[sync_market_snapshot] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
