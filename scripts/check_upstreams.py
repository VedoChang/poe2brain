#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Upstream PoE2 gamedata, PathOfBuilding-PoE2, EE2, RePoE2, and Patch 1.0 drift watcher.

Used by `.github/workflows/watch-upstreams.yml` to detect upstream updates (including new
`TreeData/1_0` or challenge leagues), optionally apply `POB2_PINNED_COMMIT` bumps and
rebuild `data/poe2_<patch>.sqlite`, and emit a structured PR summary with before/after
SQLite entity diffs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from poe2brain.config import (
    BUNDLED_DATA_DIR,
    DEFAULT_LEAGUE,
    POB2_PINNED_COMMIT,
    POE2_PATCH,
    POENINJA_POE2_BASE_URL,
    REPO_ROOT,
    USER_AGENT,
    get_cache_dir,
    get_gamedata_db_path,
)

GITHUB_API_BASE = "https://api.github.com"

_COUNT_KEYS: tuple[str, ...] = (
    "keywords_count",
    "mechanics_facts_count",
    "gems_count",
    "uniques_count",
    "base_items_count",
    "augments_count",
    "mod_tiers_count",
    "crafting_levers_count",
    "runeforge_recipes_count",
    "skill_mechanics_count",
    "spectres_count",
    "quest_rewards_count",
    "zh_build_names_count",
    "entity_names_count",
)


def _gh_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
    }
    tok = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def read_sqlite_meta(db_path: Path | None = None) -> dict[str, str]:
    target = db_path if db_path is not None else get_gamedata_db_path()
    if not target.is_file():
        return {}
    conn = sqlite3.connect(str(target))
    try:
        rows = conn.execute("SELECT key, value FROM meta").fetchall()
        return {str(k): str(v) for k, v in rows}
    except sqlite3.Error:
        return {}
    finally:
        conn.close()


def check_upstreams(
    *,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    db_meta = read_sqlite_meta()
    db_generated_dt = _parse_iso(db_meta.get("generated_at"))

    ee2_manifest_path = BUNDLED_DATA_DIR / "ee2" / "ee2_manifest.json"
    ee2_pinned = ""
    if ee2_manifest_path.is_file():
        ee2_pinned = str(
            json.loads(ee2_manifest_path.read_text(encoding="utf-8")).get("commit") or ""
        ).strip()

    with httpx.Client(headers=_gh_headers(), follow_redirects=True, timeout=20.0) as gh:
        pob_commit = gh.get(
            f"{GITHUB_API_BASE}/repos/PathOfBuildingCommunity/PathOfBuilding-PoE2/commits/dev"
        )
        pob_commit.raise_for_status()
        pob_json = pob_commit.json()
        pob_latest_sha = str(pob_json.get("sha") or "").strip()
        pob_date = str(((pob_json.get("commit") or {}).get("committer") or {}).get("date") or "")

        tree_resp = gh.get(
            f"{GITHUB_API_BASE}/repos/PathOfBuildingCommunity/PathOfBuilding-PoE2/contents/src/TreeData",
            params={"ref": pob_latest_sha or "dev"},
        )
        tree_versions: list[str] = []
        if tree_resp.status_code == 200 and isinstance(tree_resp.json(), list):
            tree_versions = sorted(
                str(item.get("name") or "")
                for item in tree_resp.json()
                if isinstance(item, dict)
                and item.get("type") == "dir"
                and re.fullmatch(r"\d+_\d+", str(item.get("name") or ""))
            )

        ee2_commit = gh.get(f"{GITHUB_API_BASE}/repos/Kvan7/Exiled-Exchange-2/commits/master")
        ee2_commit.raise_for_status()
        ee2_json = ee2_commit.json()
        ee2_latest_sha = str(ee2_json.get("sha") or "").strip()
        ee2_date = str(((ee2_json.get("commit") or {}).get("committer") or {}).get("date") or "")

        repoe_commit = gh.get(f"{GITHUB_API_BASE}/repos/repoe-fork/poe2/commits/master")
        repoe_commit.raise_for_status()
        repoe_json = repoe_commit.json()
        repoe_latest_sha = str(repoe_json.get("sha") or "").strip()
        repoe_date = str(
            ((repoe_json.get("commit") or {}).get("committer") or {}).get("date") or ""
        )

    active_league = DEFAULT_LEAGUE
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=15.0) as hc:
            lg_resp = hc.get(f"{POENINJA_POE2_BASE_URL}/economy/leagues")
            if lg_resp.status_code == 200 and isinstance(lg_resp.json(), list) and lg_resp.json():
                first_id = str(lg_resp.json()[0].get("id") or "").strip()
                if first_id:
                    active_league = first_id
    except httpx.HTTPError:
        pass

    pob_changed = bool(
        pob_latest_sha and not pob_latest_sha.lower().startswith(POB2_PINNED_COMMIT.lower())
    )
    ee2_changed = bool(
        ee2_latest_sha and ee2_pinned and ee2_latest_sha.lower() != ee2_pinned.lower()
    )
    repoe_dt = _parse_iso(repoe_date)
    repoe_changed = bool(repoe_dt and db_generated_dt and repoe_dt > db_generated_dt)
    league_changed = active_league.lower() != DEFAULT_LEAGUE.lower()

    expected_tree = "_".join(POE2_PATCH.split(".")[:2])
    newer_trees = [
        tv
        for tv in tree_versions
        if tuple(int(x) for x in tv.split("_")) > tuple(int(x) for x in expected_tree.split("_"))
    ]

    drift_reasons: list[str] = []
    if pob_changed:
        drift_reasons.append(
            f"PathOfBuilding-PoE2 dev moved `{POB2_PINNED_COMMIT[:10]}` -> `{pob_latest_sha[:10]}`"
        )
    if newer_trees:
        drift_reasons.append(f"New PoB2 TreeData folder(s) detected: `{', '.join(newer_trees)}`")
    if repoe_changed:
        drift_reasons.append(
            f"repoe-fork/poe2 updated at `{repoe_date}` (`{repoe_latest_sha[:10]}`)"
        )
    if ee2_changed:
        drift_reasons.append(
            f"Exiled-Exchange-2 moved `{ee2_pinned[:10]}` -> `{ee2_latest_sha[:10]}`"
        )
    if league_changed:
        drift_reasons.append(
            f"Active economy league changed `{DEFAULT_LEAGUE}` -> `{active_league}`"
        )

    return {
        "checked_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "patch": POE2_PATCH,
        "default_league": DEFAULT_LEAGUE,
        "detected_active_league": active_league,
        "drift_detected": bool(drift_reasons),
        "gamedata_drift": bool(pob_changed or repoe_changed or ee2_changed),
        "major_patch_or_league_shift": bool(newer_trees or league_changed),
        "drift_reasons": drift_reasons,
        "upstreams": {
            "pob2": {
                "pinned_sha": POB2_PINNED_COMMIT,
                "latest_sha": pob_latest_sha,
                "latest_date": pob_date,
                "changed": pob_changed,
                "tree_versions": tree_versions,
                "newer_tree_versions": newer_trees,
            },
            "ee2": {
                "pinned_sha": ee2_pinned,
                "latest_sha": ee2_latest_sha,
                "latest_date": ee2_date,
                "changed": ee2_changed,
            },
            "repoe": {
                "latest_sha": repoe_latest_sha,
                "latest_date": repoe_date,
                "db_generated_at": db_meta.get("generated_at"),
                "changed": repoe_changed,
            },
        },
        "sqlite_meta": db_meta,
    }


def _refresh_bundled_ee2(commit_sha: str, *, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Re-extract compact `data/ee2/` lookup files for `commit_sha` via `extract_ee2_bundle`."""
    import tempfile

    from poe2brain.trade.ee2_bundle import extract_ee2_bundle

    out_dir = repo_root / "data" / "ee2"
    raw_base = f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{commit_sha}"
    files = (
        ("LICENSE", "LICENSE"),
        ("renderer/public/data/en/stats.ndjson", "renderer/public/data/en/stats.ndjson"),
        ("renderer/public/data/en/items.ndjson", "renderer/public/data/en/items.ndjson"),
        ("renderer/public/data/remnants.json", "renderer/public/data/remnants.json"),
        ("renderer/public/data/item-drop.json", "renderer/public/data/item-drop.json"),
    )
    with tempfile.TemporaryDirectory(prefix="p2b_ee2_") as td:
        stage_root = Path(td)
        with httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=60.0,
            follow_redirects=True,
        ) as client:
            for remote_rel, local_rel in files:
                dst = stage_root / local_rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                resp = client.get(f"{raw_base}/{remote_rel}")
                if resp.status_code == 404 and remote_rel.endswith("item-drop.json"):
                    continue
                resp.raise_for_status()
                dst.write_bytes(resp.content)

            official_tmp: Path | None = None
            try:
                t_resp = client.get(
                    "https://www.pathofexile.com/api/trade2/data/stats",
                    timeout=20.0,
                )
                if t_resp.status_code == 200 and t_resp.content:
                    official_tmp = stage_root / "trade2_official_stats_raw.json"
                    official_tmp.write_bytes(t_resp.content)
            except Exception:
                official_tmp = None

        manifest = extract_ee2_bundle(
            stage_root,
            out_dir=out_dir,
            official_trade_stats_path=official_tmp,
        )
        manifest["commit"] = commit_sha
        official_out = out_dir / "trade2_official_stats.json"
        if official_tmp is None and official_out.is_file():
            existing_official = json.loads(official_out.read_text(encoding="utf-8"))
            manifest["official_trade2_stat_count"] = sum(
                len(v) for v in existing_official.values() if isinstance(v, list)
            )
        (out_dir / "ee2_manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return manifest


def apply_upstream_updates(
    report: dict[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    apply_league: bool = False,
) -> dict[str, Any]:
    before_meta = dict(report.get("sqlite_meta") or read_sqlite_meta())
    config_path = repo_root / "src" / "poe2brain" / "config.py"
    cfg_text = config_path.read_text(encoding="utf-8")

    pob_latest = str(report["upstreams"]["pob2"]["latest_sha"] or "").strip()
    if pob_latest and report["upstreams"]["pob2"]["changed"]:
        cfg_text = re.sub(
            r'POB2_PINNED_COMMIT:\s*str\s*=\s*"[^"]+"',
            f'POB2_PINNED_COMMIT: str = "{pob_latest}"',
            cfg_text,
            count=1,
        )

    detected_lg = str(report.get("detected_active_league") or "").strip()
    if apply_league and detected_lg and detected_lg != DEFAULT_LEAGUE:
        cfg_text = re.sub(
            r'DEFAULT_LEAGUE:\s*str\s*=\s*os\.environ\.get\("POE2BRAIN_LEAGUE",\s*"[^"]+"\)',
            f'DEFAULT_LEAGUE: str = os.environ.get("POE2BRAIN_LEAGUE", "{detected_lg}")',
            cfg_text,
            count=1,
        )

    config_path.write_text(cfg_text, encoding="utf-8")

    ee2_latest = str(report["upstreams"]["ee2"]["latest_sha"] or "").strip()
    ee2_manifest_path = repo_root / "data" / "ee2" / "ee2_manifest.json"
    if ee2_latest and report["upstreams"]["ee2"]["changed"] and ee2_manifest_path.is_file():
        _refresh_bundled_ee2(ee2_latest, repo_root=repo_root)

    cache_root = get_cache_dir()
    for subdir in ("repoe", "ee2"):
        for base in (cache_root / "gamedata_upstream", cache_root):
            target_cache = base / subdir
            if target_cache.is_dir():
                shutil.rmtree(target_cache)

    subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "bootstrap", "pob2", "--force", "--json"],
        cwd=str(repo_root),
        check=True,
    )
    subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "sync_gamedata.py")],
        cwd=str(repo_root),
        check=True,
    )

    after_meta = read_sqlite_meta()
    count_diffs: list[dict[str, Any]] = []
    for k in _COUNT_KEYS:
        b_val = int(before_meta.get(k) or 0)
        a_val = int(after_meta.get(k) or 0)
        count_diffs.append(
            {
                "metric": k,
                "before": b_val,
                "after": a_val,
                "delta": a_val - b_val,
            }
        )

    report["applied"] = True
    report["before_meta"] = before_meta
    report["after_meta"] = after_meta
    report["count_diffs"] = count_diffs
    return report


def format_upstream_markdown(report: dict[str, Any]) -> str:
    pob = report["upstreams"]["pob2"]
    ee2 = report["upstreams"]["ee2"]
    repoe = report["upstreams"]["repoe"]
    drift = "DRIFT DETECTED" if report["drift_detected"] else "UP TO DATE"

    lines = [
        f"## PoE2 Upstream Gamedata & Patch Watcher (`{drift}`)",
        "",
        f"- **Checked At:** `{report['checked_at']}`",
        f"- **Pinned Patch / League:** `{report['patch']}` · `{report['default_league']}`",
        f"- **Live Economy League:** `{report['detected_active_league']}`",
        "",
        "| Upstream | Pinned | Latest | Changed | Notes |",
        "|---|---|---|---|---|",
        (
            f"| `PathOfBuilding-PoE2` | `{pob['pinned_sha'][:10]}` | `{pob['latest_sha'][:10]}` | "
            f"`{pob['changed']}` | trees: `{', '.join(pob['tree_versions'])}` |"
        ),
        (
            f"| `repoe-fork/poe2` | `{repoe['db_generated_at'] or 'n/a'}` | "
            f"`{repoe['latest_sha'][:10]}` (`{repoe['latest_date']}`) | "
            f"`{repoe['changed']}` | RePoE2 datamine |"
        ),
        (
            f"| `Exiled-Exchange-2` | `{ee2['pinned_sha'][:10]}` | `{ee2['latest_sha'][:10]}` | "
            f"`{ee2['changed']}` | items & trade stats |"
        ),
    ]

    if report.get("drift_reasons"):
        lines.extend(["", "### Drift Summary"])
        for reason in report["drift_reasons"]:
            lines.append(f"- {reason}")

    if report.get("count_diffs"):
        lines.extend(
            [
                "",
                "### Rebuilt SQLite Entity Diffs",
                "",
                "| Table Metric | Before | After | Delta |",
                "|---|---:|---:|---:|",
            ]
        )
        for row in report["count_diffs"]:
            delta = row["delta"]
            d_str = f"+{delta}" if delta > 0 else str(delta)
            lines.append(f"| `{row['metric']}` | {row['before']} | {row['after']} | `{d_str}` |")

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Bump pins and rebuild SQLite DB")
    parser.add_argument("--apply-league", action="store_true", help="Also update DEFAULT_LEAGUE")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()

    report = check_upstreams()
    if args.apply:
        report = apply_upstream_updates(report, apply_league=args.apply_league)

    md = format_upstream_markdown(report)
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
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
