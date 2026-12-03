# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import ast
import inspect
import subprocess
import sys
from pathlib import Path

import pytest

import poe2brain.ninja.fetchers as ninja_fetchers
import poe2brain.ninja.scoring as ninja_scoring
import poe2brain.ninja.service as ninja_service
from poe2brain.ninja import (
    POENINJA_BUILD_INDEX_URL,
    POENINJA_CHAR_POB_RAW_URL,
    POENINJA_DICTIONARY_BASE_URL,
    POENINJA_INDEX_STATE_URL,
    POENINJA_SNAPSHOT_VERSIONS_URL,
    NinjaBuildsService,
)

EXPECTED_NINJA_SERVICE_PUBLIC_METHODS = {
    "close",
    "sync_build_index",
    "fetch_dictionary",
    "get_snapshot_state",
    "search_builds",
    "probe_character_timeline",
    "fetch_character",
}


def test_cold_imports_in_fresh_subprocesses() -> None:
    modules = (
        "poe2brain.ninja",
        "poe2brain.ninja.service",
        "poe2brain.ninja.fetchers",
        "poe2brain.ninja.scoring",
    )
    for mod in modules:
        proc = subprocess.run(
            [sys.executable, "-c", f"import {mod}"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Cold import failed for {mod}: {proc.stderr}"


def test_submodules_do_not_import_service_at_top_level() -> None:
    for mod in (ninja_fetchers, ninja_scoring):
        src_path = Path(inspect.getsourcefile(mod) or "")
        tree = ast.parse(src_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.endswith("ninja.service"), (
                        f"{src_path.name} must not import {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                assert not mod_name.endswith("ninja.service") and mod_name != "service", (
                    f"{src_path.name} must not import from {mod_name}"
                )


def test_ninja_builds_service_public_api_parity() -> None:
    actual_public = {
        name
        for name, _ in inspect.getmembers(NinjaBuildsService, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    assert actual_public == EXPECTED_NINJA_SERVICE_PUBLIC_METHODS


def test_ninja_builds_service_delegation_signatures_match_fetchers() -> None:
    pairs = [
        (NinjaBuildsService.fetch_dictionary, ninja_fetchers.fetch_dictionary),
        (NinjaBuildsService.get_snapshot_state, ninja_fetchers.get_snapshot_state),
        (NinjaBuildsService._try_fetch_char_pob, ninja_fetchers.try_fetch_char_pob),
        (
            NinjaBuildsService._discover_nearest_timemachine,
            ninja_fetchers.discover_nearest_timemachine,
        ),
        (NinjaBuildsService.probe_character_timeline, ninja_fetchers.probe_character_timeline),
        (NinjaBuildsService.fetch_character, ninja_fetchers.fetch_character),
    ]
    for method, fn in pairs:
        method_params = list(inspect.signature(method).parameters.values())[1:]
        fn_params = list(inspect.signature(fn).parameters.values())[1:]
        assert [(p.name, p.kind, p.default) for p in method_params] == [
            (p.name, p.kind, p.default) for p in fn_params
        ], f"Signature drift on {method.__name__}"


def test_service_reexports_all_public_and_private_symbols() -> None:
    assert ninja_service.NinjaBuildsService is NinjaBuildsService
    assert ninja_service.POENINJA_BUILD_INDEX_URL == POENINJA_BUILD_INDEX_URL
    assert ninja_service.POENINJA_INDEX_STATE_URL == POENINJA_INDEX_STATE_URL
    assert ninja_service.POENINJA_SNAPSHOT_VERSIONS_URL == POENINJA_SNAPSHOT_VERSIONS_URL
    assert ninja_service.POENINJA_CHAR_POB_RAW_URL == POENINJA_CHAR_POB_RAW_URL
    assert ninja_service.POENINJA_DICTIONARY_BASE_URL == POENINJA_DICTIONARY_BASE_URL

    fetcher_symbols = (
        "POENINJA_ORIGIN",
        "POENINJA_BUILD_INDEX_URL",
        "POENINJA_INDEX_STATE_URL",
        "POENINJA_SNAPSHOT_VERSIONS_URL",
        "POENINJA_CHAR_POB_RAW_URL",
        "POENINJA_SHARE_POB_RAW_BASE_URL",
        "POENINJA_DICTIONARY_BASE_URL",
        "DEFAULT_BUILD_INDEX_TTL_SECONDS",
        "DEFAULT_SNAPSHOT_TTL_SECONDS",
        "DEFAULT_CHAR_POB_TTL_SECONDS",
        "DEFAULT_DICTIONARY_TTL_SECONDS",
        "DEFAULT_MIN_UNCACHED_CHAR_INTERVAL_SECONDS",
        "_NINJA_CHAR_URL_RE",
        "_NINJA_PROFILE_URL_RE",
        "_NINJA_POB_SHARE_RE",
        "_POE2DB_POB_RE",
        "_MAXROLL_POB_RE",
        "_POBBIN_POB_RE",
        "_TM_LABEL_RE",
        "_league_family_specs",
        "_normalize_account_tag",
        "_time_machine_age_hours",
        "sort_time_machine_labels",
    )
    for sym in fetcher_symbols:
        assert getattr(ninja_service, sym) is getattr(ninja_fetchers, sym), sym

    scoring_symbols = (
        "_NON_ALNUM_RE",
        "_WEAPON_SHORTHAND_MAP",
        "_T0_TRADE_CHASE_UNIQUES",
        "_MOBILITY_SKILL_TAGS",
        "NINJA_SEARCH_PRESETS",
        "_norm_token",
        "_percentile",
        "_stat_summary",
        "_top_facets",
        "_split_include_exclude",
        "_derive_mobility_and_chase",
        "_compute_sleeper_score",
    )
    for sym in scoring_symbols:
        assert getattr(ninja_service, sym) is getattr(ninja_scoring, sym), sym


def test_scoring_presets_sleeper_and_ssf_helpers() -> None:
    assert ninja_scoring.normalize_search_preset("zoom-mapper") == "zoom_mapper"
    assert ninja_scoring.resolve_preset_sort("sleeper", None) == "sleeper"
    assert ninja_scoring.resolve_preset_sort("zoom_mapper", None) == "mobility"
    assert ninja_scoring.resolve_preset_sort("hc_tank", None) == "ehp"
    assert ninja_scoring.resolve_preset_sort("boss_killer", "life") == "life"
    with pytest.raises(ValueError, match="Unsupported preset"):
        ninja_scoring.normalize_search_preset("invalid_preset")

    rec = {
        "active_skills": ["Blink", "Spark", "Herald of Thunder"],
        "unique_items": ["Choir of the Storm", "Temporalis"],
        "dewatered_dps": 850_000.0,
        "dewatered_ehp": 28_000.0,
        "movement_speed_mod": 1.35,
        "movement_speed_while_using_skill": 0.4,
        "dps_inflation_pct": 12.0,
    }
    mob_tags, chase = ninja_scoring._derive_mobility_and_chase(rec)
    assert "blink_teleport" in mob_tags
    assert "temporalis_zero_cd" in mob_tags
    assert chase == ["Temporalis"]

    score = ninja_scoring._compute_sleeper_score(
        rec,
        ascendancy_share_pct=1.8,
        corpus_skill_count=3,
        mobility_tags=mob_tags,
        t0_chase_uniques=chase,
    )
    assert score > 5.0

    # SSF chase co-dependency warning triggers when >=80% equip a T0 chase unique
    t0_norms = {
        ninja_scoring._norm_token(u): u
        for u in ninja_scoring._T0_TRADE_CHASE_UNIQUES
        if ninja_scoring._norm_token(u) != "choirofthestorm"
    }
    warnings = ninja_scoring.detect_ssf_chase_codependencies(
        [rec, rec],
        t0_norms=t0_norms,
        q_uniq_norm="choirofthestorm",
    )
    assert len(warnings) == 1
    assert "Temporalis" in warnings[0]
    assert "Choir of the Storm" in warnings[0]

    # SSF viable ranking prioritizes fewer T0 chase uniques and fewer total uniques
    budget_rec = {
        "main_skill": "Spark",
        "unique_items": [],
        "effective_dps": 250_000.0,
        "total_ehp": 25_000.0,
    }
    chase_rec = {
        "main_skill": "Spark",
        "unique_items": ["Temporalis", "Astramentis"],
        "effective_dps": 2_500_000.0,
        "total_ehp": 50_000.0,
    }
    k_budget = ninja_scoring.build_sort_key(
        budget_rec,
        eff_sort="dps",
        norm_preset="league_start",
        eff_ssf_first=True,
        q_skill_norm="spark",
        t0_norms=t0_norms,
    )
    k_chase = ninja_scoring.build_sort_key(
        chase_rec,
        eff_sort="dps",
        norm_preset="league_start",
        eff_ssf_first=True,
        q_skill_norm="spark",
        t0_norms=t0_norms,
    )
    assert k_budget > k_chase


def test_fetchers_url_parsers_and_time_machine_helpers() -> None:
    assert ninja_fetchers.sort_time_machine_labels(
        ["week-3", "day-2", "hour-12", "week-1", "day-2"]
    ) == ["hour-12", "day-2", "week-1", "week-3"]

    acct, char, league_hint, tm = ninja_fetchers.parse_character_target(
        "https://poe.ninja/poe2/builds/forbiddenrites/character/Foo%231234/BarChar?timemachine=week-2"
    )
    assert (acct, char, league_hint, tm) == ("Foo-1234", "BarChar", "forbiddenrites", "week-2")

    assert ninja_fetchers._POBBIN_POB_RE.match("https://pobb.in/abc123XYZ") is not None
    assert ninja_fetchers._POE2DB_POB_RE.match("https://poe2db.tw/us/pob/XVcovIc9T1") is not None
    assert ninja_fetchers._MAXROLL_POB_RE.match("https://maxroll.gg/poe2/pob/12ab34cd") is not None

    with pytest.raises(ValueError, match="/api/protected/"):
        ninja_fetchers.assert_not_protected_url("https://poe.ninja/poe2/api/protected/builds")
