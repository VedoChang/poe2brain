# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Chinese PoE2 item modifier, inline markup, and Ctrl+C clipboard normalization."""

from __future__ import annotations

import re
from itertools import combinations, product
from typing import Any

from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.i18n.slang import ZH_ITEM_CLASS_MAP, ZH_RARITY_MAP, ZH_TO_EN_ALIASES

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_TAGS_RE = re.compile(r"(?:\{[^}\n]+\})*")
_INLINE_MARKUP_RE = re.compile(r"\[(?:[^|\]]+\|)?([^\]]+)\]")
_GENDER_PREFIX_RE = re.compile(r"<<[^>]+>>")


def _nospace_templates(templates: dict[str, str]) -> dict[str, str]:
    """Index templates by their whitespace-free text (clients differ on spaces around numbers)."""
    out: dict[str, str] = {}
    clash: set[str] = set()
    for zh, en in templates.items():
        k = re.sub(r"\s+", "", zh)
        if k in out and out[k] != en:
            clash.add(k)
        out.setdefault(k, en)
    return {k: v for k, v in out.items() if k not in clash}


_NOSPACE_CACHE: dict[int, dict[str, str]] = {}


def contains_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def strip_inline_markup(text: str) -> str:
    """Strip PoE2 `[Key|Display]` inline keyword links and `<<...>>` prefixes."""
    if not text:
        return ""
    cleaned = _GENDER_PREFIX_RE.sub("", _INLINE_MARKUP_RE.sub(r"\1", text))
    return " ".join(cleaned.split())


_ZH_DMG_TYPES: dict[str, str] = {
    "物理": "Physical",
    "火焰": "Fire",
    "冰霜": "Cold",
    "冰冷": "Cold",
    "闪电": "Lightning",
    "混沌": "Chaos",
}

# Only CN client phrasings absent from official `zh_item_modifiers` templates.
_CN_CLIENT_MOD_PATTERNS: tuple[tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r"^具有 (\d+) 个咒符位$"), lambda m: f"Has {m[1]} Charm Slot"),
    (
        re.compile(r"^(回复速度|充能次数)(提高|降低) (\d+)%$"),
        lambda m: (
            f"{m[3]}% {'increased' if m[2] == '提高' else 'reduced'} "
            f"{'Recovery rate' if m[1] == '回复速度' else 'Charges'}"
        ),
    ),
    (
        re.compile(r"^(?:护符|咒符)每秒获得 (\d+(?:\.\d+)?) 次充能$"),
        lambda m: f"Charms gain {m[1]} Charges per second",
    ),
    (re.compile(r"^(\d+) 个毁面首领$"), lambda m: f"{m[1]} Broken Boss Faces"),
    (re.compile(r"^生命药剂回复总降 (\d+)%$"), lambda m: f"{m[1]}% less Life Flask Recovery"),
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
        re.compile(r"^召唤生物技能的保留效能降低 (\d+)%$"),
        lambda m: f"{m[1]}% reduced Reservation Efficiency of Minion Skills",
    ),
    (
        re.compile(r"^召唤生物获得相当于物理伤害 (\d+)% 的额外(火焰|冰霜|闪电|混沌)伤害$"),
        lambda m: f"Minions Gain {m[1]}% of Physical Damage as Extra {_ZH_DMG_TYPES[m[2]]} Damage",
    ),
    # Martial Artist — Way of the Stonefist (`石拳`) transformed glove modifiers
    (
        re.compile(r"^每有一级玩家等级，\+(\d+) 闪避值$"),
        lambda m: f"Has +{m[1]} to Evasion Rating per player level",
    ),
    (
        re.compile(r"^每有一级玩家等级，\+(\d+) (?:能量护盾上限|最大能量护盾)$"),
        lambda m: f"Has +{m[1]} to maximum Energy Shield per player level",
    ),
    (
        re.compile(r"^每有一级玩家等级，\+(\d+) 护甲值?$"),
        lambda m: f"Has +{m[1]} to Armour per player level",
    ),
    (
        re.compile(r"^全局闪避值[与和]能量护盾总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Evasion Rating and Energy Shield",
    ),
    (
        re.compile(r"^全局护甲[与和]能量护盾总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Armour and Energy Shield",
    ),
    (
        re.compile(r"^全局护甲[与和]闪避值?总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Armour and Evasion Rating",
    ),
    (
        re.compile(r"^全局护甲[、，,]闪避值?[与和]能量护盾总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Armour, Evasion and Energy Shield",
    ),
)

_ZH_INVERSE_POLARITY_SWAPS: tuple[tuple[str, str, str, str], ...] = (
    ("降低", "提高", "increased", "reduced"),
    ("总降", "总增", "more", "less"),
    # Traditional Chinese (Taiwan client) wording.
    ("減少", "增加", "increased", "reduced"),
)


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


def _translate_special_cn_line(text: str) -> str | None:
    catalog = get_locale_catalog()
    passive_map = catalog.passive_zh_to_en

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
        en_ks = passive_map.get(zh_ks) or ZH_TO_EN_ALIASES.get(zh_ks)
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
        en_notable = passive_map.get(zh_target) or ZH_TO_EN_ALIASES.get(zh_target)
        if not en_notable and raw_key and raw_key.startswith("DeliriumAnoint_"):
            en_notable = re.sub(r"(?<!^)(?=[A-Z])", " ", raw_key.removeprefix("DeliriumAnoint_"))
        if en_notable:
            return f"Allocates {en_notable}"

    # Unique jewel direct keystone grant (`[Bulwark|壁垒]`)
    m_ks_grant = re.fullmatch(r"\[([A-Za-z][A-Za-z0-9_']*)\|([^\]]+)\]", text)
    if m_ks_grant:
        zh_target = m_ks_grant[2].strip()
        en_ks = passive_map.get(zh_target) or re.sub(r"(?<!^)(?=[A-Z])", " ", m_ks_grant[1])
        if en_ks in catalog.build_names.get("passive", {}):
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
        ("命定：", "Bonded: "),
        ("命定:", "Bonded: "),
        ("範圍內核心天賦也會賦予 ", "Notable Passive Skills in Radius also grant "),
        ("範圍內小型天賦也會賦予 ", "Small Passive Skills in Radius also grant "),
        ("范围内的核心天赋同时提供 ", "Notable Passive Skills in Radius also grant "),
        ("范围内的小型天赋同时提供 ", "Small Passive Skills in Radius also grant "),
    ):
        if stripped_body.startswith(zh_prefix):
            inner = canonical_item_modifier(stripped_body[len(zh_prefix) :].strip())
            if not contains_cjk(inner):
                return tags + en_prefix + inner

    text = re.sub(r"(?<=\d)-(?=\d)", " - ", stripped_body)
    templates = get_locale_catalog().item_modifier_templates
    if text in templates:
        return tags + templates[text]
    nospace = _NOSPACE_CACHE.get(id(templates))
    if nospace is None:
        nospace = _NOSPACE_CACHE[id(templates)] = _nospace_templates(templates)

    span_variants: list[list[tuple[int, int]]] = []
    for roll in _NUMBER_RE.finditer(text):
        start, end = roll.start(), roll.end()
        if start > 0 and text[start] in "+-" and text[start - 1].isdigit():
            start += 1
        opts = [(start, end)]
        if text[start] == "+":
            opts.append((start + 1, end))
        span_variants.append(opts)

    if 1 <= len(span_variants) <= 6:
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
                    candidate = "".join(parts)
                    template = templates.get(candidate) or nospace.get(
                        re.sub(r"\s+", "", candidate)
                    )
                    if template and template.count("#") == arity:
                        matches.add(_substitute_placeholders(template, tuple(values)))
        if len(matches) == 1:
            return tags + matches.pop()

    for pattern, builder in _CN_CLIENT_MOD_PATTERNS:
        m_pat = pattern.match(text)
        if m_pat:
            return tags + str(builder(m_pat))

    # Generalized inverse-polarity fallback: when official `zh_item_modifiers` only
    # indexes the positive template (`提高`/`总增`), translate negative rolls (`降低`/`总降`).
    for zh_neg, zh_pos, en_pos, en_neg in _ZH_INVERSE_POLARITY_SWAPS:
        if zh_neg in stripped_body:
            flipped_zh = stripped_body.replace(zh_neg, zh_pos, 1)
            pos_en = canonical_item_modifier(flipped_zh)
            if not contains_cjk(pos_en) and re.search(rf"\b{en_pos}\b", pos_en, re.I):
                neg_en = re.sub(
                    rf"\b{en_pos}\b",
                    lambda m, _rep=en_neg: _rep.capitalize() if m.group(0)[0].isupper() else _rep,
                    pos_en,
                    count=1,
                    flags=re.I,
                )
                return tags + neg_en

    return line


def normalize_multiline_modifiers(text: str) -> str:
    if not text or not contains_cjk(text):
        return text
    return "\n".join(canonical_item_modifier(mod) for mod in text.split("\n"))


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
                out_lines.append(f"Item Class: {ZH_ITEM_CLASS_MAP.get(val, val)}")
                continue
            if compact_k == "稀有度":
                out_lines.append(f"Rarity: {ZH_RARITY_MAP.get(val, val)}")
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
