#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Live upstream API, edge playground, and Mainland China mirror health canary.

Runs in scheduled GitHub Actions (`.github/workflows/canary.yml`), decoupled from
deterministic push/PR unit tests so transient third-party outages never block commits
while genuine upstream schema/availability regressions surface immediately.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from poe2brain.config import (
    CN_REPO_URL,
    CN_VERSION_MANIFEST_URL,
    DEFAULT_BUILD_INDEX_MANIFEST_URL,
    DEFAULT_LEAGUE,
    GLOBAL_VERSION_MANIFEST_URL,
    POE2SCOUT_API_BASE_URL,
    POENINJA_POE2_BASE_URL,
)
from poe2brain.filters.neversink import NEVERSINK_RAW_BASE_URL, STRICTNESS_TO_NEVERSINK_FILE
from poe2brain.http import Poe2HttpClient
from poe2brain.models.filters import StrictnessTier
from poe2brain.setup_tools import CN_GITHUB_MIRRORS


@dataclass(slots=True)
class CanaryCheckResult:
    name: str
    required: bool
    ok: bool
    latency_ms: float
    detail: str
    status_code: int | None = None


def _timed(fn) -> tuple[Any, float]:
    t0 = time.perf_counter()
    res = fn()
    return res, round((time.perf_counter() - t0) * 1000.0, 1)


def run_canary_checks(
    *,
    http_client: Poe2HttpClient | None = None,
    league: str | None = None,
) -> dict[str, Any]:
    own_client = http_client is None
    client = http_client or Poe2HttpClient(timeout=20.0)
    results: list[CanaryCheckResult] = []
    detected_league = league or DEFAULT_LEAGUE

    try:
        # 1. poe.ninja Economy Leagues (discovers current challenge league)
        try:
            leagues_data, ms = _timed(
                lambda: client.get_json(f"{POENINJA_POE2_BASE_URL}/economy/leagues")
            )
            if not isinstance(leagues_data, list) or not leagues_data:
                raise ValueError("Empty /economy/leagues array")
            first_id = str(leagues_data[0].get("id") or "").strip()
            if not league and first_id:
                detected_league = first_id
            results.append(
                CanaryCheckResult(
                    name="poe.ninja /economy/leagues",
                    required=True,
                    ok=True,
                    latency_ms=ms,
                    status_code=200,
                    detail=f"{len(leagues_data)} leagues (active: {first_id!r})",
                )
            )
        except Exception as exc:
            results.append(
                CanaryCheckResult(
                    name="poe.ninja /economy/leagues",
                    required=True,
                    ok=False,
                    latency_ms=0.0,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )

        # 2. poe.ninja Exchange Overview (Currency)
        try:
            ex_data, ms = _timed(
                lambda: client.get_json(
                    f"{POENINJA_POE2_BASE_URL}/economy/exchange/current/overview",
                    params={"league": detected_league, "type": "Currency"},
                )
            )
            lines = ex_data.get("lines") if isinstance(ex_data, dict) else None
            core = ex_data.get("core") if isinstance(ex_data, dict) else None
            rates = core.get("rates") if isinstance(core, dict) else {}
            if not isinstance(lines, list) or len(lines) < 5 or not rates:
                raise ValueError(f"Malformed exchange payload (lines={len(lines or [])})")
            results.append(
                CanaryCheckResult(
                    name="poe.ninja exchange overview (Currency)",
                    required=True,
                    ok=True,
                    latency_ms=ms,
                    status_code=200,
                    detail=f"{len(lines)} lines, ex/primary={rates.get('exalted')}",
                )
            )
        except Exception as exc:
            results.append(
                CanaryCheckResult(
                    name="poe.ninja exchange overview (Currency)",
                    required=True,
                    ok=False,
                    latency_ms=0.0,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )

        # 3. poe.ninja Stash Item Overview (UniqueJewels)
        try:
            item_data, ms = _timed(
                lambda: client.get_json(
                    f"{POENINJA_POE2_BASE_URL}/economy/stash/current/item/overview",
                    params={"league": detected_league, "type": "UniqueJewels"},
                )
            )
            lines = item_data.get("lines") if isinstance(item_data, dict) else None
            if not isinstance(lines, list) or not lines:
                raise ValueError("Empty UniqueJewels lines")
            results.append(
                CanaryCheckResult(
                    name="poe.ninja stash item overview (UniqueJewels)",
                    required=True,
                    ok=True,
                    latency_ms=ms,
                    status_code=200,
                    detail=f"{len(lines)} priced unique jewels",
                )
            )
        except Exception as exc:
            results.append(
                CanaryCheckResult(
                    name="poe.ninja stash item overview (UniqueJewels)",
                    required=True,
                    ok=False,
                    latency_ms=0.0,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )

        # 4. poe2scout ReferenceCurrencies
        try:
            enc_league = quote(detected_league, safe="")
            refs, ms = _timed(
                lambda: client.get_json(
                    f"{POE2SCOUT_API_BASE_URL}/poe2/Leagues/{enc_league}/ReferenceCurrencies"
                )
            )
            if not isinstance(refs, list) or not refs:
                raise ValueError("Empty poe2scout ReferenceCurrencies")
            results.append(
                CanaryCheckResult(
                    name="poe2scout ReferenceCurrencies",
                    required=True,
                    ok=True,
                    latency_ms=ms,
                    status_code=200,
                    detail=f"{len(refs)} reference currencies",
                )
            )
        except Exception as exc:
            results.append(
                CanaryCheckResult(
                    name="poe2scout ReferenceCurrencies",
                    required=True,
                    ok=False,
                    latency_ms=0.0,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )

        # 5. NeverSink upstream base filter
        try:
            fname = STRICTNESS_TO_NEVERSINK_FILE[StrictnessTier.SEMI_STRICT]
            ns_url = f"{NEVERSINK_RAW_BASE_URL}/{quote(fname)}"
            resp, ms = _timed(lambda: client.get_response(ns_url))
            resp.raise_for_status()
            if "Show" not in resp.text or len(resp.text) < 1000:
                raise ValueError("Truncated NeverSink filter payload")
            results.append(
                CanaryCheckResult(
                    name="NeverSink upstream filter (Semi-Strict)",
                    required=True,
                    ok=True,
                    latency_ms=ms,
                    status_code=resp.status_code,
                    detail=f"{len(resp.text):,} chars",
                )
            )
        except Exception as exc:
            results.append(
                CanaryCheckResult(
                    name="NeverSink upstream filter (Semi-Strict)",
                    required=True,
                    ok=False,
                    latency_ms=0.0,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )

        # 6. Global & China Web Playground (/api/version & /api/health)
        for label, ver_url, required_flag in (
            ("Global Web (/api/version)", GLOBAL_VERSION_MANIFEST_URL, True),
            ("China EdgeOne Web (/api/version)", CN_VERSION_MANIFEST_URL, False),
        ):
            try:
                vdata, ms = _timed(lambda u=ver_url: client.get_json(u))
                ver = vdata.get("latest_version") if isinstance(vdata, dict) else None
                if not ver:
                    raise ValueError("Missing latest_version")
                results.append(
                    CanaryCheckResult(
                        name=label,
                        required=required_flag,
                        ok=True,
                        latency_ms=ms,
                        status_code=200,
                        detail=f"latest_version={ver}, patch={vdata.get('latest_poe2_patch')}",
                    )
                )
            except Exception as exc:
                results.append(
                    CanaryCheckResult(
                        name=label,
                        required=required_flag,
                        ok=False,
                        latency_ms=0.0,
                        detail=f"{type(exc).__name__}: {exc}",
                    )
                )

        # 7. GitCode CN Repo & Public GitHub Proxy Mirrors (advisory telemetry)
        try:
            gc_resp, ms = _timed(
                lambda: client.get_response(
                    "https://api.gitcode.com/api/v5/repos/lifan-builds/poe2brain/releases",
                    params={"per_page": "3"},
                )
            )
            gc_ok = gc_resp.status_code == 200
            results.append(
                CanaryCheckResult(
                    name=f"GitCode CN Releases API ({CN_REPO_URL})",
                    required=False,
                    ok=gc_ok,
                    latency_ms=ms,
                    status_code=gc_resp.status_code,
                    detail=f"HTTP {gc_resp.status_code}",
                )
            )
        except Exception as exc:
            results.append(
                CanaryCheckResult(
                    name=f"GitCode CN Releases API ({CN_REPO_URL})",
                    required=False,
                    ok=False,
                    latency_ms=0.0,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )

        for mirror_prefix in CN_GITHUB_MIRRORS:
            proxied = f"{mirror_prefix.rstrip('/')}/{DEFAULT_BUILD_INDEX_MANIFEST_URL}"
            try:
                m_resp, ms = _timed(lambda u=proxied: client.sync_client.get(u, timeout=10.0))
                is_json = m_resp.status_code == 200 and m_resp.text.lstrip().startswith("{")
                results.append(
                    CanaryCheckResult(
                        name=f"CN GitHub proxy ({mirror_prefix})",
                        required=False,
                        ok=is_json,
                        latency_ms=ms,
                        status_code=m_resp.status_code,
                        detail="manifest JSON ok" if is_json else f"HTTP {m_resp.status_code}",
                    )
                )
            except Exception as exc:
                results.append(
                    CanaryCheckResult(
                        name=f"CN GitHub proxy ({mirror_prefix})",
                        required=False,
                        ok=False,
                        latency_ms=0.0,
                        detail=f"{type(exc).__name__}: {exc}",
                    )
                )

        # 8. PoE2DB bilingual catalog reachability (advisory)
        try:
            db_resp, ms = _timed(lambda: client.get_response("https://poe2db.tw/cn/Skill_Gems"))
            db_ok = db_resp.status_code == 200 and "GemEffects" in db_resp.text
            results.append(
                CanaryCheckResult(
                    name="PoE2DB CN catalog (poe2db.tw/cn)",
                    required=False,
                    ok=db_ok,
                    latency_ms=ms,
                    status_code=db_resp.status_code,
                    detail="catalog links ok" if db_ok else f"HTTP {db_resp.status_code}",
                )
            )
        except Exception as exc:
            results.append(
                CanaryCheckResult(
                    name="PoE2DB CN catalog (poe2db.tw/cn)",
                    required=False,
                    ok=False,
                    latency_ms=0.0,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )
    finally:
        if own_client:
            client.close()

    required_failed = [r for r in results if r.required and not r.ok]
    advisory_failed = [r for r in results if not r.required and not r.ok]
    return {
        "ok": len(required_failed) == 0,
        "detected_league": detected_league,
        "required_passed": sum(1 for r in results if r.required and r.ok),
        "required_total": sum(1 for r in results if r.required),
        "advisory_warnings": len(advisory_failed),
        "checks": [asdict(r) for r in results],
    }


def format_markdown_summary(report: dict[str, Any]) -> str:
    status_word = "HEALTHY" if report["ok"] else "FAILING"
    lines = [
        f"## PoE2 Upstream & Mirror Canary: `{status_word}`",
        "",
        f"- **Detected Active League:** `{report['detected_league']}`",
        f"- **Required Checks:** `{report['required_passed']}/{report['required_total']}` passed",
        f"- **Advisory Warnings:** `{report['advisory_warnings']}`",
        "",
        "| Check | Tier | Status | Latency | Detail |",
        "|---|---|---|---:|---|",
    ]
    for chk in report["checks"]:
        tier = "Required" if chk["required"] else "Advisory"
        st = "PASS" if chk["ok"] else ("FAIL" if chk["required"] else "WARN")
        lines.append(
            f"| {chk['name']} | {tier} | `{st}` | {chk['latency_ms']:.0f} ms | {chk['detail']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    report = run_canary_checks(league=args.league)
    md = format_markdown_summary(report)
    print(md)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(md)

    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md, encoding="utf-8")

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    if not report["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
