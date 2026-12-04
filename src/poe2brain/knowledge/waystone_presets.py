# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Static PoE2 0.5.5 Waystone hazard definitions, revive schedules, and stash regex presets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

POE2_STASH_REGEX_MAX_CHARS: int = 50

# Official PoE2 0.5.5 Waystone revive scaling (`min(5, max(0, 6 - mod_count))`).
WAYSTONE_REVIVES_BY_MOD_COUNT: dict[int, int] = {
    0: 5,
    1: 5,
    2: 4,
    3: 3,
    4: 2,
    5: 1,
    6: 0,
}

WAYSTONE_REVIVE_LABELS: dict[int, tuple[str, str | None]] = {
    0: ("Normal (0 mods)", None),
    1: ("Magic (1 mod)", None),
    2: ("Magic (2 mods)", None),
    3: ("Rare (3 mods)", None),
    4: ("Rare (4 mods)", "2 revives left — sweet spot for safe XP / progression mapping."),
    5: ("Rare (5 mods)", "Only 1 revive — avoid rippy monster crit/pen combos."),
    6: (
        "Rare / Corrupted (6+ mods)",
        "0 REVIVES (1-portal mode): a single death bricks the map and forfeits Tablet uses!",
    ),
}

_STANDARD_TOOLTIP_BOILERPLATE: tuple[str, ...] = (
    "Item Class: Waystones",
    "Item Class: Tablet",
    "Rarity: Rare",
    "Rarity: Magic",
    "Rarity: Normal",
    "Waystone (Tier 15)",
    "Waystone (Tier 16)",
    "Waystone Tier: 15",
    "Revives Available: 2 (augmented)",
    "Pack Size: +24% (augmented)",
    "Magic Monsters: +35% (augmented)",
    "Rare Monsters: +70% (augmented)",
    "Waystone Drop Chance: +185% (augmented)",
    "Item Rarity: +42% (augmented)",
    "Monster Rarity: +32% (augmented)",
    "Monster Effectiveness: +45% (augmented)",
    "Can be used in a Map Device, allowing you to enter a Map. Waystones can only be used once.",
    "Can be used in a personal Map Device to add modifiers to a Map.",
)

HazardSeverity = Literal["brick", "dangerous", "annoying"]

TABLET_REGEX_PRESETS: dict[str, tuple[str, ...]] = {
    "expedition_verisium": (
        "Logbooks",
        "Verisium",
        "Increased Rarity",
        "Rare Monsters",
        "Runic Monsters",
    ),
    "ritual_nameless": (
        "Omen",
        "Tribute",
        "Reroll",
        "Defer",
        "Nameless",
    ),
    "breach_juice": (
        "Wombgifts",
        "Hiveblood",
        "Pack Size",
        "Rare Breach",
        "Vruun",
    ),
    "delirium_splinters": (
        "Simulacrum Splinters",
        "Delirium",
        "Pack Size",
        "Rare Monsters",
    ),
    "boss_irradiated": (
        "Quantity of Waystones",
        "Pack Size in Map",
        "Rarity of Items",
        "Rare Monsters",
        "Boss",
    ),
    "abyss_farm": (
        "Desecrated Currency",
        "four additional Abysses",
        "Abyss Pits",
        "Abyssal Depths",
        "Pack Size",
    ),
    "temple_farm": (
        "Crystal from Vaal Beacons",
        "Vaal Beacon Unique",
        "Vaal Beacon Chests",
        "Pack Size",
    ),
}

DEFAULT_TABLET_KEYWORDS: tuple[str, ...] = (
    "Quantity of Waystones",
    "Pack Size in Map",
    "Simulacrum Splinters",
    "Wombgifts",
    "Omen",
    "Logbooks",
)

RELIC_REGEX_PRESETS: dict[str, tuple[str, ...]] = {
    "sekhema_starter": (
        "Honour Resistance",
        "Maximum Honour",
        "Merchant has",
    ),
    "sekhema_quant_farm": (
        "Quantity of Relics",
        "Movement Speed",
        "Merchant has",
    ),
    "sekhema_speed_carry": (
        "Movement Speed",
        "Bosses take",
        "Merchant has",
        "Honour Resistance",
    ),
}

VENDOR_REGEX_PRESETS: dict[str, tuple[tuple[str, str], ...]] = {
    "campaign_caster": (
        ("ms_boots", r"[23][05]%.*mov"),
        ("skill_lvl", r"level of all.*spell"),
        ("spirit", r"spirit"),
        ("cast_spd", r"cast sp"),
    ),
    "campaign_attack": (
        ("ms_boots", r"[23][05]%.*mov"),
        ("phys_dmg", r"adds.*phys"),
        ("atk_spd", r"attack sp"),
        ("skill_lvl", r"level of all (proj|mel)"),
    ),
    "campaign_minion": (
        ("ms_boots", r"[23][05]%.*mov"),
        ("minion_lvl", r"level of all min"),
        ("spirit", r"spirit"),
    ),
    "boots_ms": (("ms_20plus", r"[23][05]% increased mov"),),
    "salvage_sockets": (
        ("superior", r"superior"),
        ("sockets", r"sockets:"),
    ),
}


@dataclass(frozen=True, slots=True)
class _HazardDefinition:
    hazard_id: str
    mod_types: tuple[str, ...]
    synthetic_samples: tuple[str, ...]
    default_severity: HazardSeverity
    reason: str


_KNOWN_HAZARDS: dict[str, _HazardDefinition] = {
    "less_recovery_rate": _HazardDefinition(
        hazard_id="less_recovery_rate",
        mod_types=("MapPlayerRecoveryRate",),
        synthetic_samples=(),
        default_severity="brick",
        reason="Slashes Life, Energy Shield, and Mana recovery/regen/leech rate by up to 40%.",
    ),
    "cannot_leech": _HazardDefinition(
        hazard_id="cannot_leech",
        mod_types=(),
        synthetic_samples=(
            "Monsters cannot be Leeched from",
            "Cannot Leech Life or Mana from Monsters",
        ),
        default_severity="brick",
        reason="Disables Life/Mana/ES Leech sustain completely.",
    ),
    "mana_siphon_ground": _HazardDefinition(
        hazard_id="mana_siphon_ground",
        mod_types=("MapSpreadManaSiphonGround", "MapAbyssModManaSiphonGround"),
        synthetic_samples=("Area has patches of Mana Siphoning Ground",),
        default_severity="brick",
        reason="Drains 1,200 Mana/min + Lightning DoT; drains Archmage/MoM EHP pool to zero.",
    ),
    "elemental_penetration": _HazardDefinition(
        hazard_id="elemental_penetration",
        mod_types=("MapMonstersElementalPenetration",),
        synthetic_samples=(),
        default_severity="brick",
        reason="Monster Damage Penetrates 6–14% Elemental Resistances, bypassing overcap.",
    ),
    "minus_max_resists": _HazardDefinition(
        hazard_id="minus_max_resists",
        mod_types=("MapPlayerMaximumResists",),
        synthetic_samples=(),
        default_severity="brick",
        reason="(-8 to -3)% maximum Player Resistances (~12–32% more elemental damage taken).",
    ),
    "elemental_weakness": _HazardDefinition(
        hazard_id="elemental_weakness",
        mod_types=("MapPlayerElementalWeakness",),
        synthetic_samples=(),
        default_severity="brick",
        reason=(
            "Curses player with Elemental Weakness, uncapping elemental resists unless overcapped."
        ),
    ),
    "monster_crit": _HazardDefinition(
        hazard_id="monster_crit",
        mod_types=("MapMonsterCritIncrease",),
        synthetic_samples=(),
        default_severity="brick",
        reason=(
            "Monsters gain up to +240% Crit Chance and +25% Crit Damage Bonus (one-shot spikes)."
        ),
    ),
    "monster_stun_buildup": _HazardDefinition(
        hazard_id="monster_stun_buildup",
        mod_types=("MapMonsterStunBuildup",),
        synthetic_samples=(),
        default_severity="brick",
        reason="Monsters gain +50–100% Stun Buildup; deadly chain-stuns on CI (Life=1) & casters.",
    ),
    "abyss_no_damage_cycle": _HazardDefinition(
        hazard_id="abyss_no_damage_cycle",
        mod_types=("MapAbyssDamageCycle",),
        synthetic_samples=(),
        default_severity="brick",
        reason="Players and Minions deal NO damage for 3 out of every 10 seconds.",
    ),
    "crit_damage_reduction": _HazardDefinition(
        hazard_id="crit_damage_reduction",
        mod_types=("MapMonstersBaseSelfCriticalMultiplier",),
        synthetic_samples=(),
        default_severity="dangerous",
        reason="Monsters take up to 30% reduced Extra Damage from Critical Hits.",
    ),
    "enfeeble_curse": _HazardDefinition(
        hazard_id="enfeeble_curse",
        mod_types=("MapPlayerEnfeeble",),
        synthetic_samples=(),
        default_severity="dangerous",
        reason="Periodic Enfeeble curse reduces Hit Damage and Critical Hit Multiplier.",
    ),
    "extra_chaos_damage": _HazardDefinition(
        hazard_id="extra_chaos_damage",
        mod_types=("MapMonsterDamageAsChaos",),
        synthetic_samples=(),
        default_severity="brick",
        reason=("Monsters deal Extra Chaos Damage (Chaos deals 2x damage to non-CI ES in 0.5.5)."),
    ),
    "bleed_on_hit": _HazardDefinition(
        hazard_id="bleed_on_hit",
        mod_types=("MapMonsterBleeding",),
        synthetic_samples=(),
        default_severity="dangerous",
        reason="Monster Bleeding bypasses Energy Shield directly to Life in PoE2 0.5.5.",
    ),
    "poison_on_hit": _HazardDefinition(
        hazard_id="poison_on_hit",
        mod_types=("MapMonsterPoisoning",),
        synthetic_samples=(),
        default_severity="brick",
        reason="Monster Poison bypasses Energy Shield directly to Life on non-CI ES builds.",
    ),
    "ignited_ground": _HazardDefinition(
        hazard_id="ignited_ground",
        mod_types=("MapSpreadBurningGround",),
        synthetic_samples=(),
        default_severity="annoying",
        reason="Ignited Ground continuously interrupts Energy Shield Recharge.",
    ),
    "monster_accuracy": _HazardDefinition(
        hazard_id="monster_accuracy",
        mod_types=("MapMonsterAccuracy",),
        synthetic_samples=(),
        default_severity="dangerous",
        reason="Monsters have +10–40% Accuracy Rating, cutting Evasion mitigation.",
    ),
    "less_cooldown_recovery": _HazardDefinition(
        hazard_id="less_cooldown_recovery",
        mod_types=("MapPlayerCooldownRecovery",),
        synthetic_samples=(),
        default_severity="brick",
        reason="Players have 15–30% less Cooldown Recovery Rate.",
    ),
    "temporal_chains": _HazardDefinition(
        hazard_id="temporal_chains",
        mod_types=("MapPlayerTemporalChains",),
        synthetic_samples=(),
        default_severity="annoying",
        reason="Periodic Temporal Chains slows Action Speed.",
    ),
    "reduced_flask_charges": _HazardDefinition(
        hazard_id="reduced_flask_charges",
        mod_types=("MapPlayerFlaskChargeGain",),
        synthetic_samples=(),
        default_severity="dangerous",
        reason="Players gain 20–35% reduced Flask Charges.",
    ),
    "ailment_stun_threshold": _HazardDefinition(
        hazard_id="ailment_stun_threshold",
        mod_types=("MapMonsterStunAilmentThreshold",),
        synthetic_samples=(),
        default_severity="dangerous",
        reason="Monsters gain up to +79% Ailment and Stun Threshold.",
    ),
}

DEFAULT_MAPPER_HAZARDS: tuple[str, ...] = (
    "less_recovery_rate",
    "minus_max_resists",
    "elemental_penetration",
    "elemental_weakness",
    "monster_crit",
    "abyss_no_damage_cycle",
)


def waystone_revives_for_mod_count(mod_count: int) -> int:
    """Return PoE2 0.5.5 revives available for a Waystone with `mod_count` explicit mods."""
    if mod_count <= 0:
        return 5
    return min(5, max(0, 6 - mod_count))
