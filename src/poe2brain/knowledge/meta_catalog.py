# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Static PoE2 0.5.5 class/ascendancy profiles, trap guardrails, and chase-demand tables."""

from __future__ import annotations

import re
from typing import Any

_GRANTS_SKILL_RE = re.compile(r"^Grants(?:\s+Skill)?:\s*(.+)$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

# PoE1-only classes/ascendancies (plus unreleased 1.0 Shadow/Duelist) that never belong in
# Patch 0.5.5 PoE2 ladders or class queries.
POE1_OR_UNRELEASED_TRAP_CLASSES: dict[str, str] = {
    "scion": "Scion does not exist in Path of Exile 2.",
    "ascendant": "Ascendant (Scion) does not exist in Path of Exile 2.",
    "marauder": (
        "Marauder is a PoE1 class; check Warrior "
        "(Titan / Warbringer / Smith of Kitava) or Druid in PoE2 0.5.5."
    ),
    "juggernaut": (
        "Juggernaut is a PoE1 Marauder ascendancy; check Warrior "
        "(Titan / Smith of Kitava / Warbringer) in PoE2 0.5.5."
    ),
    "berserker": (
        "Berserker is a PoE1 Marauder ascendancy; check Warrior or Shaman "
        "(Rage scaling) in PoE2 0.5.5."
    ),
    "chieftain": (
        "Chieftain is a PoE1 Marauder ascendancy; check Smith of Kitava "
        "or Warbringer in PoE2 0.5.5."
    ),
    "templar": (
        "Templar is not in PoE2 0.5.5; check Druid (Oracle / Shaman) or Monk (Invoker) instead."
    ),
    "inquisitor": (
        "Inquisitor is a PoE1 Templar ascendancy; check Monk Invoker "
        "('Sunder my Enemies...') or Oracle ('Forced Outcome') in PoE2 0.5.5."
    ),
    "hierophant": (
        "Hierophant is a PoE1 Templar ascendancy; check Sorceress "
        "(Stormweaver / Disciple of Varashta) or Druid (Oracle) in PoE2 0.5.5."
    ),
    "guardian": (
        "Guardian is a PoE1 Templar ascendancy; check Mercenary Tactician "
        "or Sorceress Disciple of Varashta in PoE2 0.5.5."
    ),
    "shadow": (
        "Shadow is not playable in PoE2 Patch 0.5.5 (scheduled for Version 1.0); "
        "check Monk (Martial Artist / Invoker / Acolyte of Chayula) or Huntress."
    ),
    "assassin": (
        "Assassin (Shadow) is not in PoE2 0.5.5; check Blood Mage "
        "('Sunder the Flesh'), Oracle ('Forced Outcome'), or Amazon ('Critical Strike')."
    ),
    "trickster": (
        "Trickster (Shadow) is not in PoE2 0.5.5; check Monk Invoker / "
        "Martial Artist or Sorceress Disciple of Varashta."
    ),
    "saboteur": "Saboteur (Shadow) is not in PoE2 0.5.5.",
    "duelist": (
        "Duelist is not playable in PoE2 Patch 0.5.5 (scheduled for Version 1.0); "
        "check Mercenary (Gemling Legionnaire / Witchhunter / Tactician) or Huntress."
    ),
    "slayer": (
        "Slayer (Duelist) is not in PoE2 0.5.5; check Amazon ('Mystic Harvest') "
        "or Witchhunter ('Pitiless Killer' / 'Judge, Jury, and Executioner')."
    ),
    "gladiator": (
        "Gladiator (Duelist) is not in PoE2 0.5.5; check Warbringer "
        "('Turtle Charm' / 'Renly's Training')."
    ),
    "champion": (
        "Champion (Duelist) is not in PoE2 0.5.5; check Mercenary Tactician "
        "('Polish That Gear' / 'Whoever Pays Best')."
    ),
    "necromancer": (
        "Necromancer is a PoE1 Witch ascendancy; check Witch "
        "(Infernalist / Lich / Abyssal Lich) or Sorceress (Disciple of Varashta) in PoE2 0.5.5."
    ),
    "elementalist": (
        "Elementalist is a PoE1 Witch ascendancy; check Sorceress Stormweaver "
        "or Druid Shaman in PoE2 0.5.5."
    ),
    "occultist": (
        "Occultist is a PoE1 Witch ascendancy; check Witch Lich / Abyssal Lich "
        "('Incessant Cacophony' / 'Rupture the Soul') in PoE2 0.5.5."
    ),
    "raider": (
        "Raider is a PoE1 Ranger ascendancy; check Ranger Deadeye / Pathfinder "
        "or Huntress Amazon in PoE2 0.5.5."
    ),
    "warden": (
        "Warden is a PoE1 Ranger ascendancy; check Ranger Deadeye / Pathfinder "
        "or Huntress Amazon / Spirit Walker in PoE2 0.5.5."
    ),
}

ASCENDANCY_SHORTHAND_ALIASES: dict[str, str] = {
    "gemling": "Gemling Legionnaire",
    "legionnaire": "Gemling Legionnaire",
    "varashta": "Disciple of Varashta",
    "disciple": "Disciple of Varashta",
    "djinn": "Disciple of Varashta",
    "martial": "Martial Artist",
    "martialartist": "Martial Artist",
    "stonefist": "Martial Artist",
    "spiritwalker": "Spirit Walker",
    "walker": "Spirit Walker",
    "smith": "Smith of Kitava",
    "kitava": "Smith of Kitava",
    "chayula": "Acolyte of Chayula",
    "acolyte": "Acolyte of Chayula",
    "abyssallich": "Abyssal Lich",
    "abysslich": "Abyssal Lich",
    "bloodmage": "Blood Mage",
    "sanguimancer": "Blood Mage",
    "chrono": "Chronomancer",
    "storm": "Stormweaver",
    "witchhunter": "Witchhunter",
}

# Curated mechanical identity & bossing/mapping profiles grounded in TreeData/0_5 notables.
_ASCENDANCY_PROFILES: dict[str, dict[str, Any]] = {
    "Gemling Legionnaire": {
        "summary": (
            "Universal attribute/gem-quality/max-resist hyper-scaler (Adaptive Capability, "
            "Thaumaturgical Infusion, Implanted Gems, Enhanced Effectiveness)."
        ),
        "archetypes": [
            "Elemental Crit Spear / Quarterstaff (Rakiata's Flow + Dialla's Desire)",
            "Twister / Spark Cast-on-Crit Projectile Stacker",
            "Attribute & Life/Mana Stacker (Enhanced Effectiveness)",
        ],
        "boss_bonus": 9.8,
        "map_bonus": 9.7,
    },
    "Martial Artist": {
        "summary": (
            "Combo & Hollow-Form Monk unlocking +5 tattooed Rune sockets (Runic Meridians) "
            "and Fists of Stone glove transformation (Way of the Stonefist)."
        ),
        "archetypes": [
            "Whirling Assault + Falling Thunder Combo Burst",
            "Tempest Flurry / Storm Wave Quarterstaff (Runic Meridians)",
            "Hollow Form Unarmed Technique",
        ],
        "boss_bonus": 9.5,
        "map_bonus": 9.4,
    },
    "Disciple of Varashta": {
        "summary": (
            "Invulnerable elemental Djinn commander (Ruzhan / Navira / Kelari) with elite "
            "ES-to-Armour, faster ES recharge, and 100% Elemental-from-Mana."
        ),
        "archetypes": [
            "Ruzhan / Navira / Kelari Elemental Djinn Caster",
            "High-ES Sacred Rituals + Varashta's Intuition Tank Caster",
            "Staff + Focus Instruments of Power Hybrid",
        ],
        "boss_bonus": 9.1,
        "map_bonus": 9.0,
    },
    "Oracle": {
        "summary": (
            "Foresight Druid with Inevitable Critical Hits (Forced Outcome), Unlucky enemy "
            "damage/crits (The Lesser Harm), and radius keystone allocation."
        ),
        "archetypes": [
            "Forced Outcome Cast-on-Crit Comet / Spark",
            "Entwined Realities Keystone-Jump Caster",
            "Unnamed Heartwood Spell/Attack Totems",
        ],
        "boss_bonus": 9.3,
        "map_bonus": 9.1,
    },
    "Spirit Walker": {
        "summary": (
            "Azmerian spirit-channeling Huntress (Vivid Stampede, Primal Bounty, Wild Protector) "
            "with Unique Beast capture and 60% weapon-damage companion scaling."
        ),
        "archetypes": [
            "Vivid Stampede / Primal Bounty Projectile Huntress",
            "The Natural Order Unique Tamed Beast + Catha's Balance",
            "Azmeri Idol Reservation & Companion Stacker",
        ],
        "boss_bonus": 8.8,
        "map_bonus": 9.5,
    },
    "Deadeye": {
        "summary": (
            "High-velocity projectile specialist with Tailwind (Gathering Winds), +1 Projectile "
            "(Endless Munitions), Frenzy doubling, and Mirage Deadeye."
        ),
        "archetypes": [
            "Lightning Arrow /Lightning Rod Bow Mapper",
            "Frenzy-Stacked Projectile Clearer",
            "Crossbow / Spear Far Shot Zoom",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 9.6,
    },
    "Infernalist": {
        "summary": (
            "Demonflame, Hellhound DR pet, Beidat Life-reservation conversions "
            "(+Spirit/+ES/+Mana), and all-damage Ignite scaling."
        ),
        "archetypes": [
            "Beidat's Will High-Spirit Minion Army",
            "Demon Form Uncapped Demonflame Caster",
            "Pyromantic Pact / Grinning Immolation Crit Caster",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 8.5,
    },
    "Stormweaver": {
        "summary": (
            "Arcane Surge / MoM elemental caster with double Shocks (Strike Twice), "
            "double Chills (Heavy Snows), and +2 Elemental Skill Limits."
        ),
        "archetypes": [
            "Archmage Spark / Orb of Storms MoM Caster",
            "Double-Shock / Double-Chill Elemental Storm Crit",
            "Elemental Infusion Remnant Caster",
        ],
        "boss_bonus": 8.5,
        "map_bonus": 8.9,
    },
    "Titan": {
        "summary": (
            "50% increased Small Passive effect (Hulking Form), +15% more Life, "
            "50% more Body Armour, Crushing Blows, and Slam Aftershocks."
        ),
        "archetypes": [
            "Hammer of the Gods / Stampede Aftershock Slammer",
            "Hulking Form Small-Passive Stacker",
            "Giant's Blood Dual-2H Mace / Armour Tank",
        ],
        "boss_bonus": 8.7,
        "map_bonus": 8.1,
    },
    "Lich": {
        "summary": (
            "Chaos/ES powerhouse with Eternal Life (Life cannot change while ES > 0), "
            "Crystalline Phylactery (100% jewel effect), +1 Curse, and 30% more spell damage."
        ),
        "archetypes": [
            "Eternal Life Low-Life / Damage-Bypass Mitigation Tank",
            "Hexblast / Essence Drain + Contagion Chaos Explosion",
            "Unholy Might Minion / Spell Hybrid",
        ],
        "boss_bonus": 8.5,
        "map_bonus": 8.6,
    },
    "Blood Mage": {
        "summary": (
            "15% base Spell Crit (Sunder the Flesh), Life-per-ES Body Armour (Crimson Power), "
            "Crit Bonus per Life (Gore Spike), and 20% Spell Life Leech."
        ),
        "archetypes": [
            "15% Base Spell Crit Rathpith Globe / Gore Spike Nuke",
            "Elemental Aggravated Bleed Caster (Blood Barbs)",
            "Progenesis-style Grasping Wounds Life Tank",
        ],
        "boss_bonus": 9.0,
        "map_bonus": 8.2,
    },
    "Smith of Kitava": {
        "summary": (
            "Customizes Normal Body Armour with bespoke notables (+Max All Res via Forged in "
            "Flame, Crit Immunity, Unaffected by Damaging Ailments, +Spirit%)."
        ),
        "archetypes": [
            "90% Max All-Res Forged in Flame Hardcore Tank",
            "Manifest Weapon / Temper Weapon Melee",
            "Fire Spell on Hit Melee Trigger",
        ],
        "boss_bonus": 8.3,
        "map_bonus": 7.9,
    },
    "Chronomancer": {
        "summary": (
            "Time Freeze boss lockdown, Temporal Rift instant rewind, 30% deferred hit "
            "mitigation (Phased Form), cooldown reset, and 20% AoE slow."
        ),
        "archetypes": [
            "Time Freeze + Hammer/Comet Cooldown Reset Bosser",
            "Phased Form + Recoup Immortal Tank",
            "Temporal Rift HC Support / Control Caster",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 7.8,
    },
    "Invoker": {
        "summary": (
            "Elemental Crit Monk ignoring enemy elemental resistances on crit, Spirit from "
            "Body Armour ES/Evasion, and 35% more Meta-Gem Energy."
        ),
        "archetypes": [
            "Ice Strike / Tempest Flurry Crit Monk",
            "Cast-on-Crit / Cast-on-Freeze Meta-Gem Trigger",
            "Unbound Avatar Pinnacle Burst",
        ],
        "boss_bonus": 8.5,
        "map_bonus": 8.6,
    },
    "Amazon": {
        "summary": (
            "Converts excess Accuracy into base Crit Chance, adds 25% of weapon Accuracy as "
            "flat Phys, leeches Life from Elemental damage, and deals 50% more vs Open Weakness."
        ),
        "archetypes": [
            "Accuracy-Stacking Crit Spear / Bow",
            "Elemental Surge Charge Consumer",
            "Predatory Instinct Pinnacle Bosser",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 8.5,
    },
    "Ritualist": {
        "summary": (
            "+1 Ring Slot (Unfurled Finger) and 25% increased Ring/Amulet bonuses "
            "(Mystic Attunement), +1 Charm Slot, and Ritual Sacrifice."
        ),
        "archetypes": [
            "3-Ring + Mystic Attunement Jewellery Attribute/Rarity Stacker",
            "4-Charm Mind Phylacteries Utility Build",
            "Blood Boil Clearer",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 8.6,
    },
    "Shaman": {
        "summary": (
            "Unlocks Bonded modifiers on Runes/Idols (Wisdom of the Maji), +40 Spirit per empty "
            "Charm slot, Rage-to-Spell more damage, and elemental Adaptation."
        ),
        "archetypes": [
            "Wisdom of the Maji Bonded Rune/Idol Stacker",
            "Rage-Stacking Apocalypse Spell Druid",
            "Reactive Growth Elemental Tank",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 8.2,
    },
    "Tactician": {
        "summary": (
            "50% less Spirit reservation on persistent buffs, +1 Attack-synced Totem with "
            "30% more speed, Projectile Pin, and unlimited Banners."
        ),
        "archetypes": [
            "50% Buff Reservation Aura/Herald Stacker",
            "Siege Ballista / Artillery Totem Mercenary",
            "Pin-Lock Projectile Control",
        ],
        "boss_bonus": 8.1,
        "map_bonus": 8.2,
    },
    "Witchhunter": {
        "summary": (
            "100 Weapon-Set Passive Points, Culling + Decimating Strike, Concentration up to "
            "40% more damage, Sorcery Ward, and 100% Life corpse explosions."
        ),
        "archetypes": [
            "Dual-Tree 100-Point Weapon-Swap Specialist",
            "Zealous Inquisition Mapping Blaster",
            "Concentration-Break Boss Hunter",
        ],
        "boss_bonus": 8.1,
        "map_bonus": 8.5,
    },
    "Pathfinder": {
        "summary": (
            "Doubles max Poison stacks, immune to Slows, 50% Evasion to Elemental DR, "
            "non-queuing Enduring Life Flasks, and Concoctions."
        ),
        "archetypes": [
            "Double-Stack Poison Bow / Concoction",
            "Sustainable Practices Evasion + Elemental DR Tank",
            "Traveller's Wisdom Attribute-Node Flex",
        ],
        "boss_bonus": 8.0,
        "map_bonus": 8.3,
    },
    "Warbringer": {
        "summary": (
            "75% max Block Turtle Charm, negative Armour Break (Imploding Impacts), "
            "zero-cooldown Warcry corpse explosions, and Jade Encase."
        ),
        "archetypes": [
            "75% Block Turtle Charm + Svalinn Tank",
            "Zero-Cooldown Corrupting Cry / Warcry Exploder",
            "Negative Armour-Break Totem/Melee Bosser",
        ],
        "boss_bonus": 8.1,
        "map_bonus": 8.0,
    },
    "Acolyte of Chayula": {
        "summary": (
            "Doubles Chaos Resistance (+10% max Chaos Res = 85%), Chaos Leech, Volatility, "
            "Into the Breach remnants, or Spirit-for-Darkness swap."
        ),
        "archetypes": [
            "85% Chaos Res + Chaos Leech Quarterstaff/Bow",
            "Into the Breach Purple Flame Stacker",
            "Archon of Chayula Chaos Hybrid",
        ],
        "boss_bonus": 7.7,
        "map_bonus": 7.8,
    },
    "Abyssal Lich": {
        "summary": (
            "Abyss-inflected Lich variant replacing Unholy Might/Power-Charge nodes with Umbral "
            "Souls, Steward of Kulemak, and self-targeted Culling Offerings."
        ),
        "archetypes": [
            "Umbral Well Soul-Stacking Caster",
            "Steward of Kulemak Power-Charge Apparitions",
            "Self-Offering Eternal Life Witch",
        ],
        "boss_bonus": 8.0,
        "map_bonus": 8.0,
    },
}

_DEMAND_ARCHETYPE_HINTS: tuple[tuple[tuple[str, ...], list[str]], ...] = (
    (("rakiata",), ["Gemling Legionnaire", "Martial Artist", "Elemental Attack Hits"]),
    (("dialla",), ["Gemling Legionnaire", "Oracle", "Quality / +Level Stacking"]),
    (("rigwald",), ["Martial Artist", "Gemling Legionnaire", "Weapon-Set Attack Scaling"]),
    (("garukhan",), ["Gemling Legionnaire", "Amazon", "Deadeye", "Bifurcated Crit Attacks"]),
    (("uul-netol",), ["Blood Mage", "Martial Artist", "Titan", "Phys/Chaos Scaling"]),
    (("uhtred",), ["Gemling Legionnaire", "Oracle", "Disciple of Varashta", "+Gem Level Scaling"]),
    (
        ("atziri-s-communion", "atziris-communion", "seraph"),
        ["Blood Mage", "Infernalist", "Gemling Legionnaire", "Life/Spirit Reservation"],
    ),
    (
        ("tul-s-stillness", "breachlord"),
        ["Martial Artist", "Invoker", "Stormweaver", "Cold/Lightning Scaling"],
    ),
    (
        ("mageblood",),
        ["Gemling Legionnaire", "Martial Artist", "Oracle", "Universal High-Budget Belt"],
    ),
    (("headhunter",), ["Deadeye", "Gemling Legionnaire", "Spirit Walker", "Juiced Mapping"]),
    (("the-ordained",), ["Gemling Legionnaire", "Amazon", "Spirit Walker", "Crit Lightning Spear"]),
    (
        ("morior-invictus",),
        ["Gemling Legionnaire", "Martial Artist", "Spirit/Attribute Rune Socket Stacking"],
    ),
    (
        ("svalinn",),
        ["Gemling Legionnaire", "Warbringer", "Smith of Kitava", "Lucky Block + Cast on Block"],
    ),
    (("olroth",), ["Gemling Legionnaire", "Blood Mage", "Titan", "Instant Life Recovery / Guard"]),
    (("jiquani",), ["Disciple of Varashta", "Stormweaver", "Oracle", "ES Recharge / Mana-Armour"]),
    (
        ("aldur",),
        ["Martial Artist", "Shaman", "Gemling Legionnaire", "Kalguuran Unique Runeforging"],
    ),
    (
        ("raven-touched",),
        ["Gemling Legionnaire", "Oracle", "Stormweaver", "Endgame Helmet Soul Core"],
    ),
    (
        ("the-taming", "kalandra"),
        ["Gemling Legionnaire", "Martial Artist", "Deadeye", "Tri-Ailment Elemental Scaling"],
    ),
    (
        ("rite-of-passage",),
        ["Gemling Legionnaire", "Martial Artist", "Deadeye", "Spirit of the Cat Charm"],
    ),
    (
        ("the-adorned", "against-the-darkness", "controlled-metamorphosis", "voices"),
        ["Gemling Legionnaire", "Oracle", "Lich", "Jewel Socket Stacking"],
    ),
    (("runeseeker",), ["Martial Artist", "Shaman", "Gemling Legionnaire", "Rune Effect Stacking"]),
    (("temporalis",), ["Stormweaver", "Oracle", "Gemling Legionnaire", "Zero-Cooldown Blink/Cast"]),
    (("her-declaration",), ["Gemling Legionnaire", "Tactician", "Persistent Buff Scaling"]),
)

_SKIP_CONST_STATS: frozenset[str] = frozenset(
    {
        "skill_desired_amount_override",
        "skill_specific_stat_description_mode",
        "channel_start_duration_as_%_of_attack_time",
        "channel_end_duration_as_%_of_attack_time",
        "channel_start_lock_cancelling_of_attack_time_%",
    }
)


def _norm_key(text: str) -> str:
    return _NON_ALNUM_RE.sub("", text.strip().lower())


def _extract_granted_skills(stats: list[str]) -> list[str]:
    skills: list[str] = []
    for line in stats:
        m = _GRANTS_SKILL_RE.match(line.strip())
        if m:
            sk = m.group(1).strip()
            if sk and sk not in skills:
                skills.append(sk)
    return skills


def _infer_demand_archetypes(slug: str, name: str) -> list[str]:
    hay = f"{slug} {name.lower()}"
    for needles, tags in _DEMAND_ARCHETYPE_HINTS:
        if any(n in hay for n in needles):
            return list(tags)
    return ["Endgame Meta"]
