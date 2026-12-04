# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Map Device 3-slot farming goal blueprints and fallback slot definitions for PoE2 0.5.5."""

from __future__ import annotations

from dataclasses import dataclass

from poe2brain.knowledge.tablet.models import TabletBudget, TabletGoal


@dataclass(frozen=True, slots=True)
class _SlotBlueprint:
    slug: str
    role: str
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
