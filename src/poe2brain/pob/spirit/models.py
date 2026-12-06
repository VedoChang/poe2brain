# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Typed models and objective normalization for PoE2 0.5.5 Spirit reservation optimization."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from poe2brain.models.common import Poe2Model

SpiritObjective = Literal["balanced", "dps", "ehp"]
SpiritRole = Literal["core", "dps", "ehp", "sustain", "utility"]


def normalize_spirit_objective(objective: str) -> SpiritObjective:
    norm = objective.strip().lower()
    if norm in ("dps", "fulldps", "full_dps", "totaldps", "offence", "offense"):
        return "dps"
    if norm in ("ehp", "totalehp", "total_ehp", "defence", "defense", "tank"):
        return "ehp"
    if norm in ("balanced", "both", "hybrid"):
        return "balanced"
    raise ValueError(
        f"Unsupported objective {objective!r} "
        "(expected 'balanced', 'dps'/'FullDPS', or 'ehp'/'TotalEHP')."
    )


class SpiritSourceRow(Poe2Model):
    source_type: str
    source_label: str
    amount: float
    mod_type: str = "BASE"


class SpiritBreakdownEntry(Poe2Model):
    label: str
    group_index: int | None = None
    slot_name: str | None = None
    flat_reserved: int = 0
    percent_reserved: float = 0.0
    support_flat_reserved: int = 0
    total_reserved: int = 0
    item_granted: bool = False
    no_reservation: bool = False
    weapon_set: Literal["Set 1", "Set 2", "Both"] = "Both"
    source_item_name: str | None = None
    support_adders: list[str] = Field(default_factory=list)


class WeaponSetSpiritPool(Poe2Model):
    weapon_set: Literal[1, 2]
    spirit_calculated: bool = False
    spirit_total: int = 0
    spirit_reserved: int = 0
    spirit_unreserved: int = 0
    is_overflowing: bool = False
    ws2_populated: bool = False
    ws2_tree_configured: bool = False
    overlap_explained: bool = False
    active_skill_names: list[str] = Field(default_factory=list)


class SpiritSkillReservation(Poe2Model):
    skill_name: str
    group_index: int | None = None
    slot_name: str | None = None
    cost: int = 0
    base_flat: float = 0.0
    base_percent: float = 0.0
    flat_reserved: int = 0
    percent_reserved: float = 0.0
    support_flat_reserved: int = 0
    enabled: bool = True
    weapon_set: Literal["Set 1", "Set 2", "Both"] = "Both"
    active_in_weapon_set: bool = True
    support_adders: list[str] = Field(default_factory=list)
    source_item_name: str | None = None
    item_granted: bool = False
    no_reservation: bool = False
    duplicate_of_item_grant: bool = False
    is_equipped: bool = True
    is_locked_include: bool = False
    value_score: float = 0.0
    role: SpiritRole = "utility"
    rationale: str = ""


class SpiritBreakpoint(Poe2Model):
    kind: Literal["resolve_overflow", "unlock_skill", "none"] = "none"
    additional_spirit_needed: int = 0
    target_skill: str | None = None
    target_skill_cost: int | None = None
    ways_to_gain: list[str] = Field(default_factory=list)


class SpiritOptimizationReport(Poe2Model):
    slot_name: str = "main"
    objective: SpiritObjective = "balanced"
    active_weapon_set: Literal[1, 2] = 1
    extra_spirit: int = 0
    capacity: int = 0
    ws2_populated: bool = False
    ws2_tree_configured: bool = False
    spirit_overloaded: bool = False
    weapon_set_pools: list[WeaponSetSpiritPool] = Field(default_factory=list)
    spirit_sources: list[SpiritSourceRow] = Field(default_factory=list)
    spirit_breakdown: list[SpiritBreakdownEntry] = Field(default_factory=list)
    duplicate_granted_skills: list[str] = Field(default_factory=list)
    current_reservations: list[SpiritSkillReservation] = Field(default_factory=list)
    selected_skills: list[SpiritSkillReservation] = Field(default_factory=list)
    dropped_skills: list[SpiritSkillReservation] = Field(default_factory=list)
    added_candidates: list[SpiritSkillReservation] = Field(default_factory=list)
    reserved_after: int = 0
    unreserved_after: int = 0
    total_value_score: float = 0.0
    infeasible_locks: bool = False
    infeasible_reason: str | None = None
    next_breakpoint: SpiritBreakpoint
    applied: bool = False
    applied_changes: list[str] = Field(default_factory=list)
    pob_verified_unreserved_after: int | None = None
    notes: list[str] = Field(default_factory=list)
