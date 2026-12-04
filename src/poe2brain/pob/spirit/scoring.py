# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""SQLite Spirit cost lookups, archetype detection, and skill value scoring for PoE2 0.5.5."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from poe2brain.knowledge.service import KnowledgeService
from poe2brain.models.builds import BuildStats
from poe2brain.pob.spirit.models import SpiritObjective, SpiritRole

# Verified Patch 0.5.5 Spirit skill/support scoring profiles:
# name -> (role, dps_base, ehp_base, sustain_base, utility_base, archetype_hint, rationale)
_CURATED_SPIRIT_PROFILES: dict[str, tuple[SpiritRole, float, float, float, float, str, str]] = {
    "archmage": ("core", 95.0, 0.0, 0.0, 0.0, "caster", "Core mana-scaling lightning spell engine"),
    "cast on critical": (
        "core",
        90.0,
        0.0,
        0.0,
        0.0,
        "crit",
        "Core meta trigger engine scaling off crit rate",
    ),
    "cast on elemental ailment": (
        "core",
        85.0,
        0.0,
        0.0,
        0.0,
        "caster",
        "Core meta trigger engine on Freeze/Shock/Ignite",
    ),
    "trinity": ("core", 82.0, 0.0, 0.0, 0.0, "any", "Multi-elemental more-damage resonance"),
    "elemental conflux": (
        "dps",
        62.0,
        0.0,
        0.0,
        0.0,
        "any",
        "Rotating elemental extra-damage buff",
    ),
    "eternal rage": ("dps", 68.0, 0.0, 0.0, 0.0, "attack", "Sustained maximum Rage upkeep"),
    "herald of ice": (
        "dps",
        46.0,
        0.0,
        0.0,
        6.0,
        "attack",
        "Cold shatter explosions for clear & attack DPS",
    ),
    "herald of thunder": (
        "dps",
        46.0,
        0.0,
        0.0,
        4.0,
        "attack",
        "Lightning bolts on Shocked kills for attack clear",
    ),
    "herald of ash": (
        "dps",
        42.0,
        0.0,
        0.0,
        4.0,
        "attack",
        "Overkill burn spread for physical/fire attacks",
    ),
    "combat frenzy": (
        "dps",
        44.0,
        0.0,
        0.0,
        6.0,
        "attack",
        "Reliable Frenzy Charge generation on Freeze/Electrocute/Pin",
    ),
    "berserk": (
        "dps",
        45.0,
        0.0,
        0.0,
        0.0,
        "attack",
        "Multiplies Rage attack damage scaling",
    ),
    "attrition": (
        "dps",
        40.0,
        0.0,
        0.0,
        0.0,
        "any",
        "Ramping more damage against Rare & Unique bosses",
    ),
    "withering presence": (
        "dps",
        46.0,
        0.0,
        0.0,
        0.0,
        "chaos",
        "Automatic Wither stacks for Chaos damage builds",
    ),
    "overwhelming presence": (
        "dps",
        34.0,
        8.0,
        0.0,
        6.0,
        "any",
        "Lowers enemy Stun & Elemental Ailment thresholds in Presence",
    ),
    "raging spirits": (
        "dps",
        42.0,
        0.0,
        0.0,
        4.0,
        "minion",
        "Summons aggressive fire skulls on fire spell casts",
    ),
    "ghost dance": (
        "ehp",
        0.0,
        52.0,
        8.0,
        0.0,
        "es_evasion",
        "Instant Energy Shield recovery on hit scaled by Evasion",
    ),
    "wind dancer": (
        "ehp",
        6.0,
        50.0,
        0.0,
        0.0,
        "evasion",
        "Massive more Evasion stages + gale knockback on hit",
    ),
    "grim feast": (
        "ehp",
        0.0,
        54.0,
        6.0,
        0.0,
        "es",
        "Overflowing Energy Shield remnants for up to 2x ES pool",
    ),
    "convalescence": (
        "ehp",
        0.0,
        46.0,
        10.0,
        0.0,
        "es",
        "On-demand uninterruptible Energy Shield recharge recovery",
    ),
    "arctic armour": (
        "ehp",
        4.0,
        40.0,
        0.0,
        0.0,
        "any",
        "Chill & freeze retaliation against melee hits",
    ),
    "scavenged plating": (
        "ehp",
        0.0,
        44.0,
        0.0,
        0.0,
        "armour",
        "More Armour stacks when breaking enemy Armour",
    ),
    "time of need": (
        "ehp",
        0.0,
        34.0,
        14.0,
        0.0,
        "life",
        "Periodic Life burst + Curse/Elemental Ailment cleanse",
    ),
    "barkskin": (
        "ehp",
        0.0,
        42.0,
        0.0,
        0.0,
        "armour_evasion",
        "Adaptive Armour/Evasion layer against consecutive hits",
    ),
    "mana remnants": (
        "sustain",
        10.0,
        6.0,
        36.0,
        0.0,
        "caster",
        "Overflowing Mana remnants on elemental ailment kills",
    ),
    "blink": (
        "utility",
        6.0,
        16.0,
        0.0,
        40.0,
        "any",
        "Instant teleport dodge replacement for boss mechanics & map speed",
    ),
    "clarity i": (
        "sustain",
        4.0,
        4.0,
        24.0,
        0.0,
        "mana",
        "Low-cost 10 Spirit support adder for +30% Mana Regeneration",
    ),
    "precision i": (
        "dps",
        22.0,
        0.0,
        0.0,
        4.0,
        "attack",
        "Low-cost 10 Spirit support adder for +30% Accuracy Rating",
    ),
    "cannibalism i": (
        "sustain",
        0.0,
        14.0,
        22.0,
        0.0,
        "life",
        "15 Spirit support adder recovering 4% Life on Kill",
    ),
    "herbalism i": (
        "sustain",
        0.0,
        16.0,
        20.0,
        0.0,
        "life",
        "15 Spirit support adder granting +30% Life Recovery from Flasks",
    ),
    "vitality i": (
        "sustain",
        0.0,
        22.0,
        22.0,
        0.0,
        "life",
        "20 Spirit support adder granting 1% Life Regeneration per second",
    ),
}

# Archetype-appropriate auto-candidate pool (dynamically verified against SQLite skill_mechanics)
_AUTO_CANDIDATE_NAMES: tuple[str, ...] = (
    "Clarity I",
    "Precision I",
    "Cannibalism I",
    "Herbalism I",
    "Vitality I",
    "Ghost Dance",
    "Wind Dancer",
    "Grim Feast",
    "Herald of Ice",
    "Herald of Thunder",
    "Herald of Ash",
    "Arctic Armour",
    "Convalescence",
    "Scavenged Plating",
    "Mana Remnants",
    "Blink",
)


def _lookup_skill_mechanics(
    ks: KnowledgeService, skill_name: str
) -> tuple[str, int | None, list[str]]:
    """Resolve a skill/support name against SQLite `skill_mechanics` for exact Spirit cost."""
    cleaned = skill_name.strip()
    if not cleaned:
        return skill_name, None, []

    probes = [cleaned]
    if not cleaned.endswith((" I", " II", " III")):
        probes.append(f"{cleaned} I")

    for probe in probes:
        rows = ks.db.query_all(
            """
            SELECT name, spirit_res_l1, spirit_res_l20, skill_types_json
            FROM skill_mechanics
            WHERE lower(name) = lower(?)
              AND (COALESCE(spirit_res_l20, 0) > 0 OR COALESCE(spirit_res_l1, 0) > 0)
            ORDER BY COALESCE(spirit_res_l20, spirit_res_l1) ASC
            LIMIT 4
            """,
            (probe,),
        )
        if rows:
            row = rows[0]
            l20 = row["spirit_res_l20"]
            l1 = row["spirit_res_l1"]
            cost = int(l20) if (l20 is not None and int(l20) > 0) else int(l1)
            try:
                stypes = [str(t) for t in json.loads(row["skill_types_json"] or "[]")]
            except Exception:
                stypes = []
            return str(row["name"]), cost, stypes

    row_any = ks.db.query_one(
        """
        SELECT name, spirit_res_l1, spirit_res_l20, skill_types_json
        FROM skill_mechanics
        WHERE lower(name) = lower(?)
        LIMIT 1
        """,
        (cleaned,),
    )
    if row_any is not None:
        try:
            stypes = [str(t) for t in json.loads(row_any["skill_types_json"] or "[]")]
        except Exception:
            stypes = []
        return str(row_any["name"]), None, stypes
    return cleaned, None, []


def _detect_archetype(
    stats: BuildStats,
    skills_block: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
) -> dict[str, bool]:
    skill_text = " ".join(
        [
            stats.main_skill or "",
            *stats.active_skills,
            *(
                str(g.get("mainActiveSkillName") or "")
                for g in (skills_block.get("socketGroups") or [])
                if isinstance(g, Mapping)
            ),
        ]
    ).lower()
    weapon_types = " ".join(
        str(it.get("type") or "") + " " + str(it.get("baseName") or "")
        for it in items
        if isinstance(it, Mapping) and str(it.get("slot") or "").startswith("Weapon")
    ).lower()

    is_es = stats.energy_shield >= max(400.0, stats.life * 0.6)
    is_evasion = stats.evasion >= 1500.0 or stats.evade_chance >= 20.0
    is_armour = stats.armour >= 2000.0
    is_life = (not stats.chaos_immune) and stats.life >= 900.0
    is_mana_strained = (not stats.mana_sustainable and stats.mana_per_second_cost > 0) or (
        stats.mana_per_second_cost > 0 and stats.mana_regen < stats.mana_per_second_cost * 1.15
    )
    is_crit = stats.crit_chance >= 20.0
    is_minion = (stats.effective_dps_source == "minion") or any(
        tok in skill_text for tok in ("skeletal", "spectre", "minion", "zombie", "raging spirits")
    )
    is_chaos = any(
        tok in skill_text
        for tok in ("essence drain", "contagion", "hexblast", "poison", "dark effigy", "chaos")
    )
    is_caster = any(tok in weapon_types for tok in ("wand", "staff", "focus", "sceptre")) or any(
        tok in skill_text
        for tok in ("spark", "arc", "comet", "frostbolt", "fireball", "ball lightning", "archmage")
    )
    is_attack = any(
        tok in weapon_types
        for tok in ("bow", "crossbow", "quarterstaff", "mace", "spear", "sword", "axe", "claw")
    ) or (not is_caster and not is_minion)
    return {
        "es": is_es,
        "evasion": is_evasion,
        "armour": is_armour,
        "life": is_life,
        "mana_strained": is_mana_strained,
        "crit": is_crit,
        "minion": is_minion,
        "chaos": is_chaos,
        "caster": is_caster,
        "attack": is_attack,
        "ci": stats.chaos_immune,
    }


def _score_spirit_skill(
    skill_name: str,
    *,
    cost: int,
    skill_types: Sequence[str],
    objective: SpiritObjective,
    archetype: Mapping[str, bool],
    is_equipped: bool,
    enabled: bool = True,
    linked_supports: int = 0,
    include_in_full_dps: bool = False,
    source_item_name: str | None = None,
) -> tuple[float, SpiritRole, str]:
    """Compute objective-aware value score for a Spirit reservation skill or support adder."""
    low = skill_name.strip().lower()
    st_set = {s.lower() for s in skill_types}
    profile = _CURATED_SPIRIT_PROFILES.get(low)

    if profile is not None:
        role, dps_v, ehp_v, sust_v, util_v, hint, rationale = profile
    else:
        if "meta" in st_set or "minion" in st_set or "createsminion" in st_set:
            role = "core"
            dps_v, ehp_v, sust_v, util_v = 72.0, 8.0, 0.0, 4.0
            hint = "any"
            rationale = "Equipped persistent Meta/Minion Spirit reservation"
        elif "herald" in st_set or "damage" in st_set:
            role = "dps"
            dps_v, ehp_v, sust_v, util_v = 40.0, 4.0, 0.0, 4.0
            hint = "any"
            rationale = "Persistent damage/Herald Spirit buff"
        elif "aura" in st_set or "buff" in st_set:
            role = "ehp" if objective == "ehp" else "utility"
            dps_v, ehp_v, sust_v, util_v = 20.0, 26.0, 8.0, 12.0
            hint = "any"
            rationale = "Persistent Aura/Buff Spirit reservation"
        else:
            role = "utility"
            dps_v, ehp_v, sust_v, util_v = 18.0, 18.0, 10.0, 14.0
            hint = "any"
            rationale = "Persistent Spirit skill/support"

    arch_mult = 1.0
    if hint == "es":
        arch_mult = 1.25 if archetype["es"] else 0.45
    elif hint == "es_evasion":
        if archetype["es"] and archetype["evasion"]:
            arch_mult = 1.35
        elif archetype["es"]:
            arch_mult = 1.05
        else:
            arch_mult = 0.40
    elif hint == "evasion":
        arch_mult = 1.25 if archetype["evasion"] else 0.50
    elif hint == "armour":
        arch_mult = 1.25 if archetype["armour"] else 0.45
    elif hint == "armour_evasion":
        arch_mult = 1.20 if (archetype["armour"] or archetype["evasion"]) else 0.55
    elif hint == "life":
        arch_mult = 0.10 if archetype["ci"] else (1.15 if archetype["life"] else 0.75)
    elif hint == "mana":
        arch_mult = 1.45 if archetype["mana_strained"] else (1.10 if archetype["caster"] else 0.75)
    elif hint == "caster":
        arch_mult = 1.20 if archetype["caster"] else 0.65
    elif hint == "attack":
        arch_mult = 1.20 if archetype["attack"] else 0.55
    elif hint == "crit":
        arch_mult = 1.25 if archetype["crit"] else 0.70
    elif hint == "minion":
        arch_mult = 1.30 if archetype["minion"] else 0.55
    elif hint == "chaos":
        arch_mult = 1.30 if archetype["chaos"] else 0.50

    if objective == "dps":
        raw_score = dps_v * 1.80 + ehp_v * 0.55 + sust_v * 0.80 + util_v * 0.75
    elif objective == "ehp":
        raw_score = dps_v * 0.55 + ehp_v * 1.85 + sust_v * 1.25 + util_v * 0.85
    else:
        raw_score = dps_v * 1.15 + ehp_v * 1.15 + sust_v * 1.00 + util_v * 0.90

    score = raw_score * arch_mult

    if is_equipped:
        if enabled:
            score += 14.0
        if include_in_full_dps:
            score += 25.0
            role = "core"
        if linked_supports > 0:
            score += min(18.0, linked_supports * 4.5)
        if source_item_name and cost == 0:
            score += 10.0

    return round(max(0.1, score), 2), role, rationale
