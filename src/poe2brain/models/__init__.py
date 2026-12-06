# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib
from typing import Any

_MODULE_EXPORTS: dict[str, tuple[str, ...]] = {
    "poe2brain.models.builds": (
        "BuildSlotComparison",
        "BuildStats",
        "CalcBreakdownReport",
        "CalcModProvenanceRow",
        "CalcSourceTotal",
        "CalcStatMatch",
        "CharacterTimelinePoint",
        "CharacterTimelineReport",
        "CurrentSupportImpact",
        "DefensivePassiveRespecOption",
        "DewateredAudit",
        "EquipmentSlotDiff",
        "GoldRespecEstimate",
        "HcRipAuditReport",
        "HcRipRisk",
        "ItemUpgradeDiff",
        "RadiusJewelCandidate",
        "RadiusJewelRankingReport",
        "SkillGroupDiff",
        "SlotStatWeights",
        "StatWeightEntry",
        "StrippedPobFlag",
        "SupportGemCandidate",
        "SupportGemRankingReport",
        "WhatIfPieceAttribution",
        "WhatIfReport",
        "WhatIfScenarioPoint",
    ),
    "poe2brain.models.common": (
        "AffixSide",
        "EngineStatus",
        "Poe2Model",
        "PriceAmount",
        "SaleType",
        "StatRollRange",
        "UpdateStatus",
    ),
    "poe2brain.models.crafting": (
        "CraftActionEval",
        "CraftPlanResult",
        "CraftPolicyStep",
        "ModTierSpec",
        "TradeVsCraftComparison",
    ),
    "poe2brain.models.filters": (
        "BeamSpec",
        "BuildFilterContext",
        "ColorVisionDeficiency",
        "CvdPairSeparation",
        "CvdThemeAuditReport",
        "FilterCompileResult",
        "FilterDiagnostic",
        "FilterHealReport",
        "FilterValidationReport",
        "GeneratedSoundClip",
        "MinimapIconSpec",
        "RgbaColor",
        "SemanticDropTier",
        "SoundPackManifest",
        "SoundPackStyle",
        "SoundSynthesisParams",
        "StrictnessTier",
        "TierVisualStyle",
        "VisualThemeSpec",
    ),
    "poe2brain.models.items": (
        "ItemRarity",
        "ItemRequirements",
        "ModDomain",
        "ParsedItem",
        "ParsedMod",
    ),
    "poe2brain.models.knowledge": (
        "BaseItemSummary",
        "GemSummary",
        "KnowledgeRecord",
        "MechanicFact",
        "UniqueSummary",
    ),
    "poe2brain.models.ninja": (
        "NinjaBuildEntry",
        "NinjaBuildSearchReport",
        "NinjaCharacterImport",
        "NinjaClassStatistic",
        "NinjaEquippedItemSummary",
        "NinjaFacetCount",
        "NinjaSkillGroupSummary",
        "NinjaSnapshotInfo",
        "NinjaSnapshotStateReport",
        "NinjaStatSummary",
        "ProtobufDictionaryRef",
        "ProtobufDimensionCount",
        "ProtobufSearchResult",
    ),
    "poe2brain.models.trade": (
        "CurrencyQuote",
        "PriceCheckResult",
        "PriceDistribution",
        "TradeListing",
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
