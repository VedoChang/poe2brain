# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections import Counter
from typing import Any

from poe2brain.pob.cn import unverified_item_resistances

_BOSSES = {"None": "普通敌人", "Boss": "普通首领", "Pinnacle": "巅峰首领", "Uber": "终极巅峰首领"}
_DAMAGE = {"full_dps": "计入总伤害的技能合计", "player": "角色技能", "minion": "召唤物技能"}
_RESISTS = {"fire": "火焰", "cold": "冰霜", "lightning": "闪电"}
_SLOTS = {
    "Weapon 1": "武器组一主手",
    "Weapon 2": "武器组一副手",
    "Weapon 1 Swap": "武器组二主手",
    "Weapon 2 Swap": "武器组二副手",
    "Helmet": "头盔",
    "Body Armour": "胸甲",
    "Gloves": "手套",
    "Boots": "鞋子",
    "Amulet": "项链",
    "Ring 1": "左戒指",
    "Ring 2": "右戒指",
    "Belt": "腰带",
    "Charm 1": "护符一",
    "Charm 2": "护符二",
    "Charm 3": "护符三",
    "Flask 1": "药剂一",
    "Flask 2": "药剂二",
    "Custom modifiers": "自定义词缀",
}
_CONDITIONS = {
    **_SLOTS,
    "enemyIsBoss": "首领类型",
    "resistancePenalty": "终局抗性惩罚",
    "customMods": "自定义词缀",
    "useFrenzyCharges": "狂怒球",
    "usePowerCharges": "暴击球",
    "useEnduranceCharges": "耐力球",
    "conditionEnemyCriticalWeakness": "敌人受到暴击弱点影响",
    "conditionCritRecently": "近期暴击",
    "conditionEnemyBlinded": "敌人被致盲",
    "conditionBeenHitRecently": "近期被击中",
    "conditionEnemyBleeding": "敌人流血",
    "conditionEnemyChilled": "敌人冰缓",
    "conditionEnemyIgnited": "敌人点燃",
    "multiplierNearbyEnemies": "附近敌人数",
    "multiplierNearbyRareOrUniqueEnemies": "附近稀有或传奇敌人数",
}
_RISKS = {
    "bleed_poison_es_bypass": "流血和中毒会绕过能量护盾，可用生命为 {s[life_unreserved]:,.0f}。",
    "chaos_2x_es_vulnerability": "混沌击中对能量护盾造成双倍损耗。"
    "混沌抗性 {s[chaos_resist]:.0f}%，可承受单次混沌伤害 {s[chaos_max_hit]:,.0f}。",
    "low_chaos_mitigation": "混沌抗性 {s[chaos_resist]:.0f}%，"
    "可承受单次混沌伤害 {s[chaos_max_hit]:,.0f}。",
    "low_pinnacle_phys_max_hit": "最多承受一次 {s[phys_max_hit]:,.0f} 的物理击中，"
    "低于巅峰首领重击参考值 {r[threshold_value]:,.0f}。",
    "unmet_attribute_requirements": "力量 {s[str_total]}/{s[req_str]}、敏捷 {s[dex_total]}/"
    "{s[req_dex]}、智慧 {s[int_total]}/{s[req_int]}，有装备或宝石的属性需求未满足。",
    "unpayable_mana_cost": "单次魔力消耗 {s[mana_cost]:,.0f}，可用 {s[mana_unreserved]:,.0f}。",
    "mana_sustain_deficit": "每秒消耗 {s[mana_per_second_cost]:,.0f} 魔力，"
    "每秒回复 {s[mana_regen]:,.0f}。请核对实战中的回蓝来源。",
    "passive_block_overcap": "格挡 {r[metric_value]:.0f}%，上限 {r[threshold_value]:.0f}%。",
}
_ADVICE = {
    "Razor-thin attribute margin": "属性余量很小，换装前核对力量、敏捷和智慧需求。",
    "Low Chaos Resistance": "比较候选装备时，优先检查混沌抗性。",
    "Low Pinnacle Physical Max Hit": "调整防御后，用相同首领配置复算物理单次承伤。",
    "Slow map mobility": "移动速度偏低，可检查鞋子的移动速度和位移技能。",
    "Over-invested Player IIR": "物品稀有度投入偏高，可比较让出词缀后的伤害和防御。",
    "High PoB inflation": "比较换装前后的收益时，使用同一套可持续配置。",
}


def _spirit(set_number: int, total: int, reserved: int, free: int) -> str:
    return f"武器组 {set_number} 精魂总量 {total}，保留 {reserved}，剩余 {free:+d}。"


def format_audit_zh(audit: dict[str, Any]) -> str:
    raw, stats = audit["raw_stats"], audit["sustainable_pinnacle_stats"]
    before = _BOSSES.get(audit["configured_boss"], "未指定敌人")
    after = _BOSSES.get(audit["audited_boss"], "未指定敌人")
    raw_damage = _DAMAGE.get(raw["effective_dps_source"], "有效")
    damage = _DAMAGE.get(stats["effective_dps_source"], "有效")
    lines = [
        f"原配置按{before}计算，复核按{after}的可持续状态计算。",
        f"原配置{raw_damage}每秒伤害 {raw['effective_dps']:,.1f}，"
        f"可持续{damage}每秒伤害 {stats['effective_dps']:,.1f}，"
        f"原配置相对复核值 {audit['dps_inflation_pct']:+.1f}%。",
        f"有效生命 {raw['total_ehp']:,.0f} → {stats['total_ehp']:,.0f}，"
        f"原配置相对复核值 {audit['ehp_inflation_pct']:+.1f}%。",
        f"生命 {stats['life']:,.0f}，能量护盾 {stats['energy_shield']:,.0f}，"
        f"可用魔力 {stats['mana_unreserved']:,.0f} / {stats['mana']:,.0f}。",
    ]
    if (
        not stats["skill_group_confirmed"]
        and stats["source_skill_group"] != stats["calculated_skill_group"]
    ):
        lines.append("存档和复核选了不同的技能组。先确认你平时用哪组，再判断是否需要换装。")
    if stats["spirit_calculated"]:
        lines.append(
            _spirit(
                stats["weapon_set"],
                stats["spirit_total"],
                stats["spirit_reserved"],
                stats["spirit_unreserved"],
            )
        )
    else:
        lines.append("本次未能算出当前武器组的精魂。")
    swap = audit["weapon_swap_audit"]
    if swap:
        other = swap["alternate_set"]
        lines.append(
            f"武器组 {other} 使用技能组 {swap['alternate_skill_group']}"
            f"（{swap['alternate_main_skill']}），有效每秒伤害 {swap['alternate_full_dps']:,.1f}，"
            f"有效生命 {swap['alternate_total_ehp']:,.0f}。"
        )
        if swap["alternate_spirit_calculated"]:
            lines.append(
                _spirit(
                    other,
                    swap["alternate_spirit_total"],
                    swap["alternate_spirit_reserved"],
                    swap["alternate_spirit_unreserved"],
                )
            )
        else:
            lines.append(f"本次未能算出武器组 {other} 的精魂。")
        if not swap["alternate_attributes_met"]:
            lines.append(f"切到武器组 {other} 后，有装备或宝石的属性需求未满足。")
        if swap["ehp_drop_pct"] >= 20:
            lines.append(f"切到武器组 {other} 后，有效生命减少 {swap['ehp_drop_pct']:.1f}%。")
        for key in swap["newly_uncapped_resists"]:
            current, alternate = stats[f"{key}_resist"], swap["alternate_resists"][key]
            lines.append(
                f"切到武器组 {other} 后，{_RESISTS[key]}抗性"
                f"从 {current:.0f}% 降到 {alternate:.0f}%。"
            )
    elif any(w.startswith("PoB2 kept skill group") for w in audit["warnings"]):
        lines.append("这个技能固定使用当前武器组，另一组没有独立的计算结果。")
    if (stats["spirit_calculated"] and stats["spirit_unreserved"] < 0) or (
        swap and swap["alternate_spirit_calculated"] and swap["alternate_spirit_unreserved"] < 0
    ):
        lines.append("请核对游戏里常用的武器组，以及这组实际开启的持续技能。")

    for risk in audit["hc_rip_risks"]:
        key = risk["risk_id"]
        text = _RISKS.get(key)
        if key.startswith("uncapped_"):
            element = _RESISTS[key.split("_")[1]]
            text = f"{element}抗性 {{r[metric_value]:.0f}}%，低于上限 {{r[threshold_value]:.0f}}%。"
        if text:
            level = {"critical": "严重风险", "high": "高风险", "medium": "留意", "info": "提示"}
            lines.append(f"{level[risk['severity']]} · " + text.format(s=stats, r=risk))
    if any(w.startswith("[PADDING] Conditional support") for w in audit["warnings"]):
        lines.append("部分辅助技能有触发或覆盖条件，请核对实战覆盖率。")
    if any(w.startswith("[PADDING] Inflated attack/cast speed") for w in audit["warnings"]):
        lines.append(
            f"面板攻击或施法速度为每秒 {stats['attack_cast_speed']:.2f} 次，目前的回蓝难以维持。"
        )
    if any("snapshot verification drifted" in w for w in audit["warnings"]):
        lines.append("复核结束时的存档校验有差异，请重新载入原始 PoB 码。")
    for finding in audit["bottlenecks"]:
        if finding.startswith("Cap Elemental Resistances first"):
            names = [
                _RESISTS[r["risk_id"].split("_")[1]] for r in audit["hc_rip_risks"]
                if r["risk_id"].startswith("uncapped_")
            ]
            lines.append(f"先补足{'、'.join(names)}抗性。")
        for prefix, advice in _ADVICE.items():
            if finding.startswith(prefix):
                lines.append(advice)
                break
    if any(
        w.startswith(("Low Player Item Rarity", "Negative Player Item Rarity"))
        for w in audit["warnings"]
    ):
        lines.append(f"当前装备物品稀有度 {stats['item_rarity_pct']:+.0f}%，请结合刷图目标判断。")
    if audit["stripped_flags"]:
        flags = audit["stripped_flags"]
        lines.append(f"复核时调整了 {len(flags)} 项战斗条件或配置。")
        for flag in flags:
            dps, ehp = flag["dps_inflation_pct"], flag["ehp_inflation_pct"]
            if dps or ehp:
                label = _CONDITIONS.get(flag["flag"], "其他战斗条件")
                lines.append(f"  {label}，单项伤害差 {dps:+.1f}%，有效生命差 {ehp:+.1f}%。")
    if audit["unparsed_modifiers"]:
        counts = Counter(
            _SLOTS.get(mod["source"], "其他部位") for mod in audit["unparsed_modifiers"]
        )
        slots = "、".join(f"{slot} {n} 条" for slot, n in counts.items())
        lines.append(f"PoB 未识别 {counts.total()} 条词缀（{slots}）。使用 --json 可查看原文。")
        if unverified_item_resistances(audit["unparsed_modifiers"]):
            lines.append("抗性词缀未计入面板。请提供编年史角色链接或游戏内装备原文，核对后再补抗性。")
    return "\n".join(lines)
