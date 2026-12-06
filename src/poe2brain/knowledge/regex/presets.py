# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pure-data presets, bilingual mod/slot aliases, and Waystone hazard catalogs for PoE2 regex."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

HazardSeverity = Literal["brick", "dangerous", "annoying"]
RegexDomain = Literal[
    "auto",
    "item",
    "equipment",
    "vendor",
    "waystone",
    "tablet",
    "relic",
    "jewel",
    "flask",
    "charm",
    "gem",
    "stash",
]

# Official PoE2 Endgame Revive Schedule (0..6 modifiers -> 5..0 revives).
WAYSTONE_REVIVES_BY_MOD_COUNT: dict[int, int] = {
    0: 5,
    1: 5,
    2: 4,
    3: 3,
    4: 2,
    5: 1,
    6: 0,
}

WAYSTONE_REVIVE_LABELS: dict[int, str] = {
    0: "Normal (0 mods) — 5 revives (6 total portals)",
    1: "Magic (1 mod) — 5 revives (6 total portals)",
    2: "Magic (2 mods) — 4 revives (5 total portals)",
    3: "Rare (3 mods) — 3 revives (4 total portals)",
    4: "Rare (4 mods) — 2 revives (3 total portals)",
    5: "Rare (5 mods) — 1 revive (2 total portals)",
    6: "Rare (6 mods) — 0 revives (1 portal, hardcore single-try)",
}


def waystone_revives_for_mod_count(mod_count: int) -> int:
    """Return PoE2 Waystone Revives Available for a given explicit modifier count (0..6+)."""
    if mod_count <= 0:
        return 5
    if mod_count >= 6:
        return 0
    return WAYSTONE_REVIVES_BY_MOD_COUNT[mod_count]


@dataclass(frozen=True)
class RegexPresetSpec:
    """Declarative preset across all top PoE2 stash/vendor/map/tablet/relic/gear regex use cases."""

    name: str
    domain: RegexDomain
    description: str
    item_classes: tuple[str, ...] = ()
    base_names: tuple[str, ...] = ()
    must_match: tuple[str, ...] = ()
    any_match: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    rarity: tuple[str, ...] = ()
    min_ilvl: int | None = None
    max_ilvl: int | None = None
    min_quality: int | None = None
    min_sockets: int | None = None
    min_tier: int | None = None
    max_tier: int | None = None
    min_revives: int | None = None
    max_revives: int | None = None
    min_waystone_drop: int | None = None
    min_pack_size: int | None = None
    min_item_rarity: int | None = None
    min_uses: int | None = None
    min_gem_level: int | None = None
    delirious: bool | None = None
    corrupted: bool | None = None
    unidentified: bool | None = None
    exceptional: bool | None = None


@dataclass(frozen=True)
class HazardDefinition:
    """Verified Waystone modifier family that can brick or endanger specific PoE2 archetypes."""

    hazard_id: str
    mod_types: tuple[str, ...]
    archetypes: tuple[str, ...]
    severity_by_archetype: dict[str, HazardSeverity]
    reason: str
    mitigation: str
    synthetic_samples: tuple[str, ...] = ()


# 20 verified PoE2 Waystone hazards (strictly opt-in; PoE1 Reflect does NOT exist in PoE2).
KNOWN_WAYSTONE_HAZARDS: tuple[HazardDefinition, ...] = (
    HazardDefinition(
        hazard_id="less_recovery_rate",
        mod_types=("MapPlayerRecoveryRate",),
        archetypes=("ci", "es", "archmage_mom", "mana_stacker", "life_regen", "leech", "all"),
        severity_by_archetype={
            "ci": "brick",
            "es": "brick",
            "archmage_mom": "brick",
            "mana_stacker": "brick",
            "life_regen": "brick",
            "leech": "dangerous",
            "all": "dangerous",
        },
        reason="Slashes Life, Energy Shield, and Mana recovery/regen/leech rate by up to 40%.",
        mitigation="Skip on ES/CI/Regen builds or over-cap flat recovery.",
    ),
    HazardDefinition(
        hazard_id="cannot_leech",
        mod_types=(),
        archetypes=("leech", "attack", "es_leech"),
        severity_by_archetype={"leech": "brick", "es_leech": "brick", "attack": "dangerous"},
        reason="Monsters cannot be Leeched from — bricks Life/Mana/ES leech sustain.",
        mitigation="Reroll Waystone or swap to Flask/Regen/Gain-on-Hit sustain.",
        synthetic_samples=(
            "Monsters cannot be Leeched from",
            "Cannot Leech Life or Mana from Monsters",
        ),
    ),
    HazardDefinition(
        hazard_id="mana_siphon_ground",
        mod_types=("MapSpreadManaSiphonGround", "MapAbyssModManaSiphonGround"),
        archetypes=("archmage_mom", "mana_stacker"),
        severity_by_archetype={"archmage_mom": "brick", "mana_stacker": "brick"},
        reason="Drains Mana rapidly + Lightning DoT; empties Archmage/MoM EHP pools.",
        mitigation="Avoid on Mana-stacking / Mind over Matter builds.",
        synthetic_samples=("Area has patches of Mana Siphoning Ground",),
    ),
    HazardDefinition(
        hazard_id="elemental_penetration",
        mod_types=("MapMonstersElementalPenetration",),
        archetypes=("ci", "es", "life", "armour_block", "all"),
        severity_by_archetype={
            "ci": "brick",
            "es": "brick",
            "life": "dangerous",
            "armour_block": "dangerous",
            "all": "dangerous",
        },
        reason="Monster Damage Penetrates 6–14% Elemental Resistances, bypassing overcap.",
        mitigation="Use raw EHP/Deflection/Block or avoid stacking with -max res.",
    ),
    HazardDefinition(
        hazard_id="minus_max_resists",
        mod_types=("MapPlayerMaximumResists",),
        archetypes=("ci", "es", "life", "armour_block", "all"),
        severity_by_archetype={
            "ci": "brick",
            "es": "brick",
            "life": "dangerous",
            "armour_block": "dangerous",
            "all": "dangerous",
        },
        reason="(-8 to -3)% maximum Player Resistances (~12–32% more elemental damage taken).",
        mitigation="Pair with +max res sources or avoid stacking with Ele Pen / Extra Ele Damage.",
    ),
    HazardDefinition(
        hazard_id="elemental_weakness",
        mod_types=("MapPlayerElementalWeakness",),
        archetypes=("ci", "es", "life", "all"),
        severity_by_archetype={
            "ci": "brick",
            "es": "dangerous",
            "life": "dangerous",
            "all": "annoying",
        },
        reason="Curses player with Elemental Weakness, uncapping resistances unless overcapped.",
        mitigation="Overcap Ele Res by +30% or run Curse-effect reduction.",
    ),
    HazardDefinition(
        hazard_id="monster_crit",
        mod_types=("MapMonsterCritIncrease",),
        archetypes=("es", "ci", "evasion", "life", "armour_block"),
        severity_by_archetype={
            "evasion": "brick",
            "es": "dangerous",
            "ci": "dangerous",
            "life": "dangerous",
            "armour_block": "annoying",
        },
        reason="Monsters gain up to +240% Crit Chance and +25% Crit Damage Bonus.",
        mitigation="Stack Reduced Extra Damage from Critical Hits or avoid with Extra Ele Damage.",
    ),
    HazardDefinition(
        hazard_id="monster_stun_buildup",
        mod_types=("MapMonsterStunBuildup",),
        archetypes=("ci", "es", "evasion"),
        severity_by_archetype={"ci": "brick", "es": "brick", "evasion": "dangerous"},
        reason="Monsters gain +50–100% Stun Buildup; deadly chain-stuns on CI (Life=1) & casters.",
        mitigation="Run Stun Threshold from ES or Stone Charm, or exclude via regex.",
    ),
    HazardDefinition(
        hazard_id="abyss_no_damage_cycle",
        mod_types=("MapAbyssDamageCycle",),
        archetypes=("ci", "es", "leech", "all"),
        severity_by_archetype={"ci": "brick", "es": "brick", "leech": "brick", "all": "dangerous"},
        reason="Players and Minions deal NO damage for 3 out of every 10 seconds.",
        mitigation="Exclude on fast mapping and leech builds.",
    ),
    HazardDefinition(
        hazard_id="crit_damage_reduction",
        mod_types=("MapMonstersBaseSelfCriticalMultiplier",),
        archetypes=("crit",),
        severity_by_archetype={"crit": "brick"},
        reason="Monsters take up to 30% reduced Extra Damage from Critical Hits.",
        mitigation="Reroll on Crit-scaling builds.",
    ),
    HazardDefinition(
        hazard_id="enfeeble_curse",
        mod_types=("MapPlayerEnfeeble",),
        archetypes=("attack", "evasion", "crit", "caster"),
        severity_by_archetype={
            "attack": "dangerous",
            "crit": "dangerous",
            "evasion": "annoying",
            "caster": "annoying",
        },
        reason="Periodic Enfeeble curse reduces Hit Damage and Critical Hit Multiplier.",
        mitigation="Reduce Curse effect on you or accept slower clear.",
    ),
    HazardDefinition(
        hazard_id="extra_chaos_damage",
        mod_types=("MapMonsterDamageAsChaos",),
        archetypes=("es", "life"),
        severity_by_archetype={"es": "dangerous", "life": "annoying"},
        reason="Monsters deal Extra Chaos Damage (Chaos deals 2x damage to non-CI ES).",
        mitigation="Cap Chaos Resistance or run Chaos Inoculation.",
    ),
    HazardDefinition(
        hazard_id="bleed_on_hit",
        mod_types=("MapMonsterBleeding",),
        archetypes=("es", "life"),
        severity_by_archetype={"es": "dangerous", "life": "annoying"},
        reason="Monster Bleeding bypasses Energy Shield directly to Life.",
        mitigation="Run Staunching Charm or Chaos Inoculation (immune via ES-only hit rules).",
    ),
    HazardDefinition(
        hazard_id="poison_on_hit",
        mod_types=("MapMonsterPoisoning",),
        archetypes=("es", "life"),
        severity_by_archetype={"es": "dangerous", "life": "annoying"},
        reason="Monster Poison bypasses Energy Shield directly to Life on non-CI ES builds.",
        mitigation="Run Antidote Charm, cap Chaos Res, or run Chaos Inoculation.",
    ),
    HazardDefinition(
        hazard_id="ignited_ground",
        mod_types=("MapSpreadBurningGround",),
        archetypes=("ci", "es", "all"),
        severity_by_archetype={"ci": "dangerous", "es": "dangerous", "all": "annoying"},
        reason="Ignited Ground continuously interrupts Energy Shield Recharge.",
        mitigation="Run ES Recharge start or ground-ailment immunity.",
    ),
    HazardDefinition(
        hazard_id="monster_accuracy",
        mod_types=("MapMonsterAccuracy",),
        archetypes=("evasion", "acrobatics"),
        severity_by_archetype={"evasion": "brick", "acrobatics": "brick"},
        reason="Monsters have +10–40% Accuracy Rating, cutting Evasion mitigation.",
        mitigation="Avoid stacking with Monster Crit on pure Evasion builds.",
    ),
    HazardDefinition(
        hazard_id="less_cooldown_recovery",
        mod_types=("MapPlayerCooldownRecovery",),
        archetypes=("archmage_mom", "trigger", "cooldown", "caster"),
        severity_by_archetype={
            "cooldown": "brick",
            "trigger": "brick",
            "archmage_mom": "dangerous",
            "caster": "annoying",
        },
        reason="Players have 15–30% less Cooldown Recovery Rate.",
        mitigation="Avoid on Cast-on-Crit/Shock/Freeze or Temporalis cooldown builds.",
    ),
    HazardDefinition(
        hazard_id="temporal_chains",
        mod_types=("MapPlayerTemporalChains",),
        archetypes=("all", "evasion", "attack", "caster"),
        severity_by_archetype={
            "all": "annoying",
            "evasion": "dangerous",
            "attack": "annoying",
            "caster": "annoying",
        },
        reason="Periodic Temporal Chains slows Action Speed.",
        mitigation="Run Slow potency reduction or Silver Charm.",
    ),
    HazardDefinition(
        hazard_id="reduced_flask_charges",
        mod_types=("MapPlayerFlaskChargeGain",),
        archetypes=("archmage_mom", "mana_stacker", "life"),
        severity_by_archetype={
            "archmage_mom": "brick",
            "mana_stacker": "brick",
            "life": "annoying",
        },
        reason="Players gain 20–35% reduced Flask Charges.",
        mitigation="Skip on heavy Mana-Flask or Olroth's Resolve builds.",
    ),
    HazardDefinition(
        hazard_id="ailment_stun_threshold",
        mod_types=("MapMonsterStunAilmentThreshold",),
        archetypes=("ailment", "freeze", "shock", "ignite", "bleed", "poison"),
        severity_by_archetype={
            "ailment": "brick",
            "freeze": "brick",
            "shock": "brick",
            "ignite": "dangerous",
            "bleed": "dangerous",
            "poison": "dangerous",
        },
        reason="Monsters gain up to +79% Ailment and Stun Threshold.",
        mitigation="Skip on Herald/Cast-on-Freeze/Shock builds.",
    ),
)

DEFAULT_MAPPER_HAZARDS: tuple[str, ...] = (
    "less_recovery_rate",
    "minus_max_resists",
    "elemental_penetration",
    "elemental_weakness",
    "monster_crit",
    "abyss_no_damage_cycle",
)

ARCHETYPE_ALIASES: dict[str, tuple[str, ...]] = {
    "es_ci": ("ci", "es"),
    "ci": ("ci", "es"),
    "es": ("es",),
    "energy_shield": ("es",),
    "chaos_inoculation": ("ci", "es"),
    "mana_heavy": ("archmage_mom", "mana_stacker"),
    "archmage": ("archmage_mom", "mana_stacker"),
    "archmage_mom": ("archmage_mom", "mana_stacker"),
    "mom": ("archmage_mom", "mana_stacker"),
    "mana_stacker": ("mana_stacker",),
    "leech_dependent": ("leech",),
    "leech": ("leech",),
    "es_leech": ("es_leech", "es"),
    "armour_block": ("armour_block",),
    "armour": ("armour_block",),
    "block": ("armour_block",),
    "crit": ("crit",),
    "attack_evasion": ("attack", "evasion"),
    "evasion": ("evasion",),
    "acrobatics": ("acrobatics", "evasion"),
    "attack": ("attack",),
    "caster": ("caster",),
    "trigger": ("trigger", "cooldown"),
    "cooldown": ("cooldown",),
    "ailment": ("ailment",),
    "freeze": ("freeze", "ailment"),
    "shock": ("shock", "ailment"),
    "minion": ("minion",),
    "life": ("life",),
    "life_regen": ("life_regen", "life"),
}

# ---------------------------------------------------------------------------
# Unified Curated Presets Across ALL Top Community PoE2 Regex Use Cases
# ---------------------------------------------------------------------------
REGEX_PRESETS: dict[str, RegexPresetSpec] = {
    # === Equipment & Crafting Bases ===
    "boots_ms_30": RegexPresetSpec(
        name="boots_ms_30",
        domain="item",
        description="Boots with >=30% Movement Speed (rolling / dump-tab triage).",
        item_classes=("Boots",),
        must_match=("movement speed >= 30",),
    ),
    "boots_endgame": RegexPresetSpec(
        name="boots_endgame",
        domain="item",
        description="ilvl 82+ Boots with >=30% Movement Speed and high Life or Energy Shield.",
        item_classes=("Boots",),
        min_ilvl=82,
        must_match=("movement speed >= 30",),
        any_match=(
            "maximum life >= 80",
            "maximum energy shield >= 40",
            "increased energy shield >= 60",
        ),
    ),
    "exceptional_quality": RegexPresetSpec(
        name="exceptional_quality",
        domain="item",
        description="Exceptional bases or items with 21%+ Quality for high-end crafting.",
        any_match=("quality >= 21", "exceptional"),
    ),
    "high_ilvl_bases": RegexPresetSpec(
        name="high_ilvl_bases",
        domain="item",
        description="ilvl 82+ Normal/Magic uncorrupted crafting bases.",
        rarity=("normal", "magic"),
        min_ilvl=82,
        corrupted=False,
    ),
    "caster_weapon": RegexPresetSpec(
        name="caster_weapon",
        domain="item",
        description="Wands/Staves/Foci with +Level of Spell Skills and Spell Damage or Cast Speed.",
        item_classes=("Wands", "Staves", "Foci"),
        must_match=("to level of all",),
        any_match=("increased spell damage", "increased cast speed", "gain.*as extra"),
    ),
    "spirit_gear": RegexPresetSpec(
        name="spirit_gear",
        domain="item",
        description="Amulets, Body Armours, and Sceptres with +Spirit rolls.",
        item_classes=("Amulets", "Body Armours", "Sceptres"),
        must_match=("to spirit",),
    ),
    "chaos_res_gear": RegexPresetSpec(
        name="chaos_res_gear",
        domain="item",
        description="Rare gear with >=20% Chaos Resistance.",
        rarity=("rare",),
        must_match=("chaos resistance >= 20",),
    ),
    # === Vendor Shopping (poe2.re/vendor top profiles) ===
    "campaign_caster": RegexPresetSpec(
        name="campaign_caster",
        domain="vendor",
        description=(
            "Campaign caster vendor scan: +Spell Skills, Move Speed, Spirit, Cast Speed, Spell Dmg."
        ),
        any_match=(
            "to level of all spell skills",
            "movement speed",
            "to spirit",
            "cast speed",
            "spell damage",
        ),
    ),
    "campaign_attack": RegexPresetSpec(
        name="campaign_attack",
        domain="vendor",
        description=(
            "Campaign attack vendor scan: Phys Damage, Attack/Move Speed, +Projectile/Melee Skills."
        ),
        any_match=(
            "increased physical damage",
            "adds.*physical damage",
            "attack speed",
            "movement speed",
            "to level of all projectile skills",
            "to level of all melee skills",
        ),
    ),
    "campaign_minion": RegexPresetSpec(
        name="campaign_minion",
        domain="vendor",
        description="Campaign minion vendor scan: +Minion Skills, Spirit, Allies dmg, Move Speed.",
        any_match=(
            "to level of all minion skills",
            "to spirit",
            "allies in your presence",
            "movement speed",
        ),
    ),
    "boots_ms": RegexPresetSpec(
        name="boots_ms",
        domain="vendor",
        description="Vendor Boots scan highlighting >=20% Movement Speed.",
        item_classes=("Boots",),
        must_match=("movement speed >= 20",),
    ),
    "salvage_sockets": RegexPresetSpec(
        name="salvage_sockets",
        domain="vendor",
        description="Salvage Bench scan: 2+ Rune Sockets OR Quality gear for Artificer/Scrap.",
        any_match=("sockets >= 2", "quality >= 1"),
    ),
    "endgame_bases": RegexPresetSpec(
        name="endgame_bases",
        domain="vendor",
        description="Endgame vendor scan: ilvl 82+ bases with +Skills, Spirit, or >=30% MS.",
        min_ilvl=82,
        any_match=("to level of all", "to spirit", "movement speed >= 30"),
    ),
    # === Waystones / Maps (Juicing & Filtering First!) ===
    "t15_juiced": RegexPresetSpec(
        name="t15_juiced",
        domain="waystone",
        description="Tier 15–16 Rare Waystones with Pack Size >= 20% or Item Rarity >= 40%.",
        min_tier=15,
        rarity=("rare",),
        any_match=("pack size >= 20", "item rarity >= 40"),
    ),
    "t15_6mod_juice": RegexPresetSpec(
        name="t15_6mod_juice",
        domain="waystone",
        description="Tier 15–16 6-mod Rare Waystones (0 Revives) with >=120% Waystone Drop Chance.",
        min_tier=15,
        rarity=("rare",),
        max_revives=0,
        min_waystone_drop=120,
    ),
    "t15_safe_xp": RegexPresetSpec(
        name="t15_safe_xp",
        domain="waystone",
        description="Tier 15+ uncorrupted Waystones with >=2 Revives for safe XP pushing.",
        min_tier=15,
        min_revives=2,
        corrupted=False,
    ),
    "t16_delirious": RegexPresetSpec(
        name="t16_delirious",
        domain="waystone",
        description="Tier 16 Delirious Waystones ready for endgame juicing.",
        min_tier=16,
        delirious=True,
    ),
    "waystone_sustain": RegexPresetSpec(
        name="waystone_sustain",
        domain="waystone",
        description="Waystones with >=120% Waystone Drop Chance AND >=20% Pack Size.",
        min_waystone_drop=120,
        min_pack_size=20,
    ),
    "unidentified_t15": RegexPresetSpec(
        name="unidentified_t15",
        domain="waystone",
        description="Unidentified Tier 15+ Waystones for bulk rolling.",
        min_tier=15,
        unidentified=True,
    ),
    # === Precursor Tablets (synced with tablet/data.py) ===
    "expedition_verisium": RegexPresetSpec(
        name="expedition_verisium",
        domain="tablet",
        description="Expedition Tablets: Logbooks, Runic duplication, Verisium, Pack Size.",
        base_names=("Expedition Precursor Tablet",),
        any_match=("logbooks", "duplicate runic", "verisium", "pack size"),
    ),
    "breach_juice": RegexPresetSpec(
        name="breach_juice",
        domain="tablet",
        description="Breach Tablets: Wombgifts, Hiveblood, Breach Pack Size, Rare Breach Monsters.",
        base_names=("Breach Precursor Tablet",),
        any_match=("wombgifts", "hiveblood", "breaches in map have", "pack size"),
    ),
    "ritual_nameless": RegexPresetSpec(
        name="ritual_nameless",
        domain="tablet",
        description="Ritual Tablets: Deferring Tribute, free Rerolls, Reappear sooner, Pack Size.",
        base_names=("Ritual Precursor Tablet",),
        any_match=("deferring favours", "rerolled at ritual", "reappear", "pack size"),
    ),
    "delirium_splinters": RegexPresetSpec(
        name="delirium_splinters",
        domain="tablet",
        description="Delirium Tablets: Simulacrum Splinters, Mirror Shards, Fracturing Mirrors.",
        base_names=("Delirium Precursor Tablet",),
        any_match=(
            "simulacrum splinters",
            "mirror shards",
            "fracturing mirrors",
            "delirium monsters",
        ),
    ),
    "boss_irradiated": RegexPresetSpec(
        name="boss_irradiated",
        domain="tablet",
        description="Overseer/Irradiated Tablets: Map Boss drops, Experience, Pack Size.",
        base_names=("Overseer Precursor Tablet", "Precursor Tablet"),
        any_match=("dropped by map bosses", "pack size", "rarity of items found in map"),
    ),
    "abyss_farm": RegexPresetSpec(
        name="abyss_farm",
        domain="tablet",
        description="Abyss Tablets: Abyssal Depths, Desecrated Currency, Additional Rares/Pits.",
        base_names=("Abyss Precursor Tablet",),
        any_match=(
            "abyssal depths",
            "desecrated currency",
            "spawned from abysses",
            "twice as likely",
        ),
    ),
    "temple_farm": RegexPresetSpec(
        name="temple_farm",
        domain="tablet",
        description="Temple Tablets: Vaal Beacons Unique Monster, Crystal, Rare Chests, Packs.",
        base_names=("Temple Precursor Tablet",),
        any_match=(
            "vaal beacon unique",
            "additional crystal",
            "vaal beacon chests",
            "around vaal beacons",
        ),
    ),
    # === Trial of the Sekhemas Relics ===
    "sekhema_starter": RegexPresetSpec(
        name="sekhema_starter",
        domain="relic",
        description="Starter Sekhema Relics: Honour Resistance, Max Honour, Merchant extra choice.",
        any_match=("honour resistance", "maximum honour", "merchant has"),
    ),
    "sekhema_quant_farm": RegexPresetSpec(
        name="sekhema_quant_farm",
        domain="relic",
        description="Sekhema Quantity Relics: Quantity of Relics, Move Speed, Merchant choice.",
        any_match=("quantity of relics", "movement speed", "merchant has"),
    ),
    "sekhema_boss_carry": RegexPresetSpec(
        name="sekhema_boss_carry",
        domain="relic",
        description="Zarokh Boss Carry Relics: Bosses take more Damage, Move Speed, Honour Res.",
        any_match=("bosses take", "movement speed", "honour resistance"),
    ),
    "sekhema_speed_run": RegexPresetSpec(
        name="sekhema_speed_run",
        domain="relic",
        description="Sekhema speed-run Relics: Move Speed, Additional Rooms, Merchant choices.",
        any_match=("movement speed", "additional rooms are revealed", "merchant has"),
    ),
    # === Jewels & Time-Lost Jewels ===
    "jewel_crit": RegexPresetSpec(
        name="jewel_crit",
        domain="jewel",
        description="Crit Jewels: Critical Hit Chance AND Critical Damage Bonus.",
        must_match=("critical hit chance", "critical damage bonus"),
    ),
    "jewel_es_caster": RegexPresetSpec(
        name="jewel_es_caster",
        domain="jewel",
        description="ES Caster Sapphire/Diamond Jewels: Maximum Energy Shield AND Spell/Cast/Crit.",
        must_match=("maximum energy shield",),
        any_match=("spell damage", "cast speed", "critical hit chance", "critical damage bonus"),
    ),
    "jewel_minion": RegexPresetSpec(
        name="jewel_minion",
        domain="jewel",
        description="Minion Jewels: Minion Damage, Attack/Cast Speed, Minion Life/Resistances.",
        any_match=("minions deal", "minions have", "minion"),
    ),
    "jewel_attack": RegexPresetSpec(
        name="jewel_attack",
        domain="jewel",
        description="Attack Ruby/Emerald Jewels: Attack/Proj/Bow/Melee Damage + Attack Speed.",
        any_match=("attack damage", "projectile damage", "bow damage", "melee damage"),
        must_match=("attack speed",),
    ),
    "timelost_notable": RegexPresetSpec(
        name="timelost_notable",
        domain="jewel",
        description="Time-Lost Jewels granting Notable Passive Skills in Radius bonuses.",
        base_names=("Time-Lost",),
        must_match=("notable passive skills in radius",),
    ),
    # === Flasks, Charms & Gems ===
    "flask_instant_life": RegexPresetSpec(
        name="flask_instant_life",
        domain="flask",
        description="Life Flasks with Instant Recovery and Charge/Recovery suffix.",
        item_classes=("Life Flasks",),
        must_match=("instant",),
    ),
    "charm_utility": RegexPresetSpec(
        name="charm_utility",
        domain="charm",
        description="Utility Charms with Increased Charges or Duration.",
        item_classes=("Charms",),
        any_match=("increased charges", "increased duration", "guard"),
    ),
    "gem_20_20": RegexPresetSpec(
        name="gem_20_20",
        domain="gem",
        description="Level 20+ and Quality 20%+ Skill/Support/Spirit Gems.",
        min_gem_level=20,
        min_quality=20,
    ),
    "gem_5link": RegexPresetSpec(
        name="gem_5link",
        domain="gem",
        description="5-Socket (5-Link) Skill/Meta Gems.",
        min_sockets=5,
    ),
}

# Domain-grouped preset views for validation and discoverability.
TABLET_REGEX_PRESETS: dict[str, tuple[str, ...]] = {
    k: v.any_match for k, v in REGEX_PRESETS.items() if v.domain == "tablet"
}
RELIC_REGEX_PRESETS: dict[str, tuple[str, ...]] = {
    k: v.any_match for k, v in REGEX_PRESETS.items() if v.domain == "relic"
}
VENDOR_REGEX_PRESETS: dict[str, tuple[str, ...]] = {
    k: (*v.must_match, *v.any_match) for k, v in REGEX_PRESETS.items() if v.domain == "vendor"
}

PRESET_ALIASES: dict[str, str] = {
    "boots": "boots_ms_30",
    "boots_30": "boots_ms_30",
    "移速鞋": "boots_ms_30",
    "30移速鞋": "boots_ms_30",
    "exceptional": "exceptional_quality",
    "品质底材": "exceptional_quality",
    "卓越底材": "exceptional_quality",
    "bases": "high_ilvl_bases",
    "82底材": "high_ilvl_bases",
    "caster": "campaign_caster",
    "开荒法系": "campaign_caster",
    "attack": "campaign_attack",
    "开荒攻击": "campaign_attack",
    "minion": "campaign_minion",
    "开荒召唤": "campaign_minion",
    "salvage": "salvage_sockets",
    "拆解": "salvage_sockets",
    "打孔拆解": "salvage_sockets",
    "juiced": "t15_juiced",
    "t15": "t15_juiced",
    "6mod": "t15_6mod_juice",
    "六词": "t15_6mod_juice",
    "六词引路石": "t15_6mod_juice",
    "safe_xp": "t15_safe_xp",
    "升级安全图": "t15_safe_xp",
    "delirious": "t16_delirious",
    "迷雾t16": "t16_delirious",
    "sustain": "waystone_sustain",
    "断图": "waystone_sustain",
    "sekhema_honour_cap": "sekhema_starter",
    "sekhema_quant": "sekhema_quant_farm",
    "sekhema_boss": "sekhema_boss_carry",
    "sekhema_speed": "sekhema_speed_run",
    "丝克玛开荒": "sekhema_starter",
    "圣物数量": "sekhema_quant_farm",
    "暴击珠宝": "jewel_crit",
    "护盾珠宝": "jewel_es_caster",
    "召唤珠宝": "jewel_minion",
    "失落时间珠宝": "timelost_notable",
    "20/20宝石": "gem_20_20",
    "五孔宝石": "gem_5link",
    "5l": "gem_5link",
}

# ---------------------------------------------------------------------------
# Bilingual EN/ZH + Slang Alias Tables for Natural Mod & Slot Resolution
# ---------------------------------------------------------------------------
MOD_QUERY_ALIASES: dict[str, str] = {
    # English shorthands
    "ms": "increased movement speed",
    "move speed": "increased movement speed",
    "movement": "increased movement speed",
    "life": "maximum life",
    "max life": "maximum life",
    "hp": "maximum life",
    "mana": "maximum mana",
    "max mana": "maximum mana",
    "es": "energy shield",
    "max es": "maximum energy shield",
    "flat es": "to maximum energy shield",
    "% es": "increased energy shield",
    "spirit": "to spirit",
    "iir": "increased rarity of items",
    "rarity": "increased rarity of items",
    "item rarity": "increased rarity of items",
    "as": "increased attack speed",
    "aps": "increased attack speed",
    "attack speed": "increased attack speed",
    "cs": "increased cast speed",
    "cast speed": "increased cast speed",
    "crit": "critical hit chance",
    "crit chance": "critical hit chance",
    "crit multi": "critical damage bonus",
    "crit dmg": "critical damage bonus",
    "crit damage": "critical damage bonus",
    "all res": "to all elemental resistances",
    "ele res": "to all elemental resistances",
    "fire res": "to fire resistance",
    "cold res": "to cold resistance",
    "light res": "to lightning resistance",
    "lightning res": "to lightning resistance",
    "chaos res": "to chaos resistance",
    "all attr": "to all attributes",
    "all attributes": "to all attributes",
    "str": "to strength",
    "dex": "to dexterity",
    "int": "to intelligence",
    "phys": "physical damage",
    "flat phys": "adds.*physical damage",
    "phys %": "increased physical damage",
    "spell dmg": "increased spell damage",
    "ele dmg": "elemental damage",
    "life regen": "life regeneration",
    "mana regen": "mana regeneration rate",
    "+skills": "to level of all",
    "skill level": "to level of all",
    "+spell": "to level of all spell skills",
    "spell skills": "to level of all spell skills",
    "+fire": "to level of all fire spell skills",
    "+cold": "to level of all cold spell skills",
    "+lightning": "to level of all lightning spell skills",
    "+chaos": "to level of all chaos spell skills",
    "+phys": "to level of all physical spell skills",
    "+minion": "to level of all minion skills",
    "minion skills": "to level of all minion skills",
    "+melee": "to level of all melee skills",
    "melee skills": "to level of all melee skills",
    "+proj": "to level of all projectile skills",
    "projectile skills": "to level of all projectile skills",
    "honour res": "to honour resistance",
    "honor res": "to honour resistance",
    "max honour": "maximum honour",
    "relic quant": "quantity of relics",
    "merchant": "merchant has",
    "cannot leech": "cannot be leeched from",
    "no leech": "cannot be leeched from",
    "less recovery": "less recovery rate of life and energy shield",
    "max res": "maximum player resistances",
    "ele pen": "penetrates.*elemental resistances",
    "ele weak": "elemental weakness",
    "temp chains": "temporal chains",
    "stun buildup": "stun buildup",
    # Chinese terms
    "移速": "increased movement speed",
    "移动速度": "increased movement speed",
    "跑速": "increased movement speed",
    "生命": "maximum life",
    "最大生命": "maximum life",
    "血量": "maximum life",
    "魔力": "maximum mana",
    "蓝量": "maximum mana",
    "能量护盾": "energy shield",
    "护盾": "energy shield",
    "精魂": "to spirit",
    "精神": "to spirit",
    "物品稀有度": "increased rarity of items",
    "稀有度": "increased rarity of items",
    "攻速": "increased attack speed",
    "攻击速度": "increased attack speed",
    "施法速度": "increased cast speed",
    "暴击": "critical hit chance",
    "暴击率": "critical hit chance",
    "爆伤": "critical damage bonus",
    "暴击伤害": "critical damage bonus",
    "全抗": "to all elemental resistances",
    "元素抗性": "to all elemental resistances",
    "火抗": "to fire resistance",
    "火焰抗性": "to fire resistance",
    "冰抗": "to cold resistance",
    "冰霜抗性": "to cold resistance",
    "电抗": "to lightning resistance",
    "闪电抗性": "to lightning resistance",
    "混沌抗": "to chaos resistance",
    "混沌抗性": "to chaos resistance",
    "全属性": "to all attributes",
    "力量": "to strength",
    "敏捷": "to dexterity",
    "智慧": "to intelligence",
    "法术伤害": "increased spell damage",
    "法伤": "increased spell damage",
    "物理伤害": "physical damage",
    "技能等级": "to level of all",
    "法术技能等级": "to level of all spell skills",
    "召唤技能等级": "to level of all minion skills",
    "投射物技能等级": "to level of all projectile skills",
    "近战技能等级": "to level of all melee skills",
    "怪物群规模": "pack size",
    "群规模": "pack size",
    "引路石掉落": "waystone drop",
    "荣誉抗性": "to honour resistance",
    "荣誉抗": "to honour resistance",
    "圣物数量": "quantity of relics",
    "商人": "merchant has",
    "无法偷取": "cannot be leeched from",
    "减回复": "less recovery rate of life and energy shield",
    "减最大抗": "maximum player resistances",
    "元素穿透": "penetrates.*elemental resistances",
    "元素要害": "elemental weakness",
    "时空锁链": "temporal chains",
    "眩晕": "stun buildup",
}

# Map human slot/class names (EN & ZH) -> (canonical tooltip Item Class, SQLite base_group_slugs)
ITEM_CLASS_SPECS: dict[str, tuple[str, tuple[str, ...]]] = {
    "boots": (
        "Boots",
        ("Boots_str", "Boots_dex", "Boots_int", "Boots_str_dex", "Boots_str_int", "Boots_dex_int"),
    ),
    "es boots": ("Boots", ("Boots_int",)),
    "int boots": ("Boots", ("Boots_int",)),
    "evasion boots": ("Boots", ("Boots_dex",)),
    "armour boots": ("Boots", ("Boots_str",)),
    "gloves": (
        "Gloves",
        (
            "Gloves_str",
            "Gloves_dex",
            "Gloves_int",
            "Gloves_str_dex",
            "Gloves_str_int",
            "Gloves_dex_int",
        ),
    ),
    "es gloves": ("Gloves", ("Gloves_int",)),
    "helmets": (
        "Helmets",
        (
            "Helmets_str",
            "Helmets_dex",
            "Helmets_int",
            "Helmets_str_dex",
            "Helmets_str_int",
            "Helmets_dex_int",
        ),
    ),
    "helmet": (
        "Helmets",
        (
            "Helmets_str",
            "Helmets_dex",
            "Helmets_int",
            "Helmets_str_dex",
            "Helmets_str_int",
            "Helmets_dex_int",
        ),
    ),
    "helm": (
        "Helmets",
        (
            "Helmets_str",
            "Helmets_dex",
            "Helmets_int",
            "Helmets_str_dex",
            "Helmets_str_int",
            "Helmets_dex_int",
        ),
    ),
    "es helmet": ("Helmets", ("Helmets_int",)),
    "body armours": (
        "Body Armours",
        (
            "Body_Armours_str",
            "Body_Armours_dex",
            "Body_Armours_int",
            "Body_Armours_str_dex",
            "Body_Armours_str_int",
            "Body_Armours_dex_int",
            "Body_Armours_str_dex_int",
        ),
    ),
    "body armour": (
        "Body Armours",
        (
            "Body_Armours_str",
            "Body_Armours_dex",
            "Body_Armours_int",
            "Body_Armours_str_dex",
            "Body_Armours_str_int",
            "Body_Armours_dex_int",
            "Body_Armours_str_dex_int",
        ),
    ),
    "chest": (
        "Body Armours",
        (
            "Body_Armours_str",
            "Body_Armours_dex",
            "Body_Armours_int",
            "Body_Armours_str_dex",
            "Body_Armours_str_int",
            "Body_Armours_dex_int",
            "Body_Armours_str_dex_int",
        ),
    ),
    "es chest": ("Body Armours", ("Body_Armours_int",)),
    "rings": ("Rings", ("Rings",)),
    "ring": ("Rings", ("Rings",)),
    "amulets": ("Amulets", ("Amulets",)),
    "amulet": ("Amulets", ("Amulets",)),
    "belts": ("Belts", ("Belts",)),
    "belt": ("Belts", ("Belts",)),
    "jewellery": ("", ("Rings", "Amulets", "Belts")),
    "jewelry": ("", ("Rings", "Amulets", "Belts")),
    "wands": ("Wands", ("Wands",)),
    "wand": ("Wands", ("Wands",)),
    "sceptres": ("Sceptres", ("Sceptres",)),
    "sceptre": ("Sceptres", ("Sceptres",)),
    "staves": ("Staves", ("Staves",)),
    "staff": ("Staves", ("Staves",)),
    "quarterstaves": ("Quarterstaves", ("Quarterstaves",)),
    "quarterstaff": ("Quarterstaves", ("Quarterstaves",)),
    "warstaff": ("Quarterstaves", ("Quarterstaves",)),
    "bows": ("Bows", ("Bows",)),
    "bow": ("Bows", ("Bows",)),
    "crossbows": ("Crossbows", ("Crossbows",)),
    "crossbow": ("Crossbows", ("Crossbows",)),
    "spears": ("Spears", ("Spears",)),
    "spear": ("Spears", ("Spears",)),
    "talismans": ("Talismans", ("Talismans",)),
    "talisman": ("Talismans", ("Talismans",)),
    "flails": ("Flails", ("Flails",)),
    "flail": ("Flails", ("Flails",)),
    "daggers": ("Daggers", ("Daggers",)),
    "dagger": ("Daggers", ("Daggers",)),
    "claws": ("Claws", ("Claws",)),
    "claw": ("Claws", ("Claws",)),
    "one hand maces": ("One Hand Maces", ("One_Hand_Maces",)),
    "two hand maces": ("Two Hand Maces", ("Two_Hand_Maces",)),
    "mace": ("One Hand Maces", ("One_Hand_Maces", "Two_Hand_Maces")),
    "one hand swords": ("One Hand Swords", ("One_Hand_Swords",)),
    "two hand swords": ("Two Hand Swords", ("Two_Hand_Swords",)),
    "one hand axes": ("One Hand Axes", ("One_Hand_Axes",)),
    "two hand axes": ("Two Hand Axes", ("Two_Hand_Axes",)),
    "foci": ("Foci", ("Foci",)),
    "focus": ("Foci", ("Foci",)),
    "quivers": ("Quivers", ("Quivers",)),
    "quiver": ("Quivers", ("Quivers",)),
    "shields": ("Shields", ("Shields_str", "Shields_str_dex", "Shields_str_int")),
    "shield": ("Shields", ("Shields_str", "Shields_str_dex", "Shields_str_int")),
    "bucklers": ("Bucklers", ("Bucklers",)),
    "buckler": ("Bucklers", ("Bucklers",)),
    "jewels": (
        "Jewels",
        (
            "Ruby",
            "Emerald",
            "Sapphire",
            "Diamond",
            "Time-Lost_Ruby",
            "Time-Lost_Emerald",
            "Time-Lost_Sapphire",
            "Time-Lost_Diamond",
        ),
    ),
    "jewel": (
        "Jewels",
        (
            "Ruby",
            "Emerald",
            "Sapphire",
            "Diamond",
            "Time-Lost_Ruby",
            "Time-Lost_Emerald",
            "Time-Lost_Sapphire",
            "Time-Lost_Diamond",
        ),
    ),
    "ruby": ("Jewels", ("Ruby",)),
    "emerald": ("Jewels", ("Emerald",)),
    "sapphire": ("Jewels", ("Sapphire",)),
    "diamond": ("Jewels", ("Diamond",)),
    "time-lost": (
        "Jewels",
        ("Time-Lost_Ruby", "Time-Lost_Emerald", "Time-Lost_Sapphire", "Time-Lost_Diamond"),
    ),
    "time-lost ruby": ("Jewels", ("Time-Lost_Ruby",)),
    "time-lost emerald": ("Jewels", ("Time-Lost_Emerald",)),
    "time-lost sapphire": ("Jewels", ("Time-Lost_Sapphire",)),
    "time-lost diamond": ("Jewels", ("Time-Lost_Diamond",)),
    "life flasks": ("Life Flasks", ("Life_Flasks",)),
    "life flask": ("Life Flasks", ("Life_Flasks",)),
    "mana flasks": ("Mana Flasks", ("Mana_Flasks",)),
    "mana flask": ("Mana Flasks", ("Mana_Flasks",)),
    "flask": ("", ("Life_Flasks", "Mana_Flasks")),
    "flasks": ("", ("Life_Flasks", "Mana_Flasks")),
    "charms": ("Charms", ("Charms",)),
    "charm": ("Charms", ("Charms",)),
    "waystones": ("Waystones", ("Waystones_low_tier", "Waystones_mid_tier", "Waystones_top_tier")),
    "waystone": ("Waystones", ("Waystones_low_tier", "Waystones_mid_tier", "Waystones_top_tier")),
    "maps": ("Waystones", ("Waystones_low_tier", "Waystones_mid_tier", "Waystones_top_tier")),
    "map": ("Waystones", ("Waystones_low_tier", "Waystones_mid_tier", "Waystones_top_tier")),
    "tablets": (
        "Tablet",
        (
            "Abyss_Tablet",
            "Breach_Tablet",
            "Delirium_Tablet",
            "Expedition_Tablet",
            "Irradiated_Tablet",
            "Overseer_Tablet",
            "Ritual_Tablet",
            "Temple_Tablet",
        ),
    ),
    "tablet": (
        "Tablet",
        (
            "Abyss_Tablet",
            "Breach_Tablet",
            "Delirium_Tablet",
            "Expedition_Tablet",
            "Irradiated_Tablet",
            "Overseer_Tablet",
            "Ritual_Tablet",
            "Temple_Tablet",
        ),
    ),
    "relics": (
        "Relics",
        (
            "Urn_Relic",
            "Seal_Relic",
            "Amphora_Relic",
            "Tapestry_Relic",
            "Vase_Relic",
            "Coffer_Relic",
            "Incense_Relic",
        ),
    ),
    "relic": (
        "Relics",
        (
            "Urn_Relic",
            "Seal_Relic",
            "Amphora_Relic",
            "Tapestry_Relic",
            "Vase_Relic",
            "Coffer_Relic",
            "Incense_Relic",
        ),
    ),
    "skill gems": ("Skill Gems", ()),
    "support gems": ("Support Gems", ()),
    "spirit gems": ("Spirit Gems", ()),
    "gems": ("", ()),
    "gem": ("", ()),
    # Chinese slot/class aliases
    "鞋子": (
        "Boots",
        ("Boots_str", "Boots_dex", "Boots_int", "Boots_str_dex", "Boots_str_int", "Boots_dex_int"),
    ),
    "手套": (
        "Gloves",
        (
            "Gloves_str",
            "Gloves_dex",
            "Gloves_int",
            "Gloves_str_dex",
            "Gloves_str_int",
            "Gloves_dex_int",
        ),
    ),
    "头盔": (
        "Helmets",
        (
            "Helmets_str",
            "Helmets_dex",
            "Helmets_int",
            "Helmets_str_dex",
            "Helmets_str_int",
            "Helmets_dex_int",
        ),
    ),
    "胸甲": (
        "Body Armours",
        (
            "Body_Armours_str",
            "Body_Armours_dex",
            "Body_Armours_int",
            "Body_Armours_str_dex",
            "Body_Armours_str_int",
            "Body_Armours_dex_int",
            "Body_Armours_str_dex_int",
        ),
    ),
    "戒指": ("Rings", ("Rings",)),
    "项链": ("Amulets", ("Amulets",)),
    "腰带": ("Belts", ("Belts",)),
    "法杖": ("Wands", ("Wands",)),
    "权杖": ("Sceptres", ("Sceptres",)),
    "长杖": ("Staves", ("Staves",)),
    "细杖": ("Quarterstaves", ("Quarterstaves",)),
    "弓": ("Bows", ("Bows",)),
    "弩": ("Crossbows", ("Crossbows",)),
    "长矛": ("Spears", ("Spears",)),
    "法器": ("Foci", ("Foci",)),
    "箭袋": ("Quivers", ("Quivers",)),
    "盾牌": ("Shields", ("Shields_str", "Shields_str_dex", "Shields_str_int")),
    "珠宝": (
        "Jewels",
        (
            "Ruby",
            "Emerald",
            "Sapphire",
            "Diamond",
            "Time-Lost_Ruby",
            "Time-Lost_Emerald",
            "Time-Lost_Sapphire",
            "Time-Lost_Diamond",
        ),
    ),
    "引路石": ("Waystones", ("Waystones_low_tier", "Waystones_mid_tier", "Waystones_top_tier")),
    "碑牌": (
        "Tablet",
        (
            "Abyss_Tablet",
            "Breach_Tablet",
            "Delirium_Tablet",
            "Expedition_Tablet",
            "Irradiated_Tablet",
            "Overseer_Tablet",
            "Ritual_Tablet",
            "Temple_Tablet",
        ),
    ),
    "圣物": (
        "Relics",
        (
            "Urn_Relic",
            "Seal_Relic",
            "Amphora_Relic",
            "Tapestry_Relic",
            "Vase_Relic",
            "Coffer_Relic",
            "Incense_Relic",
        ),
    ),
    "药剂": ("", ("Life_Flasks", "Mana_Flasks")),
    "护符": ("Charms", ("Charms",)),
    "宝石": ("", ()),
}
