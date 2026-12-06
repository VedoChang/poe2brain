# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.models.common import Poe2Model

MechanicVerifyStatus = Literal["verified", "conflict", "static_only"]


class MechanicVerificationItem(Poe2Model):
    slug: str
    title: str
    category: str | None = None
    status: MechanicVerifyStatus = "static_only"
    checks_passed: int = 0
    checks_failed: int = 0
    probes: list[str] = Field(default_factory=list)
    conflict_details: list[str] = Field(default_factory=list)


class MechanicVerificationReport(Poe2Model):
    patch: str = POE2_PATCH
    topic: str | None = None
    pob2_available: bool = False
    checked_cards: int = 0
    verified_count: int = 0
    static_only_count: int = 0
    conflict_count: int = 0
    conflicts: list[MechanicVerificationItem] = Field(default_factory=list)
    cards: list[MechanicVerificationItem] = Field(default_factory=list)
    elapsed_ms: float = 0.0


class CompanionSummary(Poe2Model):
    id: str
    name: str
    monster_category: str
    is_tameable_beast: bool = False
    spectre_spirit: int | None = None
    companion_spirit_pct: float | None = None
    life_mult: float = 1.0
    damage_mult: float = 1.0
    attack_time: float = 1.5
    move_speed: int = 0
    resists: dict[str, int] = Field(default_factory=dict)
    spawn_locations: list[str] = Field(default_factory=list)
    monster_tags: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    source_ref: str = "PoB2 Data/Spectres.lua"


class CompanionSearchReport(Poe2Model):
    patch: str = POE2_PATCH
    query: str | None = None
    tameable_only: bool = False
    category: str | None = None
    total_catalog: int = 0
    total_tameable_beasts: int = 0
    matched_count: int = 0
    count: int = 0
    companions: list[CompanionSummary] = Field(default_factory=list)
    tame_beast_rule: str = (
        "Tame Beast captures Rare Beast-category monsters as a Reviving Companion "
        "(reserves % Spirit; default limit 1 Companion). Bind Spectre binds any "
        "non-unique Spectre-eligible monster for flat Spirit."
    )


class KnowledgeRecord(Poe2Model):
    id: str
    kind: str
    title: str
    summary: str
    category: str | None = None
    patch: str = POE2_PATCH
    score: float | None = None
    source_ref: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class MechanicFact(Poe2Model):
    slug: str
    title: str
    category: str | None = None
    poe1_trap: str
    poe2_live_rule: str
    formula_expr: str | None = None
    source_ref: str
    patch_verified: str = POE2_PATCH


class GemSummary(Poe2Model):
    id: str
    name: str
    gem_kind: str
    support_tier: int | None = None
    max_copies_per_char: int | None = None
    spirit_cost: int | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    stat_lines: list[str] = Field(default_factory=list)


class BaseItemSummary(Poe2Model):
    id: str
    name: str
    item_class: str
    poe2db_slug: str | None = None
    drop_level: int = 1
    max_prefixes: int = 3
    max_suffixes: int = 3
    tags: list[str] = Field(default_factory=list)
    implicits: list[str] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)
    is_live_poe2: bool = True


class UniqueSummary(Poe2Model):
    id: str
    name: str
    base_type: str
    item_class: str | None = None
    is_chanceable: bool | None = None
    implicits: list[str] = Field(default_factory=list)
    explicits: list[str] = Field(default_factory=list)
    price_exalted: float | None = None
