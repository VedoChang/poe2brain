# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from poe2brain.config import get_gamedata_db_path
from poe2brain.models.common import AffixSide
from poe2brain.models.crafting import ModTierSpec
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem

MARK_OF_ABYSS_MOD_ID = "MarkOfTheAbyssalLord"

POB_CLASS_TO_SLUG_PREFIX: dict[str, str] = {
    "Helmet": "Helmets",
    "Body Armour": "Body_Armours",
    "Gloves": "Gloves",
    "Boots": "Boots",
    "Shield": "Shields",
    "Buckler": "Bucklers",
    "Focus": "Foci",
    "Belt": "Belts",
    "Ring": "Rings",
    "Amulet": "Amulets",
    "Wand": "Wands",
    "Sceptre": "Sceptres",
    "Staff": "Staves",
    "Quarterstaff": "Quarterstaves",
    "Warstaff": "Quarterstaves",
    "Bow": "Bows",
    "Crossbow": "Crossbows",
    "Quiver": "Quivers",
    "One Hand Mace": "One_Hand_Maces",
    "Two Hand Mace": "Two_Hand_Maces",
    "One Hand Sword": "One_Hand_Swords",
    "Two Hand Sword": "Two_Hand_Swords",
    "One Hand Axe": "One_Hand_Axes",
    "Two Hand Axe": "Two_Hand_Axes",
    "Spear": "Spears",
    "Flail": "Flails",
    "Dagger": "Daggers",
    "Claw": "Claws",
    "Talisman": "Talismans",
    "Trap": "Traps",
}

_LEVER_ALIASES: dict[str, str] = {
    "transmute": "orb_of_transmutation",
    "transmutation": "orb_of_transmutation",
    "greater_transmute": "greater_orb_of_transmutation",
    "perfect_transmute": "perfect_orb_of_transmutation",
    "augment": "orb_of_augmentation",
    "augmentation": "orb_of_augmentation",
    "greater_augment": "greater_orb_of_augmentation",
    "perfect_augment": "perfect_orb_of_augmentation",
    "regal": "regal_orb",
    "greater_regal": "greater_regal_orb",
    "perfect_regal": "perfect_regal_orb",
    "exalt": "exalted_orb",
    "exalted": "exalted_orb",
    "greater_exalt": "greater_exalted_orb",
    "greater_exalted": "greater_exalted_orb",
    "perfect_exalt": "perfect_exalted_orb",
    "perfect_exalted": "perfect_exalted_orb",
    "chaos": "chaos_orb",
    "greater_chaos": "greater_chaos_orb",
    "perfect_chaos": "perfect_chaos_orb",
    "annul": "orb_of_annulment",
    "annulment": "orb_of_annulment",
    "alchemy": "orb_of_alchemy",
    "fracture": "fracturing_orb",
    "fracturing": "fracturing_orb",
    "whittling": "omen_of_whittling",
}


class RemovedLeverError(ValueError):
    """Raised when a caller requests a crafting currency/omen removed or absent in PoE2 0.5.5."""


_POE1_REMOVED_LEVER_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:^|_)(?:orb_of_)?scour(?:ing)?(?:_|$)"), "Orb of Scouring"),
    (re.compile(r"(?:^|_)(?:orb_of_)?alteration(?:_|$)|^alt$"), "Orb of Alteration"),
    (re.compile(r"(?:^|_)(?:orb_of_)?fusing(?:_|$)"), "Orb of Fusing"),
    (re.compile(r"(?:^|_)chromatic(?:_orb)?(?:_|$)"), "Chromatic Orb"),
    (re.compile(r"(?:^|_)fossils?(?:_|$)"), "Fossil"),
    (re.compile(r"(?:^|_)resonators?(?:_|$)"), "Resonator"),
    (re.compile(r"(?:^|_)(?:harvest|horticraft[a-z0-9_]*)(?:_|$)"), "Harvest"),
    (re.compile(r"(?:^|_)eldritch(?:_|$)"), "Eldritch currency"),
    (
        re.compile(
            r"(?:^|_)(?:crafting_bench|bench_craft|prefixes_cannot_be_changed|"
            r"suffixes_cannot_be_changed|cannot_roll_(?:attack|caster)_mods?|multimod)(?:_|$)"
        ),
        "Crafting Bench",
    ),
)

_WEAPON_CLASS_TAGS: frozenset[str] = frozenset({"weapon", "wand", "staff", "sceptre", "warstaff"})
_WEAPON_FALLBACK_SLUGS: frozenset[str] = frozenset(
    {
        "Claws",
        "Daggers",
        "Wands",
        "One_Hand_Swords",
        "One_Hand_Axes",
        "One_Hand_Maces",
        "Sceptres",
        "Spears",
        "Flails",
        "Bows",
        "Staves",
        "Two_Hand_Swords",
        "Two_Hand_Axes",
        "Two_Hand_Maces",
        "Quarterstaves",
        "Crossbows",
        "Talismans",
    }
)


def base_matches_target_class(base: BaseItemEntry, target_class: str) -> bool:
    """Return True when `base` belongs to a SQLite `crafting_levers.target_classes_json` class."""
    if base.item_class == target_class:
        return True
    if target_class == "Weapon":
        if base.item_class == "TrapTool":
            return False
        if base.id.startswith("Metadata/Items/Weapons/"):
            return True
        if _WEAPON_CLASS_TAGS.intersection(base.tags):
            return True
        return base.poe2db_slug in _WEAPON_FALLBACK_SLUGS
    slug_prefix = POB_CLASS_TO_SLUG_PREFIX.get(target_class)
    if slug_prefix and base.poe2db_slug.startswith(slug_prefix):
        return True
    return False


@dataclass(frozen=True, slots=True)
class BaseItemEntry:
    id: str
    name: str
    item_class: str
    poe2db_slug: str
    drop_level: int
    max_prefixes: int
    max_suffixes: int
    tags: tuple[str, ...]
    implicits: tuple[str, ...]
    is_live_poe2: bool


@dataclass(frozen=True, slots=True)
class ModEntry:
    mod_id: str
    mod_type: str
    family_id: str
    families: tuple[str, ...]
    base_group_slug: str
    source_pool: str
    affix_side: AffixSide
    affix_name: str
    internal_rank_asc: int
    display_tier: int
    required_level: int
    weight: int
    weight_confidence: str
    boss_tag: str | None
    currency_name: str | None
    is_alloy: bool
    removes_mod: bool
    adds_tags: tuple[str, ...]
    spawn_weights: tuple[tuple[str, int], ...]
    mod_tags: tuple[str, ...]
    stat_text: str

    def to_spec(self) -> ModTierSpec:
        return ModTierSpec(
            mod_id=self.mod_id,
            family_id=self.family_id,
            base_group_slug=self.base_group_slug,
            source_pool=self.source_pool,
            affix_side=self.affix_side,
            affix_name=self.affix_name or None,
            internal_rank_asc=max(1, self.internal_rank_asc),
            display_tier=max(1, self.display_tier),
            required_level=self.required_level,
            weight=self.weight,
            weight_confidence=self.weight_confidence,
            boss_tag=self.boss_tag,
            tags=list(self.mod_tags),
            stat_text=self.stat_text,
        )


@dataclass(frozen=True, slots=True)
class LeverEntry:
    lever_id: str
    name: str
    category: str
    is_active_drop_in_patch: bool
    applies_to_rarities: str
    target_classes: tuple[str, ...]
    max_item_level: int | None
    min_mod_level_floor: int | None
    omen_side_constraint: AffixSide | None
    omen_boss_constraint: str | None
    forced_mods: dict[str, str]
    description: str


@dataclass(frozen=True, slots=True)
class CraftingMod:
    mod_id: str
    mod_type: str
    family_id: str
    families: tuple[str, ...]
    affix_side: AffixSide
    display_tier: int
    required_level: int
    stat_text: str
    adds_tags: tuple[str, ...] = ()
    mod_tags: tuple[str, ...] = ()
    fractured: bool = False
    is_desecrated: bool = False
    is_abyss_mark: bool = False

    @classmethod
    def from_entry(
        cls,
        entry: ModEntry,
        *,
        fractured: bool = False,
        is_desecrated: bool | None = None,
    ) -> CraftingMod:
        desec = is_desecrated if is_desecrated is not None else (entry.source_pool == "desecrated")
        return cls(
            mod_id=entry.mod_id,
            mod_type=entry.mod_type,
            family_id=entry.family_id,
            families=entry.families,
            affix_side=entry.affix_side,
            display_tier=entry.display_tier,
            required_level=entry.required_level,
            stat_text=entry.stat_text,
            adds_tags=entry.adds_tags,
            mod_tags=entry.mod_tags,
            fractured=fractured,
            is_desecrated=desec,
            is_abyss_mark=(
                "Mark of the Abyssal Lord" in entry.stat_text
                or entry.mod_id == MARK_OF_ABYSS_MOD_ID
            ),
        )


@dataclass(slots=True)
class CraftingState:
    base: BaseItemEntry
    ilvl: int
    rarity: ItemRarity = ItemRarity.NORMAL
    mods: list[CraftingMod] = field(default_factory=list)
    quality: int = 0
    catalyst_tag: str | None = None

    def clone(self) -> CraftingState:
        return CraftingState(
            base=self.base,
            ilvl=self.ilvl,
            rarity=self.rarity,
            mods=list(self.mods),
            quality=self.quality,
            catalyst_tag=self.catalyst_tag,
        )

    @property
    def prefix_count(self) -> int:
        return sum(1 for m in self.mods if m.affix_side == AffixSide.PREFIX)

    @property
    def suffix_count(self) -> int:
        return sum(1 for m in self.mods if m.affix_side == AffixSide.SUFFIX)

    def max_slots_for_rarity(self, rarity: ItemRarity | None = None) -> tuple[int, int]:
        rar = rarity or self.rarity
        if rar == ItemRarity.NORMAL:
            return 0, 0
        if rar == ItemRarity.MAGIC:
            return 1, 1
        return self.base.max_prefixes, self.base.max_suffixes

    def has_open_prefix(self, rarity: ItemRarity | None = None) -> bool:
        max_p, _ = self.max_slots_for_rarity(rarity)
        return self.prefix_count < max_p

    def has_open_suffix(self, rarity: ItemRarity | None = None) -> bool:
        _, max_s = self.max_slots_for_rarity(rarity)
        return self.suffix_count < max_s

    @property
    def has_fractured(self) -> bool:
        return any(m.fractured for m in self.mods)

    @property
    def has_desecrated(self) -> bool:
        return any(m.is_desecrated for m in self.mods)

    @property
    def has_abyss_mark(self) -> bool:
        return any(m.is_abyss_mark for m in self.mods)

    def blocked_families(self) -> set[str]:
        return {fam for m in self.mods for fam in m.families}

    def effective_tags(self) -> set[str]:
        tags = set(self.base.tags)
        for m in self.mods:
            tags.update(m.adds_tags)
        tags.add("default")
        return tags


@dataclass(frozen=True, slots=True)
class TargetSpec:
    label: str
    affix_side: AffixSide
    mod_type: str
    family_id: str
    matching_mod_ids: frozenset[str]
    matching_entries: tuple[ModEntry, ...]
    max_display_tier: int | None = 1
    defaulted_to_t1: bool = False

    def is_satisfied_by(self, state: CraftingState) -> bool:
        return any(m.mod_id in self.matching_mod_ids for m in state.mods)

    def is_family_blocked_by_junk(self, state: CraftingState) -> bool:
        if self.is_satisfied_by(state):
            return False
        return any(self.family_id in m.families for m in state.mods)


@dataclass(frozen=True, slots=True)
class PoolEvalResult:
    lever: LeverEntry
    omens: tuple[LeverEntry, ...]
    hit_probability: float
    collateral_remove_probability: float
    eligible_pool_weight: int
    target_weight: int
    matching_tiers: tuple[ModEntry, ...]
    notes: str = ""
    warnings: tuple[str, ...] = ()


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def _extract_primary_roll_bounds(stat_text: str) -> tuple[float, float] | None:
    first_line = stat_text.splitlines()[0] if stat_text else ""
    range_m = re.search(r"\(([+-]?\d+(?:\.\d+)?)\s*-\s*([+-]?\d+(?:\.\d+)?)\)", first_line)
    if range_m:
        a, b = abs(float(range_m.group(1))), abs(float(range_m.group(2)))
        return min(a, b), max(a, b)
    num_m = re.search(r"[+-]?(\d+(?:\.\d+)?)", first_line)
    if num_m:
        v = abs(float(num_m.group(1)))
        return v, v
    return None


_RANGE_OR_NUM_TOKEN_RE = re.compile(
    r"\((?P<lo>[+-]?\d+(?:\.\d+)?)\s*-\s*(?P<hi>[+-]?\d+(?:\.\d+)?)\)"
    r"|(?P<num>[+-]?\d+(?:\.\d+)?)"
)


def _extract_all_roll_bounds(stat_text: str) -> list[tuple[float, float]]:
    bounds: list[tuple[float, float]] = []
    for m in _RANGE_OR_NUM_TOKEN_RE.finditer(stat_text):
        if m.group("lo") is not None and m.group("hi") is not None:
            a, b = abs(float(m.group("lo"))), abs(float(m.group("hi")))
            bounds.append((min(a, b), max(a, b)))
        elif m.group("num") is not None:
            v = abs(float(m.group("num")))
            bounds.append((v, v))
    return bounds


def _strip_numbers_to_pattern(text: str) -> str:
    s = re.sub(r"[+-]?\([^)]*\)", "#", text)
    s = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", s)
    return re.sub(r"\s+", " ", s).strip().lower()


class PoolCatalog:
    """SQLite hydration, tag/base loading, and data normalization for PoE2 crafting pools."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_gamedata_db_path()
        if not self.db_path.is_file():
            raise FileNotFoundError(
                f"PoE2 gamedata SQLite not found at {self.db_path}. Run scripts/sync_gamedata.py."
            )
        self._conn = sqlite3.connect(
            f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._levers_by_key: dict[str, LeverEntry] = {}
        self._all_levers: list[LeverEntry] = []
        self._mods_by_slug: dict[str, list[ModEntry]] = {}
        self._bases_cache: dict[str, BaseItemEntry] = {}
        self._load_levers()

    def close(self) -> None:
        self._conn.close()

    def _load_levers(self) -> None:
        rows = self._conn.execute("SELECT * FROM crafting_levers ORDER BY name").fetchall()
        for r in rows:
            side_raw = r["omen_side_constraint"]
            side = AffixSide(side_raw) if side_raw in ("prefix", "suffix") else None
            entry = LeverEntry(
                lever_id=r["lever_id"],
                name=r["name"],
                category=r["category"],
                is_active_drop_in_patch=bool(r["is_active_drop_in_patch"]),
                applies_to_rarities=r["applies_to_rarities"],
                target_classes=tuple(json.loads(r["target_classes_json"])),
                max_item_level=r["max_item_level"],
                min_mod_level_floor=r["min_mod_level_floor"],
                omen_side_constraint=side,
                omen_boss_constraint=r["omen_boss_constraint"],
                forced_mods=json.loads(r["forced_mods_json"]),
                description=r["description"],
            )
            self._all_levers.append(entry)
            self._levers_by_key[entry.lever_id] = entry
            self._levers_by_key[_norm_key(entry.name)] = entry

    def list_levers(
        self, category: str | None = None, *, active_only: bool = True
    ) -> list[LeverEntry]:
        out = self._all_levers
        if category is not None:
            out = [lv for lv in out if lv.category == category]
        if active_only:
            out = [lv for lv in out if lv.is_active_drop_in_patch]
        return list(out)

    def resolve_lever(self, name_or_id: str, *, allow_legacy: bool = False) -> LeverEntry:
        key = _norm_key(name_or_id)
        if "recombinat" in key and not allow_legacy:
            raise RemovedLeverError(
                "Recombinators (and Omen of Recombination) were phased out in PoE2 Patch 0.5 "
                "(Return of the Ancients). Use Essences, Perfect Essences, Verisium Alloys, "
                "Desecration Bones, or Omens instead."
            )
        if "homogenising" in key or "homogenizing" in key:
            key = key.replace("homogenizing", "homogenising")

        key = _LEVER_ALIASES.get(key, key)
        entry = self._levers_by_key.get(key)
        if entry is None:
            for pat, poe1_label in _POE1_REMOVED_LEVER_PATTERNS:
                if pat.search(key):
                    raise RemovedLeverError(
                        f"{poe1_label!r} ({name_or_id!r}) does not exist in Path of Exile 2: "
                        "PoE1 reset currencies (Scouring/Alteration/Fusing/Chromatic), Fossils, "
                        "Resonators, Harvest, Eldritch currencies, and the Crafting Bench were "
                        "removed. Use PoE2 Tiered Orbs, Essences, Perfect/Corrupted Essences, "
                        "Verisium Alloys, Desecration Bones, or Omens instead."
                    )
            for cand_key, cand in self._levers_by_key.items():
                if key in cand_key:
                    entry = cand
                    break
        if entry is None:
            raise ValueError(f"Unknown PoE2 crafting lever: {name_or_id!r}")
        if not entry.is_active_drop_in_patch and not allow_legacy:
            raise RemovedLeverError(
                f"{entry.name!r} is NOT active in PoE2 Patch 0.5.5: Omen of Homogenising "
                "Exaltation/Coronation were removed from drop pools in Patch 0.4, and "
                "Recombinators were phased out in Patch 0.5."
            )
        return entry

    def lever_matches_base_class(self, base: BaseItemEntry, lever: LeverEntry) -> bool:
        """Check whether `lever` applies to `base`'s item class using SQLite `target_classes`."""
        if not lever.target_classes:
            return True
        return any(base_matches_target_class(base, cls) for cls in lever.target_classes)

    def bone_family_for_base(self, base: BaseItemEntry) -> str | None:
        """Return the active Desecration Bone family (`Jawbone`/`Rib`/`Collarbone`) for `base`."""
        for lv in self.list_levers("bone", active_only=True):
            if self.lever_matches_base_class(base, lv):
                parts = lv.name.rsplit(" ", 1)
                if len(parts) == 2:
                    return parts[1]
        return None

    def matching_bone_for_base(
        self, base: BaseItemEntry, attempted_bone: LeverEntry
    ) -> LeverEntry | None:
        """Return the matching bone lever for `base` preserving tier prefix when available."""
        tier_prefix = attempted_bone.name.split(" ", 1)[0]
        compat = [
            lv
            for lv in self.list_levers("bone", active_only=True)
            if self.lever_matches_base_class(base, lv)
        ]
        if not compat:
            return None
        for lv in compat:
            if lv.name.startswith(f"{tier_prefix} "):
                return lv
        for lv in compat:
            if lv.name.startswith("Preserved "):
                return lv
        return compat[0]

    def normal_display_tier_for_mod(
        self, base_slug: str, mod: ModEntry, ilvl: int = 100
    ) -> int | None:
        """Map an Essence/Alloy/Desecrated mod to its equivalent normal-pool display tier."""
        normal_mods = self.get_mod_tiers(base_slug, "normal")
        for nm in normal_mods:
            if nm.mod_id == mod.mod_id:
                return nm.display_tier
        bounds = _extract_primary_roll_bounds(mod.stat_text)
        if bounds is None:
            return None
        same_fam = [
            nm
            for nm in normal_mods
            if nm.family_id == mod.family_id
            and nm.affix_side == mod.affix_side
            and nm.required_level <= ilvl
        ]
        if not same_fam:
            return None
        same_fam.sort(key=lambda m: m.display_tier)
        mod_hi = bounds[1]
        for nm in same_fam:
            nb = _extract_primary_roll_bounds(nm.stat_text)
            if nb is not None and mod_hi >= nb[0]:
                return nm.display_tier
        return same_fam[-1].display_tier

    def find_essence_tier_shortcuts(
        self,
        base: BaseItemEntry,
        ilvl: int,
        specs: Sequence[TargetSpec],
    ) -> list[str]:
        """Surface warnings when unqualified `<=T1` targets have deterministic T2-T4 Essences."""
        warnings: list[str] = []
        active_essences = [
            lv
            for cat in ("essence", "perfect_or_corrupted_essence", "alloy")
            for lv in self.list_levers(cat, active_only=True)
            if lv.name != "Essence of the Abyss" and lv.forced_mods
        ]
        for sp in specs:
            if not sp.defaulted_to_t1:
                continue
            best_hit: tuple[int, int, float, LeverEntry, ModEntry] | None = None
            for lv in active_essences:
                forced = self.lookup_forced_mod_entry(base, lv)
                if forced is None:
                    continue
                if forced.affix_side != sp.affix_side or forced.family_id != sp.family_id:
                    continue
                if forced.mod_id in sp.matching_mod_ids:
                    continue
                eq_tier = self.normal_display_tier_for_mod(base.poe2db_slug, forced, ilvl)
                if eq_tier is None or not (2 <= eq_tier <= 4):
                    continue
                bounds = _extract_primary_roll_bounds(forced.stat_text)
                hi_val = bounds[1] if bounds is not None else 0.0
                # Prefer lowest display_tier, then Magic->Rare essence, then higher roll
                cat_rank = 0 if lv.category == "essence" else 1
                cand = (eq_tier, cat_rank, -hi_val, lv, forced)
                if best_hit is None or cand[:3] < best_hit[:3]:
                    best_hit = cand
            if best_hit is not None:
                eq_tier, _, _, lv, forced = best_hit
                stat_line = forced.stat_text.splitlines()[0] if forced.stat_text else forced.mod_id
                warnings.append(
                    f"Target {sp.family_id!r} defaulted to <=T1 (no explicit tier given): "
                    f"{lv.name} deterministically guarantees T{eq_tier} ({stat_line}) on "
                    f"{base.poe2db_slug}; specify 't{eq_tier} {sp.family_id}' if T{eq_tier} "
                    "is acceptable."
                )
        return warnings

    def resolve_base(self, base_name_or_slug: str) -> BaseItemEntry:
        from poe2brain.knowledge.zh_aliases import translate_zh_query

        clean = translate_zh_query(base_name_or_slug.strip())
        for prefix in ("Superior ", "Exceptional ", "Runeforged ", "Runemastered "):
            if clean.startswith(prefix):
                clean = clean[len(prefix) :].strip()
        # PoE2 0.5.5 shortened "<Type> Precursor Tablet" -> "<Type> Tablet"
        if clean.lower() == "precursor tablet":
            clean = "Irradiated Tablet"
        elif "precursor tablet" in clean.lower():
            clean = re.sub(r"\bPrecursor\s+Tablet\b", "Tablet", clean, flags=re.I).strip()

        cache_key = clean.lower()
        if cache_key in self._bases_cache:
            return self._bases_cache[cache_key]

        # 1. Exact base item name match (preferring live PoE2 items)
        row = self._conn.execute(
            """
            SELECT * FROM base_items
            WHERE lower(name) = lower(?) AND poe2db_slug IS NOT NULL
            ORDER BY is_live_poe2 DESC, drop_level DESC
            LIMIT 1
            """,
            (clean,),
        ).fetchone()

        # 2. Match by poe2db_slug directly (prefer neutral base with fewest 'no_*' tags)
        if row is None:
            slug_candidates = self._conn.execute(
                """
                SELECT * FROM base_items
                WHERE lower(poe2db_slug) = lower(?)
                ORDER BY is_live_poe2 DESC, drop_level DESC
                """,
                (clean.replace(" ", "_"),),
            ).fetchall()
            if slug_candidates:
                slug_candidates.sort(
                    key=lambda r: (
                        sum(1 for t in json.loads(r["tags_json"]) if t.startswith("no_")),
                        -int(r["is_live_poe2"]),
                        -int(r["drop_level"]),
                    )
                )
                row = slug_candidates[0]

        # 3. Strip legacy 0.1 'Expert '/'Advanced ' prefix or fuzzy substring
        if row is None:
            stripped = re.sub(r"^(Expert|Advanced)\s+", "", clean, flags=re.I)
            row = self._conn.execute(
                """
                SELECT * FROM base_items
                WHERE lower(name) LIKE '%' || lower(?) || '%' AND poe2db_slug IS NOT NULL
                ORDER BY is_live_poe2 DESC, drop_level DESC
                LIMIT 1
                """,
                (stripped,),
            ).fetchone()

        if row is None:
            # 4. Synthetic fallback if slug exists in mod_tiers directly (e.g. Breach_Tablet / Ruby)
            slug_probe = clean.replace(" ", "_")
            has_slug = self._conn.execute(
                "SELECT 1 FROM mod_tiers WHERE lower(base_group_slug) = lower(?) LIMIT 1",
                (slug_probe,),
            ).fetchone()
            if has_slug:
                canon_slug = self._conn.execute(
                    "SELECT base_group_slug FROM mod_tiers "
                    "WHERE lower(base_group_slug) = lower(?) LIMIT 1",
                    (slug_probe,),
                ).fetchone()[0]
                is_small = any(
                    k in canon_slug for k in ("Tablet", "Ruby", "Emerald", "Sapphire", "Diamond")
                )
                max_ps = (
                    2 if is_small else (1 if "Flask" in canon_slug or canon_slug == "Charms" else 3)
                )
                entry = BaseItemEntry(
                    id=f"Slug/{canon_slug}",
                    name=canon_slug.replace("_", " "),
                    item_class=canon_slug,
                    poe2db_slug=canon_slug,
                    drop_level=1,
                    max_prefixes=max_ps,
                    max_suffixes=max_ps,
                    tags=("default",),
                    implicits=(),
                    is_live_poe2=True,
                )
                self._bases_cache[cache_key] = entry
                return entry
            raise ValueError(
                f"Could not resolve PoE2 base item or class slug: {base_name_or_slug!r}"
            )

        entry = BaseItemEntry(
            id=row["id"],
            name=row["name"],
            item_class=row["item_class"],
            poe2db_slug=row["poe2db_slug"],
            drop_level=int(row["drop_level"]),
            max_prefixes=int(row["max_prefixes"]),
            max_suffixes=int(row["max_suffixes"]),
            tags=tuple(json.loads(row["tags_json"])),
            implicits=tuple(json.loads(row["implicits_json"])),
            is_live_poe2=bool(row["is_live_poe2"]),
        )
        self._bases_cache[cache_key] = entry
        return entry

    def get_mod_tiers(self, base_slug: str, source_pool: str | None = None) -> list[ModEntry]:
        if base_slug not in self._mods_by_slug:
            rows = self._conn.execute(
                "SELECT * FROM mod_tiers WHERE base_group_slug = ? "
                "ORDER BY affix_side, mod_type, display_tier",
                (base_slug,),
            ).fetchall()
            parsed: list[ModEntry] = []
            for r in rows:
                side_str = r["affix_side"]
                side = (
                    AffixSide(side_str)
                    if side_str in AffixSide._value2member_map_
                    else AffixSide.NONE
                )
                sw_raw = json.loads(r["spawn_weights_json"])
                sw_tuples = tuple(
                    (str(x["tag"]), int(x["weight"])) for x in sw_raw if isinstance(x, dict)
                )
                parsed.append(
                    ModEntry(
                        mod_id=r["mod_id"],
                        mod_type=r["mod_type"],
                        family_id=r["family_id"],
                        families=tuple(json.loads(r["families_json"])),
                        base_group_slug=r["base_group_slug"],
                        source_pool=r["source_pool"],
                        affix_side=side,
                        affix_name=r["affix_name"],
                        internal_rank_asc=int(r["internal_rank_asc"]),
                        display_tier=int(r["display_tier"]),
                        required_level=int(r["required_level"]),
                        weight=int(r["weight"]),
                        weight_confidence=r["weight_confidence"],
                        boss_tag=r["boss_tag"],
                        currency_name=r["currency_name"],
                        is_alloy=bool(r["is_alloy"]),
                        removes_mod=bool(r["removes_mod"]),
                        adds_tags=tuple(json.loads(r["adds_tags_json"])),
                        spawn_weights=sw_tuples,
                        mod_tags=tuple(json.loads(r["mod_tags_json"])),
                        stat_text=r["stat_text"],
                    )
                )
            seen_ids = {m.mod_id for m in parsed}
            for lv in self._all_levers:
                if not lv.is_active_drop_in_patch or not lv.forced_mods:
                    continue
                forced_mid = lv.forced_mods.get(base_slug)
                if forced_mid is None:
                    for k_cls, v_mid in lv.forced_mods.items():
                        mapped_pref = POB_CLASS_TO_SLUG_PREFIX.get(k_cls)
                        if mapped_pref and base_slug.startswith(mapped_pref):
                            forced_mid = v_mid
                            break
                if forced_mid and forced_mid not in seen_ids:
                    frow = self._conn.execute(
                        "SELECT * FROM mod_tiers WHERE mod_id = ? LIMIT 1", (forced_mid,)
                    ).fetchone()
                    if frow is not None and frow["affix_side"] in ("prefix", "suffix"):
                        seen_ids.add(forced_mid)
                        parsed.append(
                            ModEntry(
                                mod_id=frow["mod_id"],
                                mod_type=frow["mod_type"],
                                family_id=frow["family_id"],
                                families=tuple(json.loads(frow["families_json"])),
                                base_group_slug=base_slug,
                                source_pool=frow["source_pool"]
                                if frow["source_pool"] != "normal"
                                else "essence",
                                affix_side=AffixSide(frow["affix_side"]),
                                affix_name=frow["affix_name"],
                                internal_rank_asc=int(frow["internal_rank_asc"]),
                                display_tier=int(frow["display_tier"]),
                                required_level=int(frow["required_level"]),
                                weight=0,
                                weight_confidence="deterministic",
                                boss_tag=None,
                                currency_name=lv.name,
                                is_alloy=lv.category == "alloy",
                                removes_mod=lv.category
                                in ("perfect_or_corrupted_essence", "alloy"),
                                adds_tags=tuple(json.loads(frow["adds_tags_json"])),
                                spawn_weights=(),
                                mod_tags=tuple(json.loads(frow["mod_tags_json"])),
                                stat_text=frow["stat_text"],
                            )
                        )
            self._mods_by_slug[base_slug] = parsed

        all_mods = self._mods_by_slug[base_slug]
        if source_pool is None:
            return list(all_mods)
        return [m for m in all_mods if m.source_pool == source_pool]

    def lookup_forced_mod_entry(self, base: BaseItemEntry, lever: LeverEntry) -> ModEntry | None:
        if lever.name == "Essence of the Abyss":
            return ModEntry(
                mod_id=MARK_OF_ABYSS_MOD_ID,
                mod_type=MARK_OF_ABYSS_MOD_ID,
                family_id=MARK_OF_ABYSS_MOD_ID,
                families=(MARK_OF_ABYSS_MOD_ID,),
                base_group_slug=base.poe2db_slug,
                source_pool="perfect_essence",
                affix_side=AffixSide.SUFFIX,
                affix_name="of the Abyss",
                internal_rank_asc=1,
                display_tier=1,
                required_level=1,
                weight=0,
                weight_confidence="deterministic",
                boss_tag=None,
                currency_name=lever.name,
                is_alloy=False,
                removes_mod=True,
                adds_tags=(),
                spawn_weights=(),
                mod_tags=(),
                stat_text="Bears the Mark of the Abyssal Lord",
            )

        mod_id = lever.forced_mods.get(base.poe2db_slug) or lever.forced_mods.get(base.item_class)
        if mod_id is None:
            for k, v in lever.forced_mods.items():
                mapped_pref = POB_CLASS_TO_SLUG_PREFIX.get(k)
                if mapped_pref and base.poe2db_slug.startswith(mapped_pref):
                    mod_id = v
                    break
        if mod_id is None:
            return None

        for entry in self.get_mod_tiers(base.poe2db_slug):
            if entry.mod_id == mod_id:
                return entry

        row = self._conn.execute(
            "SELECT * FROM mod_tiers WHERE mod_id = ? LIMIT 1", (mod_id,)
        ).fetchone()
        if row is not None:
            side_str = row["affix_side"]
            side = AffixSide(side_str) if side_str in ("prefix", "suffix") else AffixSide.PREFIX
            return ModEntry(
                mod_id=row["mod_id"],
                mod_type=row["mod_type"],
                family_id=row["family_id"],
                families=tuple(json.loads(row["families_json"])),
                base_group_slug=base.poe2db_slug,
                source_pool=row["source_pool"],
                affix_side=side,
                affix_name=row["affix_name"],
                internal_rank_asc=int(row["internal_rank_asc"]),
                display_tier=int(row["display_tier"]),
                required_level=int(row["required_level"]),
                weight=0,
                weight_confidence="deterministic",
                boss_tag=None,
                currency_name=lever.name,
                is_alloy=lever.category == "alloy",
                removes_mod=lever.category in ("perfect_or_corrupted_essence", "alloy"),
                adds_tags=tuple(json.loads(row["adds_tags_json"])),
                spawn_weights=(),
                mod_tags=tuple(json.loads(row["mod_tags_json"])),
                stat_text=row["stat_text"],
            )
        return None

    def resolve_target(
        self,
        base_slug: str,
        target: str | dict[str, Any] | TargetSpec,
        ilvl: int = 82,
    ) -> TargetSpec:
        if isinstance(target, TargetSpec):
            return target

        max_tier: int | None = 1
        explicit_tier_given = False
        pool_filter: str | None = None
        if isinstance(target, dict):
            query = str(
                target.get("query") or target.get("mod") or target.get("mod_id") or ""
            ).strip()
            explicit_tier_given = "max_display_tier" in target or "tier" in target
            max_tier = target.get("max_display_tier", target.get("tier", 1))
            pool_filter = target.get("source_pool")
        else:
            query = target.strip()
            # Parse inline tier prefix like "T2 Spell Damage" or "T1+ Cast Speed"
            tm = re.match(r"^[Tt](?:ier\s*)?(\d+)\+?\s+(.+)$", query)
            if tm:
                explicit_tier_given = True
                max_tier = int(tm.group(1))
                query = tm.group(2).strip()

        requested_val: float | None = None
        if not explicit_tier_given:
            vm = re.search(r"(?<![a-zA-Z])[+-]?(\d+(?:\.\d+)?)", query)
            if vm:
                requested_val = float(vm.group(1))

        candidates = [
            m
            for m in self.get_mod_tiers(base_slug)
            if m.affix_side in (AffixSide.PREFIX, AffixSide.SUFFIX)
            and (pool_filter is None or m.source_pool == pool_filter)
        ]
        if not candidates:
            raise ValueError(f"No prefix/suffix modifiers found for base_slug={base_slug!r}")

        q_low = query.lower()
        # 1. Exact mod_id match (tolerating GGG trailing '_')
        exact_id = [
            m
            for m in candidates
            if m.mod_id.lower() == q_low or m.mod_id.rstrip("_").lower() == q_low.rstrip("_")
        ]
        if exact_id:
            hit = exact_id[0]
            same_ladder = [
                m
                for m in candidates
                if m.source_pool == hit.source_pool
                and m.mod_type == hit.mod_type
                and m.display_tier <= hit.display_tier
                and m.required_level <= ilvl
            ]
            chosen = same_ladder or [hit]
            return TargetSpec(
                label=f"{hit.stat_text} (T{hit.display_tier}+)",
                affix_side=hit.affix_side,
                mod_type=hit.mod_type,
                family_id=hit.family_id,
                matching_mod_ids=frozenset(m.mod_id for m in chosen),
                matching_entries=tuple(chosen),
                max_display_tier=hit.display_tier,
            )

        # 2. Exact mod_type or family_id match (prefer normal pool if available)
        by_type = [
            m for m in candidates if m.mod_type.lower() == q_low or m.family_id.lower() == q_low
        ]
        if not by_type:
            # 3. Substring / token match on stat_text or affix_name
            raw_tokens = [
                tok.lstrip("+")
                for tok in re.split(r"\s+", re.sub(r"[^a-z0-9+%]+", " ", q_low))
                if tok.lstrip("+")
            ]
            word_tokens = [t for t in raw_tokens if not re.fullmatch(r"\d+%?", t)]
            q_tokens = raw_tokens
            scored: list[tuple[int, str, str]] = []
            grouped_ladders: dict[tuple[str, str], list[ModEntry]] = {}
            for m in candidates:
                grouped_ladders.setdefault((m.source_pool, m.mod_type), []).append(m)

            for (spool, mtype), mlist in grouped_ladders.items():
                sample_text = " ".join(
                    f"{x.stat_text} {x.affix_name} {x.mod_type} {x.boss_tag or ''}" for x in mlist
                ).lower()
                tok_ok = q_tokens and all(t in sample_text for t in q_tokens)
                word_ok = (
                    not tok_ok
                    and requested_val is not None
                    and len(word_tokens) >= 2
                    and all(t in sample_text for t in word_tokens)
                    and any(
                        (b := _extract_primary_roll_bounds(x.stat_text)) is not None
                        and b[0] <= requested_val <= b[1]
                        for x in mlist
                    )
                )
                if q_low in sample_text or tok_ok or word_ok:
                    pool_bonus = 100 if spool == "normal" else (60 if spool == "desecrated" else 40)
                    exact_sub = 50 if any(q_low in x.stat_text.lower() for x in mlist) else 0
                    shortest = min(len(x.stat_text) for x in mlist)
                    scored.append((pool_bonus + exact_sub - shortest, spool, mtype))

            if not scored:
                raise ValueError(f"Could not match modifier target {query!r} on {base_slug!r}")
            scored.sort(reverse=True)
            best_pool, best_type = scored[0][1], scored[0][2]
            by_type = [
                m for m in candidates if m.source_pool == best_pool and m.mod_type == best_type
            ]
        else:
            normal_only = [m for m in by_type if m.source_pool == "normal"]
            if normal_only:
                first_type = normal_only[0].mod_type
                by_type = [m for m in normal_only if m.mod_type == first_type]

        ilvl_ok = [m for m in by_type if m.required_level <= ilvl]
        if not ilvl_ok:
            raise ValueError(
                f"Target {query!r} on {base_slug!r} requires higher item level than ilvl={ilvl}"
            )
        ilvl_ok.sort(key=lambda m: m.display_tier)
        best_available_tier = ilvl_ok[0].display_tier
        effective_max_tier = (
            max(best_available_tier, max_tier) if max_tier is not None else ilvl_ok[-1].display_tier
        )
        chosen = [m for m in ilvl_ok if m.display_tier <= effective_max_tier]
        if requested_val is not None and not explicit_tier_given:
            val_hits = [
                m
                for m in ilvl_ok
                if (b := _extract_primary_roll_bounds(m.stat_text)) is not None
                and b[1] >= requested_val
            ]
            if val_hits:
                chosen = val_hits
                effective_max_tier = max(m.display_tier for m in chosen)

        top = chosen[0]

        # Include equivalent cross-pool Essence / Perfect Essence / Alloy / Desecrated mods
        # in the same family + affix side ONLY when a stat line matches `top`'s exact stat
        # pattern (rejecting conditional variants like "while on Full Mana" or "further than 6m")
        # and its roll magnitude satisfies the target floor.
        if pool_filter is None:
            top_line_pat = _strip_numbers_to_pattern(top.stat_text.splitlines()[0])
            chosen_bounds = [
                b[0] for m in chosen if (b := _extract_primary_roll_bounds(m.stat_text)) is not None
            ]
            min_roll_floor = (
                requested_val
                if requested_val is not None
                else (min(chosen_bounds) if chosen_bounds else None)
            )
            chosen_ids = {m.mod_id for m in chosen}
            for cand in candidates:
                if cand.mod_id in chosen_ids or cand.required_level > ilvl:
                    continue
                if cand.source_pool == top.source_pool and cand.mod_type == top.mod_type:
                    continue
                if cand.affix_side != top.affix_side or cand.family_id != top.family_id:
                    continue
                if cand.source_pool not in ("essence", "perfect_essence", "alloy", "desecrated"):
                    continue
                matching_line = next(
                    (
                        ln
                        for ln in cand.stat_text.splitlines()
                        if _strip_numbers_to_pattern(ln) == top_line_pat
                    ),
                    None,
                )
                if matching_line is None:
                    continue
                c_bounds = _extract_primary_roll_bounds(matching_line)
                if min_roll_floor is not None and c_bounds is not None:
                    if c_bounds[1] >= min_roll_floor:
                        chosen.append(cand)
                        chosen_ids.add(cand.mod_id)

        return TargetSpec(
            label=f"{top.stat_text} (<=T{effective_max_tier})",
            affix_side=top.affix_side,
            mod_type=top.mod_type,
            family_id=top.family_id,
            matching_mod_ids=frozenset(m.mod_id for m in chosen),
            matching_entries=tuple(chosen),
            max_display_tier=effective_max_tier,
            defaulted_to_t1=(
                not explicit_tier_given and requested_val is None and effective_max_tier == 1
            ),
        )

    def parse_state_from_item(self, item: ParsedItem) -> CraftingState:
        base = self.resolve_base(item.base_type)
        ilvl = item.item_level or max(base.drop_level, item.requirements.level, 82)
        all_tiers = self.get_mod_tiers(base.poe2db_slug)

        pattern_map: dict[str, list[ModEntry]] = {}
        for entry in all_tiers:
            if entry.affix_side in (
                AffixSide.PREFIX,
                AffixSide.SUFFIX,
            ) and entry.source_pool not in (
                "corrupted",
                "corruption_upgrade",
            ):
                pat = _strip_numbers_to_pattern(entry.stat_text)
                pattern_map.setdefault(pat, []).append(entry)

        catalyst_scalar = (
            1.0 + (item.quality / 100.0) if (item.catalyst_type and item.quality > 0) else 1.0
        )

        def _pick_best_entry(
            candidates: list[ModEntry],
            pmod_side: AffixSide | None,
            pmod_name: str | None,
            pmod_tier: int | None,
            pmod_req_lvl: int | None,
            pmod_domain: ModDomain,
            pmod_vals: list[float],
            pmod_ranges: list[tuple[float, float]],
        ) -> ModEntry | None:
            filtered = [
                m
                for m in candidates
                if pmod_side not in (AffixSide.PREFIX, AffixSide.SUFFIX)
                or m.affix_side == pmod_side
            ] or list(candidates)
            if not filtered:
                return None

            best_entry: ModEntry | None = None
            best_key: tuple[float, float, int] | None = None
            abs_vals = [abs(v) for v in pmod_vals]

            for m in filtered:
                score = 0.0
                if pmod_domain == ModDomain.DESECRATED:
                    score += 120.0 if m.source_pool == "desecrated" else 40.0
                else:
                    if m.source_pool == "normal":
                        score += 100.0
                    elif m.source_pool in ("perfect_essence", "alloy", "essence"):
                        score += 35.0
                    elif m.source_pool == "desecrated":
                        score += 10.0

                if m.required_level <= ilvl:
                    score += 30.0
                else:
                    score -= 200.0

                if pmod_name and m.affix_name and m.affix_name.lower() == pmod_name.lower():
                    score += 500.0
                if pmod_req_lvl is not None and m.required_level == pmod_req_lvl:
                    score += 450.0
                if pmod_tier is not None:
                    if m.display_tier == pmod_tier:
                        score += 400.0 if m.source_pool == "normal" else 220.0
                    else:
                        score -= 150.0 * abs(m.display_tier - pmod_tier)

                entry_bounds = _extract_all_roll_bounds(m.stat_text)
                if pmod_ranges and entry_bounds and len(pmod_ranges) == len(entry_bounds):
                    exact_raw = all(
                        abs(r[0] - b[0]) <= 0.05 and abs(r[1] - b[1]) <= 0.05
                        for r, b in zip(pmod_ranges, entry_bounds, strict=False)
                    )
                    exact_cat = catalyst_scalar > 1.0 and all(
                        abs(r[0] - math.floor(b[0] * catalyst_scalar)) <= 1.0
                        and abs(r[1] - math.floor(b[1] * catalyst_scalar)) <= 1.0
                        for r, b in zip(pmod_ranges, entry_bounds, strict=False)
                    )
                    if exact_raw or exact_cat:
                        score += 1000.0

                dist_penalty = 0.0
                if abs_vals and entry_bounds:
                    n_cmp = min(len(abs_vals), len(entry_bounds))
                    all_in = True
                    for idx_v in range(n_cmp):
                        v = abs_vals[idx_v]
                        lo, hi = entry_bounds[idx_v]
                        d_raw = 0.0 if lo <= v <= hi else min(abs(v - lo), abs(v - hi))
                        if catalyst_scalar > 1.0:
                            v_unscaled = v / catalyst_scalar
                            d_cat = (
                                0.0
                                if lo <= v_unscaled <= hi
                                else min(abs(v_unscaled - lo), abs(v_unscaled - hi))
                            )
                            d_best = min(d_raw, d_cat)
                        else:
                            d_best = d_raw
                        if d_best > 0.0:
                            all_in = False
                            dist_penalty += d_best
                    if all_in:
                        score += 320.0
                    else:
                        score -= min(600.0, dist_penalty * 8.0)

                cand_key = (score, -dist_penalty, -m.display_tier)
                if best_key is None or cand_key > best_key:
                    best_key = cand_key
                    best_entry = m

            return best_entry

        craft_mods: list[CraftingMod] = []
        eff_pmods = [
            pm
            for pm in item.mods
            if pm.domain in (ModDomain.EXPLICIT, ModDomain.FRACTURED, ModDomain.DESECRATED)
        ]
        idx_pm = 0
        while idx_pm < len(eff_pmods):
            pmod = eff_pmods[idx_pm]
            if idx_pm + 1 < len(eff_pmods):
                nxt_pm = eff_pmods[idx_pm + 1]
                if (
                    pmod.domain == nxt_pm.domain
                    and pmod.affix_name is None
                    and nxt_pm.affix_name is None
                ):
                    combo_text = f"{pmod.raw_text}\n{nxt_pm.raw_text}"
                    combo_pat = _strip_numbers_to_pattern(combo_text)
                    combo_matches = pattern_map.get(combo_pat)
                    if combo_matches:
                        combo_ranges = [
                            (abs(r.min), abs(r.max))
                            for r in (*pmod.roll_ranges, *nxt_pm.roll_ranges)
                        ]
                        combo_vals = [*pmod.values, *nxt_pm.values]
                        chosen_combo = _pick_best_entry(
                            combo_matches,
                            pmod.affix_side,
                            pmod.affix_name,
                            pmod.display_tier,
                            pmod.required_level,
                            pmod.domain,
                            combo_vals,
                            combo_ranges,
                        )
                        if chosen_combo is not None:
                            cb_bounds = _extract_all_roll_bounds(chosen_combo.stat_text)
                            fits_hybrid_bounds = len(combo_vals) == len(cb_bounds) and all(
                                (lo <= abs(v) <= hi)
                                or (
                                    catalyst_scalar > 1.0 and lo <= (abs(v) / catalyst_scalar) <= hi
                                )
                                for v, (lo, hi) in zip(combo_vals, cb_bounds, strict=False)
                            )
                            if fits_hybrid_bounds:
                                craft_mods.append(
                                    CraftingMod.from_entry(
                                        chosen_combo,
                                        fractured=(pmod.domain == ModDomain.FRACTURED),
                                        is_desecrated=(pmod.domain == ModDomain.DESECRATED),
                                    )
                                )
                                idx_pm += 2
                                continue

            pat = _strip_numbers_to_pattern(pmod.raw_text)
            matches = pattern_map.get(pat) or []
            pm_ranges = [(abs(r.min), abs(r.max)) for r in pmod.roll_ranges]
            chosen = _pick_best_entry(
                matches,
                pmod.affix_side,
                pmod.affix_name,
                pmod.display_tier,
                pmod.required_level,
                pmod.domain,
                pmod.values,
                pm_ranges,
            )

            if chosen is not None:
                craft_mods.append(
                    CraftingMod.from_entry(
                        chosen,
                        fractured=(pmod.domain == ModDomain.FRACTURED),
                        is_desecrated=(pmod.domain == ModDomain.DESECRATED),
                    )
                )
            else:
                side = (
                    pmod.affix_side
                    if pmod.affix_side in (AffixSide.PREFIX, AffixSide.SUFFIX)
                    else AffixSide.PREFIX
                )
                syn_fam = f"Unknown_{len(craft_mods)}"
                craft_mods.append(
                    CraftingMod(
                        mod_id=syn_fam,
                        mod_type=syn_fam,
                        family_id=syn_fam,
                        families=(syn_fam,),
                        affix_side=side,
                        display_tier=pmod.display_tier or 1,
                        required_level=pmod.required_level or 1,
                        stat_text=pmod.raw_text,
                        fractured=(pmod.domain == ModDomain.FRACTURED),
                        is_desecrated=(pmod.domain == ModDomain.DESECRATED),
                    )
                )
            idx_pm += 1

        cat_tag = item.catalyst_type.split()[0].lower() if item.catalyst_type else None
        return CraftingState(
            base=base,
            ilvl=ilvl,
            rarity=item.rarity,
            mods=craft_mods,
            quality=item.quality,
            catalyst_tag=cat_tag,
        )
