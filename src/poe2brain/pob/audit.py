# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    ActiveSkillTelemetry,
    BuildStats,
    DewateredAudit,
    QuestRewardStatus,
    SkillPartTelemetry,
    SkillWeaponSetBinding,
    SpiritReservationEntry,
    StrippedPobFlag,
    UnmodeledMechanicWarning,
    WeaponSwapAudit,
)
from poe2brain.pob.cn import unverified_item_resistances
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks
from poe2brain.pob.stats import _elemental_resistances, _spirit_reading, _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


_CONDITIONAL_PADDING_SUPPORTS: tuple[tuple[str, str], ...] = (
    (
        "rageforged",
        "Rageforged (怒火锤炼) consumes Rage per hit for conditional More damage — "
        "verify Rage generation sustains 100% uptime in Pinnacle fights.",
    ),
    (
        "minion pact",
        "Minion Pact (召唤契约) sacrifices Minion life for conditional More damage — "
        "verify disposable minions stay alive every cast/attack.",
    ),
    (
        "ambush",
        "Ambush only applies on Full-Life / opening hits and severely inflates sustained Boss DPS.",
    ),
    (
        "execute",
        "Execute only applies against Low-Life enemies — "
        "check true sustained DPS rather than execute-window tooltip.",
    ),
    (
        "hourglass",
        "Hourglass adds a long cooldown for burst More damage — check sustained rotation uptime.",
    ),
    (
        "exploit weakness",
        "Exploit Weakness requires consuming Broken Armour — "
        "verify reliable Armour Break application on bosses.",
    ),
    (
        "close combat",
        "Close Combat requires point-blank range for full More damage — "
        "account for boss movement downtime.",
    ),
)


def _detect_conditional_support_padding(
    skills_block: Mapping[str, Any] | None,
    sust_stats: BuildStats,
) -> list[str]:
    """Flag conditional burst/bait support gems and unsustainable attack/cast speed padding."""
    flags: list[str] = []
    if isinstance(skills_block, Mapping):
        groups = [
            g
            for g in (skills_block.get("socketGroups") or [])
            if isinstance(g, Mapping) and g.get("enabled", True)
        ]
        target_groups = [g for g in groups if g.get("isMainSkill")] or groups[:1]
        seen_keys: set[str] = set()
        for grp in target_groups:
            for gem in grp.get("gems") or []:
                if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                    continue
                if not gem.get("isSupport"):
                    continue
                raw_name = str(gem.get("name") or "").strip()
                low = raw_name.lower()
                for prefix, note in _CONDITIONAL_PADDING_SUPPORTS:
                    if low.startswith(prefix) and prefix not in seen_keys:
                        seen_keys.add(prefix)
                        flags.append(f"Conditional support padding ({raw_name}): {note}")
                        break

    if (
        sust_stats.attack_cast_speed >= 8.0
        and sust_stats.mana_per_second_cost > 0
        and not sust_stats.mana_sustainable
    ):
        flags.append(
            f"Inflated attack/cast speed ({sust_stats.attack_cast_speed:.2f}/s) exceeds "
            f"sustainable mana recovery ({sust_stats.mana_regen:.0f}/s vs "
            f"{sust_stats.mana_per_second_cost:.0f}/s cost) — "
            "sheet DPS may be padded by unplayable APS/CPS."
        )
    return flags


_UNMODELED_SKILL_RULES: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    (
        "unmodeled_tempest_bell",
        ("tempest bell",),
        "high",
        "PoB2 does not simulate Tempest Bell combo shockwave pulses or multi-ailment resonance; "
        "actual boss burst DPS substantially exceeds single-strike sheet DPS.",
    ),
    (
        "unmodeled_meta_trigger_energy",
        (
            "cast on critical",
            "cast on shock",
            "cast on freeze",
            "cast on ignite",
            "cast on minion death",
            "cast on melee kill",
            "cast on melee stun",
            "barrier invocation",
            "elemental invocation",
            "reaper's invocation",
        ),
        "high",
        "PoB2 does not dynamically simulate Meta Energy gain rate vs trigger cooldowns; "
        "verify trigger frequency and mana sustain separately from sheet DPS.",
    ),
    (
        "unmodeled_infernal_cry_empower",
        ("infernal cry",),
        "medium",
        "PoB2 does not fully model Infernal Cry exerted combustion explosions or warcry "
        "cadence uptime across multi-skill rotations.",
    ),
    (
        "unmodeled_glory_accumulation",
        ("hammer of the gods", "ancestral cry", "spear of solaris"),
        "medium",
        "PoB2 does not simulate combat Glory accumulation rate or Glory-gated skill cadence; "
        "treat average DPS as a single-cast snapshot rather than sustained boss uptime.",
    ),
    (
        "unmodeled_fists_of_stone_combo",
        ("fists of stone", "hollow palm"),
        "medium",
        "PoB2 only models static single-skill hit stats for unarmed/Stonefist setups and "
        "underweights multi-skill combo/Bell/Wave interactions.",
    ),
)


def _detect_unmodeled_poe2_mechanics(
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
    *,
    has_headhunter: bool = False,
) -> list[UnmodeledMechanicWarning]:
    """Flag PoE2 0.5.5 skills/items with known PoB2 simulation gaps."""
    observed: list[str] = []
    if sust_stats.main_skill:
        observed.append(sust_stats.main_skill)
    observed.extend(sust_stats.active_skills)
    observed.extend(sust_stats.keystones)
    observed.extend(sust_stats.ascendancy_notables)
    if isinstance(skills_block, Mapping):
        for grp in skills_block.get("socketGroups") or []:
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            for key in ("label", "mainActiveSkill", "sourceItemName"):
                val = str(grp.get(key) or "").strip()
                if val:
                    observed.append(val)
            for gem in grp.get("gems") or []:
                if isinstance(gem, Mapping) and gem.get("enabled", True):
                    gname = str(gem.get("name") or "").strip()
                    if gname:
                        observed.append(gname)

    out: list[UnmodeledMechanicWarning] = []
    seen_codes: set[str] = set()
    for code, needles, severity, reason in _UNMODELED_SKILL_RULES:
        for label in observed:
            low = label.lower()
            if any(nd in low for nd in needles):
                if code not in seen_codes:
                    seen_codes.add(code)
                    out.append(
                        UnmodeledMechanicWarning(
                            code=code,
                            skill_or_item=label,
                            severity=severity,  # type: ignore[arg-type]
                            reason=reason,
                        )
                    )
                break
    if has_headhunter and "unmodeled_headhunter_buffs" not in seen_codes:
        out.append(
            UnmodeledMechanicWarning(
                code="unmodeled_headhunter_buffs",
                skill_or_item="Headhunter",
                severity="info",
                reason=(
                    "PoB2 cannot simulate dynamic rare-monster stolen modifiers; "
                    "mapping DPS/speed/EHP will far exceed static boss sheet stats."
                ),
            )
        )
    return out


@lru_cache(maxsize=1)
def _load_lineage_support_index() -> tuple[dict[str, str], dict[str, str]]:
    """Return `(by_id_lower -> canonical_name, by_name_lower -> canonical_name)` for SQLite
    Lineage Support gems (`max_copies_per_char = 1`).
    """
    by_id: dict[str, str] = {}
    by_name: dict[str, str] = {}
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT id, name FROM gems "
            "WHERE max_copies_per_char = 1 OR gem_kind = 'lineage_support'"
        )
    for row in rows:
        canonical = str(row["name"] or "").strip()
        if not canonical:
            continue
        gid = str(row["id"] or "").strip().lower()
        if gid:
            by_id[gid] = canonical
        by_name[canonical.lower()] = canonical
    return by_id, by_name


def _detect_duplicate_lineage_supports(
    skills_block: Mapping[str, Any] | None,
) -> list[tuple[str, list[str]]]:
    """Detect PoE2 Lineage Support gems (`max_copies_per_char = 1`) equipped more than once."""
    if not isinstance(skills_block, Mapping):
        return []
    by_id, by_name = _load_lineage_support_index()
    occurrences: dict[str, list[str]] = {}
    for grp in skills_block.get("socketGroups") or []:
        if not isinstance(grp, Mapping) or not grp.get("enabled", True):
            continue
        g_idx = grp.get("index")
        grp_label = str(grp.get("mainActiveSkillName") or "").strip()
        if not grp_label:
            for g in grp.get("gems") or []:
                if isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport"):
                    grp_label = str(g.get("name") or g.get("nameSpec") or "").strip()
                    if grp_label:
                        break
        if not grp_label:
            grp_label = str(grp.get("label") or f"Group #{g_idx or '?'}").strip()
        loc_tag = f"#{g_idx} {grp_label}" if g_idx is not None else grp_label

        for gem in grp.get("gems") or []:
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            canonical: str | None = None
            for id_key in ("gemId", "gameId", "skillId"):
                raw_id = str(gem.get(id_key) or "").strip().lower()
                if raw_id and raw_id in by_id:
                    canonical = by_id[raw_id]
                    break
            if canonical is None:
                for nm_key in ("name", "nameSpec"):
                    raw_nm = str(gem.get(nm_key) or "").strip().lower()
                    if raw_nm and raw_nm in by_name:
                        canonical = by_name[raw_nm]
                        break
            if canonical is None and gem.get("isLineage"):
                raw_nm = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if raw_nm:
                    canonical = raw_nm
            if canonical is not None:
                occurrences.setdefault(canonical, []).append(loc_tag)

    return [
        (name, locs)
        for name, locs in sorted(occurrences.items())
        if len(locs) >= 2
    ]


def audit_build(
    service: BuildService,
    slot: str = "main",
    *,
    apply_dewater: bool = False,
    keep: Sequence[str] | None = None,
    skill_group: int | None = None,
) -> DewateredAudit:
    params: dict[str, Any] = {"slot": slot, "apply": apply_dewater}
    if keep:
        params["keep"] = list(keep)
    timeout_s = max(service.bridge.request_timeout, 120.0)
    if skill_group is not None:
        sg_int = int(skill_group)
        if apply_dewater:
            exported = service.bridge.call("export_build_xml", {"slot": slot})
            service.bridge.call(
                "load_build_xml",
                {"slot": slot, "xml": exported["xml"], "skillGroup": sg_int},
            )
            res = service.bridge.call("audit_build", params, timeout=timeout_s)
        else:
            active_slot = slot
            try:
                active_slot = str(service.list_slots().get("activeSlot") or slot)
            except Exception:
                active_slot = slot
            with service._scratch_slot(
                slot, prefix="audit_sg", restore_slot=active_slot
            ) as work_slot:
                exported = service.bridge.call("export_build_xml", {"slot": work_slot})
                service.bridge.call(
                    "load_build_xml",
                    {"slot": work_slot, "xml": exported["xml"], "skillGroup": sg_int},
                )
                res = service.bridge.call(
                    "audit_build",
                    {**params, "slot": work_slot},
                    timeout=timeout_s,
                )
    else:
        res = service.bridge.call("audit_build", params, timeout=timeout_s)

    char_info = res.get("character")
    skills_info = res.get("skills")
    tree_info = res.get("tree")

    raw_stats = _to_build_stats(
        res.get("rawStats") or {},
        character=char_info,
        skills=skills_info,
        tree=tree_info,
    )
    sust_stats = _to_build_stats(
        res.get("sustainableStats") or {},
        character=char_info,
        skills=skills_info,
        tree=tree_info,
    )
    ws_raw = res.get("weaponSwap") or {}
    alt_stats = (
        _to_build_stats(
            ws_raw["alternateStats"], character=char_info, skills=skills_info, tree=tree_info
        )
        if ws_raw.get("alternateStats")
        else None
    )

    stripped: list[StrippedPobFlag] = []
    for c in res.get("culprits") or []:
        stripped.append(
            StrippedPobFlag(
                flag=str(c.get("key") or c.get("id") or "unknown"),
                raw_value=c.get("originalValue"),
                sustainable_value=c.get("sustainableValue"),
                dps_inflation_pct=round(float(c.get("dpsInflationPct") or 0.0), 2),
                ehp_inflation_pct=round(float(c.get("ehpInflationPct") or 0.0), 2),
                reason=str(c.get("label") or c.get("category") or ""),
            )
        )

    warnings: list[str] = list(sust_stats.import_warnings)
    warning_codes: list[str] = []
    if skills_info.get("ambiguousGrantedSkills"):
        warning_codes.append("ambiguous_granted_skills")
    skill_weapon_sets: list[SkillWeaponSetBinding] = []
    for sg in skills_info.get("socketGroups") or []:
        if not sg.get("enabled", True):
            continue
        active_nm = sg.get("mainActiveSkillName")
        if not active_nm:
            gems_raw = sg.get("gems") or []
            active_nm = next(
                (
                    g.get("name")
                    for g in gems_raw
                    if g.get("enabled", True) and not g.get("isSupport")
                ),
                None,
            )
        if active_nm:
            ws_lbl = sg.get("weaponSet")
            skill_weapon_sets.append(
                SkillWeaponSetBinding(
                    group_index=int(sg.get("index") or 0),
                    skill_name=str(active_nm),
                    weapon_set=ws_lbl if ws_lbl in ("Set 1", "Set 2", "Both") else "Both",
                    weapon_set_locked=bool(sg.get("weaponSetLocked")),
                    slot=sg.get("slot") or None,
                    source_item_name=sg.get("sourceItemName") or None,
                    include_in_full_dps=bool(sg.get("includeInFullDPS")),
                )
            )

    spirit_reservations: list[SpiritReservationEntry] = []
    for sr in skills_info.get("spiritReservations") or []:
        if not isinstance(sr, Mapping) or not sr.get("skillName"):
            continue
        ws_lbl = sr.get("weaponSet")
        spirit_reservations.append(
            SpiritReservationEntry(
                group_index=int(sr.get("groupIndex") or 0),
                skill_name=str(sr.get("skillName")),
                enabled=bool(sr.get("enabled", True)),
                weapon_set=ws_lbl if ws_lbl in ("Set 1", "Set 2", "Both") else "Both",
                active_in_weapon_set=bool(sr.get("activeInWeaponSet", True)),
                base_flat=round(float(sr.get("baseFlat") or 0.0), 2),
                base_percent=round(float(sr.get("basePercent") or 0.0), 2),
                reserved=int(sr.get("reserved") or 0),
                source_item_name=sr.get("sourceItemName") or None,
            )
        )

    unselected_quests = [
        QuestRewardStatus.model_validate(q) for q in (res.get("unselectedQuestRewards") or [])
    ]
    if sust_stats.level >= 65 and unselected_quests:
        warning_codes.append("unselected_quest_rewards")
        quest_labels = [f"{q.act}: {q.area}" for q in unselected_quests[:4]]
        more = f" (+{len(unselected_quests) - 4} more)" if len(unselected_quests) > 4 else ""
        warnings.append(
            f"{len(unselected_quests)} permanent campaign quest reward(s) are unselected "
            f"in this export ({', '.join(quest_labels)}{more}) — exported resistances, "
            "attributes, or Spirit may be lower than in-game."
        )

    unknown_resists = unverified_item_resistances(res.get("unparsedModifiers") or [])
    if unknown_resists:
        warning_codes.append("unverified_item_resistances")
        warnings.append(
            "PoB could not calculate an equipment resistance modifier. Verify the source "
            "with the original item text or a converted PoE2DB character page before "
            "recommending resistance upgrades."
        )
    needs_skill_confirmation = (
        not sust_stats.skill_group_confirmed
        and sust_stats.source_skill_group != sust_stats.calculated_skill_group
    )
    if needs_skill_confirmation:
        warning_codes.append("skill_group_mismatch")
        if not any("skill_group_mismatch" in w for w in warnings):
            warnings.append(
                f"The saved build selected skill group #{sust_stats.source_skill_group} "
                f"({sust_stats.source_main_skill}). PoB2 used group "
                f"#{sust_stats.calculated_skill_group} ({sust_stats.main_skill}). "
                "Confirm the intended skill before choosing upgrades."
            )

    duplicate_lineages = _detect_duplicate_lineage_supports(skills_info)
    for lineage_name, locations in duplicate_lineages:
        warning_codes.append("duplicate_lineage_support")
        warnings.append(
            f"Duplicate Lineage Support '{lineage_name}' (max 1 copy per character) socketed "
            f"in {len(locations)} groups ({', '.join(locations)}) — PoE2 forbids equipping "
            "more than one copy of the same Lineage Support gem per character."
        )
    total_dps_inf = float(res.get("totalDpsInflationPct") or 0.0)
    total_ehp_inf = float(res.get("totalEhpInflationPct") or 0.0)
    if total_dps_inf >= 25.0:
        warning_codes.append("dps_inflated")
        warnings.append(
            f"Configured DPS is inflated by +{total_dps_inf:.1f}% above "
            "sustainable Pinnacle Boss baseline."
        )
    if total_ehp_inf >= 25.0:
        warning_codes.append("ehp_inflated")
        warnings.append(
            f"Configured EHP is inflated by +{total_ehp_inf:.1f}% above "
            "sustainable Pinnacle Boss baseline."
        )
    if sust_stats.spirit_calculated and sust_stats.spirit_unreserved < 0:
        warning_codes.append("spirit_over_reserved")
        readings = [_spirit_reading(sust_stats)]
        if alt_stats and alt_stats.spirit_calculated:
            readings.append(_spirit_reading(alt_stats))
        active_res = [
            f"{sr.skill_name} ({sr.reserved})"
            for sr in spirit_reservations
            if sr.enabled and sr.active_in_weapon_set and sr.reserved > 0
        ]
        res_detail = f" Active reservations: {', '.join(active_res)}." if active_res else ""
        warnings.append(
            f"PoB2 skill group #{sust_stats.calculated_skill_group} ({sust_stats.main_skill}), "
            + ". ".join(readings)
            + f".{res_detail} Check which set and persistent buffs are toggled on in game."
        )
    if ws_raw.get("hasWeaponSwap") and alt_stats is None:
        warning_codes.append("weapon_swap_same_set")
        warnings.append(
            f"PoB2 kept skill group #{sust_stats.calculated_skill_group} on Weapon Set "
            f"{sust_stats.weapon_set}. No separate calculation for Weapon Set "
            f"{ws_raw['alternateSet']}."
        )
    if not apply_dewater and not res.get("restoredVerified", True):
        warning_codes.append("snapshot_drift")
        warnings.append("Warning: Post-audit snapshot verification drifted.")

    combo_diag = res.get("comboDiagnostics") or {}
    verglas_pct = float(combo_diag.get("verglasExtraColdPct") or 0)
    if combo_diag.get("verglasActive") and verglas_pct > 0:
        warning_codes.append("unmodeled_verglas_crystal_life")
        icl_val = int(round(float(combo_diag.get("maxIceCrystalLife") or 0)))
        icl_sk = combo_diag.get("iceCrystalSkill") or "Frost Wall"
        v_pct = int(combo_diag["verglasExtraColdPct"])
        warnings.append(
            f"Unmodeled PoB2 interaction: {icl_sk} has {icl_val:,} Ice Crystal Life, "
            f"granting +{v_pct}% of Damage as Extra Cold via Verglas on crystal shatter "
            f"(not included in PoB2 {sust_stats.main_skill} tooltip)."
        )
    if combo_diag.get("mirrorOfRefractionActive"):
        warning_codes.append("unmodeled_mirror_of_refraction")
        warnings.append(
            "Unmodeled PoB2 interaction: Mirror of Refraction (Atziri's Rule) is active — "
            "spell projectiles copy across mirrors (not multiplied in single-cast PoB2 DPS)."
        )
    higher_groups = combo_diag.get("higherDpsGroups") or []
    if higher_groups and not sust_stats.skill_group_confirmed:
        top_alt = higher_groups[0]
        warning_codes.append("higher_dps_skill_group_available")
        warnings.append(
            f"Skill group #{top_alt['groupIndex']} ({top_alt['skillName']}) deals "
            f"{float(top_alt['sustainableDps']):,.0f} sustainable Pinnacle DPS vs "
            f"group #{sust_stats.calculated_skill_group} ({sust_stats.main_skill}, "
            f"{sust_stats.effective_dps:,.0f}) — pass --skill-group {top_alt['groupIndex']} "
            f"if {top_alt['skillName']} is your primary damage skill."
        )

    support_padding_flags = _detect_conditional_support_padding(skills_info, sust_stats)
    for sp_warn in support_padding_flags:
        if sp_warn.startswith("Conditional support"):
            warning_codes.append("conditional_support_padding")
        elif sp_warn.startswith("Inflated attack/cast speed"):
            warning_codes.append("unsustainable_speed_padding")
        warnings.append(f"[PADDING] {sp_warn}")

    summary_items = res.get("items") or (
        service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False}).get(
            "items"
        )
        or []
    )
    hc_risks, pinnacle_ready, _ = _evaluate_hc_rip_risks(
        sust_stats,
        raw_pob_stats=res.get("sustainableStats") or {},
        items=summary_items,
        alternate_stats=alt_stats,
        unknown_resists=unknown_resists,
    )
    for risk in hc_risks:
        if risk.risk_id.startswith("uncapped_"):
            warnings.append(risk.title)
        if risk.severity in ("critical", "high") and risk.risk_id in (
            "bleed_poison_es_bypass",
            "chaos_2x_es_vulnerability",
            "low_pinnacle_phys_max_hit",
            "unmet_attribute_requirements",
            "unpayable_mana_cost",
        ):
            warnings.append(f"[{risk.severity.upper()}] {risk.title}")

    # Attribute headroom margins (catches razor-thin gear-swap bricks)
    attr_margins: dict[str, int] = {}
    for attr_label, have_v, req_v in (
        ("str", sust_stats.str_total, sust_stats.req_str),
        ("dex", sust_stats.dex_total, sust_stats.req_dex),
        ("int", sust_stats.int_total, sust_stats.req_int),
    ):
        if req_v > 0:
            attr_margins[attr_label] = int(have_v - req_v)

    # Weapon Swap Safety Audit (Reddit/Bilibili #1 hidden death trap)
    weapon_swap_audit: WeaponSwapAudit | None = None
    if alt_stats:
        swap_warns: list[str] = []
        if not alt_stats.attributes_met:
            swap_warns.append(
                f"Weapon Set {ws_raw.get('alternateSet', 2)} FAILS attribute requirements "
                f"(Str {alt_stats.str_total}/{alt_stats.req_str}, "
                f"Dex {alt_stats.dex_total}/{alt_stats.req_dex}, "
                f"Int {alt_stats.int_total}/{alt_stats.req_int}) — "
                "swapping silently disables gear/gems!"
            )
        if alt_stats.spirit_calculated and alt_stats.spirit_unreserved < 0:
            swap_warns.append(
                f"PoB2 skill group #{alt_stats.calculated_skill_group} "
                f"({alt_stats.main_skill}), {_spirit_reading(alt_stats)}. "
                "Check which reservations are enabled on this set."
            )
        newly_uncapped = []
        alternate_resistances = _elemental_resistances(alt_stats)
        for rn, (base_r, base_missing) in _elemental_resistances(sust_stats).items():
            alt_r, alt_missing = alternate_resistances[rn]
            if (
                rn not in unknown_resists
                and base_missing == 0
                and alt_missing > 0
                and alt_r < base_r
            ):
                newly_uncapped.append(rn.lower())
                swap_warns.append(
                    f"Swapping to Weapon Set {ws_raw.get('alternateSet', 2)} "
                    f"uncaps {rn} Resistance ({base_r:g}% -> {alt_r:g}%)."
                )
        ehp_drop = (
            ((sust_stats.total_ehp - alt_stats.total_ehp) / sust_stats.total_ehp * 100.0)
            if sust_stats.total_ehp > 0
            else 0.0
        )
        if ehp_drop >= 20.0:
            swap_warns.append(
                f"Swapping to Weapon Set {ws_raw.get('alternateSet', 2)} cuts TotalEHP by "
                f"-{ehp_drop:.1f}% ({sust_stats.total_ehp:,.0f} -> {alt_stats.total_ehp:,.0f})."
            )
        weapon_swap_audit = WeaponSwapAudit(
            has_weapon_swap=True,
            active_set=int(ws_raw.get("activeSet") or 1),
            alternate_set=int(ws_raw.get("alternateSet") or 2),
            alternate_skill_group=alt_stats.calculated_skill_group,
            alternate_main_skill=alt_stats.main_skill,
            weapon_set1_passives=int(ws_raw.get("weaponSet1Passives") or 0),
            weapon_set2_passives=int(ws_raw.get("weaponSet2Passives") or 0),
            alternate_full_dps=round(alt_stats.effective_dps, 2),
            alternate_total_ehp=round(alt_stats.total_ehp, 2),
            ehp_drop_pct=round(ehp_drop, 2),
            alternate_spirit_calculated=alt_stats.spirit_calculated,
            alternate_spirit_total=alt_stats.spirit_total,
            alternate_spirit_reserved=alt_stats.spirit_reserved,
            alternate_spirit_unreserved=alt_stats.spirit_unreserved,
            alternate_attributes_met=alt_stats.attributes_met,
            alternate_resists={
                "fire": round(alt_stats.fire_resist, 1),
                "cold": round(alt_stats.cold_resist, 1),
                "lightning": round(alt_stats.lightning_resist, 1),
                "chaos": round(alt_stats.chaos_resist, 1),
            },
            newly_uncapped_resists=newly_uncapped,
            swap_warnings=swap_warns,
        )
        for sw in swap_warns:
            warnings.append(f"[WEAPON SWAP] {sw}")

    bottlenecks: list[str] = []
    bottleneck_codes: list[str] = []
    if duplicate_lineages:
        first_lin, first_locs = duplicate_lineages[0]
        bottleneck_codes.append("duplicate_lineage_support")
        bottlenecks.append(
            f"Illegal duplicate Lineage Support '{first_lin}' across {', '.join(first_locs)} "
            "(max 1 copy per character in PoE2)."
        )
    if weapon_swap_audit and weapon_swap_audit.swap_warnings:
        bottleneck_codes.append("weapon_swap_trap")
        bottlenecks.append(f"Weapon Swap Trap: {weapon_swap_audit.swap_warnings[0]}")
    tight_attrs = [f"{k.upper()} +{v}" for k, v in attr_margins.items() if 0 <= v <= 10]
    if tight_attrs:
        bottleneck_codes.append("thin_attribute_margin")
        bottlenecks.append(
            f"Razor-thin attribute margin ({', '.join(tight_attrs)}) — "
            "swapping jewelry/weapons may silently disable gems or armour."
        )
    uncapped_ele = [
        f"{rn} {val:g}% / {val + missing:g}%"
        for rn, (val, missing) in _elemental_resistances(sust_stats).items()
        if missing > 0 and rn not in unknown_resists
    ]
    if uncapped_ele:
        bottleneck_codes.append("uncapped_elemental_resistances")
        bottlenecks.append(
            f"Cap Elemental Resistances first ({', '.join(uncapped_ele)}) "
            "via equipment or runes."
        )
    if (
        not sust_stats.chaos_immune
        and "Chaos" not in unknown_resists
        and sust_stats.level >= 75
        and sust_stats.chaos_resist < 50.0
    ):
        bottleneck_codes.append("low_chaos_resist")
        bottlenecks.append(
            f"Low Chaos Resistance ({sust_stats.chaos_resist:.0f}%) — Chaos deals 2x to ES; "
            "prioritize Chaos Res on Amethyst Ring / Belt / Soul Cores."
        )
    if not sust_stats.mana_sustainable and sust_stats.mana_per_second_cost > 0:
        bottleneck_codes.append("unsustainable_mana")
        bottlenecks.append(
            f"Unsustainable Mana ({sust_stats.mana_regen:.0f}/s vs "
            f"{sust_stats.mana_per_second_cost:.0f}/s cost) — check `poe2 pob calc-breakdown "
            "ManaCost` or Mana Remnants / Efficiency support."
        )
    if sust_stats.level >= 75 and sust_stats.phys_max_hit < 6000.0:
        bottleneck_codes.append("low_phys_max_hit")
        bottlenecks.append(
            f"Low Pinnacle Physical Max Hit ({sust_stats.phys_max_hit:,.0f} < 6,000) — "
            "run `poe2 pob hc-audit` for highest-EHP defensive passives/gear."
        )
    if sust_stats.level >= 70 and 0.0 < sust_stats.movement_speed_mod < 1.2:
        bottleneck_codes.append("slow_mobility")
        bottlenecks.append(
            f"Slow map mobility ({(sust_stats.movement_speed_mod - 1.0) * 100:+.0f}% MS) — "
            "upgrade Boots MS (30–35%) or add a travel skill (Blink/Shattering Palm/Pounce)."
        )
    if sust_stats.level >= 78 and sust_stats.item_rarity_pct > 165.0:
        bottleneck_codes.append("over_invested_iir")
        bottlenecks.append(
            f"Over-invested Player IIR ({sust_stats.item_rarity_pct:.0f}% > 150% soft cap) — "
            "PoE2 Item Rarity hits steep diminishing returns past ~125–150%; "
            "reclaim suffixes for DPS/EHP/MS."
        )
    elif sust_stats.level >= 78 and 0.0 <= sust_stats.item_rarity_pct < 35.0:
        warning_codes.append("low_player_iir")
        warnings.append(
            f"Low Player Item Rarity ({sust_stats.item_rarity_pct:.0f}% IIR) — "
            "for endgame mapping (Breach/Wildwood/Expedition), targeting ~100–125% IIR "
            "on rings/helm gives the steepest drop-tier gain."
        )
    elif sust_stats.item_rarity_pct < 0.0:
        warning_codes.append("negative_player_iir")
        warnings.append(
            f"Negative Player Item Rarity ({sust_stats.item_rarity_pct:+.0f}% IIR) — "
            "configured for white/Exceptional ilvl 82 crafting-base farming "
            "rather than raw currency/unique drops."
        )
    if total_dps_inf >= 30.0:
        top_culprit = stripped[0].flag if stripped else "config"
        bottleneck_codes.append("high_pob_inflation")
        bottlenecks.append(
            f"High PoB inflation (+{total_dps_inf:.0f}%, top culprit: {top_culprit}) — "
            "evaluate upgrades against sustainable Pinnacle DPS rather than padded tooltip."
        )
    if support_padding_flags:
        bottleneck_codes.append("support_padding")
        bottlenecks.append(support_padding_flags[0])

    buff_prov_raw = res.get("buffProvenance") or {}
    buff_provenance: dict[str, list[str]] = {
        str(k): [str(v) for v in vals]
        for k, vals in buff_prov_raw.items()
        if isinstance(vals, list) and vals
    }
    flag_to_prov = {
        "multiplierRage": "Rage",
        "usePowerCharges": "PowerCharges",
        "useFrenzyCharges": "FrenzyCharges",
        "conditionEnemyCriticalWeakness": "CriticalWeakness",
        "conditionEnemyLightningExposure": "Exposure",
        "conditionEnemyColdExposure": "Exposure",
        "conditionEnemyFireExposure": "Exposure",
    }
    for sf in stripped:
        pkey = flag_to_prov.get(sf.flag.removeprefix("config:"))
        if pkey and pkey in buff_provenance:
            sf.backed_by = list(buff_provenance[pkey])

    telem_raw = res.get("activeSkillTelemetry")
    active_skill_telemetry = None
    if isinstance(telem_raw, Mapping) and telem_raw.get("skillName"):
        active_skill_telemetry = ActiveSkillTelemetry(
            skill_name=str(telem_raw.get("skillName") or ""),
            totem_limit=int(telem_raw.get("totemLimit") or 0),
            triggered_by=(
                str(telem_raw["triggeredBy"]) if telem_raw.get("triggeredBy") else None
            ),
            trigger_rate_cap=round(float(telem_raw.get("triggerRateCap") or 0.0), 3),
            skill_trigger_rate=round(float(telem_raw.get("skillTriggerRate") or 0.0), 3),
            parts=[
                SkillPartTelemetry(
                    part_index=int(p.get("partIndex") or idx),
                    label=str(p.get("label") or f"Part {idx}"),
                    combined_dps=round(float(p.get("combinedDps") or 0.0), 2),
                    average_damage=round(float(p.get("averageDamage") or 0.0), 2),
                    speed=round(float(p.get("speed") or 0.0), 3),
                    hit_chance=round(float(p.get("hitChance") or 100.0), 1),
                )
                for idx, p in enumerate(telem_raw.get("parts") or [], start=1)
                if isinstance(p, Mapping)
            ],
        )
        if active_skill_telemetry.totem_limit > 1 and sust_stats.full_dps <= 0:
            warning_codes.append("totem_per_totem_dps")
            warnings.append(
                f"Per-totem PoB2 DPS: active totem limit is "
                f"{active_skill_telemetry.totem_limit} while FullDPS is not enabled — "
                f"multiply single-totem DPS (~{sust_stats.effective_dps:,.0f}) by active "
                "totems placed on boss."
            )
        active_parts = [p for p in active_skill_telemetry.parts if p.combined_dps > 0]
        if len(active_parts) >= 2:
            part_summary = ", ".join(
                f"{p.label}: {p.combined_dps:,.0f}" for p in active_parts[:4]
            )
            warning_codes.append("multi_part_skill_dps")
            warnings.append(
                f"Multi-part skill ({active_skill_telemetry.skill_name}: {part_summary}) — "
                "sheet DPS reflects one part only; overlapping hits or combo stages may "
                "scale real boss/clear damage higher."
            )

    if bool(res.get("hasHeadhunter")):
        warning_codes.append("unmodeled_headhunter_buffs")
        warnings.append(
            "Headhunter equipped — PoB2 cannot simulate dynamic rare-monster stolen "
            "modifiers; mapping DPS/speed/EHP will far exceed static boss sheet stats."
        )

    unmodeled_mechanics = _detect_unmodeled_poe2_mechanics(
        sust_stats,
        skills_info,
        has_headhunter=bool(res.get("hasHeadhunter")),
    )
    for um in unmodeled_mechanics:
        if um.code not in warning_codes:
            warning_codes.append(um.code)
            warnings.append(f"Unmodeled PoB2 mechanic ({um.skill_or_item}): {um.reason}")

    return DewateredAudit(
        slot_name=slot,
        configured_boss=res.get("configuredBoss"),
        audited_boss=res.get("auditedBoss"),
        raw_stats=raw_stats,
        sustainable_pinnacle_stats=sust_stats,
        dps_inflation_pct=round(total_dps_inf, 2),
        ehp_inflation_pct=round(total_ehp_inf, 2),
        stripped_flags=stripped,
        unparsed_modifiers=res.get("unparsedModifiers") or [],
        skill_weapon_sets=skill_weapon_sets,
        spirit_reservations=spirit_reservations,
        unselected_quest_rewards=unselected_quests,
        active_skill_telemetry=active_skill_telemetry,
        buff_provenance=buff_provenance,
        unmodeled_mechanics=unmodeled_mechanics,
        warnings=warnings,
        warning_codes=list(dict.fromkeys(warning_codes)),
        bottlenecks=[] if needs_skill_confirmation else bottlenecks[:6],
        bottleneck_codes=[] if needs_skill_confirmation else bottleneck_codes[:6],
        hc_rip_risks=hc_risks,
        attribute_margins=attr_margins,
        weapon_swap_audit=weapon_swap_audit,
        pinnacle_ready=pinnacle_ready,
    )
