# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exact 0/1 integer knapsack Spirit reservation auditor & optimizer for PoE2 0.5.5."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.knowledge.service import KnowledgeService
from poe2brain.models.builds import BuildStats, QuestRewardStatus
from poe2brain.models.common import Poe2Model
from poe2brain.pob.optimizer import explain_calc
from poe2brain.pob.stats import _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


SpiritObjective = Literal["balanced", "dps", "ehp"]
SpiritRole = Literal["core", "dps", "ehp", "sustain", "utility"]


class SpiritSourceRow(Poe2Model):
    source_type: str
    source_label: str
    amount: float
    mod_type: str = "BASE"


class WeaponSetSpiritPool(Poe2Model):
    weapon_set: Literal[1, 2]
    spirit_calculated: bool = False
    spirit_total: int = 0
    spirit_reserved: int = 0
    spirit_unreserved: int = 0
    is_overflowing: bool = False
    active_skill_names: list[str] = Field(default_factory=list)


class SpiritSkillReservation(Poe2Model):
    skill_name: str
    group_index: int | None = None
    cost: int = 0
    base_flat: float = 0.0
    base_percent: float = 0.0
    enabled: bool = True
    weapon_set: Literal["Set 1", "Set 2", "Both"] = "Both"
    active_in_weapon_set: bool = True
    support_adders: list[str] = Field(default_factory=list)
    source_item_name: str | None = None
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
    weapon_set_pools: list[WeaponSetSpiritPool] = Field(default_factory=list)
    spirit_sources: list[SpiritSourceRow] = Field(default_factory=list)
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
    notes: list[str] = Field(default_factory=list)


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

    # Fallback: check if skill exists with 0/None reservation (e.g. Blasphemy or non-Spirit skill)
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
        # Derive profile from PoE2 SQLite skill_types for any skill not in curated table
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

    # Archetype multipliers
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

    # Respect existing build core investment (equipped & enabled, FullDPS, linked supports)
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


def solve_spirit_knapsack(
    items: Sequence[SpiritSkillReservation],
    capacity: int,
) -> tuple[list[SpiritSkillReservation], list[SpiritSkillReservation], bool, str | None]:
    """Exact 0/1 integer dynamic programming knapsack over Spirit reservations.

    Guarantees global optimality over integer Spirit costs, respects `is_locked_include` locks,
    and breaks ties by preferring already-equipped skills and lower total Spirit cost.
    """
    cap = max(0, int(capacity))
    locked = [it for it in items if it.is_locked_include]
    optional = [it for it in items if not it.is_locked_include]

    locked_cost = sum(max(0, int(it.cost)) for it in locked)
    if locked_cost > cap:
        reason = (
            f"Locked include_skills require {locked_cost} Spirit, exceeding budget "
            f"{cap} (short by {locked_cost - cap} Spirit)."
        )
        return list(locked), list(optional), True, reason

    rem_cap = cap - locked_cost
    zero_cost_selected = [it for it in optional if it.cost <= 0 and it.value_score > 0]
    non_positive_dropped = [it for it in optional if it.value_score <= 0]
    dp_items = [it for it in optional if it.cost > 0 and it.value_score > 0]

    selected_opt: list[SpiritSkillReservation] = list(zero_cost_selected)
    dropped_opt: list[SpiritSkillReservation] = list(non_positive_dropped)

    if dp_items and rem_cap > 0:
        step = math.gcd(rem_cap, *(int(it.cost) for it in dp_items))
        step = max(1, step)
        scaled_cap = rem_cap // step
        n = len(dp_items)

        # State tuple: (scaled_value_int, equipped_count, -total_cost)
        dp: list[tuple[int, int, int]] = [(0, 0, 0)] * (scaled_cap + 1)
        keep: list[bytearray] = [bytearray(scaled_cap + 1) for _ in range(n)]

        for idx, item in enumerate(dp_items):
            c_raw = int(item.cost)
            c_scaled = c_raw // step
            if c_scaled > scaled_cap:
                continue
            v_int = int(round(item.value_score * 1000.0))
            eq_inc = 1 if item.is_equipped else 0
            row_keep = keep[idx]
            for w in range(scaled_cap, c_scaled - 1, -1):
                pv, peq, pneg_c = dp[w - c_scaled]
                cand = (pv + v_int, peq + eq_inc, pneg_c - c_raw)
                if cand > dp[w]:
                    dp[w] = cand
                    row_keep[w] = 1

        chosen_indices: set[int] = set()
        w = scaled_cap
        for idx in range(n - 1, -1, -1):
            if keep[idx][w]:
                chosen_indices.add(idx)
                w -= int(dp_items[idx].cost) // step

        for idx, item in enumerate(dp_items):
            if idx in chosen_indices:
                selected_opt.append(item)
            else:
                dropped_opt.append(item)
    else:
        dropped_opt.extend(dp_items)

    selected_all = [*locked, *selected_opt]
    return selected_all, dropped_opt, False, None


def _matches_weapon_set(ws_label: str, target_ws: Literal[1, 2]) -> bool:
    if ws_label == "Both":
        return True
    return ws_label == f"Set {target_ws}"


def _build_spirit_gain_ways(
    ks: KnowledgeService,
    *,
    needed: int,
    current_spirit_total: int,
    unselected_quests: Sequence[QuestRewardStatus],
    archetype: Mapping[str, bool],
) -> list[str]:
    """Return verified PoE2 0.5.5 ways to gain `+needed` Spirit."""
    ways: list[str] = []

    # 1. Missing permanent campaign Spirit quests (Act 1 +30, Act 3 +30, Interlude 3 +40 = 100)
    spirit_quests = [
        q
        for q in unselected_quests
        if (not q.selected) and q.reward and "spirit" in q.reward.lower()
    ]
    if spirit_quests:
        q_labels = ", ".join(f"{q.act} {q.area} ({q.reward})" for q in spirit_quests)
        ways.append(f"Claim unselected permanent campaign Spirit quest(s): {q_labels}.")
    elif current_spirit_total < 100:
        quest_rows = ks.db.query_all(
            "SELECT act_label, area, source, stat_text FROM quest_rewards "
            "WHERE lower(stat_text) LIKE '%spirit%' ORDER BY act ASC"
        )
        q_summary = ", ".join(
            f"{r['act_label']} {r['area']} ({r['stat_text']})" for r in quest_rows
        )
        missing_base = 100 - current_spirit_total
        ways.append(
            f"Campaign Spirit appears incomplete ({current_spirit_total}/100 base; missing "
            f"+{missing_base}): verify {q_summary or 'Act 1 +30, Act 3 +30, Interlude 3 +40'}."
        )

    # 2. Verified SQLite 0.5.5 Spirit augments
    azcapa_line = "+15 to Spirit"
    for h in ks.inspect_augment("Soul Core of Azcapa", limit=4):
        if h.name.lower() == "soul core of azcapa":
            mw = (h.slot_effects or {}).get("Martial Weapon")
            if mw:
                azcapa_line = str(mw[0])
            break
    sockets_needed = max(1, math.ceil(needed / 15))
    ways.append(
        f"Socket {sockets_needed}x Soul Core of Azcapa in a Martial Weapon "
        f"({azcapa_line} per socket)."
    )

    majesty_line = "+3 to Spirit per Idol socketed in your Equipment"
    for h in ks.inspect_augment("Carved Majesty", limit=4):
        if h.name.lower() == "carved majesty":
            ba = (h.slot_effects or {}).get("Body Armour")
            if ba:
                majesty_line = str(ba[0])
            break
    ways.append(f"Socket Carved Majesty in Body Armour ({majesty_line}).")

    # 3. Gear rolls (Amulet / Body Armour / Sceptre)
    if needed <= 15:
        ways.append(
            "Solar Amulet implicit (+10 to +15 Spirit) or a low-tier Amulet/Body Armour Spirit "
            "prefix covers this breakpoint without changing weapons."
        )
    elif needed <= 50:
        ways.append(
            f"Roll a +{needed}–50 Spirit prefix on Amulet (or Solar Amulet implicit + prefix) "
            "or a +30–60 Spirit prefix on Body Armour."
        )
    else:
        sceptre_hint = (
            " (or Rabbit Idol +15% increased Spirit in a Sceptre socket)"
            if archetype.get("caster") or archetype.get("minion")
            else ""
        )
        ways.append(
            f"Combine Amulet (+30–50 Spirit) + Body Armour (+30–60 Spirit) prefixes, or equip "
            f"a Sceptre (100 base Spirit + % increased Spirit){sceptre_hint}."
        )

    return ways


def optimize_spirit_reservations(
    service: BuildService,
    slot: str = "main",
    *,
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: Sequence[str] | None = None,
    exclude_skills: Sequence[str] | None = None,
    candidate_skills: Sequence[str] | None = None,
    objective: SpiritObjective = "balanced",
) -> SpiritOptimizationReport:
    """Audit both Weapon Sets' Spirit pools, extract Spirit provenance, and solve an exact 0/1
    integer knapsack over active/candidate persistent Spirit skills and support adders.
    """
    summary = service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
    stats: BuildStats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    skills_block = summary.get("skills") or {}
    items = summary.get("items") or []
    socket_groups = skills_block.get("socketGroups") or []
    raw_reservations = skills_block.get("spiritReservations") or []

    ks = KnowledgeService()
    notes: list[str] = []

    cur_ws: Literal[1, 2] = (
        2 if stats.weapon_set == 2 else (2 if stats.item_tab_weapon_set == 2 else 1)
    )
    target_ws: Literal[1, 2] = 2 if weapon_set == 2 else (1 if weapon_set == 1 else cur_ws)

    # Index socket groups by index for linked-support & Spirit support-adder detection
    group_by_index: dict[int, Mapping[str, Any]] = {
        int(sg["index"]): sg
        for sg in socket_groups
        if isinstance(sg, Mapping) and sg.get("index") is not None
    }

    # Extract Spirit provenance from explain_calc("Spirit")
    spirit_sources: list[SpiritSourceRow] = []
    try:
        calc_report = explain_calc(service, "Spirit", slot=slot)
        for mod in calc_report.modifiers:
            if mod.stat_name != "Spirit":
                continue
            if isinstance(mod.value, (int, float)) and float(mod.value) != 0.0:
                spirit_sources.append(
                    SpiritSourceRow(
                        source_type=mod.source_type,
                        source_label=mod.source_label,
                        amount=round(float(mod.value), 2),
                        mod_type=mod.mod_type,
                    )
                )
    except Exception as exc:
        notes.append(f"Spirit provenance breakdown unavailable: {exc}")

    # Build normalized reservation rows from PoB2 skills.spiritReservations + SQLite support adders
    archetype = _detect_archetype(stats, skills_block, items)
    all_reservations: list[SpiritSkillReservation] = []

    for sr in raw_reservations:
        if not isinstance(sr, Mapping) or not sr.get("skillName"):
            continue
        sk_name = str(sr["skillName"])
        g_idx = int(sr["groupIndex"]) if sr.get("groupIndex") is not None else None
        enabled = bool(sr.get("enabled", True))
        ws_raw = str(sr.get("weaponSet") or "Both")
        ws_lbl: Literal["Set 1", "Set 2", "Both"] = (
            ws_raw if ws_raw in ("Set 1", "Set 2", "Both") else "Both"
        )
        active_in_ws = bool(sr.get("activeInWeaponSet", True))
        base_flat = round(float(sr.get("baseFlat") or 0.0), 2)
        base_pct = round(float(sr.get("basePercent") or 0.0), 2)
        reserved_val = int(sr.get("reserved") or 0)
        src_item = str(sr["sourceItemName"]) if sr.get("sourceItemName") else None

        # Inspect socket group supports for Spirit-adding support gems (e.g. Clarity I +10)
        support_adders: list[str] = []
        adder_cost_total = 0
        linked_supports = 0
        include_full_dps = False
        if g_idx is not None and g_idx in group_by_index:
            sg = group_by_index[g_idx]
            include_full_dps = bool(sg.get("includeInFullDPS"))
            for gem in sg.get("gems") or []:
                if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                    continue
                if not gem.get("isSupport"):
                    continue
                linked_supports += 1
                g_name = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if not g_name:
                    continue
                resolved_sup, sup_cost, _ = _lookup_skill_mechanics(ks, g_name)
                if sup_cost is not None and sup_cost > 0:
                    support_adders.append(f"{resolved_sup} (+{sup_cost})")
                    adder_cost_total += sup_cost

        _, sql_cost, stypes = _lookup_skill_mechanics(ks, sk_name)
        if reserved_val > 0:
            eff_cost = reserved_val
        elif base_flat > 0:
            eff_cost = int(round(base_flat)) + adder_cost_total
        elif src_item is not None:
            eff_cost = adder_cost_total
        elif sql_cost is not None:
            eff_cost = sql_cost + adder_cost_total
        else:
            eff_cost = adder_cost_total

        score, role, rationale = _score_spirit_skill(
            sk_name,
            cost=eff_cost,
            skill_types=stypes,
            objective=objective,
            archetype=archetype,
            is_equipped=True,
            enabled=enabled,
            linked_supports=linked_supports,
            include_in_full_dps=include_full_dps,
            source_item_name=src_item,
        )
        all_reservations.append(
            SpiritSkillReservation(
                skill_name=sk_name,
                group_index=g_idx,
                cost=eff_cost,
                base_flat=base_flat,
                base_percent=base_pct,
                enabled=enabled,
                weapon_set=ws_lbl,
                active_in_weapon_set=active_in_ws,
                support_adders=support_adders,
                source_item_name=src_item,
                is_equipped=True,
                is_locked_include=False,
                value_score=score,
                role=role,
                rationale=rationale,
            )
        )

    # Audit BOTH Weapon Set 1 and Weapon Set 2 Spirit pools
    has_swap_weapon = any(
        isinstance(it, Mapping) and str(it.get("slot") or "") in ("Weapon 1 Swap", "Weapon 2 Swap")
        for it in items
    )
    alt_ws: Literal[1, 2] = 2 if cur_ws == 1 else 1
    alt_spirit_total = stats.spirit_total
    alt_spirit_reserved: int | None = None
    alt_spirit_unreserved: int | None = None
    alt_spirit_calc = False

    if has_swap_weapon or weapon_set == alt_ws:
        try:
            audit_res = service.audit_build(slot=slot, apply_dewater=False)
            ws_audit = audit_res.weapon_swap_audit
            if ws_audit is not None and ws_audit.alternate_spirit_calculated:
                alt_spirit_calc = True
                alt_spirit_total = ws_audit.alternate_spirit_total
                alt_spirit_reserved = ws_audit.alternate_spirit_reserved
                alt_spirit_unreserved = ws_audit.alternate_spirit_unreserved
        except Exception:
            pass

    pools_by_ws: dict[Literal[1, 2], WeaponSetSpiritPool] = {}
    for ws_num in (1, 2):
        ws_lit: Literal[1, 2] = 1 if ws_num == 1 else 2
        ws_active_rows = [
            r for r in all_reservations if r.enabled and _matches_weapon_set(r.weapon_set, ws_lit)
        ]
        ws_skill_names = [r.skill_name for r in ws_active_rows]
        if ws_lit == cur_ws:
            tot = stats.spirit_total
            resv = stats.spirit_reserved
            unresv = stats.spirit_unreserved
            calc_flag = stats.spirit_calculated
            # Reconcile when summary had reservations but bridge left spirit_reserved at 0
            if resv == 0 and unresv == tot and ws_active_rows:
                summed = sum(r.cost for r in ws_active_rows)
                if summed > 0:
                    resv = summed
                    unresv = tot - resv
        elif (
            alt_spirit_calc
            and alt_spirit_reserved is not None
            and alt_spirit_unreserved is not None
        ):
            tot = alt_spirit_total
            resv = alt_spirit_reserved
            unresv = alt_spirit_unreserved
            calc_flag = True
        else:
            tot = alt_spirit_total
            resv = sum(r.cost for r in ws_active_rows)
            unresv = tot - resv
            calc_flag = stats.spirit_calculated

        pools_by_ws[ws_lit] = WeaponSetSpiritPool(
            weapon_set=ws_lit,
            spirit_calculated=calc_flag,
            spirit_total=tot,
            spirit_reserved=resv,
            spirit_unreserved=unresv,
            is_overflowing=unresv < 0,
            active_skill_names=ws_skill_names,
        )

    weapon_set_pools = [pools_by_ws[1], pools_by_ws[2]]
    active_pool = pools_by_ws[target_ws]
    capacity = max(0, active_pool.spirit_total + int(extra_spirit))

    # Build knapsack item pool for `target_ws`
    include_map: dict[str, str] = {}
    for raw_inc in include_skills or []:
        cleaned_inc = str(raw_inc).strip()
        if not cleaned_inc:
            continue
        include_map[cleaned_inc.lower()] = cleaned_inc
        res_inc, _, _ = _lookup_skill_mechanics(ks, cleaned_inc)
        include_map[res_inc.lower()] = res_inc

    exclude_set: set[str] = set()
    for raw_exc in exclude_skills or []:
        cleaned_exc = str(raw_exc).strip()
        if not cleaned_exc:
            continue
        exclude_set.add(cleaned_exc.lower())
        res_exc, _, _ = _lookup_skill_mechanics(ks, cleaned_exc)
        exclude_set.add(res_exc.lower())

    overlap = set(include_map) & exclude_set
    if overlap:
        notes.append(
            f"Skill(s) present in both include_skills and exclude_skills "
            f"({', '.join(sorted(overlap))}): honoring include_skills lock."
        )
        exclude_set -= overlap

    pool_items: list[SpiritSkillReservation] = []
    seen_lower: set[str] = set()
    other_set_only_lower: set[str] = set()

    # 1. Currently equipped persistent Spirit skills applicable to `target_ws`
    for row in all_reservations:
        low = row.skill_name.strip().lower()
        if not _matches_weapon_set(row.weapon_set, target_ws):
            other_set_only_lower.add(low)
            continue
        if low in exclude_set:
            continue
        item_copy = row.model_copy(
            update={
                "active_in_weapon_set": True,
                "is_locked_include": low in include_map,
            }
        )
        pool_items.append(item_copy)
        seen_lower.add(low)

    def _build_sqlite_candidate(
        raw_name: str,
        *,
        locked: bool = False,
        user_requested: bool = False,
    ) -> SpiritSkillReservation | None:
        resolved_name, sql_cost, stypes = _lookup_skill_mechanics(ks, raw_name)
        low_res = resolved_name.strip().lower()
        low_raw = raw_name.strip().lower()
        if low_res in seen_lower or low_raw in seen_lower:
            return None
        if (not locked) and (low_res in exclude_set or low_raw in exclude_set):
            return None
        if (not user_requested) and (not locked) and (low_res in other_set_only_lower):
            return None
        if sql_cost is None or sql_cost <= 0:
            if user_requested or locked:
                notes.append(
                    f"Candidate '{raw_name}' has no fixed Spirit reservation cost in Patch 0.5.5 "
                    "SQLite skill_mechanics; skipped from knapsack."
                )
            return None
        score, role, rationale = _score_spirit_skill(
            resolved_name,
            cost=sql_cost,
            skill_types=stypes,
            objective=objective,
            archetype=archetype,
            is_equipped=False,
            enabled=True,
        )
        # Skip low-relevance auto-candidates (e.g. Life sustains on CI builds)
        if not user_requested and not locked and score < 12.0:
            return None
        seen_lower.add(low_res)
        seen_lower.add(low_raw)
        return SpiritSkillReservation(
            skill_name=resolved_name,
            group_index=None,
            cost=sql_cost,
            base_flat=float(sql_cost),
            base_percent=0.0,
            enabled=True,
            weapon_set=f"Set {target_ws}",
            active_in_weapon_set=True,
            support_adders=[],
            source_item_name=None,
            is_equipped=False,
            is_locked_include=locked,
            value_score=score,
            role=role,
            rationale=rationale,
        )

    # 2. Any locked `include_skills` not already equipped
    for low_inc, raw_inc in include_map.items():
        if low_inc not in seen_lower:
            cand = _build_sqlite_candidate(raw_inc, locked=True, user_requested=True)
            if cand is not None:
                pool_items.append(cand)

    # 3. User-supplied `candidate_skills`
    for cand_name in candidate_skills or []:
        raw_c = str(cand_name).strip()
        if raw_c:
            cand = _build_sqlite_candidate(
                raw_c, locked=raw_c.lower() in include_map, user_requested=True
            )
            if cand is not None:
                pool_items.append(cand)

    current_ws_reserved = sum(it.cost for it in pool_items if it.is_equipped and it.enabled)
    initial_free_headroom = capacity - current_ws_reserved

    # Phase 1: Exact 0/1 knapsack over equipped skills + explicit user locks/candidates
    selected, dropped, infeasible_locks, infeasible_reason = solve_spirit_knapsack(
        pool_items, capacity
    )

    # Phase 2: If free Spirit >= 10, pack archetype-appropriate SQLite auto-candidates into
    # remaining unreserved headroom without evicting the build's already-equipped core skills.
    reserved_p1 = sum(int(it.cost) for it in selected)
    headroom_after_p1 = capacity - reserved_p1
    if (not infeasible_locks) and initial_free_headroom >= 10 and headroom_after_p1 >= 10:
        auto_candidates: list[SpiritSkillReservation] = []
        for auto_name in _AUTO_CANDIDATE_NAMES:
            cand = _build_sqlite_candidate(auto_name, locked=False, user_requested=False)
            if cand is not None:
                auto_candidates.append(cand)
        if auto_candidates:
            auto_sel, auto_drop, _, _ = solve_spirit_knapsack(auto_candidates, headroom_after_p1)
            selected = [*selected, *auto_sel]
            dropped = [*dropped, *auto_drop]

    reserved_after = sum(int(it.cost) for it in selected)
    unreserved_after = capacity - reserved_after
    total_value = round(sum(it.value_score for it in selected), 2)

    dropped_equipped = [it for it in dropped if it.is_equipped]
    added_candidates = [it for it in selected if not it.is_equipped]

    # Compute next_breakpoint + verified PoE2 0.5.5 ways to gain +N Spirit
    raw_unselected = (
        (summary.get("config") or {}).get("unselectedQuestRewards")
        or summary.get("unselectedQuestRewards")
        or []
    )
    unselected_quests = [QuestRewardStatus.model_validate(q) for q in raw_unselected]

    if infeasible_locks:
        needed = max(1, reserved_after - capacity)
        next_bp = SpiritBreakpoint(
            kind="resolve_overflow",
            additional_spirit_needed=needed,
            target_skill=", ".join(it.skill_name for it in selected if it.is_locked_include),
            target_skill_cost=reserved_after,
            ways_to_gain=_build_spirit_gain_ways(
                ks,
                needed=needed,
                current_spirit_total=active_pool.spirit_total,
                unselected_quests=unselected_quests,
                archetype=archetype,
            ),
        )
    elif active_pool.is_overflowing and dropped_equipped and current_ws_reserved > capacity:
        best_dropped = max(dropped_equipped, key=lambda it: (it.value_score, -it.cost))
        needed = max(1, current_ws_reserved - capacity)
        next_bp = SpiritBreakpoint(
            kind="resolve_overflow",
            additional_spirit_needed=needed,
            target_skill=best_dropped.skill_name,
            target_skill_cost=best_dropped.cost,
            ways_to_gain=_build_spirit_gain_ways(
                ks,
                needed=needed,
                current_spirit_total=active_pool.spirit_total,
                unselected_quests=unselected_quests,
                archetype=archetype,
            ),
        )
    else:
        # Highest-value excluded/unselected skill that does not currently fit in unreserved_after
        unselected_pool = [it for it in dropped if it.cost > max(0, unreserved_after)]
        if not unselected_pool:
            # Probe remaining verified SQLite archetype candidates not yet selected
            probe_extras: list[SpiritSkillReservation] = []
            selected_low = {it.skill_name.lower() for it in selected}
            for auto_name in _AUTO_CANDIDATE_NAMES:
                r_nm, sql_c, stypes = _lookup_skill_mechanics(ks, auto_name)
                if (
                    sql_c is None
                    or sql_c <= max(0, unreserved_after)
                    or r_nm.lower() in selected_low
                    or r_nm.lower() in exclude_set
                ):
                    continue
                sc, role, rat = _score_spirit_skill(
                    r_nm,
                    cost=sql_c,
                    skill_types=stypes,
                    objective=objective,
                    archetype=archetype,
                    is_equipped=False,
                )
                if sc >= 12.0:
                    probe_extras.append(
                        SpiritSkillReservation(
                            skill_name=r_nm,
                            cost=sql_c,
                            base_flat=float(sql_c),
                            is_equipped=False,
                            value_score=sc,
                            role=role,
                            rationale=rat,
                        )
                    )
            unselected_pool = probe_extras

        if unselected_pool:
            best_next = max(unselected_pool, key=lambda it: (it.value_score, -it.cost))
            needed = max(1, best_next.cost - max(0, unreserved_after))
            next_bp = SpiritBreakpoint(
                kind="unlock_skill",
                additional_spirit_needed=needed,
                target_skill=best_next.skill_name,
                target_skill_cost=best_next.cost,
                ways_to_gain=_build_spirit_gain_ways(
                    ks,
                    needed=needed,
                    current_spirit_total=active_pool.spirit_total,
                    unselected_quests=unselected_quests,
                    archetype=archetype,
                ),
            )
        else:
            next_bp = SpiritBreakpoint(kind="none", additional_spirit_needed=0)

    return SpiritOptimizationReport(
        slot_name=slot,
        objective=objective,
        active_weapon_set=target_ws,
        extra_spirit=int(extra_spirit),
        capacity=capacity,
        weapon_set_pools=weapon_set_pools,
        spirit_sources=spirit_sources,
        current_reservations=all_reservations,
        selected_skills=selected,
        dropped_skills=dropped,
        added_candidates=added_candidates,
        reserved_after=reserved_after,
        unreserved_after=unreserved_after,
        total_value_score=total_value,
        infeasible_locks=infeasible_locks,
        infeasible_reason=infeasible_reason,
        next_breakpoint=next_bp,
        notes=notes,
    )
