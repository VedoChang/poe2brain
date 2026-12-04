# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 0.5.5 Endgame Precursor Tablet Planner, Inspector & Stash Regex Compiler.

Built directly on `data/poe2_0.5.5.sqlite` (`base_items` `TowerAugmentation` and the 8
`*_Tablet` `mod_tiers` pools), reusing `compile_minimal_stash_regex` and
`parse_clipboard_item`.

In Path of Exile 2 Patch 0.5.5 (Forbidden Rites), Precursor Tablets socket directly into
the personal Map Device (up to 3 Tablet slots alongside your Waystone) — NOT into
obsolete 0.1–0.3 Lost Towers.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.waystone_regex import (
    _STANDARD_TOOLTIP_BOILERPLATE,
    POE2_STASH_REGEX_MAX_CHARS,
    CompiledStashRegex,
    _render_roll_endpoints,
    _sanitize_stat_text,
    compile_minimal_stash_regex,
)
from poe2brain.models.common import AffixSide, Poe2Model
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem
from poe2brain.trade.item_parser import parse_clipboard_item

POE2_MAP_DEVICE_MAX_TABLET_SLOTS: int = 3

TabletBudget = Literal["starter", "mid", "juice"]
TabletGoal = Literal[
    "currency",
    "breach",
    "delirium",
    "expedition",
    "ritual",
    "boss_rush",
    "abyss",
    "temple",
    "xp",
    "ssf",
]
TabletVerdict = Literal["keep", "sell_high_value", "reroll"]
TabletToolMode = Literal["plan", "inspect", "regex"]

ALL_TABLET_SLUGS: tuple[str, ...] = (
    "Abyss_Tablet",
    "Breach_Tablet",
    "Delirium_Tablet",
    "Expedition_Tablet",
    "Irradiated_Tablet",
    "Overseer_Tablet",
    "Ritual_Tablet",
    "Temple_Tablet",
)

# Canonical alias -> SQLite `base_group_slug` (`*_Tablet`).
TABLET_ALIASES: dict[str, str] = {
    # Breach
    "breach": "Breach_Tablet",
    "breach tablet": "Breach_Tablet",
    "breach precursor tablet": "Breach_Tablet",
    "breach_tablet": "Breach_Tablet",
    "xesht": "Breach_Tablet",
    "wombgift": "Breach_Tablet",
    "hiveblood": "Breach_Tablet",
    "裂隙": "Breach_Tablet",
    "裂隙碑牌": "Breach_Tablet",
    "裂隙石板": "Breach_Tablet",
    "裂痕": "Breach_Tablet",
    "裂痕碑牌": "Breach_Tablet",
    # Delirium
    "delirium": "Delirium_Tablet",
    "delirium tablet": "Delirium_Tablet",
    "delirium precursor tablet": "Delirium_Tablet",
    "delirium_tablet": "Delirium_Tablet",
    "simulacrum": "Delirium_Tablet",
    "fog": "Delirium_Tablet",
    "惊悸": "Delirium_Tablet",
    "惊悸碑牌": "Delirium_Tablet",
    "迷雾": "Delirium_Tablet",
    "迷霧": "Delirium_Tablet",
    "迷雾碑牌": "Delirium_Tablet",
    "迷霧碑牌": "Delirium_Tablet",
    "谵妄": "Delirium_Tablet",
    "譫妄": "Delirium_Tablet",
    "谵妄碑牌": "Delirium_Tablet",
    "譫妄碑牌": "Delirium_Tablet",
    # Expedition
    "expedition": "Expedition_Tablet",
    "expedition tablet": "Expedition_Tablet",
    "expedition precursor tablet": "Expedition_Tablet",
    "expedition_tablet": "Expedition_Tablet",
    "logbook": "Expedition_Tablet",
    "verisium": "Expedition_Tablet",
    "kalguur": "Expedition_Tablet",
    "探险": "Expedition_Tablet",
    "探險": "Expedition_Tablet",
    "探险碑牌": "Expedition_Tablet",
    "探險碑牌": "Expedition_Tablet",
    "炸坟": "Expedition_Tablet",
    "炸墳": "Expedition_Tablet",
    "炸坟碑牌": "Expedition_Tablet",
    "先祖秘藏": "Expedition_Tablet",
    # Ritual
    "ritual": "Ritual_Tablet",
    "ritual tablet": "Ritual_Tablet",
    "ritual precursor tablet": "Ritual_Tablet",
    "ritual_tablet": "Ritual_Tablet",
    "omen": "Ritual_Tablet",
    "wildwood": "Ritual_Tablet",
    "祭坛": "Ritual_Tablet",
    "祭壇": "Ritual_Tablet",
    "祭坛碑牌": "Ritual_Tablet",
    "祭壇碑牌": "Ritual_Tablet",
    "仪式": "Ritual_Tablet",
    "儀式": "Ritual_Tablet",
    "仪式碑牌": "Ritual_Tablet",
    "祭祀": "Ritual_Tablet",
    "祭祀碑牌": "Ritual_Tablet",
    "禁忌秘仪": "Ritual_Tablet",
    # Irradiated (Generic)
    "irradiated": "Irradiated_Tablet",
    "irradiated tablet": "Irradiated_Tablet",
    "irradiated precursor tablet": "Irradiated_Tablet",
    "irradiated_tablet": "Irradiated_Tablet",
    "generic": "Irradiated_Tablet",
    "generic tablet": "Irradiated_Tablet",
    "precursor tablet": "Irradiated_Tablet",
    "辐射": "Irradiated_Tablet",
    "輻射": "Irradiated_Tablet",
    "辐射碑牌": "Irradiated_Tablet",
    "輻射碑牌": "Irradiated_Tablet",
    "辐照": "Irradiated_Tablet",
    "輻照": "Irradiated_Tablet",
    "辐照碑牌": "Irradiated_Tablet",
    "輻照碑牌": "Irradiated_Tablet",
    "通用碑牌": "Irradiated_Tablet",
    "先驱石板": "Irradiated_Tablet",
    # Overseer (Map Boss)
    "overseer": "Overseer_Tablet",
    "overseer tablet": "Overseer_Tablet",
    "overseer precursor tablet": "Overseer_Tablet",
    "overseer_tablet": "Overseer_Tablet",
    "boss": "Overseer_Tablet",
    "map boss": "Overseer_Tablet",
    "map_boss": "Overseer_Tablet",
    "首领": "Overseer_Tablet",
    "首領": "Overseer_Tablet",
    "首领碑牌": "Overseer_Tablet",
    "监督者": "Overseer_Tablet",
    "監督者": "Overseer_Tablet",
    "监督者碑牌": "Overseer_Tablet",
    "总督": "Overseer_Tablet",
    "總督": "Overseer_Tablet",
    "总督碑牌": "Overseer_Tablet",
    "總督碑牌": "Overseer_Tablet",
    # Abyss
    "abyss": "Abyss_Tablet",
    "abyss tablet": "Abyss_Tablet",
    "abyss precursor tablet": "Abyss_Tablet",
    "abyss_tablet": "Abyss_Tablet",
    "abyssal": "Abyss_Tablet",
    "desecrated": "Abyss_Tablet",
    "深渊": "Abyss_Tablet",
    "深淵": "Abyss_Tablet",
    "深渊碑牌": "Abyss_Tablet",
    "深淵碑牌": "Abyss_Tablet",
    # Temple (Incursion / Vaal)
    "temple": "Temple_Tablet",
    "temple tablet": "Temple_Tablet",
    "temple precursor tablet": "Temple_Tablet",
    "temple_tablet": "Temple_Tablet",
    "incursion": "Temple_Tablet",
    "vaal": "Temple_Tablet",
    "vaal beacon": "Temple_Tablet",
    "atziri": "Temple_Tablet",
    "神庙": "Temple_Tablet",
    "神廟": "Temple_Tablet",
    "神庙碑牌": "Temple_Tablet",
    "神廟碑牌": "Temple_Tablet",
    "瓦尔神庙": "Temple_Tablet",
    "瓦爾神廟": "Temple_Tablet",
    "穿越": "Temple_Tablet",
}

GOAL_ALIASES: dict[str, TabletGoal] = {
    # currency
    "currency": "currency",
    "divine": "currency",
    "exalted": "currency",
    "profit": "currency",
    "farm": "currency",
    "general": "currency",
    "balanced": "currency",
    "通货": "currency",
    "通貨": "currency",
    "刷通货": "currency",
    "搬砖": "currency",
    "打金": "currency",
    "收益": "currency",
    # breach
    "breach": "breach",
    "xesht": "breach",
    "wombgift": "breach",
    "wombgifts": "breach",
    "hiveblood": "breach",
    "catalyst": "breach",
    "裂隙": "breach",
    "裂痕": "breach",
    "刷裂隙": "breach",
    # delirium
    "delirium": "delirium",
    "simulacrum": "delirium",
    "splinters": "delirium",
    "fog": "delirium",
    "emotion": "delirium",
    "emotions": "delirium",
    "迷雾": "delirium",
    "迷霧": "delirium",
    "惊悸": "delirium",
    "谵妄": "delirium",
    "譫妄": "delirium",
    "梦魇": "delirium",
    # expedition
    "expedition": "expedition",
    "logbook": "expedition",
    "logbooks": "expedition",
    "verisium": "expedition",
    "olroth": "expedition",
    "tujen": "expedition",
    "rog": "expedition",
    "探险": "expedition",
    "探險": "expedition",
    "炸坟": "expedition",
    "炸墳": "expedition",
    "先祖秘藏": "expedition",
    # ritual
    "ritual": "ritual",
    "omen": "ritual",
    "omens": "ritual",
    "wildwood": "ritual",
    "sacred bloom": "ritual",
    "nameless": "ritual",
    "祭坛": "ritual",
    "祭壇": "ritual",
    "仪式": "ritual",
    "儀式": "ritual",
    "祭祀": "ritual",
    "禁忌秘仪": "ritual",
    "圣花": "ritual",
    "荒林": "ritual",
    "预兆": "ritual",
    # boss_rush
    "boss_rush": "boss_rush",
    "boss rush": "boss_rush",
    "boss": "boss_rush",
    "bosses": "boss_rush",
    "bossing": "boss_rush",
    "overseer": "boss_rush",
    "citadel": "boss_rush",
    "arbiter": "boss_rush",
    "waystone": "boss_rush",
    "waystones": "boss_rush",
    "打boss": "boss_rush",
    "打王": "boss_rush",
    "冲王": "boss_rush",
    "速刷boss": "boss_rush",
    "刷boss": "boss_rush",
    "首领": "boss_rush",
    "监督者": "boss_rush",
    "总督": "boss_rush",
    # abyss
    "abyss": "abyss",
    "abyssal": "abyss",
    "depths": "abyss",
    "desecrated": "abyss",
    "深渊": "abyss",
    "深淵": "abyss",
    "亵渎": "abyss",
    # temple
    "temple": "temple",
    "incursion": "temple",
    "vaal": "temple",
    "atziri": "temple",
    "beacon": "temple",
    "crystal": "temple",
    "神庙": "temple",
    "神廟": "temple",
    "瓦尔": "temple",
    "瓦尔神庙": "temple",
    "穿越": "temple",
    # xp
    "xp": "xp",
    "exp": "xp",
    "experience": "xp",
    "leveling": "xp",
    "level": "xp",
    "升级": "xp",
    "升級": "xp",
    "经验": "xp",
    "經驗": "xp",
    "练级": "xp",
    "冲级": "xp",
    # ssf
    "ssf": "ssf",
    "solo": "ssf",
    "self_found": "ssf",
    "self-found": "ssf",
    "crafting": "ssf",
    "progression": "ssf",
    "自力": "ssf",
    "独狼": "ssf",
    "自制": "ssf",
    "开荒": "ssf",
    "開荒": "ssf",
}

# Bilingual search keyword translations for arbitrary `want` / `avoid` queries.
ZH_TABLET_KEYWORD_MAP: tuple[tuple[str, str], ...] = (
    ("怪物群规模", "pack size"),
    ("怪物群大小", "pack size"),
    ("怪物群", "pack size"),
    ("怪群", "pack size"),
    ("物品稀有度", "rarity of items"),
    ("怪物稀有度", "monster rarity"),
    ("稀有度", "rarity of items"),
    ("稀有怪物", "rare monsters"),
    ("稀有怪", "rare monsters"),
    ("金怪", "rare monsters"),
    ("魔法怪物", "magic monsters"),
    ("魔法怪", "magic monsters"),
    ("蓝怪", "magic monsters"),
    ("经验获取", "experience"),
    ("经验", "experience"),
    ("經驗", "experience"),
    ("金币", "gold"),
    ("金幣", "gold"),
    ("引路石", "waystones"),
    ("换界石", "waystones"),
    ("神龛", "shrine"),
    ("神龕", "shrine"),
    ("保险箱", "strongbox"),
    ("保險箱", "strongbox"),
    ("精华", "essence"),
    ("精華", "essence"),
    ("盗贼流放者", "rogue exile"),
    ("流放者", "rogue exile"),
    ("阿兹米里", "azmeri"),
    ("精灵", "azmeri"),
    ("预兆", "omen"),
    ("預兆", "omen"),
    ("贡礼", "tribute"),
    ("貢禮", "tribute"),
    ("重掷", "reroll"),
    ("重骰", "reroll"),
    ("刷新", "reroll"),
    ("延期", "defer"),
    ("延後", "defer"),
    ("探险日志", "logbooks"),
    ("日志", "logbooks"),
    ("日誌", "logbooks"),
    ("维里西姆", "verisium"),
    ("維里西姆", "verisium"),
    ("符文怪物", "runic"),
    ("符文怪", "runic"),
    ("拟像碎片", "simulacrum splinters"),
    ("梦魇碎片", "simulacrum splinters"),
    ("碎片", "simulacrum splinters"),
    ("母巢", "hiveblood"),
    ("巢血", "hiveblood"),
    ("孕礼", "wombgifts"),
    ("胎礼", "wombgifts"),
    ("亵渎", "desecrated"),
    ("褻瀆", "desecrated"),
    ("深渊深处", "abyssal depths"),
    ("深渊", "abyss"),
    ("深淵", "abyss"),
    ("瓦尔信标", "vaal beacon"),
    ("瓦尔", "vaal beacon"),
    ("水晶", "crystal"),
    ("地图首领", "map boss"),
    ("首领", "map boss"),
    ("怪物强度", "effectiveness"),
    ("效果", "effectiveness"),
    ("稀有宝箱", "rare chests"),
    ("宝箱", "chests"),
    ("随机词缀", "additional random modifiers"),
    ("额外词缀", "additional random modifiers"),
    ("召唤阵", "summoning circle"),
)

# Exact SQLite `mod_id` -> value tags for scoring, planning & inspection.
_MOD_VALUE_TAGS: dict[str, tuple[str, ...]] = {
    # Shared Prefixes (13)
    "TowerPackSizeIncrease1": ("pack_size", "density", "juice", "currency", "xp", "top_tier"),
    "TowerRarePackIncrease1": ("rare_monsters", "density", "juice", "currency", "top_tier"),
    "TowerDroppedItemRarityIncrease1": ("item_rarity", "currency", "juice", "top_tier"),
    "TowerMonsterRarityIncrease1": ("monster_rarity", "currency", "juice", "top_tier"),
    "TowerMonsterEffectiveness1": ("monster_effectiveness", "juice", "xp", "high_value"),
    "TowerExperienceGainIncrease1": ("xp", "leveling", "high_value"),
    "TowerMagicPackIncrease1": ("magic_monsters", "density", "xp", "mid_value"),
    "TowerDroppedGoldIncrease1": ("gold", "utility"),
    "TowerAdditionalEssence1": ("essence", "ssf", "extra_content", "mid_value"),
    "TowerAdditionalAzmeriWisp1": (
        "azmeri_spirit",
        "wisp",
        "currency",
        "extra_content",
        "mid_value",
    ),
    "TowerAdditionalExile1": ("rogue_exile", "extra_content", "utility"),
    "TowerRareChestCount1": ("chests", "ssf", "utility"),
    "TowerAdditionalStoneCircle": ("summoning_circle", "extra_content", "utility"),
    # Shared Suffixes (11)
    "TowerMapDroppedMapsIncrease": ("waystone_sustain", "boss_rush", "ssf", "top_tier"),
    "TowerMapAdditionalModifier": ("juice", "currency", "density", "high_value"),
    "TowerMapAdditionalUniqueMonsterModifier": ("boss_loot", "juice", "high_value"),
    "TowerAdditionalStrongbox1": ("strongbox", "ssf", "extra_content", "mid_value"),
    "TowerAdditionalShrine1": ("shrine", "xp", "speed", "extra_content", "mid_value"),
    "TowerAdditionalEssenceChance": ("essence", "extra_content_chance", "low_value"),
    "TowerAdditionalExileChance": ("rogue_exile", "extra_content_chance", "low_value"),
    "TowerAdditionalShrineChance": ("shrine", "extra_content_chance", "low_value"),
    "TowerAdditionalSpiritChance": ("azmeri_spirit", "extra_content_chance", "low_value"),
    "TowerAdditionalStrongboxChance": ("strongbox", "extra_content_chance", "low_value"),
    "TowerStoneCircleChance": ("summoning_circle", "extra_content_chance", "low_value"),
    # Breach Suffixes (7)
    "TowerBreachWombgiftQuantity": ("breach", "wombgift", "currency", "juice", "top_tier"),
    "TowerBreachHivebloodQuantity": ("breach", "hiveblood", "currency", "juice", "top_tier"),
    "TowerBreachMonsterQuantity": ("breach", "pack_size", "density", "juice", "top_tier"),
    "TowerBreachAdditionalRares": ("breach", "rare_monsters", "density", "juice", "top_tier"),
    "TowerBreachBossChance": ("breach", "boss", "jackpot", "high_value"),
    "TowerBreachWombgiftLevelChance": ("breach", "wombgift", "crafting_base", "high_value"),
    "TowerBreachRareMonsterPotency": ("breach", "monster_effectiveness", "juice", "high_value"),
    # Delirium Suffixes (9)
    "TowerDeliriumMonsterSplinterIncrease": ("delirium", "splinters", "currency", "top_tier"),
    "TowerDeliriumPackSizeIncrease": ("delirium", "pack_size", "density", "xp", "top_tier"),
    "TowerDeliriumBossChance": ("delirium", "boss", "splinters", "top_tier"),
    "TowerDeliriumDifficultyIncrease": ("delirium", "juice", "high_value"),
    "TowerDeliriumRareMonsterPause": ("delirium", "fog_sustain", "high_value"),
    "TowerDeliriumAdditionalShardsChance": ("delirium", "currency", "high_value"),
    "TowerDeliriumDoodadsIncrease": ("delirium", "density", "mid_value"),
    "TowerDeliriumFogPersistence": ("delirium", "fog_sustain", "mid_value"),
    "TowerDeliriumFogDissipationDelayNew": ("delirium", "fog_sustain", "mid_value"),
    # Expedition Suffixes (13)
    "TowerExpeditionLogbookIncrease": ("expedition", "logbook", "currency", "ssf", "top_tier"),
    "TowerExpeditionRunicMonsters": ("expedition", "runic_monsters", "logbook", "top_tier"),
    "TowerExpeditionChanceForTwinnedElites": (
        "expedition",
        "runic_monsters",
        "logbook",
        "juice",
        "top_tier",
    ),
    "TowerExpeditionIncreasedVerisium": ("expedition", "verisium", "currency", "top_tier"),
    "TowerExpeditionChanceForVerisiumRemnant": ("expedition", "verisium", "remnant", "top_tier"),
    "TowerExpedition2RunicModPassoverChance": ("expedition", "verisium", "remnant", "high_value"),
    "TowerExpeditionIncreasedMonsterRarity": (
        "expedition",
        "monster_rarity",
        "currency",
        "high_value",
    ),
    "TowerExpeditionUnearthedRares": ("expedition", "rare_monsters", "high_value"),
    "TowerExpeditionBuriedStrongboxes": ("expedition", "strongbox", "ssf", "high_value"),
    "TowerExpeditionFrozenBosses": ("expedition", "boss", "high_value"),
    "TowerExpeditionVaalRemnants": ("expedition", "vaal", "mid_value"),
    "TowerExpeditionAdditionalSentinels": ("expedition", "verisium", "mid_value"),
    "TowerExpeditionExplosionRadius": ("expedition", "qol", "mid_value"),
    # Ritual Suffixes (9)
    "TowerRitualOmenChance": ("ritual", "omen", "currency", "jackpot", "top_tier"),
    "TowerRitualAdditionalReroll": ("ritual", "reroll", "omen", "top_tier"),
    "TowerRitualTributeIncrease": ("ritual", "tribute", "top_tier"),
    "TowerRitualDeferCostIncrease": ("ritual", "defer", "high_value"),
    "TowerRitualRerollCostIncrease": ("ritual", "reroll", "high_value"),
    "TowerRitualChanceForNoCost": ("ritual", "reroll", "jackpot", "high_value"),
    "TowerRitualMagicMonsters": ("ritual", "rare_monsters", "tribute", "high_value"),
    "TowerRitualDeferSpeed": ("ritual", "defer", "mid_value"),
    "TowerRitualRareMonsters": ("ritual", "magic_monsters", "mid_value"),
    # Overseer Suffixes (8)
    "TowerMapBossQuantity": ("boss_rush", "boss_loot", "currency", "top_tier"),
    "TowerMapBossRarity": ("boss_rush", "boss_loot", "currency", "top_tier"),
    "TowerMapBossWaystoneChance": ("boss_rush", "waystone_sustain", "ssf", "top_tier"),
    "TowerMapBossExperience": ("boss_rush", "xp", "leveling", "high_value"),
    "TowerMapBossAdditionalEssence": ("boss_rush", "essence", "ssf", "high_value"),
    "TowerMapBossAdditionalSpirit": ("boss_rush", "azmeri_spirit", "wisp", "high_value"),
    "TowerMapBossAdditionalStrongbox": ("boss_rush", "strongbox", "ssf", "high_value"),
    "TowerMapBossAdditionalShrine": ("boss_rush", "shrine", "xp", "speed", "high_value"),
    # Abyss Suffixes (9)
    "TowerAbyss4AdditionalChance": ("abyss", "density", "currency", "jackpot", "top_tier"),
    "TowerAbyssAdditionalChance": ("abyss", "density", "top_tier"),
    "TowerAbyssExtraTickets": ("abyss", "desecrated", "currency", "ssf", "top_tier"),
    "TowerAbyssIncreasedRewards": ("abyss", "currency", "top_tier"),
    "TowerAbyssRareMonsterIncrease": ("abyss", "rare_monsters", "density", "top_tier"),
    "TowerAbyssDepthsChance": ("abyss", "depths", "boss", "high_value"),
    "TowerAbyssMonsterIncrease": ("abyss", "density", "xp", "high_value"),
    "TowerAbyssExtraModifiers": ("abyss", "juice", "high_value"),
    "TowerAbyssEffectivenessPerChasm": ("abyss", "monster_effectiveness", "juice", "high_value"),
    # Temple Suffixes (7)
    "TowerIncursionTokenChance": ("temple", "crystal", "currency", "top_tier"),
    "TowerIncursionBossChance": ("temple", "boss", "currency", "top_tier"),
    "TowerIncursionRareChestChance": ("temple", "chests", "currency", "top_tier"),
    "TowerIncursionPackSize": ("temple", "pack_size", "density", "top_tier"),
    "TowerIncursionExtraPacks": ("temple", "density", "high_value"),
    "TowerIncursionSecondaryEncounters": ("temple", "density", "high_value"),
    "TowerIncursionExtraPacksChance": ("temple", "density", "mid_value"),
}


@dataclass(frozen=True, slots=True)
class _RegexPresetSpec:
    name: str
    default_tablets: tuple[str, ...]
    target_mod_ids: tuple[str, ...]
    description: str


TABLET_REGEX_PRESET_SPECS: dict[str, _RegexPresetSpec] = {
    "breach_juice": _RegexPresetSpec(
        name="breach_juice",
        default_tablets=("Breach_Tablet",),
        target_mod_ids=(
            "TowerPackSizeIncrease1",
            "TowerRarePackIncrease1",
            "TowerBreachWombgiftQuantity",
            "TowerBreachHivebloodQuantity",
            "TowerBreachMonsterQuantity",
            "TowerBreachAdditionalRares",
            "TowerBreachBossChance",
        ),
        description=(
            "High-density Breach Tablet rolling: Pack Size, Rare Monsters, Wombgifts, "
            "Hiveblood, Breach Pack Size, Additional Breach Rares, and Vruun boss chance."
        ),
    ),
    "delirium_splinters": _RegexPresetSpec(
        name="delirium_splinters",
        default_tablets=("Delirium_Tablet",),
        target_mod_ids=(
            "TowerPackSizeIncrease1",
            "TowerRarePackIncrease1",
            "TowerDeliriumMonsterSplinterIncrease",
            "TowerDeliriumPackSizeIncrease",
            "TowerDeliriumBossChance",
            "TowerDeliriumRareMonsterPause",
        ),
        description=(
            "Delirium Simulacrum Splinter & reward-depth rolling: Simulacrum Splinters, "
            "Delirium Pack Size, Delirium Unique Bosses, Rare Pause timer, and Pack Size."
        ),
    ),
    "expedition_verisium": _RegexPresetSpec(
        name="expedition_verisium",
        default_tablets=("Expedition_Tablet",),
        target_mod_ids=(
            "TowerPackSizeIncrease1",
            "TowerDroppedItemRarityIncrease1",
            "TowerExpeditionLogbookIncrease",
            "TowerExpeditionIncreasedVerisium",
            "TowerExpeditionChanceForVerisiumRemnant",
            "TowerExpeditionChanceForTwinnedElites",
            "TowerExpeditionRunicMonsters",
        ),
        description=(
            "Expedition Logbook & Verisium rolling: Logbook Quantity, Verisium drops & "
            "Remnants, Duplicated Runic Monsters, Runic Markers, Pack Size, and Item Rarity."
        ),
    ),
    "ritual_nameless": _RegexPresetSpec(
        name="ritual_nameless",
        default_tablets=("Ritual_Tablet",),
        target_mod_ids=(
            "TowerRitualOmenChance",
            "TowerRitualAdditionalReroll",
            "TowerRitualTributeIncrease",
            "TowerRitualDeferCostIncrease",
            "TowerRitualRerollCostIncrease",
            "TowerRitualChanceForNoCost",
        ),
        description=(
            "Forbidden Rites Ritual Omen & Nameless jackpot rolling: Omen chance, "
            "extra Rerolls, Tribute gain, reduced Defer/Reroll costs, and free rerolls."
        ),
    ),
    "boss_irradiated": _RegexPresetSpec(
        name="boss_irradiated",
        default_tablets=("Irradiated_Tablet", "Overseer_Tablet"),
        target_mod_ids=(
            "TowerPackSizeIncrease1",
            "TowerDroppedItemRarityIncrease1",
            "TowerMapDroppedMapsIncrease",
            "TowerMapBossQuantity",
            "TowerMapBossRarity",
            "TowerMapBossWaystoneChance",
        ),
        description=(
            "Boss-rush & Irradiated Map Device rolling: Waystone Quantity, Map Boss "
            "Item Quantity/Rarity/Waystones, Pack Size, and Item Rarity."
        ),
    ),
    "abyss_farm": _RegexPresetSpec(
        name="abyss_farm",
        default_tablets=("Abyss_Tablet",),
        target_mod_ids=(
            "TowerPackSizeIncrease1",
            "TowerAbyss4AdditionalChance",
            "TowerAbyssAdditionalChance",
            "TowerAbyssExtraTickets",
            "TowerAbyssIncreasedRewards",
            "TowerAbyssDepthsChance",
            "TowerAbyssRareMonsterIncrease",
        ),
        description=(
            "Abyss Desecrated Currency & Abyssal Depths rolling: 4-Abyss Schism, "
            "+1 Abyss, Desecrated Currency, 2x Pit Rewards, Abyssal Depths, and Pack Size."
        ),
    ),
    "temple_farm": _RegexPresetSpec(
        name="temple_farm",
        default_tablets=("Temple_Tablet",),
        target_mod_ids=(
            "TowerPackSizeIncrease1",
            "TowerIncursionTokenChance",
            "TowerIncursionBossChance",
            "TowerIncursionRareChestChance",
            "TowerIncursionPackSize",
            "TowerIncursionExtraPacks",
            "TowerIncursionExtraPacksChance",
        ),
        description=(
            "Fate of the Vaal Temple Tablet rolling: Vaal Beacon Crystal chance, "
            "Beacon Unique Boss, Rare Beacon Chests, Beacon Pack Size, and Extra Packs."
        ),
    ),
}

PRESET_ALIASES: dict[str, str] = {
    "breach": "breach_juice",
    "breach_juice": "breach_juice",
    "delirium": "delirium_splinters",
    "delirium_splinters": "delirium_splinters",
    "expedition": "expedition_verisium",
    "expedition_verisium": "expedition_verisium",
    "ritual": "ritual_nameless",
    "ritual_nameless": "ritual_nameless",
    "boss": "boss_irradiated",
    "irradiated": "boss_irradiated",
    "overseer": "boss_irradiated",
    "boss_irradiated": "boss_irradiated",
    "abyss": "abyss_farm",
    "abyss_farm": "abyss_farm",
    "temple": "temple_farm",
    "vaal": "temple_farm",
    "incursion": "temple_farm",
    "temple_farm": "temple_farm",
}


class TabletModOption(Poe2Model):
    mod_id: str
    affix_side: Literal["prefix", "suffix"]
    affix_name: str
    stat_text: str
    weight: int
    roll_probability_pct: float
    value_tags: list[str] = Field(default_factory=list)


class MatchedTabletMod(Poe2Model):
    raw_text: str
    domain: str
    matched: bool
    mod_id: str | None = None
    affix_side: Literal["prefix", "suffix"] | None = None
    affix_name: str | None = None
    canonical_stat_text: str | None = None
    roll_probability_pct: float | None = None
    roll_quality_pct: float | None = None
    value_tags: list[str] = Field(default_factory=list)


class TabletClipboardEvaluation(Poe2Model):
    item_name: str
    resolved_base: str
    rarity: str
    item_level: int | None = None
    corrupted: bool = False
    can_modify: bool = True
    uses_remaining: int | None = None
    implicit_lines: list[str] = Field(default_factory=list)
    prefix_count: int = 0
    suffix_count: int = 0
    max_prefixes_for_rarity: int = 2
    max_suffixes_for_rarity: int = 2
    open_prefix_slots: int = 0
    open_suffix_slots: int = 0
    matched_mods: list[MatchedTabletMod] = Field(default_factory=list)
    unmatched_explicit_lines: list[str] = Field(default_factory=list)
    score: float
    verdict: TabletVerdict
    verdict_reasons: list[str] = Field(default_factory=list)
    action_hints: list[str] = Field(default_factory=list)


class TabletInspectReport(Poe2Model):
    patch: str = POE2_PATCH
    tablet_base: str
    base_group_slug: str
    zh_name: str | None = None
    item_class: str = "TowerAugmentation"
    drop_level: int = 65
    max_prefixes: int = 2
    max_suffixes: int = 2
    implicit_effect: str
    default_uses: int = 10
    prefix_pool_count: int
    suffix_pool_count: int
    prefix_total_weight: int
    suffix_total_weight: int
    prefixes: list[TabletModOption] = Field(default_factory=list)
    suffixes: list[TabletModOption] = Field(default_factory=list)
    excluded_corrupted_mod_count: int = 0
    item_evaluation: TabletClipboardEvaluation | None = None
    map_device_notes: list[str] = Field(default_factory=list)


class TabletSlotPlan(Poe2Model):
    slot: int
    tablet_base: str
    base_group_slug: str
    role: str
    target_rarity: Literal["Magic (1P+1S)", "Rare (2P+2S)"]
    target_prefixes: list[TabletModOption] = Field(default_factory=list)
    target_suffixes: list[TabletModOption] = Field(default_factory=list)
    any_target_prefix_probability_pct: float
    any_target_suffix_probability_pct: float
    combined_1p1s_probability_pct: float
    expected_rolls_1p1s: float | None = None
    combined_2p2s_at_least_one_each_pct: float
    slot_regex: CompiledStashRegex


class TabletPlanReport(Poe2Model):
    patch: str = POE2_PATCH
    goal: TabletGoal
    budget: TabletBudget
    requested_slots: int
    effective_slots: int
    max_map_device_slots: int = POE2_MAP_DEVICE_MAX_TABLET_SLOTS
    avoided_mechanics: list[str] = Field(default_factory=list)
    atlas_master: str
    atlas_master_nodes: list[str] = Field(default_factory=list)
    slots: list[TabletSlotPlan] = Field(default_factory=list)
    stash_regex: CompiledStashRegex
    map_device_notes: list[str] = Field(default_factory=list)
    atlas_synergy_notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TabletRegexReport(Poe2Model):
    patch: str = POE2_PATCH
    tablets: list[str] = Field(default_factory=list)
    preset: str | None = None
    want_queries: list[str] = Field(default_factory=list)
    avoid_queries: list[str] = Field(default_factory=list)
    want_regex: CompiledStashRegex
    avoid_regex: CompiledStashRegex | None = None
    combined_regex: str | None = None
    char_length: int
    within_client_limit: bool
    false_negatives: int
    false_positives: int
    matched_want_mods: list[TabletModOption] = Field(default_factory=list)
    matched_avoid_mods: list[TabletModOption] = Field(default_factory=list)
    unmatched_queries: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _TabletBaseRecord:
    base_name: str
    slug: str
    zh_name: str | None
    item_class: str
    drop_level: int
    max_prefixes: int
    max_suffixes: int
    implicit_effect: str
    default_uses: int
    prefixes: tuple[TabletModOption, ...]
    suffixes: tuple[TabletModOption, ...]
    prefix_total_weight: int
    suffix_total_weight: int
    excluded_corrupted_count: int


_USES_REMAINING_RE = re.compile(r"(?P<uses>\d+)(?:\(\d+-\d+\))?\s+uses remaining", re.I)
_TABLET_IMPLICIT_LINE_RE = re.compile(
    r"^(?:\d+(?:\(\d+-\d+\))?\s+uses remaining"
    r"|Adds .+ to a Map"
    r"|Empowers the Map Boss of a Map"
    r"|Maps contain an? .+ Encounter)$",
    re.I,
)
_ROLL_RANGE_CAPTURE_RE = re.compile(
    r"\((?P<lo>[+-]?\d+(?:\.\d+)?)\s*-\s*(?P<hi>[+-]?\d+(?:\.\d+)?)\)"
)
_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")

_PLURAL_NORMALIZATIONS: tuple[tuple[str, str], ...] = (
    ("strongboxes", "strongbox"),
    ("abysses", "abyss"),
    ("essences", "essence"),
    ("sentries", "sentry"),
    ("bosses", "boss"),
    ("spirits", "spirit"),
    ("shrines", "shrine"),
    ("exiles", "exile"),
    ("circles", "circle"),
    ("modifiers", "modifier"),
    ("monsters", "monster"),
    ("relics", "relic"),
    ("chests", "chest"),
    ("mirrors", "mirror"),
    ("times", "time"),
    ("packs", "pack"),
)


def _clean_tablet_stat_text(stat_text: str) -> str:
    sanitized = _sanitize_stat_text(stat_text)
    if not sanitized:
        return ""
    # Strip `.datc64` zero-value placeholder lines (`% increased ...` / `% reduced ...`)
    # that do not appear on actual in-game Precursor Tablet tooltips.
    kept = [ln for ln in sanitized.splitlines() if not ln.startswith("% ")]
    return "\n".join(kept) if kept else sanitized


def _value_tags_for_mod(mod_id: str, clean_text: str) -> list[str]:
    if mod_id in _MOD_VALUE_TAGS:
        return list(_MOD_VALUE_TAGS[mod_id])
    low = clean_text.lower()
    tags: list[str] = []
    if "pack size" in low:
        tags.extend(["pack_size", "density", "top_tier"])
    if "rarity of items" in low:
        tags.extend(["item_rarity", "currency", "top_tier"])
    if "rare monster" in low:
        tags.extend(["rare_monsters", "density", "high_value"])
    if "waystone" in low:
        tags.extend(["waystone_sustain", "high_value"])
    if "experience" in low:
        tags.extend(["xp", "high_value"])
    if "chance to contain" in low:
        tags.extend(["extra_content_chance", "low_value"])
    return list(dict.fromkeys(tags or ["utility"]))


def _normalize_match_text(text: str) -> str:
    norm = _ROLL_RANGE_CAPTURE_RE.sub("#", text.strip().lower())
    norm = _NUMBER_RE.sub("#", norm)
    norm = norm.replace("+#", "#")
    norm = re.sub(r"\bin your maps\b", "in map", norm)
    norm = re.sub(r"\bin maps\b", "in map", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    for plural, singular in _PLURAL_NORMALIZATIONS:
        norm = re.sub(rf"\b{plural}\b", singular, norm)
    return norm


def _coerce_str_list(value: Sequence[str] | str | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [tok.strip() for tok in re.split(r"[,;\n]+", value) if tok.strip()]
    out: list[str] = []
    for item in value:
        for tok in re.split(r"[,;\n]+", str(item)):
            cleaned = tok.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _parse_tablet_implicit(implicits_json: str) -> tuple[str, int]:
    try:
        entries = json.loads(implicits_json)
    except (TypeError, ValueError):
        entries = []
    effect_lines: list[str] = []
    default_uses = 10
    for entry in entries:
        for raw_ln in str(entry).splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            m_uses = _USES_REMAINING_RE.search(ln)
            if m_uses:
                default_uses = int(m_uses.group("uses"))
            else:
                effect_lines.append(ln)
    return (" / ".join(effect_lines) if effect_lines else "Modifies a Map", default_uses)


def _load_tablet_catalog(db: GamedataDB) -> dict[str, _TabletBaseRecord]:
    base_rows = db.query_all(
        """
        SELECT name, item_class, poe2db_slug, drop_level, max_prefixes, max_suffixes, implicits_json
        FROM base_items
        WHERE item_class = 'TowerAugmentation' AND is_live_poe2 = 1
        ORDER BY poe2db_slug
        """
    )
    zh_rows = db.query_all(
        """
        SELECT en_name, locale, zh_name
        FROM entity_names
        WHERE category = 'base_item' AND en_name LIKE '%Tablet%'
        ORDER BY CASE locale WHEN 'zh-CN' THEN 0 WHEN 'zh-TW' THEN 1 ELSE 2 END
        """
    )
    zh_by_en: dict[str, str] = {}
    for r in zh_rows:
        en = str(r["en_name"])
        if en not in zh_by_en:
            zh_by_en[en] = str(r["zh_name"])

    mod_rows = db.query_all(
        """
        SELECT base_group_slug, source_pool, affix_side, mod_id, affix_name, weight, stat_text
        FROM mod_tiers
        WHERE base_group_slug LIKE '%_Tablet' AND stat_text != ''
        ORDER BY base_group_slug, affix_side, mod_id
        """
    )
    grouped_mods: dict[str, dict[str, list[dict[str, object]]]] = {}
    excluded_counts: dict[str, int] = {}
    for r in mod_rows:
        slug = str(r["base_group_slug"])
        side = str(r["affix_side"])
        pool = str(r["source_pool"])
        if side not in ("prefix", "suffix") or pool == "corruption_upgrade":
            excluded_counts[slug] = excluded_counts.get(slug, 0) + 1
            continue
        clean_txt = _clean_tablet_stat_text(str(r["stat_text"]))
        if not clean_txt:
            continue
        grouped_mods.setdefault(slug, {"prefix": [], "suffix": []})[side].append(
            {
                "mod_id": str(r["mod_id"]),
                "affix_side": side,
                "affix_name": str(r["affix_name"] or r["mod_id"]).strip(),
                "stat_text": clean_txt,
                "weight": int(r["weight"]),
            }
        )

    catalog: dict[str, _TabletBaseRecord] = {}
    for br in base_rows:
        slug = str(br["poe2db_slug"] or "")
        if not slug:
            continue
        name = str(br["name"])
        raw_p = grouped_mods.get(slug, {}).get("prefix", [])
        raw_s = grouped_mods.get(slug, {}).get("suffix", [])
        p_total = sum(int(m["weight"]) for m in raw_p)
        s_total = sum(int(m["weight"]) for m in raw_s)

        prefixes = tuple(
            TabletModOption(
                mod_id=str(m["mod_id"]),
                affix_side="prefix",
                affix_name=str(m["affix_name"]),
                stat_text=str(m["stat_text"]),
                weight=int(m["weight"]),
                roll_probability_pct=(
                    round(100.0 * int(m["weight"]) / p_total, 4) if p_total > 0 else 0.0
                ),
                value_tags=_value_tags_for_mod(str(m["mod_id"]), str(m["stat_text"])),
            )
            for m in raw_p
        )
        suffixes = tuple(
            TabletModOption(
                mod_id=str(m["mod_id"]),
                affix_side="suffix",
                affix_name=str(m["affix_name"]),
                stat_text=str(m["stat_text"]),
                weight=int(m["weight"]),
                roll_probability_pct=(
                    round(100.0 * int(m["weight"]) / s_total, 4) if s_total > 0 else 0.0
                ),
                value_tags=_value_tags_for_mod(str(m["mod_id"]), str(m["stat_text"])),
            )
            for m in raw_s
        )
        implicit_effect, default_uses = _parse_tablet_implicit(str(br["implicits_json"] or "[]"))
        catalog[slug] = _TabletBaseRecord(
            base_name=name,
            slug=slug,
            zh_name=zh_by_en.get(name),
            item_class=str(br["item_class"]),
            drop_level=int(br["drop_level"]),
            max_prefixes=int(br["max_prefixes"]),
            max_suffixes=int(br["max_suffixes"]),
            implicit_effect=implicit_effect,
            default_uses=default_uses,
            prefixes=prefixes,
            suffixes=suffixes,
            prefix_total_weight=p_total,
            suffix_total_weight=s_total,
            excluded_corrupted_count=excluded_counts.get(slug, 0),
        )
    return catalog


def resolve_tablet_slug(query: str, catalog: dict[str, _TabletBaseRecord] | None = None) -> str:
    """Resolve an EN/ZH tablet name or alias to its canonical SQLite `*_Tablet` slug."""
    raw = query.strip()
    if not raw:
        raise ValueError("Empty tablet name. Expected one of: " + ", ".join(ALL_TABLET_SLUGS))

    low = raw.lower()
    norm = re.sub(r"[\s_-]+", " ", low).strip()
    compact = norm.replace(" ", "")

    for cand in (raw, low, norm, norm.replace(" ", "_")):
        if cand in TABLET_ALIASES:
            return TABLET_ALIASES[cand]

    if catalog:
        for slug, rec in catalog.items():
            if low in (slug.lower(), rec.base_name.lower()):
                return slug
            if rec.zh_name and raw == rec.zh_name:
                return slug

    # Substring match (longest alias first) for Magic/Rare names like
    # "Surpassing Expedition Precursor Tablet of the Verisium"
    for alias, slug in sorted(TABLET_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True):
        if alias in ("precursor tablet", "generic", "generic tablet"):
            continue
        if alias in low or alias in norm or alias.replace(" ", "") in compact:
            return slug

    if "precursor tablet" in norm or norm == "tablet":
        return "Irradiated_Tablet"

    valid = ", ".join(s.replace("_", " ") for s in ALL_TABLET_SLUGS)
    raise ValueError(f"Unknown Precursor Tablet {query!r}. Valid PoE2 0.5.5 tablets: {valid}.")


def resolve_tablet_goal(goal: str) -> TabletGoal:
    """Resolve an EN/ZH farming goal alias to a canonical `TabletGoal`."""
    raw = goal.strip()
    low = raw.lower()
    norm = re.sub(r"[\s-]+", "_", low).strip("_")
    spaced = re.sub(r"[\s_-]+", " ", low).strip()

    for cand in (raw, low, norm, spaced):
        if cand in GOAL_ALIASES:
            return GOAL_ALIASES[cand]

    for alias, canonical in sorted(GOAL_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True):
        if alias in low or alias in spaced:
            return canonical

    valid = ", ".join(sorted(set(GOAL_ALIASES.values())))
    raise ValueError(f"Unknown tablet planning goal {goal!r}. Supported goals: {valid}.")


def _translate_tablet_keyword(query: str) -> str:
    out = query.strip()
    for zh, en in ZH_TABLET_KEYWORD_MAP:
        if zh in out:
            out = out.replace(zh, f" {en} ")
    return re.sub(r"\s+", " ", out).strip()


def _extract_uses_remaining(parsed: ParsedItem, raw_text: str) -> int | None:
    for m in parsed.mods:
        hit = _USES_REMAINING_RE.search(m.raw_text)
        if hit:
            return int(hit.group("uses"))
    hit_raw = _USES_REMAINING_RE.search(raw_text)
    if hit_raw:
        return int(hit_raw.group("uses"))
    return None


def _compute_roll_quality(raw_values: Sequence[float], template_text: str) -> float | None:
    ranges = list(_ROLL_RANGE_CAPTURE_RE.finditer(template_text))
    if not ranges or not raw_values:
        return 100.0 if raw_values else None
    scores: list[float] = []
    for val, m in zip(raw_values, ranges, strict=False):
        lo = float(m.group("lo"))
        hi = float(m.group("hi"))
        if hi <= lo:
            scores.append(100.0)
        else:
            pct = 100.0 * (val - lo) / (hi - lo)
            scores.append(max(0.0, min(100.0, pct)))
    return round(sum(scores) / len(scores), 1) if scores else None


def _match_tablet_explicit_mod(
    raw_line: str,
    affix_name: str | None,
    affix_side: AffixSide | None,
    raw_values: Sequence[float],
    pool: Sequence[TabletModOption],
) -> tuple[TabletModOption | None, float | None]:
    norm_line = _normalize_match_text(raw_line)
    # 1. Exact normalized stat template match
    for opt in pool:
        if _normalize_match_text(opt.stat_text) == norm_line:
            return opt, _compute_roll_quality(raw_values, opt.stat_text)

    # 2. Substring normalized match (handles multi-line or slightly shortened phrasing)
    for opt in pool:
        norm_opt = _normalize_match_text(opt.stat_text)
        if norm_line and (norm_line in norm_opt or norm_opt in norm_line):
            return opt, _compute_roll_quality(raw_values, opt.stat_text)

    # 3. Affix name fallback (Ctrl+Alt+C advanced tooltip headers)
    if affix_name:
        an_low = affix_name.strip().lower()
        for opt in pool:
            if opt.affix_name.lower() == an_low:
                if affix_side is None or affix_side.value == opt.affix_side:
                    return opt, _compute_roll_quality(raw_values, opt.stat_text)

    return None, None


def _score_and_evaluate_clipboard(
    parsed: ParsedItem,
    raw_text: str,
    rec: _TabletBaseRecord,
    *,
    requested_mismatch_note: str | None = None,
) -> TabletClipboardEvaluation:
    full_pool: list[TabletModOption] = [*rec.prefixes, *rec.suffixes]
    uses_remaining = _extract_uses_remaining(parsed, raw_text)

    implicit_lines: list[str] = []
    matched_mods: list[MatchedTabletMod] = []
    unmatched_explicit: list[str] = []

    for mod in parsed.mods:
        line = mod.raw_text.strip()
        if not line:
            continue
        if mod.domain == ModDomain.IMPLICIT or _TABLET_IMPLICIT_LINE_RE.match(line):
            if line not in implicit_lines:
                implicit_lines.append(line)
            continue

        hit, roll_q = _match_tablet_explicit_mod(
            line,
            mod.affix_name,
            mod.affix_side,
            mod.values,
            full_pool,
        )
        if hit is not None:
            matched_mods.append(
                MatchedTabletMod(
                    raw_text=line,
                    domain=mod.domain.value,
                    matched=True,
                    mod_id=hit.mod_id,
                    affix_side=hit.affix_side,
                    affix_name=hit.affix_name,
                    canonical_stat_text=hit.stat_text,
                    roll_probability_pct=hit.roll_probability_pct,
                    roll_quality_pct=roll_q,
                    value_tags=list(hit.value_tags),
                )
            )
        else:
            unmatched_explicit.append(line)
            matched_mods.append(
                MatchedTabletMod(
                    raw_text=line,
                    domain=mod.domain.value,
                    matched=False,
                    affix_side=(
                        mod.affix_side.value
                        if mod.affix_side in (AffixSide.PREFIX, AffixSide.SUFFIX)
                        else None
                    ),
                    affix_name=mod.affix_name,
                )
            )

    prefix_count = sum(1 for m in matched_mods if m.affix_side == "prefix")
    suffix_count = sum(1 for m in matched_mods if m.affix_side == "suffix")

    if parsed.rarity == ItemRarity.NORMAL:
        max_p, max_s = 0, 0
    elif parsed.rarity == ItemRarity.MAGIC:
        max_p, max_s = 1, 1
    else:
        max_p, max_s = rec.max_prefixes, rec.max_suffixes

    open_p = max(0, max_p - prefix_count)
    open_s = max(0, max_s - suffix_count)

    # Score matched mods deterministically from SQLite value_tags + roll percentile.
    score = 0.0
    top_tier_count = 0
    high_value_count = 0
    mechanic_top_suffix = False
    strong_prefix = False
    low_value_only = True

    mechanic_tag = rec.slug.replace("_Tablet", "").lower()
    if mechanic_tag == "overseer":
        mechanic_tag = "boss_rush"
    elif mechanic_tag == "irradiated":
        mechanic_tag = "waystone_sustain"

    for mm in matched_mods:
        if not mm.matched:
            continue
        tags = set(mm.value_tags)
        rq_frac = (mm.roll_quality_pct / 100.0) if mm.roll_quality_pct is not None else 0.5
        if "top_tier" in tags:
            score += 30.0 + 5.0 * rq_frac
            top_tier_count += 1
            low_value_only = False
            if mm.affix_side == "prefix":
                strong_prefix = True
            if mm.affix_side == "suffix" and mechanic_tag in tags:
                mechanic_top_suffix = True
        elif "high_value" in tags:
            score += 20.0 + 4.0 * rq_frac
            high_value_count += 1
            low_value_only = False
            if mm.affix_side == "prefix":
                strong_prefix = True
        elif "mid_value" in tags:
            score += 12.0 + 2.0 * rq_frac
            low_value_only = False
        elif "low_value" in tags:
            score += 4.0
        else:
            score += 9.0
            low_value_only = False

    if strong_prefix and mechanic_top_suffix:
        score += 12.0
    if top_tier_count >= 3:
        score += 8.0
    if uses_remaining is not None and uses_remaining <= 3:
        score -= 10.0

    score = round(max(0.0, min(100.0, score)), 1)

    verdict_reasons: list[str] = []
    action_hints: list[str] = []
    if requested_mismatch_note:
        verdict_reasons.append(requested_mismatch_note)

    if uses_remaining is not None and uses_remaining <= 3:
        verdict_reasons.append(
            f"Only {uses_remaining} use(s) remaining — reduced resale liquidity; "
            "better to self-run."
        )

    is_depleted = uses_remaining is not None and uses_remaining <= 3
    if (
        score >= 70.0 or (strong_prefix and mechanic_top_suffix and top_tier_count >= 2)
    ) and not is_depleted:
        verdict: TabletVerdict = "sell_high_value"
        verdict_reasons.append(
            f"High-synergy {rec.base_name} ({top_tier_count} top-tier mod(s), "
            f"{high_value_count} high-value mod(s), score {score}/100) — premium trade or "
            "flagship T15/T16 Map Device juicing piece."
        )
    elif score >= 34.0 or (top_tier_count >= 1 and not low_value_only):
        verdict = "keep"
        verdict_reasons.append(
            f"Playable {rec.base_name} ({top_tier_count} top-tier, {high_value_count} high-value "
            f"mod(s), score {score}/100) — worth running in the Map Device."
        )
    else:
        verdict = "reroll"
        if not matched_mods:
            verdict_reasons.append(
                f"No explicit modifiers present ({parsed.rarity.value.title()} {rec.base_name}) "
                "— craft before slotting into the Map Device."
            )
        else:
            verdict_reasons.append(
                f"Low-value modifier roll (score {score}/100) — lacks top-tier Pack Size / "
                "Rarity / mechanic-specific multipliers."
            )

    can_modify = not parsed.corrupted
    if parsed.corrupted:
        action_hints.append(
            "Tablet is Corrupted — affix slots are locked "
            "(cannot Augment, Regal, Exalt, or reroll)."
        )
    elif parsed.rarity == ItemRarity.NORMAL:
        action_hints.append(
            "Normal (0 mods): apply Orb of Transmutation + Augmentation (1P+1S) or Orb of "
            "Alchemy (up to 2P+2S Rare) before slotting."
        )
    elif parsed.rarity == ItemRarity.MAGIC:
        if open_p > 0 or open_s > 0:
            missing_side = "prefix" if open_p > 0 else "suffix"
            action_hints.append(
                f"Magic tablet has an open {missing_side} slot (1P+1S cap) — slam Orb of "
                "Augmentation before running; Regal + Exalt to 2P+2S if both mods hit top-tier."
            )
        elif verdict in ("keep", "sell_high_value"):
            action_hints.append(
                "Full 1P+1S Magic tablet with strong rolls — run as-is or Regal + Exalt toward "
                "a 2P+2S Rare (optionally finish with Ancient Infuser if min-maxing)."
            )
        else:
            action_hints.append(
                "Reroll with Alteration/Augmentation or 3-to-1 at the Reforging Bench."
            )
    else:
        if open_p > 0 or open_s > 0:
            action_hints.append(
                f"Rare tablet has open affix slot(s) ({open_p}P / {open_s}S open out of "
                f"{max_p}P+{max_s}S) — slam Exalted Orb(s) if existing mods are high-value."
            )
        elif verdict == "reroll":
            action_hints.append(
                "Full 2P+2S Rare with weak rolls — Chaos-reroll, 3-to-1 Reforge, or spend on "
                "low-investment Atlas pathing maps."
            )
        else:
            action_hints.append(
                "Full 2P+2S Rare ready for the personal Map Device (up to 3 Tablets per map)."
            )

    if unmatched_explicit:
        action_hints.append(
            f"{len(unmatched_explicit)} explicit line(s) did not match {rec.slug} SQLite "
            "mod_tiers (may be legacy phrasing or corruption-specific)."
        )

    return TabletClipboardEvaluation(
        item_name=parsed.name or parsed.base_type,
        resolved_base=rec.base_name,
        rarity=parsed.rarity.value,
        item_level=parsed.item_level,
        corrupted=parsed.corrupted,
        can_modify=can_modify,
        uses_remaining=uses_remaining,
        implicit_lines=implicit_lines,
        prefix_count=prefix_count,
        suffix_count=suffix_count,
        max_prefixes_for_rarity=max_p,
        max_suffixes_for_rarity=max_s,
        open_prefix_slots=open_p,
        open_suffix_slots=open_s,
        matched_mods=matched_mods,
        unmatched_explicit_lines=unmatched_explicit,
        score=score,
        verdict=verdict,
        verdict_reasons=verdict_reasons,
        action_hints=action_hints,
    )


def inspect_tablet(
    tablet: str | None = None,
    *,
    item_text: str | None = None,
    db_path: Path | None = None,
) -> TabletInspectReport:
    """Inspect a PoE2 0.5.5 Precursor Tablet's SQLite mod pool and/or evaluate a Ctrl+C tablet."""
    if not (tablet and tablet.strip()) and not (item_text and item_text.strip()):
        raise ValueError("Provide either `tablet` (e.g. 'breach' / '裂隙') or `item_text`.")

    with GamedataDB(db_path) as db:
        catalog = _load_tablet_catalog(db)

    parsed: ParsedItem | None = None
    parsed_slug: str | None = None
    if item_text and item_text.strip():
        parsed = parse_clipboard_item(item_text)
        probe_candidates = [parsed.base_type, parsed.name or "", item_text]
        for cand in probe_candidates:
            if not cand:
                continue
            try:
                parsed_slug = resolve_tablet_slug(cand, catalog)
                break
            except ValueError:
                continue

    mismatch_note: str | None = None
    if tablet and tablet.strip():
        slug = resolve_tablet_slug(tablet, catalog)
        if parsed_slug and parsed_slug != slug:
            mismatch_note = (
                f"Clipboard item appears to be {catalog[parsed_slug].base_name}, "
                f"evaluated against requested {catalog[slug].base_name} pool."
            )
    elif parsed_slug is not None:
        slug = parsed_slug
    else:
        raise ValueError(
            "Could not infer Precursor Tablet base from `item_text`; pass `tablet` explicitly."
        )

    rec = catalog[slug]
    evaluation = (
        _score_and_evaluate_clipboard(
            parsed,
            item_text or "",
            rec,
            requested_mismatch_note=mismatch_note,
        )
        if parsed is not None
        else None
    )

    notes = [
        "PoE2 0.5.5 Map Device Rule: Socket up to 3 Precursor Tablets directly into the personal "
        "Map Device alongside your Waystone (obsolete 0.1–0.3 Lost Tower slotting is removed).",
        f"Affix Caps: Magic tablets roll up to 1P+1S; Rare tablets roll up to "
        f"{rec.max_prefixes}P+{rec.max_suffixes}S. Each Tablet starts with {rec.default_uses} "
        "uses and consumes 1 use per Map activation (1 death on a 6-mod 0-revive Waystone "
        "forfeits the map's Tablet effects).",
        "Ancient Infuser (Vaal Temple currency) unpredictably modifies & Corrupts a Tablet.",
    ]
    if slug == "Ritual_Tablet":
        notes.append(
            "Patch 0.5.5 Forbidden Rites Synergy: Slotting Ritual Tablets on Sacred Bloom "
            "Atlas clusters directly increases Viridian Wildwood Wisp density."
        )
    elif slug == "Irradiated_Tablet":
        notes.append(
            "Irradiated adds +1 Area/Monster Level (pushing T15/T16 maps to ilvl 81/82 bases) "
            f"and has the tightest suffix pool ({len(rec.suffixes)} suffixes -> "
            f"{round(100.0 / max(1, len(rec.suffixes)), 2)}% per suffix roll)."
        )

    return TabletInspectReport(
        patch=POE2_PATCH,
        tablet_base=rec.base_name,
        base_group_slug=rec.slug,
        zh_name=rec.zh_name,
        item_class=rec.item_class,
        drop_level=rec.drop_level,
        max_prefixes=rec.max_prefixes,
        max_suffixes=rec.max_suffixes,
        implicit_effect=rec.implicit_effect,
        default_uses=rec.default_uses,
        prefix_pool_count=len(rec.prefixes),
        suffix_pool_count=len(rec.suffixes),
        prefix_total_weight=rec.prefix_total_weight,
        suffix_total_weight=rec.suffix_total_weight,
        prefixes=list(rec.prefixes),
        suffixes=list(rec.suffixes),
        excluded_corrupted_mod_count=rec.excluded_corrupted_count,
        item_evaluation=evaluation,
        map_device_notes=notes,
    )


@dataclass(frozen=True, slots=True)
class _SlotBlueprint:
    slug: str
    role: str
    # (starter_ids, mid_ids, juice_ids)
    prefix_ids_by_budget: dict[TabletBudget, tuple[str, ...]]
    suffix_ids_by_budget: dict[TabletBudget, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class _GoalPlanBlueprint:
    atlas_master: str
    atlas_master_nodes: tuple[str, ...]
    slots: tuple[_SlotBlueprint, ...]
    fallback_slugs: tuple[str, ...]
    synergy_notes: tuple[str, ...]


_PREFIX_DENSITY_LOOT: dict[TabletBudget, tuple[str, ...]] = {
    "starter": (
        "TowerPackSizeIncrease1",
        "TowerRarePackIncrease1",
        "TowerDroppedItemRarityIncrease1",
        "TowerMonsterRarityIncrease1",
    ),
    "mid": (
        "TowerPackSizeIncrease1",
        "TowerRarePackIncrease1",
        "TowerDroppedItemRarityIncrease1",
    ),
    "juice": (
        "TowerPackSizeIncrease1",
        "TowerRarePackIncrease1",
    ),
}

_PREFIX_BOSS_SPEED: dict[TabletBudget, tuple[str, ...]] = {
    "starter": (
        "TowerDroppedItemRarityIncrease1",
        "TowerPackSizeIncrease1",
        "TowerRarePackIncrease1",
        "TowerMonsterRarityIncrease1",
    ),
    "mid": (
        "TowerDroppedItemRarityIncrease1",
        "TowerPackSizeIncrease1",
        "TowerMonsterRarityIncrease1",
    ),
    "juice": (
        "TowerDroppedItemRarityIncrease1",
        "TowerMonsterRarityIncrease1",
    ),
}

_PREFIX_XP: dict[TabletBudget, tuple[str, ...]] = {
    "starter": (
        "TowerExperienceGainIncrease1",
        "TowerPackSizeIncrease1",
        "TowerMagicPackIncrease1",
        "TowerRarePackIncrease1",
    ),
    "mid": (
        "TowerExperienceGainIncrease1",
        "TowerPackSizeIncrease1",
        "TowerMagicPackIncrease1",
    ),
    "juice": (
        "TowerExperienceGainIncrease1",
        "TowerPackSizeIncrease1",
    ),
}

_PREFIX_SSF: dict[TabletBudget, tuple[str, ...]] = {
    "starter": (
        "TowerPackSizeIncrease1",
        "TowerRarePackIncrease1",
        "TowerAdditionalEssence1",
        "TowerDroppedItemRarityIncrease1",
    ),
    "mid": (
        "TowerPackSizeIncrease1",
        "TowerAdditionalEssence1",
        "TowerRarePackIncrease1",
    ),
    "juice": (
        "TowerPackSizeIncrease1",
        "TowerRarePackIncrease1",
    ),
}

_DEFAULT_FALLBACK_SLOTS: dict[str, _SlotBlueprint] = {
    "Irradiated_Tablet": _SlotBlueprint(
        slug="Irradiated_Tablet",
        role="Area Level +1 (ilvl 81/82 bases) & Waystone Sustain",
        prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
        suffix_ids_by_budget={
            "starter": (
                "TowerMapDroppedMapsIncrease",
                "TowerMapAdditionalModifier",
                "TowerAdditionalStrongbox1",
            ),
            "mid": ("TowerMapDroppedMapsIncrease", "TowerMapAdditionalModifier"),
            "juice": ("TowerMapDroppedMapsIncrease", "TowerMapAdditionalModifier"),
        },
    ),
    "Breach_Tablet": _SlotBlueprint(
        slug="Breach_Tablet",
        role="Monster Density, Wombgifts & Hiveblood Multiplier",
        prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
        suffix_ids_by_budget={
            "starter": (
                "TowerBreachWombgiftQuantity",
                "TowerBreachHivebloodQuantity",
                "TowerBreachMonsterQuantity",
                "TowerBreachAdditionalRares",
            ),
            "mid": (
                "TowerBreachWombgiftQuantity",
                "TowerBreachHivebloodQuantity",
                "TowerBreachMonsterQuantity",
            ),
            "juice": ("TowerBreachWombgiftQuantity", "TowerBreachMonsterQuantity"),
        },
    ),
    "Expedition_Tablet": _SlotBlueprint(
        slug="Expedition_Tablet",
        role="Logbook Sustain & Verisium Remnant Cashflow",
        prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
        suffix_ids_by_budget={
            "starter": (
                "TowerExpeditionLogbookIncrease",
                "TowerExpeditionIncreasedVerisium",
                "TowerExpeditionRunicMonsters",
                "TowerExpeditionChanceForTwinnedElites",
            ),
            "mid": (
                "TowerExpeditionLogbookIncrease",
                "TowerExpeditionIncreasedVerisium",
                "TowerExpeditionChanceForTwinnedElites",
            ),
            "juice": (
                "TowerExpeditionLogbookIncrease",
                "TowerExpeditionChanceForTwinnedElites",
            ),
        },
    ),
    "Ritual_Tablet": _SlotBlueprint(
        slug="Ritual_Tablet",
        role="0.5.5 Forbidden Rites Omen Jackpots & Wildwood Wisp Boost",
        prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
        suffix_ids_by_budget={
            "starter": (
                "TowerRitualOmenChance",
                "TowerRitualAdditionalReroll",
                "TowerRitualTributeIncrease",
                "TowerRitualDeferCostIncrease",
            ),
            "mid": (
                "TowerRitualOmenChance",
                "TowerRitualAdditionalReroll",
                "TowerRitualTributeIncrease",
            ),
            "juice": ("TowerRitualOmenChance", "TowerRitualAdditionalReroll"),
        },
    ),
    "Delirium_Tablet": _SlotBlueprint(
        slug="Delirium_Tablet",
        role="Simulacrum Splinters & Delirium Density Scaling",
        prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
        suffix_ids_by_budget={
            "starter": (
                "TowerDeliriumMonsterSplinterIncrease",
                "TowerDeliriumPackSizeIncrease",
                "TowerDeliriumBossChance",
                "TowerDeliriumRareMonsterPause",
            ),
            "mid": (
                "TowerDeliriumMonsterSplinterIncrease",
                "TowerDeliriumPackSizeIncrease",
                "TowerDeliriumBossChance",
            ),
            "juice": (
                "TowerDeliriumMonsterSplinterIncrease",
                "TowerDeliriumPackSizeIncrease",
            ),
        },
    ),
    "Overseer_Tablet": _SlotBlueprint(
        slug="Overseer_Tablet",
        role="Map Boss Quantity/Rarity & +1 Waystone Drops",
        prefix_ids_by_budget=_PREFIX_BOSS_SPEED,
        suffix_ids_by_budget={
            "starter": (
                "TowerMapBossQuantity",
                "TowerMapBossRarity",
                "TowerMapBossWaystoneChance",
                "TowerMapDroppedMapsIncrease",
            ),
            "mid": (
                "TowerMapBossQuantity",
                "TowerMapBossRarity",
                "TowerMapBossWaystoneChance",
            ),
            "juice": ("TowerMapBossQuantity", "TowerMapBossRarity"),
        },
    ),
    "Abyss_Tablet": _SlotBlueprint(
        slug="Abyss_Tablet",
        role="Desecrated Currency & Multi-Abyss Rare Density",
        prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
        suffix_ids_by_budget={
            "starter": (
                "TowerAbyss4AdditionalChance",
                "TowerAbyssExtraTickets",
                "TowerAbyssIncreasedRewards",
                "TowerAbyssRareMonsterIncrease",
            ),
            "mid": (
                "TowerAbyss4AdditionalChance",
                "TowerAbyssExtraTickets",
                "TowerAbyssIncreasedRewards",
            ),
            "juice": ("TowerAbyss4AdditionalChance", "TowerAbyssExtraTickets"),
        },
    ),
    "Temple_Tablet": _SlotBlueprint(
        slug="Temple_Tablet",
        role="Vaal Beacon Crystals, Unique Boss & Rare Chests",
        prefix_ids_by_budget=_PREFIX_BOSS_SPEED,
        suffix_ids_by_budget={
            "starter": (
                "TowerIncursionTokenChance",
                "TowerIncursionBossChance",
                "TowerIncursionRareChestChance",
                "TowerIncursionPackSize",
            ),
            "mid": (
                "TowerIncursionTokenChance",
                "TowerIncursionBossChance",
                "TowerIncursionRareChestChance",
            ),
            "juice": ("TowerIncursionTokenChance", "TowerIncursionBossChance"),
        },
    ),
}

_GOAL_BLUEPRINTS: dict[TabletGoal, _GoalPlanBlueprint] = {
    "currency": _GoalPlanBlueprint(
        atlas_master="Hilda",
        atlas_master_nodes=("Breeding Season", "Mighty Prey", "Rare Density & Ritual/Breach nodes"),
        slots=(
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
            _DEFAULT_FALLBACK_SLOTS["Breach_Tablet"],
            _DEFAULT_FALLBACK_SLOTS["Ritual_Tablet"],
        ),
        fallback_slugs=(
            "Expedition_Tablet",
            "Abyss_Tablet",
            "Delirium_Tablet",
            "Overseer_Tablet",
            "Temple_Tablet",
        ),
        synergy_notes=(
            "Pair 100%–125% Player IIR with Pack Size + Rare Monster prefixes across all 3 Map "
            "Device tablets; Irradiated (+1 Monster Level) unlocks ilvl 81–82 bases.",
            "On Sacred Bloom Atlas clusters, Slot 3 Ritual Tablet multiplies Viridian Wildwood "
            "Wisp density on top of Breach packs.",
        ),
    ),
    "breach": _GoalPlanBlueprint(
        atlas_master="Hilda",
        atlas_master_nodes=("Breeding Season", "Breach Monster Density & Clasped Hand cluster"),
        slots=(
            _SlotBlueprint(
                slug="Breach_Tablet",
                role="Primary Breach Reward Multiplier (Wombgifts & Hiveblood)",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerBreachWombgiftQuantity",
                        "TowerBreachHivebloodQuantity",
                        "TowerBreachMonsterQuantity",
                    ),
                    "mid": ("TowerBreachWombgiftQuantity", "TowerBreachHivebloodQuantity"),
                    "juice": ("TowerBreachWombgiftQuantity", "TowerBreachHivebloodQuantity"),
                },
            ),
            _SlotBlueprint(
                slug="Breach_Tablet",
                role="Secondary Breach Density & Vruun Boss Scaling",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerBreachMonsterQuantity",
                        "TowerBreachAdditionalRares",
                        "TowerBreachBossChance",
                    ),
                    "mid": ("TowerBreachMonsterQuantity", "TowerBreachAdditionalRares"),
                    "juice": (
                        "TowerBreachMonsterQuantity",
                        "TowerBreachAdditionalRares",
                        "TowerBreachBossChance",
                    ),
                },
            ),
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
        ),
        fallback_slugs=("Overseer_Tablet", "Delirium_Tablet", "Ritual_Tablet", "Abyss_Tablet"),
        synergy_notes=(
            "Run open map layouts so Unstable Breaches expand unobstructed; high move speed "
            "(1.40x+) and screen-wide AoE maximize Rare Breach clears.",
            "Irradiated (+1 Monster Level) raises Breach Rings and Wombgift drops toward ilvl 82.",
        ),
    ),
    "delirium": _GoalPlanBlueprint(
        atlas_master="Doryani",
        atlas_master_nodes=(
            "Improved Calibration",
            "Disengaged Safeties",
            "Delirium Splinter & Emotion cluster",
        ),
        slots=(
            _DEFAULT_FALLBACK_SLOTS["Delirium_Tablet"],
            _SlotBlueprint(
                slug="Breach_Tablet",
                role="High-Density Fog Filler (pushes Delirium reward tiers fast)",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerBreachMonsterQuantity",
                        "TowerBreachAdditionalRares",
                        "TowerBreachWombgiftQuantity",
                    ),
                    "mid": ("TowerBreachMonsterQuantity", "TowerBreachAdditionalRares"),
                    "juice": ("TowerBreachMonsterQuantity", "TowerBreachAdditionalRares"),
                },
            ),
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
        ),
        fallback_slugs=("Abyss_Tablet", "Overseer_Tablet", "Ritual_Tablet", "Expedition_Tablet"),
        synergy_notes=(
            "Linear layouts maximize Delirium Fog depth; Breach spawns dense monster packs inside "
            "the Mirror timer to push Simulacrum Splinter stacks.",
            "Check 3-to-1 Reforging Bench Liquid Emotion upgrades before liquidating low emotions.",
        ),
    ),
    "expedition": _GoalPlanBlueprint(
        atlas_master="Jado",
        atlas_master_nodes=(
            "Partial Translations",
            "Long Days",
            "Expedition Logbook & Remnant cluster",
        ),
        slots=(
            _SlotBlueprint(
                slug="Expedition_Tablet",
                role="Primary Logbook Quantity & Runic Monster Duplication",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerExpeditionLogbookIncrease",
                        "TowerExpeditionRunicMonsters",
                        "TowerExpeditionChanceForTwinnedElites",
                    ),
                    "mid": (
                        "TowerExpeditionLogbookIncrease",
                        "TowerExpeditionChanceForTwinnedElites",
                    ),
                    "juice": (
                        "TowerExpeditionLogbookIncrease",
                        "TowerExpeditionChanceForTwinnedElites",
                    ),
                },
            ),
            _SlotBlueprint(
                slug="Expedition_Tablet",
                role="Secondary Verisium Remnant & Verisium Yield Stacking",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerExpeditionIncreasedVerisium",
                        "TowerExpeditionChanceForVerisiumRemnant",
                        "TowerExpedition2RunicModPassoverChance",
                    ),
                    "mid": (
                        "TowerExpeditionIncreasedVerisium",
                        "TowerExpeditionChanceForVerisiumRemnant",
                    ),
                    "juice": (
                        "TowerExpeditionIncreasedVerisium",
                        "TowerExpeditionChanceForVerisiumRemnant",
                    ),
                },
            ),
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
        ),
        fallback_slugs=("Breach_Tablet", "Overseer_Tablet", "Abyss_Tablet", "Ritual_Tablet"),
        synergy_notes=(
            "Chain explosives onto Logbook chance, Runic Monster markers, and Verisium Remnants "
            "(never blow up a Remnant granting immunity to your build's primary damage type).",
            "Irradiated (+1 Monster Level) lifts Logbook and Rog crafting base item levels.",
        ),
    ),
    "ritual": _GoalPlanBlueprint(
        atlas_master="Hilda",
        atlas_master_nodes=(
            "Breeding Season",
            "Mighty Prey",
            "Ritual Deferral & Royal Lenience cluster",
        ),
        slots=(
            _SlotBlueprint(
                slug="Ritual_Tablet",
                role="Primary Omen Odds & Extra Rerolls (+0.5.5 Wildwood Wisps)",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerRitualOmenChance",
                        "TowerRitualAdditionalReroll",
                        "TowerRitualTributeIncrease",
                    ),
                    "mid": ("TowerRitualOmenChance", "TowerRitualAdditionalReroll"),
                    "juice": ("TowerRitualOmenChance", "TowerRitualAdditionalReroll"),
                },
            ),
            _SlotBlueprint(
                slug="Ritual_Tablet",
                role="Secondary Tribute Scaling & Defer/Reroll Economy",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerRitualTributeIncrease",
                        "TowerRitualDeferCostIncrease",
                        "TowerRitualRerollCostIncrease",
                        "TowerRitualChanceForNoCost",
                    ),
                    "mid": (
                        "TowerRitualTributeIncrease",
                        "TowerRitualDeferCostIncrease",
                        "TowerRitualRerollCostIncrease",
                    ),
                    "juice": ("TowerRitualTributeIncrease", "TowerRitualDeferCostIncrease"),
                },
            ),
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
        ),
        fallback_slugs=("Breach_Tablet", "Overseer_Tablet", "Abyss_Tablet", "Expedition_Tablet"),
        synergy_notes=(
            "Patch 0.5.5 Forbidden Rites: Always apply Sacred Blooms to your Atlas cluster before "
            "running Ritual Tablets — Ritual Tablets directly multiply Viridian Wildwood Wisps.",
            "Clear the Map Boss Ritual Altar FIRST so the boss cascades into subsequent Rituals "
            "for massive Tribute totals.",
        ),
    ),
    "boss_rush": _GoalPlanBlueprint(
        atlas_master="Doryani",
        atlas_master_nodes=(
            "Disengaged Safeties",
            "Precursor Terraformer / Map Boss & Vaal Temple cluster",
        ),
        slots=(
            _DEFAULT_FALLBACK_SLOTS["Overseer_Tablet"],
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
            _DEFAULT_FALLBACK_SLOTS["Temple_Tablet"],
        ),
        fallback_slugs=("Breach_Tablet", "Expedition_Tablet", "Abyss_Tablet", "Ritual_Tablet"),
        synergy_notes=(
            "Powerful Map Bosses guarantee +1 tier Waystone progression; sprint directly to Boss "
            "and Vaal Beacons on short layouts.",
            "Player IIR does not scale guaranteed Citadel Fragments or Vaal Temple currencies — "
            "prioritize Move Speed and single-target burst DPS.",
        ),
    ),
    "abyss": _GoalPlanBlueprint(
        atlas_master="Hilda",
        atlas_master_nodes=("Breeding Season", "Mighty Prey", "Abyssal Depths & Pit density nodes"),
        slots=(
            _SlotBlueprint(
                slug="Abyss_Tablet",
                role="Primary Multi-Abyss Spawns & Desecrated Currency",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerAbyss4AdditionalChance",
                        "TowerAbyssAdditionalChance",
                        "TowerAbyssExtraTickets",
                    ),
                    "mid": ("TowerAbyss4AdditionalChance", "TowerAbyssExtraTickets"),
                    "juice": ("TowerAbyss4AdditionalChance", "TowerAbyssExtraTickets"),
                },
            ),
            _SlotBlueprint(
                slug="Abyss_Tablet",
                role="Secondary Pit Rewards, Abyssal Depths & Abyssal Rares",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerAbyssIncreasedRewards",
                        "TowerAbyssDepthsChance",
                        "TowerAbyssRareMonsterIncrease",
                    ),
                    "mid": ("TowerAbyssIncreasedRewards", "TowerAbyssDepthsChance"),
                    "juice": ("TowerAbyssIncreasedRewards", "TowerAbyssRareMonsterIncrease"),
                },
            ),
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
        ),
        fallback_slugs=("Breach_Tablet", "Overseer_Tablet", "Ritual_Tablet", "Temple_Tablet"),
        synergy_notes=(
            "Stacking Abyssal Rare Monsters and 4-Abyss Schism multiplies Desecrated Currency "
            "for high-margin crafting or Alva liquidation.",
            "Irradiated (+1 Monster Level) lifts Abyssal Depths and Desecrated base item levels.",
        ),
    ),
    "temple": _GoalPlanBlueprint(
        atlas_master="Doryani",
        atlas_master_nodes=(
            "Disengaged Safeties",
            "Precursor Terraformer / Fate of the Vaal Temple cluster",
        ),
        slots=(
            _SlotBlueprint(
                slug="Temple_Tablet",
                role="Primary Vaal Beacon Crystals & Unique Beacon Boss",
                prefix_ids_by_budget=_PREFIX_BOSS_SPEED,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerIncursionTokenChance",
                        "TowerIncursionBossChance",
                        "TowerIncursionRareChestChance",
                    ),
                    "mid": ("TowerIncursionTokenChance", "TowerIncursionBossChance"),
                    "juice": ("TowerIncursionTokenChance", "TowerIncursionBossChance"),
                },
            ),
            _SlotBlueprint(
                slug="Temple_Tablet",
                role="Secondary Rare Beacon Chests & Beacon Pack Size",
                prefix_ids_by_budget=_PREFIX_DENSITY_LOOT,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerIncursionRareChestChance",
                        "TowerIncursionPackSize",
                        "TowerIncursionExtraPacks",
                    ),
                    "mid": ("TowerIncursionRareChestChance", "TowerIncursionPackSize"),
                    "juice": ("TowerIncursionRareChestChance", "TowerIncursionPackSize"),
                },
            ),
            _DEFAULT_FALLBACK_SLOTS["Irradiated_Tablet"],
        ),
        fallback_slugs=("Overseer_Tablet", "Breach_Tablet", "Abyss_Tablet", "Expedition_Tablet"),
        synergy_notes=(
            "Vaal Beacons drop Lira Vaal Energised Crystals and feed Fate of the Vaal Temple "
            "runs for Architect's Orbs, Ancient Infusers, and Orbs of Sacrifice.",
            "Pair with Irradiated (+1 Monster Level) and fast layouts to cycle Beacons rapidly.",
        ),
    ),
    "xp": _GoalPlanBlueprint(
        atlas_master="Hilda",
        atlas_master_nodes=("Breeding Season", "Pack Size & Shrine/Magic-Monster density nodes"),
        slots=(
            _SlotBlueprint(
                slug="Irradiated_Tablet",
                role="Area Level +1 (Higher XP Curve) + Experience Prefix & Shrines",
                prefix_ids_by_budget=_PREFIX_XP,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerAdditionalShrine1",
                        "TowerMapDroppedMapsIncrease",
                    ),
                    "mid": ("TowerAdditionalShrine1", "TowerMapDroppedMapsIncrease"),
                    "juice": ("TowerAdditionalShrine1", "TowerMapDroppedMapsIncrease"),
                },
            ),
            _SlotBlueprint(
                slug="Breach_Tablet",
                role="Safe High-Density Monster Waves (Pack Size + Magic/Rare Packs)",
                prefix_ids_by_budget=_PREFIX_XP,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerBreachMonsterQuantity",
                        "TowerBreachAdditionalRares",
                        "TowerAdditionalShrine1",
                    ),
                    "mid": ("TowerBreachMonsterQuantity", "TowerAdditionalShrine1"),
                    "juice": ("TowerBreachMonsterQuantity", "TowerBreachAdditionalRares"),
                },
            ),
            _SlotBlueprint(
                slug="Overseer_Tablet",
                role="Map Boss +40–80% Experience Bonus & Extra Shrines",
                prefix_ids_by_budget=_PREFIX_XP,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerMapBossExperience",
                        "TowerMapBossAdditionalShrine",
                        "TowerAdditionalShrine1",
                    ),
                    "mid": ("TowerMapBossExperience", "TowerMapBossAdditionalShrine"),
                    "juice": ("TowerMapBossExperience", "TowerMapBossAdditionalShrine"),
                },
            ),
        ),
        fallback_slugs=("Abyss_Tablet", "Delirium_Tablet", "Expedition_Tablet", "Temple_Tablet"),
        synergy_notes=(
            "Stick to 4-mod Rare Waystones (2 revives available) when pushing Lv 95–100 — "
            "1 death on a 6-mod 0-revive Waystone wipes hours of XP and forfeits Tablet uses.",
            "Irradiated (+1 Monster Level) raises zone level to 80–82 to reduce XP penalty.",
        ),
    ),
    "ssf": _GoalPlanBlueprint(
        atlas_master="Jado",
        atlas_master_nodes=("Partial Translations", "Long Days", "Unforeseen Treats"),
        slots=(
            _SlotBlueprint(
                slug="Expedition_Tablet",
                role="Rog Self-Craft Gear, Tujen Currency & Logbook Sustain",
                prefix_ids_by_budget=_PREFIX_SSF,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerExpeditionLogbookIncrease",
                        "TowerExpeditionBuriedStrongboxes",
                        "TowerExpeditionRunicMonsters",
                    ),
                    "mid": (
                        "TowerExpeditionLogbookIncrease",
                        "TowerExpeditionBuriedStrongboxes",
                    ),
                    "juice": (
                        "TowerExpeditionLogbookIncrease",
                        "TowerExpeditionChanceForTwinnedElites",
                    ),
                },
            ),
            _SlotBlueprint(
                slug="Irradiated_Tablet",
                role="ilvl 81/82 Crafting Bases, Waystone Sustain & Essences",
                prefix_ids_by_budget=_PREFIX_SSF,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerMapDroppedMapsIncrease",
                        "TowerAdditionalStrongbox1",
                    ),
                    "mid": ("TowerMapDroppedMapsIncrease", "TowerAdditionalStrongbox1"),
                    "juice": ("TowerMapDroppedMapsIncrease", "TowerMapAdditionalModifier"),
                },
            ),
            _SlotBlueprint(
                slug="Abyss_Tablet",
                role="Desecrated Currency for Deterministic SSF Crafting",
                prefix_ids_by_budget=_PREFIX_SSF,
                suffix_ids_by_budget={
                    "starter": (
                        "TowerAbyssExtraTickets",
                        "TowerAbyssIncreasedRewards",
                        "TowerAbyssAdditionalChance",
                    ),
                    "mid": ("TowerAbyssExtraTickets", "TowerAbyssIncreasedRewards"),
                    "juice": ("TowerAbyssExtraTickets", "TowerAbyss4AdditionalChance"),
                },
            ),
        ),
        fallback_slugs=("Overseer_Tablet", "Breach_Tablet", "Ritual_Tablet", "Temple_Tablet"),
        synergy_notes=(
            "Jado boosts versatile tablet drops and Lineage gems for self-found progression.",
            "Combine Irradiated (+1 Monster Level) with Expedition (Rog) and Abyss (Desecrated "
            "Currency) to self-source ilvl 82 crafting bases and deterministic modifiers.",
        ),
    ),
}


def _prob_at_least_one_in_two_draws(
    pool: Sequence[TabletModOption],
    target_ids: set[str],
) -> float:
    """Exact probability of hitting >= 1 target in 2 weighted draws without replacement."""
    total_w = sum(m.weight for m in pool)
    if total_w <= 0 or not target_ids:
        return 0.0
    miss_mods = [m for m in pool if m.mod_id not in target_ids]
    miss_w = sum(m.weight for m in miss_mods)
    if miss_w <= 0:
        return 1.0
    if len(miss_mods) < 2:
        return 1.0
    p_both_miss = 0.0
    for m in miss_mods:
        denom_after = total_w - m.weight
        if denom_after > 0:
            p_both_miss += (m.weight / total_w) * ((miss_w - m.weight) / denom_after)
    return max(0.0, min(1.0, 1.0 - p_both_miss))


def _compile_mods_stash_regex(
    purpose: str,
    target_mods: Sequence[TabletModOption],
    all_scope_mods: Sequence[TabletModOption],
    *,
    negate: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    usage_note: str = "",
    neutral_mod_ids: set[str] | None = None,
) -> CompiledStashRegex:
    dedup_targets: dict[str, TabletModOption] = {}
    for m in target_mods:
        if m.mod_id not in dedup_targets:
            dedup_targets[m.mod_id] = m

    target_groups: list[tuple[str, list[str]]] = []
    for mod_id, m in dedup_targets.items():
        lo_s, hi_s = _render_roll_endpoints(m.stat_text)
        samples = [lo_s] if lo_s == hi_s else [lo_s, hi_s]
        target_groups.append((mod_id, samples))

    excluded_from_neg = set(dedup_targets) | (neutral_mod_ids or set())
    neg_seen: set[str] = set()
    negative_texts: list[str] = list(_STANDARD_TOOLTIP_BOILERPLATE)
    for m in all_scope_mods:
        if m.mod_id in excluded_from_neg:
            continue
        lo_s, hi_s = _render_roll_endpoints(m.stat_text)
        for s in (lo_s, hi_s):
            if s not in neg_seen:
                neg_seen.add(s)
                negative_texts.append(s)

    return compile_minimal_stash_regex(
        purpose,
        target_groups,
        negative_texts,
        negate=negate,
        max_chars=max_chars,
        usage_note=usage_note,
    )


def plan_tablets(
    goal: str = "currency",
    *,
    slots: int = POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
    budget: TabletBudget = "mid",
    avoid_mechanics: Sequence[str] | None = None,
    db_path: Path | None = None,
) -> TabletPlanReport:
    """Plan an optimal 1–3 slot PoE2 0.5.5 Map Device Precursor Tablet loadout from SQLite."""
    resolved_goal = resolve_tablet_goal(goal)
    if budget not in ("starter", "mid", "juice"):
        raise ValueError(f"Unsupported budget {budget!r}; expected 'starter', 'mid', or 'juice'.")

    warnings: list[str] = []
    effective_slots = slots
    if slots > POE2_MAP_DEVICE_MAX_TABLET_SLOTS:
        effective_slots = POE2_MAP_DEVICE_MAX_TABLET_SLOTS
        warnings.append(
            f"Requested {slots} tablet slots, clamped to {POE2_MAP_DEVICE_MAX_TABLET_SLOTS} — "
            "the PoE2 0.5.5 personal Map Device holds up to 3 Precursor Tablets alongside your "
            "Waystone (obsolete Lost Tower slotting was removed)."
        )
    elif slots < 1:
        effective_slots = 1
        warnings.append(f"Requested {slots} tablet slots, clamped to 1 (minimum 1 slot).")

    with GamedataDB(db_path) as db:
        catalog = _load_tablet_catalog(db)

    avoided_slugs: set[str] = set()
    avoided_names: list[str] = []
    for raw_av in avoid_mechanics or ():
        tok = str(raw_av).strip()
        if not tok:
            continue
        try:
            av_slug = resolve_tablet_slug(tok, catalog)
            if av_slug not in avoided_slugs:
                avoided_slugs.add(av_slug)
                avoided_names.append(catalog[av_slug].base_name)
        except ValueError:
            warnings.append(f"Ignored unrecognized avoided mechanic {tok!r}.")

    blueprint = _GOAL_BLUEPRINTS[resolved_goal]
    chosen_blueprints: list[_SlotBlueprint] = []
    for sb in blueprint.slots:
        if sb.slug not in avoided_slugs:
            chosen_blueprints.append(sb)
        else:
            warnings.append(
                f"Replaced avoided {catalog[sb.slug].base_name} from default {resolved_goal} "
                "loadout with the highest-synergy available substitute."
            )

    fallback_order = [*blueprint.fallback_slugs, *ALL_TABLET_SLUGS]
    for fb_slug in fallback_order:
        if len(chosen_blueprints) >= effective_slots:
            break
        if fb_slug in avoided_slugs:
            continue
        if any(sb.slug == fb_slug for sb in chosen_blueprints):
            continue
        chosen_blueprints.append(_DEFAULT_FALLBACK_SLOTS[fb_slug])

    # If caller avoided almost every mechanic, allow stacking remaining legal tablets.
    while len(chosen_blueprints) < effective_slots:
        legal_slug = next((s for s in ALL_TABLET_SLUGS if s not in avoided_slugs), None)
        if legal_slug is None:
            raise ValueError("Cannot plan tablets when all 8 Precursor Tablet types are avoided.")
        chosen_blueprints.append(_DEFAULT_FALLBACK_SLOTS[legal_slug])

    chosen_blueprints = chosen_blueprints[:effective_slots]

    slot_plans: list[TabletSlotPlan] = []
    planned_scope_mods: list[TabletModOption] = []
    seen_scope_slugs: set[str] = set()
    all_target_mods_ordered: list[TabletModOption] = []
    priority_target_mods: list[TabletModOption] = []

    target_rarity: Literal["Magic (1P+1S)", "Rare (2P+2S)"] = (
        "Rare (2P+2S)" if budget == "juice" else "Magic (1P+1S)"
    )

    for idx, sb in enumerate(chosen_blueprints, start=1):
        rec = catalog[sb.slug]
        if rec.slug not in seen_scope_slugs:
            seen_scope_slugs.add(rec.slug)
            planned_scope_mods.extend(rec.prefixes)
            planned_scope_mods.extend(rec.suffixes)

        p_by_id = {m.mod_id: m for m in rec.prefixes}
        s_by_id = {m.mod_id: m for m in rec.suffixes}

        want_p_ids = sb.prefix_ids_by_budget[budget]
        want_s_ids = sb.suffix_ids_by_budget[budget]

        target_prefixes = [p_by_id[mid] for mid in want_p_ids if mid in p_by_id]
        target_suffixes = [s_by_id[mid] for mid in want_s_ids if mid in s_by_id]

        # Exact single-side probabilities from SQLite weights
        p_hit_prob = (
            sum(m.weight for m in target_prefixes) / rec.prefix_total_weight
            if rec.prefix_total_weight > 0
            else 0.0
        )
        s_hit_prob = (
            sum(m.weight for m in target_suffixes) / rec.suffix_total_weight
            if rec.suffix_total_weight > 0
            else 0.0
        )
        combined_1p1s = p_hit_prob * s_hit_prob
        expected_rolls = round(1.0 / combined_1p1s, 2) if combined_1p1s > 0 else None

        p_2draw = _prob_at_least_one_in_two_draws(rec.prefixes, {m.mod_id for m in target_prefixes})
        s_2draw = _prob_at_least_one_in_two_draws(rec.suffixes, {m.mod_id for m in target_suffixes})
        combined_2p2s = p_2draw * s_2draw

        slot_rx = _compile_mods_stash_regex(
            f"tablet_slot_{idx}_{rec.slug.lower()}",
            [*target_prefixes, *target_suffixes],
            [*rec.prefixes, *rec.suffixes],
            negate=False,
            max_chars=POE2_STASH_REGEX_MAX_CHARS,
            usage_note=(
                f"Slot {idx} ({rec.base_name}): paste into Stash Search while rolling target "
                "prefixes & suffixes."
            ),
        )

        # Priority order for combined loadout regex: mechanic suffixes first, then shared prefixes
        for m in target_suffixes:
            all_target_mods_ordered.append(m)
        for m in target_prefixes:
            all_target_mods_ordered.append(m)
        if target_suffixes:
            priority_target_mods.append(target_suffixes[0])
        if target_prefixes:
            priority_target_mods.append(target_prefixes[0])

        slot_plans.append(
            TabletSlotPlan(
                slot=idx,
                tablet_base=rec.base_name,
                base_group_slug=rec.slug,
                role=sb.role,
                target_rarity=target_rarity,
                target_prefixes=target_prefixes,
                target_suffixes=target_suffixes,
                any_target_prefix_probability_pct=round(100.0 * p_hit_prob, 4),
                any_target_suffix_probability_pct=round(100.0 * s_hit_prob, 4),
                combined_1p1s_probability_pct=round(100.0 * combined_1p1s, 4),
                expected_rolls_1p1s=expected_rolls,
                combined_2p2s_at_least_one_each_pct=round(100.0 * combined_2p2s, 4),
                slot_regex=slot_rx,
            )
        )

    # Compile a combined <=50-char loadout stash_regex with 0 false negatives.
    combined_rx = _compile_mods_stash_regex(
        f"tablet_plan_{resolved_goal}",
        all_target_mods_ordered,
        planned_scope_mods,
        negate=False,
        max_chars=POE2_STASH_REGEX_MAX_CHARS,
        usage_note=(
            f"Combined {resolved_goal} ({budget}) Stash Search regex across your "
            f"{effective_slots}-slot Map Device Tablet loadout (strictly <=50 chars)."
        ),
    )
    if combined_rx.false_negatives > 0 or not combined_rx.within_client_limit:
        # Narrow cleanly to priority targets (top suffix + top prefix per slot) while
        # keeping other planned targets neutral so shared tokens (e.g. `pack size`) stay crisp.
        all_planned_ids = {m.mod_id for m in all_target_mods_ordered}
        core_mods: list[TabletModOption] = []
        seen_ids: set[str] = set()
        for cand in priority_target_mods:
            if cand.mod_id not in seen_ids:
                seen_ids.add(cand.mod_id)
                core_mods.append(cand)
        core_rx = _compile_mods_stash_regex(
            f"tablet_plan_{resolved_goal}",
            core_mods,
            planned_scope_mods,
            negate=False,
            max_chars=POE2_STASH_REGEX_MAX_CHARS,
            usage_note=(
                f"Core {resolved_goal} ({budget}) Stash Search regex fitting <=50 chars; "
                "use each slot's `slot_regex` for full per-tablet rolling."
            ),
            neutral_mod_ids=all_planned_ids,
        )
        if core_rx.within_client_limit and core_rx.false_negatives == 0:
            combined_rx = core_rx
        else:
            kept_mods: list[TabletModOption] = []
            for cand in core_mods:
                trial = [*kept_mods, cand]
                trial_rx = _compile_mods_stash_regex(
                    f"tablet_plan_{resolved_goal}",
                    trial,
                    planned_scope_mods,
                    negate=False,
                    max_chars=POE2_STASH_REGEX_MAX_CHARS,
                    usage_note=(
                        f"Core {resolved_goal} ({budget}) Stash Search regex fitting <=50 chars; "
                        "use each slot's `slot_regex` for full per-tablet rolling."
                    ),
                    neutral_mod_ids=all_planned_ids,
                )
                if trial_rx.within_client_limit and trial_rx.false_negatives == 0:
                    kept_mods = trial
                    combined_rx = trial_rx

    map_device_notes = [
        f"Socket all {effective_slots} Precursor Tablet(s) directly into the personal Map Device "
        "alongside your Waystone (PoE2 0.5.5 holds up to 3 Tablets; Lost Tower slotting is gone).",
        "Waystone Revive Rule: 4-mod Rare Waystones grant 2 revives (safe default), while 6-mod "
        "Waystones have 0 revives — a single death bricks the map and forfeits Tablet uses.",
        (
            "Budget Mode (juice): Craft 2P+2S Rare Tablets (Regal + Exalted) and consider "
            "Ancient Infuser corruption only on surplus bases."
            if budget == "juice"
            else (
                "Budget Mode (starter): Roll 1P+1S Magic Tablets with Transmutation/Augmentation "
                "for fast, cheap hits before scaling into 2P+2S Rares."
                if budget == "starter"
                else "Budget Mode (mid): Target clean 1P+1S Magic tablets first, then Regal + "
                "Exalt your best top-tier rolls to 2P+2S Rares."
            )
        ),
    ]

    return TabletPlanReport(
        patch=POE2_PATCH,
        goal=resolved_goal,
        budget=budget,
        requested_slots=slots,
        effective_slots=effective_slots,
        max_map_device_slots=POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
        avoided_mechanics=avoided_names,
        atlas_master=blueprint.atlas_master,
        atlas_master_nodes=list(blueprint.atlas_master_nodes),
        slots=slot_plans,
        stash_regex=combined_rx,
        map_device_notes=map_device_notes,
        atlas_synergy_notes=list(blueprint.synergy_notes),
        warnings=warnings,
    )


def _match_query_to_mods(
    query: str,
    scope_mods: Sequence[TabletModOption],
) -> list[TabletModOption]:
    translated = _translate_tablet_keyword(query)
    ql = translated.lower()
    raw_low = query.strip().lower()
    if not ql:
        return []

    tokens = [t for t in re.split(r"\s+", ql) if t]
    hits: list[TabletModOption] = []
    for m in scope_mods:
        hay = " ".join([m.mod_id, m.affix_name, m.stat_text, *m.value_tags]).lower()
        if ql in hay or (raw_low and raw_low in hay):
            hits.append(m)
            continue
        if len(tokens) > 1 and all(tok in hay for tok in tokens):
            hits.append(m)
    return hits


def compile_tablet_regex(
    tablets: Sequence[str] | None = None,
    *,
    want: Sequence[str] | None = None,
    avoid: Sequence[str] | None = None,
    preset: str | None = None,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    db_path: Path | None = None,
) -> TabletRegexReport:
    """Compile verified <=50-char PoE2 Stash Search regex(es) against SQLite tablet mod pools."""
    with GamedataDB(db_path) as db:
        catalog = _load_tablet_catalog(db)

    preset_spec: _RegexPresetSpec | None = None
    if preset and preset.strip():
        pkey = re.sub(r"[\s-]+", "_", preset.strip().lower())
        canonical_preset = PRESET_ALIASES.get(pkey)
        if canonical_preset is None:
            valid_p = ", ".join(sorted(TABLET_REGEX_PRESET_SPECS))
            raise ValueError(f"Unknown tablet regex preset {preset!r}. Valid presets: {valid_p}.")
        preset_spec = TABLET_REGEX_PRESET_SPECS[canonical_preset]

    resolved_slugs: list[str] = []
    if tablets:
        for t in tablets:
            if not str(t).strip():
                continue
            s = resolve_tablet_slug(str(t), catalog)
            if s not in resolved_slugs:
                resolved_slugs.append(s)
    elif preset_spec is not None:
        resolved_slugs = list(preset_spec.default_tablets)
    else:
        resolved_slugs = list(ALL_TABLET_SLUGS)

    # Deduplicated pool of all mods across selected tablets (preserving order)
    scope_by_id: dict[str, TabletModOption] = {}
    for slug in resolved_slugs:
        rec = catalog[slug]
        for m in (*rec.prefixes, *rec.suffixes):
            if m.mod_id not in scope_by_id:
                scope_by_id[m.mod_id] = m
    scope_mods = list(scope_by_id.values())

    want_queries = [q.strip() for q in (want or ()) if str(q).strip()]
    avoid_queries = [q.strip() for q in (avoid or ()) if str(q).strip()]
    unmatched_queries: list[str] = []

    matched_want: dict[str, TabletModOption] = {}
    custom_want_groups: list[tuple[str, list[str]]] = []

    if preset_spec is not None:
        for mid in preset_spec.target_mod_ids:
            if mid in scope_by_id:
                matched_want[mid] = scope_by_id[mid]

    for q in want_queries:
        hits = _match_query_to_mods(q, scope_mods)
        if hits:
            for h in hits:
                matched_want[h.mod_id] = h
        else:
            unmatched_queries.append(q)
            translated = _translate_tablet_keyword(q)
            custom_want_groups.append((q, [translated or q]))

    # If neither `preset` nor `want` was provided, default to top-tier mods in the chosen scope.
    if not matched_want and not custom_want_groups:
        top_defaults = [m for m in scope_mods if "top_tier" in m.value_tags][:5]
        for m in top_defaults:
            matched_want[m.mod_id] = m

    want_target_groups: list[tuple[str, list[str]]] = []
    for mid, m in matched_want.items():
        lo_s, hi_s = _render_roll_endpoints(m.stat_text)
        want_target_groups.append((mid, [lo_s] if lo_s == hi_s else [lo_s, hi_s]))
    want_target_groups.extend(custom_want_groups)

    want_neg_texts: list[str] = list(_STANDARD_TOOLTIP_BOILERPLATE)
    neg_seen: set[str] = set()
    for m in scope_mods:
        if m.mod_id in matched_want:
            continue
        lo_s, hi_s = _render_roll_endpoints(m.stat_text)
        for s in (lo_s, hi_s):
            if s not in neg_seen:
                neg_seen.add(s)
                want_neg_texts.append(s)

    want_rx = compile_minimal_stash_regex(
        f"tablet_want_{preset_spec.name}" if preset_spec else "tablet_want",
        want_target_groups,
        want_neg_texts,
        negate=False,
        max_chars=max_chars,
        usage_note=(
            preset_spec.description
            if preset_spec is not None
            else "Paste into PoE2 Stash Search to highlight matching Precursor Tablets."
        ),
    )

    matched_avoid: dict[str, TabletModOption] = {}
    avoid_rx: CompiledStashRegex | None = None
    if avoid_queries:
        custom_avoid_groups: list[tuple[str, list[str]]] = []
        for q in avoid_queries:
            hits = _match_query_to_mods(q, scope_mods)
            if hits:
                for h in hits:
                    matched_avoid[h.mod_id] = h
            else:
                unmatched_queries.append(q)
                translated = _translate_tablet_keyword(q)
                custom_avoid_groups.append((q, [translated or q]))

        avoid_target_groups: list[tuple[str, list[str]]] = []
        for mid, m in matched_avoid.items():
            lo_s, hi_s = _render_roll_endpoints(m.stat_text)
            avoid_target_groups.append((mid, [lo_s] if lo_s == hi_s else [lo_s, hi_s]))
        avoid_target_groups.extend(custom_avoid_groups)

        avoid_neg_texts: list[str] = list(_STANDARD_TOOLTIP_BOILERPLATE)
        av_neg_seen: set[str] = set()
        for m in scope_mods:
            if m.mod_id in matched_avoid:
                continue
            lo_s, hi_s = _render_roll_endpoints(m.stat_text)
            for s in (lo_s, hi_s):
                if s not in av_neg_seen:
                    av_neg_seen.add(s)
                    avoid_neg_texts.append(s)

        avoid_rx = compile_minimal_stash_regex(
            "tablet_avoid",
            avoid_target_groups,
            avoid_neg_texts,
            negate=True,
            max_chars=max_chars,
            usage_note=(
                'Negated PoE2 Stash Search (`!"..."`) hiding Precursor Tablets containing '
                f"avoided modifiers ({', '.join(avoid_queries)})."
            ),
        )

    combined_regex: str | None = None
    if avoid_rx is not None:
        cand_combined = f"{want_rx.regex} {avoid_rx.regex}"
        if len(cand_combined) <= max_chars:
            combined_regex = cand_combined

    within_limit = want_rx.within_client_limit and (
        avoid_rx is None or avoid_rx.within_client_limit
    )
    total_fn = want_rx.false_negatives + (avoid_rx.false_negatives if avoid_rx else 0)
    total_fp = want_rx.false_positives + (avoid_rx.false_positives if avoid_rx else 0)

    return TabletRegexReport(
        patch=POE2_PATCH,
        tablets=[catalog[s].base_name for s in resolved_slugs],
        preset=preset_spec.name if preset_spec else None,
        want_queries=want_queries,
        avoid_queries=avoid_queries,
        want_regex=want_rx,
        avoid_regex=avoid_rx,
        combined_regex=combined_regex,
        char_length=want_rx.char_length,
        within_client_limit=within_limit,
        false_negatives=total_fn,
        false_positives=total_fp,
        matched_want_mods=list(matched_want.values()),
        matched_avoid_mods=list(matched_avoid.values()),
        unmatched_queries=unmatched_queries,
    )


def run_tablet_tool(
    mode: TabletToolMode = "plan",
    *,
    goal: str = "currency",
    slots: int = POE2_MAP_DEVICE_MAX_TABLET_SLOTS,
    budget: TabletBudget = "mid",
    avoid_mechanics: Sequence[str] | str | None = None,
    tablet: str | None = None,
    item_text: str | None = None,
    tablets: Sequence[str] | str | None = None,
    want: Sequence[str] | str | None = None,
    avoid: Sequence[str] | str | None = None,
    preset: str | None = None,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    db_path: Path | None = None,
) -> TabletPlanReport | TabletInspectReport | TabletRegexReport:
    """Unified entrypoint for CLI (`poe2 wiki tablet`) and MCP (`poe2_tablet_plan`)."""
    if mode == "plan":
        return plan_tablets(
            goal=goal,
            slots=slots,
            budget=budget,
            avoid_mechanics=_coerce_str_list(avoid_mechanics) or None,
            db_path=db_path,
        )
    if mode == "inspect":
        return inspect_tablet(
            tablet=tablet,
            item_text=item_text,
            db_path=db_path,
        )
    if mode == "regex":
        return compile_tablet_regex(
            tablets=_coerce_str_list(tablets) or None,
            want=_coerce_str_list(want) or None,
            avoid=_coerce_str_list(avoid) or None,
            preset=preset,
            max_chars=max_chars,
            db_path=db_path,
        )
    raise ValueError(
        f"Unsupported tablet tool mode {mode!r}; expected 'plan', 'inspect', or 'regex'."
    )


__all__ = [
    "ALL_TABLET_SLUGS",
    "GOAL_ALIASES",
    "POE2_MAP_DEVICE_MAX_TABLET_SLOTS",
    "POE2_STASH_REGEX_MAX_CHARS",
    "PRESET_ALIASES",
    "TABLET_ALIASES",
    "TABLET_REGEX_PRESET_SPECS",
    "MatchedTabletMod",
    "TabletBudget",
    "TabletClipboardEvaluation",
    "TabletGoal",
    "TabletInspectReport",
    "TabletModOption",
    "TabletPlanReport",
    "TabletRegexReport",
    "TabletSlotPlan",
    "TabletToolMode",
    "TabletVerdict",
    "compile_tablet_regex",
    "inspect_tablet",
    "plan_tablets",
    "resolve_tablet_goal",
    "resolve_tablet_slug",
    "run_tablet_tool",
]
