# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exact 0/1 integer knapsack Spirit reservation auditor & optimizer for PoE2 0.5.5."""

from __future__ import annotations

from poe2brain.pob.spirit.knapsack import solve_spirit_knapsack
from poe2brain.pob.spirit.models import (
    SpiritBreakpoint,
    SpiritObjective,
    SpiritOptimizationReport,
    SpiritRole,
    SpiritSkillReservation,
    SpiritSourceRow,
    WeaponSetSpiritPool,
    normalize_spirit_objective,
)
from poe2brain.pob.spirit.optimizer import (
    _build_spirit_gain_ways,
    _matches_weapon_set,
    optimize_spirit_reservations,
)
from poe2brain.pob.spirit.scoring import (
    _AUTO_CANDIDATE_NAMES,
    _CURATED_SPIRIT_PROFILES,
    MeasuredSpiritImpact,
    _detect_archetype,
    _lookup_skill_mechanics,
    _score_spirit_skill,
    measure_spirit_skills_in_pob,
)

__all__ = [
    "MeasuredSpiritImpact",
    "SpiritBreakpoint",
    "SpiritObjective",
    "SpiritOptimizationReport",
    "SpiritRole",
    "SpiritSkillReservation",
    "SpiritSourceRow",
    "WeaponSetSpiritPool",
    "_AUTO_CANDIDATE_NAMES",
    "_CURATED_SPIRIT_PROFILES",
    "_build_spirit_gain_ways",
    "_detect_archetype",
    "_lookup_skill_mechanics",
    "_matches_weapon_set",
    "_score_spirit_skill",
    "measure_spirit_skills_in_pob",
    "normalize_spirit_objective",
    "optimize_spirit_reservations",
    "solve_spirit_knapsack",
]
