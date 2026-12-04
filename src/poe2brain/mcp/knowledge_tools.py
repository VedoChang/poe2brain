# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from poe2brain.config import (
    CN_IMPORT_HELP,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    GameRealm,
    LanguageCode,
    get_preferred_language,
    require_international,
    set_game_realm,
    set_preferred_language,
)
from poe2brain.knowledge import (
    RelicToolMode,
    TabletBudget,
    TabletToolMode,
    build_waystone_regex_plan,
    run_relic_tool,
    run_tablet_tool,
)
from poe2brain.mcp import common


@common._mcp_tool
def poe2_init(
    realm: GameRealm,
    lang: LanguageCode | None = None,
) -> dict[str, Any]:
    """Save the player's choice of 国服 (cn) or 国际服 (international) and optional language."""
    resolved_realm = GameRealm(realm)
    set_game_realm(resolved_realm)
    resolved_lang = set_preferred_language(lang) if lang is not None else get_preferred_language()
    return {"game_realm": resolved_realm.value, "language": resolved_lang}


@common._mcp_tool
def poe2_status() -> dict[str, Any]:
    """Verify PoE2 0.5.5 patch, default league, SQLite DB, headless PoB2, and update freshness."""

    def _run() -> dict[str, Any]:
        status = common.collect_engine_status()
        upd = status.update
        if upd and upd.should_notify and upd.latest_version and not upd.patch_outdated:
            from poe2brain.setup_tools import mark_update_notified

            mark_update_notified(upd.latest_version)
        return status.model_dump(mode="json")

    return common._safe_tool_call(_run, include_runtime_notices=False)


@common._mcp_tool
def poe2_search_knowledge(
    query: str,
    category: str | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """FTS5 + exact search across PoE2 0.5.5 mechanics, keywords, gems, uniques, and bases."""

    def _run() -> dict[str, Any]:
        records = common.get_knowledge_service().search(query, category=category, limit=limit)
        return {
            "query": query,
            "category": category,
            "count": len(records),
            "results": [r.model_dump(mode="json") for r in records],
        }

    return common._safe_tool_call(_run)


@common._mcp_tool
def poe2_explain_mechanic(topic: str, limit: int = 4, compact: bool = False) -> dict[str, Any]:
    """Return Patch 0.5.5 MechanicFact (poe1_trap, poe2_live_rule, formula) and GGG keywords."""
    return common._safe_tool_call(
        lambda: (
            common.get_knowledge_service()
            .explain_mechanic(topic, limit=limit, compact=compact)
            .model_dump(mode="json")
        )
    )


@common._mcp_tool
def poe2_inspect_gem(name: str) -> dict[str, Any]:
    """Inspect PoE2 active, Spirit, Meta, Tiered Support (I/II/III), and Lineage Support gems."""
    return common._safe_tool_call(
        lambda: common.get_knowledge_service().inspect_gem(name).model_dump(mode="json")
    )


@common._mcp_tool
def poe2_inspect_base(name: str, ilvl: int = 82) -> dict[str, Any]:
    """Inspect PoE2 base stats, implicits, T1 (display_tier=1) affixes, and PoE1/'Expert' traps."""
    return common._safe_tool_call(
        lambda: (
            common.get_knowledge_service()
            .inspect_base_item(name, ilvl=ilvl)
            .model_dump(mode="json")
        )
    )


@common._mcp_tool
def poe2_inspect_unique(name: str) -> dict[str, Any]:
    """Inspect PoE2 unique item base type, implicits, explicits, and is_chanceable status."""
    return common._safe_tool_call(
        lambda: common.get_knowledge_service().inspect_unique(name).model_dump(mode="json")
    )


@common._mcp_tool
def poe2_inspect_augment(query: str, limit: int = 8) -> dict[str, Any]:
    """Inspect PoE2 Runes, Soul Cores, Idols, Shaman Bonded bonuses, and Runeforge recipes."""

    def _run() -> dict[str, Any]:
        svc = common.get_knowledge_service()
        augments = svc.inspect_augment(query, limit=limit)
        recipes = svc.search_runeforge(query, limit=limit)
        return {
            "query": query,
            "augments": [a.model_dump(mode="json") for a in augments],
            "runeforge_recipes": [r.model_dump(mode="json") for r in recipes],
        }

    return common._safe_tool_call(_run)


def execute_inspect_ascendancy(
    *,
    name_or_class: str | None = None,
    class_filter: str | None = None,
    blind: bool = False,
    diff_from: str | None = None,
) -> dict[str, Any]:
    meta = common.get_meta_service()
    if name_or_class is not None and name_or_class.strip():
        return meta.inspect_ascendancy(
            name_or_class.strip(),
            blind=blind,
            diff_from=diff_from,
        ).model_dump(mode="json")
    if class_filter is not None and class_filter.strip():
        if diff_from:
            return meta.inspect_ascendancy(
                class_filter.strip(),
                blind=blind,
                diff_from=diff_from,
            ).model_dump(mode="json")
        ascs = meta.list_ascendancies(class_name=class_filter.strip(), blind=blind)
        return {
            "mode": "list",
            "patch": POE2_PATCH,
            "class_filter": class_filter.strip(),
            "blind": blind,
            "count": len(ascs),
            "ascendancies": [a.model_dump(mode="json") for a in ascs],
        }
    classes = meta.list_classes(blind=blind)
    ascs = meta.list_ascendancies(blind=blind)
    return {
        "mode": "list",
        "patch": POE2_PATCH,
        "blind": blind,
        "class_count": len(classes),
        "count": len(ascs),
        "classes": [c.model_dump(mode="json") for c in classes],
        "ascendancies": [a.model_dump(mode="json") for a in ascs],
    }


def execute_meta_ladder(
    *,
    league: str = DEFAULT_LEAGUE,
    top_n: int = 200,
    include_economy_signals: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    require_international("Ladder", CN_IMPORT_HELP)
    report = common.get_meta_service().get_ladder_meta(
        league=league,
        top_n=top_n,
        include_economy_signals=include_economy_signals,
        force_refresh=force_refresh,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_inspect_ascendancy(
    name_or_class: str | None = None,
    class_filter: str | None = None,
    blind: bool = False,
    diff_from: str | None = None,
) -> dict[str, Any]:
    """List 23 PoE2 0.5.5 Ascendancies or inspect notables, prereqs, choices, and patch diffs."""
    return common._safe_tool_call(
        lambda: execute_inspect_ascendancy(
            name_or_class=name_or_class,
            class_filter=class_filter,
            blind=blind,
            diff_from=diff_from,
        )
    )


def execute_waystone_regex(
    *,
    slot: str | None = None,
    archetypes: Sequence[str] | str | None = None,
    avoid_keywords: Sequence[str] | str | None = None,
    want_keywords: Sequence[str] | str | None = None,
    tablet_want_keywords: Sequence[str] | str | None = None,
    tablet_preset: str | None = None,
    vendor_preset: str | None = None,
    vendor_want_keywords: Sequence[str] | str | None = None,
    relic_preset: str | None = None,
    relic_want_keywords: Sequence[str] | str | None = None,
    stash_want_keywords: Sequence[str] | str | None = None,
    stash_avoid_keywords: Sequence[str] | str | None = None,
    stash_base_group: str | None = None,
    min_waystone_drop_pct: int = 120,
    min_pack_size_pct: int | None = 20,
    item_text: str | None = None,
    include_dangerous: bool = False,
    max_chars: int = 50,
) -> dict[str, Any]:
    build_payload: dict[str, Any] | None = None
    clean_slot = slot.strip() if (slot and slot.strip()) else None
    if clean_slot:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=clean_slot, require_existing=True)
        insp = svc.inspect_build(slot=clean_slot)
        build_payload = {
            **(insp.get("raw_pob_stats") or {}),
            **insp["stats"].model_dump(mode="json"),
        }

    arch_list = common._coerce_csv_or_list(archetypes) or None
    avoid_list = common._coerce_csv_or_list(avoid_keywords) or None
    want_list = common._coerce_csv_or_list(want_keywords) or None
    tablet_list = common._coerce_csv_or_list(tablet_want_keywords) or None
    vendor_list = common._coerce_csv_or_list(vendor_want_keywords) or None
    relic_list = common._coerce_csv_or_list(relic_want_keywords) or None
    stash_want_list = common._coerce_csv_or_list(stash_want_keywords) or None
    stash_avoid_list = common._coerce_csv_or_list(stash_avoid_keywords) or None
    clean_item = item_text.strip() if (item_text and item_text.strip()) else None

    plan = build_waystone_regex_plan(
        build=build_payload,
        archetypes=arch_list,
        avoid_keywords=avoid_list,
        want_keywords=want_list,
        tablet_want_keywords=tablet_list,
        tablet_preset=tablet_preset,
        vendor_preset=vendor_preset,
        vendor_want_keywords=vendor_list,
        relic_preset=relic_preset,
        relic_want_keywords=relic_list,
        stash_want_keywords=stash_want_list,
        stash_avoid_keywords=stash_avoid_list,
        stash_base_group=stash_base_group,
        min_waystone_drop_pct=min_waystone_drop_pct,
        min_pack_size_pct=min_pack_size_pct,
        waystone_item=clean_item,
        include_dangerous=include_dangerous,
        max_chars=max_chars,
        db=common.get_knowledge_service().db,
    )
    out = plan.model_dump(mode="json")
    out["slot"] = clean_slot
    return out


@common._mcp_tool
def poe2_meta_ladder(
    league: str = DEFAULT_LEAGUE,
    top_n: int = 200,
    include_economy_signals: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Get live PoE2 SC/HC/SSF/HCSSF ladder shares, Ascendancy tier rankings, and chase demand."""
    return common._safe_tool_call(
        lambda: execute_meta_ladder(
            league=league,
            top_n=top_n,
            include_economy_signals=include_economy_signals,
            force_refresh=force_refresh,
        )
    )


@common._mcp_tool
def poe2_waystone_regex(
    slot: str | None = None,
    archetypes: list[str] | str | None = None,
    avoid_keywords: list[str] | str | None = None,
    want_keywords: list[str] | str | None = None,
    tablet_want_keywords: list[str] | str | None = None,
    tablet_preset: str | None = None,
    vendor_preset: str | None = None,
    vendor_want_keywords: list[str] | str | None = None,
    relic_preset: str | None = None,
    relic_want_keywords: list[str] | str | None = None,
    stash_want_keywords: list[str] | str | None = None,
    stash_avoid_keywords: list[str] | str | None = None,
    stash_base_group: str | None = None,
    min_waystone_drop_pct: int = 120,
    min_pack_size_pct: int | None = 20,
    item_text: str | None = None,
    include_dangerous: bool = False,
    max_chars: int = 50,
) -> dict[str, Any]:
    """Compile general <=50-char PoE2 Stash, Vendor, Crafting, Tablet, Relic & Waystone regexes."""
    return common._safe_tool_call(
        lambda: execute_waystone_regex(
            slot=slot,
            archetypes=archetypes,
            avoid_keywords=avoid_keywords,
            want_keywords=want_keywords,
            tablet_want_keywords=tablet_want_keywords,
            tablet_preset=tablet_preset,
            vendor_preset=vendor_preset,
            vendor_want_keywords=vendor_want_keywords,
            relic_preset=relic_preset,
            relic_want_keywords=relic_want_keywords,
            stash_want_keywords=stash_want_keywords,
            stash_avoid_keywords=stash_avoid_keywords,
            stash_base_group=stash_base_group,
            min_waystone_drop_pct=min_waystone_drop_pct,
            min_pack_size_pct=min_pack_size_pct,
            item_text=item_text,
            include_dangerous=include_dangerous,
            max_chars=max_chars,
        )
    )


def execute_tablet_plan(
    *,
    mode: TabletToolMode = "plan",
    goal: str = "currency",
    slots: int = 3,
    budget: TabletBudget = "mid",
    avoid_mechanics: list[str] | str | None = None,
    tablet: str | None = None,
    item_text: str | None = None,
    tablets: list[str] | str | None = None,
    want: list[str] | str | None = None,
    avoid: list[str] | str | None = None,
    preset: str | None = None,
    max_chars: int = 50,
) -> dict[str, Any]:
    report = run_tablet_tool(
        mode=mode,
        goal=goal,
        slots=slots,
        budget=budget,
        avoid_mechanics=avoid_mechanics,
        tablet=tablet,
        item_text=item_text,
        tablets=tablets,
        want=want,
        avoid=avoid,
        preset=preset,
        max_chars=max_chars,
        db_path=common.get_knowledge_service().db.db_path,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_tablet_plan(
    mode: TabletToolMode = "plan",
    goal: str = "currency",
    slots: int = 3,
    budget: TabletBudget = "mid",
    avoid_mechanics: list[str] | str | None = None,
    tablet: str | None = None,
    item_text: str | None = None,
    tablets: list[str] | str | None = None,
    want: list[str] | str | None = None,
    avoid: list[str] | str | None = None,
    preset: str | None = None,
    max_chars: int = 50,
) -> dict[str, Any]:
    """Plan, inspect, or compile <=50-char stash regexes for PoE2 0.5.5 Precursor Tablets."""
    return common._safe_tool_call(
        lambda: execute_tablet_plan(
            mode=mode,
            goal=goal,
            slots=slots,
            budget=budget,
            avoid_mechanics=avoid_mechanics,
            tablet=tablet,
            item_text=item_text,
            tablets=tablets,
            want=want,
            avoid=avoid,
            preset=preset,
            max_chars=max_chars,
        )
    )


def execute_relic_plan(
    *,
    mode: RelicToolMode = "plan",
    goal: str = "honour_cap",
    altar: str = "full",
    cols: int | None = None,
    rows: int | None = None,
    honour_res_cap: float = 75.0,
    item_text: str | None = None,
    relic: str | None = None,
    max_chars: int = 50,
) -> dict[str, Any]:
    report = run_relic_tool(
        mode=mode,
        goal=goal,
        altar=altar,
        cols=cols,
        rows=rows,
        honour_res_cap=honour_res_cap,
        item_text=item_text,
        relic=relic,
        max_chars=max_chars,
        db_path=common.get_knowledge_service().db.db_path,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_relic_plan(
    mode: RelicToolMode = "plan",
    goal: str = "honour_cap",
    altar: str = "full",
    cols: int | None = None,
    rows: int | None = None,
    honour_res_cap: float = 75.0,
    item_text: str | None = None,
    relic: str | None = None,
    max_chars: int = 50,
) -> dict[str, Any]:
    """Plan, exact-pack (2D altar grid), or inspect Trial of the Sekhemas Relics + <=50c regex."""
    return common._safe_tool_call(
        lambda: execute_relic_plan(
            mode=mode,
            goal=goal,
            altar=altar,
            cols=cols,
            rows=rows,
            honour_res_cap=honour_res_cap,
            item_text=item_text,
            relic=relic,
            max_chars=max_chars,
        )
    )
