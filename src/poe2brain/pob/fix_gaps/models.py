# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Typed models for PoE2 0.5.5 resistance and attribute gap repair."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from poe2brain.models.common import Poe2Model

GapFixStage = Literal["quest_rewards", "rune_swaps", "jewellery_catalysts", "passive_nodes"]
GapFixCategory = Literal["resistance", "attribute", "mixed"]


class BuildDeficits(Poe2Model):
    fire_resist_gap: float = 0.0
    cold_resist_gap: float = 0.0
    lightning_resist_gap: float = 0.0
    chaos_resist_gap: float = 0.0
    str_gap: int = 0
    dex_gap: int = 0
    int_gap: int = 0

    def has_any_gap(self) -> bool:
        return (
            self.fire_resist_gap > 0.0
            or self.cold_resist_gap > 0.0
            or self.lightning_resist_gap > 0.0
            or self.chaos_resist_gap > 0.0
            or self.str_gap > 0
            or self.dex_gap > 0
            or self.int_gap > 0
        )


class GapFixStep(Poe2Model):
    stage: GapFixStage
    category: GapFixCategory
    action: str
    slot_or_target: str
    gains: dict[str, float] = Field(default_factory=dict)
    cost_summary: str
    verified_in_pob: bool = False


class GapFixReport(Poe2Model):
    slot_name: str = "main"
    target_ele_resist: float = 75.0
    target_chaos_resist: float = 60.0
    attr_buffer: int = 0
    chaos_immune: bool = False
    deficits_before: BuildDeficits
    deficits_after: BuildDeficits
    all_gaps_resolved: bool = True
    pob_verified: bool = False
    pob_verified_resists_after: dict[str, float] = Field(default_factory=dict)
    pob_verified_attributes_after: dict[str, int] = Field(default_factory=dict)
    steps: list[GapFixStep] = Field(default_factory=list)
    next_gear_recommendations: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    applied: bool = False
    applied_mutations: list[str] = Field(default_factory=list)
