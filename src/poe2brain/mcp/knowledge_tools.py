# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any

from pydantic import Field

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
    POE2_STASH_REGEX_MAX_CHARS,
    RegexDomain,
    RelicToolMode,
    TabletBudget,
    TabletToolMode,
    build_poe2_regex,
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
    """FTS5 + exact search across PoE2 0.5.5 mechanics, keywords, gems, uniques, bases & beasts."""

    def _run() -> dict[str, Any]:
        cat_norm = category.strip().lower() if category else ""
        if cat_norm in ("companion", "companions", "tameable", "beast", "beasts"):
            return execute_inspect_companion(
                query=query,
                tameable=(cat_norm in ("tameable", "beast", "beasts")),
                limit=limit,
            )
        records = common.get_knowledge_service().search(query, category=category, limit=limit)
        return {
            "query": query,
            "category": category,
            "count": len(records),
            "results": [r.model_dump(mode="json") for r in records],
        }

    return common._safe_tool_call(_run)


def execute_explain_mechanic(
    topic: str = "",
    *,
    limit: int = 4,
    compact: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    svc = common.get_knowledge_service()
    clean_topic = topic.strip() if topic else ""
    if verify:
        report = svc.verify_mechanics(
            topic=clean_topic or None,
            limit=limit if clean_topic else 0,
        ).model_dump(mode="json")
        if clean_topic:
            expl = svc.explain_mechanic(clean_topic, limit=limit, compact=compact).model_dump(
                mode="json"
            )
            report["facts"] = expl["facts"]
            report["keywords"] = expl["keywords"]
            report["trap_warnings"] = expl["trap_warnings"]
        return report
    return svc.explain_mechanic(clean_topic, limit=limit, compact=compact).model_dump(mode="json")


@common._mcp_tool
def poe2_explain_mechanic(
    topic: str = "",
    limit: int = 4,
    compact: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    """Return Patch 0.5.5 MechanicFact (poe1_trap, poe2_live_rule, formula) or --verify probes."""
    return common._safe_tool_call(
        lambda: execute_explain_mechanic(topic, limit=limit, compact=compact, verify=verify)
    )


def execute_inspect_companion(
    *,
    query: str | None = None,
    tameable: bool = False,
    category: str | None = None,
    max_spirit: int | None = None,
    max_spirit_pct: float | None = None,
    limit: int = 15,
) -> dict[str, Any]:
    """Search PoE2 0.5.5 Spectres & Tame Beast companions from verified SQLite gamedata."""
    return (
        common.get_knowledge_service()
        .inspect_companion(
            query,
            tameable=tameable,
            category=category,
            max_spirit=max_spirit,
            max_spirit_pct=max_spirit_pct,
            limit=limit,
        )
        .model_dump(mode="json")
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


def execute_regex(
    *,
    domain: RegexDomain = "auto",
    preset: str | None = None,
    must_match: Sequence[str] | str | None = None,
    any_match: Sequence[str] | str | None = None,
    exclude: Sequence[str] | str | None = None,
    item_class: Sequence[str] | str | None = None,
    base_name: Sequence[str] | str | None = None,
    rarity: Sequence[str] | str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_req_level: int | None = None,
    max_req_level: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    min_sockets: int | None = None,
    corrupted: bool | None = None,
    unidentified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    mirrored: bool | None = None,
    sanctified: bool | None = None,
    exceptional: bool | None = None,
    min_tier: int | None = None,
    max_tier: int | None = None,
    min_revives: int | None = None,
    max_revives: int | None = None,
    min_waystone_drop: int | None = None,
    min_pack_size: int | None = None,
    min_item_rarity: int | None = None,
    min_monster_rarity: int | None = None,
    min_monster_effectiveness: int | None = None,
    delirious: bool | None = None,
    min_delirious: int | None = None,
    min_uses: int | None = None,
    max_uses: int | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    avoid_hazards: bool = False,
    archetypes: Sequence[str] | str | None = None,
    slot: str | None = None,
    include_dangerous: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    round_down_10: bool = False,
    test_items: Sequence[str] | str | None = None,
    list_presets: bool = False,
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

    test_list: list[str] | None = None
    if isinstance(test_items, str):
        if test_items.strip():
            test_list = [test_items.strip()]
    elif test_items:
        test_list = [str(x).strip() for x in test_items if str(x).strip()]

    result = build_poe2_regex(
        domain=domain,
        preset=preset,
        must_match=common._coerce_csv_or_list(must_match) or None,
        any_match=common._coerce_csv_or_list(any_match) or None,
        exclude=common._coerce_csv_or_list(exclude) or None,
        item_class=common._coerce_csv_or_list(item_class) or None,
        base_name=common._coerce_csv_or_list(base_name) or None,
        rarity=common._coerce_csv_or_list(rarity) or None,
        min_ilvl=min_ilvl,
        max_ilvl=max_ilvl,
        min_req_level=min_req_level,
        max_req_level=max_req_level,
        min_quality=min_quality,
        max_quality=max_quality,
        min_sockets=min_sockets,
        corrupted=corrupted,
        unidentified=unidentified,
        fractured=fractured,
        desecrated=desecrated,
        mirrored=mirrored,
        sanctified=sanctified,
        exceptional=exceptional,
        min_tier=min_tier,
        max_tier=max_tier,
        min_revives=min_revives,
        max_revives=max_revives,
        min_waystone_drop=min_waystone_drop,
        min_pack_size=min_pack_size,
        min_item_rarity=min_item_rarity,
        min_monster_rarity=min_monster_rarity,
        min_monster_effectiveness=min_monster_effectiveness,
        delirious=delirious,
        min_delirious=min_delirious,
        min_uses=min_uses,
        max_uses=max_uses,
        min_gem_level=min_gem_level,
        max_gem_level=max_gem_level,
        avoid_hazards=avoid_hazards,
        archetypes=common._coerce_csv_or_list(archetypes) or None,
        build=build_payload,
        include_dangerous=include_dangerous,
        max_chars=max_chars,
        round_down_10=round_down_10,
        test_items=test_list,
        list_presets=list_presets,
        db=common.get_knowledge_service().db,
    )
    out = result.model_dump(mode="json", exclude_none=True)
    if clean_slot is not None:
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
def poe2_regex(
    domain: Annotated[
        RegexDomain,
        Field(
            description=(
                "Target domain (auto-inferred when omitted): auto, item, vendor, waystone, "
                "tablet, relic, jewel, flask, charm, gem, stash."
            )
        ),
    ] = "auto",
    preset: Annotated[
        str | None,
        Field(
            description=(
                "Optional preset name (set list_presets=True to list all; omit for custom)."
            )
        ),
    ] = None,
    must_match: Annotated[
        list[str] | str | None,
        Field(
            description=(
                "AND clauses (all must match). Accepts mod names, EN/ZH shorthands, numeric bounds "
                "('movement speed >= 30', '+4 spell skills', 'pack size >= 6'), SQLite mod tiers "
                "('t1-t2 chaos resistance', 't1 maximum life'), header checks, or raw 're:...'."
            )
        ),
    ] = None,
    any_match: Annotated[
        list[str] | str | None,
        Field(description="OR clauses (at least one must match; same syntax as must_match)."),
    ] = None,
    exclude: Annotated[
        list[str] | str | None,
        Field(description='NOT clauses compiled into PoE2 !"..." exclusion; same syntax.'),
    ] = None,
    item_class: Annotated[
        list[str] | str | None,
        Field(description="Item classes/slots (e.g. ['Boots'], ['Rings','Amulets'], ['Wands'])."),
    ] = None,
    base_name: Annotated[
        list[str] | str | None,
        Field(
            description=(
                "Base names (e.g. ['Breach Precursor Tablet'], ['Urn Relic'], ['Sapphire'])."
            )
        ),
    ] = None,
    rarity: Annotated[
        list[str] | str | None,
        Field(description="Item rarities: normal, magic, rare, unique."),
    ] = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_req_level: int | None = None,
    max_req_level: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    min_sockets: int | None = None,
    corrupted: bool | None = None,
    unidentified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    mirrored: bool | None = None,
    sanctified: bool | None = None,
    exceptional: bool | None = None,
    min_tier: int | None = None,
    max_tier: int | None = None,
    min_revives: int | None = None,
    max_revives: int | None = None,
    min_waystone_drop: int | None = None,
    min_pack_size: int | None = None,
    min_item_rarity: int | None = None,
    min_monster_rarity: int | None = None,
    min_monster_effectiveness: int | None = None,
    delirious: bool | None = None,
    min_delirious: int | None = None,
    min_uses: int | None = None,
    max_uses: int | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    avoid_hazards: Annotated[
        bool,
        Field(
            description="Opt-in Waystone hazard exclusions (leave False unless requested)."
        ),
    ] = False,
    archetypes: Annotated[
        list[str] | str | None,
        Field(
            description=(
                "Opt-in Waystone hazard archetypes (es_ci, mana_heavy, leech, crit, evasion)."
            )
        ),
    ] = None,
    slot: str | None = None,
    include_dangerous: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    round_down_10: bool = False,
    test_items: Annotated[
        list[str] | str | None,
        Field(description="Optional Ctrl+C item tooltip(s) to verify against compiled regex."),
    ] = None,
    list_presets: bool = False,
) -> dict[str, Any]:
    """Build verified PoE2 stash/vendor/item/map/tablet/relic/jewel/gem search regexes (<=250c)."""
    return common._safe_tool_call(
        lambda: execute_regex(
            domain=domain,
            preset=preset,
            must_match=must_match,
            any_match=any_match,
            exclude=exclude,
            item_class=item_class,
            base_name=base_name,
            rarity=rarity,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
            min_req_level=min_req_level,
            max_req_level=max_req_level,
            min_quality=min_quality,
            max_quality=max_quality,
            min_sockets=min_sockets,
            corrupted=corrupted,
            unidentified=unidentified,
            fractured=fractured,
            desecrated=desecrated,
            mirrored=mirrored,
            sanctified=sanctified,
            exceptional=exceptional,
            min_tier=min_tier,
            max_tier=max_tier,
            min_revives=min_revives,
            max_revives=max_revives,
            min_waystone_drop=min_waystone_drop,
            min_pack_size=min_pack_size,
            min_item_rarity=min_item_rarity,
            min_monster_rarity=min_monster_rarity,
            min_monster_effectiveness=min_monster_effectiveness,
            delirious=delirious,
            min_delirious=min_delirious,
            min_uses=min_uses,
            max_uses=max_uses,
            min_gem_level=min_gem_level,
            max_gem_level=max_gem_level,
            avoid_hazards=avoid_hazards,
            archetypes=archetypes,
            slot=slot,
            include_dangerous=include_dangerous,
            max_chars=max_chars,
            round_down_10=round_down_10,
            test_items=test_items,
            list_presets=list_presets,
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
