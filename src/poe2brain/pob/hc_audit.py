# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence, Set
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.i18n.resolver import _normalize_locale, is_zh_language
from poe2brain.models.builds import (
    BuildStats,
    DefensivePassiveRespecOption,
    HcRipAuditReport,
    HcRipRisk,
    VaalLimbAudit,
)
from poe2brain.pob.stats import _elemental_resistances, _spirit_reading
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

_ZH_ELEM_NAMES: dict[str, str] = {
    "Fire": "火焰",
    "Cold": "冰霜",
    "Lightning": "闪电",
    "Chaos": "混沌",
}


def _to_zh_locale(text: str, lang: str | None) -> str:
    if not text or not lang:
        return text
    if _normalize_locale(lang) == "zh-TW":
        return text.translate(get_locale_catalog().s2t_char_table)
    return text


def _find_brass_dome(items: Sequence[Mapping[str, Any]] | None) -> Mapping[str, Any] | None:
    for it in items or ():
        if not isinstance(it, Mapping):
            continue
        name = it.get("name") or ""
        title = it.get("title") or ""
        base = it.get("baseName") or ""
        combined = f"{name} {title} {base}".lower()
        if "the brass dome" in combined or "黄铜穹顶" in combined or "黃銅穹頂" in combined:
            return it
    return None


def _evaluate_hc_rip_risks(
    sust_stats: BuildStats,
    *,
    raw_pob_stats: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    alternate_stats: BuildStats | None = None,
    unknown_resists: Set[str] = frozenset(),
    overcap_target: int = 15,
    inactive_bonded_items: Sequence[str] = (),
    vaal_limb_audit: VaalLimbAudit | None = None,
    lang: str | None = None,
) -> tuple[list[HcRipRisk], bool, list[str]]:
    """Evaluate PoE2 Patch 0.5.5 Pinnacle Boss & Hardcore one-shot / sustain hazards."""
    raw = raw_pob_stats or {}
    risks: list[HcRipRisk] = []
    zh = is_zh_language(lang)

    def _loc(en_text: str, zh_text: str) -> str:
        return _to_zh_locale(zh_text, lang) if zh else en_text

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
            zh_elem = _ZH_ELEM_NAMES.get(res_name, res_name)
            risks.append(
                HcRipRisk(
                    risk_id=f"uncapped_{res_name.lower()}_resist",
                    severity="critical" if value < 0 else "high",
                    title=_loc(
                        f"Uncapped {res_name} Resistance ({value:g}% / {cap:g}%)",
                        f"{zh_elem}抗性未满上限（{value:g}% / {cap:g}%）",
                    ),
                    summary=_loc(
                        f"The active setup is {missing:g} points below its {res_name} cap.",
                        f"当前配置距离{zh_elem}抗性上限还差 {missing:g}%。",
                    ),
                    metric_value=value,
                    threshold_value=cap,
                    mitigation=_loc(
                        f"Raise {res_name} Resistance on equipment or runes.",
                        f"通过装备词缀或符文补足{zh_elem}抗性。",
                    ),
                )
            )

    if overcap_target > 0:
        thin_overcaps: list[tuple[str, float]] = []
        for res_name, (_value, missing) in _elemental_resistances(sust_stats).items():
            ov_key = f"{res_name}ResistOverCap"
            if missing > 0 or res_name in unknown_resists or ov_key not in raw:
                continue
            ov_val = max(0.0, float(raw.get(ov_key) or 0.0))
            if ov_val < float(overcap_target):
                thin_overcaps.append((res_name, ov_val))
        if thin_overcaps:
            thin_overcaps.sort(key=lambda pair: pair[1])
            min_ov = thin_overcaps[0][1]
            en_list = ", ".join(f"{nm} +{val:g}%" for nm, val in thin_overcaps)
            zh_list = "、".join(
                f"{_ZH_ELEM_NAMES.get(nm, nm)} +{val:g}%" for nm, val in thin_overcaps
            )
            risks.append(
                HcRipRisk(
                    risk_id="thin_resist_overcap",
                    severity="medium",
                    title=_loc(
                        f"Thin Elemental Resist Overcap (< +{overcap_target}%: {en_list})",
                        f"元素抗性溢出余量不足（低于 +{overcap_target}%：{zh_list}）",
                    ),
                    summary=_loc(
                        f"Capped elemental resistance overcap ({en_list}) is below the "
                        f"+{overcap_target}% target; Elemental Exposure (-20%) or curse "
                        "penetration will uncap these resistances in combat.",
                        f"当前元素抗性溢出余量（{zh_list}）低于 +{overcap_target}% 安全缓冲，"
                        "遭遇元素曝露（-20%）或诅咒减抗时会在实战中掉出满抗。",
                    ),
                    metric_value=round(min_ov, 1),
                    threshold_value=float(overcap_target),
                    mitigation=_loc(
                        f"Add resistance suffixes, runes, or catalysts to reach at least "
                        f"+{overcap_target}% overcap on all elemental resistances.",
                        "通过装备后缀、符文或催化剂将三元素抗性溢出"
                        f"补足至至少 +{overcap_target}%。",
                    ),
                )
            )

    brass_dome = _find_brass_dome(items)
    if brass_dome is not None:
        caps = [val + miss for (val, miss) in _elemental_resistances(sust_stats).values()]
        obs_cap = min(caps) if caps else 75.0
        penalty = max(0.0, 75.0 - obs_cap)
        penalty_en = (
            f" (-{penalty:g}% max elemental res -> {obs_cap:g}% cap)"
            if penalty > 0.0
            else f" (current cap {obs_cap:g}%)"
        )
        penalty_zh = (
            f"（最大元素抗性 -{penalty:g}%，当前上限 {obs_cap:g}%）"
            if penalty > 0.0
            else f"（当前上限 {obs_cap:g}%）"
        )
        risks.append(
            HcRipRisk(
                risk_id="brass_dome_max_res_cap",
                severity="info",
                title=_loc(
                    f"The Brass Dome Max-Res Cap Rule{penalty_en}",
                    f"黄铜穹顶最大抗性上限说明{penalty_zh}",
                ),
                summary=_loc(
                    f"The Brass Dome rolls -5% to -1% to all Maximum Elemental Resistances "
                    f"(lowering this build's elemental cap to {obs_cap:g}%) in exchange for "
                    "'Take no Extra Damage from Critical Hits' — resistances at "
                    f"{obs_cap:g}% are capped, not missing resistance.",
                    f"传奇胸甲「黄铜穹顶」自带 -5% 至 -1% 全最大元素抗性（当前元素抗性上限为 "
                    f"{obs_cap:g}%），用于换取「不承受暴击的额外伤害」——抗性停在 {obs_cap:g}% "
                    "属于上限封顶，而非未堆满基础抗性。",
                ),
                metric_value=round(obs_cap, 1),
                threshold_value=75.0,
                mitigation=_loc(
                    "Upgrade to a -1% roll Brass Dome or add +% Maximum Elemental Resistance "
                    "on tree/jewels if you want 75%+ max res.",
                    "若需恢复 75%+ 上限，可换用 -1% 数值的黄铜穹顶或在天赋/珠宝补充最大元素抗性。",
                ),
            )
        )

    if sust_stats.life_regen < -0.5:
        degen = abs(sust_stats.life_regen)
        pct_per_sec = degen / max(sust_stats.life_unreserved, 1.0) * 100.0
        regen_sev: Literal["high", "medium"] = (
            "high" if (degen >= 30.0 or pct_per_sec >= 2.0) else "medium"
        )
        risks.append(
            HcRipRisk(
                risk_id="negative_life_regen",
                severity=regen_sev,
                title=_loc(
                    f"Net Life Degeneration ({sust_stats.life_regen:+.2f} Life/s, "
                    f"-{pct_per_sec:.1f}%/s)",
                    f"净生命流失（{sust_stats.life_regen:+.2f} 生命/秒，-{pct_per_sec:.1f}%/秒）",
                ),
                summary=_loc(
                    f"Net Life Regeneration is negative ({sust_stats.life_regen:+.2f}/s out of "
                    f"{sust_stats.life_unreserved:,.0f} unreserved Life), draining health "
                    "continuously between hits or during boss invulnerability phases.",
                    f"当前净生命回复为负值（{sust_stats.life_regen:+.2f}/秒，未保留生命 "
                    f"{sust_stats.life_unreserved:,.0f}），在脱战或首领无敌阶段会持续扣血。",
                ),
                metric_value=round(sust_stats.life_regen, 2),
                threshold_value=0.0,
                mitigation=_loc(
                    "Offset the degen source with flat/% Life Regeneration, Life Leech, "
                    "or a constant/high-uptime Life Flask.",
                    "通过固定/百分比生命回复、生命偷取或高覆盖率生命药剂抵消持续扣血。",
                ),
            )
        )

    if inactive_bonded_items:
        asc_lbl = sust_stats.ascendancy_name or sust_stats.class_name or "non-Shaman"
        items_en = ", ".join(inactive_bonded_items[:6])
        extra_cnt = len(inactive_bonded_items) - 6
        more_en = f" (+{extra_cnt} more)" if extra_cnt > 0 else ""
        more_zh = f" 等共 {len(inactive_bonded_items)} 件" if extra_cnt > 0 else ""
        risks.append(
            HcRipRisk(
                risk_id="inactive_bonded_augments",
                severity="info",
                title=_loc(
                    f"{len(inactive_bonded_items)} Item(s) With Inactive Bonded Runes/Idols "
                    f"(Non-Shaman: {asc_lbl})",
                    f"{len(inactive_bonded_items)} 件装备镶嵌了未生效的羁绊符文/雕像"
                    f"（非萨满：{asc_lbl}）",
                ),
                summary=_loc(
                    f"Equipped items ({items_en}{more_en}) carry Bonded augment modifiers "
                    "that do not activate without Shaman's 'Wisdom of the Maji' ascendancy "
                    "(or a Fox Idol socketed in the same item for Idols).",
                    f"装备（{items_en}{more_zh}）带有羁绊（Bonded）词缀，但当前未点出萨满升华"
                    "「玛吉之智」（或同件装备未镶嵌狐狸雕像以激活雕像羁绊），这些羁绊词缀不会生效。",
                ),
                metric_value=float(len(inactive_bonded_items)),
                threshold_value=0.0,
                mitigation=_loc(
                    "Evaluate those augments by their base slot effect only, socket a Fox Idol "
                    "alongside Idols in the same item, or swap to non-Bonded runes with higher "
                    "base value.",
                    "请仅按基础插槽词缀评估这些符文/雕像，或在同装备配合狐狸雕像激活雕像羁绊，或更换更高收益的常规符文。",
                ),
            )
        )

    if vaal_limb_audit is not None and vaal_limb_audit.limb_count > 0:
        limbs_str = ", ".join(vaal_limb_audit.equipped_limbs)
        impact_en = ""
        impact_zh = ""
        if (
            vaal_limb_audit.dps_loss_on_death is not None
            and vaal_limb_audit.dps_loss_pct is not None
        ):
            impact_en = (
                f" (losing them drops DPS by -{vaal_limb_audit.dps_loss_on_death:,.0f} / "
                f"-{vaal_limb_audit.dps_loss_pct:.1f}%"
            )
            impact_zh = (
                f"（死亡失去后预计损失 {vaal_limb_audit.dps_loss_on_death:,.0f} 秒伤 / "
                f"-{vaal_limb_audit.dps_loss_pct:.1f}%"
            )
            if (
                vaal_limb_audit.ehp_loss_on_death is not None
                and vaal_limb_audit.ehp_loss_pct is not None
                and abs(vaal_limb_audit.ehp_loss_on_death) >= 1.0
            ):
                impact_en += (
                    f", EHP by -{vaal_limb_audit.ehp_loss_on_death:,.0f} / "
                    f"-{vaal_limb_audit.ehp_loss_pct:.1f}%"
                )
                impact_zh += (
                    f"，有效生命 -{vaal_limb_audit.ehp_loss_on_death:,.0f} / "
                    f"-{vaal_limb_audit.ehp_loss_pct:.1f}%"
                )
            impact_en += ")"
            impact_zh += "）"
        risks.append(
            HcRipRisk(
                risk_id="vaal_limbs_lost_on_death",
                severity="medium",
                title=_loc(
                    f"{vaal_limb_audit.limb_count} Vaal Prosthetic Limb(s) Lost on Death"
                    f"{impact_en}",
                    f"{vaal_limb_audit.limb_count} 件瓦尔义肢死亡后将永久损毁{impact_zh}",
                ),
                summary=_loc(
                    f"Equipped Vaal Incursion limbs ({limbs_str}) are permanently destroyed "
                    f"upon death in PoE2 0.5.5{impact_en}.",
                    f"当前装备的瓦尔穿越义肢（{limbs_str}）在 PoE2 0.5.5 中死亡后会永久消失"
                    f"{impact_zh}，请勿将关键阈值完全依赖义肢。",
                ),
                metric_value=float(vaal_limb_audit.limb_count),
                threshold_value=0.0,
                mitigation=_loc(
                    "Do not rely on Vaal limbs for mandatory resist/attribute caps, and keep "
                    "backup Temple limb replacements before Pinnacle attempts.",
                    "避免用瓦尔义肢凑关键抗性或属性门槛，挑战巅峰首领前预留替代方案。",
                ),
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
        charm_status_zh = []
        if not has_bleed_charm:
            charm_status.append("no Staunching Charm")
            charm_status_zh.append("缺少止血护符")
        if not has_poison_charm:
            charm_status.append("no Antidote Charm")
            charm_status_zh.append("缺少解毒护符")
        charm_note = f" ({', '.join(charm_status)})" if charm_status else " (Belt Charms present)"
        charm_note_zh = (
            f"（{'、'.join(charm_status_zh)}）" if charm_status_zh else "（已装备腰带护符）"
        )
        risks.append(
            HcRipRisk(
                risk_id="bleed_poison_es_bypass",
                severity=sev,
                title=_loc(
                    f"Bleed & Poison Bypass {sust_stats.energy_shield:,.0f} ES -> "
                    f"{sust_stats.life_unreserved:,.0f} Life",
                    f"流血与中毒绕过 {sust_stats.energy_shield:,.0f} 护盾直击 "
                    f"{sust_stats.life_unreserved:,.0f} 生命",
                ),
                summary=_loc(
                    f"In PoE2 0.5.5, BOTH Bleeding AND Poison completely bypass Energy Shield "
                    f"({sust_stats.energy_shield:,.0f} ES) and drain your "
                    f"{sust_stats.life_unreserved:,.0f} unreserved Life pool directly without "
                    f"Chaos Inoculation{charm_note}.",
                    "在 PoE2 0.5.5 中，流血与中毒均会完全绕过能量护盾"
                    f"（{sust_stats.energy_shield:,.0f}），直接扣除你的 "
                    f"{sust_stats.life_unreserved:,.0f} 未保留生命{charm_note_zh}。",
                ),
                metric_value=round(sust_stats.life_unreserved, 1),
                threshold_value=2000.0,
                mitigation=_loc(
                    "Allocate Chaos Inoculation (immune to BOTH Chaos Damage AND Bleeding) or "
                    "stack >= 2,200 unreserved Life, 75% Chaos Res, and "
                    "Staunching/Antidote Charms.",
                    "点出异灵之体（同时免疫混沌伤害与流血），或堆高未保留生命（>=2,200）、"
                    "75% 混沌抗性并携带止血/解毒护符。",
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
                    title=_loc(
                        f"Chaos Hits Deal 2x ES Damage (Chaos Max Hit "
                        f"{sust_stats.chaos_max_hit:,.0f} @ {sust_stats.chaos_resist:.0f}% Res)",
                        "混沌击中对护盾造成双倍损耗（混沌最大承伤 "
                        f"{sust_stats.chaos_max_hit:,.0f}，"
                        f"混沌抗性 {sust_stats.chaos_resist:.0f}%）",
                    ),
                    summary=_loc(
                        "In PoE2 0.5.5, Chaos damage removes 2x Energy Shield (200% to ES). "
                        f"At {sust_stats.chaos_resist:.0f}% Chaos Res, Chaos Max Hit is "
                        f"{sust_stats.chaos_max_hit:,.0f} (effective raw pool vs Chaos = "
                        f"{sust_stats.life_unreserved + sust_stats.energy_shield * 0.5:,.0f}).",
                        "在 PoE2 0.5.5 中，混沌伤害对能量护盾造成 200% 双倍扣除。"
                        f"当前混沌抗性 {sust_stats.chaos_resist:.0f}%，单次混沌最大承伤为 "
                        f"{sust_stats.chaos_max_hit:,.0f}（等效混沌血池 "
                        f"{sust_stats.life_unreserved + sust_stats.energy_shield * 0.5:,.0f}）。",
                    ),
                    metric_value=round(sust_stats.chaos_max_hit, 1),
                    threshold_value=12000.0,
                    mitigation=_loc(
                        "Cap Chaos Resistance to 75% (Amethyst Ring / Soul Core of Tacati / "
                        "suffixes) or pivot to Chaos Inoculation.",
                        "通过紫晶戒指、塔卡提灵魂核心或装备后缀补满 75% 混沌抗性，或转异灵之体。",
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
                    title=_loc(
                        f"Low Chaos Mitigation (Chaos Max Hit {sust_stats.chaos_max_hit:,.0f}, "
                        f"{sust_stats.chaos_resist:.0f}% Chaos Res)",
                        f"混沌减伤偏低（混沌最大承伤 {sust_stats.chaos_max_hit:,.0f}，"
                        f"混沌抗性 {sust_stats.chaos_resist:.0f}%）",
                    ),
                    summary=_loc(
                        f"Chaos Resistance is {sust_stats.chaos_resist:.0f}% with a "
                        f"{sust_stats.chaos_max_hit:,.0f} Chaos Max Hit vs Xesht/Breach/Ritual.",
                        f"当前混沌抗性 {sust_stats.chaos_resist:.0f}%，单次混沌最大承伤 "
                        f"{sust_stats.chaos_max_hit:,.0f}，裂隙/祭坛/巅峰首领战风险偏高。",
                    ),
                    metric_value=round(sust_stats.chaos_max_hit, 1),
                    threshold_value=10000.0,
                    mitigation=_loc(
                        "Raise Chaos Resistance toward 75% via Amethyst Rings and Runes.",
                        "通过紫晶戒指与灵魂核心将混沌抗性提升至接近 75%。",
                    ),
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
                title=_loc(
                    f"Pinnacle Physical Slam One-Shot Risk "
                    f"(Phys Max Hit {sust_stats.phys_max_hit:,.0f})",
                    f"巅峰首领物理重击猝死风险（物理最大承伤 {sust_stats.phys_max_hit:,.0f}）",
                ),
                summary=_loc(
                    f"Sustainable Physical Max Hit Taken is {sust_stats.phys_max_hit:,.0f} "
                    f"(< 12,000 HC Arbiter/Xesht slam benchmark; Armour={sust_stats.armour:,.0f}, "
                    f"Deflect={sust_stats.deflect_chance:.0f}%, "
                    f"Block={sust_stats.effective_block_chance:.0f}%).",
                    f"可持续物理单次最大承伤为 {sust_stats.phys_max_hit:,.0f}"
                    f"（低于 12,000 巅峰重击安全线；护甲={sust_stats.armour:,.0f}，"
                    f"偏斜={sust_stats.deflect_chance:.0f}%，"
                    f"格挡={sust_stats.effective_block_chance:.0f}%）。",
                ),
                metric_value=round(sust_stats.phys_max_hit, 1),
                threshold_value=12000.0,
                mitigation=_loc(
                    "Increase raw ES/Life pool, Physical Taken as Elemental (Cloak of Flame / "
                    "Helmet mods), or Deflection (40% hit mitigation).",
                    "提高生命/护盾总量、增加物理伤害转为元素承受（烈焰之袍/头盔词缀）或偏斜几率。",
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
                title=_loc(
                    f"Over-reserved Spirit on Weapon Set {sust_stats.weapon_set}",
                    f"武器组 {sust_stats.weapon_set} 精魂超额保留",
                ),
                summary=_loc(
                    f"PoB2 skill group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), {_spirit_reading(sust_stats)}.",
                    f"技能组 #{sust_stats.calculated_skill_group}（{sust_stats.main_skill}）"
                    f"精魂总量 {sust_stats.spirit_total}，保留 {sust_stats.spirit_reserved}，"
                    f"剩余 {sust_stats.spirit_unreserved:+d}。",
                ),
                metric_value=float(sust_stats.spirit_unreserved),
                threshold_value=0.0,
                mitigation=_loc(
                    "Check the active weapon set and its enabled reservations against the game.",
                    "核对当前武器组实际开启的精魂保留技能，或关闭多余光环/调整武器组分配。",
                ),
            )
        )

    if not sust_stats.attributes_met:
        deficits = []
        deficits_zh = []
        if sust_stats.str_total < sust_stats.req_str:
            deficits.append(f"Str {sust_stats.str_total}/{sust_stats.req_str}")
            deficits_zh.append(f"力量 {sust_stats.str_total}/{sust_stats.req_str}")
        if sust_stats.dex_total < sust_stats.req_dex:
            deficits.append(f"Dex {sust_stats.dex_total}/{sust_stats.req_dex}")
            deficits_zh.append(f"敏捷 {sust_stats.dex_total}/{sust_stats.req_dex}")
        if sust_stats.int_total < sust_stats.req_int:
            deficits.append(f"Int {sust_stats.int_total}/{sust_stats.req_int}")
            deficits_zh.append(f"智慧 {sust_stats.int_total}/{sust_stats.req_int}")
        risks.append(
            HcRipRisk(
                risk_id="unmet_attribute_requirements",
                severity="critical",
                title=_loc(
                    f"Unmet Attribute Requirements ({', '.join(deficits)})",
                    f"属性需求未满足（{'、'.join(deficits_zh)}）",
                ),
                summary=_loc(
                    f"Character attributes ({', '.join(deficits)}) do not meet equipped gear or "
                    "gem requirements (watch Giant's Blood 3x martial weapon requirement!).",
                    f"角色当前属性（{'、'.join(deficits_zh)}）未达到装备或宝石要求，会导致装备或技能失效。",
                ),
                mitigation=_loc(
                    "Switch travel attribute passives (+5 Str/Dex/Int) or add attributes on gear.",
                    "切换天赋过路属性点（+5 力量/敏捷/智慧）或在装备/符文补充属性。",
                ),
            )
        )

    if not sust_stats.mana_payable and sust_stats.mana_cost > 0:
        risks.append(
            HcRipRisk(
                risk_id="unpayable_mana_cost",
                severity="critical",
                title=_loc(
                    f"Main Skill Mana Cost ({sust_stats.mana_cost:.0f}) Exceeds Unreserved Pool "
                    f"({sust_stats.mana_unreserved:.0f})",
                    f"主技能魔力消耗（{sust_stats.mana_cost:.0f}）超过可用魔力"
                    f"（{sust_stats.mana_unreserved:.0f}）",
                ),
                summary=_loc(
                    "Main skill upfront Mana cost exceeds available unreserved Mana.",
                    "主技能单次施放耗蓝高于未保留魔力上限，无法正常释放。",
                ),
                metric_value=round(sust_stats.mana_unreserved, 1),
                threshold_value=round(sust_stats.mana_cost, 1),
                mitigation=_loc(
                    "Increase Maximum Mana, reduce gem level, or socket Inspiration / Cost mods.",
                    "提升最大魔力、降低技能等级或镶嵌启迪/降耗辅助。",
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
                title=_loc(
                    f"Net Mana Deficit ({sust_stats.mana_net_sustain:+.1f} Mana/s: "
                    f"{sust_stats.mana_regen:.1f} regen vs "
                    f"{sust_stats.mana_per_second_cost:.1f}/s)",
                    f"持续回蓝不足（{sust_stats.mana_net_sustain:+.1f} 魔力/秒："
                    f"回复 {sust_stats.mana_regen:.1f} vs 消耗 "
                    f"{sust_stats.mana_per_second_cost:.1f}/秒）",
                ),
                summary=_loc(
                    "Continuous Pinnacle boss casting outpaces passive Mana regeneration, "
                    "requiring Mana Flask charges, Mana Remnants, or Mana Leech.",
                    "持续输出耗蓝快于自然回蓝，需依赖魔力药剂、魔力残片或魔力偷取维持。",
                ),
                metric_value=round(sust_stats.mana_regen, 1),
                threshold_value=round(sust_stats.mana_per_second_cost, 1),
                mitigation=_loc(
                    "Add Mana Regeneration Rate, Mana on Hit/Kill, Inspiration, or Mana Flasks.",
                    "补充魔力回复速度、击中/击杀回蓝、启迪或高回复魔力药剂。",
                ),
            )
        )

    overcap_block = float(raw.get("BlockChanceOverCap") or 0.0)
    if overcap_block >= 5.0 and sust_stats.block_chance_max <= 50.0:
        risks.append(
            HcRipRisk(
                risk_id="passive_block_overcap",
                severity="info",
                title=_loc(
                    f"Passive Block Overcapped Above 50% Base Cap (+{overcap_block:.0f}% wasted)",
                    f"格挡几率超出 50% 基础上限（溢出 +{overcap_block:.0f}%）",
                ),
                summary=_loc(
                    f"PoE2 0.5.5 base maximum Passive Block is 50% (not PoE1's 75%); "
                    f"+{overcap_block:.0f}% Block investment is currently capped out.",
                    "PoE2 0.5.5 基础格挡上限为 50%（非一代 75%），"
                    f"当前多投入的 +{overcap_block:.0f}% 格挡已溢出。",
                ),
                metric_value=round(sust_stats.block_chance + overcap_block, 1),
                threshold_value=sust_stats.block_chance_max,
                mitigation=_loc(
                    "Refund excess Block passives for Life/ES or add +% to maximum Block chance.",
                    "可洗出多余格挡天赋转投生命/护盾，或补充最大格挡上限词缀。",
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
    overcap_target: int = 15,
    lang: str | None = None,
) -> HcRipAuditReport:
    """Run a Hardcore Pinnacle Boss (Arbiter/Xesht) survivability, ES-bypass, Chaos 2x ES,
    Max-Hit, and Gold-respec defensive audit on `slot`.
    """
    if overcap_target != 15 or lang is not None:
        from poe2brain.pob.audit import audit_build as _audit_build_fn

        dewatered = _audit_build_fn(
            service,
            slot=slot,
            apply_dewater=apply_dewater,
            overcap_target=overcap_target,
            lang=lang,
        )
    else:
        dewatered = service.audit_build(slot=slot, apply_dewater=apply_dewater)
    sust = dewatered.sustainable_pinnacle_stats
    insp = service.inspect_build(slot=slot)
    _, _, charms = _evaluate_hc_rip_risks(
        sust,
        raw_pob_stats=insp.get("raw_pob_stats") or {},
        items=insp.get("items") or [],
        overcap_target=overcap_target,
        lang=lang,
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
