# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 0.5.5 Trial of the Sekhemas Relic 2D Altar Placer, Planner & SQLite Inspector."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH, get_gamedata_db_path
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.waystone_regex import (
    POE2_STASH_REGEX_MAX_CHARS,
    CompiledStashRegex,
    _render_roll_endpoints,
    _sanitize_stat_text,
    compile_minimal_stash_regex,
)
from poe2brain.models.common import Poe2Model
from poe2brain.trade.item_parser import parse_clipboard_item

POE2_HONOUR_RESISTANCE_CAP: float = 75.0
POE2_HONOUR_RESISTANCE_HARD_MAX: float = 90.0
POE2_ZAROKH_DOUBLE_UNIQUE_QUANT_BREAKPOINT: float = 120.0

ALL_RELIC_SLUGS: tuple[str, ...] = (
    "Urn_Relic",
    "Seal_Relic",
    "Amphora_Relic",
    "Tapestry_Relic",
    "Vase_Relic",
    "Coffer_Relic",
    "Incense_Relic",
)

ALTAR_PRESETS: dict[str, tuple[int, int]] = {
    "full": (6, 4),
    "floor2": (4, 4),
    "starter": (4, 3),
}

RelicGoal = Literal["honour_cap", "boss_carry", "quant_farm", "speed_run", "balanced"]
RelicSizeClass = Literal["small", "medium", "large"]
RelicToolMode = Literal["plan", "pack", "inspect"]

RELIC_GOAL_ALIASES: dict[str, RelicGoal] = {
    "honour_cap": "honour_cap",
    "honour": "honour_cap",
    "honour_res": "honour_cap",
    "honour_resistance": "honour_cap",
    "starter": "honour_cap",
    "ascendancy": "honour_cap",
    "4th_ascendancy": "honour_cap",
    "safe": "honour_cap",
    "荣誉抗性": "honour_cap",
    "荣誉抗": "honour_cap",
    "四升华": "honour_cap",
    "升华": "honour_cap",
    "开荒": "honour_cap",
    "boss_carry": "boss_carry",
    "boss": "boss_carry",
    "carry": "boss_carry",
    "zarokh": "boss_carry",
    "dps": "boss_carry",
    "打boss": "boss_carry",
    "打王": "boss_carry",
    "带升华": "boss_carry",
    "扎洛卡": "boss_carry",
    "quant_farm": "quant_farm",
    "quant": "quant_farm",
    "quantity": "quant_farm",
    "relic_quant": "quant_farm",
    "farm": "quant_farm",
    "unique_farm": "quant_farm",
    "刷圣物": "quant_farm",
    "圣物数量": "quant_farm",
    "双暗金": "quant_farm",
    "speed_run": "speed_run",
    "speed": "speed_run",
    "speedrun": "speed_run",
    "ms": "speed_run",
    "movement_speed": "speed_run",
    "速刷": "speed_run",
    "移速": "speed_run",
    "跑速": "speed_run",
    "balanced": "balanced",
    "general": "balanced",
    "default": "balanced",
    "均衡": "balanced",
    "通用": "balanced",
}

RELIC_BASE_ALIASES: dict[str, str] = {
    "urn": "Urn_Relic",
    "urn relic": "Urn_Relic",
    "urn_relic": "Urn_Relic",
    "1x2": "Urn_Relic",
    "古瓮": "Urn_Relic",
    "古瓮圣物": "Urn_Relic",
    "古甕": "Urn_Relic",
    "古甕圣物": "Urn_Relic",
    "古甕聖物": "Urn_Relic",
    "seal": "Seal_Relic",
    "seal relic": "Seal_Relic",
    "seal_relic": "Seal_Relic",
    "2x1": "Seal_Relic",
    "草纸": "Seal_Relic",
    "草纸圣物": "Seal_Relic",
    "草紙": "Seal_Relic",
    "草紙聖物": "Seal_Relic",
    "amphora": "Amphora_Relic",
    "amphora relic": "Amphora_Relic",
    "amphora_relic": "Amphora_Relic",
    "1x3": "Amphora_Relic",
    "陶罐": "Amphora_Relic",
    "陶罐圣物": "Amphora_Relic",
    "陶罐聖物": "Amphora_Relic",
    "tapestry": "Tapestry_Relic",
    "tapestry relic": "Tapestry_Relic",
    "tapestry_relic": "Tapestry_Relic",
    "3x1": "Tapestry_Relic",
    "圣经": "Tapestry_Relic",
    "圣经圣物": "Tapestry_Relic",
    "聖經": "Tapestry_Relic",
    "聖經聖物": "Tapestry_Relic",
    "vase": "Vase_Relic",
    "vase relic": "Vase_Relic",
    "vase_relic": "Vase_Relic",
    "1x4": "Vase_Relic",
    "器皿": "Vase_Relic",
    "器皿圣物": "Vase_Relic",
    "器皿聖物": "Vase_Relic",
    "coffer": "Coffer_Relic",
    "coffer relic": "Coffer_Relic",
    "coffer_relic": "Coffer_Relic",
    "2x2": "Coffer_Relic",
    "宝箱": "Coffer_Relic",
    "宝箱圣物": "Coffer_Relic",
    "寶箱": "Coffer_Relic",
    "寶箱聖物": "Coffer_Relic",
    "incense": "Incense_Relic",
    "incense relic": "Incense_Relic",
    "incense_relic": "Incense_Relic",
    "4x1": "Incense_Relic",
    "香炉": "Incense_Relic",
    "香炉圣物": "Incense_Relic",
    "香爐": "Incense_Relic",
    "香爐聖物": "Incense_Relic",
}

_DDS_DIM_RE = re.compile(r"RelicBase(?P<w>\d+)x(?P<h>\d+)\.dds", re.I)
_ID_DIM_RE = re.compile(r"SanctumRelic(?P<w>\d+)x(?P<h>\d+)", re.I)
_GRID_DIM_RE = re.compile(r"^(?P<cols>\d+)\s*[xX×]\s*(?P<rows>\d+)$")
_ROLL_RANGE_RE = re.compile(r"\((?P<lo>[+-]?\d+(?:\.\d+)?)\s*-\s*(?P<hi>[+-]?\d+(?:\.\d+)?)\)")
_SINGLE_NUM_RE = re.compile(r"(?<!\d)[+-]?(?P<val>\d+(?:\.\d+)?)")

# Objective weights per goal (per stat unit). Honour Resistance is scored with exact cap at 75%
# (+ any +Max Honour Res bonus, hard-capped at 90%), so Honour Res past cap scores 0 marginal value.
_GOAL_WEIGHTS: dict[RelicGoal, dict[str, float]] = {
    "honour_cap": {
        "honour_resistance": 5.0,
        "max_honour_res_bonus": 16.0,
        "max_honour_pct": 1.65,
        "merchant_choices": 85.0,
        "merchant_reduced_prices_pct": 1.8,
        "honour_restored_pct": 0.9,
        "defences_pct": 0.45,
        "avoid_affliction_pct": 1.8,
        "movement_speed_pct": 2.4,
        "boss_damage_pct": 0.9,
        "monster_damage_pct": 0.7,
        "relic_quantity_pct": 0.65,
        "extra_rooms_revealed": 4.0,
    },
    "boss_carry": {
        "honour_resistance": 4.6,
        "max_honour_res_bonus": 6.0,
        "boss_damage_pct": 3.4,
        "monster_damage_pct": 1.85,
        "movement_speed_pct": 3.6,
        "merchant_choices": 55.0,
        "merchant_reduced_prices_pct": 1.2,
        "max_honour_pct": 0.8,
        "relic_quantity_pct": 1.1,
        "avoid_affliction_pct": 1.0,
        "honour_restored_pct": 0.4,
        "defences_pct": 0.35,
        "extra_rooms_revealed": 2.5,
    },
    "quant_farm": {
        "honour_resistance": 4.5,
        "max_honour_res_bonus": 4.0,
        "relic_quantity_pct": 4.4,
        "movement_speed_pct": 3.5,
        "merchant_choices": 65.0,
        "merchant_reduced_prices_pct": 1.2,
        "boss_damage_pct": 1.1,
        "monster_damage_pct": 0.8,
        "max_honour_pct": 0.65,
        "avoid_affliction_pct": 0.9,
        "honour_restored_pct": 0.35,
        "defences_pct": 0.25,
        "extra_rooms_revealed": 3.0,
    },
    "speed_run": {
        "honour_resistance": 4.5,
        "max_honour_res_bonus": 4.0,
        "movement_speed_pct": 6.2,
        "merchant_choices": 70.0,
        "merchant_reduced_prices_pct": 1.5,
        "relic_quantity_pct": 2.2,
        "boss_damage_pct": 1.6,
        "monster_damage_pct": 1.2,
        "max_honour_pct": 0.7,
        "avoid_affliction_pct": 1.2,
        "honour_restored_pct": 0.3,
        "defences_pct": 0.2,
        "extra_rooms_revealed": 4.0,
    },
    "balanced": {
        "honour_resistance": 4.8,
        "max_honour_res_bonus": 8.0,
        "max_honour_pct": 1.35,
        "merchant_choices": 75.0,
        "merchant_reduced_prices_pct": 1.4,
        "movement_speed_pct": 3.8,
        "relic_quantity_pct": 2.8,
        "boss_damage_pct": 2.1,
        "monster_damage_pct": 1.2,
        "avoid_affliction_pct": 1.3,
        "honour_restored_pct": 0.5,
        "defences_pct": 0.35,
        "extra_rooms_revealed": 3.0,
    },
}

_STAT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "max_honour_res_bonus",
        re.compile(r"\+?(?P<val>\d+(?:\.\d+)?)%?\s+to\s+maximum\s+honour\s+resistance", re.I),
    ),
    (
        "honour_resistance",
        re.compile(r"\+?(?P<val>\d+(?:\.\d+)?)%?\s+to\s+honour\s+resistance", re.I),
    ),
    (
        "max_honour_pct",
        re.compile(r"(?P<val>\d+(?:\.\d+)?)%?\s+increased\s+maximum\s+honour", re.I),
    ),
    (
        "merchant_choices",
        re.compile(r"merchant\s+has\s+(?P<val>\d+(?:\.\d+)?)\s+additional\s+choices?", re.I),
    ),
    (
        "merchant_reduced_prices_pct",
        re.compile(r"(?P<val>\d+(?:\.\d+)?)%?\s+reduced\s+merchant\s+prices?", re.I),
    ),
    (
        "movement_speed_pct",
        re.compile(r"(?P<val>\d+(?:\.\d+)?)%?\s+increased\s+movement\s+speed", re.I),
    ),
    (
        "relic_quantity_pct",
        re.compile(r"(?P<val>\d+(?:\.\d+)?)%?\s+increased\s+quantity\s+of\s+relics", re.I),
    ),
    (
        "boss_damage_pct",
        re.compile(r"bosses\s+take\s+(?P<val>\d+(?:\.\d+)?)%?\s+increased\s+damage", re.I),
    ),
    (
        "monster_damage_pct",
        re.compile(r"^monsters\s+take\s+(?P<val>\d+(?:\.\d+)?)%?\s+increased\s+damage", re.I),
    ),
    (
        "honour_restored_pct",
        re.compile(r"(?P<val>\d+(?:\.\d+)?)%?\s+increased\s+honour\s+restored", re.I),
    ),
    (
        "defences_pct",
        re.compile(
            r"(?P<val>\d+(?:\.\d+)?)%?\s+increased\s+armour,\s*evasion\s+and\s+energy\s+shield",
            re.I,
        ),
    ),
    (
        "avoid_affliction_pct",
        re.compile(
            r"(?P<val>\d+(?:\.\d+)?)%?\s+chance\s+to\s+avoid\s+gaining\s+an\s+affliction", re.I
        ),
    ),
    (
        "extra_rooms_revealed",
        re.compile(r"(?P<val>\d+(?:\.\d+)?)\s+additional\s+rooms?\s+are\s+revealed", re.I),
    ),
)

_RELIC_MOD_TYPE_TO_STAT_KEY: dict[str, str] = {
    "SanctumMaximumHonourResistance": "max_honour_res_bonus",
    "SanctumHonourResistance": "honour_resistance",
    "SanctumMaximumHonour": "max_honour_pct",
    "SanctumMerchantExtraOptions": "merchant_choices",
    "SanctumMerchantReducedCosts": "merchant_reduced_prices_pct",
    "SanctumMovementSpeed": "movement_speed_pct",
    "SanctumRelicQuantity": "relic_quantity_pct",
    "SanctumBossIncreasedDamageTaken": "boss_damage_pct",
    "SanctumMonstersIncreasedDamageTaken": "monster_damage_pct",
    "SanctumResolveRecovery": "honour_restored_pct",
    "SanctumDefences": "defences_pct",
    "SanctumAvoidAfflictionChance": "avoid_affliction_pct",
    "SanctumRevealExtraRoomEachFloor": "extra_rooms_revealed",
}

_TOOLTIP_BOILERPLATE: tuple[str, ...] = (
    "Item Class: Relics",
    "Rarity: Magic",
    "Rarity: Rare",
    "Rarity: Normal",
    "Urn Relic",
    "Seal Relic",
    "Amphora Relic",
    "Tapestry Relic",
    "Vase Relic",
    "Coffer Relic",
    "Incense Relic",
    "Place this item on the Relic Altar at the start of the Trial of the Sekhemas",
)


class RelicModTier(Poe2Model):
    mod_id: str
    display_tier: int
    required_level: int
    affix_name: str
    weight: int
    roll_probability_pct: float
    stat_text: str
    roll_min: float | None = None
    roll_max: float | None = None


class RelicModFamily(Poe2Model):
    mod_type: str
    affix_side: Literal["prefix", "suffix"]
    tier_count: int
    total_weight: int
    any_tier_probability_pct: float
    t1_probability_pct: float
    t1_affix_name: str
    t1_required_level: int
    t1_stat_text: str
    t1_roll_min: float | None = None
    t1_roll_max: float | None = None
    tiers: list[RelicModTier] = Field(default_factory=list)


class RelicBaseSummary(Poe2Model):
    relic_base: str
    base_group_slug: str
    zh_name: str | None = None
    size_class: RelicSizeClass
    width: int
    height: int
    cell_area: int
    can_rotate: bool = False
    drop_level: int = 1
    dds_file: str = ""


class RelicInspectReport(Poe2Model):
    patch: str = POE2_PATCH
    relic_base: str
    base_group_slug: str
    zh_name: str | None = None
    size_class: RelicSizeClass
    width: int
    height: int
    cell_area: int
    can_rotate: bool = False
    drop_level: int = 1
    dds_file: str = ""
    max_magic_prefixes: int = 1
    max_magic_suffixes: int = 1
    prefix_family_count: int
    suffix_family_count: int
    prefix_total_weight: int
    suffix_total_weight: int
    prefixes: list[RelicModFamily] = Field(default_factory=list)
    suffixes: list[RelicModFamily] = Field(default_factory=list)
    excluded_corrupted_mod_count: int = 0
    notes: list[str] = Field(default_factory=list)


class RelicStats(Poe2Model):
    honour_resistance: float = 0.0
    max_honour_res_bonus: float = 0.0
    max_honour_pct: float = 0.0
    merchant_choices: float = 0.0
    merchant_reduced_prices_pct: float = 0.0
    movement_speed_pct: float = 0.0
    relic_quantity_pct: float = 0.0
    boss_damage_pct: float = 0.0
    monster_damage_pct: float = 0.0
    honour_restored_pct: float = 0.0
    defences_pct: float = 0.0
    avoid_affliction_pct: float = 0.0
    extra_rooms_revealed: float = 0.0


class RelicCandidate(Poe2Model):
    candidate_id: str = ""
    name: str = ""
    relic_base: str
    base_group_slug: str
    width: int
    height: int
    mods: list[str] = Field(default_factory=list)
    stats: RelicStats = Field(default_factory=RelicStats)
    prefix_mod_type: str | None = None
    suffix_mod_type: str | None = None
    prefix_probability_pct: float | None = None
    suffix_probability_pct: float | None = None
    combined_1p1s_probability_pct: float | None = None


class PlacedRelic(Poe2Model):
    grid_label: str
    candidate_id: str
    name: str
    relic_base: str
    base_group_slug: str
    x: int
    y: int
    width: int
    height: int
    cells: list[tuple[int, int]] = Field(default_factory=list)
    mods: list[str] = Field(default_factory=list)
    stats: RelicStats = Field(default_factory=RelicStats)
    prefix_mod_type: str | None = None
    suffix_mod_type: str | None = None
    prefix_probability_pct: float | None = None
    suffix_probability_pct: float | None = None
    combined_1p1s_probability_pct: float | None = None


class UnplacedRelic(Poe2Model):
    candidate_id: str
    name: str
    relic_base: str
    width: int
    height: int
    mods: list[str] = Field(default_factory=list)
    reason: str


class RelicAltarTotals(Poe2Model):
    honour_resistance_raw: float = 0.0
    honour_resistance_capped: float = 0.0
    honour_resistance_wasted: float = 0.0
    effective_honour_res_cap: float = POE2_HONOUR_RESISTANCE_CAP
    max_honour_res_bonus: float = 0.0
    max_honour_pct: float = 0.0
    merchant_choices: int = 0
    merchant_reduced_prices_pct: float = 0.0
    movement_speed_pct: float = 0.0
    relic_quantity_pct: float = 0.0
    boss_damage_pct: float = 0.0
    monster_damage_pct: float = 0.0
    honour_restored_pct: float = 0.0
    defences_pct: float = 0.0
    avoid_affliction_pct: float = 0.0
    extra_rooms_revealed: int = 0


class RelicPackReport(Poe2Model):
    patch: str = POE2_PATCH
    goal: RelicGoal = "balanced"
    altar_preset: str
    cols: int
    rows: int
    total_cells: int
    blocked_cells: list[tuple[int, int]] = Field(default_factory=list)
    cells_used: int
    cells_free: int
    honour_res_cap: float = POE2_HONOUR_RESISTANCE_CAP
    objective_score: float = 0.0
    exact_optimal: bool = True
    grid_preview: list[str] = Field(default_factory=list)
    totals: RelicAltarTotals = Field(default_factory=RelicAltarTotals)
    placed: list[PlacedRelic] = Field(default_factory=list)
    unplaced: list[UnplacedRelic] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RelicShapeRollingOdds(Poe2Model):
    relic_base: str
    base_group_slug: str
    size_class: RelicSizeClass
    width: int
    height: int
    copies_in_loadout: int
    target_prefix_mod_types: list[str] = Field(default_factory=list)
    target_suffix_mod_types: list[str] = Field(default_factory=list)
    target_prefix_stat_texts: list[str] = Field(default_factory=list)
    target_suffix_stat_texts: list[str] = Field(default_factory=list)
    prefix_any_tier_probability_pct: float
    suffix_any_tier_probability_pct: float
    combined_1p1s_any_tier_pct: float
    expected_rolls_1p1s: float | None = None
    prefix_t1_probability_pct: float
    suffix_t1_probability_pct: float


class RelicPlanReport(Poe2Model):
    patch: str = POE2_PATCH
    goal: RelicGoal
    altar_preset: str
    cols: int
    rows: int
    honour_res_cap: float = POE2_HONOUR_RESISTANCE_CAP
    packed_altar: RelicPackReport
    shape_odds: list[RelicShapeRollingOdds] = Field(default_factory=list)
    stash_regex: CompiledStashRegex
    all_bases: list[RelicBaseSummary] = Field(default_factory=list)
    sekhema_notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _RelicBaseRecord:
    base_name: str
    slug: str
    zh_name: str | None
    size_class: RelicSizeClass
    width: int
    height: int
    drop_level: int
    dds_file: str
    prefixes: tuple[RelicModFamily, ...]
    suffixes: tuple[RelicModFamily, ...]
    prefix_by_type: Mapping[str, RelicModFamily]
    suffix_by_type: Mapping[str, RelicModFamily]
    prefix_total_weight: int
    suffix_total_weight: int
    excluded_corrupted_count: int


_RELIC_CATALOG_CACHE: dict[tuple[Path, int, int], dict[str, _RelicBaseRecord]] = {}


def _cache_key(db_path: Path) -> tuple[Path, int, int] | None:
    try:
        st = db_path.stat()
    except OSError:
        return None
    return (db_path, st.st_mtime_ns, st.st_size)


def _extract_roll_bounds(stat_text: str) -> tuple[float | None, float | None]:
    m = _ROLL_RANGE_RE.search(stat_text)
    if m:
        lo, hi = float(m.group("lo")), float(m.group("hi"))
        return (min(lo, hi), max(lo, hi))
    m_single = _SINGLE_NUM_RE.search(stat_text)
    if m_single:
        v = float(m_single.group("val"))
        return (v, v)
    return (None, None)


def _parse_relic_dimensions(props_json: str, meta_id: str) -> tuple[int, int, str]:
    dds_file = ""
    try:
        props = json.loads(props_json)
        if isinstance(props, Mapping):
            dds_file = str(props.get("dds_file") or "")
    except (TypeError, ValueError):
        dds_file = ""
    if m := _DDS_DIM_RE.search(dds_file):
        return int(m.group("w")), int(m.group("h")), dds_file
    if m_id := _ID_DIM_RE.search(meta_id):
        return int(m_id.group("w")), int(m_id.group("h")), dds_file
    raise ValueError(f"Could not determine Relic (w, h) dimensions from {dds_file!r} / {meta_id!r}")


def _classify_size(tags_json: str, area: int) -> RelicSizeClass:
    low = tags_json.lower()
    if "small_sanctum_relic" in low:
        return "small"
    if "medium_sanctum_relic" in low:
        return "medium"
    if "large_sanctum_relic" in low:
        return "large"
    if area <= 2:
        return "small"
    return "medium" if area == 3 else "large"


def get_relic_catalog(db_path: Path | str | None = None) -> dict[str, _RelicBaseRecord]:
    """Load and cache all 7 live PoE2 0.5.5 Sekhema Relic bases and their SQLite mod_tiers."""
    resolved = (
        (Path(db_path) if db_path is not None else get_gamedata_db_path()).expanduser().resolve()
    )
    ck = _cache_key(resolved)
    if ck is not None and ck in _RELIC_CATALOG_CACHE:
        return _RELIC_CATALOG_CACHE[ck]

    with GamedataDB(resolved) as db:
        base_rows = db.query_all(
            """
            SELECT id, name, item_class, poe2db_slug, drop_level, tags_json, properties_json
            FROM base_items
            WHERE item_class = 'Relic' AND is_live_poe2 = 1
            ORDER BY poe2db_slug
            """
        )
        zh_rows = db.query_all(
            """
            SELECT en_name, locale, zh_name
            FROM entity_names
            WHERE category = 'base_item' AND en_name LIKE '%Relic%'
            ORDER BY CASE locale WHEN 'zh-CN' THEN 0 WHEN 'zh-TW' THEN 1 ELSE 2 END
            """
        )
        mod_rows = db.query_all(
            """
            SELECT base_group_slug, source_pool, affix_side, mod_id, mod_type,
                   affix_name, display_tier, required_level, weight, stat_text
            FROM mod_tiers
            WHERE base_group_slug LIKE '%_Relic' AND stat_text != ''
            ORDER BY base_group_slug, affix_side, mod_type, display_tier
            """
        )

    zh_by_en: dict[str, str] = {}
    for r in zh_rows:
        en = str(r["en_name"])
        if en not in zh_by_en:
            zh_by_en[en] = str(r["zh_name"])

    raw_by_slug: dict[str, dict[str, dict[str, list[dict[str, Any]]]]] = {}
    excluded_counts: dict[str, int] = {}
    for r in mod_rows:
        slug = str(r["base_group_slug"])
        side = str(r["affix_side"])
        pool = str(r["source_pool"])
        if side not in ("prefix", "suffix") or pool != "normal":
            excluded_counts[slug] = excluded_counts.get(slug, 0) + 1
            continue
        clean_txt = _sanitize_stat_text(str(r["stat_text"]))
        if not clean_txt:
            continue
        mtype = str(r["mod_type"])
        raw_by_slug.setdefault(slug, {"prefix": {}, "suffix": {}})[side].setdefault(
            mtype, []
        ).append(
            {
                "mod_id": str(r["mod_id"]),
                "display_tier": int(r["display_tier"]),
                "required_level": int(r["required_level"]),
                "affix_name": str(r["affix_name"] or r["mod_id"]).strip(),
                "weight": int(r["weight"]),
                "stat_text": clean_txt,
            }
        )

    def _build_side_families(
        grouped_side: dict[str, list[dict[str, Any]]],
        side: Literal["prefix", "suffix"],
    ) -> tuple[tuple[RelicModFamily, ...], dict[str, RelicModFamily], int]:
        total_w = sum(int(t["weight"]) for tiers in grouped_side.values() for t in tiers)
        families: list[RelicModFamily] = []
        by_type: dict[str, RelicModFamily] = {}
        for mtype in sorted(grouped_side):
            raw_tiers = sorted(
                grouped_side[mtype], key=lambda x: (x["display_tier"], -x["required_level"])
            )
            fam_w = sum(int(t["weight"]) for t in raw_tiers)
            tier_models: list[RelicModTier] = []
            for t in raw_tiers:
                rmin, rmax = _extract_roll_bounds(t["stat_text"])
                tier_models.append(
                    RelicModTier(
                        mod_id=t["mod_id"],
                        display_tier=t["display_tier"],
                        required_level=t["required_level"],
                        affix_name=t["affix_name"],
                        weight=t["weight"],
                        roll_probability_pct=(
                            round(100.0 * t["weight"] / total_w, 4) if total_w > 0 else 0.0
                        ),
                        stat_text=t["stat_text"],
                        roll_min=rmin,
                        roll_max=rmax,
                    )
                )
            t1 = tier_models[0]
            fam = RelicModFamily(
                mod_type=mtype,
                affix_side=side,
                tier_count=len(tier_models),
                total_weight=fam_w,
                any_tier_probability_pct=round(100.0 * fam_w / total_w, 4) if total_w > 0 else 0.0,
                t1_probability_pct=t1.roll_probability_pct,
                t1_affix_name=t1.affix_name,
                t1_required_level=t1.required_level,
                t1_stat_text=t1.stat_text,
                t1_roll_min=t1.roll_min,
                t1_roll_max=t1.roll_max,
                tiers=tier_models,
            )
            families.append(fam)
            by_type[mtype] = fam
        return tuple(families), by_type, total_w

    catalog: dict[str, _RelicBaseRecord] = {}
    for br in base_rows:
        slug = str(br["poe2db_slug"] or "")
        if not slug:
            continue
        name = str(br["name"])
        w, h, dds = _parse_relic_dimensions(str(br["properties_json"]), str(br["id"]))
        size_cls = _classify_size(str(br["tags_json"]), w * h)
        p_fams, p_map, p_total = _build_side_families(
            raw_by_slug.get(slug, {}).get("prefix", {}), "prefix"
        )
        s_fams, s_map, s_total = _build_side_families(
            raw_by_slug.get(slug, {}).get("suffix", {}), "suffix"
        )
        catalog[slug] = _RelicBaseRecord(
            base_name=name,
            slug=slug,
            zh_name=zh_by_en.get(name),
            size_class=size_cls,
            width=w,
            height=h,
            drop_level=int(br["drop_level"]),
            dds_file=dds,
            prefixes=p_fams,
            suffixes=s_fams,
            prefix_by_type=p_map,
            suffix_by_type=s_map,
            prefix_total_weight=p_total,
            suffix_total_weight=s_total,
            excluded_corrupted_count=excluded_counts.get(slug, 0),
        )

    if ck is not None:
        _RELIC_CATALOG_CACHE[ck] = catalog
    return catalog


def list_relic_bases(db_path: Path | str | None = None) -> list[RelicBaseSummary]:
    """Return exact SQLite grid metadata for all 7 live PoE2 0.5.5 Sekhema Relics."""
    cat = get_relic_catalog(db_path)
    ordered = [cat[s] for s in ALL_RELIC_SLUGS if s in cat]
    return [
        RelicBaseSummary(
            relic_base=rec.base_name,
            base_group_slug=rec.slug,
            zh_name=rec.zh_name,
            size_class=rec.size_class,
            width=rec.width,
            height=rec.height,
            cell_area=rec.width * rec.height,
            can_rotate=False,
            drop_level=rec.drop_level,
            dds_file=rec.dds_file,
        )
        for rec in ordered
    ]


def resolve_relic_goal(goal: str | None) -> RelicGoal:
    """Resolve EN/ZH Sekhema relic goal aliases to a canonical `RelicGoal`."""
    raw = (goal or "honour_cap").strip()
    if not raw:
        return "honour_cap"
    norm = re.sub(r"[\s\-]+", "_", raw.lower())
    if norm in RELIC_GOAL_ALIASES:
        return RELIC_GOAL_ALIASES[norm]
    if raw in RELIC_GOAL_ALIASES:
        return RELIC_GOAL_ALIASES[raw]
    for alias, target in RELIC_GOAL_ALIASES.items():
        if alias in raw.lower() or alias in raw:
            return target
    valid = ", ".join(sorted(set(RELIC_GOAL_ALIASES.values())))
    raise ValueError(f"Unknown Sekhema relic goal {goal!r}. Valid goals: {valid}.")


def resolve_relic_slug(
    query: str,
    catalog: Mapping[str, _RelicBaseRecord] | None = None,
) -> str:
    """Resolve an EN/ZH Relic name, Magic nameplate, dimension (`3x1`), or slug to `*_Relic`."""
    cat = catalog if catalog is not None else get_relic_catalog()
    raw = query.strip()
    if not raw:
        raise ValueError("Relic name or shape cannot be empty.")
    if raw in cat:
        return raw
    low = re.sub(r"\s+", " ", raw.lower())
    if low in RELIC_BASE_ALIASES and RELIC_BASE_ALIASES[low] in cat:
        return RELIC_BASE_ALIASES[low]
    if raw in RELIC_BASE_ALIASES and RELIC_BASE_ALIASES[raw] in cat:
        return RELIC_BASE_ALIASES[raw]

    # Substring match handles Magic names like "Venerable Tapestry Relic of Merit" or CN tooltips
    for rec in cat.values():
        if rec.base_name.lower() in low or rec.slug.lower() in low:
            return rec.slug
        if rec.zh_name and rec.zh_name in raw:
            return rec.slug
    for alias, slug in sorted(RELIC_BASE_ALIASES.items(), key=lambda kv: -len(kv[0])):
        if slug not in cat:
            continue
        if len(alias) >= 3 and alias in low:
            return slug
        if any("\u4e00" <= ch <= "\u9fff" for ch in alias) and alias in raw:
            return slug

    valid = ", ".join(rec.base_name for rec in cat.values())
    raise ValueError(f"Unknown Sekhema Relic base {query!r}. Valid bases: {valid}.")


def resolve_altar_dimensions(
    altar: str = "full",
    *,
    cols: int | None = None,
    rows: int | None = None,
    blocked_cells: Sequence[tuple[int, int]] | None = None,
) -> tuple[str, int, int, tuple[tuple[int, int], ...]]:
    """Resolve altar preset (`full`=6x4, `floor2`=4x4, `starter`=4x3) or custom `(cols, rows)`."""
    preset_label = (altar or "full").strip().lower()
    if cols is not None and rows is not None:
        c, r = int(cols), int(rows)
        preset_label = f"custom_{c}x{r}"
    elif preset_label in ALTAR_PRESETS:
        c, r = ALTAR_PRESETS[preset_label]
        if cols is not None:
            c = int(cols)
            preset_label = f"custom_{c}x{r}"
        if rows is not None:
            r = int(rows)
            preset_label = f"custom_{c}x{r}"
    elif m := _GRID_DIM_RE.match(preset_label):
        c, r = int(m.group("cols")), int(m.group("rows"))
        preset_label = next(
            (name for name, dims in ALTAR_PRESETS.items() if dims == (c, r)),
            f"custom_{c}x{r}",
        )
    else:
        valid = ", ".join(f"{k} ({v[0]}x{v[1]})" for k, v in ALTAR_PRESETS.items())
        raise ValueError(
            f"Unknown altar preset {altar!r}. Valid presets: {valid}, or '<cols>x<rows>'."
        )

    if c < 1 or r < 1 or c * r > 64:
        raise ValueError(f"Invalid altar dimensions ({c}x{r}); expected 1..64 total cells.")

    norm_blocked: list[tuple[int, int]] = []
    seen_blocked: set[tuple[int, int]] = set()
    for cell in blocked_cells or ():
        bx, by = int(cell[0]), int(cell[1])
        if not (0 <= bx < c and 0 <= by < r):
            raise ValueError(f"Blocked cell ({bx}, {by}) is out of bounds for {c}x{r} Relic Altar.")
        if (bx, by) not in seen_blocked:
            seen_blocked.add((bx, by))
            norm_blocked.append((bx, by))
    norm_blocked.sort(key=lambda xy: (xy[1], xy[0]))
    return preset_label, c, r, tuple(norm_blocked)


def _extract_stats_from_mod_lines(mod_lines: Sequence[str]) -> RelicStats:
    acc: dict[str, float] = {}
    for raw_ln in mod_lines:
        ln = raw_ln.strip()
        if not ln:
            continue
        for key, pat in _STAT_PATTERNS:
            if m := pat.search(ln):
                acc[key] = acc.get(key, 0.0) + float(m.group("val"))
                break
    return RelicStats(**acc)


def split_multi_item_clipboard(raw_text: str) -> list[str]:
    """Split a multi-item Ctrl+C dump into individual blocks on Item Class/Rarity boundaries."""
    chunks: list[list[str]] = []
    current: list[str] = []
    current_has_rarity = False
    current_has_body = False

    def _is_class_header(line: str) -> bool:
        low = line.lower()
        return low.startswith("item class:") or line.startswith(("物品类别:", "物品種類:"))

    def _is_rarity_header(line: str) -> bool:
        low = line.lower()
        return low.startswith("rarity:") or line.startswith(("稀 有 度:", "稀有度:"))

    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if current:
                current.append("")
            continue

        if _is_class_header(stripped):
            if current and any(ln.strip() for ln in current):
                chunks.append(current)
            current = [stripped]
            current_has_rarity = False
            current_has_body = False
            continue

        if _is_rarity_header(stripped):
            if current and (current_has_rarity or current_has_body):
                chunks.append(current)
                current = [stripped]
                current_has_rarity = True
                current_has_body = False
            else:
                current.append(stripped)
                current_has_rarity = True
            continue

        current.append(stripped)
        if stripped == "--------":
            current_has_body = True

    if current and any(ln.strip() for ln in current):
        chunks.append(current)

    return ["\n".join(c).strip() for c in chunks if any(ln.strip() for ln in c)]


def parse_relic_candidates(
    *,
    item_text: str | None = None,
    candidates: Sequence[RelicCandidate | Mapping[str, Any]] | None = None,
    catalog: Mapping[str, _RelicBaseRecord] | None = None,
) -> list[RelicCandidate]:
    """Parse pasted Ctrl+C relic text and/or structured candidates into `RelicCandidate`s."""
    cat = catalog if catalog is not None else get_relic_catalog()
    out: list[RelicCandidate] = []
    seq_idx = 0

    if item_text and item_text.strip():
        for chunk in split_multi_item_clipboard(item_text):
            parsed = parse_clipboard_item(chunk)
            header_lines = [
                ln.strip()
                for ln in chunk.split("--------", 1)[0].splitlines()
                if ln.strip()
                and not ln.strip().lower().startswith(("item class:", "rarity:"))
                and not ln.strip().startswith(("物品类别:", "物品種類:", "稀 有 度:", "稀有度:"))
            ]
            slug: str | None = None
            for probe in (parsed.base_type, parsed.name or "", *header_lines):
                if not probe:
                    continue
                try:
                    slug = resolve_relic_slug(probe, cat)
                    break
                except ValueError:
                    continue
            if slug is None:
                raise ValueError(
                    f"Could not infer Sekhema Relic shape from clipboard: {parsed.base_type!r}"
                )
            rec = cat[slug]
            mod_lines = [m.raw_text for m in parsed.mods if m.raw_text.strip()]
            stats = _extract_stats_from_mod_lines(mod_lines)
            seq_idx += 1
            out.append(
                RelicCandidate(
                    candidate_id=f"relic_{seq_idx}",
                    name=parsed.name or rec.base_name,
                    relic_base=rec.base_name,
                    base_group_slug=rec.slug,
                    width=rec.width,
                    height=rec.height,
                    mods=mod_lines,
                    stats=stats,
                )
            )

    for raw in candidates or ():
        seq_idx += 1
        if isinstance(raw, RelicCandidate):
            cand = raw.model_copy(deep=True)
            if not cand.candidate_id:
                cand.candidate_id = f"relic_{seq_idx}"
            out.append(cand)
            continue

        if not isinstance(raw, Mapping):
            raise TypeError(f"Unsupported relic candidate entry: {type(raw).__name__}")
        base_query = str(
            raw.get("relic_base")
            or raw.get("base_group_slug")
            or raw.get("base")
            or raw.get("shape")
            or raw.get("name")
            or ""
        )
        slug = resolve_relic_slug(base_query, cat)
        rec = cat[slug]
        mod_lines = [str(m).strip() for m in (raw.get("mods") or ()) if str(m).strip()]
        parsed_stats = _extract_stats_from_mod_lines(mod_lines).model_dump()
        raw_stats = raw.get("stats")
        if isinstance(raw_stats, RelicStats):
            for k, v in raw_stats.model_dump().items():
                if v:
                    parsed_stats[k] = float(v)
        elif isinstance(raw_stats, Mapping):
            for k, v in raw_stats.items():
                if k in parsed_stats and v is not None:
                    parsed_stats[k] = float(v)
        for k in list(parsed_stats):
            if k in raw and raw[k] is not None:
                parsed_stats[k] = float(raw[k])

        out.append(
            RelicCandidate(
                candidate_id=str(raw.get("candidate_id") or raw.get("id") or f"relic_{seq_idx}"),
                name=str(raw.get("name") or rec.base_name),
                relic_base=rec.base_name,
                base_group_slug=rec.slug,
                width=rec.width,
                height=rec.height,
                mods=mod_lines,
                stats=RelicStats(**parsed_stats),
                prefix_mod_type=str(raw["prefix_mod_type"]) if raw.get("prefix_mod_type") else None,
                suffix_mod_type=str(raw["suffix_mod_type"]) if raw.get("suffix_mod_type") else None,
                prefix_probability_pct=(
                    float(raw["prefix_probability_pct"])
                    if raw.get("prefix_probability_pct") is not None
                    else None
                ),
                suffix_probability_pct=(
                    float(raw["suffix_probability_pct"])
                    if raw.get("suffix_probability_pct") is not None
                    else None
                ),
                combined_1p1s_probability_pct=(
                    float(raw["combined_1p1s_probability_pct"])
                    if raw.get("combined_1p1s_probability_pct") is not None
                    else None
                ),
            )
        )

    return out


def _precompute_shape_masks(
    cols: int,
    rows: int,
    blocked_mask: int,
    shapes: Sequence[tuple[int, int]],
) -> dict[tuple[int, int], tuple[tuple[int, int, int], ...]]:
    """Return every legal non-rotated `(x, y, bitmask)` placement for each `(w, h)` shape."""
    out: dict[tuple[int, int], tuple[tuple[int, int, int], ...]] = {}
    for w, h in set(shapes):
        if w > cols or h > rows:
            out[(w, h)] = ()
            continue
        placements: list[tuple[int, int, int]] = []
        for y in range(rows - h + 1):
            for x in range(cols - w + 1):
                mask = 0
                for dy in range(h):
                    row_off = (y + dy) * cols
                    for dx in range(w):
                        mask |= 1 << (row_off + x + dx)
                if (mask & blocked_mask) == 0:
                    placements.append((x, y, mask))
        out[(w, h)] = tuple(placements)
    return out


def _find_exact_2d_layout(
    shape_counts: tuple[tuple[tuple[int, int], int], ...],
    placements_by_shape: Mapping[tuple[int, int], tuple[tuple[int, int, int], ...]],
    blocked_mask: int,
    free_cells: int,
) -> dict[tuple[int, int], list[tuple[int, int]]] | None:
    """Exact non-rotating 2D placement solver using bitmasks + identical-shape symmetry breaking."""
    total_area = sum(w * h * cnt for (w, h), cnt in shape_counts)
    if total_area > free_cells:
        return None
    if total_area == 0:
        return {}

    # Order shapes most-constrained first (largest area, fewest placements) for instant pruning
    ordered_shapes: list[tuple[tuple[int, int], int]] = []
    for shape, cnt in shape_counts:
        if cnt <= 0:
            continue
        p_list = placements_by_shape.get(shape, ())
        if len(p_list) < cnt:
            return None
        ordered_shapes.append((shape, cnt))
    ordered_shapes.sort(
        key=lambda sc: (-sc[0][0] * sc[0][1], len(placements_by_shape[sc[0]]), sc[0])
    )

    # Flatten into sequence of items with shape-group index so identical shapes break symmetry
    flat_shapes: list[tuple[int, int]] = []
    same_as_prev: list[bool] = []
    for shape, cnt in ordered_shapes:
        for k in range(cnt):
            flat_shapes.append(shape)
            same_as_prev.append(k > 0)

    n_items = len(flat_shapes)
    chosen_coords: list[tuple[int, int]] = [(0, 0)] * n_items
    dead_states: set[tuple[int, int, int]] = set()

    def _dfs(idx: int, occ_mask: int, min_p_idx: int) -> bool:
        if idx == n_items:
            return True
        shape = flat_shapes[idx]
        p_list = placements_by_shape[shape]
        start_p = min_p_idx if same_as_prev[idx] else 0
        state_key = (idx, occ_mask, start_p)
        if state_key in dead_states:
            return False

        # Ensure enough placements remain for remaining copies of this identical shape
        rem_same = 1
        while idx + rem_same < n_items and same_as_prev[idx + rem_same]:
            rem_same += 1
        max_start = len(p_list) - rem_same
        for p_idx in range(start_p, max_start + 1):
            x, y, mask = p_list[p_idx]
            if (occ_mask & mask) == 0:
                chosen_coords[idx] = (x, y)
                if _dfs(idx + 1, occ_mask | mask, p_idx + 1):
                    return True
        dead_states.add(state_key)
        return False

    if not _dfs(0, blocked_mask, 0):
        return None

    result: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for shape, coord in zip(flat_shapes, chosen_coords, strict=True):
        result.setdefault(shape, []).append(coord)
    return result


def _fractional_upper_bound(
    items_sorted_by_density: Sequence[tuple[float, int]],
    rem_cells: int,
) -> float:
    """Admissible fractional knapsack upper bound for `(value, area)` pairs."""
    if rem_cells <= 0:
        return 0.0
    total = 0.0
    cap = rem_cells
    for val, area in items_sorted_by_density:
        if val <= 0.0 or cap <= 0:
            break
        if area <= cap:
            total += val
            cap -= area
        else:
            total += val * (cap / area)
            break
    return total


def _build_grid_preview(
    cols: int,
    rows: int,
    blocked_cells: Sequence[tuple[int, int]],
    placed: Sequence[PlacedRelic],
) -> list[str]:
    grid = [["." for _ in range(cols)] for _ in range(rows)]
    for bx, by in blocked_cells:
        grid[by][bx] = "#"
    for relic in placed:
        for cx, cy in relic.cells:
            grid[cy][cx] = relic.grid_label
    pad = max((len(cell) for row in grid for cell in row), default=1)
    return [" ".join(cell.rjust(pad) for cell in row) for row in grid]


def _make_grid_label(index: int) -> str:
    if index < 26:
        return chr(ord("A") + index)
    return f"R{index + 1}"


def pack_relics(
    *,
    item_text: str | None = None,
    candidates: Sequence[RelicCandidate | Mapping[str, Any]] | None = None,
    goal: str = "balanced",
    altar: str = "full",
    cols: int | None = None,
    rows: int | None = None,
    blocked_cells: Sequence[tuple[int, int]] | None = None,
    honour_res_cap: float = POE2_HONOUR_RESISTANCE_CAP,
    db_path: Path | str | None = None,
) -> RelicPackReport:
    """Exact non-rotating 2D Sekhema Relic Altar solver enforcing PoE2's 75% Honour Res cap."""
    resolved_goal = resolve_relic_goal(goal)
    preset_label, grid_cols, grid_rows, norm_blocked = resolve_altar_dimensions(
        altar, cols=cols, rows=rows, blocked_cells=blocked_cells
    )
    catalog = get_relic_catalog(db_path)
    parsed_cands = parse_relic_candidates(
        item_text=item_text, candidates=candidates, catalog=catalog
    )
    weights = _GOAL_WEIGHTS[resolved_goal]
    hr_weight = weights["honour_resistance"]
    base_hr_cap = max(0.0, float(honour_res_cap))

    blocked_mask = 0
    for bx, by in norm_blocked:
        blocked_mask |= 1 << (by * grid_cols + bx)
    total_cells = grid_cols * grid_rows
    free_cells = total_cells - len(norm_blocked)

    all_shapes = [(c.width, c.height) for c in parsed_cands]
    placements_by_shape = _precompute_shape_masks(grid_cols, grid_rows, blocked_mask, all_shapes)

    # Filter out candidates physically incapable of fitting on this altar (no rotation allowed!)
    fittable_indices: list[int] = []
    unfit_reasons: dict[int, str] = {}
    for idx, c in enumerate(parsed_cands):
        if not placements_by_shape.get((c.width, c.height)):
            unfit_reasons[idx] = (
                f"{c.relic_base} ({c.width}x{c.height}, non-rotatable) does not fit inside "
                f"{grid_cols}x{grid_rows} altar ({preset_label})."
            )
        else:
            fittable_indices.append(idx)

    # Per-candidate value decomposition: additive non-HR value + capped Honour Res + Max HR bonus
    @dataclass(frozen=True, slots=True)
    class _ItemSpec:
        orig_idx: int
        shape: tuple[int, int]
        area: int
        non_hr_score: float
        hr: float
        max_hr_bonus: float
        optimistic_density: float

    specs: list[_ItemSpec] = []
    for idx in fittable_indices:
        st = parsed_cands[idx].stats
        non_hr = (
            st.max_honour_res_bonus * weights.get("max_honour_res_bonus", 0.0)
            + st.max_honour_pct * weights.get("max_honour_pct", 0.0)
            + st.merchant_choices * weights.get("merchant_choices", 0.0)
            + st.merchant_reduced_prices_pct * weights.get("merchant_reduced_prices_pct", 0.0)
            + st.movement_speed_pct * weights.get("movement_speed_pct", 0.0)
            + st.relic_quantity_pct * weights.get("relic_quantity_pct", 0.0)
            + st.boss_damage_pct * weights.get("boss_damage_pct", 0.0)
            + st.monster_damage_pct * weights.get("monster_damage_pct", 0.0)
            + st.honour_restored_pct * weights.get("honour_restored_pct", 0.0)
            + st.defences_pct * weights.get("defences_pct", 0.0)
            + st.avoid_affliction_pct * weights.get("avoid_affliction_pct", 0.0)
            + st.extra_rooms_revealed * weights.get("extra_rooms_revealed", 0.0)
        )
        area = parsed_cands[idx].width * parsed_cands[idx].height
        opt_val = non_hr + st.honour_resistance * hr_weight
        specs.append(
            _ItemSpec(
                orig_idx=idx,
                shape=(parsed_cands[idx].width, parsed_cands[idx].height),
                area=area,
                non_hr_score=non_hr,
                hr=st.honour_resistance,
                max_hr_bonus=st.max_honour_res_bonus,
                optimistic_density=opt_val / max(1, area),
            )
        )

    # Exact dominance pruning per shape: at most `max_fit` copies of shape (w, h) can ever fit.
    # Drop candidates strictly dominated by at least `max_fit` other candidates of the same shape.
    by_shape: dict[tuple[int, int], list[_ItemSpec]] = {}
    for sp in specs:
        by_shape.setdefault(sp.shape, []).append(sp)

    pruned_specs: list[_ItemSpec] = []
    for shape, grp in by_shape.items():
        max_copies = min(len(placements_by_shape[shape]), free_cells // (shape[0] * shape[1]))
        if len(grp) <= max_copies:
            pruned_specs.extend(grp)
            continue
        for i, cand_a in enumerate(grp):
            dominators = 0
            for j, cand_b in enumerate(grp):
                if i == j:
                    continue
                b_ge_a = (
                    cand_b.non_hr_score >= cand_a.non_hr_score - 1e-9
                    and cand_b.hr >= cand_a.hr - 1e-9
                    and cand_b.max_hr_bonus >= cand_a.max_hr_bonus - 1e-9
                )
                b_strict = (
                    cand_b.non_hr_score > cand_a.non_hr_score + 1e-9
                    or cand_b.hr > cand_a.hr + 1e-9
                    or cand_b.max_hr_bonus > cand_a.max_hr_bonus + 1e-9
                    or (j < i)
                )
                if b_ge_a and b_strict:
                    dominators += 1
                    if dominators >= max_copies:
                        break
            if dominators < max_copies:
                pruned_specs.append(cand_a)

    # Sort descending by optimistic density; identical specs stay adjacent for symmetry breaking.
    pruned_specs.sort(
        key=lambda s: (
            -s.optimistic_density,
            s.shape,
            -round(s.non_hr_score, 6),
            -round(s.hr, 6),
            -round(s.max_hr_bonus, 6),
            s.orig_idx,
        )
    )
    n = len(pruned_specs)
    spec_sigs: list[tuple[tuple[int, int], float, float, float]] = [
        (s.shape, round(s.non_hr_score, 6), round(s.hr, 6), round(s.max_hr_bonus, 6))
        for s in pruned_specs
    ]
    same_as_prev_spec: list[bool] = [i > 0 and spec_sigs[i] == spec_sigs[i - 1] for i in range(n)]

    # Precompute suffix fractional-knapsack arrays & max remaining +Max Honour Res bonus
    suf_non_hr_sorted: list[tuple[tuple[float, int], ...]] = [() for _ in range(n + 1)]
    suf_hr_sorted: list[tuple[tuple[float, int], ...]] = [() for _ in range(n + 1)]
    suf_comb_sorted: list[tuple[tuple[float, int], ...]] = [() for _ in range(n + 1)]
    suf_max_hr_bonus: list[float] = [0.0] * (n + 1)
    for i in range(n - 1, -1, -1):
        rem = pruned_specs[i:]
        suf_non_hr_sorted[i] = tuple(
            sorted(
                ((s.non_hr_score, s.area) for s in rem if s.non_hr_score > 0),
                key=lambda x: -x[0] / x[1],
            )
        )
        suf_hr_sorted[i] = tuple(
            sorted(((s.hr, s.area) for s in rem if s.hr > 0), key=lambda x: -x[0] / x[1])
        )
        suf_comb_sorted[i] = tuple(
            sorted(
                (
                    (s.non_hr_score + s.hr * hr_weight, s.area)
                    for s in rem
                    if s.non_hr_score + s.hr * hr_weight > 0
                ),
                key=lambda x: -x[0] / x[1],
            )
        )
        suf_max_hr_bonus[i] = suf_max_hr_bonus[i + 1] + pruned_specs[i].max_hr_bonus

    layout_cache: dict[
        tuple[tuple[tuple[int, int], int], ...],
        dict[tuple[int, int], list[tuple[int, int]]] | None,
    ] = {}

    def _check_packable(
        shape_counts_map: Mapping[tuple[int, int], int],
    ) -> dict[tuple[int, int], list[tuple[int, int]]] | None:
        key = tuple(sorted((sh, c) for sh, c in shape_counts_map.items() if c > 0))
        if key not in layout_cache:
            layout_cache[key] = _find_exact_2d_layout(
                key, placements_by_shape, blocked_mask, free_cells
            )
        return layout_cache[key]

    def _effective_cap(max_hr_bonus: float) -> float:
        if max_hr_bonus <= 0.0:
            return base_hr_cap
        return min(POE2_HONOUR_RESISTANCE_HARD_MAX, base_hr_cap + max_hr_bonus)

    # Small cell tie-breaker penalizes zero-marginal-value relics so redundant Honour Res past 75%
    # is strictly NOT placed, while never outweighing any positive-value stat roll.
    cell_tie_eps = 1e-4

    def _eval_objective(non_hr: float, raw_hr: float, max_hr_bonus: float, area_used: int) -> float:
        eff_cap = _effective_cap(max_hr_bonus)
        capped_hr = min(raw_hr, eff_cap)
        return non_hr + capped_hr * hr_weight - area_used * cell_tie_eps

    best_obj = -1e18
    best_chosen: list[int] = []
    best_layout: dict[tuple[int, int], list[tuple[int, int]]] = {}
    shape_counts: dict[tuple[int, int], int] = {}
    chosen_stack: list[int] = []

    nodes_visited = 0
    max_nodes = 120_000
    exact_optimal = True

    def _bb(
        idx: int,
        area_used: int,
        cur_non_hr: float,
        cur_hr: float,
        cur_max_hr_bonus: float,
        prev_skipped: bool,
    ) -> None:
        nonlocal best_obj, best_chosen, best_layout, nodes_visited, exact_optimal
        nodes_visited += 1
        if nodes_visited > max_nodes:
            exact_optimal = False
            return

        cur_obj = _eval_objective(cur_non_hr, cur_hr, cur_max_hr_bonus, area_used)
        if cur_obj > best_obj + 1e-9:
            layout = _check_packable(shape_counts)
            if layout is not None:
                best_obj = cur_obj
                best_chosen = list(chosen_stack)
                best_layout = layout

        if idx == n:
            return

        rem_cells = free_cells - area_used
        if rem_cells <= 0:
            return

        # Admissible upper bound for remaining completion
        max_possible_cap = _effective_cap(cur_max_hr_bonus + suf_max_hr_bonus[idx])
        cur_capped_hr = min(cur_hr, _effective_cap(cur_max_hr_bonus))
        rem_hr_headroom = max(0.0, max_possible_cap - cur_capped_hr)

        ub_non_hr = _fractional_upper_bound(suf_non_hr_sorted[idx], rem_cells)
        ub_hr = (
            hr_weight * min(rem_hr_headroom, _fractional_upper_bound(suf_hr_sorted[idx], rem_cells))
            if rem_hr_headroom > 0.0
            else 0.0
        )
        ub_comb = _fractional_upper_bound(suf_comb_sorted[idx], rem_cells)
        optimistic_gain = min(ub_non_hr + ub_hr, ub_comb)

        if cur_obj + optimistic_gain <= best_obj + 1e-9:
            return

        sp = pruned_specs[idx]

        # Symmetry breaking: among identical specs, never take one after skipping an earlier copy
        can_take_sym = not (same_as_prev_spec[idx] and prev_skipped)

        # Branch 1: include `sp` if it fits remaining cells AND can contribute positive value
        if can_take_sym and sp.area <= rem_cells:
            can_add_value = (
                sp.non_hr_score > 0.0
                or sp.max_hr_bonus > 0.0
                or (sp.hr > 0.0 and cur_hr < max_possible_cap - 1e-9)
            )
            if can_add_value:
                shape_counts[sp.shape] = shape_counts.get(sp.shape, 0) + 1
                if _check_packable(shape_counts) is not None:
                    chosen_stack.append(sp.orig_idx)
                    _bb(
                        idx + 1,
                        area_used + sp.area,
                        cur_non_hr + sp.non_hr_score,
                        cur_hr + sp.hr,
                        cur_max_hr_bonus + sp.max_hr_bonus,
                        False,
                    )
                    chosen_stack.pop()
                shape_counts[sp.shape] -= 1
                if shape_counts[sp.shape] == 0:
                    del shape_counts[sp.shape]

        # Branch 2: skip `sp`
        _bb(idx + 1, area_used, cur_non_hr, cur_hr, cur_max_hr_bonus, True)

    _bb(0, 0, 0.0, 0.0, 0.0, False)

    # Materialize exact placed coordinates
    coords_pool: dict[tuple[int, int], list[tuple[int, int]]] = {
        sh: list(coords) for sh, coords in best_layout.items()
    }
    placed_set = set(best_chosen)
    # Sort placed relics top-to-bottom, left-to-right for clean visual labeling A, B, C...
    assigned_raw: list[tuple[int, int, int]] = []
    for orig_idx in best_chosen:
        c = parsed_cands[orig_idx]
        x, y = coords_pool[(c.width, c.height)].pop(0)
        assigned_raw.append((y, x, orig_idx))
    assigned_raw.sort()

    placed_models: list[PlacedRelic] = []
    for label_idx, (y, x, orig_idx) in enumerate(assigned_raw):
        c = parsed_cands[orig_idx]
        cells = [(x + dx, y + dy) for dy in range(c.height) for dx in range(c.width)]
        placed_models.append(
            PlacedRelic(
                grid_label=_make_grid_label(label_idx),
                candidate_id=c.candidate_id,
                name=c.name,
                relic_base=c.relic_base,
                base_group_slug=c.base_group_slug,
                x=x,
                y=y,
                width=c.width,
                height=c.height,
                cells=cells,
                mods=list(c.mods),
                stats=c.stats,
                prefix_mod_type=c.prefix_mod_type,
                suffix_mod_type=c.suffix_mod_type,
                prefix_probability_pct=c.prefix_probability_pct,
                suffix_probability_pct=c.suffix_probability_pct,
                combined_1p1s_probability_pct=c.combined_1p1s_probability_pct,
            )
        )

    # Aggregate altar totals
    raw_hr = sum(p.stats.honour_resistance for p in placed_models)
    max_hr_bonus = sum(p.stats.max_honour_res_bonus for p in placed_models)
    eff_cap = _effective_cap(max_hr_bonus)
    capped_hr = min(raw_hr, eff_cap)
    wasted_hr = max(0.0, raw_hr - eff_cap)
    cells_used = sum(p.width * p.height for p in placed_models)

    totals = RelicAltarTotals(
        honour_resistance_raw=round(raw_hr, 2),
        honour_resistance_capped=round(capped_hr, 2),
        honour_resistance_wasted=round(wasted_hr, 2),
        effective_honour_res_cap=round(eff_cap, 2),
        max_honour_res_bonus=round(max_hr_bonus, 2),
        max_honour_pct=round(sum(p.stats.max_honour_pct for p in placed_models), 2),
        merchant_choices=int(round(sum(p.stats.merchant_choices for p in placed_models))),
        merchant_reduced_prices_pct=round(
            sum(p.stats.merchant_reduced_prices_pct for p in placed_models), 2
        ),
        movement_speed_pct=round(sum(p.stats.movement_speed_pct for p in placed_models), 2),
        relic_quantity_pct=round(sum(p.stats.relic_quantity_pct for p in placed_models), 2),
        boss_damage_pct=round(sum(p.stats.boss_damage_pct for p in placed_models), 2),
        monster_damage_pct=round(sum(p.stats.monster_damage_pct for p in placed_models), 2),
        honour_restored_pct=round(sum(p.stats.honour_restored_pct for p in placed_models), 2),
        defences_pct=round(sum(p.stats.defences_pct for p in placed_models), 2),
        avoid_affliction_pct=round(sum(p.stats.avoid_affliction_pct for p in placed_models), 2),
        extra_rooms_revealed=int(round(sum(p.stats.extra_rooms_revealed for p in placed_models))),
    )

    unplaced_models: list[UnplacedRelic] = []
    for idx, c in enumerate(parsed_cands):
        if idx in placed_set:
            continue
        if idx in unfit_reasons:
            reason = unfit_reasons[idx]
        else:
            st = c.stats
            has_other = any(v > 0 for k, v in st.model_dump().items() if k != "honour_resistance")
            if st.honour_resistance > 0 and not has_other and capped_hr >= eff_cap - 1e-9:
                reason = (
                    f"Redundant Honour Resistance past {eff_cap:g}% cap "
                    "(0 marginal value; saved cells for higher-value stats or kept open)."
                )
            elif c.width * c.height > (free_cells - cells_used):
                reason = (
                    f"Outscored for limited {grid_cols}x{grid_rows} altar space "
                    f"({cells_used}/{free_cells} cells used)."
                )
            else:
                reason = (
                    f"Lower objective value per cell or incompatible {c.width}x{c.height} "
                    "non-rotatable footprint for remaining open cells."
                )
        unplaced_models.append(
            UnplacedRelic(
                candidate_id=c.candidate_id,
                name=c.name,
                relic_base=c.relic_base,
                width=c.width,
                height=c.height,
                mods=list(c.mods),
                reason=reason,
            )
        )

    grid_preview = _build_grid_preview(grid_cols, grid_rows, norm_blocked, placed_models)
    clean_score = round(max(0.0, best_obj + cells_used * cell_tie_eps), 2) if placed_models else 0.0

    notes = [
        f"Altar {preset_label} ({grid_cols}x{grid_rows}): {cells_used}/{free_cells} open cells "
        f"filled ({free_cells - cells_used} free); PoE2 Sekhema Relics cannot be rotated.",
        f"Honour Resistance: {totals.honour_resistance_capped:g}%/"
        f"{totals.effective_honour_res_cap:g}% effective cap "
        f"(raw {totals.honour_resistance_raw:g}%, wasted {totals.honour_resistance_wasted:g}%).",
    ]
    if totals.relic_quantity_pct >= POE2_ZAROKH_DOUBLE_UNIQUE_QUANT_BREAKPOINT:
        notes.append(
            f"Monster Relic Quantity ({totals.relic_quantity_pct:g}%) clears the >=120% "
            "Zarokh double Unique Relic drop breakpoint."
        )

    return RelicPackReport(
        patch=POE2_PATCH,
        goal=resolved_goal,
        altar_preset=preset_label,
        cols=grid_cols,
        rows=grid_rows,
        total_cells=total_cells,
        blocked_cells=list(norm_blocked),
        cells_used=cells_used,
        cells_free=free_cells - cells_used,
        honour_res_cap=base_hr_cap,
        objective_score=clean_score,
        exact_optimal=exact_optimal,
        grid_preview=grid_preview,
        totals=totals,
        placed=placed_models,
        unplaced=unplaced_models,
        notes=notes,
    )


def _synthesize_sqlite_relic(
    rec: _RelicBaseRecord,
    prefix_type: str,
    suffix_type: str,
    *,
    copy_idx: int,
    roll_fraction: float = 0.75,
) -> RelicCandidate:
    """Construct a realistic 1P+1S Magic Relic directly from SQLite `mod_tiers` T1 ranges."""
    pfam = rec.prefix_by_type[prefix_type]
    sfam = rec.suffix_by_type[suffix_type]

    def _roll_val(fam: RelicModFamily) -> float:
        if fam.t1_roll_min is not None and fam.t1_roll_max is not None:
            val = fam.t1_roll_min + roll_fraction * (fam.t1_roll_max - fam.t1_roll_min)
            return (
                round(val)
                if abs(val - round(val)) < 0.35 or fam.t1_roll_max >= 5
                else round(val, 1)
            )
        return 1.0

    def _render_text(fam: RelicModFamily, val: float) -> str:
        val_str = str(int(val)) if float(val).is_integer() else f"{val:g}"
        if _ROLL_RANGE_RE.search(fam.t1_stat_text):
            return _ROLL_RANGE_RE.sub(val_str, fam.t1_stat_text, count=1)
        return fam.t1_stat_text

    p_val = _roll_val(pfam)
    s_val = _roll_val(sfam)
    p_line = _render_text(pfam, p_val)
    s_line = _render_text(sfam, s_val)
    stats = _extract_stats_from_mod_lines([p_line, s_line])

    p_prob = pfam.any_tier_probability_pct
    s_prob = sfam.any_tier_probability_pct
    comb_1p1s = round((p_prob / 100.0) * (s_prob / 100.0) * 100.0, 4)

    return RelicCandidate(
        candidate_id=f"{rec.slug.lower()}_{prefix_type.lower()}_{suffix_type.lower()}_{copy_idx}",
        name=f"{pfam.t1_affix_name} {rec.base_name} {sfam.t1_affix_name}",
        relic_base=rec.base_name,
        base_group_slug=rec.slug,
        width=rec.width,
        height=rec.height,
        mods=[p_line, s_line],
        stats=stats,
        prefix_mod_type=prefix_type,
        suffix_mod_type=suffix_type,
        prefix_probability_pct=p_prob,
        suffix_probability_pct=s_prob,
        combined_1p1s_probability_pct=comb_1p1s,
    )


# Curated SQLite-verified candidate recipes per goal: `(slug, prefix_type, suffix_type, max_copies)`
# Every `(prefix_type, suffix_type)` pair is legal in SQLite `mod_tiers` for that Relic size class.
_GOAL_CANDIDATE_RECIPES: dict[RelicGoal, tuple[tuple[str, str, str, int], ...]] = {
    "honour_cap": (
        ("Tapestry_Relic", "SanctumMerchantExtraOptions", "SanctumHonourResistance", 2),
        ("Tapestry_Relic", "SanctumMaximumHonour", "SanctumHonourResistance", 2),
        ("Tapestry_Relic", "SanctumMaximumHonour", "SanctumMerchantReducedCosts", 2),
        ("Amphora_Relic", "SanctumMaximumHonour", "SanctumHonourResistance", 2),
        ("Urn_Relic", "SanctumMaximumHonour", "SanctumHonourResistance", 2),
        ("Seal_Relic", "SanctumMaximumHonour", "SanctumHonourResistance", 2),
        ("Urn_Relic", "SanctumMaximumHonour", "SanctumRelicQuantity", 4),
        ("Seal_Relic", "SanctumMaximumHonour", "SanctumRelicQuantity", 4),
        ("Coffer_Relic", "SanctumMonstersReducedDamage", "SanctumMaximumHonourResistance", 2),
    ),
    "boss_carry": (
        ("Tapestry_Relic", "SanctumBossIncreasedDamageTaken", "SanctumHonourResistance", 2),
        ("Tapestry_Relic", "SanctumBossIncreasedDamageTaken", "SanctumMerchantReducedCosts", 4),
        ("Tapestry_Relic", "SanctumMerchantExtraOptions", "SanctumHonourResistance", 2),
        ("Amphora_Relic", "SanctumBossIncreasedDamageTaken", "SanctumHonourResistance", 2),
        ("Urn_Relic", "SanctumMovementSpeed", "SanctumHonourResistance", 2),
        ("Urn_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 4),
        ("Seal_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 4),
        ("Coffer_Relic", "SanctumMonstersIncreasedDamageTaken", "SanctumAvoidAfflictionChance", 1),
    ),
    "quant_farm": (
        ("Tapestry_Relic", "SanctumMerchantExtraOptions", "SanctumHonourResistance", 2),
        ("Amphora_Relic", "SanctumMerchantExtraOptions", "SanctumHonourResistance", 2),
        ("Urn_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 8),
        ("Seal_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 8),
        ("Urn_Relic", "SanctumMovementSpeed", "SanctumHonourResistance", 2),
        ("Seal_Relic", "SanctumMovementSpeed", "SanctumHonourResistance", 2),
    ),
    "speed_run": (
        ("Tapestry_Relic", "SanctumMerchantExtraOptions", "SanctumHonourResistance", 2),
        ("Amphora_Relic", "SanctumMerchantExtraOptions", "SanctumHonourResistance", 2),
        ("Urn_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 8),
        ("Seal_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 8),
        ("Urn_Relic", "SanctumMovementSpeed", "SanctumHonourResistance", 2),
    ),
    "balanced": (
        ("Tapestry_Relic", "SanctumMerchantExtraOptions", "SanctumHonourResistance", 2),
        ("Tapestry_Relic", "SanctumBossIncreasedDamageTaken", "SanctumMerchantReducedCosts", 2),
        ("Amphora_Relic", "SanctumMaximumHonour", "SanctumHonourResistance", 2),
        ("Urn_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 6),
        ("Seal_Relic", "SanctumMovementSpeed", "SanctumRelicQuantity", 6),
        ("Urn_Relic", "SanctumMaximumHonour", "SanctumRelicQuantity", 2),
        ("Coffer_Relic", "SanctumMonstersIncreasedDamageTaken", "SanctumAvoidAfflictionChance", 1),
    ),
}

_GOAL_PRIORITY_MOD_TYPES: dict[RelicGoal, tuple[str, ...]] = {
    "honour_cap": (
        "SanctumHonourResistance",
        "SanctumMaximumHonour",
        "SanctumMerchantExtraOptions",
    ),
    "boss_carry": (
        "SanctumBossIncreasedDamageTaken",
        "SanctumHonourResistance",
        "SanctumMovementSpeed",
    ),
    "quant_farm": (
        "SanctumRelicQuantity",
        "SanctumMovementSpeed",
        "SanctumMerchantExtraOptions",
        "SanctumHonourResistance",
    ),
    "speed_run": (
        "SanctumMovementSpeed",
        "SanctumMerchantExtraOptions",
        "SanctumHonourResistance",
    ),
    "balanced": (
        "SanctumHonourResistance",
        "SanctumRelicQuantity",
        "SanctumMovementSpeed",
        "SanctumMerchantExtraOptions",
    ),
}


def _compile_relic_plan_regex(
    goal: RelicGoal,
    placed_mod_types: Sequence[str],
    catalog: Mapping[str, _RelicBaseRecord],
    *,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
) -> CompiledStashRegex:
    """Compile a verified <=50-char Sekhema stash regex against SQLite Relic `mod_tiers`."""
    samples_by_mtype: dict[str, list[str]] = {}
    for rec in catalog.values():
        for fam in (*rec.prefixes, *rec.suffixes):
            bucket = samples_by_mtype.setdefault(fam.mod_type, [])
            for tier in fam.tiers:
                lo_s, hi_s = _render_roll_endpoints(tier.stat_text)
                for s in (lo_s, hi_s):
                    if s not in bucket:
                        bucket.append(s)

    priority_types = list(dict.fromkeys([*_GOAL_PRIORITY_MOD_TYPES[goal], *placed_mod_types]))
    all_placed_set = set(placed_mod_types) | set(_GOAL_PRIORITY_MOD_TYPES[goal])

    def _attempt(selected_types: Sequence[str], neutral_types: set[str]) -> CompiledStashRegex:
        target_groups = [
            (mt, samples_by_mtype[mt])
            for mt in selected_types
            if mt in samples_by_mtype and samples_by_mtype[mt]
        ]
        neg_texts = [
            *_TOOLTIP_BOILERPLATE,
            *[
                smp
                for mt, samps in samples_by_mtype.items()
                if mt not in neutral_types
                for smp in samps
            ],
        ]
        return compile_minimal_stash_regex(
            f"sekhema_relic_{goal}",
            target_groups,
            neg_texts,
            negate=False,
            max_chars=max_chars,
            usage_note=(
                f"Paste into PoE2 Stash/Vendor Search to highlight {goal} Sekhema Relics "
                f"(strictly <= {max_chars} chars, 0 false negatives against SQLite mod_tiers)."
            ),
        )

    # First try exact full placed target set; if >50c or FN>0, fall back to core goal priorities
    ordered_placed = list(dict.fromkeys(placed_mod_types))
    full_rx = _attempt(ordered_placed, all_placed_set)
    if full_rx.within_client_limit and full_rx.false_negatives == 0:
        return full_rx

    core_types = list(_GOAL_PRIORITY_MOD_TYPES[goal])
    core_rx = _attempt(core_types, all_placed_set)
    if core_rx.within_client_limit and core_rx.false_negatives == 0:
        return core_rx

    best_rx = core_rx
    kept: list[str] = []
    for mt in priority_types:
        trial = [*kept, mt]
        rx = _attempt(trial, all_placed_set)
        if rx.within_client_limit and rx.false_negatives == 0:
            kept = trial
            best_rx = rx
    return best_rx


def plan_relics(
    goal: str = "honour_cap",
    *,
    altar: str = "full",
    cols: int | None = None,
    rows: int | None = None,
    blocked_cells: Sequence[tuple[int, int]] | None = None,
    honour_res_cap: float = POE2_HONOUR_RESISTANCE_CAP,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    db_path: Path | str | None = None,
) -> RelicPlanReport:
    """Synthesize a goal-optimal, exact 2D-packed PoE2 0.5.5 Sekhema Relic Altar loadout."""
    resolved_goal = resolve_relic_goal(goal)
    catalog = get_relic_catalog(db_path)

    # Synthesize SQLite-verified candidate pool for the goal and solve exact 2D placement
    synth_candidates: list[RelicCandidate] = []
    for slug, p_type, s_type, max_copies in _GOAL_CANDIDATE_RECIPES[resolved_goal]:
        rec = catalog.get(slug)
        if rec is None:
            continue
        if p_type not in rec.prefix_by_type or s_type not in rec.suffix_by_type:
            continue
        for c_idx in range(1, max_copies + 1):
            synth_candidates.append(_synthesize_sqlite_relic(rec, p_type, s_type, copy_idx=c_idx))

    packed = pack_relics(
        candidates=synth_candidates,
        goal=resolved_goal,
        altar=altar,
        cols=cols,
        rows=rows,
        blocked_cells=blocked_cells,
        honour_res_cap=honour_res_cap,
        db_path=db_path,
    )

    # Summarize per-shape exact Prefix/Suffix mod probabilities from SQLite mod_tiers
    grouped_by_slug: dict[str, list[PlacedRelic]] = {}
    placed_mod_types: list[str] = []
    for p in packed.placed:
        grouped_by_slug.setdefault(p.base_group_slug, []).append(p)
        if p.prefix_mod_type and p.prefix_mod_type not in placed_mod_types:
            placed_mod_types.append(p.prefix_mod_type)
        if p.suffix_mod_type and p.suffix_mod_type not in placed_mod_types:
            placed_mod_types.append(p.suffix_mod_type)

    shape_odds: list[RelicShapeRollingOdds] = []
    for slug, items in grouped_by_slug.items():
        rec = catalog[slug]
        p_types = list(dict.fromkeys(it.prefix_mod_type for it in items if it.prefix_mod_type))
        s_types = list(dict.fromkeys(it.suffix_mod_type for it in items if it.suffix_mod_type))
        p_any_w = sum(
            rec.prefix_by_type[mt].total_weight for mt in p_types if mt in rec.prefix_by_type
        )
        s_any_w = sum(
            rec.suffix_by_type[mt].total_weight for mt in s_types if mt in rec.suffix_by_type
        )
        p_t1_w = sum(
            rec.prefix_by_type[mt].tiers[0].weight
            for mt in p_types
            if mt in rec.prefix_by_type and rec.prefix_by_type[mt].tiers
        )
        s_t1_w = sum(
            rec.suffix_by_type[mt].tiers[0].weight
            for mt in s_types
            if mt in rec.suffix_by_type and rec.suffix_by_type[mt].tiers
        )
        p_any_prob = p_any_w / rec.prefix_total_weight if rec.prefix_total_weight > 0 else 0.0
        s_any_prob = s_any_w / rec.suffix_total_weight if rec.suffix_total_weight > 0 else 0.0
        comb_prob = p_any_prob * s_any_prob
        shape_odds.append(
            RelicShapeRollingOdds(
                relic_base=rec.base_name,
                base_group_slug=rec.slug,
                size_class=rec.size_class,
                width=rec.width,
                height=rec.height,
                copies_in_loadout=len(items),
                target_prefix_mod_types=p_types,
                target_suffix_mod_types=s_types,
                target_prefix_stat_texts=[
                    rec.prefix_by_type[mt].t1_stat_text
                    for mt in p_types
                    if mt in rec.prefix_by_type
                ],
                target_suffix_stat_texts=[
                    rec.suffix_by_type[mt].t1_stat_text
                    for mt in s_types
                    if mt in rec.suffix_by_type
                ],
                prefix_any_tier_probability_pct=round(100.0 * p_any_prob, 4),
                suffix_any_tier_probability_pct=round(100.0 * s_any_prob, 4),
                combined_1p1s_any_tier_pct=round(100.0 * comb_prob, 4),
                expected_rolls_1p1s=round(1.0 / comb_prob, 2) if comb_prob > 0 else None,
                prefix_t1_probability_pct=(
                    round(100.0 * p_t1_w / rec.prefix_total_weight, 4)
                    if rec.prefix_total_weight > 0
                    else 0.0
                ),
                suffix_t1_probability_pct=(
                    round(100.0 * s_t1_w / rec.suffix_total_weight, 4)
                    if rec.suffix_total_weight > 0
                    else 0.0
                ),
            )
        )

    stash_rx = _compile_relic_plan_regex(
        resolved_goal, placed_mod_types, catalog, max_chars=max_chars
    )

    sekhema_notes = [
        "Honour Resistance caps at 75% (raisable up to 90% only via Large Relic '+% to Maximum "
        "Honour Resistance' suffixes); never spend extra altar cells on Honour Res beyond cap.",
        "Mod-pool exclusivity (SQLite 0.5.5): Movement Speed & Monster Relic Quantity roll ONLY "
        "on Small Relics (Urn 1x2, Seal 2x1); Merchant +1 Choice & Bosses Take Increased Damage "
        "roll ONLY on Medium Relics (Amphora 1x3, Tapestry 3x1).",
        "Zarokh Farming Breakpoint: >=120% increased Quantity of Relics dropped by Monsters pushes "
        "Zarokh, the Temporal into dropping double Unique Relics "
        "(Against the Darkness / The Last Flame).",
    ]

    return RelicPlanReport(
        patch=POE2_PATCH,
        goal=resolved_goal,
        altar_preset=packed.altar_preset,
        cols=packed.cols,
        rows=packed.rows,
        honour_res_cap=packed.honour_res_cap,
        packed_altar=packed,
        shape_odds=shape_odds,
        stash_regex=stash_rx,
        all_bases=list_relic_bases(db_path),
        sekhema_notes=sekhema_notes,
    )


def inspect_relic(
    relic: str,
    *,
    db_path: Path | str | None = None,
) -> RelicInspectReport:
    """Inspect any of the 7 PoE2 0.5.5 Sekhema Relic shapes with exact grid size & mod odds."""
    catalog = get_relic_catalog(db_path)
    slug = resolve_relic_slug(relic, catalog)
    rec = catalog[slug]

    exclusive_note = {
        "small": (
            "Small Relic (2 cells): exclusive home of Movement Speed (prefix) and Monster Relic "
            "Quantity (suffix) — core filler for >=120% Zarokh Unique Relic farming & speed runs."
        ),
        "medium": (
            "Medium Relic (3 cells): exclusive home of Merchant +1 Choice & Bosses Take Increased "
            "Damage (prefixes), plus up to +40% Honour Resistance (suffix — caps 75% in 2 relics)."
        ),
        "large": (
            "Large Relic (4 cells): exclusive home of +% Maximum Honour Resistance (raises 75% "
            "cap), Avoid Affliction, Monsters Take Increased Damage, and +4 Rooms Revealed."
        ),
    }[rec.size_class]

    notes = [
        f"Exact non-rotatable grid footprint from SQLite ({rec.dds_file}): "
        f"{rec.width} cols x {rec.height} rows ({rec.width * rec.height} cells).",
        exclusive_note,
        "Non-Unique Sekhema Relics roll as Magic (1 Prefix + 1 Suffix); roll probabilities below "
        "reflect exact SQLite Patch 0.5.5 normal-pool weights (excluding corrupted jewel mods).",
    ]

    return RelicInspectReport(
        patch=POE2_PATCH,
        relic_base=rec.base_name,
        base_group_slug=rec.slug,
        zh_name=rec.zh_name,
        size_class=rec.size_class,
        width=rec.width,
        height=rec.height,
        cell_area=rec.width * rec.height,
        can_rotate=False,
        drop_level=rec.drop_level,
        dds_file=rec.dds_file,
        max_magic_prefixes=1,
        max_magic_suffixes=1,
        prefix_family_count=len(rec.prefixes),
        suffix_family_count=len(rec.suffixes),
        prefix_total_weight=rec.prefix_total_weight,
        suffix_total_weight=rec.suffix_total_weight,
        prefixes=list(rec.prefixes),
        suffixes=list(rec.suffixes),
        excluded_corrupted_mod_count=rec.excluded_corrupted_count,
        notes=notes,
    )


def run_relic_tool(
    mode: RelicToolMode = "plan",
    *,
    goal: str = "honour_cap",
    altar: str = "full",
    cols: int | None = None,
    rows: int | None = None,
    blocked_cells: Sequence[tuple[int, int]] | None = None,
    honour_res_cap: float = POE2_HONOUR_RESISTANCE_CAP,
    item_text: str | None = None,
    candidates: Sequence[RelicCandidate | Mapping[str, Any]] | None = None,
    relic: str | None = None,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    db_path: Path | str | None = None,
) -> RelicPlanReport | RelicPackReport | RelicInspectReport:
    """Unified entrypoint for CLI (`poe2 wiki relic`) and MCP (`poe2_relic_plan`)."""
    if mode == "plan":
        return plan_relics(
            goal=goal,
            altar=altar,
            cols=cols,
            rows=rows,
            blocked_cells=blocked_cells,
            honour_res_cap=honour_res_cap,
            max_chars=max_chars,
            db_path=db_path,
        )
    if mode == "pack":
        return pack_relics(
            item_text=item_text,
            candidates=candidates,
            goal=goal,
            altar=altar,
            cols=cols,
            rows=rows,
            blocked_cells=blocked_cells,
            honour_res_cap=honour_res_cap,
            db_path=db_path,
        )
    if mode == "inspect":
        if not relic or not relic.strip():
            raise ValueError(
                "`relic` (e.g. 'tapestry', 'urn', '圣经圣物', '3x1') is required for inspect mode."
            )
        return inspect_relic(relic, db_path=db_path)
    raise ValueError(
        f"Unsupported relic tool mode {mode!r}; expected 'plan', 'pack', or 'inspect'."
    )


__all__ = [
    "ALTAR_PRESETS",
    "ALL_RELIC_SLUGS",
    "POE2_HONOUR_RESISTANCE_CAP",
    "POE2_HONOUR_RESISTANCE_HARD_MAX",
    "POE2_ZAROKH_DOUBLE_UNIQUE_QUANT_BREAKPOINT",
    "RELIC_BASE_ALIASES",
    "RELIC_GOAL_ALIASES",
    "PlacedRelic",
    "RelicAltarTotals",
    "RelicBaseSummary",
    "RelicCandidate",
    "RelicGoal",
    "RelicInspectReport",
    "RelicModFamily",
    "RelicModTier",
    "RelicPackReport",
    "RelicPlanReport",
    "RelicShapeRollingOdds",
    "RelicSizeClass",
    "RelicStats",
    "RelicToolMode",
    "UnplacedRelic",
    "get_relic_catalog",
    "inspect_relic",
    "list_relic_bases",
    "pack_relics",
    "parse_relic_candidates",
    "plan_relics",
    "resolve_altar_dimensions",
    "resolve_relic_goal",
    "resolve_relic_slug",
    "run_relic_tool",
    "split_multi_item_clipboard",
]
