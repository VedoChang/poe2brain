# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import base64
import zlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from poe2brain.config import CN_IMPORT_HELP, DEFAULT_LEAGUE, GameRealm, get_game_realm
from poe2brain.knowledge.zh_aliases import BuildLanguage
from poe2brain.mcp import common
from poe2brain.ninja import decode_pob2_code_to_xml


@common._mcp_tool
def poe2_pob_load(
    source: str,
    slot: str = "main",
    level: int | None = None,
    lang: BuildLanguage | None = None,
    skill_group: int | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Load a PoB code, converted 国服 page, share URL, XML or .build.

    Use skill_group from skill_groups when the player identifies their main skill.
    """

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        stats = svc.load_build(source, slot=slot, level=level, skill_group=skill_group)
        common.save_pob_slot_snapshot(svc, slot)
        out = stats.model_dump(mode="json")
        out["slot"] = slot
        return out

    return common._safe_tool_call(_run, lang=lang, open_browser=open_browser or None)


@common._mcp_tool
def poe2_pob_stats(
    slot: str = "main",
    lang: BuildLanguage | None = None,
    full: bool = False,
) -> dict[str, Any]:
    """Extract FullDPS, TotalEHP, Life/ES/Mana, Spirit, resists, Block, Deflection, and Armour."""

    def _run() -> dict[str, Any]:
        from poe2brain.pob.slim import project_pob_stats

        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        out = svc.get_stats(slot=slot).model_dump(mode="json")
        out["slot"] = slot
        return project_pob_stats(out, full=full)

    return common._safe_tool_call(_run, lang=lang)


@common._mcp_tool
def poe2_pob_audit(
    source: str | None = None,
    slot: str = "main",
    apply_dewater: bool = False,
    lang: BuildLanguage | None = None,
    open_browser: bool = False,
    skill_group: int | None = None,
    overcap_target: int = 15,
    full: bool = False,
) -> dict[str, Any]:
    """Dewatering audit: strip PoB-warrior config inflation vs sustainable Pinnacle stats."""

    def _run() -> dict[str, Any]:
        from poe2brain.pob.slim import project_pob_audit

        svc = common.get_build_service()
        if source:
            svc.load_build(source, slot=slot, skill_group=skill_group)
            common.save_pob_slot_snapshot(svc, slot)
        else:
            common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        audit = svc.audit_build(
            slot=slot,
            apply_dewater=apply_dewater,
            skill_group=skill_group,
            overcap_target=overcap_target,
            lang=lang,
        )
        if apply_dewater:
            common.save_pob_slot_snapshot(svc, slot)
        return project_pob_audit(audit.model_dump(mode="json"), full=full)

    return common._safe_tool_call(_run, lang=lang, open_browser=open_browser or None)


def _normalize_pob2_item_text(item_text: str) -> str:
    from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

    translated = normalize_cn_item_text(item_text)
    return common.normalize_item_text_for_pob2(translated)


@common._mcp_tool
def poe2_pob_eval_item(
    equip_slot: str,
    item_text: str,
    slot: str = "main",
    price_exalted: float | None = None,
) -> dict[str, Any]:
    """Evaluate a candidate item non-destructively via PoB2 GetMiscCalculator()."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        pob_text = _normalize_pob2_item_text(item_text)
        diff = svc.diff_item(
            pob_text,
            target_slot=equip_slot,
            slot=slot,
            price_exalted=price_exalted,
        )
        return diff.model_dump(mode="json")

    return common._safe_tool_call(_run)


@common._mcp_tool
def poe2_pob_stat_weights(
    equip_slot: str,
    objective: str = "balanced",
    slot: str = "main",
    league: str = DEFAULT_LEAGUE,
    max_exalted: float | None = None,
    securable_only: bool = True,
) -> dict[str, Any]:
    """Compute marginal PoB2 stat weights for an equipment slot and build a trade2 filter."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        metric = common.normalize_pob_objective(objective)
        weights = svc.compute_slot_trade_weights(
            equip_slot,
            build_slot=slot,
            metric=metric,
            league=league,
            max_price_exalted=max_exalted,
            securable_only=securable_only,
        )
        return weights.model_dump(mode="json")

    return common._safe_tool_call(_run)


@common._mcp_tool
def poe2_pob_suggest_nodes(
    mode: Literal["perPoint", "total", "anoint", "megalomaniac", "search"] = "perPoint",
    slot: str = "main",
    top: int = 10,
    stat: str = "FullDPS",
    max_path_dist: int = 8,
    include_keystones: bool = False,
    query: str | None = None,
    budget_points: int = 0,
    max_exalted: float | None = None,
    securable_only: bool = True,
    league: str = DEFAULT_LEAGUE,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Rank reachable notables, anoints, Megalomaniac combos, or search/path the passive tree."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        if mode == "search" or query:
            if not query:
                raise ValueError(
                    "Pass `query` (e.g. 'Chaos Resistance', 'Spirit', '格挡') for mode='search'."
                )
            rep = svc.search_passive_tree(
                query,
                slot=slot,
                max_path_dist=max(max_path_dist, 30),
                top_n=top,
                budget_points=budget_points,
            )
            return rep.model_dump(mode="json")
        if mode == "megalomaniac":
            rep = svc.find_megalomaniac_upgrades(
                slot=slot,
                stat=stat,
                top_notables=max(top, 15),
                top_combos=top,
                max_exalted=max_exalted,
                securable_only=securable_only,
                league=league,
            )
            out = rep.model_dump(mode="json")
            out["mode"] = "megalomaniac"
            return out
        nodes = svc.rank_passive_upgrades(
            slot=slot,
            mode=mode,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top,
            include_keystones=include_keystones,
        )
        cur_stats = svc.get_stats(slot=slot)
        uncapped: dict[str, float] = {}
        for rname, gap in (
            ("fire", cur_stats.missing_fire_resist),
            ("cold", cur_stats.missing_cold_resist),
            ("lightning", cur_stats.missing_lightning_resist),
        ):
            if gap > 0:
                uncapped[rname] = round(gap, 1)
        payload: dict[str, Any] = {
            "slot": slot,
            "mode": mode,
            "stat": stat,
            "count": len(nodes),
            "upgrades": [n.model_dump(mode="json") for n in nodes],
        }
        if cur_stats.level >= 45 and uncapped:
            payload["survival_check"] = {
                "level": cur_stats.level,
                "fire_resist": cur_stats.fire_resist,
                "cold_resist": cur_stats.cold_resist,
                "lightning_resist": cur_stats.lightning_resist,
                "chaos_resist": cur_stats.chaos_resist,
                "missing_elemental_resistances": uncapped,
                "life": cur_stats.life,
                "energy_shield": cur_stats.energy_shield,
                "total_ehp": cur_stats.total_ehp,
                "note": (
                    "Elemental resistances are below cap after Act/Endgame penalties; "
                    "plan gear/rune/passive resistance budget alongside pure DPS nodes."
                ),
            }
        return payload

    return common._safe_tool_call(_run, lang=lang)


@common._mcp_tool
def poe2_pob_optimize_runes(
    slot: str = "main",
    objective: Literal["balanced", "dps", "ehp", "spirit", "rarity"] = "balanced",
    max_budget_exalted: float | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    equip_slot: str | None = None,
) -> dict[str, Any]:
    """Solve Resist Tetris & optimal Armour/Weapon Rune and Soul Core sockets in PoB2."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        rep = svc.optimize_rune_sockets(
            slot=slot,
            objective=objective,
            max_budget_exalted=max_budget_exalted,
            league=league,
            offline_prices=offline_prices,
            equip_slot=equip_slot,
        )
        return rep.model_dump(mode="json")

    return common._safe_tool_call(_run)


def execute_pob_compare(
    *,
    slot_a: str = "early",
    slot_b: str = "main",
    dewater: bool = False,
    attribute: bool = False,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot_a, require_existing=True)
    common.ensure_pob_slot_loaded(svc, slot=slot_b, require_existing=True)
    if dewater and attribute and hasattr(svc, "_reuse_dewatered_stats"):
        from poe2brain.pob.what_if import _export_dewatered_snapshot

        dw_a = _export_dewatered_snapshot(svc, slot_a)
        dw_b = _export_dewatered_snapshot(svc, slot_b)
        with svc._reuse_dewatered_stats({slot_a: dw_a[2], slot_b: dw_b[2]}):
            comp = svc.compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=True)
        out = comp.model_dump(mode="json")
        attr = svc._attribute_compare_slots(
            slot_a=slot_a,
            slot_b=slot_b,
            dewater=True,
            precomputed_a=dw_a,
            precomputed_b=dw_b,
        )
        out["attribution"] = attr.model_dump(mode="json")
        return out

    comp = svc.compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
    out = comp.model_dump(mode="json")
    if attribute:
        attr = svc._attribute_compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
        out["attribution"] = attr.model_dump(mode="json")
    return out


def execute_pob_hc_audit(
    *,
    source: str | None = None,
    slot: str = "main",
    top_nodes: int = 5,
    apply_dewater: bool = False,
    overcap_target: int = 15,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    svc = common.get_build_service()
    if source and source.strip():
        svc.load_build(source.strip(), slot=slot)
        common.save_pob_slot_snapshot(svc, slot)
    else:
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.audit_hc_rip_risks(
        slot=slot,
        apply_dewater=apply_dewater,
        top_defensive_nodes=top_nodes,
        overcap_target=overcap_target,
        lang=lang,
    )
    if apply_dewater:
        common.save_pob_slot_snapshot(svc, slot)
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_pob_compare(
    slot_a: str = "early",
    slot_b: str = "main",
    dewater: bool = False,
    attribute: bool = False,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Compare two loaded PoB2 slots across DPS/EHP, gear, skills, passives, and Gold respec."""
    return common._safe_tool_call(
        lambda: execute_pob_compare(
            slot_a=slot_a,
            slot_b=slot_b,
            dewater=dewater,
            attribute=attribute,
        ),
        lang=lang,
    )


@common._mcp_tool
def poe2_pob_hc_audit(
    source: str | None = None,
    slot: str = "main",
    top_nodes: int = 5,
    apply_dewater: bool = False,
    overcap_target: int = 15,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Audit Hardcore Pinnacle Boss one-shot Max Hits, Bleed/Poison ES bypass, & Gold respecs."""
    return common._safe_tool_call(
        lambda: execute_pob_hc_audit(
            source=source,
            slot=slot,
            top_nodes=top_nodes,
            apply_dewater=apply_dewater,
            overcap_target=overcap_target,
            lang=lang,
        ),
        lang=lang,
    )


def execute_pob_calc_breakdown(
    *,
    query: str,
    slot: str = "main",
    skill_group: int | None = None,
    max_mods: int = 40,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.explain_calc(
        query,
        slot=slot,
        skill_group=skill_group,
        max_mods=max_mods,
    )
    return report.model_dump(mode="json")


def execute_pob_supports(
    *,
    slot: str = "main",
    group_index: int | None = None,
    replace_gem_slot: int | None = None,
    replace_gem: str | None = None,
    best_swap: bool = False,
    dewater: bool = False,
    max_tier: int | None = None,
    include_lineage: bool = True,
    exclude_lineage_conflicts: bool = False,
    top_n: int = 15,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.rank_support_gems(
        slot=slot,
        group_index=group_index,
        replace_gem_slot=replace_gem_slot,
        replace_gem=replace_gem,
        best_swap=best_swap,
        dewater=dewater,
        max_tier=max_tier,
        include_lineage=include_lineage,
        exclude_lineage_conflicts=exclude_lineage_conflicts,
        top_n=top_n,
    )
    return report.model_dump(mode="json")


def execute_pob_radius_jewels(
    *,
    jewel_name: str = "Controlled Metamorphosis",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.rank_radius_jewels(
        jewel_name=jewel_name,
        slot=slot,
        stat=stat,
        max_path_dist=max_path_dist,
        top_n=top_n,
    )
    return report.model_dump(mode="json")


def execute_pob_what_if(
    *,
    slot: str = "main",
    equip_items: Mapping[str, str] | Sequence[str] | None = None,
    edit_slot: str | None = None,
    add_mod_lines: Sequence[str] | str | None = None,
    remove_mod_substrings: Sequence[str] | str | None = None,
    set_quality: int | None = None,
    alloc_node_ids: Sequence[int] | None = None,
    dealloc_node_ids: Sequence[int] | None = None,
    set_config: Mapping[str, Any] | Sequence[str] | str | None = None,
    level: int | None = None,
    borrow_from_slot: str | None = None,
    borrow_slots: Sequence[str] | str | None = None,
    borrow_main_skill: bool = False,
    include_scenario_matrix: bool = False,
    apply: bool = False,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    if borrow_from_slot:
        common.ensure_pob_slot_loaded(svc, slot=borrow_from_slot, require_existing=True)

    resolved_equips: dict[str, str] = {}
    if isinstance(equip_items, Mapping):
        for eq_s, raw_txt in equip_items.items():
            resolved_equips[str(eq_s)] = _normalize_pob2_item_text(str(raw_txt))
    elif equip_items:
        for entry in equip_items:
            if "=" not in entry:
                raise ValueError(f"Expected 'Slot=ItemTextOrPath' for equip_items, got {entry!r}")
            eq_s, rhs = entry.split("=", 1)
            rhs_str = rhs.strip()
            cand_p = Path(rhs_str).expanduser()
            if "\n" not in rhs_str and cand_p.is_file():
                rhs_str = cand_p.read_text(encoding="utf-8")
            resolved_equips[eq_s.strip()] = _normalize_pob2_item_text(
                rhs_str.replace("\\n", "\n")
            )

    report = svc.what_if(
        slot=slot,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=common._coerce_str_list(add_mod_lines) or None,
        remove_mod_substrings=common._coerce_str_list(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=common.parse_config_kv_pairs(set_config) or None,
        level=level,
        borrow_from_slot=borrow_from_slot,
        borrow_slots=common._coerce_csv_or_list(borrow_slots) or None,
        borrow_main_skill=borrow_main_skill,
        include_scenario_matrix=include_scenario_matrix,
        apply=apply,
    )
    if apply and report.applied:
        common.save_pob_slot_snapshot(svc, slot)
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_pob_calc_breakdown(
    query: str = "FullDPS",
    slot: str = "main",
    skill_group: int | None = None,
    max_mods: int = 40,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Explain exact PoB2 calculation formulas & modifier provenance (BASE/INC/MORE/FLAG)."""
    return common._safe_tool_call(
        lambda: execute_pob_calc_breakdown(
            query=query,
            slot=slot,
            skill_group=skill_group,
            max_mods=max_mods,
        ),
        lang=lang,
    )


@common._mcp_tool
def poe2_pob_supports(
    slot: str = "main",
    group_index: int | None = None,
    replace_gem_slot: int | None = None,
    replace_gem: str | None = None,
    best_swap: bool = False,
    dewater: bool = False,
    max_tier: int | None = None,
    include_lineage: bool = True,
    exclude_lineage_conflicts: bool = False,
    top_n: int = 15,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Rank compatible PoE2 0.5.5 Support Gems (Tier I-III + Lineage) with Mana/Spirit checks."""
    return common._safe_tool_call(
        lambda: execute_pob_supports(
            slot=slot,
            group_index=group_index,
            replace_gem_slot=replace_gem_slot,
            replace_gem=replace_gem,
            best_swap=best_swap,
            dewater=dewater,
            max_tier=max_tier,
            include_lineage=include_lineage,
            exclude_lineage_conflicts=exclude_lineage_conflicts,
            top_n=top_n,
        ),
        lang=lang,
    )


@common._mcp_tool
def poe2_pob_radius_jewels(
    jewel_name: str = "Controlled Metamorphosis",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> dict[str, Any]:
    """Rank Passive Tree Jewel Sockets & rings for Controlled Metamorphosis / Against Darkness."""
    return common._safe_tool_call(
        lambda: execute_pob_radius_jewels(
            jewel_name=jewel_name,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
        )
    )


@common._mcp_tool
def poe2_pob_what_if(
    slot: str = "main",
    equip_items: dict[str, str] | list[str] | None = None,
    edit_slot: str | None = None,
    add_mod_lines: list[str] | str | None = None,
    remove_mod_substrings: list[str] | str | None = None,
    set_quality: int | None = None,
    alloc_node_ids: list[int] | None = None,
    dealloc_node_ids: list[int] | None = None,
    set_config: dict[str, Any] | list[str] | str | None = None,
    level: int | None = None,
    borrow_from_slot: str | None = None,
    borrow_slots: list[str] | str | None = None,
    borrow_main_skill: bool = False,
    include_scenario_matrix: bool = False,
    apply: bool = False,
) -> dict[str, Any]:
    """Run compound PoB2 what-if simulations (multi-slot, mod edits, nodes, level, ref borrow)."""
    return common._safe_tool_call(
        lambda: execute_pob_what_if(
            slot=slot,
            equip_items=equip_items,
            edit_slot=edit_slot,
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
            alloc_node_ids=alloc_node_ids,
            dealloc_node_ids=dealloc_node_ids,
            set_config=set_config,
            level=level,
            borrow_from_slot=borrow_from_slot,
            borrow_slots=borrow_slots,
            borrow_main_skill=borrow_main_skill,
            include_scenario_matrix=include_scenario_matrix,
            apply=apply,
        )
    )


def execute_pob_import_local(
    *,
    name_or_path: str | None = None,
    builds_dir: str | None = None,
    slot: str = "main",
    list_only: bool = False,
) -> dict[str, Any]:
    from poe2brain.pob.local_sync import discover_local_pob2_builds, resolve_local_pob2_build

    dir_path = Path(builds_dir).expanduser() if builds_dir else None
    if list_only:
        return discover_local_pob2_builds(builds_dir=dir_path).model_dump(mode="json")

    target_xml = resolve_local_pob2_build(name_or_path, builds_dir=dir_path)
    svc = common.get_build_service()
    stats = svc.load_build(target_xml, slot=slot, name=target_xml.stem)
    common.save_pob_slot_snapshot(svc, slot=slot)
    return {
        "slot": slot,
        "source_path": str(target_xml),
        "build_name": target_xml.stem,
        "stats": stats.model_dump(mode="json"),
    }


def execute_pob_import_character(
    *,
    character_name: str | None = None,
    realm: str = "poe2",
    slot: str = "main",
    list_only: bool = False,
    oauth_action: Literal["status", "start", "complete"] | None = None,
    oauth_callback: str | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    from poe2brain.pob.oauth import GggOAuthClient

    if oauth_action is not None:
        oauth = GggOAuthClient()
        if oauth_action == "status":
            return oauth.status().model_dump(mode="json")
        if oauth_action == "start":
            return oauth.start_login(open_browser=open_browser).model_dump(mode="json")
        if oauth_action == "complete":
            if not oauth_callback:
                raise ValueError("Provide oauth_callback URL or code when oauth_action='complete'.")
            return oauth.complete_login(oauth_callback).model_dump(mode="json")

    from poe2brain.pob.cn import cn_export_name, wegame_share_code

    is_cn_url = bool(
        character_name
        and "://" in character_name
        and any(h in character_name.lower() for h in ("wegame.com.cn", "poe2db.tw/cn/qq_build"))
    )
    if get_game_realm() == GameRealm.CN or is_cn_url:
        if list_only or not character_name:
            return {"realm": "cn", "instructions": CN_IMPORT_HELP}
        source = character_name.strip()
        if "://" in source or source.lower().startswith("wegame.com.cn"):
            if not (wegame_share_code(source) or cn_export_name(source)):
                raise ValueError(CN_IMPORT_HELP)
        else:
            try:
                source = decode_pob2_code_to_xml(source)
            except ValueError:
                raise ValueError(CN_IMPORT_HELP) from None
        svc = common.get_build_service()
        stats = svc.load_build(source, slot=slot)
        common.save_pob_slot_snapshot(svc, slot)
        return {"realm": "cn", "slot": slot, "stats": stats.model_dump(mode="json")}

    oauth = GggOAuthClient()
    if list_only or not character_name:
        chars = oauth.list_characters(realm=realm)
        return {
            "realm": realm,
            "count": len(chars),
            "characters": [c.model_dump(mode="json") for c in chars],
        }

    raw_json = oauth.fetch_character_json(character_name, realm=realm)
    svc = common.get_build_service()
    stats = svc.import_ggg_character_json(raw_json, slot=slot, name=character_name)
    common.save_pob_slot_snapshot(svc, slot=slot)
    return {
        "slot": slot,
        "character_name": character_name,
        "realm": realm,
        "stats": stats.model_dump(mode="json"),
    }


@common._mcp_tool
def poe2_pob_import_local(
    name_or_path: str | None = None,
    builds_dir: str | None = None,
    slot: str = "main",
    list_only: bool = False,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Discover or load saved local Path of Building (PoE2) .xml builds without OAuth."""
    return common._safe_tool_call(
        lambda: execute_pob_import_local(
            name_or_path=name_or_path,
            builds_dir=builds_dir,
            slot=slot,
            list_only=list_only,
        ),
        lang=lang,
    )


@common._mcp_tool
def poe2_pob_import_character(
    character_name: str | None = None,
    realm: str = "poe2",
    slot: str = "main",
    list_only: bool = False,
    lang: BuildLanguage | None = None,
    oauth_action: Literal["status", "start", "complete"] | None = None,
    oauth_callback: str | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Import a converted 国服 character page, PoB Code, or GGG account character."""
    return common._safe_tool_call(
        lambda: execute_pob_import_character(
            character_name=character_name,
            realm=realm,
            slot=slot,
            list_only=list_only,
            oauth_action=oauth_action,
            oauth_callback=oauth_callback,
            open_browser=open_browser,
        ),
        lang=lang,
        open_browser=open_browser or None,
    )


@common._mcp_tool
def poe2_pob_export(
    slot: str = "main",
    fmt: Literal["code", "xml", "ggg_json"] = "code",
) -> dict[str, Any]:
    """Export a PoB2 build slot as an eN... share code, raw XML, or GGG .build JSON."""

    def _run() -> dict[str, Any]:
        if fmt in ("xml", "code"):
            snap_path = common.get_pob_slot_snapshot_path(slot)
            if snap_path.is_file():
                xml_text = snap_path.read_text(encoding="utf-8")
                if fmt == "xml":
                    return {"slot": slot, "format": fmt, "exported": xml_text}
                compressed = zlib.compress(xml_text.encode("utf-8"), 9)
                code = base64.urlsafe_b64encode(compressed).decode("ascii")
                return {"slot": slot, "format": fmt, "exported": code}
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        exported = svc.export_build(slot=slot, fmt=fmt)
        return {"slot": slot, "format": fmt, "exported": exported}

    return common._safe_tool_call(_run)


def execute_pob_fix_gaps(
    *,
    slot: str = "main",
    target_ele_resist: float = 75.0,
    target_chaos_resist: float = 60.0,
    attr_buffer: int = 0,
    max_passive_points: int = 3,
    verify_in_pob: bool = True,
    apply: bool = False,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.fix_gaps(
        slot=slot,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
        max_passive_points=max_passive_points,
        verify_in_pob=verify_in_pob,
        apply=apply,
    )
    if apply and report.applied:
        common.save_pob_slot_snapshot(svc, slot)
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_pob_fix_gaps(
    slot: str = "main",
    target_ele_resist: float = 75.0,
    target_chaos_resist: float = 60.0,
    attr_buffer: int = 0,
    max_passive_points: int = 3,
    verify_in_pob: bool = True,
    apply: bool = False,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Solve resistance & attribute gaps via quest rewards, runes, catalysts, and nearby nodes."""
    return common._safe_tool_call(
        lambda: execute_pob_fix_gaps(
            slot=slot,
            target_ele_resist=target_ele_resist,
            target_chaos_resist=target_chaos_resist,
            attr_buffer=attr_buffer,
            max_passive_points=max_passive_points,
            verify_in_pob=verify_in_pob,
            apply=apply,
        ),
        lang=lang,
    )


def execute_pob_spirit(
    *,
    slot: str = "main",
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: list[str] | str | None = None,
    exclude_skills: list[str] | str | None = None,
    candidate_skills: list[str] | str | None = None,
    objective: str = "balanced",
    apply: bool = False,
) -> dict[str, Any]:
    norm = common.normalize_pob_objective(objective)
    obj: Literal["balanced", "dps", "ehp"] = (
        "dps" if norm == "FullDPS" else ("ehp" if norm == "TotalEHP" else "balanced")
    )
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.optimize_spirit(
        slot=slot,
        weapon_set=weapon_set,
        extra_spirit=extra_spirit,
        include_skills=common._coerce_csv_or_list(include_skills) or None,
        exclude_skills=common._coerce_csv_or_list(exclude_skills) or None,
        candidate_skills=common._coerce_csv_or_list(candidate_skills) or None,
        objective=obj,
        apply=apply,
    )
    if apply and report.applied:
        common.save_pob_slot_snapshot(svc, slot)
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_pob_spirit(
    slot: str = "main",
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: list[str] | str | None = None,
    exclude_skills: list[str] | str | None = None,
    candidate_skills: list[str] | str | None = None,
    objective: Literal["balanced", "dps", "ehp"] = "balanced",
    apply: bool = False,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Audit Weapon Set 1/2 Spirit pools and solve exact 0/1 knapsack Spirit reservations."""
    return common._safe_tool_call(
        lambda: execute_pob_spirit(
            slot=slot,
            weapon_set=weapon_set,
            extra_spirit=extra_spirit,
            include_skills=include_skills,
            exclude_skills=exclude_skills,
            candidate_skills=candidate_skills,
            objective=objective,
            apply=apply,
        ),
        lang=lang,
    )


def execute_pob_tree(
    *,
    mode: Literal["rank-wheels", "prune", "weapon-set", "steiner"] = "rank-wheels",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    targets: list[str] | str | None = None,
) -> dict[str, Any]:
    from poe2brain.pob.tree_ops import run_tree_tool

    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return run_tree_tool(
        svc,
        mode=mode,
        slot=slot,
        stat=stat,
        max_path_dist=max_path_dist,
        top_n=top_n,
        max_evals=max_evals,
        targets=targets,
    ).model_dump(mode="json")


@common._mcp_tool
def poe2_pob_tree(
    mode: Literal["rank-wheels", "prune", "weapon-set", "steiner"] = "rank-wheels",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    targets: list[str] | str | None = None,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Rank passive wheels, prune leaves, solve Steiner target paths, or analyze WS1/WS2 splits."""
    return common._safe_tool_call(
        lambda: execute_pob_tree(
            mode=mode,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            max_evals=max_evals,
            targets=targets,
        ),
        lang=lang,
    )


def execute_pob_ablate(
    *,
    slot: str = "main",
    kind: Literal["all", "node", "gem", "item", "config", "affix"] = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
    equip_slot: str | None = None,
    pairs: int = 0,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return svc.ablate_build(
        slot=slot,
        kind=kind,
        top_k=top_k,
        max_candidates_per_kind=max_candidates_per_kind,
        equip_slot=equip_slot,
        pairs=pairs,
    ).model_dump(mode="json")


@common._mcp_tool
def poe2_pob_ablate(
    slot: str = "main",
    kind: Literal["all", "node", "gem", "item", "config", "affix"] = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
    equip_slot: str | None = None,
    pairs: int = 0,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Ablate nodes, supports, items, config flags, or affixes (with optional --pairs synergy)."""
    return common._safe_tool_call(
        lambda: execute_pob_ablate(
            slot=slot,
            kind=kind,
            top_k=top_k,
            max_candidates_per_kind=max_candidates_per_kind,
            equip_slot=equip_slot,
            pairs=pairs,
        ),
        lang=lang,
    )


def execute_pob_undo(*, slot: str = "main") -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._undo_with_history(slot=slot)
    common.save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


def execute_pob_redo(*, slot: str = "main") -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._redo_with_history(slot=slot)
    common.save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


@common._mcp_tool
def poe2_pob_undo(
    slot: str = "main",
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Undo the last mutation on a PoB2 build slot (30-step in-daemon snapshot stack)."""
    return common._safe_tool_call(lambda: execute_pob_undo(slot=slot), lang=lang)


@common._mcp_tool
def poe2_pob_redo(
    slot: str = "main",
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Redo a previously undone mutation on a PoB2 build slot (30-step stack)."""
    return common._safe_tool_call(lambda: execute_pob_redo(slot=slot), lang=lang)


def execute_pob_verify(
    *,
    expect: str,
    metric: str = "dps",
    slot: str = "main",
    tolerance_pct: float = 0.05,
    equip_items: Mapping[str, str] | Sequence[str] | None = None,
    equip_slot: str | None = None,
    item_text: str | None = None,
    item_file: str | Path | None = None,
    edit_slot: str | None = None,
    add_mod_lines: Sequence[str] | str | None = None,
    remove_mod_substrings: Sequence[str] | str | None = None,
    set_quality: int | None = None,
    alloc_node_ids: Sequence[int] | None = None,
    dealloc_node_ids: Sequence[int] | None = None,
    set_config: Mapping[str, Any] | Sequence[str] | str | None = None,
    level: int | None = None,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)

    resolved_equips: dict[str, str] = {}
    if isinstance(equip_items, Mapping):
        for eq_s, raw_txt in equip_items.items():
            resolved_equips[str(eq_s)] = _normalize_pob2_item_text(str(raw_txt))
    elif equip_items:
        for entry in equip_items:
            if "=" not in entry:
                raise ValueError(f"Expected 'Slot=ItemTextOrPath' for equip_items, got {entry!r}")
            eq_s, rhs = entry.split("=", 1)
            rhs_str = rhs.strip()
            cand_p = Path(rhs_str).expanduser()
            if "\n" not in rhs_str and cand_p.is_file():
                rhs_str = cand_p.read_text(encoding="utf-8")
            resolved_equips[eq_s.strip()] = _normalize_pob2_item_text(
                rhs_str.replace("\\n", "\n")
            )

    if equip_slot:
        raw_single: str | None = None
        if item_file is not None:
            p = Path(item_file).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"Item file not found: {p}")
            raw_single = p.read_text(encoding="utf-8")
        elif item_text is not None and item_text.strip():
            raw_single = item_text
        if not raw_single:
            raise ValueError(
                "Pass --item-file <path> or --item-text <text> when --equip-slot is provided."
            )
        resolved_equips[equip_slot.strip()] = _normalize_pob2_item_text(raw_single)
    elif item_file is not None or (item_text is not None and item_text.strip()):
        raise ValueError("Pass --equip-slot <Slot> alongside --item-file / --item-text.")

    report = svc._verify_expectation(
        expect=expect,
        metric=metric,
        slot=slot,
        tolerance_pct=tolerance_pct,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=common._coerce_str_list(add_mod_lines) or None,
        remove_mod_substrings=common._coerce_str_list(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=common.parse_config_kv_pairs(set_config) or None,
        level=level,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_pob_verify(
    expect: Literal["up", "down", "flat"],
    metric: Literal["dps", "ehp"] = "dps",
    slot: str = "main",
    tolerance_pct: float = 0.05,
    equip_items: dict[str, str] | list[str] | None = None,
    equip_slot: str | None = None,
    item_text: str | None = None,
    item_file: str | None = None,
    edit_slot: str | None = None,
    add_mod_lines: list[str] | str | None = None,
    remove_mod_substrings: list[str] | str | None = None,
    set_quality: int | None = None,
    alloc_node_ids: list[int] | None = None,
    dealloc_node_ids: list[int] | None = None,
    set_config: dict[str, Any] | list[str] | str | None = None,
    level: int | None = None,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Run a non-destructive CoW PoB2 what-if and assert DPS/EHP direction (up, down, or flat)."""
    return common._safe_tool_call(
        lambda: execute_pob_verify(
            expect=expect,
            metric=metric,
            slot=slot,
            tolerance_pct=tolerance_pct,
            equip_items=equip_items,
            equip_slot=equip_slot,
            item_text=item_text,
            item_file=item_file,
            edit_slot=edit_slot,
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
            alloc_node_ids=alloc_node_ids,
            dealloc_node_ids=dealloc_node_ids,
            set_config=set_config,
            level=level,
        ),
        lang=lang,
    )
