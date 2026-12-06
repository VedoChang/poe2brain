# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""5-stage zero-buy / low-cost resistance and attribute gap repair cascade for PoE2 0.5.5."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.models.builds import QuestRewardStatus
from poe2brain.pob.fix_gaps.models import GapFixReport, GapFixStep
from poe2brain.pob.fix_gaps.parsers import (
    _CATALYST_SPECS,
    _PASSIVE_QUERY_BY_KEY,
    AugmentSlotCatalog,
    _any_remaining_gap,
    _apply_gains_to_remaining,
    _build_deficits,
    _combine_gains,
    _compute_catalyst_gain,
    _effective_resistances,
    _extract_scalable_jewellery_lines,
    _measure_deficits,
    _parse_jewellery_catalyst_state,
    _parse_stat_gains,
    _recompute_remaining_from_totals,
    _score_coverage,
    _step_category,
)
from poe2brain.pob.optimizer import _rewrite_item_runes, search_passive_tree
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


def _resolve_active_weapon_set(stats: Any, summary: Mapping[str, Any]) -> int:
    """Return the active weapon set (`1` or `2`) for the build's calculated main skill."""
    if getattr(stats, "weapon_set", None) in (1, 2):
        return int(stats.weapon_set)
    skills = summary.get("skills")
    if isinstance(skills, Mapping):
        calc_sg = getattr(stats, "calculated_skill_group", None)
        for grp in skills.get("socketGroups") or ():
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            if grp.get("isMainSkill") or (calc_sg is not None and grp.get("index") == calc_sg):
                grp_slot = str(grp.get("slot") or "")
                if grp_slot in ("Weapon 1 Swap", "Weapon 2 Swap"):
                    return 2
                if grp_slot in ("Weapon 1", "Weapon 2"):
                    return 1
                ws_lbl = str(grp.get("weaponSet") or "")
                if ws_lbl == "Set 2":
                    return 2
                if ws_lbl == "Set 1":
                    return 1
        if skills.get("itemTabWeaponSet") in (1, 2):
            return int(skills["itemTabWeaponSet"])
    if getattr(stats, "item_tab_weapon_set", None) in (1, 2):
        return int(stats.item_tab_weapon_set)
    return 1


_CATALYST_POB_TYPE_BY_KIND: dict[str, str] = {
    "fire": "Fire",
    "cold": "Cold",
    "lightning": "Lightning",
    "chaos": "Chaos",
    "attribute": "Attribute",
}


def _rewrite_item_catalyst(raw_text: str, catalyst_kind: str, quality: int = 20) -> str:
    """Rewrite PoB2 jewellery text to apply `quality`% of `catalyst_kind`."""
    pob_cat = _CATALYST_POB_TYPE_BY_KIND.get(catalyst_kind, catalyst_kind.title())
    lines = raw_text.splitlines()
    out: list[str] = []
    inserted = False
    for line in lines:
        low = line.strip().lower()
        if (
            low.startswith("catalyst:")
            or low.startswith("catalystquality:")
            or low.startswith("quality:")
            or low.startswith("quality (")
        ):
            continue
        if not inserted and low.startswith("implicits:"):
            out.append(f"Catalyst: {pob_cat}")
            out.append(f"CatalystQuality: {int(quality)}")
            inserted = True
        out.append(line)
    if not inserted:
        insert_at = min(3, len(out))
        out.insert(insert_at, f"CatalystQuality: {int(quality)}")
        out.insert(insert_at, f"Catalyst: {pob_cat}")
    return "\n".join(out)


def fix_build_gaps(
    service: BuildService,
    slot: str = "main",
    *,
    target_ele_resist: float = 75.0,
    target_chaos_resist: float = 60.0,
    attr_buffer: int = 0,
    max_passive_points: int = 3,
    verify_in_pob: bool = True,
    apply: bool = False,
) -> GapFixReport:
    """Resolve elemental/chaos resistance and attribute deficits via a zero-buy / low-cost cascade:

    1. Unselected permanent campaign quest rewards (0 currency)
    2. Overwriteable Armour/Shield/Focus/Weapon Rune & Soul Core swaps (preserving socket-bound)
    3. Non-corrupted Ring/Amulet 20% Catalyst upgrades
    4. Reachable passive tree nodes within `max_passive_points` + exact 0.5.5 Gold respec cost
    5. Concise gear recommendations for any remaining unresolved deficits
    """
    stats = service.get_stats(slot=slot)
    summary = service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": True})
    raw_stats = summary.get("stats") or {}
    items = summary.get("items") or []

    rem_res, rem_attr = _measure_deficits(
        stats,
        raw_stats,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
    )
    base_res_gap = dict(rem_res)
    base_attr_gap = dict(rem_attr)
    deficits_before = _build_deficits(rem_res, rem_attr)
    eff_res_before = _effective_resistances(stats, raw_stats)
    base_attr_totals: dict[str, int] = {
        "str": int(stats.str_total),
        "dex": int(stats.dex_total),
        "int": int(stats.int_total),
    }

    steps: list[GapFixStep] = []
    notes: list[str] = []
    pob_verified = False
    pob_res_after: dict[str, float] = {}
    pob_attr_after: dict[str, int] = {}
    quest_config_values: dict[str, Any] = {}
    catalyst_equip: dict[str, str] = {}
    passive_node_ids_to_add: list[int] = []

    if not deficits_before.has_any_gap():
        notes.append("All target resistances and attribute requirements are already satisfied.")
        return GapFixReport(
            slot_name=slot,
            target_ele_resist=target_ele_resist,
            target_chaos_resist=target_chaos_resist,
            attr_buffer=attr_buffer,
            chaos_immune=stats.chaos_immune,
            deficits_before=deficits_before,
            deficits_after=deficits_before,
            all_gaps_resolved=True,
            pob_verified=False,
            steps=[],
            next_gear_recommendations=[],
            notes=notes,
        )

    buf = max(0, int(attr_buffer))
    cur_req_attr: dict[str, int] = {
        "str": int(stats.req_str),
        "dex": int(stats.req_dex),
        "int": int(stats.req_int),
    }
    cur_eff_res: dict[str, float] = dict(eff_res_before)
    cur_attr: dict[str, int] = {
        "str": int(stats.str_total),
        "dex": int(stats.dex_total),
        "int": int(stats.int_total),
    }

    raw_unselected = (
        (summary.get("config") or {}).get("unselectedQuestRewards")
        or summary.get("unselectedQuestRewards")
        or []
    )
    stage1_res_gains: dict[str, float] = {"fire": 0.0, "cold": 0.0, "lightning": 0.0, "chaos": 0.0}
    stage1_attr_gains: dict[str, int] = {"str": 0, "dex": 0, "int": 0}

    for raw_q in raw_unselected:
        if not _any_remaining_gap(rem_res, rem_attr):
            break
        q = QuestRewardStatus.model_validate(raw_q)
        if q.selected:
            continue
        target_label = f"{q.act}: {q.area} ({q.source})"
        if q.kind == "fixed" and q.reward:
            r_g, a_g = _parse_stat_gains(q.reward)
            if stats.chaos_immune:
                r_g.pop("chaos", None)
            if _score_coverage(r_g, a_g, rem_res, rem_attr) > 0:
                _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)
                for k, v in r_g.items():
                    stage1_res_gains[k] = stage1_res_gains.get(k, 0.0) + v
                    cur_eff_res[k] = cur_eff_res.get(k, 0.0) + v
                for k, v in a_g.items():
                    stage1_attr_gains[k] = stage1_attr_gains.get(k, 0) + v
                    cur_attr[k] = cur_attr.get(k, 0) + int(v)
                if q.key:
                    quest_config_values[q.key] = True
                steps.append(
                    GapFixStep(
                        stage="quest_rewards",
                        category=_step_category(r_g, a_g),
                        action=f"Claim permanent quest reward '{q.reward}' ({target_label})",
                        slot_or_target=target_label,
                        gains=_combine_gains(r_g, a_g),
                        cost_summary="0 currency (permanent campaign quest reward)",
                        verified_in_pob=False,
                    )
                )
        elif q.kind == "choice" and q.options:
            best_opt: str | None = None
            best_score = 0.0
            best_rg: dict[str, float] = {}
            best_ag: dict[str, int] = {}
            for opt in q.options:
                opt_low = opt.lower()
                if "reduced" in opt_low or re.search(r"-\d+", opt):
                    continue
                r_g, a_g = _parse_stat_gains(opt)
                if stats.chaos_immune:
                    r_g.pop("chaos", None)
                sc = _score_coverage(r_g, a_g, rem_res, rem_attr)
                if sc > best_score:
                    best_score = sc
                    best_opt = opt
                    best_rg = r_g
                    best_ag = a_g
            if best_opt is not None and best_score > 0:
                _apply_gains_to_remaining(best_rg, best_ag, rem_res, rem_attr)
                for k, v in best_rg.items():
                    stage1_res_gains[k] = stage1_res_gains.get(k, 0.0) + v
                    cur_eff_res[k] = cur_eff_res.get(k, 0.0) + v
                for k, v in best_ag.items():
                    stage1_attr_gains[k] = stage1_attr_gains.get(k, 0) + v
                    cur_attr[k] = cur_attr.get(k, 0) + int(v)
                if q.key:
                    quest_config_values[q.key] = best_opt
                steps.append(
                    GapFixStep(
                        stage="quest_rewards",
                        category=_step_category(best_rg, best_ag),
                        action=f"Select '{best_opt}' at {target_label}",
                        slot_or_target=target_label,
                        gains=_combine_gains(best_rg, best_ag),
                        cost_summary="0 currency (permanent campaign quest choice)",
                        verified_in_pob=False,
                    )
                )

    with GamedataDB() as db:
        ks = KnowledgeService(db=db)
        aug_catalog = AugmentSlotCatalog(ks)
        ele_rune_specs = aug_catalog.ele_resist_specs()
        chaos_rune_name, chaos_rune_gain, chaos_rune_line = aug_catalog.chaos_resist_spec()

        active_weapon_set = _resolve_active_weapon_set(stats, summary)
        armour_slots = {"Body Armour", "Helmet", "Gloves", "Boots"}
        weapon_slots = (
            {"Weapon 1 Swap", "Weapon 2 Swap"}
            if active_weapon_set == 2
            else {"Weapon 1", "Weapon 2"}
        )

        # Track remaining pre-Stage-1 surplus across ALL items so multiple runes contributing
        # to the same overcap cannot all be marked replaceable and uncap the stat together.
        avail_res: dict[str, float] = dict(eff_res_before)
        avail_attr: dict[str, int] = {
            "str": int(stats.str_total),
            "dex": int(stats.dex_total),
            "int": int(stats.int_total),
        }

        slot_inventory: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, Mapping):
                continue
            s_name = str(it.get("slot") or "")
            raw_s_cnt = int(it.get("runeSockets") or 0)
            if raw_s_cnt <= 0:
                continue
            item_type = str(it.get("type") or "").lower()
            item_title = str(it.get("name") or it.get("baseName") or s_name)
            if s_name in armour_slots:
                cat = "armour"
                effect_keys: tuple[str, ...] = (s_name, "Armour", "All")
            elif s_name in weapon_slots:
                if "shield" in item_type:
                    cat = "shield"
                    effect_keys = ("Shield", "Armour", "All")
                elif "focus" in item_type:
                    cat = "focus"
                    effect_keys = ("Focus", "Armour", "All")
                else:
                    cat = "weapon"
                    effect_keys = ("Martial Weapon", "Wand or Staff", "All")
            else:
                continue

            equipped_runes = [str(r) for r in (it.get("runes") or []) if r]
            locked_runes: list[str] = []
            preserved_runes: list[str] = []
            replaceable_runes: list[tuple[str, dict[str, float], dict[str, int]]] = []

            for r_name in equipped_runes:
                eff_map, overwritable = aug_catalog.lookup(r_name)
                if not overwritable:
                    locked_runes.append(r_name)
                    continue
                mod_text = ""
                for ek in effect_keys:
                    if eff_map.get(ek):
                        mod_text = "; ".join(eff_map[ek])
                        break
                r_g, a_g = _parse_stat_gains(mod_text)
                protects_stat = False
                for rk, rv in r_g.items():
                    if rk == "chaos" and stats.chaos_immune:
                        continue
                    target_r = target_chaos_resist if rk == "chaos" else target_ele_resist
                    if avail_res.get(rk, 0.0) - rv < target_r:
                        protects_stat = True
                        break
                if not protects_stat:
                    for ak, av in a_g.items():
                        req_floor = cur_req_attr[ak] + buf
                        if cur_req_attr[ak] > 0 and (avail_attr[ak] - av) < req_floor:
                            protects_stat = True
                            break
                if protects_stat:
                    preserved_runes.append(r_name)
                else:
                    for rk, rv in r_g.items():
                        avail_res[rk] = avail_res.get(rk, 0.0) - rv
                    for ak, av in a_g.items():
                        avail_attr[ak] = avail_attr.get(ak, 0) - int(av)
                    replaceable_runes.append((r_name, r_g, a_g))

            if locked_runes:
                notes.append(
                    f"Preserved socket-bound augment(s) on {item_title} ({s_name}): "
                    f"{', '.join(locked_runes)}."
                )

            empty_cnt = max(0, raw_s_cnt - len(equipped_runes))
            free_cnt = empty_cnt + len(replaceable_runes)
            if free_cnt <= 0:
                continue

            slot_inventory.append(
                {
                    "slot": s_name,
                    "title": item_title,
                    "cat": cat,
                    "raw": str(it["raw"]) if it.get("raw") else "",
                    "locked": locked_runes,
                    "preserved": preserved_runes,
                    "replaceable": replaceable_runes,
                    "empty_cnt": empty_cnt,
                    "free_cnt": free_cnt,
                    "new_runes": [],
                }
            )

        armour_inv = [e for e in slot_inventory if e["cat"] in ("armour", "shield", "focus")]
        weapon_inv = [e for e in slot_inventory if e["cat"] == "weapon"]

        def _pick_attr_rune(
            attr_key: str, needed: int
        ) -> tuple[str, str, dict[str, float], dict[str, int]]:
            greater_spec, perfect_spec = aug_catalog.attr_rune_specs(attr_key)
            r_name, val, mod_line = perfect_spec if needed > greater_spec[1] else greater_spec
            r_g, a_g = _parse_stat_gains(mod_line)
            if not a_g and val > 0:
                a_g = {attr_key: val}
            return r_name, mod_line, r_g, a_g

        if _any_remaining_gap(rem_res, rem_attr):
            for entry in armour_inv:
                while (
                    entry["free_cnt"] > 0
                    and ele_rune_specs
                    and any(rem_res[k] > 0.0 for k in ("fire", "cold", "lightning"))
                ):
                    ele_key, r_name, gain_val, mod_line = max(
                        ele_rune_specs, key=lambda spec: rem_res[spec[0]]
                    )
                    if rem_res[ele_key] <= 0.0:
                        break
                    r_g, a_g = _parse_stat_gains(mod_line)
                    if not r_g and gain_val > 0:
                        r_g = {ele_key: gain_val}
                    entry["new_runes"].append((r_name, mod_line, r_g, a_g))
                    entry["free_cnt"] -= 1
                    _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)

                while (
                    entry["free_cnt"] > 0
                    and (not stats.chaos_immune)
                    and rem_res["chaos"] > 0.0
                    and chaos_rune_gain > 0.0
                ):
                    r_g, a_g = _parse_stat_gains(chaos_rune_line)
                    if not r_g:
                        r_g = {"chaos": chaos_rune_gain}
                    entry["new_runes"].append((chaos_rune_name, chaos_rune_line, r_g, a_g))
                    entry["free_cnt"] -= 1
                    _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)

            # Attribute runes on Weapon sockets first, then Armour/Shield/Focus sockets.
            for entry in [*weapon_inv, *armour_inv]:
                while entry["free_cnt"] > 0 and any(v > 0 for v in rem_attr.values()):
                    attr_key = max(("str", "dex", "int"), key=lambda k: rem_attr[k])
                    needed = rem_attr[attr_key]
                    if needed <= 0:
                        break
                    r_name, mod_line, r_g, a_g = _pick_attr_rune(attr_key, needed)
                    entry["new_runes"].append((r_name, mod_line, r_g, a_g))
                    entry["free_cnt"] -= 1
                    _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)

    modified_equip: dict[str, str] = {}
    rune_step_slots: list[tuple[GapFixStep, str]] = []
    any_stage2_swaps = False
    for entry in slot_inventory:
        chosen_list = entry["new_runes"]
        if not chosen_list:
            continue
        any_stage2_swaps = True
        k_new = len(chosen_list)
        overwritten_cnt = max(0, k_new - entry["empty_cnt"])
        overwritten_tuples = entry["replaceable"][:overwritten_cnt]
        untouched_replaceable = [rn for (rn, _rg, _ag) in entry["replaceable"][overwritten_cnt:]]
        keep_runes = [*entry["locked"], *entry["preserved"], *untouched_replaceable]
        new_rune_names = [x[0] for x in chosen_list]
        if entry["raw"]:
            modified_equip[entry["slot"]] = _rewrite_item_runes(
                entry["raw"], keep_runes, new_rune_names
            )

        for _old_name, lost_rg, lost_ag in overwritten_tuples:
            for rk, rv in lost_rg.items():
                cur_eff_res[rk] = cur_eff_res.get(rk, 0.0) - rv
            for ak, av in lost_ag.items():
                cur_attr[ak] = cur_attr.get(ak, 0) - int(av)

        counts: dict[str, int] = {}
        line_by_rune: dict[str, str] = {}
        agg_rg: dict[str, float] = {}
        agg_ag: dict[str, int] = {}
        for r_name, mod_line, r_g, a_g in chosen_list:
            counts[r_name] = counts.get(r_name, 0) + 1
            line_by_rune[r_name] = mod_line
            for rk, rv in r_g.items():
                agg_rg[rk] = agg_rg.get(rk, 0.0) + rv
                cur_eff_res[rk] = cur_eff_res.get(rk, 0.0) + rv
            for ak, av in a_g.items():
                agg_ag[ak] = agg_ag.get(ak, 0) + av
                cur_attr[ak] = cur_attr.get(ak, 0) + int(av)

        for _old_name, lost_rg, lost_ag in overwritten_tuples:
            for rk, rv in lost_rg.items():
                agg_rg[rk] = agg_rg.get(rk, 0.0) - rv
            for ak, av in lost_ag.items():
                agg_ag[ak] = agg_ag.get(ak, 0) - int(av)

        rune_summary = ", ".join(f"{cnt}x {rn} ({line_by_rune[rn]})" for rn, cnt in counts.items())
        rune_step = GapFixStep(
            stage="rune_swaps",
            category=_step_category(agg_rg, agg_ag),
            action=f"Socket {rune_summary} into {entry['title']} ({entry['slot']})",
            slot_or_target=f"{entry['slot']} ({entry['title']})",
            gains=_combine_gains(agg_rg, agg_ag),
            cost_summary=f"{k_new} overwriteable socket(s) (standard 0.5.5 Rune/Soul Core)",
            verified_in_pob=False,
        )
        steps.append(rune_step)
        rune_step_slots.append((rune_step, str(entry["slot"])))

    if any_stage2_swaps:
        rem_res, rem_attr = _recompute_remaining_from_totals(
            cur_eff_res,
            cur_attr,
            cur_req_attr,
            chaos_immune=stats.chaos_immune,
            target_ele_resist=target_ele_resist,
            target_chaos_resist=target_chaos_resist,
            attr_buffer=attr_buffer,
        )

    verified_equip_slots: set[str] = set()
    if verify_in_pob and modified_equip:
        try:
            with service._scratch_slot(slot, prefix="fixgaps", restore_slot=slot) as tmp:
                for equipment_slot, item_text in modified_equip.items():
                    service.bridge.call(
                        "equip_item",
                        {
                            "slot": tmp,
                            "targetSlot": equipment_slot,
                            "itemText": item_text,
                        },
                    )
                after_stats = service.get_stats(slot=tmp)
                after_sum = service.bridge.call(
                    "get_build_summary", {"slot": tmp, "includeItemRaw": False}
                )
                after_raw: Mapping[str, Any] = after_sum.get("stats") or {}

            eff_after = _effective_resistances(after_stats, after_raw)
            after_attr_totals: dict[str, int] = {
                "str": int(after_stats.str_total),
                "dex": int(after_stats.dex_total),
                "int": int(after_stats.int_total),
            }
            post_res_gap, post_attr_gap = _measure_deficits(
                after_stats,
                after_raw,
                target_ele_resist=target_ele_resist,
                target_chaos_resist=target_chaos_resist,
                attr_buffer=attr_buffer,
            )

            def _step_reduced_deficit(step: GapFixStep) -> bool:
                pos_keys = [k for k, v in step.gains.items() if v > 0]
                if not pos_keys:
                    return False
                targeted_deficit_keys = [
                    k
                    for k in pos_keys
                    if (k in base_res_gap and base_res_gap[k] > 0.0)
                    or (k in base_attr_gap and base_attr_gap[k] > 0)
                ]
                check_keys = targeted_deficit_keys or pos_keys
                improved_any = False
                for k in check_keys:
                    if k in eff_after:
                        delta = eff_after[k] - eff_res_before.get(k, 0.0)
                        gap_reduced = post_res_gap.get(k, 0.0) < base_res_gap.get(k, 0.0)
                        if k in targeted_deficit_keys:
                            if delta <= 0.0 or not gap_reduced:
                                return False
                            improved_any = True
                        elif delta > 0.0:
                            improved_any = True
                    elif k in after_attr_totals:
                        delta_a = after_attr_totals[k] - base_attr_totals.get(k, 0)
                        gap_reduced_a = post_attr_gap.get(k, 0) < base_attr_gap.get(k, 0)
                        if k in targeted_deficit_keys:
                            if delta_a <= 0 or not gap_reduced_a:
                                return False
                            improved_any = True
                        elif delta_a > 0:
                            improved_any = True
                return improved_any

            all_rune_steps_ok = bool(rune_step_slots)
            for r_step, eq_slot in rune_step_slots:
                if _step_reduced_deficit(r_step):
                    r_step.verified_in_pob = True
                    verified_equip_slots.add(eq_slot)
                else:
                    r_step.verified_in_pob = False
                    all_rune_steps_ok = False
                    notes.append(
                        f"PoB2 verification did not observe deficit reduction for rune swap on "
                        f"{r_step.slot_or_target}; step left unverified."
                    )
            pob_verified = all_rune_steps_ok

            pob_res_after = {
                "fire": round(after_stats.fire_resist, 1),
                "cold": round(after_stats.cold_resist, 1),
                "lightning": round(after_stats.lightning_resist, 1),
                "chaos": round(after_stats.chaos_resist, 1),
            }
            pob_attr_after = {
                "str": int(after_stats.str_total),
                "dex": int(after_stats.dex_total),
                "int": int(after_stats.int_total),
            }

            cur_eff_res = {
                rk: eff_after[rk] + stage1_res_gains.get(rk, 0.0)
                for rk in ("fire", "cold", "lightning", "chaos")
            }
            cur_attr = {
                "str": int(after_stats.str_total) + stage1_attr_gains.get("str", 0),
                "dex": int(after_stats.dex_total) + stage1_attr_gains.get("dex", 0),
                "int": int(after_stats.int_total) + stage1_attr_gains.get("int", 0),
            }
            cur_req_attr = {
                "str": int(after_stats.req_str),
                "dex": int(after_stats.req_dex),
                "int": int(after_stats.req_int),
            }
            rem_res, rem_attr = _recompute_remaining_from_totals(
                cur_eff_res,
                cur_attr,
                cur_req_attr,
                chaos_immune=after_stats.chaos_immune,
                target_ele_resist=target_ele_resist,
                target_chaos_resist=target_chaos_resist,
                attr_buffer=attr_buffer,
            )
        except Exception as exc:
            notes.append(f"PoB2 rune swap verification skipped: {exc}")
    else:
        verified_equip_slots = set(modified_equip.keys())

    if _any_remaining_gap(rem_res, rem_attr):
        jewellery_slots = ("Ring 1", "Ring 2", "Amulet")
        items_by_slot = {str(it.get("slot") or ""): it for it in items if isinstance(it, Mapping)}
        for j_slot in jewellery_slots:
            if not _any_remaining_gap(rem_res, rem_attr):
                break
            it = items_by_slot.get(j_slot)
            if not it:
                continue
            raw_text = str(it.get("raw") or "")
            if not raw_text:
                continue
            existing_q, existing_cat, unmod = _parse_jewellery_catalyst_state(raw_text)
            if bool(it.get("corrupted")) or unmod:
                continue
            mod_lines = _extract_scalable_jewellery_lines(raw_text)
            if not mod_lines:
                continue

            best_cat_name: str | None = None
            best_cat_kind: str | None = None
            best_score = 0.0
            best_rg: dict[str, float] = {}
            best_ag: dict[str, int] = {}

            for cat_name, cat_kind, trigger_keys in _CATALYST_SPECS:
                if cat_kind == "chaos" and stats.chaos_immune:
                    continue
                r_g, a_g = _compute_catalyst_gain(
                    mod_lines,
                    catalyst_kind=cat_kind,
                    trigger_keys=trigger_keys,
                    existing_quality=existing_q,
                    existing_catalyst=existing_cat,
                )
                if stats.chaos_immune:
                    r_g.pop("chaos", None)

                # Reject catalyst replacements that uncap or worsen any resist or required attribute
                breaks_floor = False
                for rk, rv in r_g.items():
                    if rv < 0:
                        target_r = target_chaos_resist if rk == "chaos" else target_ele_resist
                        if cur_eff_res[rk] + rv < min(target_r, cur_eff_res[rk]):
                            breaks_floor = True
                            break
                if not breaks_floor:
                    for ak, av in a_g.items():
                        if av < 0 and cur_req_attr[ak] > 0:
                            req_floor = cur_req_attr[ak] + buf
                            if cur_attr[ak] + av < min(req_floor, cur_attr[ak]):
                                breaks_floor = True
                                break
                if breaks_floor:
                    continue

                sc = _score_coverage(r_g, a_g, rem_res, rem_attr)
                if sc > best_score:
                    best_score = sc
                    best_cat_name = cat_name
                    best_cat_kind = cat_kind
                    best_rg = r_g
                    best_ag = a_g

            if best_cat_name is not None and best_score > 0:
                item_title = str(it.get("name") or it.get("baseName") or j_slot)
                if best_cat_kind is not None:
                    catalyst_equip[j_slot] = _rewrite_item_catalyst(raw_text, best_cat_kind, 20)
                for rk, rv in best_rg.items():
                    cur_eff_res[rk] = cur_eff_res.get(rk, 0.0) + rv
                for ak, av in best_ag.items():
                    cur_attr[ak] = cur_attr.get(ak, 0) + int(av)
                rem_res, rem_attr = _recompute_remaining_from_totals(
                    cur_eff_res,
                    cur_attr,
                    cur_req_attr,
                    chaos_immune=stats.chaos_immune,
                    target_ele_resist=target_ele_resist,
                    target_chaos_resist=target_chaos_resist,
                    attr_buffer=attr_buffer,
                )
                replace_note = (
                    f" (replaces existing {existing_q}% {existing_cat} quality)"
                    if existing_q > 0 and existing_cat and existing_cat != best_cat_kind
                    else (f" (top up from {existing_q}% to 20%)" if existing_q > 0 else "")
                )
                steps.append(
                    GapFixStep(
                        stage="jewellery_catalysts",
                        category=_step_category(best_rg, best_ag),
                        action=(
                            f"Apply {best_cat_name} to 20% Quality on {item_title} ({j_slot})"
                            f"{replace_note}"
                        ),
                        slot_or_target=f"{j_slot} ({item_title})",
                        gains=_combine_gains(best_rg, best_ag),
                        cost_summary=f"20x {best_cat_name} (no gear replacement)",
                        verified_in_pob=False,
                    )
                )

    if _any_remaining_gap(rem_res, rem_attr) and max_passive_points > 0:
        points_left = int(max_passive_points)
        gold_est = estimate_poe2_gold_respec(stats.level)
        used_node_ids: set[int] = set()

        deficit_priorities: list[tuple[float, str]] = []
        for k in ("fire", "cold", "lightning"):
            if rem_res[k] > 0.0:
                deficit_priorities.append((rem_res[k] * 1.2, k))
        for k in ("str", "dex", "int"):
            if rem_attr[k] > 0:
                deficit_priorities.append((float(rem_attr[k]) * 1.4, k))
        if (not stats.chaos_immune) and rem_res["chaos"] > 0.0:
            deficit_priorities.append((rem_res["chaos"] * 0.9, "chaos"))
        deficit_priorities.sort(key=lambda x: x[0], reverse=True)

        for _, gap_key in deficit_priorities:
            if points_left <= 0 or not _any_remaining_gap(rem_res, rem_attr):
                break
            if gap_key in rem_res and rem_res[gap_key] <= 0.0:
                continue
            if gap_key in rem_attr and rem_attr[gap_key] <= 0:
                continue

            query = _PASSIVE_QUERY_BY_KEY[gap_key]
            try:
                tree_report = search_passive_tree(
                    service,
                    query,
                    slot=slot,
                    max_path_dist=points_left,
                    top_n=5,
                )
            except Exception as exc:
                notes.append(f"Passive tree search for '{query}' skipped: {exc}")
                continue

            ranked_nodes: list[tuple[int, float, Any, dict[str, float], dict[str, int]]] = []
            for node in tree_report.matches:
                if node.node_id in used_node_ids:
                    continue
                if node.path_dist is None or node.path_dist <= 0 or node.path_dist > points_left:
                    continue
                r_g, a_g = _parse_stat_gains("\n".join(node.stats))
                if stats.chaos_immune:
                    r_g.pop("chaos", None)
                cov = _score_coverage(r_g, a_g, rem_res, rem_attr)
                if cov > 0:
                    ranked_nodes.append((node.path_dist, -(cov / node.path_dist), node, r_g, a_g))

            ranked_nodes.sort(key=lambda item: (item[0], item[1]))
            for p_dist, _, node, r_g, a_g in ranked_nodes:
                if p_dist > points_left:
                    continue
                if _score_coverage(r_g, a_g, rem_res, rem_attr) <= 0:
                    continue
                used_node_ids.add(node.node_id)
                path_ids = [
                    int(nid) for nid in (getattr(node, "path_node_ids", None) or [node.node_id])
                ]
                for nid in path_ids:
                    if nid not in passive_node_ids_to_add:
                        passive_node_ids_to_add.append(nid)
                points_left -= p_dist
                _apply_gains_to_remaining(r_g, a_g, rem_res, rem_attr)
                respec_gold = p_dist * gold_est.gold_per_passive_point
                stat_preview = "; ".join(node.stats[:3])
                steps.append(
                    GapFixStep(
                        stage="passive_nodes",
                        category=_step_category(r_g, a_g),
                        action=f"Allocate '{node.name}' ({p_dist} pt(s)): {stat_preview}",
                        slot_or_target=f"Passive #{node.node_id} ({node.name})",
                        gains=_combine_gains(r_g, a_g),
                        cost_summary=(
                            f"{p_dist} passive point(s) (0 Gold if unspent; "
                            f"{respec_gold:,} Gold to respec at Lv{stats.level})"
                        ),
                        verified_in_pob=False,
                    )
                )
                break

    applied_mutations: list[str] = []
    if apply:
        if quest_config_values:
            try:
                service.bridge.call("set_config", {"slot": slot, "values": quest_config_values})
                applied_mutations.append(
                    f"quest_rewards: set {len(quest_config_values)} quest reward config key(s)"
                )
            except Exception as exc:
                notes.append(f"Failed to apply quest rewards: {exc}")

        equip_to_apply: dict[str, str] = {
            eq_slot: txt
            for eq_slot, txt in modified_equip.items()
            if eq_slot in verified_equip_slots
        }
        equip_to_apply.update(catalyst_equip)
        for eq_slot, item_text in equip_to_apply.items():
            try:
                service.bridge.call(
                    "equip_item",
                    {"slot": slot, "targetSlot": eq_slot, "itemText": item_text},
                )
                applied_mutations.append(f"equip_item: updated {eq_slot}")
            except Exception as exc:
                notes.append(f"Failed to apply item update on {eq_slot}: {exc}")

        if passive_node_ids_to_add:
            try:
                service.bridge.call(
                    "mutate_tree",
                    {"slot": slot, "addNodeIds": passive_node_ids_to_add},
                )
                applied_mutations.append(
                    f"mutate_tree: allocated {len(passive_node_ids_to_add)} passive node(s)"
                )
            except Exception as exc:
                notes.append(f"Failed to apply passive tree allocations: {exc}")

        if applied_mutations:
            try:
                live_stats = service.get_stats(slot=slot)
                live_sum = service.bridge.call(
                    "get_build_summary", {"slot": slot, "includeItemRaw": False}
                )
                live_raw: Mapping[str, Any] = live_sum.get("stats") or {}
                pob_res_after = {
                    "fire": round(live_stats.fire_resist, 1),
                    "cold": round(live_stats.cold_resist, 1),
                    "lightning": round(live_stats.lightning_resist, 1),
                    "chaos": round(live_stats.chaos_resist, 1),
                }
                pob_attr_after = {
                    "str": int(live_stats.str_total),
                    "dex": int(live_stats.dex_total),
                    "int": int(live_stats.int_total),
                }
                rem_res, rem_attr = _measure_deficits(
                    live_stats,
                    live_raw,
                    target_ele_resist=target_ele_resist,
                    target_chaos_resist=target_chaos_resist,
                    attr_buffer=attr_buffer,
                )
            except Exception as exc:
                notes.append(f"Post-apply PoB2 stat refresh skipped: {exc}")

    deficits_after = _build_deficits(rem_res, rem_attr)
    all_resolved = not deficits_after.has_any_gap()
    next_gear_recs: list[str] = []

    if not all_resolved:
        ele_rem = [
            f"{k.title()} (-{rem_res[k]:g}%)"
            for k in ("fire", "cold", "lightning")
            if rem_res[k] > 0.0
        ]
        if ele_rem:
            next_gear_recs.append(
                f"Still uncapped on Elemental Resistances ({', '.join(ele_rem)}): upgrade a "
                "Ring, Boots, Belt, or Gloves suffix or add an Artificer's Orb socket on "
                "unsocketed Armour."
            )
        if (not stats.chaos_immune) and rem_res["chaos"] > 0.0:
            next_gear_recs.append(
                f"Still short {rem_res['chaos']:g}% Chaos Resistance: swap to an Amethyst Ring "
                "base, add a Chaos Resistance suffix on Ring/Belt/Helmet, or add another "
                "Soul Core of Tacati (+13%)."
            )
        attr_rem = [
            f"{k.upper()} (-{rem_attr[k]})" for k in ("str", "dex", "int") if rem_attr[k] > 0
        ]
        if attr_rem:
            next_gear_recs.append(
                f"Still short on Attributes ({', '.join(attr_rem)}): reroll small +5 travel "
                "attribute nodes on the passive tree (0.5.5 Gold respec), roll Strength/Dexterity/"
                "Intelligence or All Attributes on Amulet/Rings/Gloves, or upgrade to Perfect "
                "Robust/Adept/Resolve Runes (+15)."
            )

    return GapFixReport(
        slot_name=slot,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
        chaos_immune=stats.chaos_immune,
        deficits_before=deficits_before,
        deficits_after=deficits_after,
        all_gaps_resolved=all_resolved,
        pob_verified=pob_verified,
        pob_verified_resists_after=pob_res_after,
        pob_verified_attributes_after=pob_attr_after,
        steps=steps,
        next_gear_recommendations=next_gear_recs,
        notes=notes,
        applied=bool(applied_mutations),
        applied_mutations=applied_mutations,
    )
