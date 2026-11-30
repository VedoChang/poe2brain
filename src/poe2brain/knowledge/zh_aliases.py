# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Bilingual zh-CN / zh-TW <-> English PoE2 0.5.5 terminology & clipboard normalizer.

Zero external dependencies; zero overhead on ASCII-only English queries.
"""

from __future__ import annotations

import re
from collections import Counter
from functools import cache
from itertools import combinations, product
from typing import Any, Literal

from poe2brain.knowledge.db import GamedataDB

BuildLanguage = Literal["en", "zh"]

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_TAGS_RE = re.compile(r"(?:\{[^}\n]+\})*")
_INLINE_MARKUP_RE = re.compile(r"\[(?:[^|\]]+\|)?([^\]]+)\]")
_GENDER_PREFIX_RE = re.compile(r"<<[^>]+>>")


def strip_inline_markup(text: str) -> str:
    """Strip PoE2 `[Key|Display]` inline keyword links and `<<...>>` prefixes."""
    if not text:
        return ""
    cleaned = _GENDER_PREFIX_RE.sub("", _INLINE_MARKUP_RE.sub(r"\1", text))
    return " ".join(cleaned.split())


_SPIRIT_BEASTS: dict[str, str] = {
    "巨熊": "Bear",
    "头狼": "Wolf",
    "野猪": "Boar",
    "蛮牛": "Ox",
    "枭": "Owl",
    "豹": "Cat",
    "狂猿": "Primate",
    "蛇": "Serpent",
}
_RADIUS_SIZES: dict[str, str] = {
    "小型": "Small",
    "中型": "Medium",
    "大型": "Large",
    "极大型": "Very Large",
}
_ZH_DMG_TYPES: dict[str, str] = {
    "物理": "Physical",
    "火焰": "Fire",
    "冰霜": "Cold",
    "冰冷": "Cold",
    "闪电": "Lightning",
    "混沌": "Chaos",
    "元素": "Elemental",
}

_CN_CLIENT_MOD_PATTERNS: tuple[tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r"^具有 (\d+) 个咒符位$"), lambda m: f"Has {m[1]} Charm Slot"),
    (re.compile(r"^(?:咒符|护符)栏 \+(\d+)$"), lambda m: f"+{m[1]} Charm Slot"),
    (
        re.compile(r"^回复速度(提高|降低) (\d+)%$"),
        lambda m: f"{m[2]}% {'increased' if m[1] == '提高' else 'reduced'} Recovery rate",
    ),
    (
        re.compile(r"^充能次数(提高|降低) (\d+)%$"),
        lambda m: f"{m[2]}% {'increased' if m[1] == '提高' else 'reduced'} Charges",
    ),
    (
        re.compile(r"^获得的(?:护符|咒符)充能(提高|降低) (\d+)%$"),
        lambda m: f"{m[2]}% {'increased' if m[1] == '提高' else 'reduced'} Charm Charges gained",
    ),
    (
        re.compile(r"^(?:护符|咒符)每秒获得 (\d+(?:\.\d+)?) 次充能$"),
        lambda m: f"Charms gain {m[1]} Charges per second",
    ),
    (
        re.compile(r"^每秒获得 (\d+(?:\.\d+)?) 次充能$"),
        lambda m: f"Gains {m[1]} Charges per Second",
    ),
    (
        re.compile(r"^将范围升级为(小型|中型|大型|极大型)$"),
        lambda m: f"Upgrades radius to {_RADIUS_SIZES[m[1]]}",
    ),
    (
        re.compile(r"^(前缀|后缀)效果提高 (\d+)%$"),
        lambda m: (
            f"{m[2]}% increased Effect of {'Prefix' if m[1] == '前缀' else 'Suffix'} Modifiers"
        ),
    ),
    (
        re.compile(r"^你每拥有一个重复的法师遗产，所有法师遗产效果提高 (\d+)%$"),
        lambda m: (
            f"All Mage's Legacies have {m[1]}% increased effect "
            "per duplicate Mage's Legacy you have"
        ),
    ),
    (re.compile(r"^(\d+) 个毁面首领$"), lambda m: f"{m[1]} Broken Boss Faces"),
    (
        re.compile(r"^\+?(\d+)% 的护甲同样作用于元素伤害$"),
        lambda m: f"+{m[1]}% of Armour also applies to Elemental Damage",
    ),
    (
        re.compile(r"^获得相当于闪避值 (\d+)% 的(?:偏转值|偏斜值)$"),
        lambda m: f"Gain Deflection Rating equal to {m[1]}% of Evasion Rating",
    ),
    (
        re.compile(r"^能量护盾充能时间提前 (\d+)%$"),
        lambda m: f"{m[1]}% faster start of Energy Shield Recharge",
    ),
    (
        re.compile(r"^药剂的魔力回复提高 (\d+)%$"),
        lambda m: f"{m[1]}% increased Mana Recovery from Flasks",
    ),
    (
        re.compile(r"^药剂的生命回复提高 (\d+)%$"),
        lambda m: f"{m[1]}% increased Life Recovery from Flasks",
    ),
    (re.compile(r"^生命药剂回复总降 (\d+)%$"), lambda m: f"{m[1]}% less Life Flask Recovery"),
    (
        re.compile(r"^效果期间，每秒回复符文结界上限的 (\d+(?:\.\d+)?)%$"),
        lambda m: f"Regenerate {m[1]}% of maximum Runic Ward per second during Effect",
    ),
    (re.compile(r"^格挡时回复 (\d+) 层符文结界$"), lambda m: f"Recover {m[1]} Runic Ward on Block"),
    (
        re.compile(r"^符文结界全满时，所有元素抗性上限 \+(\d+)%$"),
        lambda m: f"+{m[1]}% to all Maximum Elemental Resistances while on Full Runic Ward",
    ),
    (
        re.compile(r"^若你近期内造成过暴击，则符文结界回复速度提高 (\d+)%$"),
        lambda m: (
            f"{m[1]}% increased Runic Ward Recovery rate if you've dealt a Critical Hit Recently"
        ),
    ),
    (
        re.compile(
            r"^你近期因击中失去的每 (\d+)% 符文结界上限，"
            r"使符文结界再生率总增 (\d+)%，最多总增 (\d+)%$"
        ),
        lambda m: (
            f"{m[2]}% more Runic Ward Regeneration rate per {m[1]}% of "
            f"maximum Runic Ward lost to Hits Recently, up to {m[3]}%"
        ),
    ),
    (
        re.compile(r"^每消耗总计 (\d+) 点怒火，获得 (\d+) 点德鲁伊之力$"),
        lambda m: f"Gain {m[2]} Druidic Prowess per {m[1]} Rage Spent",
    ),
    (
        re.compile(r"^使用时被(巨熊|头狼|野猪|蛮牛|枭|豹|狂猿|蛇)之灵附身 (\d+) 秒$"),
        lambda m: f"Possessed by Spirit Of The {_SPIRIT_BEASTS[m[1]]} for {m[2]} seconds on use",
    ),
    (
        re.compile(
            r"^赞颂以阿曼娜姆之名亵渎的 (\d+) 个灵魂 "
            r"范围内的天赋被深渊抑制 渎灵会使物品不稳定。?$"
        ),
        lambda m: (
            f"Glorifying the defilement of {m[1]} souls in tribute to Amanamu\n"
            "Passives in radius are Conquered by the Abyssals\n"
            "Desecration makes this item unstable"
        ),
    ),
    (
        re.compile(r"^纪念 (\d+) 件(欧罗什|沃拉娜)世系值得传唱的事迹 范围内的天赋被卡古兰抑制$"),
        lambda m: (
            f"Remembrancing {m[1]} songworthy deeds by the line of "
            f"{'Olroth' if m[2] == '欧罗什' else 'Vorana'}\n"
            "Passives in radius are Conquered by the Kalguur"
        ),
    ),
    (
        re.compile(r"^收集元素灌注时有 (\d+)% 的几率 ?额外获得一个同类型的元素灌注$"),
        lambda m: (
            f"{m[1]}% chance to gain an additional Infusion of the same type "
            "when you Collect an Elemental Infusion"
        ),
    ),
    (
        re.compile(r"^光环技能的强度提高 (\d+)%$"),
        lambda m: f"{m[1]}% increased Magnitude of Aura Skills",
    ),
    (
        re.compile(r"^非凡技能获得的能量提高 (\d+)%$"),
        lambda m: f"{m[1]}% increased Energy gained by Meta Skills",
    ),
    (
        re.compile(r"^捷技能的保留效能提高 (\d+)%$"),
        lambda m: f"{m[1]}% increased Reservation Efficiency of Herald Skills",
    ),
    (
        re.compile(r"^召唤生物技能的保留效能降低 (\d+)%$"),
        lambda m: f"{m[1]}% reduced Reservation Efficiency of Minion Skills",
    ),
    (
        re.compile(r"^你的印记技能效果提高 (\d+)%$"),
        lambda m: f"{m[1]}% increased Effect of your Marks",
    ),
    (re.compile(r"^曝露效果提高 (\d+)%$"), lambda m: f"{m[1]}% increased Exposure Effect"),
    (re.compile(r"^致盲效果提高 (\d+)%$"), lambda m: f"{m[1]}% increased Blind Effect"),
    (
        re.compile(r"^\+(\d+)% 的溢出几率发射(一支额外箭矢|一个额外投射物)$"),
        lambda m: (
            f"+{m[1]}% Surpassing chance to fire an additional "
            f"{'Arrow' if '箭矢' in m[2] else 'Projectile'}"
        ),
    ),
    (
        re.compile(r"^攻击获得相当于伤害 (\d+)% 的额外(火焰|冰霜|闪电|混沌)伤害$"),
        lambda m: f"Attacks Gain {m[1]}% of Damage as Extra {_ZH_DMG_TYPES[m[2]]} Damage",
    ),
    (
        re.compile(r"^获得相当于伤害 (\d+)% 的额外(火焰|冰霜|闪电|混沌)伤害$"),
        lambda m: f"Gain {m[1]}% of Damage as Extra {_ZH_DMG_TYPES[m[2]]} Damage",
    ),
    (
        re.compile(r"^召唤生物获得相当于物理伤害 (\d+)% 的额外(火焰|冰霜|闪电|混沌)伤害$"),
        lambda m: f"Minions Gain {m[1]}% of Physical Damage as Extra {_ZH_DMG_TYPES[m[2]]} Damage",
    ),
    (
        re.compile(r"^巨熊形态技能将 (\d+)% 的物理伤害转化为火焰伤害$"),
        lambda m: f"Bear Form Skills Convert {m[1]}% of Physical Damage to Fire Damage",
    ),
)

_REPORT_NAME_FIELDS = {
    "class_name": "class",
    "ascendancy_name": "ascendancy",
    **dict.fromkeys(
        (
            "main_skill",
            "source_main_skill",
            "alternate_main_skill",
            "skill_name",
            "active_skill",
            "active_skill_name",
            "active_skill_label",
            "active_skills",
            "added_skills",
            "removed_skills",
            "active_gems",
            "support_gems",
            "current_supports",
            "added_supports",
            "removed_supports",
            "lineage_conflict_skill",
            "replaces_gem",
            "gem_name",
        ),
        "skill",
    ),
    **dict.fromkeys(
        (
            "keystones",
            "notables",
            "added_keystones",
            "removed_keystones",
            "added_notables",
            "removed_notables",
            "ascendancy_notables",
            "class_notables",
            "added_ascendancy_nodes",
            "removed_ascendancy_nodes",
            "ring_notables",
            "nearby_unallocated_notables",
        ),
        "passive",
    ),
}


@cache
def build_names_zh() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {"class": {}, "ascendancy": {}, "skill": {}, "passive": {}}
    with GamedataDB() as db:
        for row in db.query_all("SELECT category, en_name, zh_name FROM zh_build_names"):
            out.setdefault(str(row["category"]), {})[str(row["en_name"])] = str(row["zh_name"])
    return out


@cache
def canonical_chinese_names() -> dict[str, str]:
    candidates: dict[str, set[str]] = {}
    with GamedataDB() as db:
        for row in db.query_all("SELECT en_name, zh_name FROM entity_names"):
            candidates.setdefault(str(row["zh_name"]), set()).add(str(row["en_name"]))
    for names in build_names_zh().values():
        for en, zh in names.items():
            candidates.setdefault(zh, set()).add(en)
    return {zh: next(iter(terms)) for zh, terms in candidates.items() if len(terms) == 1}


@cache
def _item_modifier_templates() -> dict[str, str]:
    with GamedataDB() as db:
        return {
            str(row["zh_template"]): str(row["en_template"])
            for row in db.query_all("SELECT zh_template, en_template FROM zh_item_modifiers")
        }


def _substitute_placeholders(template: str, values: tuple[str, ...]) -> str:
    idx = 0

    def _repl(match: re.Match[str]) -> str:
        nonlocal idx
        token = match.group(0)
        val = values[idx]
        idx += 1
        if token == "+#" and not val.startswith(("+", "-")):
            return "+" + val
        return val

    return re.sub(r"\+#|#", _repl, template)


@cache
def _passive_zh_to_en() -> dict[str, str]:
    out = {zh: en for en, zh in build_names_zh().get("passive", {}).items()}
    with GamedataDB() as db:
        for row in db.query_all(
            "SELECT en_name, zh_name FROM entity_names WHERE category = 'passive'"
        ):
            out.setdefault(str(row["zh_name"]), str(row["en_name"]))
    return out


def _translate_special_cn_line(text: str) -> str | None:
    # Mageblood Legacy lines carry canonical camelCase key inside `[LegacyOfX|中文] 继承`
    m_legacy = re.fullmatch(r"\[LegacyOf([A-Za-z]+)\|[^\]]+\]\s*继承", text)
    if m_legacy:
        spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", m_legacy[1])
        return f"Legacy of {spaced}"

    # From Nothing ("无根之源") radius keystone disconnect
    m_fn = re.fullmatch(
        r"(?:\[[^|\]]+\|([^\]]+)\]|([^\[\]\s]+))范围内的天赋可以在\s*未连结至天赋树的情况下配置",
        text,
    )
    if m_fn:
        zh_ks = (m_fn[1] or m_fn[2] or "").strip()
        en_ks = _passive_zh_to_en().get(zh_ks) or ZH_TO_EN_ALIASES.get(zh_ks)
        if en_ks:
            return (
                f"Passives in Radius of {en_ks} can be Allocated\n"
                "without being connected to your tree"
            )

    # Amulet / Blight Anoints: `配置 [DeliriumAnoint_Paragon|典范]` or `配置 典范`
    m_anoint = re.fullmatch(r"配置\s*(?:\[([^|\]]+)\|([^\]]+)\]|([^\[\]]+))", text)
    if m_anoint:
        raw_key, zh_disp, plain_zh = m_anoint[1], m_anoint[2], m_anoint[3]
        zh_target = (zh_disp or plain_zh or "").strip()
        en_notable = _passive_zh_to_en().get(zh_target) or ZH_TO_EN_ALIASES.get(zh_target)
        if not en_notable and raw_key and raw_key.startswith("DeliriumAnoint_"):
            en_notable = re.sub(r"(?<!^)(?=[A-Z])", " ", raw_key.removeprefix("DeliriumAnoint_"))
        if en_notable:
            return f"Allocates {en_notable}"

    # Unique jewel direct keystone grant (`[Bulwark|壁垒]`)
    m_ks_grant = re.fullmatch(r"\[([A-Za-z][A-Za-z0-9_']*)\|([^\]]+)\]", text)
    if m_ks_grant:
        zh_target = m_ks_grant[2].strip()
        en_ks = _passive_zh_to_en().get(zh_target) or re.sub(r"(?<!^)(?=[A-Z])", " ", m_ks_grant[1])
        if en_ks in build_names_zh().get("passive", {}):
            return f"Allocates {en_ks}"

    return None


def canonical_item_modifier(line: str) -> str:
    """Translate whole, unambiguous trade stat templates across 0..N numeric placeholders."""
    if not contains_cjk(line):
        return line
    tags = _TAGS_RE.match(line)[0]  # type: ignore[index]
    raw_body = " ".join(line[len(tags) :].split())

    special = _translate_special_cn_line(raw_body)
    if special:
        return tags + special

    stripped_body = strip_inline_markup(raw_body)
    if not contains_cjk(stripped_body):
        return tags + stripped_body

    # Recursive prefixes: Bonded (`羁绊：`) and Time-Lost radius grants
    for zh_prefix, en_prefix in (
        ("羁绊：", "Bonded: "),
        ("羁绊:", "Bonded: "),
        ("范围内的核心天赋同时提供 ", "Notable Passive Skills in Radius also grant "),
        ("范围内的小型天赋同时提供 ", "Small Passive Skills in Radius also grant "),
    ):
        if stripped_body.startswith(zh_prefix):
            inner = canonical_item_modifier(stripped_body[len(zh_prefix) :].strip())
            if not contains_cjk(inner):
                return tags + en_prefix + inner

    text = re.sub(r"(?<=\d)-(?=\d)", " - ", stripped_body)
    templates = _item_modifier_templates()
    if text in templates:
        return tags + templates[text]

    for pattern, builder in _CN_CLIENT_MOD_PATTERNS:
        m_pat = pattern.match(text)
        if m_pat:
            return tags + str(builder(m_pat))

    span_variants: list[list[tuple[int, int]]] = []
    for roll in _NUMBER_RE.finditer(text):
        start, end = roll.start(), roll.end()
        if start > 0 and text[start] in "+-" and text[start - 1].isdigit():
            start += 1
        opts = [(start, end)]
        if text[start] == "+":
            opts.append((start + 1, end))
        span_variants.append(opts)

    if not span_variants or len(span_variants) > 6:
        return line

    matches: set[str] = set()
    for arity in range(1, len(span_variants) + 1):
        for indices in combinations(range(len(span_variants)), arity):
            for chosen in product(*(span_variants[i] for i in indices)):
                parts: list[str] = []
                values: list[str] = []
                cursor = 0
                for start, end in chosen:
                    parts.append(text[cursor:start])
                    parts.append("#")
                    values.append(text[start:end])
                    cursor = end
                parts.append(text[cursor:])
                template = templates.get("".join(parts))
                if template and template.count("#") == arity:
                    matches.add(_substitute_placeholders(template, tuple(values)))
    return tags + matches.pop() if len(matches) == 1 else line


def chinese_build_report(report: dict[str, Any], *, display: bool = False) -> dict[str, Any]:
    """Supply encountered game names to agents (`names_zh`), or render them in terminal output."""
    glossary: dict[str, dict[str, str]] = {}
    names = build_names_zh()

    if not display:

        def collect(value: Any, category: str | None = None) -> None:
            if isinstance(value, list):
                for item in value:
                    collect(item, category)
            elif isinstance(value, dict):
                name_category = (
                    "passive" if "node_id" in value else ("skill" if "gem_id" in value else None)
                )
                for key, item in value.items():
                    if key == "skill_groups" and isinstance(item, dict):
                        for skill in item.values():
                            collect(skill, "skill")
                    else:
                        cat_key = name_category if key == "name" else _REPORT_NAME_FIELDS.get(key)
                        collect(item, cat_key)
            elif category and isinstance(value, str) and value in names[category]:
                glossary.setdefault(category, {})[value] = names[category][value]

        collect(report)
        return {**report, "names_zh": glossary}

    def visit(value: Any, category: str | None = None) -> Any:
        if isinstance(value, list):
            return [visit(item, category) for item in value]
        if isinstance(value, dict):
            name_category = (
                "passive" if "node_id" in value else ("skill" if "gem_id" in value else None)
            )
            return {
                key: (
                    {index: visit(skill, "skill") for index, skill in item.items()}
                    if key == "skill_groups" and isinstance(item, dict)
                    else visit(
                        item, name_category if key == "name" else _REPORT_NAME_FIELDS.get(key)
                    )
                )
                for key, item in value.items()
            }
        if category and isinstance(value, str) and value in names[category]:
            translated = names[category][value]
            glossary.setdefault(category, {})[value] = translated
            return translated
        return value

    return visit(report)


# Longest-match-first bilingual terms covering PoE2 0.5.5 classes, ascendancies,
# mechanics, popular skills, chase uniques, currencies, crafting levers, and slang.
ZH_TO_EN_ALIASES: dict[str, str] = {
    # --- 8 Playable Classes & 23 Ascendancies (zh-CN + zh-TW + community slang) ---
    "风暴编织者": "Stormweaver",
    "風暴編織者": "Stormweaver",
    "塑时术师": "Chronomancer",
    "时空术士": "Chronomancer",
    "時空術士": "Chronomancer",
    "瓦拉煞的门徒": "Disciple of Varashta",
    "瓦拉什塔信徒": "Disciple of Varashta",
    "瓦拉什塔門徒": "Disciple of Varashta",
    "瓦拉什塔门徒": "Disciple of Varashta",
    "古灵使徒斗士": "Gemling Legionnaire",
    "古灵使徒": "Gemling Legionnaire",
    "古灵军团": "Gemling Legionnaire",
    "古灵": "Gemling Legionnaire",
    "古靈": "Gemling Legionnaire",
    "宝石军团": "Gemling Legionnaire",
    "寶石軍團": "Gemling Legionnaire",
    "宝石兵团": "Gemling Legionnaire",
    "宝石军团兵": "Gemling Legionnaire",
    "猎巫人": "Witchhunter",
    "獵巫人": "Witchhunter",
    "战术家": "Tactician",
    "戰術家": "Tactician",
    "武圣": "Martial Artist",
    "武聖": "Martial Artist",
    "武术家": "Martial Artist",
    "武術家": "Martial Artist",
    "祈求者": "Invoker",
    "祈求師": "Invoker",
    "白僧": "Invoker",
    "夏乌拉追随者": "Acolyte of Chayula",
    "夏乌拉侍僧": "Acolyte of Chayula",
    "夏烏拉侍僧": "Acolyte of Chayula",
    "夏乌拉门徒": "Acolyte of Chayula",
    "黑僧": "Acolyte of Chayula",
    "驱炎使": "Infernalist",
    "狱火师": "Infernalist",
    "獄火師": "Infernalist",
    "炼狱师": "Infernalist",
    "命源法师": "Blood Mage",
    "血法师": "Blood Mage",
    "血法師": "Blood Mage",
    "血法": "Blood Mage",
    "深渊巫妖": "Abyssal Lich",
    "深淵巫妖": "Abyssal Lich",
    "巫妖": "Lich",
    "锐眼": "Deadeye",
    "銳眼": "Deadeye",
    "追猎者": "Pathfinder",
    "追獵者": "Pathfinder",
    "追猎": "Pathfinder",
    "亚马逊": "Amazon",
    "亞馬遜": "Amazon",
    "灵行者": "Spirit Walker",
    "靈行者": "Spirit Walker",
    "灵魂行者": "Spirit Walker",
    "靈魂行者": "Spirit Walker",
    "仪祭师": "Ritualist",
    "仪式行者": "Ritualist",
    "仪式师": "Ritualist",
    "儀式師": "Ritualist",
    "泰坦": "Titan",
    "战争使者": "Warbringer",
    "戰爭使者": "Warbringer",
    "奇塔弗匠师": "Smith of Kitava",
    "奇塔弗铁匠": "Smith of Kitava",
    "奇塔弗鐵匠": "Smith of Kitava",
    "神谕者": "Oracle",
    "先知": "Oracle",
    "神谕": "Oracle",
    "神諭": "Oracle",
    "萨满": "Shaman",
    "薩滿": "Shaman",
    # Base classes
    "女巫": "Witch",
    "魔巫": "Sorceress",
    "魔法师": "Sorceress",
    "魔法師": "Sorceress",
    "术士": "Sorceress",
    "游侠": "Ranger",
    "遊俠": "Ranger",
    "女猎手": "Huntress",
    "女獵手": "Huntress",
    "战士": "Warrior",
    "戰士": "Warrior",
    "雇佣兵": "Mercenary",
    "佣兵": "Mercenary",
    "傭兵": "Mercenary",
    "行者": "Monk",
    "武僧": "Monk",
    "德鲁伊": "Druid",
    "德魯伊": "Druid",
    # PoE1 / Unreleased 1.0 trap classes (keep mapped so trap guardrails fire!)
    "圣堂武僧": "Templar",
    "聖堂武僧": "Templar",
    "野蛮人": "Marauder",
    "野蠻人": "Marauder",
    "暗影刺客": "Shadow",
    "决斗者": "Duelist",
    "決鬥者": "Duelist",
    "贵族": "Scion",
    "貴族": "Scion",
    # --- Core PoE2 Mechanics, Defences, Keystones & Ailments ---
    "混沌免疫": "Chaos Inoculation",
    "异能魔力": "Eldritch Battery",
    "異能魔力": "Eldritch Battery",
    "心灵升华": "Mind Over Matter",
    "心靈昇華": "Mind Over Matter",
    "苦痛灵曲": "Pain Attunement",
    "苦痛靈曲": "Pain Attunement",
    "巨人之血": "Giant's Blood",
    "能量护盾": "Energy Shield",
    "能量護盾": "Energy Shield",
    "护盾": "Energy Shield",
    "護盾": "Energy Shield",
    "精魂": "Spirit",
    "精魄": "Spirit",
    "武器套装": "Weapon Set",
    "武器套裝": "Weapon Set",
    "涂油": "Anoint",
    "塗油": "Anoint",
    "偏斜": "Deflection",
    "格挡": "Block",
    "格擋": "Block",
    "护甲": "Armour",
    "護甲": "Armour",
    "闪避": "Evasion",
    "閃避": "Evasion",
    "感电": "Shock",
    "感電": "Shock",
    "冰缓": "Chill",
    "冰緩": "Chill",
    "冰冻": "Freeze",
    "冰凍": "Freeze",
    "点燃": "Ignite",
    "點燃": "Ignite",
    "流血": "Bleed",
    "中毒": "Poison",
    "暴击": "Critical",
    "暴擊": "Critical",
    "穿透": "Penetration",
    "抗性": "Resistance",
    # --- Popular Skills, Supports & Chase Uniques ---
    "拉基亚塔的流光": "Rakiata's Flow",
    "拉基亞塔的流光": "Rakiata's Flow",
    "可控蜕变": "Controlled Metamorphosis",
    "可控蛻變": "Controlled Metamorphosis",
    "抗衡黑暗": "Against the Darkness",
    "力抗黑暗": "Against the Darkness",
    "深渊之暗": "Against the Darkness",
    "无中生有": "From Nothing",
    "無中生有": "From Nothing",
    "妄想症": "Megalomaniac",
    "信仰棱镜": "Prism of Belief",
    "信仰稜鏡": "Prism of Belief",
    "英雄悲剧": "Heroic Tragedy",
    "英雄悲劇": "Heroic Tragedy",
    "时空衣": "Temporalis",
    "時空衣": "Temporalis",
    "卡兰德之触": "Kalandra's Touch",
    "卡蘭德之觸": "Kalandra's Touch",
    "莫里奥": "Morior Invictus",
    "莫里奧": "Morior Invictus",
    "不败亡者": "Morior Invictus",
    "华服": "Morior Invictus",
    "斯瓦林": "Svalinn",
    "丝袜林": "Svalinn",
    "阿兹里的威权": "Atziri's Rule",
    "镜子杖": "Atziri's Rule",
    "三条龙": "The Three Dragons",
    "三龙头": "The Three Dragons",
    "寡妇雹": "Widowhail",
    "寡妇弓": "Widowhail",
    "猎首": "Headhunter",
    "獵首": "Headhunter",
    "法师之血": "Mageblood",
    "法血": "Mageblood",
    "魔血": "Mageblood",
    "暴击施放": "Cast on Critical",
    "暴击时施放": "Cast on Critical",
    "暴擊時施放": "Cast on Critical",
    "元素异常状态时施放": "Cast on Elemental Ailment",
    "法术图腾": "Spell Totem",
    "大法师": "Archmage",
    "大法師": "Archmage",
    "永恒狂怒": "Eternal Rage",
    "盛怒": "Berserk",
    "魔力残片": "Mana Remnants",
    "魔力殘片": "Mana Remnants",
    "冰凇": "Verglas",
    "雨凇": "Verglas",
    "达拉的渴望": "Dialla's Desire",
    "折射之镜": "Mirror of Refraction",
    "崩雷鸣": "Falling Thunder",
    "霹雳闪": "Falling Thunder",
    "旋风": "Twister",
    "回旋挥斩": "Whirling Slash",
    "回旋斩": "Whirling Slash",
    "寒冰弹": "Frostbolt",
    "冰墙": "Frost Wall",
    "冰霜射击": "Ice Shot",
    "冰射": "Ice Shot",
    "风暴呼唤箭矢": "Stormcaller Arrow",
    "唤雷箭": "Stormcaller Arrow",
    "烈焰爆破": "Flameblast",
    "尖刺战吼": "Earthshatter",
    "阴森之柱": "Grim Pillars",
    "恐怖之柱": "Grim Pillars",
    "攻城炮台": "Artillery Ballista",
    "迫击炮": "Artillery Ballista",
    "闪电箭": "Lightning Arrow",
    "閃電箭": "Lightning Arrow",
    "电球": "Spark",
    "電球": "Spark",
    "火花": "Spark",
    "彗星": "Comet",
    "电弧": "Arc",
    "電弧": "Arc",
    "冰霜炸弹": "Frost Bomb",
    "冰霜炸彈": "Frost Bomb",
    "幽灵舞步": "Ghost Dance",
    "鬼舞": "Ghost Dance",
    # --- Currencies, Crafting Levers & Atlas ---
    "神圣石": "Divine Orb",
    "神聖石": "Divine Orb",
    "崇高石": "Exalted Orb",
    "混沌石": "Chaos Orb",
    "机会石": "Orb of Chance",
    "機會石": "Orb of Chance",
    "富豪石": "Regal Orb",
    "瓦尔宝珠": "Vaal Orb",
    "瓦爾寶珠": "Vaal Orb",
    "破裂石": "Fracturing Orb",
    "破裂宝珠": "Fracturing Orb",
    "破裂寶珠": "Fracturing Orb",
    "分裂石": "Fracturing Orb",
    "剥离石": "Orb of Annulment",
    "剝離石": "Orb of Annulment",
    "完美精华": "Perfect Essence",
    "完美精華": "Perfect Essence",
    "预兆": "Omen",
    "預兆": "Omen",
    "同质化": "Homogenising",
    "同質化": "Homogenising",
    "重铸": "Recombinator",
    "重鑄": "Recombinator",
    "亵渎": "Desecration",
    "褻瀆": "Desecration",
    "引路石": "Waystone",
    "先驱石板": "Precursor Tablet",
    "先驅石板": "Precursor Tablet",
    "裂隙碑牌": "Breach Tablet",
    "炸坟碑牌": "Expedition Tablet",
    "祭坛碑牌": "Ritual Tablet",
    "迷雾碑牌": "Delirium Tablet",
    "碑牌": "Tablet",
    "石板": "Tablet",
    "丝克玛试炼": "Trial of the Sekhema",
    "絲克瑪試煉": "Trial of the Sekhema",
    "丝克玛": "Sekhema",
    "絲克瑪": "Sekhema",
    "混沌试炼": "Trial of Chaos",
    "混沌試煉": "Trial of Chaos",
    "巨灵之币": "Djinn Barya",
    "巨靈之幣": "Djinn Barya",
    "国王的觐见": "An Audience with the King",
    "國王的覲見": "An Audience with the King",
    "无名之仪": "Rite of the Nameless",
    "無名之儀": "Rite of the Nameless",
    "先祖秘藏": "Expedition",
    "炸坟": "Expedition",
    "裂隙石": "Breachstone",
    "裂隙": "Breach",
    "迷雾": "Delirium",
    "譫妄": "Delirium",
    "祭坛": "Ritual",
    "圣物": "Relic",
    "聖物": "Relic",
    "维里西姆": "Verisium",
    "維里西姆": "Verisium",
    "符文": "Rune",
    "灵魂核心": "Soul Core",
    "靈魂核心": "Soul Core",
    "法术技能等级": "Spell Skills",
    "法術技能等級": "Spell Skills",
    "闪电法术技能": "Lightning Spell Skills",
    "閃電法術技能": "Lightning Spell Skills",
    "施法速度": "Cast Speed",
    "法术伤害": "Spell Damage",
    "法術傷害": "Spell Damage",
    # --- High-Frequency Community Uniques, Jewels & Skill Nicknames ---
    "不朽恨意": "Undying Hate",
    "不朽之恨": "Undying Hate",
    "从无到有": "From Nothing",
    "无根之源": "From Nothing",
    "英雄的悲歌": "Heroic Tragedy",
    "独创": "Ingenuity",
    "智行之手": "Hand of Wisdom and Action",
    "手艺": "Hand of Wisdom and Action",
    "阿兹里的蔑视": "Atziri's Disdain",
    "黑焰": "Blackflame",
    "空明之掌": "Hollow Palm Technique",
    "冰击": "Ice Strike",
    "冰霜打击": "Ice Strike",
    "风暴之钟": "Tempest Bell",
    "充能长杖": "Charged Staff",
    "震波图腾": "Shockwave Totem",
    "电捷": "Herald of Thunder",
    "冰捷": "Herald of Ice",
    "火捷": "Herald of Ash",
    "元素异常时施放": "Cast on Elemental Ailment",
    "感电时施放": "Cast on Shock",
    "冻结时施放": "Cast on Freeze",
    "点燃时施放": "Cast on Ignite",
    "闪避时施放": "Cast on Dodge",
}

_SORTED_ZH_TERMS: tuple[tuple[str, str], ...] = tuple(
    sorted(ZH_TO_EN_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True)
)

_ZH_ITEM_CLASS_MAP: dict[str, str] = {
    "法杖": "Wands",
    "法器": "Foci",
    "聚能器": "Foci",
    "弓": "Bows",
    "弩": "Crossbows",
    "細杖": "Quarterstaves",
    "细杖": "Quarterstaves",
    "長杖": "Staves",
    "长杖": "Staves",
    "權杖": "Sceptres",
    "权杖": "Sceptres",
    "胸甲": "Body Armours",
    "護甲": "Body Armours",
    "頭部": "Helmets",
    "头盔": "Helmets",
    "手套": "Gloves",
    "鞋子": "Boots",
    "靴子": "Boots",
    "腰帶": "Belts",
    "腰带": "Belts",
    "戒指": "Rings",
    "護身符": "Amulets",
    "项链": "Amulets",
    "項鍊": "Amulets",
    "盾牌": "Shields",
    "箭袋": "Quivers",
    "珠寶": "Jewels",
    "珠宝": "Jewels",
    "引路石": "Waystones",
    "碑牌": "Tablets",
    "先驱石板": "Tablets",
    "先驅石板": "Tablets",
    "石板": "Tablets",
    "圣物": "Relics",
    "聖物": "Relics",
    "可堆叠通货": "Stackable Currency",
    "可堆疊通貨": "Stackable Currency",
    "通貨": "Stackable Currency",
    "通货": "Stackable Currency",
    "技能寶石": "Skill Gems",
    "技能宝石": "Skill Gems",
    "精魂寶石": "Spirit Gems",
    "精魂宝石": "Spirit Gems",
    "輔助寶石": "Support Gems",
    "辅助宝石": "Support Gems",
}

_ZH_RARITY_MAP: dict[str, str] = {
    "普通": "Normal",
    "魔法": "Magic",
    "稀有": "Rare",
    "傳奇": "Unique",
    "传奇": "Unique",
    "暗金": "Unique",
    "寶石": "Gem",
    "宝石": "Gem",
    "通貨": "Currency",
    "通货": "Currency",
}


def contains_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


class SocketedItemTextRequired(ValueError):
    def __init__(self, name: str, count: int) -> None:
        self.item_name = name
        self.socket_count = count
        super().__init__(
            f"已记下「{name}」和 {count} 孔。请在游戏里对物品按 Ctrl+C，把完整物品文字贴过来。"
        )


def require_text_for_socket_query(query: str, *, knowledge_lookup: bool = False) -> None:
    """Preserve the socket constraint when the player's nickname has no verified item identity."""
    count = r"(?P<count>[1-6一二三四五六])\s*[孔洞槽]"
    name = r"(?P<name>[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9·]*)"
    query = query.strip()
    match = re.fullmatch(count + r"\s*(?:的\s*)?" + name, query) or re.fullmatch(
        name + r"\s*" + count, query
    )
    if match:
        if knowledge_lookup and translate_zh_query(match["name"]) != match["name"]:
            return
        number = match["count"].translate(str.maketrans("一二三四五六", "123456"))
        raise SocketedItemTextRequired(match["name"], int(number))


def _is_cjk_subsequence(short: str, full: str) -> bool:
    it = iter(full)
    return all(ch in it for ch in short)


def resolve_fuzzy_zh_candidates(
    query: str, *, category: str | None = None
) -> list[tuple[str, str]]:
    """Return `(zh_label, en_canonical)` ordered-subsequence matches for CJK abbreviations."""
    q = query.strip()
    if len(q) < 2 or not contains_cjk(q):
        return []
    pool: dict[str, set[str]] = {}
    names_by_cat = build_names_zh()
    cats = (category,) if category and category in names_by_cat else tuple(names_by_cat.keys())
    for cat in cats:
        for en, zh in names_by_cat[cat].items():
            pool.setdefault(zh, set()).add(en)
    if category is None:
        for zh, en in ZH_TO_EN_ALIASES.items():
            pool.setdefault(zh, set()).add(en)

    hits: list[tuple[int, str, str]] = []
    for zh, en_set in pool.items():
        if len(en_set) != 1 or len(zh) <= len(q):
            continue
        if q in zh:
            hits.append((0, zh, next(iter(en_set))))
        elif zh[0] == q[0] and _is_cjk_subsequence(q, zh):
            hits.append((1, zh, next(iter(en_set))))
    hits.sort(key=lambda row: (row[0], len(row[1]), row[1]))
    seen_en: dict[str, str] = {}
    for _, zh, en in hits:
        seen_en.setdefault(en, zh)
    return [(zh, en) for en, zh in seen_en.items()]


def translate_zh_query(text: str) -> str:
    """Translate Chinese PoE2 terms in a user query into canonical English terms."""
    if not text or not contains_cjk(text):
        return text
    stripped = text.strip()
    exact = canonical_chinese_names().get(stripped)
    if exact:
        return exact
    out = text
    for zh, en in _SORTED_ZH_TERMS:
        if zh in out:
            out = out.replace(zh, f" {en} ")
    translated = " ".join(out.split())
    if translated == stripped:
        fuzzy = resolve_fuzzy_zh_candidates(stripped)
        if len(fuzzy) == 1:
            return fuzzy[0][1]
    return translated


def normalize_zh_item_clipboard(raw_text: str) -> str:
    """Normalize Traditional/Simplified Chinese PoE2 Ctrl+C item headers to English."""
    if not raw_text or not contains_cjk(raw_text):
        return raw_text

    out_lines: list[str] = []
    in_header = True
    for line in raw_text.splitlines():
        s = line.strip()
        if s == "--------":
            in_header = False
            out_lines.append(line)
            continue

        # Normalize key: value headers where Chinese clients insert spaces (e.g. "稀 有 度: 稀有")
        if ":" in s or "：" in s:
            raw_k, raw_v = s.replace("：", ":", 1).split(":", 1)
            compact_k = re.sub(r"\s+", "", raw_k)
            val = raw_v.strip()

            if compact_k in ("物品類別", "物品类别", "物品種類", "物品种类"):
                out_lines.append(f"Item Class: {_ZH_ITEM_CLASS_MAP.get(val, val)}")
                continue
            if compact_k == "稀有度":
                out_lines.append(f"Rarity: {_ZH_RARITY_MAP.get(val, val)}")
                continue
            if compact_k in ("物品等級", "物品等级"):
                out_lines.append(f"Item Level: {val}")
                continue
            if compact_k in ("堆疊數量", "堆叠数量"):
                out_lines.append(f"Stack Size: {val}")
                continue
            if compact_k in ("品質", "品质"):
                val = val.replace("(已強化)", "(augmented)").replace("(已强化)", "(augmented)")
                out_lines.append(f"Quality: {val}")
                continue
            if compact_k == "插槽":
                out_lines.append(f"Sockets: {val}")
                continue
            if compact_k in ("能量護盾", "能量护盾"):
                out_lines.append(f"Energy Shield: {val}")
                continue
            if compact_k in ("護甲", "护甲"):
                out_lines.append(f"Armour: {val}")
                continue
            if compact_k in ("閃避值", "闪避值", "閃避", "闪避"):
                out_lines.append(f"Evasion Rating: {val}")
                continue
            if compact_k in ("精魂", "精魄"):
                out_lines.append(f"Spirit: {val}")
                continue
            if compact_k == "需求":
                val = (
                    val.replace("等級", "Level")
                    .replace("等级", "Level")
                    .replace("力量", "Str")
                    .replace("敏捷", "Dex")
                    .replace("智慧", "Int")
                    .replace("智力", "Int")
                )
                out_lines.append(f"Requires: {val}" if val else "Requirements:")
                continue
            if compact_k in ("等級", "等级"):
                out_lines.append(f"Level: {val}")
                continue
            if compact_k == "力量":
                out_lines.append(f"Str: {val}")
                continue
            if compact_k == "敏捷":
                out_lines.append(f"Dex: {val}")
                continue
            if compact_k in ("智慧", "智力"):
                out_lines.append(f"Int: {val}")
                continue

        if s in ("已汙染", "已污染", "已腐化"):
            out_lines.append("Corrupted")
            continue
        if s in ("未鑑定", "未鉴定"):
            out_lines.append("Unidentified")
            continue

        # Translate exact known Chinese currency/unique names in the nameplate section
        if in_header and s in ZH_TO_EN_ALIASES:
            out_lines.append(ZH_TO_EN_ALIASES[s])
            continue

        # Normalize mod tags such as (破裂) / (褻瀆) / (符文) / (基底)
        norm_line = (
            line.replace("(破裂)", "(fractured)")
            .replace("（破裂）", "(fractured)")
            .replace("(褻瀆)", "(desecrated)")
            .replace("(亵渎)", "(desecrated)")
            .replace("（亵渎）", "(desecrated)")
            .replace("(符文)", "(rune)")
            .replace("（符文）", "(rune)")
            .replace("(固定詞綴)", "(implicit)")
            .replace("(基底)", "(implicit)")
            .replace("(附魔)", "(enchant)")
        )
        out_lines.append(norm_line)

    return "\n".join(out_lines)


_AUDIT_BOSSES = {
    "None": "普通敌人",
    "Boss": "普通首领",
    "Pinnacle": "巅峰首领",
    "Uber": "终极巅峰首领",
}
_AUDIT_DAMAGE = {"full_dps": "计入总伤害的技能合计", "player": "角色技能", "minion": "召唤物技能"}
_AUDIT_RESISTS = {"fire": "火焰", "cold": "冰霜", "lightning": "闪电"}
_AUDIT_SLOTS = {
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
    "Chakra": "空明之掌符文位",
    "Custom modifiers": "自定义词缀",
}
_AUDIT_CONDITIONS = {
    **_AUDIT_SLOTS,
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
_AUDIT_RISKS = {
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
_AUDIT_BOTTLENECK_BY_CODE = {
    "thin_attribute_margin": "属性余量很小，换装前核对力量、敏捷和智慧需求。",
    "low_chaos_resist": "比较候选装备时，优先检查混沌抗性。",
    "low_phys_max_hit": "调整防御后，用相同首领配置复算物理单次承伤。",
    "slow_mobility": "移动速度偏低，可检查鞋子的移动速度和位移技能。",
    "over_invested_iir": "物品稀有度投入偏高，可比较让出词缀后的伤害和防御。",
    "high_pob_inflation": "比较换装前后的收益时，使用同一套可持续配置。",
}


def _spirit_zh(set_number: int, total: int, reserved: int, free: int) -> str:
    return f"武器组 {set_number} 精魂总量 {total}，保留 {reserved}，剩余 {free:+d}。"


def format_audit_zh(audit: dict[str, Any]) -> str:
    raw, stats = audit["raw_stats"], audit["sustainable_pinnacle_stats"]
    before = _AUDIT_BOSSES.get(audit["configured_boss"], "未指定敌人")
    after = _AUDIT_BOSSES.get(audit["audited_boss"], "未指定敌人")
    raw_damage = _AUDIT_DAMAGE.get(raw["effective_dps_source"], "有效")
    damage = _AUDIT_DAMAGE.get(stats["effective_dps_source"], "有效")
    w_codes = set(audit.get("warning_codes") or ())
    b_codes = list(audit.get("bottleneck_codes") or ())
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
    if "skill_group_mismatch" in w_codes or (
        not stats["skill_group_confirmed"]
        and stats["source_skill_group"] != stats["calculated_skill_group"]
    ):
        lines.append("存档和复核选了不同的技能组。先确认你平时用哪组，再判断是否需要换装。")
    if stats["spirit_calculated"]:
        lines.append(
            _spirit_zh(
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
                _spirit_zh(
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
                f"切到武器组 {other} 后，{_AUDIT_RESISTS[key]}抗性"
                f"从 {current:.0f}% 降到 {alternate:.0f}%。"
            )
    elif "weapon_swap_same_set" in w_codes:
        lines.append("这个技能固定使用当前武器组，另一组没有独立的计算结果。")
    if (stats["spirit_calculated"] and stats["spirit_unreserved"] < 0) or (
        swap and swap["alternate_spirit_calculated"] and swap["alternate_spirit_unreserved"] < 0
    ):
        lines.append("请核对游戏里常用的武器组，以及这组实际开启的持续技能。")

    for risk in audit["hc_rip_risks"]:
        key = risk["risk_id"]
        text = _AUDIT_RISKS.get(key)
        if key.startswith("uncapped_"):
            element = _AUDIT_RESISTS[key.split("_")[1]]
            text = f"{element}抗性 {{r[metric_value]:.0f}}%，低于上限 {{r[threshold_value]:.0f}}%。"
        if text:
            level = {"critical": "严重风险", "high": "高风险", "medium": "留意", "info": "提示"}
            lines.append(f"{level[risk['severity']]} · " + text.format(s=stats, r=risk))
    if "conditional_support_padding" in w_codes:
        lines.append("部分辅助技能有触发或覆盖条件，请核对实战覆盖率。")
    if "unsustainable_speed_padding" in w_codes:
        lines.append(
            f"面板攻击或施法速度为每秒 {stats['attack_cast_speed']:.2f} 次，目前的回蓝难以维持。"
        )
    if "snapshot_drift" in w_codes:
        lines.append("复核结束时的存档校验有差异，请重新载入原始 PoB 码。")
    for code in b_codes:
        if code == "uncapped_elemental_resistances":
            names = [
                _AUDIT_RESISTS[r["risk_id"].split("_")[1]]
                for r in audit["hc_rip_risks"]
                if r["risk_id"].startswith("uncapped_")
            ]
            lines.append(f"先补足{'、'.join(names)}抗性。")
        elif code in _AUDIT_BOTTLENECK_BY_CODE:
            lines.append(_AUDIT_BOTTLENECK_BY_CODE[code])
    if "low_player_iir" in w_codes or "negative_player_iir" in w_codes:
        lines.append(f"当前装备物品稀有度 {stats['item_rarity_pct']:+.0f}%，请结合刷图目标判断。")
    if "unselected_quest_rewards" in w_codes and audit.get("unselected_quest_rewards"):
        q_cnt = len(audit["unselected_quest_rewards"])
        lines.append(
            f"导出档中有 {q_cnt} 项剧情永久奖励未勾选（如多选抗性/属性石柱），"
            "面板三抗或属性可能比游戏内偏低。"
        )
    if audit["stripped_flags"]:
        flags = audit["stripped_flags"]
        lines.append(f"复核时调整了 {len(flags)} 项战斗条件或配置。")
        for flag in flags:
            dps, ehp = flag["dps_inflation_pct"], flag["ehp_inflation_pct"]
            if dps or ehp:
                label = _AUDIT_CONDITIONS.get(flag["flag"], "其他战斗条件")
                lines.append(f"  {label}，单项伤害差 {dps:+.1f}%，有效生命差 {ehp:+.1f}%。")
    if audit["unparsed_modifiers"]:
        counts = Counter(
            _AUDIT_SLOTS.get(mod["source"], "其他部位") for mod in audit["unparsed_modifiers"]
        )
        slots = "、".join(f"{slot} {n} 条" for slot, n in counts.items())
        lines.append(f"PoB 未识别 {counts.total()} 条词缀（{slots}）。使用 --json 可查看原文。")
        if "unverified_item_resistances" in w_codes:
            lines.append(
                "抗性词缀未计入面板。请提供编年史角色链接或游戏内装备原文，核对后再补抗性。"
            )
    return "\n".join(lines)
