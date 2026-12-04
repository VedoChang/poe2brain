# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoB2-driven auto-target crafting planner and Patch 0.5.5 Omen discoverability catalog."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import httpx
from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import (
    AffixSide,
    BaseItemEntry,
    LeverEntry,
    ModEntry,
    ModPoolEngine,
    TargetSpec,
    _norm_key,
    _strip_numbers_to_pattern,
)
from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
from poe2brain.models.common import Poe2Model
from poe2brain.models.crafting import CraftPlanResult

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

# Canonical live Patch 0.5.5 craftable fallback bases when a build slot is empty or non-craftable.
_DEFAULT_SLOT_CRAFT_BASES: dict[str, str] = {
    "weapon 1": "Heavy Bow",
    "weapon 1 swap": "Heavy Bow",
    "weapon 2": "Primed Quiver",
    "weapon 2 swap": "Primed Quiver",
    "helmet": "Freebooter Cap",
    "body armour": "Shaman Mantle",
    "gloves": "Vaal Wraps",
    "boots": "Drakeskin Boots",
    "amulet": "Solar Amulet",
    "ring 1": "Sapphire Ring",
    "ring 2": "Sapphire Ring",
    "belt": "Utility Belt",
}

# Symbolic PoB2 stat keys -> ordered candidate SQLite mod_type / family_id probes.
_STAT_ALIAS_CANDIDATES: dict[str, tuple[str, ...]] = {
    "addedcolddamage": ("LocalColdDamage", "ColdDamage", "DamageGainedAsCold"),
    "colddamage": ("LocalColdDamage", "ColdDamage", "DamageGainedAsCold", "ColdDamagePercentage"),
    "addedfiredamage": ("LocalFireDamage", "FireDamage", "DamageGainedAsFire"),
    "firedamage": ("LocalFireDamage", "FireDamage", "DamageGainedAsFire", "FireDamagePercentage"),
    "addedlightningdamage": ("LocalLightningDamage", "LightningDamage", "DamageGainedAsLightning"),
    "lightningdamage": (
        "LocalLightningDamage",
        "LightningDamage",
        "DamageGainedAsLightning",
        "LightningDamagePercentage",
    ),
    "addedphysicaldamage": ("LocalPhysicalDamage", "PhysicalDamage"),
    "flatphysicaldamage": ("LocalPhysicalDamage", "PhysicalDamage"),
    "physicaldamage": ("LocalPhysicalDamagePercent", "LocalPhysicalDamage", "PhysicalDamage"),
    "increasedphysicaldamage": ("LocalPhysicalDamagePercent",),
    "elementaldamagewithattacks": ("IncreasedWeaponElementalDamagePercent",),
    "spelldamage": ("WeaponSpellDamage", "SpellDamage", "WeaponSpellDamageAndMana"),
    "projectiledamage": ("ProjectileDamage",),
    "critchance": (
        "LocalBaseCriticalStrikeChance",
        "SpellCriticalStrikeChance",
        "CriticalStrikeChance",
        "CriticalStrikeChanceIncrease",
    ),
    "criticalchance": (
        "LocalBaseCriticalStrikeChance",
        "SpellCriticalStrikeChance",
        "CriticalStrikeChance",
        "CriticalStrikeChanceIncrease",
    ),
    "criticalstrikechance": (
        "LocalBaseCriticalStrikeChance",
        "SpellCriticalStrikeChance",
        "CriticalStrikeChance",
        "CriticalStrikeChanceIncrease",
    ),
    "spellcritchance": ("SpellCriticalStrikeChance", "SpellCriticalStrikeChanceIncrease"),
    "spellcriticalstrikechance": (
        "SpellCriticalStrikeChance",
        "SpellCriticalStrikeChanceIncrease",
    ),
    "critmultiplier": (
        "LocalCriticalStrikeMultiplier",
        "SpellCriticalStrikeMultiplier",
        "CriticalStrikeMultiplier",
    ),
    "critmulti": (
        "LocalCriticalStrikeMultiplier",
        "SpellCriticalStrikeMultiplier",
        "CriticalStrikeMultiplier",
    ),
    "criticaldamagebonus": (
        "LocalCriticalStrikeMultiplier",
        "SpellCriticalStrikeMultiplier",
        "CriticalStrikeMultiplier",
    ),
    "criticalstrikemultiplier": (
        "LocalCriticalStrikeMultiplier",
        "SpellCriticalStrikeMultiplier",
        "CriticalStrikeMultiplier",
    ),
    "attackspeed": ("LocalIncreasedAttackSpeed", "IncreasedAttackSpeed"),
    "castspeed": ("IncreasedCastSpeed",),
    "movementspeed": ("MovementVelocity",),
    "life": ("IncreasedLife", "MaximumLifeIncreasePercent"),
    "maxlife": ("IncreasedLife", "MaximumLifeIncreasePercent"),
    "maximumlife": ("IncreasedLife", "MaximumLifeIncreasePercent"),
    "energyshield": (
        "LocalEnergyShield",
        "LocalEnergyShieldPercent",
        "EnergyShield",
        "GlobalEnergyShieldPercent",
        "BaseLocalDefences",
    ),
    "maxenergyshield": (
        "LocalEnergyShield",
        "EnergyShield",
        "LocalEnergyShieldPercent",
        "GlobalEnergyShieldPercent",
    ),
    "maximumenergyshield": (
        "LocalEnergyShield",
        "EnergyShield",
        "LocalEnergyShieldPercent",
        "GlobalEnergyShieldPercent",
    ),
    "es": ("LocalEnergyShield", "EnergyShield", "LocalEnergyShieldPercent"),
    "evasion": (
        "LocalEvasionRating",
        "LocalEvasionRatingIncreasePercent",
        "GlobalEvasionRatingPercent",
    ),
    "evasionrating": (
        "LocalEvasionRating",
        "LocalEvasionRatingIncreasePercent",
        "GlobalEvasionRatingPercent",
    ),
    "armour": (
        "LocalPhysicalDamageReductionRating",
        "LocalPhysicalDamageReductionRatingPercent",
        "GlobalPhysicalDamageReductionRatingPercent",
    ),
    "armor": (
        "LocalPhysicalDamageReductionRating",
        "LocalPhysicalDamageReductionRatingPercent",
        "GlobalPhysicalDamageReductionRatingPercent",
    ),
    "deflection": ("EvasionAppliesToDeflection", "GlobalDeflectionRating"),
    "deflectionrating": ("EvasionAppliesToDeflection", "GlobalDeflectionRating"),
    "mana": ("IncreasedMana",),
    "maxmana": ("IncreasedMana",),
    "maximummana": ("IncreasedMana",),
    "manaregen": ("ManaRegeneration",),
    "manaregeneration": ("ManaRegeneration",),
    "spirit": ("BaseSpirit",),
    "spellgemlevel": (
        "GlobalIncreaseSpellSkillGemLevel",
        "GlobalIncreaseSpellSkillGemLevelWeapon",
        "GlobalIncreaseLightningSpellSkillGemLevelWeapon",
        "GlobalIncreaseColdSpellSkillGemLevelWeapon",
        "GlobalIncreaseFireSpellSkillGemLevelWeapon",
        "GlobalIncreaseChaosSpellSkillGemLevelWeapon",
        "GlobalSkillGemLevel",
    ),
    "coldspellgemlevel": (
        "GlobalIncreaseColdSpellSkillGemLevelWeapon",
        "GlobalIncreaseSpellSkillGemLevel",
        "GlobalSkillGemLevel",
    ),
    "firespellgemlevel": (
        "GlobalIncreaseFireSpellSkillGemLevelWeapon",
        "GlobalIncreaseSpellSkillGemLevel",
        "GlobalSkillGemLevel",
    ),
    "lightningspellgemlevel": (
        "GlobalIncreaseLightningSpellSkillGemLevelWeapon",
        "GlobalIncreaseSpellSkillGemLevel",
        "GlobalSkillGemLevel",
    ),
    "chaosspellgemlevel": (
        "GlobalIncreaseChaosSpellSkillGemLevelWeapon",
        "GlobalIncreaseSpellSkillGemLevel",
        "GlobalSkillGemLevel",
    ),
    "projectilegemlevel": (
        "GlobalIncreaseProjectileSkillGemLevelWeapon",
        "GlobalIncreaseProjectileSkillGemLevel",
        "GlobalSkillGemLevel",
    ),
    "attackgemlevel": (
        "EssenceAttackSkillLevel",
        "GlobalIncreaseProjectileSkillGemLevelWeapon",
        "GlobalIncreaseMeleeSkillGemLevelWeapon",
        "GlobalSkillGemLevel",
    ),
    "meleegemlevel": (
        "GlobalIncreaseMeleeSkillGemLevelWeapon",
        "GlobalIncreaseMeleeSkillGemLevel",
        "GlobalSkillGemLevel",
    ),
    "miniongemlevel": (
        "GlobalIncreaseMinionSkillGemLevelWeapon",
        "GlobalIncreaseMinionSkillGemLevel",
        "GlobalSkillGemLevel",
    ),
    "allgemlevel": (
        "GlobalSkillGemLevel",
        "GlobalIncreaseSpellSkillGemLevel",
        "GlobalIncreaseProjectileSkillGemLevel",
    ),
    "elementalresist": (
        "AllResistances",
        "FireResistance",
        "ColdResistance",
        "LightningResistance",
    ),
    "elementalresistance": (
        "AllResistances",
        "FireResistance",
        "ColdResistance",
        "LightningResistance",
    ),
    "allresist": ("AllResistances", "FireResistance", "ColdResistance", "LightningResistance"),
    "allresistances": ("AllResistances", "FireResistance", "ColdResistance", "LightningResistance"),
    "fireresist": ("FireResistance", "AllResistances", "FireAndChaosDamageResistance"),
    "fireresistance": ("FireResistance", "AllResistances", "FireAndChaosDamageResistance"),
    "coldresist": ("ColdResistance", "AllResistances", "ColdAndChaosDamageResistance"),
    "coldresistance": ("ColdResistance", "AllResistances", "ColdAndChaosDamageResistance"),
    "lightningresist": (
        "LightningResistance",
        "AllResistances",
        "LightningAndChaosDamageResistance",
    ),
    "lightningresistance": (
        "LightningResistance",
        "AllResistances",
        "LightningAndChaosDamageResistance",
    ),
    "chaosresist": (
        "ChaosResistance",
        "FireAndChaosDamageResistance",
        "ColdAndChaosDamageResistance",
        "LightningAndChaosDamageResistance",
    ),
    "chaosresistance": (
        "ChaosResistance",
        "FireAndChaosDamageResistance",
        "ColdAndChaosDamageResistance",
        "LightningAndChaosDamageResistance",
    ),
    "accuracy": ("LocalAccuracyRating", "IncreasedAccuracy"),
    "accuracyrating": ("LocalAccuracyRating", "IncreasedAccuracy"),
    "strength": ("Strength", "AllAttributes"),
    "dexterity": ("Dexterity", "AllAttributes"),
    "intelligence": ("Intelligence", "AllAttributes"),
    "allattributes": ("AllAttributes",),
    "itemrarity": ("ItemFoundRarityIncrease",),
    "blockchance": ("LocalIncreasedBlockChance",),
}

_PAREN_QUALIFIER_RE = re.compile(r"\s*\((?:local|global)\)\s*", re.IGNORECASE)
_STOPWORDS: frozenset[str] = frozenset(
    {"to", "of", "the", "a", "an", "in", "on", "with", "for", "and", "or", "all", "your", "you"}
)

_OPERATOR_LABEL: dict[str, str] = {
    "alchemy": "Orb of Alchemy",
    "regal": "Regal Orb",
    "exalt": "Exalted Orb",
    "annul": "Orb of Annulment",
    "chaos": "Chaos Orb",
    "perfect_essence_or_alloy": "Perfect/Corrupted Essence or Verisium Alloy",
    "desecration_bone": "Desecration Bone",
}


class DerivedCraftTarget(Poe2Model):
    """One verified SQLite crafting target derived from a PoB2 slot stat weight."""

    query: str
    family_id: str
    mod_type: str
    affix_side: str
    label: str
    source_stat_id: str
    source_stat_label: str
    stat_weight: float


class WeightBasisEntry(Poe2Model):
    """Audit row recording how each top PoB2 stat weight mapped (or was skipped)."""

    stat_id: str
    stat_label: str
    weight: float
    dps_per_unit: float = 0.0
    ehp_per_unit: float = 0.0
    mapped_family_id: str | None = None
    selected: bool = False
    skip_reason: str | None = None


class AutoCraftPlanReport(Poe2Model):
    """Complete auto-derived target selection plus exact Bellman MDP crafting plan."""

    equip_slot: str
    inferred_base: str
    base_slug: str
    ilvl: int
    league: str = DEFAULT_LEAGUE
    derived_targets: list[str] = Field(default_factory=list)
    derived_target_details: list[DerivedCraftTarget] = Field(default_factory=list)
    weight_basis: list[WeightBasisEntry] = Field(default_factory=list)
    plan: CraftPlanResult
    notes: list[str] = Field(default_factory=list)


class CraftOmenEntry(Poe2Model):
    """Discoverability record for a single PoE2 Patch 0.5.5 Omen."""

    lever_id: str
    name: str
    zh_name: str | None = None
    modeled: bool
    is_active_in_patch: bool = True
    compatible_operators: list[str] = Field(default_factory=list)
    reason: str
    description: str = ""
    price_exalted: float | None = None


class CraftOmenCatalogReport(Poe2Model):
    """Full catalog of SQLite PoE2 Patch 0.5.5 Omens with solver modeling status and prices."""

    patch: str = POE2_PATCH
    league: str = DEFAULT_LEAGUE
    price_source: str = "reference_crafting_prices"
    total_omens: int = 0
    modeled_count: int = 0
    unmodeled_count: int = 0
    omens: list[CraftOmenEntry] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _CraftableLadder:
    source_pool: str
    mod_type: str
    family_id: str
    families: tuple[str, ...]
    affix_side: AffixSide
    sample_stat: str
    pattern: str
    tokens: frozenset[str]
    pool_priority: int
    is_desecrated_only: bool


def _normalize_pattern(text: str) -> str:
    cleaned = _PAREN_QUALIFIER_RE.sub(" ", text).strip()
    pat = _strip_numbers_to_pattern(cleaned)
    # Normalize leading "+#" and "#" uniformly so PoB trade text matches SQLite stat text.
    pat = re.sub(r"\+#", "#", pat)
    pat = re.sub(r"\s+", " ", pat).strip()
    return pat


def _content_tokens(text: str) -> frozenset[str]:
    cleaned = _PAREN_QUALIFIER_RE.sub(" ", text).lower()
    raw = re.findall(r"[a-z]+", cleaned)
    return frozenset(tok for tok in raw if tok not in _STOPWORDS and len(tok) >= 2)


def _compact_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.strip().lower())


def _index_craftable_ladders(
    engine: ModPoolEngine,
    base: BaseItemEntry,
    ilvl: int,
) -> list[_CraftableLadder]:
    """Return every craftable prefix/suffix mod ladder on `(base, ilvl)`."""
    base_eff_tags = set(base.tags) | {"default"}
    has_bone = engine.bone_family_for_base(base) is not None

    forced_mod_ids: set[str] = set()
    for cat in ("essence", "perfect_or_corrupted_essence", "alloy"):
        for lv in engine.list_levers(cat, active_only=True):
            if lv.name == "Essence of the Abyss":
                continue
            forced = engine._lookup_forced_mod_entry(base, lv)
            if forced is not None and forced.required_level <= ilvl:
                forced_mod_ids.add(forced.mod_id)

    grouped: dict[tuple[str, str], list[ModEntry]] = {}
    for mod in engine.get_mod_tiers(base.poe2db_slug):
        if mod.affix_side not in (AffixSide.PREFIX, AffixSide.SUFFIX):
            continue
        if mod.required_level > ilvl:
            continue
        if mod.source_pool == "normal":
            if mod.weight <= 0 or not engine._is_tag_eligible(mod, base_eff_tags):
                continue
        elif mod.source_pool == "desecrated":
            if not has_bone:
                continue
            if (mod.weight <= 0 and not mod.boss_tag) or not engine._is_tag_eligible(
                mod, base_eff_tags
            ):
                continue
        elif mod.source_pool in ("essence", "perfect_essence", "alloy"):
            if mod.mod_id not in forced_mod_ids:
                continue
        else:
            continue
        grouped.setdefault((mod.source_pool, mod.mod_type), []).append(mod)

    normal_mod_types = {mtype for spool, mtype in grouped if spool == "normal"}
    pool_prio = {
        "normal": 0,
        "desecrated": 1,
        "essence": 2,
        "perfect_essence": 3,
        "alloy": 3,
    }

    ladders: list[_CraftableLadder] = []
    for (spool, mtype), entries in grouped.items():
        entries.sort(key=lambda m: (m.display_tier, -m.required_level))
        top = entries[0]
        first_line = top.stat_text.splitlines()[0] if top.stat_text else top.mod_type
        ladders.append(
            _CraftableLadder(
                source_pool=spool,
                mod_type=mtype,
                family_id=top.family_id,
                families=top.families,
                affix_side=top.affix_side,
                sample_stat=top.stat_text,
                pattern=_normalize_pattern(first_line),
                tokens=_content_tokens(top.stat_text),
                pool_priority=pool_prio.get(spool, 4),
                is_desecrated_only=(spool == "desecrated" and mtype not in normal_mod_types),
            )
        )

    ladders.sort(key=lambda ld: (ld.pool_priority, len(ld.sample_stat), ld.mod_type))
    return ladders


def _match_stat_to_ladder(
    entry: StatWeightEntry,
    ladders: Sequence[_CraftableLadder],
) -> _CraftableLadder | None:
    """Map one PoB2 stat weight entry to the best craftable SQLite ladder on this base."""
    by_mod_type: dict[str, list[_CraftableLadder]] = {}
    by_family: dict[str, list[_CraftableLadder]] = {}
    by_pattern: dict[str, list[_CraftableLadder]] = {}
    for ld in ladders:
        by_mod_type.setdefault(ld.mod_type.lower(), []).append(ld)
        by_family.setdefault(ld.family_id.lower(), []).append(ld)
        if ld.pattern:
            by_pattern.setdefault(ld.pattern, []).append(ld)

    # 1. Exact mod_type or family_id match on stat_id or stat_label
    for raw in (entry.stat_id, entry.stat_label):
        low = raw.strip().lower()
        if not low:
            continue
        if low in by_mod_type:
            return by_mod_type[low][0]
        if low in by_family:
            return by_family[low][0]

    # 2. Canonical symbolic PoB stat alias lookup (e.g. AddedColdDamage, CritChance, Spirit)
    for raw in (entry.stat_id, entry.stat_label):
        ckey = _compact_key(raw)
        probes = _STAT_ALIAS_CANDIDATES.get(ckey)
        if not probes:
            continue
        for probe in probes:
            plow = probe.lower()
            if plow in by_mod_type:
                return by_mod_type[plow][0]
            if plow in by_family:
                return by_family[plow][0]

    # 3. Exact normalized stat-line pattern match (PoB2 trade stat text -> SQLite stat_text)
    label_pat = _normalize_pattern(entry.stat_label)
    if label_pat and label_pat in by_pattern:
        return by_pattern[label_pat][0]

    # 4. Strict content-word overlap against single-line craftable mods
    q_tokens = _content_tokens(entry.stat_label)
    if len(q_tokens) >= 2:
        want_adds = "adds" in q_tokens
        want_increased = "increased" in q_tokens
        scored: list[tuple[int, int, int, _CraftableLadder]] = []
        for ld in ladders:
            if "\n" in ld.sample_stat:
                continue
            if not q_tokens.issubset(ld.tokens):
                continue
            ld_adds = "adds" in ld.tokens
            ld_inc = "increased" in ld.tokens
            if want_adds and not ld_adds:
                continue
            if want_increased and not ld_inc:
                continue
            extra_tokens = len(ld.tokens - q_tokens)
            if extra_tokens > 2:
                continue
            scored.append((ld.pool_priority, extra_tokens, len(ld.sample_stat), ld))
        if scored:
            scored.sort(key=lambda r: (r[0], r[1], r[2], r[3].mod_type))
            return scored[0][3]

    return None


def _coerce_weight_entries(
    raw_weights: SlotStatWeights | Sequence[StatWeightEntry] | Mapping[str, float],
) -> list[StatWeightEntry]:
    if isinstance(raw_weights, SlotStatWeights):
        entries = list(raw_weights.weights)
        has_pob_ordering = any(
            e.roll_min is not None
            or e.roll_max is not None
            or e.stat_id.startswith(("explicit.", "implicit.", "enchant.", "rune."))
            for e in entries
        )
        if not has_pob_ordering:
            entries.sort(key=lambda e: (-e.weight, e.stat_id))
        return entries

    if isinstance(raw_weights, Mapping):
        entries = [
            StatWeightEntry(stat_id=str(k), stat_label=str(k), weight=float(v))
            for k, v in raw_weights.items()
        ]
        entries.sort(key=lambda e: (-e.weight, e.stat_id))
        return entries

    entries = list(raw_weights)
    has_pob_ordering = any(
        e.roll_min is not None or e.roll_max is not None for e in entries
    )
    if not has_pob_ordering:
        entries.sort(key=lambda e: (-e.weight, e.stat_id))
    return entries


def _fetch_stat_weights(
    service: BuildService,
    equip_slot: str,
    *,
    pob_slot: str,
    metric: Literal["FullDPS", "TotalEHP", "balanced"],
    league: str,
) -> SlotStatWeights | Sequence[StatWeightEntry] | Mapping[str, float]:
    compute_fn = getattr(service, "compute_stat_weights", None)
    if callable(compute_fn):
        return compute_fn(equip_slot, slot=pob_slot)

    metrics_to_try: list[Literal["FullDPS", "TotalEHP", "balanced"]] = [metric]
    for fallback_m in ("balanced", "TotalEHP", "FullDPS"):
        if fallback_m not in metrics_to_try:
            metrics_to_try.append(fallback_m)

    last_result: SlotStatWeights | None = None
    for m in metrics_to_try:
        res = service.compute_slot_trade_weights(
            equip_slot,
            build_slot=pob_slot,
            metric=m,
            league=league,
            top_n=35,
        )
        last_result = res
        if any(e.weight > 0 for e in res.weights):
            return res
    assert last_result is not None
    return last_result


def _infer_base_for_slot(
    service: BuildService | None,
    equip_slot: str,
    *,
    pob_slot: str,
    explicit_base_name: str | None,
    engine: ModPoolEngine,
    notes: list[str],
) -> BaseItemEntry:
    if explicit_base_name:
        return engine.resolve_base(explicit_base_name)

    equipped_base: str | None = None
    if service is not None and hasattr(service, "inspect_build"):
        try:
            inspected = service.inspect_build(pob_slot, include_item_raw=False)
            items = inspected.get("items") or ()
            slot_low = equip_slot.strip().lower()
            exact = next(
                (
                    it
                    for it in items
                    if isinstance(it, Mapping) and str(it.get("slot")) == equip_slot
                ),
                None,
            )
            matched = exact or next(
                (
                    it
                    for it in items
                    if isinstance(it, Mapping)
                    and str(it.get("slot") or "").strip().lower() == slot_low
                ),
                None,
            )
            if matched is not None:
                bn = str(matched.get("baseName") or "").strip()
                if bn:
                    equipped_base = bn
        except Exception:
            equipped_base = None

    if equipped_base:
        try:
            return engine.resolve_base(equipped_base)
        except ValueError:
            notes.append(
                f"Equipped base {equipped_base!r} in {equip_slot!r} is not in the SQLite craft "
                "base catalog; falling back to default slot base."
            )

    fallback_name = _DEFAULT_SLOT_CRAFT_BASES.get(equip_slot.strip().lower())
    if fallback_name:
        if not equipped_base:
            notes.append(
                f"No equipped item base found in {equip_slot!r}; using default craft base "
                f"{fallback_name!r}."
            )
        return engine.resolve_base(fallback_name)

    raise ValueError(
        f"Could not infer a craftable base item for equipment slot {equip_slot!r}; "
        "pass base_name explicitly."
    )


def _resolve_optional_live_prices(
    service: BuildService | None,
    league: str,
    *,
    offline_prices: bool,
    currency_prices_ex: dict[str, float] | None,
) -> dict[str, float] | None:
    if currency_prices_ex is not None:
        return dict(currency_prices_ex)
    if offline_prices:
        return None
    econ = getattr(service, "_economy_service", None) if service is not None else None
    owns_econ = False
    if econ is None:
        from poe2brain.trade.economy import EconomyService

        econ = EconomyService()
        owns_econ = True
    try:
        bulk = econ.get_bulk_crafting_prices(league)
        prices: dict[str, float] = {}
        for slug, quote in bulk.items():
            if quote is not None and quote.exalted > 0:
                prices[slug] = float(quote.exalted)
                prices[quote.name] = float(quote.exalted)
        rates = econ.get_reference_rates(league)
        prices["Exalted Orb"] = 1.0
        if rates.divine_exalted > 0:
            prices["Divine Orb"] = float(rates.divine_exalted)
        if rates.chaos_exalted > 0:
            prices["Chaos Orb"] = float(rates.chaos_exalted)
        return prices or None
    except (httpx.HTTPError, OSError):
        return None
    finally:
        if owns_econ:
            econ.close()


def derive_auto_craft_targets(
    service: BuildService | None,
    equip_slot: str,
    *,
    pob_slot: str = "main",
    base_name: str | None = None,
    ilvl: int = 82,
    max_targets: int = 2,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    stat_weights: SlotStatWeights | Sequence[StatWeightEntry] | Mapping[str, float] | None = None,
    metric: Literal["FullDPS", "TotalEHP", "balanced"] = "balanced",
    max_display_tier: int | None = None,
    planner: CraftingPlanner | None = None,
    currency_prices_ex: dict[str, float] | None = None,
    n_sims: int = 1000,
) -> AutoCraftPlanReport:
    """Derive verified SQLite craft targets from PoB2 stat weights and solve the MDP plan."""
    eff_max_targets = max(1, int(max_targets))
    notes: list[str] = []

    owns_planner = planner is None
    eff_planner = planner if planner is not None else CraftingPlanner()
    engine = eff_planner.engine

    try:
        base = _infer_base_for_slot(
            service,
            equip_slot,
            pob_slot=pob_slot,
            explicit_base_name=base_name,
            engine=engine,
            notes=notes,
        )

        if stat_weights is not None:
            raw_weights = stat_weights
        elif service is not None:
            raw_weights = _fetch_stat_weights(
                service,
                equip_slot,
                pob_slot=pob_slot,
                metric=metric,
                league=league,
            )
        else:
            raise ValueError("Provide either a BuildService or explicit stat_weights.")

        weight_entries = _coerce_weight_entries(raw_weights)
        ladders = _index_craftable_ladders(engine, base, ilvl)
        if not ladders:
            raise ValueError(
                f"No craftable prefix/suffix modifiers exist in SQLite for {base.name!r} "
                f"at ilvl={ilvl}."
            )

        selected_specs: list[TargetSpec] = []
        selected_details: list[DerivedCraftTarget] = []
        weight_basis: list[WeightBasisEntry] = []

        used_families: set[str] = set()
        used_prefixes = 0
        used_suffixes = 0
        desecrated_only_count = 0
        active_no_tags: set[str] = {t for t in base.tags if t.startswith("no_")}

        for entry in weight_entries:
            if entry.weight <= 0.0:
                continue

            if entry.stat_id.startswith(("implicit.", "enchant.", "rune.")):
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        skip_reason="non_explicit_stat",
                    )
                )
                continue

            ladder = _match_stat_to_ladder(entry, ladders)
            if ladder is None:
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        skip_reason="not_in_base_mod_pool",
                    )
                )
                continue

            if len(selected_specs) >= eff_max_targets:
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        mapped_family_id=ladder.family_id,
                        skip_reason="target_limit_reached",
                    )
                )
                continue

            cand_families = {ladder.family_id, *ladder.families}
            if cand_families & used_families:
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        mapped_family_id=ladder.family_id,
                        skip_reason="mutually_exclusive_family",
                    )
                )
                continue

            if ladder.is_desecrated_only and desecrated_only_count >= 1:
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        mapped_family_id=ladder.family_id,
                        skip_reason="item_limited_to_one_desecrated_mod",
                    )
                )
                continue

            if ladder.affix_side == AffixSide.PREFIX and used_prefixes >= base.max_prefixes:
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        mapped_family_id=ladder.family_id,
                        skip_reason="prefix_slots_full",
                    )
                )
                continue
            if ladder.affix_side == AffixSide.SUFFIX and used_suffixes >= base.max_suffixes:
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        mapped_family_id=ladder.family_id,
                        skip_reason="suffix_slots_full",
                    )
                )
                continue

            query_str = (
                f"T{max_display_tier} {ladder.mod_type}"
                if max_display_tier is not None
                else ladder.mod_type
            )
            try:
                spec = engine.resolve_target(base.poe2db_slug, query_str, ilvl)
            except ValueError:
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        mapped_family_id=ladder.family_id,
                        skip_reason="target_resolution_failed",
                    )
                )
                continue

            spec_adds_no = {
                t
                for m in spec.matching_entries[:1]
                for t in m.adds_tags
                if t.startswith("no_")
            }
            next_eff_tags = set(base.tags) | {"default"} | active_no_tags | spec_adds_no
            if not any(engine._is_tag_eligible(m, next_eff_tags) for m in spec.matching_entries):
                weight_basis.append(
                    WeightBasisEntry(
                        stat_id=entry.stat_id,
                        stat_label=entry.stat_label,
                        weight=round(entry.weight, 4),
                        dps_per_unit=entry.dps_per_unit,
                        ehp_per_unit=entry.ehp_per_unit,
                        mapped_family_id=ladder.family_id,
                        skip_reason="incompatible_mod_tags",
                    )
                )
                continue

            # Accept verified craftable target!
            selected_specs.append(spec)
            used_families.update(cand_families)
            used_families.add(spec.family_id)
            active_no_tags.update(spec_adds_no)
            if spec.affix_side == AffixSide.PREFIX:
                used_prefixes += 1
            else:
                used_suffixes += 1
            if all(m.source_pool == "desecrated" for m in spec.matching_entries):
                desecrated_only_count += 1

            selected_details.append(
                DerivedCraftTarget(
                    query=query_str,
                    family_id=spec.family_id,
                    mod_type=spec.mod_type,
                    affix_side=spec.affix_side.value,
                    label=spec.label,
                    source_stat_id=entry.stat_id,
                    source_stat_label=entry.stat_label,
                    stat_weight=round(entry.weight, 4),
                )
            )
            weight_basis.append(
                WeightBasisEntry(
                    stat_id=entry.stat_id,
                    stat_label=entry.stat_label,
                    weight=round(entry.weight, 4),
                    dps_per_unit=entry.dps_per_unit,
                    ehp_per_unit=entry.ehp_per_unit,
                    mapped_family_id=spec.family_id,
                    selected=True,
                )
            )

        if not selected_specs:
            raise ValueError(
                f"Could not map any positive PoB2 stat weights for slot {equip_slot!r} "
                f"to craftable SQLite modifiers on {base.name!r} (ilvl={ilvl})."
            )

        prices = _resolve_optional_live_prices(
            service,
            league,
            offline_prices=offline_prices,
            currency_prices_ex=currency_prices_ex,
        )
        plan = eff_planner.plan_craft(
            base=base.name,
            ilvl=ilvl,
            target_mods=selected_specs,
            currency_prices_ex=prices,
            league=league,
            n_sims=n_sims,
            use_fallback_prices=True,
        )

        return AutoCraftPlanReport(
            equip_slot=equip_slot,
            inferred_base=base.name,
            base_slug=base.poe2db_slug,
            ilvl=ilvl,
            league=league,
            derived_targets=[d.query for d in selected_details],
            derived_target_details=selected_details,
            weight_basis=weight_basis[:20],
            plan=plan,
            notes=notes,
        )
    finally:
        if owns_planner:
            engine.close()


def _classify_omen_reason(
    lever: LeverEntry,
    ops: Sequence[str],
) -> tuple[bool, str]:
    if ops:
        op_labels = ", ".join(_OPERATOR_LABEL.get(op, op) for op in ops)
        effect = lever.description.replace("\n", " ").strip()
        if effect:
            return True, f"Modeled with {op_labels}: {effect}"
        return True, f"Modeled in crafting MDP with {op_labels}."

    if not lever.is_active_drop_in_patch:
        return (
            False,
            "Removed/legacy in Patch 0.5.5 (phased out in Patch 0.4/0.5; excluded from active "
            "crafting solver).",
        )

    desc_low = lever.description.lower()
    lid = lever.lever_id
    if (
        "vaal orb" in desc_low
        or "corrupting" in desc_low
        or "sanctif" in desc_low
        or lid in ("omen_of_corruption", "omen_of_putrefaction", "omen_of_sanctification")
    ):
        return (
            False,
            "Vaal/corrupt-only or Sanctification terminal outcome omen (outside affix-pool MDP).",
        )
    if "divine orb" in desc_low or lid == "omen_of_the_blessed":
        return (
            False,
            "Divine Orb roll/implicit omen (affix-tier MDP does not model Divine roll ranges).",
        )
    if "orb of chance" in desc_low or lid in ("omen_of_chance", "omen_of_the_ancients"):
        return (
            False,
            "Orb of Chance Unique-chancing omen (not modeled in rare-item affix crafting MDP).",
        )
    if "waystone" in desc_low or lid.startswith("omen_of_chaotic_"):
        return (
            False,
            "Waystone-only Chaos crafting omen (outside equipment affix crafting MDP).",
        )
    if "logbook" in desc_low or lid.endswith("_saga"):
        return (
            False,
            "Expedition Logbook encounter/biome omen (non-crafting mapping utility).",
        )
    if "when you die" in desc_low or "low life" in desc_low:
        return (
            False,
            "Non-crafting survival/combat trigger omen.",
        )
    return (
        False,
        "Non-crafting mapping/vendor/encounter utility omen.",
    )


def _load_zh_names_for_omens(engine: ModPoolEngine, names: Sequence[str]) -> dict[str, str]:
    if not names:
        return {}
    placeholders = ",".join("?" for _ in names)
    rows = engine._conn.execute(
        f"SELECT en_name, locale, zh_name FROM entity_names WHERE en_name IN ({placeholders})",
        list(names),
    ).fetchall()
    locale_prio = {"zh-CN": 0, "zh-TW-s": 1, "zh-TW": 2}
    best: dict[str, tuple[int, str]] = {}
    for row in rows:
        en = str(row["en_name"])
        loc = str(row["locale"])
        zh = str(row["zh_name"] or "").strip()
        if not zh:
            continue
        prio = locale_prio.get(loc, 9)
        prev = best.get(en)
        if prev is None or prio < prev[0]:
            best[en] = (prio, zh)
    return {en: zh for en, (_prio, zh) in best.items()}


def _load_reference_prices_from_conn(engine: ModPoolEngine) -> dict[str, float]:
    rows = engine._conn.execute(
        "SELECT key, exalted FROM reference_crafting_prices WHERE kind = 'item'"
    ).fetchall()
    prices: dict[str, float] = {}
    for row in rows:
        val = float(row["exalted"])
        if val >= 0.0:
            prices[_norm_key(str(row["key"]))] = val
    return prices


def list_crafting_omens(
    *,
    db_path: Path | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = True,
    include_legacy: bool = True,
) -> CraftOmenCatalogReport:
    """List every Patch 0.5.5 Omen in SQLite with modeling status, rationale, zh_name, and price."""
    with ModPoolEngine(db_path=db_path) as engine:
        modeled_ops_by_omen: dict[str, list[str]] = {}
        for op_spec in engine.kernel._operators_by_id.values():
            for omen_id in op_spec.compatible_omens:
                ops_list = modeled_ops_by_omen.setdefault(omen_id, [])
                kind_val = op_spec.kind.value
                if kind_val not in ops_list:
                    ops_list.append(kind_val)

        all_omen_levers = engine.list_levers("omen", active_only=not include_legacy)
        zh_by_name = _load_zh_names_for_omens(engine, [lv.name for lv in all_omen_levers])
        ref_prices = _load_reference_prices_from_conn(engine)

        price_map = dict(ref_prices)
        price_source = "reference_crafting_prices"
        if not offline_prices:
            from poe2brain.trade.economy import EconomyService

            with EconomyService() as econ:
                try:
                    bulk = econ.get_bulk_crafting_prices(league)
                    live_hits = 0
                    for slug, quote in bulk.items():
                        if quote is not None and quote.exalted >= 0.0:
                            price_map[_norm_key(slug)] = float(quote.exalted)
                            price_map[_norm_key(quote.name)] = float(quote.exalted)
                            live_hits += 1
                    if live_hits > 0:
                        price_source = f"live_economy:{league}"
                except (httpx.HTTPError, OSError):
                    pass

        entries: list[CraftOmenEntry] = []
        for lv in all_omen_levers:
            ops = sorted(modeled_ops_by_omen.get(lv.lever_id, ()))
            modeled, reason = _classify_omen_reason(lv, ops)
            raw_price = price_map.get(lv.lever_id)
            if raw_price is None:
                raw_price = price_map.get(_norm_key(lv.name))
            price_ex = round(max(0.0, float(raw_price)), 3) if raw_price is not None else None
            entries.append(
                CraftOmenEntry(
                    lever_id=lv.lever_id,
                    name=lv.name,
                    zh_name=zh_by_name.get(lv.name),
                    modeled=modeled,
                    is_active_in_patch=lv.is_active_drop_in_patch,
                    compatible_operators=ops,
                    reason=reason,
                    description=lv.description.replace("\n", " ").strip(),
                    price_exalted=price_ex,
                )
            )

    entries.sort(
        key=lambda e: (
            0 if e.modeled else (1 if e.is_active_in_patch else 2),
            e.name.lower(),
        )
    )
    modeled_cnt = sum(1 for e in entries if e.modeled)
    return CraftOmenCatalogReport(
        patch=POE2_PATCH,
        league=league,
        price_source=price_source,
        total_omens=len(entries),
        modeled_count=modeled_cnt,
        unmodeled_count=len(entries) - modeled_cnt,
        omens=entries,
    )


__all__ = [
    "AutoCraftPlanReport",
    "CraftOmenCatalogReport",
    "CraftOmenEntry",
    "DerivedCraftTarget",
    "WeightBasisEntry",
    "derive_auto_craft_targets",
    "list_crafting_omens",
]
