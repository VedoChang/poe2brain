# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.knowledge.zh_aliases import BuildLanguage
from poe2brain.mcp import common


def execute_ninja_sync(
    *,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = True,
) -> dict[str, Any]:
    return (
        common.get_ninja_service()
        .sync_build_index(league=league, force_refresh=force_refresh)
        .model_dump(mode="json")
    )


def execute_ninja_snapshots(
    *,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    return (
        common.get_ninja_service()
        .get_snapshot_state(league=league, force_refresh=force_refresh)
        .model_dump(mode="json")
    )


def execute_ninja_search(
    *,
    league: str = DEFAULT_LEAGUE,
    preset: str | None = None,
    class_name: str | None = None,
    ascendancy: str | None = None,
    skill: str | None = None,
    support_gem: str | None = None,
    unique_item: str | None = None,
    exclude_uniques: Sequence[str] | str | None = None,
    max_uniques: int | None = None,
    keystone: str | None = None,
    weapon_type: str | None = None,
    min_dps: float | None = None,
    min_ehp: float | None = None,
    sort_by: str | None = None,
    ssf_viable_first: bool = False,
    limit: int = 15,
    refresh_live_top: int = 0,
    include_pob_code: bool = False,
    force_refresh: bool = False,
) -> dict[str, Any]:
    norm_sort: str | None = None
    if sort_by is not None and sort_by.strip():
        norm_sort = sort_by.strip().lower()
        if norm_sort not in ("dps", "ehp", "level", "es", "life", "sleeper", "mobility"):
            raise ValueError(
                f"Unsupported sort_by {sort_by!r} "
                "(expected 'dps', 'ehp', 'level', 'es', 'life', 'sleeper', or 'mobility')."
            )
    excl_list = common._coerce_csv_or_list(exclude_uniques) or None
    report = common.get_ninja_service().search_builds(
        league=league,
        preset=preset,  # type: ignore[arg-type]
        class_name=class_name,
        ascendancy=ascendancy,
        skill=skill,
        support_gem=support_gem,
        unique_item=unique_item,
        exclude_uniques=excl_list,
        max_uniques=max_uniques,
        keystone=keystone,
        weapon_type=weapon_type,
        min_dps=min_dps,
        min_ehp=min_ehp,
        sort_by=norm_sort,  # type: ignore[arg-type]
        ssf_viable_first=ssf_viable_first,
        limit=limit,
        refresh_live_top=refresh_live_top,
        include_pob_code=include_pob_code,
        force_refresh=force_refresh,
    )
    return report.model_dump(mode="json")


def execute_ninja_character(
    *,
    account_or_url: str,
    character: str | None = None,
    league: str = DEFAULT_LEAGUE,
    timemachine: str | None = None,
    probe_timeline: bool = False,
    load_into_pob: bool = False,
    slot: str = "main",
    audit: bool = False,
    force_refresh: bool = False,
    full: bool = False,
) -> dict[str, Any]:
    from poe2brain.pob.slim import project_ninja_character

    ninja_svc = common.get_ninja_service()
    if probe_timeline:
        timeline = ninja_svc.probe_character_timeline(
            account_or_url,
            character=character,
            league=league,
            force_refresh=force_refresh,
        )
        return timeline.model_dump(mode="json")

    imp = ninja_svc.fetch_character(
        account_or_url,
        character=character,
        league=league,
        timemachine=timemachine,
        load_into_pob=load_into_pob,
        slot=slot,
        audit=audit,
        force_refresh=force_refresh,
    )
    out = imp.model_dump(mode="json")
    if imp.loaded_into_pob and imp.pob_slot:
        b_svc = ninja_svc._ensure_build_service()
        snap = common.save_pob_slot_snapshot(b_svc, imp.pob_slot)
        out["snapshot_path"] = str(snap)
    return project_ninja_character(out, full=full)


@common._mcp_tool
def poe2_ninja_snapshots(
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Query live poe.ninja PoE2 build-index-state & snapshot-versions across SC/HC/SSF/HCSSF."""
    return common._safe_tool_call(
        lambda: execute_ninja_snapshots(league=league, force_refresh=force_refresh)
    )


@common._mcp_tool
def poe2_ninja_search(
    league: str = DEFAULT_LEAGUE,
    preset: Literal["sleeper", "zoom_mapper", "league_start", "boss_killer", "hc_tank"]
    | None = None,
    class_name: str | None = None,
    ascendancy: str | None = None,
    skill: str | None = None,
    support_gem: str | None = None,
    unique_item: str | None = None,
    exclude_uniques: list[str] | str | None = None,
    max_uniques: int | None = None,
    keystone: str | None = None,
    weapon_type: str | None = None,
    min_dps: float | None = None,
    min_ehp: float | None = None,
    sort_by: Literal["dps", "ehp", "level", "es", "life", "sleeper", "mobility"] | None = None,
    ssf_viable_first: bool = False,
    limit: int = 15,
    refresh_live_top: int = 0,
    include_pob_code: bool = False,
) -> dict[str, Any]:
    """Search PoE2 Forbidden Rites builds with presets, !negation, and pre-audited PoB2 metrics."""
    return common._safe_tool_call(
        lambda: execute_ninja_search(
            league=league,
            preset=preset,
            class_name=class_name,
            ascendancy=ascendancy,
            skill=skill,
            support_gem=support_gem,
            unique_item=unique_item,
            exclude_uniques=exclude_uniques,
            max_uniques=max_uniques,
            keystone=keystone,
            weapon_type=weapon_type,
            min_dps=min_dps,
            min_ehp=min_ehp,
            sort_by=sort_by,
            ssf_viable_first=ssf_viable_first,
            limit=limit,
            refresh_live_top=refresh_live_top,
            include_pob_code=include_pob_code,
        )
    )


@common._mcp_tool
def poe2_ninja_character(
    account_or_url: str,
    character: str | None = None,
    league: str = DEFAULT_LEAGUE,
    timemachine: str | None = None,
    probe_timeline: bool = False,
    load_into_pob: bool = False,
    slot: str = "main",
    audit: bool = False,
    force_refresh: bool = False,
    full: bool = False,
    lang: BuildLanguage | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Import a live poe.ninja character, probe time-machine timeline, or load/audit in PoB2."""
    return common._safe_tool_call(
        lambda: execute_ninja_character(
            account_or_url=account_or_url,
            character=character,
            league=league,
            timemachine=timemachine,
            probe_timeline=probe_timeline,
            load_into_pob=load_into_pob,
            slot=slot,
            audit=audit,
            force_refresh=force_refresh,
            full=full,
        ),
        lang=lang,
        open_browser=open_browser or None,
    )
