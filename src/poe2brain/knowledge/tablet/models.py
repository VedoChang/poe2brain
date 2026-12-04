# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Typed models and records for PoE2 0.5.5 Precursor Tablet planning, inspection & regexes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.waystone_regex import CompiledStashRegex
from poe2brain.models.common import Poe2Model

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


@dataclass(frozen=True, slots=True)
class _RegexPresetSpec:
    name: str
    default_tablets: tuple[str, ...]
    target_mod_ids: tuple[str, ...]
    description: str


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
