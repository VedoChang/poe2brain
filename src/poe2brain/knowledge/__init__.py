# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pillar 1: PoE2 game knowledge, FTS5 search, and anti-hallucination mechanics rules."""

from __future__ import annotations

import importlib
from typing import Any

_MODULE_EXPORTS: dict[str, tuple[str, ...]] = {
    "poe2brain.knowledge.db": (
        "GAMEDATA_TABLES",
        "GamedataDB",
        "GamedataHealth",
    ),
    "poe2brain.knowledge.meta": (
        "AscendancyChoiceOption",
        "AscendancyDetail",
        "AscendancyInspection",
        "AscendancyNotable",
        "AscendancyShareEntry",
        "AscendancySmallPassive",
        "AscendancySummary",
        "AscendancyTierEntry",
        "ClassShareEntry",
        "ClassSummary",
        "LadderLeaderEntry",
        "LadderMetaReport",
        "LadderModeSnapshot",
        "MetaDemandSignal",
        "MetaService",
    ),
    "poe2brain.knowledge.regex": (
        "POE2_COMPACT_REGEX_MAX_CHARS",
        "POE2_STASH_REGEX_MAX_CHARS",
        "REGEX_PRESETS",
        "WAYSTONE_REVIVES_BY_MOD_COUNT",
        "CompiledStashRegex",
        "DetectedWaystoneHazard",
        "HazardSeverity",
        "PoE2RegexResult",
        "PresetSummary",
        "RegexClause",
        "RegexDomain",
        "RegexTestItemResult",
        "SearchEvaluationResult",
        "WaystoneReviveRule",
        "build_poe2_regex",
        "build_revive_schedule",
        "compile_int_range_regex",
        "compile_minimal_stash_regex",
        "evaluate_poe2_search_regex",
        "list_all_presets",
        "resolve_preset",
        "validate_poe2_regex_syntax",
        "waystone_revives_for_mod_count",
    ),
    "poe2brain.knowledge.relic": (
        "RelicGoal",
        "RelicInspectReport",
        "RelicPackReport",
        "RelicPlanReport",
        "RelicToolMode",
        "inspect_relic",
        "pack_relics",
        "plan_relics",
        "run_relic_tool",
    ),
    "poe2brain.knowledge.service": (
        "AugmentSummary",
        "BaseItemInspection",
        "GemInspection",
        "KeywordEntry",
        "KnowledgeService",
        "MechanicExplanation",
        "RuneforgeRecipeSummary",
        "TopAffixSummary",
        "UniqueInspection",
        "extract_query_tokens",
        "sanitize_fts5_query",
    ),
    "poe2brain.knowledge.tablet": (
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
        "run_tablet_tool",
    ),
}

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    name: (mod_name, name)
    for mod_name, names in _MODULE_EXPORTS.items()
    for name in names
}

__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
