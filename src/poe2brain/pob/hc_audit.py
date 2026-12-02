# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence, Set
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.models.builds import (
    BuildStats,
    DefensivePassiveRespecOption,
    HcRipAuditReport,
    HcRipRisk,
)
from poe2brain.pob.stats import _elemental_resistances, _spirit_reading
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


def _evaluate_hc_rip_risks(
    sust_stats: BuildStats,
    *,
    raw_pob_stats: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    alternate_stats: BuildStats | None = None,
    unknown_resists: Set[str] = frozenset(),
) -> tuple[list[HcRipRisk], bool, list[str]]:
    """Evaluate PoE2 Patch 0.5.5 Pinnacle Boss & Hardcore one-shot / sustain hazards."""
    raw = raw_pob_stats or {}
    risks: list[HcRipRisk] = []

    has_ci = (
        ("Chaos Inoculation" in sust_stats.keystones)
        or bool(raw.get("ChaosInoculation"))
        or (sust_stats.life == 1.0 and sust_stats.chaos_resist >= 100.0)
    )

    charms: list[str] = []
    has_bleed_charm = False
    has_poison_charm = False
    for it in items or ():
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "")
        if slot_nm.startswith("Charm"):
            c_name = str(it.get("name") or "").strip()
            c_base = str(it.get("baseName") or "").strip()
            if c_name and c_base and c_base.lower() not in c_name.lower():
                nm = f"{c_name} ({c_base})"
            else:
                nm = c_name or c_base
            if nm:
                charms.append(nm)
            low_nm = nm.lower()
            if "staunching" in low_nm or "bleed" in low_nm:
                has_bleed_charm = True
            if "antidote" in low_nm or "poison" in low_nm or "amethyst" in low_nm:
                has_poison_charm = True

    for res_name, (value, missing) in _elemental_resistances(sust_stats).items():
        if missing > 0 and res_name not in unknown_resists:
            cap = value + missing
            risks.append(
                HcRipRisk(
                    risk_id=f"uncapped_{res_name.lower()}_resist",
                    severity="critical" if value < 0 else "high",
                    title=f"Uncapped {res_name} Resistance ({value:g}% / {cap:g}%)",
                    summary=f"The active setup is {missing:g} points below its {res_name} cap.",
                    metric_value=value,
                    threshold_value=cap,
                    mitigation=f"Raise {res_name} Resistance on equipment or runes.",
                )
            )

    if (
        not has_ci
        and sust_stats.energy_shield >= 400.0
        and (
            sust_stats.energy_shield > sust_stats.life_unreserved
            or sust_stats.life_unreserved < 2000.0
        )
    ):
        sev: Literal["critical", "high"] = (
            "critical"
            if (
                sust_stats.life_unreserved < 1600.0
                or sust_stats.energy_shield >= 2.0 * max(sust_stats.life_unreserved, 1.0)
            )
            else "high"
        )
        charm_status = []
        if not has_bleed_charm:
            charm_status.append("no Staunching Charm")
        if not has_poison_charm:
            charm_status.append("no Antidote Charm")
        charm_note = f" ({', '.join(charm_status)})" if charm_status else " (Belt Charms present)"
        risks.append(
            HcRipRisk(
                risk_id="bleed_poison_es_bypass",
                severity=sev,
                title=(
                    f"Bleed & Poison Bypass {sust_stats.energy_shield:,.0f} ES -> "
                    f"{sust_stats.life_unreserved:,.0f} Life"
                ),
                summary=(
                    f"In PoE2 0.5.5, BOTH Bleeding AND Poison completely bypass Energy Shield "
                    f"({sust_stats.energy_shield:,.0f} ES) and drain your "
                    f"{sust_stats.life_unreserved:,.0f} unreserved Life pool directly without "
                    f"Chaos Inoculation{charm_note}."
                ),
                metric_value=round(sust_stats.life_unreserved, 1),
                threshold_value=2000.0,
                mitigation=(
                    "Allocate Chaos Inoculation (immune to BOTH Chaos Damage AND Bleeding) or "
                    "stack >= 2,200 unreserved Life, 75% Chaos Res, and Staunching/Antidote Charms."
                ),
            )
        )

    if not has_ci and "Chaos" not in unknown_resists:
        if sust_stats.energy_shield > 0 and (
            sust_stats.chaos_resist < 75.0 or sust_stats.chaos_max_hit < 12000.0
        ):
            c_sev: Literal["critical", "high"] = (
                "critical"
                if (sust_stats.chaos_max_hit < 7500.0 or sust_stats.chaos_resist < 30.0)
                else "high"
            )
            risks.append(
                HcRipRisk(
                    risk_id="chaos_2x_es_vulnerability",
                    severity=c_sev,
                    title=(
                        f"Chaos Hits Deal 2x ES Damage (Chaos Max Hit "
                        f"{sust_stats.chaos_max_hit:,.0f} @ {sust_stats.chaos_resist:.0f}% Res)"
                    ),
                    summary=(
                        "In PoE2 0.5.5, Chaos damage removes 2x Energy Shield (200% to ES). "
                        f"At {sust_stats.chaos_resist:.0f}% Chaos Res, Chaos Max Hit is "
                        f"{sust_stats.chaos_max_hit:,.0f} (effective raw pool vs Chaos = "
                        f"{sust_stats.life_unreserved + sust_stats.energy_shield * 0.5:,.0f})."
                    ),
                    metric_value=round(sust_stats.chaos_max_hit, 1),
                    threshold_value=12000.0,
                    mitigation=(
                        "Cap Chaos Resistance to 75% (Amethyst Ring / Soul Core of Tacati / "
                        "suffixes) or pivot to Chaos Inoculation."
                    ),
                )
            )
        elif sust_stats.level >= 75 and (
            sust_stats.chaos_resist < 50.0 or sust_stats.chaos_max_hit < 8000.0
        ):
            risks.append(
                HcRipRisk(
                    risk_id="low_chaos_mitigation",
                    severity="high" if sust_stats.chaos_resist < 20.0 else "medium",
                    title=(
                        f"Low Chaos Mitigation (Chaos Max Hit {sust_stats.chaos_max_hit:,.0f}, "
                        f"{sust_stats.chaos_resist:.0f}% Chaos Res)"
                    ),
                    summary=(
                        f"Chaos Resistance is {sust_stats.chaos_resist:.0f}% with a "
                        f"{sust_stats.chaos_max_hit:,.0f} Chaos Max Hit vs Xesht/Breach/Ritual."
                    ),
                    metric_value=round(sust_stats.chaos_max_hit, 1),
                    threshold_value=10000.0,
                    mitigation="Raise Chaos Resistance toward 75% via Amethyst Rings and Runes.",
                )
            )

    if sust_stats.level >= 75 and sust_stats.phys_max_hit < 12000.0:
        p_sev: Literal["critical", "high"] = (
            "critical" if sust_stats.phys_max_hit < 8000.0 else "high"
        )
        risks.append(
            HcRipRisk(
                risk_id="low_pinnacle_phys_max_hit",
                severity=p_sev,
                title=(
                    f"Pinnacle Physical Slam One-Shot Risk "
                    f"(Phys Max Hit {sust_stats.phys_max_hit:,.0f})"
                ),
                summary=(
                    f"Sustainable Physical Max Hit Taken is {sust_stats.phys_max_hit:,.0f} "
                    f"(< 12,000 HC Arbiter/Xesht slam benchmark; Armour={sust_stats.armour:,.0f}, "
                    f"Deflect={sust_stats.deflect_chance:.0f}%, "
                    f"Block={sust_stats.effective_block_chance:.0f}%)."
                ),
                metric_value=round(sust_stats.phys_max_hit, 1),
                threshold_value=12000.0,
                mitigation=(
                    "Increase raw ES/Life pool, Physical Taken as Elemental (Cloak of Flame / "
                    "Helmet mods), or Deflection (40% hit mitigation)."
                ),
            )
        )

    other_spirit = (
        alternate_stats.spirit_unreserved
        if alternate_stats and alternate_stats.spirit_calculated
        else None
    )
    if (
        sust_stats.spirit_calculated
        and sust_stats.spirit_unreserved < 0
        and (other_spirit is None or other_spirit < 0)
    ):
        risks.append(
            HcRipRisk(
                risk_id="negative_spirit_reservation",
                severity="critical" if other_spirit is not None else "medium",
                title=f"Over-reserved Spirit on Weapon Set {sust_stats.weapon_set}",
                summary=(
                    f"PoB2 skill group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), {_spirit_reading(sust_stats)}."
                ),
                metric_value=float(sust_stats.spirit_unreserved),
                threshold_value=0.0,
                mitigation=(
                    "Check the active weapon set and its enabled reservations against the game."
                ),
            )
        )

    if not sust_stats.attributes_met:
        deficits = []
        if sust_stats.str_total < sust_stats.req_str:
            deficits.append(f"Str {sust_stats.str_total}/{sust_stats.req_str}")
        if sust_stats.dex_total < sust_stats.req_dex:
            deficits.append(f"Dex {sust_stats.dex_total}/{sust_stats.req_dex}")
        if sust_stats.int_total < sust_stats.req_int:
            deficits.append(f"Int {sust_stats.int_total}/{sust_stats.req_int}")
        risks.append(
            HcRipRisk(
                risk_id="unmet_attribute_requirements",
                severity="critical",
                title=f"Unmet Attribute Requirements ({', '.join(deficits)})",
                summary=(
                    f"Character attributes ({', '.join(deficits)}) do not meet equipped gear or "
                    "gem requirements (watch Giant's Blood 3x martial weapon requirement!)."
                ),
                mitigation=(
                    "Switch travel attribute passives (+5 Str/Dex/Int) or add attributes on gear."
                ),
            )
        )

    if not sust_stats.mana_payable and sust_stats.mana_cost > 0:
        risks.append(
            HcRipRisk(
                risk_id="unpayable_mana_cost",
                severity="critical",
                title=(
                    f"Main Skill Mana Cost ({sust_stats.mana_cost:.0f}) Exceeds Unreserved Pool "
                    f"({sust_stats.mana_unreserved:.0f})"
                ),
                summary="Main skill upfront Mana cost exceeds available unreserved Mana.",
                metric_value=round(sust_stats.mana_unreserved, 1),
                threshold_value=round(sust_stats.mana_cost, 1),
                mitigation=(
                    "Increase Maximum Mana, reduce gem level, or socket Inspiration / Cost mods."
                ),
            )
        )
    elif not sust_stats.mana_sustainable and sust_stats.mana_per_second_cost > max(
        sust_stats.mana_regen * 1.35, 25.0
    ):
        risks.append(
            HcRipRisk(
                risk_id="mana_sustain_deficit",
                severity="medium",
                title=(
                    f"Net Mana Deficit ({sust_stats.mana_net_sustain:+.1f} Mana/s: "
                    f"{sust_stats.mana_regen:.1f} regen vs "
                    f"{sust_stats.mana_per_second_cost:.1f}/s)"
                ),
                summary=(
                    "Continuous Pinnacle boss casting outpaces passive Mana regeneration, "
                    "requiring Mana Flask charges, Mana Remnants, or Mana Leech."
                ),
                metric_value=round(sust_stats.mana_regen, 1),
                threshold_value=round(sust_stats.mana_per_second_cost, 1),
                mitigation=(
                    "Add Mana Regeneration Rate, Mana on Hit/Kill, Inspiration, or Mana Flasks."
                ),
            )
        )

    overcap_block = float(raw.get("BlockChanceOverCap") or 0.0)
    if overcap_block >= 5.0 and sust_stats.block_chance_max <= 50.0:
        risks.append(
            HcRipRisk(
                risk_id="passive_block_overcap",
                severity="info",
                title=f"Passive Block Overcapped Above 50% Base Cap (+{overcap_block:.0f}% wasted)",
                summary=(
                    f"PoE2 0.5.5 base maximum Passive Block is 50% (not PoE1's 75%); "
                    f"+{overcap_block:.0f}% Block investment is currently capped out."
                ),
                metric_value=round(sust_stats.block_chance + overcap_block, 1),
                threshold_value=sust_stats.block_chance_max,
                mitigation=(
                    "Refund excess Block passives for Life/ES or add +% to maximum Block chance."
                ),
            )
        )

    pinnacle_ready = not unknown_resists and not any(
        r.severity in ("critical", "high") for r in risks
    )
    return risks, pinnacle_ready, charms


def audit_hc_rip_risks(
    service: BuildService,
    slot: str = "main",
    *,
    apply_dewater: bool = False,
    top_defensive_nodes: int = 5,
) -> HcRipAuditReport:
    """Run a Hardcore Pinnacle Boss (Arbiter/Xesht) survivability, ES-bypass, Chaos 2x ES,
    Max-Hit, and Gold-respec defensive audit on `slot`.
    """
    dewatered = service.audit_build(slot=slot, apply_dewater=apply_dewater)
    sust = dewatered.sustainable_pinnacle_stats
    insp = service.inspect_build(slot=slot)
    _, _, charms = _evaluate_hc_rip_risks(
        sust,
        raw_pob_stats=insp.get("raw_pob_stats") or {},
        items=insp.get("items") or [],
    )

    has_ci = ("Chaos Inoculation" in sust.keystones) or (
        sust.life == 1.0 and sust.chaos_resist >= 100.0
    )
    respec_unit = estimate_poe2_gold_respec(sust.level).gold_per_passive_point

    if top_defensive_nodes <= 0:
        def_passives_raw: list[Any] = []
    elif apply_dewater:
        def_passives_raw = service.rank_passive_upgrades(
            slot=slot,
            mode="perPoint",
            stat="TotalEHP",
            max_path_dist=6,
            top_n=top_defensive_nodes,
        )
    else:
        with service._scratch_slot(
            slot, prefix="hc_dewater", dewater=True, restore_slot=slot
        ) as def_slot:
            def_passives_raw = service.rank_passive_upgrades(
                slot=def_slot,
                mode="perPoint",
                stat="TotalEHP",
                max_path_dist=6,
                top_n=top_defensive_nodes,
            )
    def_options: list[DefensivePassiveRespecOption] = []
    for p in def_passives_raw:
        dist = p.path_dist or 1
        def_options.append(
            DefensivePassiveRespecOption(
                node_id=p.node_id,
                name=p.name,
                path_dist=dist,
                stats=p.stats,
                ehp_delta=round(p.full_path_delta, 2),
                ehp_pct=round(p.full_path_pct, 2),
                per_point_ehp_delta=round(p.per_point_delta, 2),
                per_point_ehp_pct=round(p.per_point_pct, 2),
                respec_gold_cost=dist * respec_unit,
            )
        )

    chaos_es_pool = (
        sust.energy_shield
        if has_ci
        else round(sust.life_unreserved + sust.energy_shield * 0.5, 1)
    )
    bleed_poison_pool = None if has_ci else round(sust.life_unreserved, 1)

    return HcRipAuditReport(
        slot_name=slot,
        dewatered_audit=dewatered,
        max_hits={
            "physical": round(sust.phys_max_hit, 1),
            "fire": round(sust.fire_max_hit, 1),
            "cold": round(sust.cold_max_hit, 1),
            "lightning": round(sust.lightning_max_hit, 1),
            "chaos": round(sust.chaos_max_hit, 1),
        },
        chaos_es_effective_pool=chaos_es_pool,
        bleed_poison_life_pool=bleed_poison_pool,
        has_chaos_inoculation=has_ci,
        equipped_charms=charms,
        rip_risks=dewatered.hc_rip_risks,
        top_defensive_passives=def_options,
        respec_gold_per_point=respec_unit,
        pinnacle_ready=dewatered.pinnacle_ready,
    )
