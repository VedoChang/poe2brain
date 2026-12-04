# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Weapon-set Spirit pool auditor, provenance extractor, and breakpoint advisor."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.models.builds import BuildStats, QuestRewardStatus
from poe2brain.pob.optimizer import explain_calc
from poe2brain.pob.spirit.knapsack import solve_spirit_knapsack
from poe2brain.pob.spirit.models import (
    SpiritBreakpoint,
    SpiritObjective,
    SpiritOptimizationReport,
    SpiritSkillReservation,
    SpiritSourceRow,
    WeaponSetSpiritPool,
    normalize_spirit_objective,
)
from poe2brain.pob.spirit.scoring import (
    _AUTO_CANDIDATE_NAMES,
    _detect_archetype,
    _lookup_skill_mechanics,
    _score_spirit_skill,
    measure_spirit_skills_in_pob,
)
from poe2brain.pob.stats import _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


def _matches_weapon_set(ws_label: str, target_ws: Literal[1, 2]) -> bool:
    if ws_label == "Both":
        return True
    return ws_label == f"Set {target_ws}"


def _build_spirit_gain_ways(
    ks: KnowledgeService,
    *,
    needed: int,
    current_spirit_total: int,
    unselected_quests: Sequence[QuestRewardStatus],
    archetype: Mapping[str, bool],
) -> list[str]:
    """Return verified PoE2 0.5.5 ways to gain `+needed` Spirit."""
    ways: list[str] = []

    # 1. Missing permanent campaign Spirit quests (Act 1 +30, Act 3 +30, Interlude 3 +40 = 100)
    spirit_quests = [
        q
        for q in unselected_quests
        if (not q.selected) and q.reward and "spirit" in q.reward.lower()
    ]
    if spirit_quests:
        q_labels = ", ".join(f"{q.act} {q.area} ({q.reward})" for q in spirit_quests)
        ways.append(f"Claim unselected permanent campaign Spirit quest(s): {q_labels}.")
    elif current_spirit_total < 100:
        quest_rows = ks.db.query_all(
            "SELECT act_label, area, source, stat_text FROM quest_rewards "
            "WHERE lower(stat_text) LIKE '%spirit%' ORDER BY act ASC"
        )
        q_summary = ", ".join(
            f"{r['act_label']} {r['area']} ({r['stat_text']})" for r in quest_rows
        )
        missing_base = 100 - current_spirit_total
        ways.append(
            f"Campaign Spirit appears incomplete ({current_spirit_total}/100 base; missing "
            f"+{missing_base}): verify {q_summary or 'Act 1 +30, Act 3 +30, Interlude 3 +40'}."
        )

    # 2. Verified SQLite 0.5.5 Spirit augments
    azcapa_line = "+15 to Spirit"
    for h in ks.inspect_augment("Soul Core of Azcapa", limit=4):
        if h.name.lower() == "soul core of azcapa":
            mw = (h.slot_effects or {}).get("Martial Weapon")
            if mw:
                azcapa_line = str(mw[0])
            break
    sockets_needed = max(1, math.ceil(needed / 15))
    ways.append(
        f"Socket {sockets_needed}x Soul Core of Azcapa in a Martial Weapon "
        f"({azcapa_line} per socket)."
    )

    majesty_line = "+3 to Spirit per Idol socketed in your Equipment"
    for h in ks.inspect_augment("Carved Majesty", limit=4):
        if h.name.lower() == "carved majesty":
            ba = (h.slot_effects or {}).get("Body Armour")
            if ba:
                majesty_line = str(ba[0])
            break
    ways.append(f"Socket Carved Majesty in Body Armour ({majesty_line}).")

    # 3. Gear rolls (Amulet / Body Armour / Sceptre)
    if needed <= 15:
        ways.append(
            "Solar Amulet implicit (+10 to +15 Spirit) or a low-tier Amulet/Body Armour Spirit "
            "prefix covers this breakpoint without changing weapons."
        )
    elif needed <= 50:
        ways.append(
            f"Roll a +{needed}–50 Spirit prefix on Amulet (or Solar Amulet implicit + prefix) "
            "or a +30–60 Spirit prefix on Body Armour."
        )
    else:
        sceptre_hint = (
            " (or Rabbit Idol +15% increased Spirit in a Sceptre socket)"
            if archetype.get("caster") or archetype.get("minion")
            else ""
        )
        ways.append(
            f"Combine Amulet (+30–50 Spirit) + Body Armour (+30–60 Spirit) prefixes, or equip "
            f"a Sceptre (100 base Spirit + % increased Spirit){sceptre_hint}."
        )

    return ways


def optimize_spirit_reservations(
    service: BuildService,
    slot: str = "main",
    *,
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: Sequence[str] | None = None,
    exclude_skills: Sequence[str] | None = None,
    candidate_skills: Sequence[str] | None = None,
    objective: SpiritObjective = "balanced",
) -> SpiritOptimizationReport:
    """Audit both Weapon Sets' Spirit pools, extract Spirit provenance, and solve an exact 0/1
    integer knapsack over active/candidate persistent Spirit skills and support adders.
    """
    resolved_objective = normalize_spirit_objective(objective)
    summary = service.bridge.call(
        "get_build_summary",
        {"slot": slot, "includeItemRaw": False, "includeWeaponSwap": True},
    )
    stats: BuildStats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    skills_block = summary.get("skills") or {}
    items = summary.get("items") or []
    socket_groups = skills_block.get("socketGroups") or []
    raw_reservations = skills_block.get("spiritReservations") or []

    notes: list[str] = []

    cur_ws: Literal[1, 2] = (
        2 if stats.weapon_set == 2 else (2 if stats.item_tab_weapon_set == 2 else 1)
    )
    target_ws: Literal[1, 2] = 2 if weapon_set == 2 else (1 if weapon_set == 1 else cur_ws)

    group_by_index: dict[int, Mapping[str, Any]] = {
        int(sg["index"]): sg
        for sg in socket_groups
        if isinstance(sg, Mapping) and sg.get("index") is not None
    }

    spirit_sources: list[SpiritSourceRow] = []
    try:
        calc_report = explain_calc(service, "Spirit", slot=slot)
        for mod in calc_report.modifiers:
            if mod.stat_name != "Spirit":
                continue
            if isinstance(mod.value, (int, float)) and float(mod.value) != 0.0:
                spirit_sources.append(
                    SpiritSourceRow(
                        source_type=mod.source_type,
                        source_label=mod.source_label,
                        amount=round(float(mod.value), 2),
                        mod_type=mod.mod_type,
                    )
                )
    except Exception as exc:
        notes.append(f"Spirit provenance breakdown unavailable: {exc}")

    archetype = _detect_archetype(stats, skills_block, items)
    all_reservations: list[SpiritSkillReservation] = []

    with GamedataDB() as db:
        ks = KnowledgeService(db=db)

        equipped_to_probe: list[tuple[str, int]] = []
        for sr in raw_reservations:
            if not isinstance(sr, Mapping) or not sr.get("skillName"):
                continue
            if bool(sr.get("enabled", True)) and sr.get("groupIndex") is not None:
                ws_raw = str(sr.get("weaponSet") or "Both")
                ws_lbl_probe = ws_raw if ws_raw in ("Set 1", "Set 2", "Both") else "Both"
                if _matches_weapon_set(ws_lbl_probe, target_ws):
                    equipped_to_probe.append((str(sr["skillName"]), int(sr["groupIndex"])))

        candidates_to_probe: list[tuple[str, list[str]]] = []
        for raw_cand in candidate_skills or []:
            cleaned_c = str(raw_cand).strip()
            if not cleaned_c:
                continue
            res_c, sql_c, stypes_c = _lookup_skill_mechanics(ks, cleaned_c)
            if sql_c is not None and sql_c > 0:
                candidates_to_probe.append((res_c, stypes_c))

        measured_impacts = measure_spirit_skills_in_pob(
            service,
            slot,
            stats,
            equipped_groups=equipped_to_probe,
            candidate_skills=candidates_to_probe,
        )

        for sr in raw_reservations:
            if not isinstance(sr, Mapping) or not sr.get("skillName"):
                continue
            sk_name = str(sr["skillName"])
            g_idx = int(sr["groupIndex"]) if sr.get("groupIndex") is not None else None
            enabled = bool(sr.get("enabled", True))
            ws_raw = str(sr.get("weaponSet") or "Both")
            ws_lbl: Literal["Set 1", "Set 2", "Both"] = (
                ws_raw if ws_raw in ("Set 1", "Set 2", "Both") else "Both"
            )
            active_in_ws = bool(sr.get("activeInWeaponSet", True))
            base_flat = round(float(sr.get("baseFlat") or 0.0), 2)
            base_pct = round(float(sr.get("basePercent") or 0.0), 2)
            reserved_val = int(sr.get("reserved") or 0)
            src_item = str(sr["sourceItemName"]) if sr.get("sourceItemName") else None

            support_adders: list[str] = []
            adder_cost_total = 0
            linked_supports = 0
            include_full_dps = False
            if g_idx is not None and g_idx in group_by_index:
                sg = group_by_index[g_idx]
                include_full_dps = bool(sg.get("includeInFullDPS"))
                for gem in sg.get("gems") or []:
                    if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                        continue
                    if not gem.get("isSupport"):
                        continue
                    linked_supports += 1
                    g_name = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                    if not g_name:
                        continue
                    resolved_sup, sup_cost, _ = _lookup_skill_mechanics(ks, g_name)
                    if sup_cost is not None and sup_cost > 0:
                        support_adders.append(f"{resolved_sup} (+{sup_cost})")
                        adder_cost_total += sup_cost

            _, sql_cost, stypes = _lookup_skill_mechanics(ks, sk_name)
            if reserved_val > 0:
                eff_cost = reserved_val
            elif base_flat > 0:
                eff_cost = int(round(base_flat)) + adder_cost_total
            elif src_item is not None:
                eff_cost = adder_cost_total
            elif sql_cost is not None:
                eff_cost = sql_cost + adder_cost_total
            else:
                eff_cost = adder_cost_total

            score, role, rationale = _score_spirit_skill(
                sk_name,
                cost=eff_cost,
                skill_types=stypes,
                objective=resolved_objective,
                archetype=archetype,
                is_equipped=True,
                enabled=enabled,
                linked_supports=linked_supports,
                include_in_full_dps=include_full_dps,
                source_item_name=src_item,
                measured=measured_impacts.get(sk_name.strip().lower()),
            )
            all_reservations.append(
                SpiritSkillReservation(
                    skill_name=sk_name,
                    group_index=g_idx,
                    cost=eff_cost,
                    base_flat=base_flat,
                    base_percent=base_pct,
                    enabled=enabled,
                    weapon_set=ws_lbl,
                    active_in_weapon_set=active_in_ws,
                    support_adders=support_adders,
                    source_item_name=src_item,
                    is_equipped=True,
                    is_locked_include=False,
                    value_score=score,
                    role=role,
                    rationale=rationale,
                )
            )

        # Read alternate Weapon Set Spirit totals directly from summary.weaponSwap
        # (computed in one lightweight CALCULATOR pass, avoiding full service.audit_build).
        alt_spirit_total = stats.spirit_total
        alt_spirit_reserved: int | None = None
        alt_spirit_unreserved: int | None = None
        alt_spirit_calc = False

        ws_swap = summary.get("weaponSwap")
        if isinstance(ws_swap, Mapping) and isinstance(ws_swap.get("alternateStats"), Mapping):
            alt_stats = _to_build_stats(
                ws_swap["alternateStats"],
                character=summary.get("character"),
                skills=skills_block,
                tree=summary.get("tree"),
            )
            if alt_stats.spirit_calculated:
                alt_spirit_calc = True
                alt_spirit_total = alt_stats.spirit_total
                alt_spirit_reserved = alt_stats.spirit_reserved
                alt_spirit_unreserved = alt_stats.spirit_unreserved

        pools_by_ws: dict[Literal[1, 2], WeaponSetSpiritPool] = {}
        for ws_num in (1, 2):
            ws_lit: Literal[1, 2] = 1 if ws_num == 1 else 2
            ws_active_rows = [
                r
                for r in all_reservations
                if r.enabled and _matches_weapon_set(r.weapon_set, ws_lit)
            ]
            ws_skill_names = [r.skill_name for r in ws_active_rows]
            if ws_lit == cur_ws:
                tot = stats.spirit_total
                resv = stats.spirit_reserved
                unresv = stats.spirit_unreserved
                calc_flag = stats.spirit_calculated
                if resv == 0 and unresv == tot and ws_active_rows:
                    summed = sum(r.cost for r in ws_active_rows)
                    if summed > 0:
                        resv = summed
                        unresv = tot - resv
            elif (
                alt_spirit_calc
                and alt_spirit_reserved is not None
                and alt_spirit_unreserved is not None
            ):
                tot = alt_spirit_total
                resv = alt_spirit_reserved
                unresv = alt_spirit_unreserved
                calc_flag = True
            else:
                tot = alt_spirit_total
                resv = sum(r.cost for r in ws_active_rows)
                unresv = tot - resv
                calc_flag = stats.spirit_calculated

            pools_by_ws[ws_lit] = WeaponSetSpiritPool(
                weapon_set=ws_lit,
                spirit_calculated=calc_flag,
                spirit_total=tot,
                spirit_reserved=resv,
                spirit_unreserved=unresv,
                is_overflowing=unresv < 0,
                active_skill_names=ws_skill_names,
            )

        weapon_set_pools = [pools_by_ws[1], pools_by_ws[2]]
        active_pool = pools_by_ws[target_ws]
        capacity = max(0, active_pool.spirit_total + int(extra_spirit))

        include_map: dict[str, str] = {}
        for raw_inc in include_skills or []:
            cleaned_inc = str(raw_inc).strip()
            if not cleaned_inc:
                continue
            include_map[cleaned_inc.lower()] = cleaned_inc
            res_inc, _, _ = _lookup_skill_mechanics(ks, cleaned_inc)
            include_map[res_inc.lower()] = res_inc

        exclude_set: set[str] = set()
        for raw_exc in exclude_skills or []:
            cleaned_exc = str(raw_exc).strip()
            if not cleaned_exc:
                continue
            exclude_set.add(cleaned_exc.lower())
            res_exc, _, _ = _lookup_skill_mechanics(ks, cleaned_exc)
            exclude_set.add(res_exc.lower())

        overlap = set(include_map) & exclude_set
        if overlap:
            notes.append(
                f"Skill(s) present in both include_skills and exclude_skills "
                f"({', '.join(sorted(overlap))}): honoring include_skills lock."
            )
            exclude_set -= overlap

        pool_items: list[SpiritSkillReservation] = []
        seen_lower: set[str] = set()
        other_set_only_lower: set[str] = set()

        for row in all_reservations:
            low = row.skill_name.strip().lower()
            if not _matches_weapon_set(row.weapon_set, target_ws):
                other_set_only_lower.add(low)
                continue
            if low in exclude_set:
                continue
            item_copy = row.model_copy(
                update={
                    "active_in_weapon_set": True,
                    "is_locked_include": low in include_map,
                }
            )
            pool_items.append(item_copy)
            seen_lower.add(low)

        def _build_sqlite_candidate(
            raw_name: str,
            *,
            locked: bool = False,
            user_requested: bool = False,
        ) -> SpiritSkillReservation | None:
            resolved_name, sql_cost, stypes = _lookup_skill_mechanics(ks, raw_name)
            low_res = resolved_name.strip().lower()
            low_raw = raw_name.strip().lower()
            if low_res in seen_lower or low_raw in seen_lower:
                return None
            if (not locked) and (low_res in exclude_set or low_raw in exclude_set):
                return None
            if (not user_requested) and (not locked) and (low_res in other_set_only_lower):
                return None
            if sql_cost is None or sql_cost <= 0:
                if user_requested or locked:
                    notes.append(
                        f"Candidate '{raw_name}' has no fixed Spirit reservation cost in Patch "
                        "0.5.5 SQLite skill_mechanics; skipped from knapsack."
                    )
                return None
            score, role, rationale = _score_spirit_skill(
                resolved_name,
                cost=sql_cost,
                skill_types=stypes,
                objective=resolved_objective,
                archetype=archetype,
                is_equipped=False,
                enabled=True,
                measured=measured_impacts.get(low_res),
            )
            if not user_requested and not locked and score < 12.0:
                return None
            seen_lower.add(low_res)
            seen_lower.add(low_raw)
            return SpiritSkillReservation(
                skill_name=resolved_name,
                group_index=None,
                cost=sql_cost,
                base_flat=float(sql_cost),
                base_percent=0.0,
                enabled=True,
                weapon_set=f"Set {target_ws}",
                active_in_weapon_set=True,
                support_adders=[],
                source_item_name=None,
                is_equipped=False,
                is_locked_include=locked,
                value_score=score,
                role=role,
                rationale=rationale,
            )

        for low_inc, raw_inc in include_map.items():
            if low_inc not in seen_lower:
                cand = _build_sqlite_candidate(raw_inc, locked=True, user_requested=True)
                if cand is not None:
                    pool_items.append(cand)

        for cand_name in candidate_skills or []:
            raw_c = str(cand_name).strip()
            if raw_c:
                cand = _build_sqlite_candidate(
                    raw_c, locked=raw_c.lower() in include_map, user_requested=True
                )
                if cand is not None:
                    pool_items.append(cand)

        current_ws_reserved = sum(it.cost for it in pool_items if it.is_equipped and it.enabled)
        initial_free_headroom = capacity - current_ws_reserved

        selected, dropped, infeasible_locks, infeasible_reason = solve_spirit_knapsack(
            pool_items, capacity
        )

        reserved_p1 = sum(int(it.cost) for it in selected)
        headroom_after_p1 = capacity - reserved_p1
        if (not infeasible_locks) and initial_free_headroom >= 10 and headroom_after_p1 >= 10:
            auto_candidates: list[SpiritSkillReservation] = []
            for auto_name in _AUTO_CANDIDATE_NAMES:
                cand = _build_sqlite_candidate(auto_name, locked=False, user_requested=False)
                if cand is not None:
                    auto_candidates.append(cand)
            if auto_candidates:
                auto_sel, auto_drop, _, _ = solve_spirit_knapsack(
                    auto_candidates, headroom_after_p1
                )
                selected = [*selected, *auto_sel]
                dropped = [*dropped, *auto_drop]

        reserved_after = sum(int(it.cost) for it in selected)
        unreserved_after = capacity - reserved_after
        total_value = round(sum(it.value_score for it in selected), 2)

        dropped_equipped = [it for it in dropped if it.is_equipped]
        added_candidates = [it for it in selected if not it.is_equipped]

        raw_unselected = (
            (summary.get("config") or {}).get("unselectedQuestRewards")
            or summary.get("unselectedQuestRewards")
            or []
        )
        unselected_quests = [QuestRewardStatus.model_validate(q) for q in raw_unselected]

        if infeasible_locks:
            needed = max(1, reserved_after - capacity)
            next_bp = SpiritBreakpoint(
                kind="resolve_overflow",
                additional_spirit_needed=needed,
                target_skill=", ".join(it.skill_name for it in selected if it.is_locked_include),
                target_skill_cost=reserved_after,
                ways_to_gain=_build_spirit_gain_ways(
                    ks,
                    needed=needed,
                    current_spirit_total=active_pool.spirit_total,
                    unselected_quests=unselected_quests,
                    archetype=archetype,
                ),
            )
        elif active_pool.is_overflowing and dropped_equipped and current_ws_reserved > capacity:
            best_dropped = max(dropped_equipped, key=lambda it: (it.value_score, -it.cost))
            needed = max(1, current_ws_reserved - capacity)
            next_bp = SpiritBreakpoint(
                kind="resolve_overflow",
                additional_spirit_needed=needed,
                target_skill=best_dropped.skill_name,
                target_skill_cost=best_dropped.cost,
                ways_to_gain=_build_spirit_gain_ways(
                    ks,
                    needed=needed,
                    current_spirit_total=active_pool.spirit_total,
                    unselected_quests=unselected_quests,
                    archetype=archetype,
                ),
            )
        else:
            unselected_pool = [it for it in dropped if it.cost > max(0, unreserved_after)]
            if not unselected_pool:
                probe_extras: list[SpiritSkillReservation] = []
                selected_low = {it.skill_name.lower() for it in selected}
                for auto_name in _AUTO_CANDIDATE_NAMES:
                    r_nm, sql_c, stypes = _lookup_skill_mechanics(ks, auto_name)
                    if (
                        sql_c is None
                        or sql_c <= max(0, unreserved_after)
                        or r_nm.lower() in selected_low
                        or r_nm.lower() in exclude_set
                    ):
                        continue
                    sc, role, rat = _score_spirit_skill(
                        r_nm,
                        cost=sql_c,
                        skill_types=stypes,
                        objective=resolved_objective,
                        archetype=archetype,
                        is_equipped=False,
                    )
                    if sc >= 12.0:
                        probe_extras.append(
                            SpiritSkillReservation(
                                skill_name=r_nm,
                                cost=sql_c,
                                base_flat=float(sql_c),
                                is_equipped=False,
                                value_score=sc,
                                role=role,
                                rationale=rat,
                            )
                        )
                unselected_pool = probe_extras

            if unselected_pool:
                best_next = max(unselected_pool, key=lambda it: (it.value_score, -it.cost))
                needed = max(1, best_next.cost - max(0, unreserved_after))
                next_bp = SpiritBreakpoint(
                    kind="unlock_skill",
                    additional_spirit_needed=needed,
                    target_skill=best_next.skill_name,
                    target_skill_cost=best_next.cost,
                    ways_to_gain=_build_spirit_gain_ways(
                        ks,
                        needed=needed,
                        current_spirit_total=active_pool.spirit_total,
                        unselected_quests=unselected_quests,
                        archetype=archetype,
                    ),
                )
            else:
                next_bp = SpiritBreakpoint(kind="none", additional_spirit_needed=0)

    return SpiritOptimizationReport(
        slot_name=slot,
        objective=resolved_objective,
        active_weapon_set=target_ws,
        extra_spirit=int(extra_spirit),
        capacity=capacity,
        weapon_set_pools=weapon_set_pools,
        spirit_sources=spirit_sources,
        current_reservations=all_reservations,
        selected_skills=selected,
        dropped_skills=dropped,
        added_candidates=added_candidates,
        reserved_after=reserved_after,
        unreserved_after=unreserved_after,
        total_value_score=total_value,
        infeasible_locks=infeasible_locks,
        infeasible_reason=infeasible_reason,
        next_breakpoint=next_bp,
        notes=notes,
    )
