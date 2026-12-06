# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Slim default JSON payload projections, PoE2 empty-slot summaries, and stderr size hints."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

__all__ = [
    "CORE_EQUIPMENT_SLOTS",
    "DEFAULT_LARGE_PAYLOAD_THRESHOLD_BYTES",
    "EmptySlotsInfo",
    "compute_empty_slots_summary",
    "format_build_stats_compact",
    "large_payload_stderr_hint",
    "project_ninja_character",
    "project_pob_audit",
    "project_pob_stats",
]

DEFAULT_LARGE_PAYLOAD_THRESHOLD_BYTES: int = 16_384
_MAX_SUMMARY_CHARS: int = 120

CORE_EQUIPMENT_SLOTS: tuple[str, ...] = (
    "Weapon 1",
    "Weapon 2",
    "Helmet",
    "Body Armour",
    "Gloves",
    "Boots",
    "Amulet",
    "Ring 1",
    "Ring 2",
    "Belt",
)

_SLOT_CANONICAL_MAP: dict[str, str] = {
    "weapon 1": "Weapon 1",
    "weapon 2": "Weapon 2",
    "helmet": "Helmet",
    "body armour": "Body Armour",
    "body armor": "Body Armour",
    "gloves": "Gloves",
    "boots": "Boots",
    "amulet": "Amulet",
    "ring 1": "Ring 1",
    "ring 2": "Ring 2",
    "ring 3": "Ring 3",
    "belt": "Belt",
}

_ALWAYS_2H_WEAPON_CLASSES: frozenset[str] = frozenset(
    {"Staff", "Quarterstaff", "Crossbow", "Talisman"}
)
_GIANTS_BLOOD_2H_WEAPON_CLASSES: frozenset[str] = frozenset(
    {"Two Hand Sword", "Two Hand Axe", "Two Hand Mace"}
)

_WEAPON_CLASS_ALIASES: dict[str, str] = {
    "quarterstaff": "Quarterstaff",
    "quarterstaves": "Quarterstaff",
    "warstaff": "Quarterstaff",
    "warstaves": "Quarterstaff",
    "staff": "Staff",
    "staves": "Staff",
    "crossbow": "Crossbow",
    "crossbows": "Crossbow",
    "talisman": "Talisman",
    "talismans": "Talisman",
    "bow": "Bow",
    "bows": "Bow",
    "two hand sword": "Two Hand Sword",
    "two handed sword": "Two Hand Sword",
    "two hand swords": "Two Hand Sword",
    "two handed swords": "Two Hand Sword",
    "twohandsword": "Two Hand Sword",
    "two hand axe": "Two Hand Axe",
    "two handed axe": "Two Hand Axe",
    "two hand axes": "Two Hand Axe",
    "two handed axes": "Two Hand Axe",
    "twohandaxe": "Two Hand Axe",
    "two hand mace": "Two Hand Mace",
    "two handed mace": "Two Hand Mace",
    "two hand maces": "Two Hand Mace",
    "two handed maces": "Two Hand Mace",
    "twohandmace": "Two Hand Mace",
    "one hand sword": "One Hand Sword",
    "one handed sword": "One Hand Sword",
    "one hand axe": "One Hand Axe",
    "one handed axe": "One Hand Axe",
    "one hand mace": "One Hand Mace",
    "one handed mace": "One Hand Mace",
    "wand": "Wand",
    "wands": "Wand",
    "sceptre": "Sceptre",
    "sceptres": "Sceptre",
    "spear": "Spear",
    "spears": "Spear",
    "dagger": "Dagger",
    "daggers": "Dagger",
    "flail": "Flail",
    "flails": "Flail",
    "claw": "Claw",
    "claws": "Claw",
}

_TWO_HAND_MACE_BASE_HINTS: tuple[str, ...] = ("greathammer", "greatclub", "maul", "sledge")
_TWO_HAND_SWORD_BASE_HINTS: tuple[str, ...] = ("greatsword", "greatblade", "longsword", "claymore")
_TWO_HAND_AXE_BASE_HINTS: tuple[str, ...] = ("greataxe", "halberd", "glaive")

_NON_ALNUM_SPACE_RE: Any = None

_BUILD_STATS_LOW_FREQ_KEYS: frozenset[str] = frozenset(
    {
        "stats_source",
        "life_regen",
        "es_recharge",
        "mana_net_sustain",
        "fire_resist_overcap",
        "cold_resist_overcap",
        "lightning_resist_overcap",
        "chaos_resist_overcap",
        "block_chance_max",
        "spell_block_chance",
        "effective_block_chance",
        "deflect_chance",
        "evade_chance",
        "physical_damage_reduction",
        "fire_max_hit",
        "cold_max_hit",
        "lightning_max_hit",
    }
)

_STATS_RAW_BULK_KEYS: frozenset[str] = frozenset(
    {
        "config",
        "raw_config",
        "raw_pob_stats",
        "raw_stats_dump",
        "pob_xml",
        "raw_xml",
        "raw_json",
    }
)

_AUDIT_RAW_STATS_HEADLINE_KEYS: tuple[str, ...] = (
    "main_skill",
    "calculated_skill_group",
    "full_dps",
    "total_dps",
    "effective_dps",
    "effective_dps_source",
    "player_skill_dps",
    "minion_skill_dps",
    "total_ehp",
    "life",
    "energy_shield",
    "phys_max_hit",
    "chaos_max_hit",
)

_AUDIT_DUPLICATED_BULK_KEYS: frozenset[str] = frozenset(
    {
        "baseline_stats",
        "full_baseline_stats",
        "raw_config",
        "config",
        "raw_pob_stats",
        "items",
        "equipped_items",
    }
)

_AUDIT_OMIT_WHEN_EMPTY_KEYS: frozenset[str] = frozenset(
    {
        "stripped_flags",
        "unparsed_modifiers",
        "unselected_quest_rewards",
        "hc_rip_risks",
        "bottlenecks",
        "bottleneck_codes",
        "buff_provenance",
        "clean_checks",
        "passed_checks",
        "diagnostics",
    }
)

_NINJA_HEADLINE_XML_STATS: frozenset[str] = frozenset(
    {
        "FullDPS",
        "CombinedDPS",
        "TotalDPS",
        "TotalEHP",
        "Life",
        "LifeUnreserved",
        "EnergyShield",
        "Mana",
        "ManaUnreserved",
        "Spirit",
        "SpiritReserved",
        "SpiritUnreserved",
        "FireResist",
        "ColdResist",
        "LightningResist",
        "ChaosResist",
        "Armour",
        "Evasion",
        "BlockChance",
        "EffectiveBlockChance",
        "DeflectChance",
        "PhysicalMaximumHitTaken",
        "ChaosMaximumHitTaken",
        "EffectiveMovementSpeedMod",
        "Speed",
        "CritChance",
        "CritMultiplier",
    }
)

_NINJA_RAW_BLOB_KEYS: frozenset[str] = frozenset(
    {
        "pob_xml",
        "raw_xml",
        "raw_json",
        "raw_character_json",
        "passive_tree_raw",
    }
)


class EmptySlotsInfo:
    __slots__ = ("empty_slots", "occupied_by_2h", "summary", "weapon1_class")

    def __init__(
        self,
        empty_slots: list[str],
        occupied_by_2h: bool,
        weapon1_class: str | None,
        summary: str,
    ) -> None:
        object.__setattr__(self, "empty_slots", empty_slots)
        object.__setattr__(self, "occupied_by_2h", occupied_by_2h)
        object.__setattr__(self, "weapon1_class", weapon1_class)
        object.__setattr__(self, "summary", summary)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f"{type(self).__name__!r} object is immutable")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EmptySlotsInfo):
            return NotImplemented
        return (
            self.empty_slots == other.empty_slots
            and self.occupied_by_2h == other.occupied_by_2h
            and self.weapon1_class == other.weapon1_class
            and self.summary == other.summary
        )

    def __repr__(self) -> str:
        return (
            f"EmptySlotsInfo(empty_slots={self.empty_slots!r}, "
            f"occupied_by_2h={self.occupied_by_2h!r}, "
            f"weapon1_class={self.weapon1_class!r}, summary={self.summary!r})"
        )


def _norm_token(text: str) -> str:
    global _NON_ALNUM_SPACE_RE
    if _NON_ALNUM_SPACE_RE is None:
        import re

        _NON_ALNUM_SPACE_RE = re.compile(r"[^a-z0-9]+")
    cleaned = text.strip().lower().replace("'", "").replace("\u2019", "")
    return _NON_ALNUM_SPACE_RE.sub(" ", cleaned).strip()


def _has_passive_name(names: Iterable[Any], target_norm: str) -> bool:
    for item in names:
        if isinstance(item, Mapping):
            raw = item.get("name")
        else:
            raw = item
        if raw and _norm_token(str(raw)) == target_norm:
            return True
    return False


def _detect_slot_modifiers(payload: Mapping[str, Any]) -> tuple[bool, bool]:
    """Infer `(has_giants_blood, is_ritualist)` from a stats/character/audit payload."""
    passives: list[Any] = []
    for key in ("keystones", "notables", "ascendancy_notables", "class_notables"):
        vals = payload.get(key)
        if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes)):
            passives.extend(vals)

    nested_stats = payload.get("stats") or payload.get("pob_stats")
    if isinstance(nested_stats, Mapping):
        for key in ("keystones", "notables", "ascendancy_notables"):
            vals = nested_stats.get(key)
            if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes)):
                passives.extend(vals)

    tree = payload.get("tree")
    if isinstance(tree, Mapping):
        for key in ("keystones", "notables", "ascendancyNodes"):
            vals = tree.get(key)
            if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes)):
                passives.extend(vals)

    asc_name = payload.get("ascendancy_name")
    if not asc_name and isinstance(nested_stats, Mapping):
        asc_name = nested_stats.get("ascendancy_name")
    if not asc_name and isinstance(payload.get("character"), Mapping):
        asc_name = payload["character"].get("ascendancyName") or payload["character"].get(
            "ascendancy_name"
        )

    has_giants_blood = _has_passive_name(passives, "giants blood")
    is_ritualist = (
        str(asc_name or "").strip().lower() == "ritualist"
        or _has_passive_name(passives, "unfurled finger")
    )
    return has_giants_blood, is_ritualist


def _extract_attr_or_key(entry: Any, *keys: str) -> Any:
    if isinstance(entry, Mapping):
        for k in keys:
            if k in entry and entry[k] not in (None, ""):
                return entry[k]
        return None
    for k in keys:
        val = getattr(entry, k, None)
        if val not in (None, ""):
            return val
    return None


def _normalize_weapon_class(raw_class: str | None, base_hint: str | None) -> str | None:
    cls_str = str(raw_class).strip() if raw_class else ""
    hint_low = str(base_hint).strip().lower() if base_hint else ""
    cls_norm = _norm_token(cls_str) if cls_str else ""

    # PoB2 Lua reports Quarterstaves with item.type == "Staff"; check base name first.
    if "quarterstaff" in cls_norm or "warstaff" in cls_norm:
        return "Quarterstaff"
    if (cls_norm in ("", "staff", "staves")) and "quarterstaff" in hint_low:
        return "Quarterstaff"

    if cls_norm in _WEAPON_CLASS_ALIASES:
        return _WEAPON_CLASS_ALIASES[cls_norm]

    if hint_low:
        if "quarterstaff" in hint_low:
            return "Quarterstaff"
        if "crossbow" in hint_low:
            return "Crossbow"
        if "talisman" in hint_low:
            return "Talisman"
        if "bow" in hint_low:
            return "Bow"
        if "staff" in hint_low:
            return "Staff"
        if any(tok in hint_low for tok in _TWO_HAND_MACE_BASE_HINTS):
            return "Two Hand Mace"
        if any(tok in hint_low for tok in _TWO_HAND_SWORD_BASE_HINTS):
            return "Two Hand Sword"
        if any(tok in hint_low for tok in _TWO_HAND_AXE_BASE_HINTS):
            return "Two Hand Axe"

    return cls_str or None


def _collect_equipped_by_slot(
    equipped_items: Sequence[Any] | Mapping[str, Any] | None,
) -> dict[str, Any]:
    by_slot: dict[str, Any] = {}
    if not equipped_items:
        return by_slot

    if isinstance(equipped_items, Mapping):
        for raw_slot, item in equipped_items.items():
            if item is None or item == "":
                continue
            canon = _SLOT_CANONICAL_MAP.get(str(raw_slot).strip().lower())
            if not canon:
                continue
            if isinstance(item, Mapping):
                has_identity = any(
                    item.get(k)
                    for k in (
                        "name",
                        "title",
                        "base_type",
                        "baseType",
                        "baseName",
                        "base",
                        "item_class",
                        "itemClass",
                        "type",
                    )
                )
                if not has_identity:
                    continue
            by_slot[canon] = item
        return by_slot

    for entry in equipped_items:
        raw_slot = _extract_attr_or_key(entry, "slot", "equipment_slot", "slotName")
        if not raw_slot:
            continue
        canon = _SLOT_CANONICAL_MAP.get(str(raw_slot).strip().lower())
        if not canon:
            continue
        has_identity = (
            _extract_attr_or_key(
                entry,
                "name",
                "title",
                "base_type",
                "baseType",
                "baseName",
                "base",
                "item_class",
                "itemClass",
                "weapon_class",
                "type",
            )
            is not None
        )
        if not has_identity:
            continue
        by_slot[canon] = entry
    return by_slot


def _format_empty_summary(
    empty_slots: list[str],
    *,
    occupied_by_2h: bool,
    weapon1_class: str | None,
) -> str:
    if not empty_slots:
        if occupied_by_2h and weapon1_class:
            cand = f"All core slots equipped (Weapon 2 occupied by 2H {weapon1_class})"
            return cand[:_MAX_SUMMARY_CHARS]
        return "All core slots equipped"

    prefix = "Empty slots: "
    suffix = (
        f" (Weapon 2 occupied by 2H {weapon1_class})"
        if occupied_by_2h and weapon1_class
        else ""
    )
    full_joined = prefix + ", ".join(empty_slots)
    if suffix and len(full_joined) + len(suffix) <= _MAX_SUMMARY_CHARS:
        return full_joined + suffix
    if len(full_joined) <= _MAX_SUMMARY_CHARS:
        return full_joined

    shown: list[str] = []
    for idx, slot_label in enumerate(empty_slots):
        remaining = len(empty_slots) - (idx + 1)
        tail = f" (+{remaining} more)" if remaining > 0 else ""
        candidate = prefix + ", ".join([*shown, slot_label]) + tail
        if len(candidate) > _MAX_SUMMARY_CHARS:
            break
        shown.append(slot_label)
    if not shown:
        return f"Empty slots: {len(empty_slots)} core slots"
    remaining = len(empty_slots) - len(shown)
    tail = f" (+{remaining} more)" if remaining > 0 else ""
    return prefix + ", ".join(shown) + tail


def compute_empty_slots_summary(
    equipped_items: Sequence[Any] | Mapping[str, Any] | None,
    *,
    has_giants_blood: bool = False,
    is_ritualist: bool = False,
) -> EmptySlotsInfo:
    """Evaluate core PoE2 gear slots (2H, Bow/Quiver, Giant's Blood, Ritualist Ring 3)."""
    equipped_by_slot = _collect_equipped_by_slot(equipped_items)

    weapon1_item = equipped_by_slot.get("Weapon 1")
    weapon1_class: str | None = None
    if weapon1_item is not None:
        if isinstance(weapon1_item, str):
            weapon1_class = _normalize_weapon_class(None, weapon1_item)
        else:
            raw_cls = _extract_attr_or_key(
                weapon1_item, "item_class", "itemClass", "weapon_class", "type"
            )
            base_hint = " ".join(
                str(v)
                for v in (
                    _extract_attr_or_key(weapon1_item, "base_type", "baseType", "baseName", "base"),
                    _extract_attr_or_key(weapon1_item, "name", "title"),
                )
                if v
            )
            weapon1_class = _normalize_weapon_class(
                str(raw_cls) if raw_cls is not None else None,
                base_hint or None,
            )

    core_slots: list[str] = list(CORE_EQUIPMENT_SLOTS)
    if is_ritualist:
        ring2_idx = core_slots.index("Ring 2")
        core_slots.insert(ring2_idx + 1, "Ring 3")

    occupied_by_2h = False
    empty_slots: list[str] = []

    for slot in core_slots:
        if slot in equipped_by_slot:
            continue
        if slot == "Weapon 2":
            if weapon1_class in _ALWAYS_2H_WEAPON_CLASSES:
                occupied_by_2h = True
                continue
            if weapon1_class in _GIANTS_BLOOD_2H_WEAPON_CLASSES:
                if not has_giants_blood:
                    occupied_by_2h = True
                    continue
                empty_slots.append("Weapon 2")
                continue
            if weapon1_class == "Bow":
                empty_slots.append("Weapon 2 (Quiver)")
                continue
        empty_slots.append(slot)

    summary = _format_empty_summary(
        empty_slots,
        occupied_by_2h=occupied_by_2h,
        weapon1_class=weapon1_class,
    )
    return EmptySlotsInfo(
        empty_slots=empty_slots,
        occupied_by_2h=occupied_by_2h,
        weapon1_class=weapon1_class,
        summary=summary,
    )


def _slim_item_entry(item: Any) -> tuple[Any, bool]:
    if not isinstance(item, Mapping):
        return item, False
    keep_keys = ("slot", "name", "base_type", "baseName", "item_class", "type", "rarity")
    slimmed: dict[str, Any] = {}
    for k in keep_keys:
        if k in item and item[k] not in (None, ""):
            slimmed[k] = item[k]
    runes = item.get("runes")
    if isinstance(runes, list) and runes:
        slimmed["runes"] = list(runes)
    anoint = item.get("anoint")
    if anoint:
        slimmed["anoint"] = anoint
    changed = len(slimmed) != len(item) or any(slimmed.get(k) != item.get(k) for k in slimmed)
    return slimmed, changed


def _slim_skill_group_list(groups: Sequence[Any]) -> tuple[list[Any], bool]:
    out: list[Any] = []
    omitted = False
    for grp in groups:
        if not isinstance(grp, Mapping):
            out.append(grp)
            continue
        if grp.get("enabled") is False:
            omitted = True
            continue
        active_skill = grp.get("active_skill") or grp.get("mainActiveSkillName")
        active_gems = grp.get("active_gems")
        support_gems = grp.get("support_gems")
        raw_gems = grp.get("gems")

        if isinstance(raw_gems, list) and not active_gems and not support_gems:
            derived_actives: list[str] = []
            derived_supports: list[str] = []
            for gem in raw_gems:
                if not isinstance(gem, Mapping) or gem.get("enabled") is False:
                    continue
                gname = gem.get("name") or gem.get("nameSpec")
                if not gname:
                    continue
                if gem.get("isSupport"):
                    derived_supports.append(str(gname))
                else:
                    derived_actives.append(str(gname))
            active_gems = derived_actives
            support_gems = derived_supports
            if not active_skill and derived_actives:
                active_skill = derived_actives[0]
            omitted = True

        if not active_skill and not active_gems and not support_gems:
            omitted = True
            continue

        entry: dict[str, Any] = {}
        if "index" in grp:
            entry["index"] = grp["index"]
        if grp.get("is_main_group") or grp.get("isMainSkill"):
            entry["is_main_group"] = True
        if grp.get("slot"):
            entry["slot"] = grp["slot"]
        if active_skill:
            entry["active_skill"] = active_skill
        if isinstance(active_gems, list) and len(active_gems) > 1:
            entry["active_gems"] = list(active_gems)
        if isinstance(support_gems, list) and support_gems:
            entry["support_gems"] = list(support_gems)

        if len(entry) != len(grp) or set(entry.keys()) != set(grp.keys()):
            omitted = True
        out.append(entry)
    return out, omitted


def _slim_tree_block(tree: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    out: dict[str, Any] = {}
    omitted = False
    if "treeVersion" in tree:
        out["treeVersion"] = tree["treeVersion"]
    alloc_ids = tree.get("allocatedNodeIds")
    if "allocatedCount" in tree:
        out["allocatedCount"] = tree["allocatedCount"]
    elif isinstance(alloc_ids, list):
        out["allocatedCount"] = len(alloc_ids)
    if isinstance(alloc_ids, list):
        omitted = True

    for key in ("keystones", "ascendancyNodes"):
        raw_nodes = tree.get(key)
        if isinstance(raw_nodes, list):
            names = [
                str(n["name"]) if isinstance(n, Mapping) and n.get("name") else str(n)
                for n in raw_nodes
                if n
            ]
            out[key] = names
            if any(isinstance(n, Mapping) for n in raw_nodes):
                omitted = True
    notables = tree.get("notables")
    if isinstance(notables, list):
        out["notables_count"] = len(notables)
        if notables or "notables" in tree:
            omitted = True
    return out, omitted or len(out) != len(tree)


def _slim_build_stats_dict(stats: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """Produce a slim copy of a `BuildStats` dict without attaching top-level hint metadata."""
    out: dict[str, Any] = {}
    omitted = False

    life_val = stats.get("life")
    mana_val = stats.get("mana")
    attrs_met = stats.get("attributes_met", True)
    mana_ok = bool(stats.get("mana_payable", True)) and bool(stats.get("mana_sustainable", True))
    calc_sg = stats.get("calculated_skill_group")
    main_sk = stats.get("main_skill")
    weapon_set = stats.get("weapon_set")
    total_dps = stats.get("total_dps")
    eff_dps = stats.get("effective_dps")

    for key, val in stats.items():
        if key in _BUILD_STATS_LOW_FREQ_KEYS:
            omitted = True
            continue
        if key == "notables" and isinstance(val, list):
            omitted = True
            if val:
                out["notables_count"] = len(val)
            continue
        if key in ("missing_fire_resist", "missing_cold_resist", "missing_lightning_resist"):
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val == 0:
                omitted = True
                continue
        if key in ("req_str", "req_dex", "req_int") and attrs_met is True:
            omitted = True
            continue
        if key in ("mana_regen", "mana_cost", "mana_per_second_cost") and mana_ok:
            omitted = True
            continue
        if key == "life_unreserved" and life_val is not None and val == life_val:
            omitted = True
            continue
        if key == "mana_unreserved" and mana_val is not None and val == mana_val:
            omitted = True
            continue
        if key == "combined_dps" and val in (total_dps, eff_dps):
            omitted = True
            continue
        if key in ("movement_speed_while_using_skill", "item_rarity_pct"):
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val == 0:
                omitted = True
                continue
        if key == "unresolved_equipment_slots" and isinstance(val, list) and not val:
            omitted = True
            continue
        if key == "source_skill_group" and val == calc_sg:
            omitted = True
            continue
        if key == "source_main_skill" and val == main_sk:
            omitted = True
            continue
        if key == "item_tab_weapon_set" and val == weapon_set:
            omitted = True
            continue
        if key == "skill_group_confirmed" and val is False:
            omitted = True
            continue
        out[key] = val

    return out, omitted


def _ensure_empty_slots_summary(out: dict[str, Any], source: Mapping[str, Any]) -> None:
    if out.get("empty_slots_summary"):
        return
    raw_items = source.get("equipped_items")
    if raw_items is None:
        raw_items = source.get("items")
    if raw_items is None:
        return
    has_gb, is_rit = _detect_slot_modifiers(source)
    out["empty_slots_summary"] = compute_empty_slots_summary(
        raw_items,
        has_giants_blood=has_gb,
        is_ritualist=is_rit,
    ).summary


def project_pob_stats(payload: dict[str, Any], *, full: bool = False) -> dict[str, Any]:
    """Project a PoB2 build stats payload into slim default mode (or preserve full mode)."""
    if full:
        out = dict(payload)
        _ensure_empty_slots_summary(out, payload)
        return out

    omitted = False
    out: dict[str, Any] = {}
    stats_subset, stats_omitted = _slim_build_stats_dict(payload)
    if stats_omitted:
        omitted = True

    for key, val in stats_subset.items():
        if key in _STATS_RAW_BULK_KEYS:
            omitted = True
            continue
        if key == "pob_code" and isinstance(val, str):
            out["pob_code_len"] = len(val)
            omitted = True
            continue
        if key in ("allocated_node_ids", "allocatedNodeIds") and isinstance(val, list):
            out["allocated_node_ids_count"] = len(val)
            omitted = True
            continue
        if key in ("equipped_items", "items") and isinstance(val, list):
            slim_items: list[Any] = []
            for item in val:
                s_item, changed = _slim_item_entry(item)
                if changed:
                    omitted = True
                slim_items.append(s_item)
            out[key] = slim_items
            continue
        if key == "skill_groups" and isinstance(val, list):
            slim_groups, grp_omitted = _slim_skill_group_list(val)
            if grp_omitted:
                omitted = True
            out[key] = slim_groups
            continue
        if key == "skills" and isinstance(val, Mapping):
            slim_skills: dict[str, Any] = {}
            for sk_k in ("mainSocketGroup", "sourceSocketGroup", "skillGroupConfirmed"):
                if sk_k in val:
                    slim_skills[sk_k] = val[sk_k]
            if isinstance(val.get("socketGroups"), list):
                slim_grps, _ = _slim_skill_group_list(val["socketGroups"])
                slim_skills["socketGroups"] = slim_grps
            out[key] = slim_skills
            omitted = True
            continue
        if key == "tree" and isinstance(val, Mapping):
            slim_tree, tree_omitted = _slim_tree_block(val)
            if tree_omitted:
                omitted = True
            out[key] = slim_tree
            continue
        if key == "stats" and isinstance(val, Mapping):
            nested_slim, nested_omitted = _slim_build_stats_dict(val)
            if nested_omitted:
                omitted = True
            out[key] = nested_slim
            continue
        out[key] = val

    _ensure_empty_slots_summary(out, payload)

    if omitted:
        out["_payload_mode"] = "slim"
        out["_hint"] = "Pass full=True (--full) for complete item mods and raw config."
    return out


def _compact_list_entries(items: Sequence[Any]) -> tuple[list[Any], bool]:
    out: list[Any] = []
    omitted = False
    for entry in items:
        if not isinstance(entry, Mapping):
            out.append(entry)
            continue
        cleaned = {k: v for k, v in entry.items() if v not in (None, "", [], {})}
        if len(cleaned) != len(entry):
            omitted = True
        out.append(cleaned)
    return out, omitted


def _slim_audit_dict(payload: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    out: dict[str, Any] = {}
    omitted = False

    sust_raw = payload.get("sustainable_pinnacle_stats")
    spirit_over = (
        isinstance(sust_raw, Mapping)
        and bool(sust_raw.get("spirit_calculated"))
        and int(sust_raw.get("spirit_unreserved") or 0) < 0
    )

    for key, val in payload.items():
        if key in _AUDIT_DUPLICATED_BULK_KEYS:
            omitted = True
            continue
        if key == "raw_stats" and isinstance(val, Mapping):
            compact_raw = {k: val[k] for k in _AUDIT_RAW_STATS_HEADLINE_KEYS if k in val}
            if len(compact_raw) < len(val):
                omitted = True
            out[key] = compact_raw
            continue
        if key == "sustainable_pinnacle_stats" and isinstance(val, Mapping):
            slim_sust, sust_omitted = _slim_build_stats_dict(val)
            if sust_omitted:
                omitted = True
            out[key] = slim_sust
            continue
        if key == "skill_weapon_sets":
            omitted = True
            continue
        if key == "spirit_reservations" and isinstance(val, list):
            if not val or not spirit_over:
                omitted = True
                continue
            active_res = [
                {
                    "skill_name": r.get("skill_name"),
                    "reserved": r.get("reserved"),
                    "weapon_set": r.get("weapon_set"),
                }
                for r in val
                if isinstance(r, Mapping)
                and r.get("enabled", True)
                and r.get("active_in_weapon_set", True)
                and int(r.get("reserved") or 0) > 0
            ]
            if active_res:
                out[key] = active_res
            omitted = True
            continue
        if key == "active_skill_telemetry":
            if not isinstance(val, Mapping):
                if val is None:
                    omitted = True
                    continue
            else:
                parts = val.get("parts") or []
                is_interesting = (
                    int(val.get("totem_limit") or 0) > 1
                    or bool(val.get("triggered_by"))
                    or len(parts) >= 2
                )
                if not is_interesting:
                    omitted = True
                    continue
        if key == "weapon_swap_audit" and val is None:
            omitted = True
            continue
        if key == "attribute_margins" and isinstance(val, Mapping):
            if not val or all(isinstance(v, (int, float)) and v > 15 for v in val.values()):
                omitted = True
                continue
        if key in _AUDIT_OMIT_WHEN_EMPTY_KEYS:
            if val in (None, [], {}):
                omitted = True
                continue
            if isinstance(val, list) and key in (
                "stripped_flags",
                "unparsed_modifiers",
                "unselected_quest_rewards",
                "hc_rip_risks",
            ):
                compacted, sub_omitted = _compact_list_entries(val)
                if sub_omitted:
                    omitted = True
                out[key] = compacted
                continue
        out[key] = val

    return out, omitted


def project_pob_audit(payload: dict[str, Any], *, full: bool = False) -> dict[str, Any]:
    """Project a PoB2 dewatering audit payload into slim default mode (or preserve full mode)."""
    if full:
        return dict(payload)

    out, omitted = _slim_audit_dict(payload)
    if omitted:
        out["_payload_mode"] = "slim"
        out["_hint"] = "Pass full=True (--full) for complete audit diagnostics and raw stats."
    return out


def project_ninja_character(payload: dict[str, Any], *, full: bool = False) -> dict[str, Any]:
    """Project a poe.ninja character payload, stripping raw PoB blobs and adding slot summary."""
    if full:
        out = dict(payload)
        _ensure_empty_slots_summary(out, payload)
        return out

    omitted = False
    out: dict[str, Any] = {}

    for key, val in payload.items():
        if key == "pob_code":
            if isinstance(val, str) and val:
                out["pob_code_len"] = len(val)
                omitted = True
            elif val is not None:
                omitted = True
            continue
        if key in _NINJA_RAW_BLOB_KEYS:
            if isinstance(val, str) and val and key == "pob_xml":
                out["pob_xml_len"] = len(val)
            omitted = True
            continue
        if key == "xml_stats" and isinstance(val, Mapping):
            slim_xml = {k: v for k, v in val.items() if k in _NINJA_HEADLINE_XML_STATS}
            if len(slim_xml) < len(val):
                omitted = True
                out["xml_stats_total_keys"] = len(val)
            out[key] = slim_xml
            continue
        if key in ("equipped_items", "items") and isinstance(val, list):
            slim_items: list[Any] = []
            for item in val:
                s_item, changed = _slim_item_entry(item)
                if changed:
                    omitted = True
                slim_items.append(s_item)
            out[key] = slim_items
            continue
        if key == "skill_groups" and isinstance(val, list):
            slim_groups, grp_omitted = _slim_skill_group_list(val)
            if grp_omitted:
                omitted = True
            out[key] = slim_groups
            continue
        if key == "probed_points" and isinstance(val, list):
            slim_pts: list[Any] = []
            for pt in val:
                if (
                    isinstance(pt, Mapping)
                    and isinstance(pt.get("pob_code"), str)
                    and pt["pob_code"]
                ):
                    pt_copy = {k: v for k, v in pt.items() if k != "pob_code"}
                    pt_copy["pob_code_len"] = len(pt["pob_code"])
                    slim_pts.append(pt_copy)
                    omitted = True
                else:
                    slim_pts.append(pt)
            out[key] = slim_pts
            continue
        if key == "pob_stats" and isinstance(val, Mapping):
            slim_ps, ps_omitted = _slim_build_stats_dict(val)
            if ps_omitted:
                omitted = True
            out[key] = slim_ps
            continue
        if key == "dewatered_audit" and isinstance(val, Mapping):
            slim_aud, aud_omitted = _slim_audit_dict(val)
            if aud_omitted:
                omitted = True
            out[key] = slim_aud
            continue
        out[key] = val

    _ensure_empty_slots_summary(out, payload)

    if omitted:
        out["_payload_mode"] = "slim"
        out["_hint"] = (
            "Pass full=True (--full) for complete pob_code and xml_stats, "
            "or use poe2_pob_import_character / --load-pob to load into a PoB2 slot."
        )
    return out


def format_build_stats_compact(data: Mapping[str, Any], *, title: str | None = None) -> str:
    """Format a crisp, scannable <=340B human/Markdown build stats summary (pure stdlib)."""
    lvl = data.get("level")
    cls = data.get("class_name") or "Unknown"
    asc = data.get("ascendancy_name") or "None"
    slot = data.get("slot", "main")
    skill = data.get("main_skill") or "unknown"
    sg = data.get("calculated_skill_group")
    ws = data.get("weapon_set")
    src_sg = data.get("source_skill_group")
    ctx_parts: list[str] = []
    if sg is not None:
        ctx_parts.append(f"SG#{sg}")
    if ws is not None:
        ctx_parts.append(f"WS{ws}")
    if src_sg is not None and src_sg != sg:
        ctx_parts.append(f"saved SG#{src_sg}")
    ctx_str = f" ({', '.join(ctx_parts)})" if ctx_parts else ""
    prefix = f"{title}: " if title and title != "PoB2 Build Stats" else ""

    eff_dps = float(data.get("effective_dps") or 0.0)
    ehp = float(data.get("total_ehp") or 0.0)
    life = float(data.get("life") or 0.0)
    es = float(data.get("energy_shield") or 0.0)
    mana = float(data.get("mana") or 0.0)

    if data.get("spirit_calculated"):
        sp_res = int(data.get("spirit_reserved") or 0)
        sp_tot = int(data.get("spirit_total") or 0)
        sp_free = int(data.get("spirit_unreserved") or 0)
        spirit_str = f"{sp_res}/{sp_tot} ({sp_free:+d})"
    else:
        spirit_str = "n/a"

    fr = float(data.get("fire_resist") or 0.0)
    cr = float(data.get("cold_resist") or 0.0)
    lr = float(data.get("lightning_resist") or 0.0)
    chaos_val = float(data.get("chaos_resist") or 0.0)
    chaos_str = "CI" if data.get("chaos_immune") else f"{chaos_val:.0f}%"

    lines: list[str] = [
        f"{prefix}Lv{lvl} {cls}/{asc} [{slot}] · {skill}{ctx_str}",
        f"DPS {eff_dps:,.0f} | EHP {ehp:,.0f} | Life {life:,.0f} / ES {es:,.0f} / Mana {mana:,.0f}",
        f"Spirit {spirit_str} | Res {fr:.0f}/{cr:.0f}/{lr:.0f}/{chaos_str}",
    ]

    phys_hit = float(data.get("phys_max_hit") or 0.0)
    ele_hits = [
        float(data.get(k) or 0.0)
        for k in ("fire_max_hit", "cold_max_hit", "lightning_max_hit")
        if float(data.get(k) or 0.0) > 0.0
    ]
    chaos_hit = float(data.get("chaos_max_hit") or 0.0)
    hit_parts: list[str] = []
    if phys_hit > 0:
        hit_parts.append(f"Phys {phys_hit:,.0f}")
    if ele_hits:
        hit_parts.append(f"Ele {min(ele_hits):,.0f}")
    if chaos_hit > 0:
        hit_parts.append(f"Chaos {chaos_hit:,.0f}")
    if hit_parts:
        lines.append("MaxHit " + " / ".join(hit_parts))

    def_parts: list[str] = []
    ev = float(data.get("evasion") or 0.0)
    arm = float(data.get("armour") or 0.0)
    blk = float(data.get("block_chance") or 0.0)
    defl = float(data.get("deflection_chance") or 0.0)
    if ev > 0:
        def_parts.append(f"Ev {ev:,.0f}")
    if arm > 0:
        def_parts.append(f"Arm {arm:,.0f}")
    if blk > 0:
        def_parts.append(f"Blk {blk:.0f}%")
    if defl > 0:
        def_parts.append(f"Defl {defl:.0f}%")
    ms_mod = float(data.get("movement_speed_mod") or 0.0)
    atk_spd = float(data.get("attack_cast_speed") or 0.0)
    if ms_mod > 0:
        def_parts.append(f"Move {ms_mod:.2f}x")
    if atk_spd > 0:
        def_parts.append(f"Spd {atk_spd:.2f}/s")
    if def_parts:
        lines.append(" | ".join(def_parts))

    empty_summary = str(data.get("empty_slots_summary") or "").strip()
    if empty_summary.startswith("Empty slots:"):
        lines.append(empty_summary)

    return "\n".join(lines)


def large_payload_stderr_hint(
    serialized: str | bytes,
    *,
    threshold_bytes: int = DEFAULT_LARGE_PAYLOAD_THRESHOLD_BYTES,
    full: bool = False,
) -> str | None:
    """Return a single-line stderr hint when serialized JSON exceeds `threshold_bytes`."""
    if full or threshold_bytes <= 0:
        return None
    byte_len = len(serialized) if isinstance(serialized, bytes) else len(serialized.encode("utf-8"))
    if byte_len <= threshold_bytes:
        return None
    kb = byte_len / 1024.0
    return (
        f"[poe2-hint] JSON output is {kb:.1f} KB — "
        "narrow with --fields, --compact, --json-out <file>, or pass --full to silence."
    )
