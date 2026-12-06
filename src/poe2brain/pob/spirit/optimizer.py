# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Weapon-set Spirit pool auditor, provenance extractor, and breakpoint advisor."""

from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import BuildStats, QuestRewardStatus
from poe2brain.pob.spirit.knapsack import solve_spirit_knapsack
from poe2brain.pob.spirit.models import (
    SpiritBreakdownEntry,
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
    probe_spirit_impacts_in_pob,
)
from poe2brain.pob.stats import _to_build_stats

if TYPE_CHECKING:
    from poe2brain.knowledge.service import KnowledgeService
    from poe2brain.pob.service import BuildService


class _SpiritKnowledgeView:
    """Lightweight SQLite view for Spirit optimizer without importing KnowledgeService/httpx."""

    __slots__ = ("db",)

    def __init__(self, db: GamedataDB) -> None:
        self.db = db

    def inspect_augment(self, query: str, limit: int = 4) -> list[Any]:
        q_norm = query.strip().replace("\u2019", "'")
        if not q_norm or limit <= 0:
            return []
        rows = self.db.query_all(
            """
            SELECT name, slot_effects_json, is_socket_bound
            FROM augments
            WHERE is_live_poe2 = 1
              AND name NOT LIKE '[DNT%'
              AND lower(name) = lower(?)
            LIMIT ?
            """,
            (q_norm, limit),
        )
        hits: list[Any] = []
        for r in rows:
            bound = bool(r["is_socket_bound"])
            hits.append(
                SimpleNamespace(
                    name=str(r["name"]),
                    slot_effects=json.loads(r["slot_effects_json"] or "{}"),
                    is_socket_bound=bound,
                    can_overwrite_in_socket=not bound,
                )
            )
        return hits


def _matches_weapon_set(ws_label: str, target_ws: Literal[1, 2]) -> bool:
    if ws_label == "Both":
        return True
    return ws_label == f"Set {target_ws}"


def _weapon_sets_overlap(ws_a: str, ws_b: str) -> bool:
    return ws_a == "Both" or ws_b == "Both" or ws_a == ws_b


def _normalize_ws_label(raw: Any) -> Literal["Set 1", "Set 2", "Both"]:
    txt = str(raw or "Both")
    if txt == "Set 1":
        return "Set 1"
    if txt == "Set 2":
        return "Set 2"
    return "Both"


def _parse_spirit_breakdown(raw_rows: Any) -> list[SpiritBreakdownEntry]:
    if not isinstance(raw_rows, Sequence) or isinstance(raw_rows, (str, bytes)):
        return []
    entries: list[SpiritBreakdownEntry] = []
    for row in raw_rows:
        if not isinstance(row, Mapping):
            continue
        label = str(row.get("label") or row.get("skillName") or "").strip()
        if not label:
            continue
        g_idx_raw = row.get("groupIndex", row.get("group_index"))
        g_idx = int(g_idx_raw) if isinstance(g_idx_raw, (int, float)) else None
        slot_raw = row.get("slotName", row.get("slot_name"))
        slot_name = str(slot_raw).strip() if slot_raw else None
        src_raw = row.get("sourceItemName", row.get("source_item_name"))
        src_item = str(src_raw).strip() if src_raw else None
        adders_raw = row.get("supportAdders", row.get("support_adders")) or []
        support_adders = [str(a) for a in adders_raw if a] if isinstance(adders_raw, list) else []
        entries.append(
            SpiritBreakdownEntry(
                label=label,
                group_index=g_idx,
                slot_name=slot_name,
                flat_reserved=int(
                    round(float(row.get("flatReserved", row.get("flat_reserved", 0)) or 0))
                ),
                percent_reserved=round(
                    float(row.get("percentReserved", row.get("percent_reserved", 0.0)) or 0.0), 2
                ),
                support_flat_reserved=int(
                    round(
                        float(
                            row.get("supportFlatReserved", row.get("support_flat_reserved", 0)) or 0
                        )
                    )
                ),
                total_reserved=int(
                    round(float(row.get("totalReserved", row.get("total_reserved", 0)) or 0))
                ),
                item_granted=bool(row.get("itemGranted", row.get("item_granted", False))),
                no_reservation=bool(row.get("noReservation", row.get("no_reservation", False))),
                weapon_set=_normalize_ws_label(row.get("weaponSet", row.get("weapon_set", "Both"))),
                source_item_name=src_item,
                support_adders=support_adders,
            )
        )
    return entries


def _resolve_ws2_flags(
    stats_raw: Mapping[str, Any],
    ws_swap: Mapping[str, Any] | None,
    items: Sequence[Any],
    socket_groups: Sequence[Any],
) -> tuple[bool, bool]:
    if "ws2Populated" in stats_raw or "ws2TreeConfigured" in stats_raw:
        ws2_pop = bool(stats_raw.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(stats_raw.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree
    if isinstance(ws_swap, Mapping) and (
        "ws2Populated" in ws_swap or "ws2TreeConfigured" in ws_swap
    ):
        ws2_pop = bool(ws_swap.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(ws_swap.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree

    has_swap_weapon = any(
        isinstance(it, Mapping) and str(it.get("slot") or "") in ("Weapon 1 Swap", "Weapon 2 Swap")
        for it in items
    )
    has_ws2_skill = False
    for sg in socket_groups:
        if not isinstance(sg, Mapping) or not sg.get("enabled", True):
            continue
        is_ws2_only = (
            str(sg.get("weaponSet") or "") == "Set 2"
            or (sg.get("weaponSet1") is False and sg.get("weaponSet2", True) is not False)
            or str(sg.get("slot") or "") in ("Weapon 1 Swap", "Weapon 2 Swap")
        )
        if not is_ws2_only:
            continue
        gems = sg.get("gems") or []
        if sg.get("mainActiveSkillName") or any(
            isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport")
            for g in gems
        ):
            has_ws2_skill = True
            break

    has_ws2_tree = bool(
        isinstance(ws_swap, Mapping) and int(ws_swap.get("weaponSet2Passives") or 0) > 0
    )
    ws2_pop = has_swap_weapon or has_ws2_skill
    ws2_tree = (not ws2_pop) and has_ws2_tree
    return ws2_pop, ws2_tree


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
    apply: bool = False,
) -> SpiritOptimizationReport:
    """Audit both Weapon Sets' Spirit pools, extract Spirit provenance, and solve an exact 0/1
    integer knapsack over active/candidate persistent Spirit skills and support adders.
    """
    resolved_objective = normalize_spirit_objective(objective)
    summary = service.bridge.call(
        "get_build_summary",
        {"slot": slot, "includeItemRaw": False, "includeWeaponSwap": True},
    )
    stats_raw = summary.get("stats") or {}
    stats: BuildStats = _to_build_stats(
        stats_raw,
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    skills_block = summary.get("skills") or {}
    items = summary.get("items") or []
    socket_groups = skills_block.get("socketGroups") or []
    raw_reservations = skills_block.get("spiritReservations") or []
    ws_swap = summary.get("weaponSwap") if isinstance(summary.get("weaponSwap"), Mapping) else None

    notes: list[str] = []

    cur_ws: Literal[1, 2] = (
        2 if stats.weapon_set == 2 else (2 if stats.item_tab_weapon_set == 2 else 1)
    )
    target_ws: Literal[1, 2] = 2 if weapon_set == 2 else (1 if weapon_set == 1 else cur_ws)

    ws2_populated, ws2_tree_configured = _resolve_ws2_flags(
        stats_raw, ws_swap, items, socket_groups
    )

    alt_stats_raw = (
        ws_swap.get("alternateStats")
        if isinstance(ws_swap, Mapping) and isinstance(ws_swap.get("alternateStats"), Mapping)
        else None
    )
    cur_breakdown = _parse_spirit_breakdown(stats_raw.get("spiritBreakdown"))
    alt_breakdown = (
        _parse_spirit_breakdown(alt_stats_raw.get("spiritBreakdown")) if alt_stats_raw else []
    )
    spirit_breakdown = (
        alt_breakdown if (target_ws != cur_ws and alt_breakdown) else cur_breakdown
    )

    bd_by_group_label: dict[tuple[int, str], SpiritBreakdownEntry] = {}
    bd_by_group: dict[int, list[SpiritBreakdownEntry]] = {}
    bd_by_label: dict[str, list[SpiritBreakdownEntry]] = {}
    for b_entry in (*cur_breakdown, *alt_breakdown):
        low_lbl = b_entry.label.strip().lower()
        if b_entry.group_index is not None:
            bd_by_group_label.setdefault((b_entry.group_index, low_lbl), b_entry)
            bd_by_group.setdefault(b_entry.group_index, []).append(b_entry)
        bd_by_label.setdefault(low_lbl, []).append(b_entry)

    # Read alternate Weapon Set Spirit totals directly from summary.weaponSwap
    # (computed in one lightweight CALCULATOR pass, avoiding full service.audit_build).
    alt_spirit_total = stats.spirit_total
    alt_spirit_reserved: int | None = None
    alt_spirit_unreserved: int | None = None
    alt_spirit_calc = False
    if alt_stats_raw is not None:
        alt_stats = _to_build_stats(
            alt_stats_raw,
            character=summary.get("character"),
            skills=skills_block,
            tree=summary.get("tree"),
        )
        if alt_stats.spirit_calculated:
            alt_spirit_calc = True
            alt_spirit_total = alt_stats.spirit_total
            alt_spirit_reserved = alt_stats.spirit_reserved
            alt_spirit_unreserved = alt_stats.spirit_unreserved

    target_pool_total_hint = (
        alt_spirit_total if (target_ws != cur_ws and alt_spirit_calc) else stats.spirit_total
    )

    if not raw_reservations and spirit_breakdown:
        raw_reservations = [
            {
                "groupIndex": b.group_index,
                "skillName": b.label,
                "enabled": True,
                "weaponSet": b.weapon_set,
                "activeInWeaponSet": True,
                "baseFlat": float(b.flat_reserved),
                "basePercent": b.percent_reserved,
                "reserved": b.total_reserved,
                "flatReserved": b.flat_reserved,
                "percentReserved": b.percent_reserved,
                "supportFlatReserved": b.support_flat_reserved,
                "totalReserved": b.total_reserved,
                "itemGranted": b.item_granted,
                "noReservation": b.no_reservation,
                "slotName": b.slot_name,
                "sourceItemName": b.source_item_name,
                "supportAdders": list(b.support_adders),
            }
            for b in spirit_breakdown
        ]

    group_by_index: dict[int, Mapping[str, Any]] = {
        int(sg["index"]): sg
        for sg in socket_groups
        if isinstance(sg, Mapping) and sg.get("index") is not None
    }

    archetype = _detect_archetype(stats, skills_block, items)
    all_reservations: list[SpiritSkillReservation] = []
    spirit_sources: list[SpiritSourceRow] = []

    with GamedataDB() as db:
        ks: Any = _SpiritKnowledgeView(db)

        # Pre-detect item-granted Spirit skills so duplicate manual groups skip redundant probing
        # (their score is always 0.5 regardless of PoB2 measurement).
        granted_skill_ws: dict[str, list[str]] = {}
        for sr in raw_reservations:
            if not isinstance(sr, Mapping) or not sr.get("skillName"):
                continue
            if not bool(sr.get("enabled", True)):
                continue
            sk_low = str(sr["skillName"]).strip().lower()
            g_idx_sr = int(sr["groupIndex"]) if sr.get("groupIndex") is not None else None
            bd_sr = (
                bd_by_group_label.get((g_idx_sr, sk_low))
                if g_idx_sr is not None
                else None
            )
            is_grant = bool(
                (bd_sr and (bd_sr.item_granted or bd_sr.no_reservation or bd_sr.source_item_name))
                or sr.get("itemGranted")
                or sr.get("noReservation")
                or sr.get("sourceItemName")
            )
            if is_grant:
                ws_g = _normalize_ws_label(sr.get("weaponSet"))
                granted_skill_ws.setdefault(sk_low, []).append(ws_g)

        equipped_to_probe: list[tuple[str, int]] = []
        probed_groups: set[int] = set()
        for sr in raw_reservations:
            if not isinstance(sr, Mapping) or not sr.get("skillName"):
                continue
            if bool(sr.get("enabled", True)) and sr.get("groupIndex") is not None:
                g_probe = int(sr["groupIndex"])
                if g_probe in probed_groups:
                    continue
                ws_lbl_probe = _normalize_ws_label(sr.get("weaponSet"))
                if not _matches_weapon_set(ws_lbl_probe, target_ws):
                    continue
                sk_low = str(sr["skillName"]).strip().lower()
                bd_sr = bd_by_group_label.get((g_probe, sk_low))
                is_grant = bool(
                    (
                        bd_sr
                        and (bd_sr.item_granted or bd_sr.no_reservation or bd_sr.source_item_name)
                    )
                    or sr.get("itemGranted")
                    or sr.get("noReservation")
                    or sr.get("sourceItemName")
                )
                if (not is_grant) and any(
                    _weapon_sets_overlap(ws_lbl_probe, gws)
                    for gws in granted_skill_ws.get(sk_low, ())
                ):
                    continue
                probed_groups.add(g_probe)
                equipped_to_probe.append((str(sr["skillName"]), g_probe))

        candidates_to_probe: list[tuple[str, list[str]]] = []
        for raw_cand in candidate_skills or []:
            cleaned_c = str(raw_cand).strip()
            if not cleaned_c:
                continue
            res_c, sql_c, stypes_c = _lookup_skill_mechanics(ks, cleaned_c)
            if sql_c is not None and sql_c > 0:
                candidates_to_probe.append((res_c, stypes_c))

        measured_impacts, raw_spirit_sources = probe_spirit_impacts_in_pob(
            service,
            slot,
            stats,
            equipped_groups=equipped_to_probe,
            candidate_skills=candidates_to_probe,
            include_spirit_sources=True,
        )

        if raw_spirit_sources is not None:
            for row in raw_spirit_sources:
                amt = row.get("amount")
                if isinstance(amt, (int, float)) and float(amt) != 0.0:
                    spirit_sources.append(
                        SpiritSourceRow(
                            source_type=str(row.get("sourceType") or "Other"),
                            source_label=str(row.get("sourceLabel") or ""),
                            amount=round(float(amt), 2),
                            mod_type=str(row.get("modType") or "BASE"),
                        )
                    )
        else:
            try:
                from poe2brain.pob.optimizer import explain_calc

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

        raw_built: list[tuple[SpiritSkillReservation, list[str], int, bool]] = []
        for sr in raw_reservations:
            if not isinstance(sr, Mapping) or not sr.get("skillName"):
                continue
            sk_name = str(sr["skillName"])
            low_sk = sk_name.strip().lower()
            g_idx = int(sr["groupIndex"]) if sr.get("groupIndex") is not None else None
            enabled = bool(sr.get("enabled", True))
            ws_lbl = _normalize_ws_label(sr.get("weaponSet"))
            active_in_ws = bool(sr.get("activeInWeaponSet", True))
            base_flat = round(float(sr.get("baseFlat") or 0.0), 2)
            base_pct = round(float(sr.get("basePercent") or 0.0), 2)
            reserved_val = int(round(float(sr.get("totalReserved", sr.get("reserved", 0)) or 0)))
            src_item = str(sr["sourceItemName"]) if sr.get("sourceItemName") else None

            # Match exact engine spiritBreakdown row without cross-contaminating duplicate groups
            bd_match: SpiritBreakdownEntry | None = None
            if g_idx is not None:
                bd_match = bd_by_group_label.get((g_idx, low_sk))
                if bd_match is None:
                    grp_entries = bd_by_group.get(g_idx) or []
                    if len(grp_entries) == 1:
                        bd_match = grp_entries[0]
            else:
                lbl_entries = bd_by_label.get(low_sk) or []
                if len(lbl_entries) == 1:
                    bd_match = lbl_entries[0]

            sg = group_by_index.get(g_idx) if g_idx is not None else None
            include_full_dps = bool(sg.get("includeInFullDPS")) if sg else False
            slot_name = (
                (bd_match.slot_name if bd_match and bd_match.slot_name else None)
                or (str(sr["slotName"]) if sr.get("slotName") else None)
                or (str(sg["slot"]) if sg and sg.get("slot") else None)
            )
            if src_item is None and bd_match and bd_match.source_item_name:
                src_item = bd_match.source_item_name

            item_granted = (
                bd_match.item_granted
                if bd_match is not None
                else (bool(sr.get("itemGranted")) or src_item is not None)
            )
            no_reservation = (
                bd_match.no_reservation
                if bd_match is not None
                else (
                    bool(sr.get("noReservation"))
                    or (item_granted and base_flat == 0.0 and base_pct == 0.0)
                )
            )

            linked_supports = 0
            fallback_adders: list[str] = []
            fallback_adder_cost = 0
            if sg is not None:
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
                        fallback_adders.append(f"{resolved_sup} (+{sup_cost})")
                        fallback_adder_cost += sup_cost

            if bd_match is not None:
                support_flat_reserved = bd_match.support_flat_reserved
                support_adders = (
                    list(bd_match.support_adders)
                    if bd_match.support_adders
                    else (fallback_adders if support_flat_reserved > 0 else [])
                )
                flat_reserved = bd_match.flat_reserved
                percent_reserved = bd_match.percent_reserved
            elif "supportFlatReserved" in sr or "flatReserved" in sr or "percentReserved" in sr:
                support_flat_reserved = int(round(float(sr.get("supportFlatReserved") or 0)))
                sr_adders = sr.get("supportAdders")
                support_adders = (
                    [str(a) for a in sr_adders if a]
                    if isinstance(sr_adders, list)
                    else (fallback_adders if support_flat_reserved > 0 else [])
                )
                flat_reserved = (
                    0 if no_reservation else int(round(float(sr.get("flatReserved") or base_flat)))
                )
                percent_reserved = (
                    0.0
                    if no_reservation
                    else round(float(sr.get("percentReserved") or base_pct), 2)
                )
            else:
                support_flat_reserved = fallback_adder_cost
                support_adders = fallback_adders
                flat_reserved = 0 if no_reservation else int(round(base_flat))
                percent_reserved = 0.0 if no_reservation else base_pct

            _, sql_cost, stypes = _lookup_skill_mechanics(ks, sk_name)
            pct_cost_est = (
                math.ceil(target_pool_total_hint * percent_reserved / 100.0)
                if percent_reserved > 0.0 and target_pool_total_hint > 0
                else 0
            )
            if bd_match is not None and bd_match.total_reserved > 0:
                eff_cost = bd_match.total_reserved
            elif bd_match is not None and (item_granted or no_reservation):
                eff_cost = support_flat_reserved
            elif bd_match is not None and percent_reserved > 0.0:
                eff_cost = flat_reserved + support_flat_reserved + pct_cost_est
            elif reserved_val > 0:
                eff_cost = reserved_val
            elif no_reservation or item_granted:
                eff_cost = support_flat_reserved
            elif percent_reserved > 0.0:
                eff_cost = flat_reserved + support_flat_reserved + pct_cost_est
            elif flat_reserved > 0:
                eff_cost = flat_reserved + support_flat_reserved
            elif base_flat > 0:
                eff_cost = int(round(base_flat)) + support_flat_reserved
            elif sql_cost is not None:
                eff_cost = sql_cost + support_flat_reserved
            else:
                eff_cost = support_flat_reserved

            row_obj = SpiritSkillReservation(
                skill_name=sk_name,
                group_index=g_idx,
                slot_name=slot_name,
                cost=eff_cost,
                base_flat=0.0 if no_reservation else base_flat,
                base_percent=0.0 if no_reservation else base_pct,
                flat_reserved=flat_reserved,
                percent_reserved=percent_reserved,
                support_flat_reserved=support_flat_reserved,
                enabled=enabled,
                weapon_set=ws_lbl,
                active_in_weapon_set=active_in_ws,
                support_adders=support_adders,
                source_item_name=src_item,
                item_granted=item_granted,
                no_reservation=no_reservation,
                is_equipped=True,
                is_locked_include=False,
            )
            raw_built.append((row_obj, stypes, linked_supports, include_full_dps))

        # Drop redundant 0-cost sub-skills in a group that already has a primary reserving skill
        # (e.g., Curses supported by Blasphemy in the same socket group).
        groups_with_cost = {
            r.group_index for r, _, _, _ in raw_built if r.group_index is not None and r.cost > 0
        }
        filtered_built: list[tuple[SpiritSkillReservation, list[str], int, bool]] = []
        for entry_tuple in raw_built:
            r_obj = entry_tuple[0]
            if (
                r_obj.group_index in groups_with_cost
                and r_obj.cost == 0
                and r_obj.percent_reserved == 0.0
                and r_obj.support_flat_reserved == 0
                and not r_obj.item_granted
                and not r_obj.no_reservation
            ):
                continue
            filtered_built.append(entry_tuple)

        # Detect duplicate manual + item-granted Spirit skill groups (e.g. Blink + Sands of Silk)
        item_granted_by_skill: dict[str, list[SpiritSkillReservation]] = {}
        for r_obj, _, _, _ in filtered_built:
            if r_obj.enabled and (
                r_obj.item_granted or r_obj.no_reservation or r_obj.source_item_name
            ):
                item_granted_by_skill.setdefault(r_obj.skill_name.strip().lower(), []).append(r_obj)

        duplicate_granted_skills: list[str] = []
        dup_seen: set[str] = set()
        for r_obj, stypes, linked_supports, include_full_dps in filtered_built:
            low_sk = r_obj.skill_name.strip().lower()
            is_manual_dup = False
            matching_grants = item_granted_by_skill.get(low_sk) or []
            if (
                r_obj.enabled
                and not r_obj.item_granted
                and not r_obj.no_reservation
                and r_obj.source_item_name is None
                and r_obj.cost > 0
                and any(
                    _weapon_sets_overlap(r_obj.weapon_set, g.weapon_set) for g in matching_grants
                )
            ):
                is_manual_dup = True
                if low_sk not in dup_seen:
                    dup_seen.add(low_sk)
                    duplicate_granted_skills.append(r_obj.skill_name)
                    grant_ref = matching_grants[0]
                    grant_src = grant_ref.source_item_name or grant_ref.slot_name or "equipped item"
                    sup_detail = (
                        f" ({r_obj.flat_reserved} base + {r_obj.support_flat_reserved} supports)"
                        if r_obj.support_flat_reserved > 0
                        else ""
                    )
                    grp_tag = (
                        f"group #{r_obj.group_index}"
                        if r_obj.group_index is not None
                        else "manual gem"
                    )
                    grant_tag = (
                        f"group #{grant_ref.group_index}"
                        if grant_ref.group_index is not None
                        else "item grant"
                    )
                    notes.append(
                        f"Duplicate Spirit skill '{r_obj.skill_name}': manual {grp_tag} "
                        f"({r_obj.cost} Spirit{sup_detail}) duplicates item-granted {grant_tag} "
                        f"from {grant_src} (0 base Spirit). Disable the manual group or move "
                        f"supports onto the item-granted skill to reclaim Spirit."
                    )

            score, role, rationale = _score_spirit_skill(
                r_obj.skill_name,
                cost=r_obj.cost,
                skill_types=stypes,
                objective=resolved_objective,
                archetype=archetype,
                is_equipped=True,
                enabled=r_obj.enabled,
                linked_supports=linked_supports,
                include_in_full_dps=include_full_dps,
                source_item_name=r_obj.source_item_name,
                measured=measured_impacts.get(low_sk),
                item_granted=r_obj.item_granted,
                no_reservation=r_obj.no_reservation,
                duplicate_of_item_grant=is_manual_dup,
                support_flat_reserved=r_obj.support_flat_reserved,
                percent_reserved=r_obj.percent_reserved,
            )
            all_reservations.append(
                r_obj.model_copy(
                    update={
                        "duplicate_of_item_grant": is_manual_dup,
                        "value_score": score,
                        "role": role,
                        "rationale": rationale,
                    }
                )
            )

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
                ws2_populated=ws2_populated,
                ws2_tree_configured=ws2_tree_configured,
                active_skill_names=ws_skill_names,
            )

        has_both_generic_auras = any(
            r.enabled
            and r.weapon_set == "Both"
            and (r.cost > 0 or r.percent_reserved > 0.0)
            and not r.duplicate_of_item_grant
            for r in all_reservations
        )
        active_pool = pools_by_ws[target_ws]
        other_ws: Literal[1, 2] = 2 if target_ws == 1 else 1
        other_pool = pools_by_ws[other_ws]
        spirit_overloaded = False
        if active_pool.is_overflowing:
            if ws2_populated and (
                has_both_generic_auras
                or (other_pool.spirit_calculated and not other_pool.is_overflowing)
            ):
                active_pool = active_pool.model_copy(update={"overlap_explained": True})
                pools_by_ws[target_ws] = active_pool
                notes.append(
                    f"Dual-weapon-set Spirit overlap on Weapon Set {target_ws} "
                    f"({active_pool.spirit_reserved}/{active_pool.spirit_total}, "
                    f"{active_pool.spirit_unreserved:+d} free): PoB2 defaults generic persistent "
                    "auras/buffs to 'Both' weapon sets simultaneously. Assign per-set buffs to "
                    "Set 1 vs Set 2 in PoB2 rather than treating this as an impossible overload."
                )
            else:
                spirit_overloaded = True
                if ws2_tree_configured:
                    notes.append(
                        f"True Spirit overload on Weapon Set {target_ws} "
                        f"({active_pool.spirit_reserved}/{active_pool.spirit_total}, "
                        f"{active_pool.spirit_unreserved:+d} free): Weapon Set 2 only configures "
                        "passive tree overrides (no swap weapons or WS2-exclusive skills)."
                    )

        weapon_set_pools = [pools_by_ws[1], pools_by_ws[2]]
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
                    "is_locked_include": (low in include_map) and (not row.duplicate_of_item_grant),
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

        dropped_non_dup = [it for it in dropped_equipped if not it.duplicate_of_item_grant]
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
        elif (
            spirit_overloaded
            and active_pool.is_overflowing
            and dropped_non_dup
            and current_ws_reserved > capacity
        ):
            best_dropped = max(dropped_non_dup, key=lambda it: (it.value_score, -it.cost))
            non_dup_reserved = sum(
                it.cost
                for it in pool_items
                if it.is_equipped and it.enabled and not it.duplicate_of_item_grant
            )
            effective_reserved = (
                non_dup_reserved if non_dup_reserved > capacity else current_ws_reserved
            )
            needed = max(1, effective_reserved - capacity)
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
            unselected_pool = [
                it
                for it in dropped
                if (not it.duplicate_of_item_grant) and it.cost > max(0, unreserved_after)
            ]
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

    applied = False
    applied_changes: list[str] = []
    pob_verified_unreserved_after: int | None = None

    if apply:
        if infeasible_locks:
            notes.append("--apply skipped: locked skills exceed available Spirit capacity.")
        else:
            desired_by_group: dict[int, tuple[bool, str]] = {}
            for item in dropped_equipped:
                if item.enabled and item.group_index is not None:
                    desired_by_group[int(item.group_index)] = (False, item.skill_name)
            for item in selected:
                if item.is_equipped and item.group_index is not None:
                    g_i = int(item.group_index)
                    if not item.enabled:
                        desired_by_group[g_i] = (True, item.skill_name)
                    elif g_i in desired_by_group and not desired_by_group[g_i][0]:
                        # Keep the socket group enabled if another selected skill shares the group.
                        desired_by_group.pop(g_i, None)

            if desired_by_group:
                states_payload = [
                    {"groupIndex": g_i, "skillName": nm, "enabled": en}
                    for g_i, (en, nm) in sorted(desired_by_group.items())
                ]
                service._push_undo_snapshot(slot)
                try:
                    res = service.bridge.call(
                        "set_socket_group_states",
                        {"slot": slot, "states": states_payload},
                    )
                    changed_rows = res.get("changed") if isinstance(res, Mapping) else None
                    if isinstance(changed_rows, list) and changed_rows:
                        for row in changed_rows:
                            act = "Enabled" if row.get("enabled") else "Disabled"
                            applied_changes.append(
                                f"{act} {row.get('label')} (Group #{row.get('groupIndex')})"
                            )
                        applied = True
                except Exception:
                    # Fallback to XML toggle if bridge lacks `set_socket_group_states`.
                    xml_text = service.export_build(slot, fmt="xml")
                    root = ET.fromstring(xml_text)
                    skills_el = root.find("Skills")
                    if skills_el is not None:
                        active_id = skills_el.get("activeSkillSet")
                        sets = skills_el.findall("SkillSet")
                        ss = (
                            next((s for s in sets if s.get("id") == active_id), sets[0])
                            if sets
                            else skills_el
                        )
                        sgs = ss.findall("Skill")
                        for g_i, (en, nm) in sorted(desired_by_group.items()):
                            if 1 <= g_i <= len(sgs):
                                sgs[g_i - 1].set("enabled", "true" if en else "false")
                                act = "Enabled" if en else "Disabled"
                                applied_changes.append(f"{act} {nm} (Group #{g_i})")
                        if applied_changes:
                            service.bridge.call(
                                "load_build_xml",
                                {
                                    "slot": slot,
                                    "xml": ET.tostring(root, encoding="unicode"),
                                    "name": slot,
                                },
                            )
                            applied = True

                if applied:
                    after_st = service.get_stats(slot=slot)
                    pob_verified_unreserved_after = after_st.spirit_unreserved
            else:
                notes.append("--apply: equipped Spirit reservation gems already match solution.")

    return SpiritOptimizationReport(
        slot_name=slot,
        objective=resolved_objective,
        active_weapon_set=target_ws,
        extra_spirit=int(extra_spirit),
        capacity=capacity,
        ws2_populated=ws2_populated,
        ws2_tree_configured=ws2_tree_configured,
        spirit_overloaded=spirit_overloaded,
        weapon_set_pools=weapon_set_pools,
        spirit_sources=spirit_sources,
        spirit_breakdown=spirit_breakdown,
        duplicate_granted_skills=duplicate_granted_skills,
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
        applied=applied,
        applied_changes=applied_changes,
        pob_verified_unreserved_after=pob_verified_unreserved_after,
        notes=notes,
    )
