# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Non-destructive PoB2 build contribution ablation engine (gems, items, passives, config)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.knowledge.tree import PassiveTree, load_passive_tree
from poe2brain.models.builds import BuildStats
from poe2brain.models.common import Poe2Model
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.stats import _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

AblationKind = Literal["node", "gem", "item", "config", "affix"]
AblationScope = Literal["all", "node", "gem", "item", "config", "affix"]

_VALID_SCOPES: frozenset[str] = frozenset({"all", "node", "gem", "item", "config", "affix"})
_AFFIX_TAG_PREFIX_RE = re.compile(r"^(?:\{[^}]+\}\s*)+")
_ITEM_FOOTER_FLAGS: frozenset[str] = frozenset(
    {
        "corrupted",
        "twice corrupted",
        "mirrored",
        "split",
        "unidentified",
        "desecrated",
        "sanctified",
        "historic",
        "relic unique",
        "foil unique",
        "--------",
    }
)

_CORE_GEAR_SLOT_ORDER: dict[str, int] = {
    "Weapon 1": 0,
    "Weapon 1 Swap": 0,
    "Weapon 2": 1,
    "Weapon 2 Swap": 1,
    "Body Armour": 2,
    "Helmet": 3,
    "Gloves": 4,
    "Boots": 5,
    "Amulet": 6,
    "Ring 1": 7,
    "Ring 2": 8,
    "Belt": 9,
}

_PERMANENT_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "resistancePenalty",
        "enemyIsBoss",
        "enemyLevel",
        "detonateDeadCorpseLife",
        "ailmentMode",
        "cooldownMode",
        "physMode",
        "lifeRegenMode",
        "resourceGainMode",
        "repeatMode",
        "ChanceToIgnoreEnemyPhysicalDamageReductionMode",
        "EHPUnluckyWorstOf",
        "DisableEHPGainOnBlock",
        "armourCalculationMode",
        "warcryMode",
        "enemySizePreset",
        "presetBossSkills",
    }
)

_NEUTRAL_CONFIG_BOILERPLATE_PREFIXES: tuple[str, ...] = (
    "quest",
    "raiseSpectreEnable",
    "summonCompanionEnable",
    "summonElementalRelicEnable",
)

_NEUTRAL_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "companionInPresence",
        "doomBlastSource",
        "ConcPathBypassCD",
        "FlickerStrikeBypassCD",
        "VigilantStrikeBypassCD",
    }
)

# Priority order for PoB2 config levers most likely to inflate DPS or EHP.
_HIGH_IMPACT_CONFIG_ORDER: dict[str, int] = {
    key: idx
    for idx, key in enumerate(
        (
            "useFrenzyCharges",
            "overrideFrenzyCharges",
            "usePowerCharges",
            "overridePowerCharges",
            "useEnduranceCharges",
            "overrideEnduranceCharges",
            "multiplierRage",
            "conditionEnemyShocked",
            "enemyShockMagnitude",
            "buffUnholyMight",
            "buffOnslaught",
            "buffTailwind",
            "buffArcaneSurge",
            "buffAdrenaline",
            "buffFortification",
            "buffElusive",
            "inDemonForm",
            "conditionEnemyArmourBroken",
            "conditionEnemyFullyBrokenArmour",
            "conditionEnemyExposed",
            "conditionEnemyWithered",
            "multiplierWitheredStackCount",
            "conditionEnemyIntimidated",
            "conditionChampionIntimidate",
            "conditionEnemyBlinded",
            "conditionEnemyChilled",
            "conditionEnemyFrozen",
            "conditionEnemyIgnited",
            "conditionEnemyBleeding",
            "conditionEnemyPoisoned",
            "conditionEnemyCursed",
            "conditionCritRecently",
            "conditionKilledRecently",
            "conditionHitRecently",
            "conditionBeenHitRecently",
            "conditionLowLife",
            "conditionFullLife",
            "conditionMoving",
            "conditionStationary",
            "conditionLeeching",
            "conditionOnConsecratedGround",
            "conditionBlocking",
            "conditionSurrounded",
            "enemyPhysicalReduction",
            "enemyFireResist",
            "enemyColdResist",
            "enemyLightningResist",
            "enemyChaosResist",
        )
    )
}


class AblationItem(Poe2Model):
    """Measured DPS, EHP, and Spirit impact of removing or disabling one build component."""

    kind: AblationKind
    target_id: str
    label: str
    dps_before: float
    dps_after: float
    dps_delta_pct: float
    ehp_before: float
    ehp_after: float
    ehp_delta_pct: float
    spirit_delta: float | None = None
    orphaned_nodes: int = 0
    path_contribution: bool = False
    notes: list[str] = Field(default_factory=list)


class PairwiseAblationItem(Poe2Model):
    """Measured pairwise synergy when removing two build components simultaneously via CoW."""

    first_kind: AblationKind
    first_target_id: str
    first_label: str
    second_kind: AblationKind
    second_target_id: str
    second_label: str
    first_dps_delta_pct: float
    second_dps_delta_pct: float
    combined_dps_delta_pct: float
    additive_expected_pct: float
    synergy_dps_pct: float
    first_ehp_delta_pct: float
    second_ehp_delta_pct: float
    combined_ehp_delta_pct: float
    additive_expected_ehp_pct: float
    synergy_ehp_pct: float
    notes: list[str] = Field(default_factory=list)


class BuildAblationReport(Poe2Model):
    slot: str = "main"
    kind: str = "all"
    equip_slot: str | None = None
    item_name: str | None = None
    baseline_dps: float = 0.0
    baseline_ehp: float = 0.0
    entries: list[AblationItem] = Field(default_factory=list)
    pairwise_entries: list[PairwiseAblationItem] = Field(default_factory=list)
    complete: bool = True
    total_candidates: int = 0
    evaluated_candidates: int = 0
    skipped_candidates: list[str] = Field(default_factory=list)
    summary_notes: list[str] = Field(default_factory=list)


def _pct_delta(before: float, after: float) -> float:
    if abs(before) > 1e-9:
        return round(((after - before) / before) * 100.0, 2)
    if abs(after) <= 1e-9:
        return 0.0
    return 100.0 if after > 0.0 else -100.0


def _impact_score(item: AblationItem) -> float:
    return abs(item.dps_delta_pct) + 0.5 * abs(item.ehp_delta_pct)


def _extract_stat_float(mapping: Mapping[str, Any], *keys: str) -> float:
    for key in keys:
        val = mapping.get(key)
        if val is not None:
            return float(val)
    return 0.0


def _restore_scratch(service: BuildService, source_slot: str, scratch_slot: str) -> None:
    try:
        service.undo(scratch_slot)
    except Exception:
        service.clone_slot(source_slot, scratch_slot, activate=False)


def _try_ablate_slots_batch(
    service: BuildService,
    slot: str,
    scenarios: list[dict[str, Any]],
) -> dict[str, tuple[BuildStats | None, bool, str | None]] | None:
    """Run batched read-only in-Lua CoW ablations in one RPC, or return None for fallback."""
    if not scenarios:
        return {}
    try:
        res = service.bridge.call("ablate_slots_batch", {"slot": slot, "scenarios": scenarios})
    except Exception:
        return None
    if not isinstance(res, Mapping) or res.get("fastCoW") is not True:
        return None
    raw_results = res.get("results")
    if not isinstance(raw_results, list):
        return None

    char_blk = res.get("character")
    skills_blk = res.get("skills")
    tree_blk = res.get("tree")
    cfg_blk = res.get("config")
    items_blk = res.get("items")

    out: dict[str, tuple[BuildStats | None, bool, str | None]] = {}
    for row in raw_results:
        if not isinstance(row, Mapping):
            continue
        sc_id = str(row.get("id") or "")
        if not sc_id:
            continue
        if row.get("fallbackRequired") is True:
            out[sc_id] = (None, True, None)
            continue
        if row.get("ok") is True and isinstance(row.get("stats"), Mapping):
            st = _to_build_stats(
                row["stats"],
                character=char_blk,
                skills=skills_blk,
                tree=tree_blk,
                config=cfg_blk,
                items=items_blk,
            )
            out[sc_id] = (st, False, None)
        else:
            out[sc_id] = (None, False, str(row.get("error") or "batch ablation failed"))
    return out


def _disable_gem_in_xml(
    base_xml: str,
    *,
    group_index: int,
    gem_index: int,
    gem_name: str,
    gem_id: str | None = None,
    skill_id: str | None = None,
) -> str | None:
    """Return XML with one `<Gem>` in the active `<SkillSet>` toggled to `enabled="false"`."""
    try:
        root = ET.fromstring(base_xml)
    except ET.ParseError:
        return None

    skills_el = root.find("Skills")
    if skills_el is None:
        return None

    active_set_id = skills_el.get("activeSkillSet")
    skill_sets = skills_el.findall("SkillSet")
    if skill_sets:
        target_set = (
            next((ss for ss in skill_sets if ss.get("id") == active_set_id), None)
            if active_set_id
            else None
        )
        if target_set is None:
            target_set = skill_sets[0]
        skill_els = target_set.findall("Skill")
    else:
        skill_els = skills_el.findall("Skill")

    if group_index < 1 or group_index > len(skill_els):
        return None

    gem_els = skill_els[group_index - 1].findall("Gem")
    if not gem_els:
        return None

    def _matches_gem(el: ET.Element) -> bool:
        if gem_id and el.get("gemId") == gem_id:
            return True
        if skill_id and el.get("skillId") == skill_id:
            return True
        spec = (el.get("nameSpec") or "").strip().lower()
        return bool(gem_name and spec == gem_name.strip().lower())

    target_el: ET.Element | None = None
    if 1 <= gem_index <= len(gem_els):
        indexed = gem_els[gem_index - 1]
        if _matches_gem(indexed) or not (gem_name or gem_id or skill_id):
            target_el = indexed
    if target_el is None:
        target_el = next(
            (el for el in gem_els if el.get("enabled") != "false" and _matches_gem(el)),
            None,
        )
    if target_el is None and 1 <= gem_index <= len(gem_els):
        target_el = gem_els[gem_index - 1]
    if target_el is None:
        return None

    target_el.set("enabled", "false")
    return ET.tostring(root, encoding="unicode")


def _compute_orphaned_nodes_map(
    tree_graph: PassiveTree,
    alloc_set: set[int],
    candidate_ids: list[int],
    *,
    class_name: str | None = None,
) -> dict[int, set[int]]:
    """Compute exact downstream nodes orphaned by removing each node in `candidate_ids`."""
    roots: set[int] = {
        nid
        for nid in alloc_set
        if (node := tree_graph.nodes.get(nid)) is not None
        and (node.is_class_start or node.is_ascendancy_start)
    }
    if class_name:
        cls_info = tree_graph.get_class(class_name)
        if cls_info and cls_info.start_node_id is not None and cls_info.start_node_id in alloc_set:
            roots.add(cls_info.start_node_id)

    induced: dict[int, set[int]] = {
        u: {v for v in tree_graph.adjacency.get(u, ()) if v in alloc_set and v != u}
        for u in alloc_set
    }

    comp_id_by_node: dict[int, int] = {}
    components: list[set[int]] = []
    for u in sorted(alloc_set):
        if u in comp_id_by_node:
            continue
        cid = len(components)
        comp: set[int] = set()
        queue: deque[int] = deque([u])
        comp_id_by_node[u] = cid
        while queue:
            cur = queue.popleft()
            comp.add(cur)
            for nbr in induced[cur]:
                if nbr not in comp_id_by_node:
                    comp_id_by_node[nbr] = cid
                    queue.append(nbr)
        components.append(comp)

    orphans_by_id: dict[int, set[int]] = {}
    for nid in candidate_ids:
        if nid not in comp_id_by_node or nid in roots:
            orphans_by_id[nid] = set()
            continue
        comp = components[comp_id_by_node[nid]]
        comp_roots = comp & roots
        # Disconnected radius-jewel / anointed clusters do not depend on a class/ascendancy root.
        if not comp_roots:
            orphans_by_id[nid] = set()
            continue
        visited: set[int] = set(comp_roots)
        queue = deque(comp_roots)
        while queue:
            cur = queue.popleft()
            for nbr in induced[cur]:
                if nbr != nid and nbr not in visited:
                    visited.add(nbr)
                    queue.append(nbr)
        orphans_by_id[nid] = (comp - {nid}) - visited

    return orphans_by_id


def _compute_orphaned_nodes_for_subset(
    tree_graph: PassiveTree,
    alloc_set: set[int],
    removed_ids: set[int],
    *,
    class_name: str | None = None,
) -> set[int]:
    """Compute exact remaining nodes orphaned when removing all nodes in `removed_ids`."""
    roots: set[int] = {
        nid
        for nid in alloc_set
        if (node := tree_graph.nodes.get(nid)) is not None
        and (node.is_class_start or node.is_ascendancy_start)
    }
    if class_name:
        cls_info = tree_graph.get_class(class_name)
        if cls_info and cls_info.start_node_id is not None and cls_info.start_node_id in alloc_set:
            roots.add(cls_info.start_node_id)

    effective_removed = (removed_ids & alloc_set) - roots
    if not effective_removed:
        return set()

    induced: dict[int, set[int]] = {
        u: {v for v in tree_graph.adjacency.get(u, ()) if v in alloc_set and v != u}
        for u in alloc_set
    }

    comp_id_by_node: dict[int, int] = {}
    components: list[set[int]] = []
    for u in sorted(alloc_set):
        if u in comp_id_by_node:
            continue
        cid = len(components)
        comp: set[int] = set()
        queue: deque[int] = deque([u])
        comp_id_by_node[u] = cid
        while queue:
            cur = queue.popleft()
            comp.add(cur)
            for nbr in induced[cur]:
                if nbr not in comp_id_by_node:
                    comp_id_by_node[nbr] = cid
                    queue.append(nbr)
        components.append(comp)

    orphans: set[int] = set()
    touched_cids = {comp_id_by_node[nid] for nid in effective_removed if nid in comp_id_by_node}
    for cid in touched_cids:
        comp = components[cid]
        comp_roots = comp & roots
        if not comp_roots:
            continue
        visited: set[int] = set(comp_roots)
        queue = deque(comp_roots)
        while queue:
            cur = queue.popleft()
            for nbr in induced[cur]:
                if nbr not in effective_removed and nbr not in visited:
                    visited.add(nbr)
                    queue.append(nbr)
        orphans |= (comp - effective_removed) - visited
    return orphans


def _ablate_gems(
    service: BuildService,
    slot: str,
    inspected: Mapping[str, Any],
    base_stats: BuildStats,
    max_candidates: int,
) -> tuple[list[AblationItem], int, list[str], list[str]]:
    skills_block = inspected.get("skills") or {}
    groups = [
        g
        for g in (skills_block.get("socketGroups") or ())
        if isinstance(g, Mapping) and g.get("enabled", True)
    ]
    main_idx_cfg = skills_block.get("mainSocketGroup")
    main_group = next((g for g in groups if g.get("isMainSkill")), None)
    if main_group is None and main_idx_cfg is not None:
        main_group = next((g for g in groups if g.get("index") == main_idx_cfg), None)
    if main_group is None and groups:
        main_group = groups[0]
    if main_group is None:
        return [], 0, [], []

    group_index = int(main_group.get("index") or 1)
    main_skill_name = str(
        main_group.get("mainActiveSkillName") or base_stats.main_skill or f"Group #{group_index}"
    )

    supports = [
        g
        for g in (main_group.get("gems") or ())
        if isinstance(g, Mapping) and g.get("isSupport") and g.get("enabled", True)
    ]
    notes_out: list[str] = []
    if len(supports) > max_candidates:
        notes_out.append(
            f"Gem candidates capped to {max_candidates}/{len(supports)} active supports."
        )
    selected = supports[:max_candidates]
    if not selected:
        return [], 0, [], notes_out

    total = len(selected)
    items: list[AblationItem] = []
    skipped: list[str] = []

    try:
        base_xml = service.export_build(slot, fmt="xml")
    except Exception as exc:
        for gem in selected:
            gname = str(gem.get("name") or gem.get("nameSpec") or "Unknown Support")
            skipped.append(f"gem:{group_index}:{gem.get('index', '?')}:{gname} ({exc})")
        return items, total, skipped, notes_out

    base_dps = base_stats.effective_dps
    base_ehp = base_stats.total_ehp

    with service._scratch_slot(slot, prefix="ablate_gem", restore_slot=slot) as tmp:
        for gem in selected:
            g_idx = int(gem.get("index") or 0)
            gname = str(gem.get("name") or gem.get("nameSpec") or f"Support #{g_idx}").strip()
            target_id = f"gem:{group_index}:{g_idx}:{gname}"
            toggled_xml = _disable_gem_in_xml(
                base_xml,
                group_index=group_index,
                gem_index=g_idx,
                gem_name=gname,
                gem_id=str(gem["gemId"]) if gem.get("gemId") else None,
                skill_id=str(gem["skillId"]) if gem.get("skillId") else None,
            )
            if toggled_xml is None:
                skipped.append(f"{target_id} (could not locate gem in exported XML)")
                continue

            try:
                try:
                    service.bridge.call(
                        "load_build_xml",
                        {"slot": tmp, "xml": toggled_xml, "skillGroup": group_index},
                    )
                except Exception:
                    service.bridge.call("load_build_xml", {"slot": tmp, "xml": toggled_xml})
                after = service.get_stats(slot=tmp)
            except Exception as exc:
                skipped.append(f"{target_id} ({exc})")
                continue

            dps_pct = _pct_delta(base_dps, after.effective_dps)
            ehp_pct = _pct_delta(base_ehp, after.total_ehp)
            sp_diff = float(after.spirit_unreserved - base_stats.spirit_unreserved)
            spirit_delta = round(sp_diff, 2) if abs(sp_diff) > 1e-9 else None

            item_notes: list[str] = []
            if abs(dps_pct) < 0.05 and abs(ehp_pct) < 0.05:
                item_notes.append(
                    "Zero measured DPS/EHP impact in PoB2 (dead or unmodeled support)."
                )
            if spirit_delta is not None:
                item_notes.append(
                    f"Unreserved Spirit changes by {spirit_delta:+.0f} when disabled."
                )

            items.append(
                AblationItem(
                    kind="gem",
                    target_id=target_id,
                    label=f"{gname} (support on {main_skill_name})",
                    dps_before=round(base_dps, 2),
                    dps_after=round(after.effective_dps, 2),
                    dps_delta_pct=dps_pct,
                    ehp_before=round(base_ehp, 2),
                    ehp_after=round(after.total_ehp, 2),
                    ehp_delta_pct=ehp_pct,
                    spirit_delta=spirit_delta,
                    notes=item_notes,
                )
            )

    zero_supports = [
        it.label.split(" (", 1)[0]
        for it in items
        if abs(it.dps_delta_pct) < 0.05 and abs(it.ehp_delta_pct) < 0.05
    ]
    if zero_supports:
        notes_out.append(
            f"Zero-impact support gem(s) detected on {main_skill_name}: {', '.join(zero_supports)}."
        )

    return items, total, skipped, notes_out


def _ablate_items(
    service: BuildService,
    slot: str,
    inspected: Mapping[str, Any],
    base_stats: BuildStats,
    max_candidates: int,
) -> tuple[list[AblationItem], int, list[str], list[str]]:
    raw_items = [it for it in (inspected.get("items") or ()) if isinstance(it, Mapping)]
    active_ws = base_stats.weapon_set or base_stats.item_tab_weapon_set or 1

    candidates: list[tuple[int, int, Mapping[str, Any]]] = []
    for idx, it in enumerate(raw_items):
        eq_slot = str(it.get("slot") or "").strip()
        if not eq_slot:
            continue
        if active_ws == 1 and eq_slot in ("Weapon 1 Swap", "Weapon 2 Swap"):
            continue
        if active_ws == 2 and eq_slot in ("Weapon 1", "Weapon 2"):
            continue
        if eq_slot.startswith(("Flask", "Charm")):
            if not it.get("active"):
                continue
            candidates.append((2, idx, it))
        elif eq_slot.startswith("Jewel"):
            candidates.append((1, idx, it))
        elif eq_slot in _CORE_GEAR_SLOT_ORDER:
            candidates.append((0, _CORE_GEAR_SLOT_ORDER[eq_slot], it))
        else:
            candidates.append((1, idx, it))

    candidates.sort(key=lambda row: (row[0], row[1]))
    notes_out: list[str] = []
    if len(candidates) > max_candidates:
        notes_out.append(
            f"Item candidates capped to {max_candidates}/{len(candidates)} occupied slots."
        )
    selected = [row[2] for row in candidates[:max_candidates]]
    if not selected:
        return [], 0, [], notes_out

    total = len(selected)
    items: list[AblationItem] = []
    skipped: list[str] = []
    base_dps = base_stats.effective_dps
    base_ehp = base_stats.total_ehp

    def _record_item_ablation(it: Mapping[str, Any], after: BuildStats) -> None:
        eq_slot = str(it["slot"])
        item_name = str(it.get("title") or it.get("name") or it.get("baseName") or eq_slot)
        target_id = f"item:{eq_slot}"
        dps_pct = _pct_delta(base_dps, after.effective_dps)
        ehp_pct = _pct_delta(base_ehp, after.total_ehp)
        total_sp_delta = float(after.spirit_total - base_stats.spirit_total)
        unres_sp_delta = float(after.spirit_unreserved - base_stats.spirit_unreserved)
        spirit_delta = round(
            total_sp_delta if abs(total_sp_delta) > 1e-9 else unres_sp_delta, 2
        )

        item_notes: list[str] = []
        if abs(total_sp_delta) > 1e-9:
            item_notes.append(f"Supplies {int(round(-total_sp_delta)):+d} total Spirit.")
        if base_stats.spirit_unreserved >= 0 and after.spirit_unreserved < 0:
            item_notes.append("Removing this item causes Spirit overflow.")
        if base_stats.attributes_met and not after.attributes_met:
            item_notes.append("Removing this item breaks attribute requirements.")
        if abs(dps_pct) < 0.05 and abs(ehp_pct) < 0.05 and abs(spirit_delta) < 0.05:
            item_notes.append("Zero measured DPS/EHP/Spirit impact in PoB2.")

        items.append(
            AblationItem(
                kind="item",
                target_id=target_id,
                label=f"{eq_slot}: {item_name}",
                dps_before=round(base_dps, 2),
                dps_after=round(after.effective_dps, 2),
                dps_delta_pct=dps_pct,
                ehp_before=round(base_ehp, 2),
                ehp_after=round(after.total_ehp, 2),
                ehp_delta_pct=ehp_pct,
                spirit_delta=spirit_delta,
                notes=item_notes,
            )
        )

    batch_scenarios = [
        {"id": f"item:{it['slot']}", "unequipSlots": [str(it["slot"])]} for it in selected
    ]
    batch_res = _try_ablate_slots_batch(service, slot, batch_scenarios)

    fallback_selected: list[Mapping[str, Any]] = []
    if batch_res is not None:
        for it in selected:
            target_id = f"item:{it['slot']}"
            row = batch_res.get(target_id)
            if row is None or row[1]:
                fallback_selected.append(it)
            elif row[0] is not None:
                _record_item_ablation(it, row[0])
            else:
                skipped.append(f"{target_id} ({row[2] or 'batch ablation failed'})")
    else:
        fallback_selected = list(selected)

    if fallback_selected:
        with service._scratch_slot(slot, prefix="ablate_item", restore_slot=slot) as tmp:
            for it in fallback_selected:
                eq_slot = str(it["slot"])
                target_id = f"item:{eq_slot}"
                try:
                    after = service.unequip_item(eq_slot, slot=tmp)
                except Exception as exc:
                    skipped.append(f"{target_id} ({exc})")
                    continue
                finally:
                    try:
                        _restore_scratch(service, slot, tmp)
                    except Exception:
                        pass
                _record_item_ablation(it, after)

    return items, total, skipped, notes_out


def _ablate_nodes(
    service: BuildService,
    slot: str,
    inspected: Mapping[str, Any],
    base_stats: BuildStats,
    max_candidates: int,
) -> tuple[list[AblationItem], int, list[str], list[str]]:
    tree_block = inspected.get("tree") or {}
    alloc_set = {
        int(nid) for nid in (tree_block.get("allocatedNodeIds") or ()) if int(nid) < 65536
    }

    tree_graph: PassiveTree | None = None
    notes_out: list[str] = []
    try:
        tree_graph = load_passive_tree()
    except (FileNotFoundError, OSError, ValueError):
        notes_out.append(
            "Local PoB2 TreeData unavailable; using PoB2 bridge dependent-node counts for orphans."
        )

    raw_candidates: dict[int, tuple[int, str, str]] = {}

    def _register(entry: Mapping[str, Any], prio: int, default_type: str) -> None:
        raw_id = entry.get("id")
        if raw_id is None:
            return
        nid = int(raw_id)
        if alloc_set and nid not in alloc_set:
            return
        ntype = str(entry.get("type") or default_type)
        if ntype in ("ClassStart", "AscendClassStart"):
            return
        tinfo = tree_graph.nodes.get(nid) if tree_graph is not None else None
        if tinfo is not None and (tinfo.is_class_start or tinfo.is_ascendancy_start):
            return
        fallback_name = tinfo.name if tinfo is not None else f"Node {nid}"
        name = str(entry.get("name") or fallback_name).strip()
        if nid not in raw_candidates or prio < raw_candidates[nid][0]:
            raw_candidates[nid] = (prio, name or f"Node {nid}", ntype)

    for entry in tree_block.get("keystones") or ():
        if isinstance(entry, Mapping):
            _register(entry, 0, "Keystone")

    for entry in tree_block.get("ascendancyNodes") or ():
        if not isinstance(entry, Mapping):
            continue
        ntype = str(entry.get("type") or "Normal")
        nid_raw = entry.get("id")
        tinfo = (
            tree_graph.nodes.get(int(nid_raw))
            if (tree_graph is not None and nid_raw is not None)
            else None
        )
        is_asc_notable = ntype == "Notable" or (tinfo is not None and tinfo.is_notable)
        if is_asc_notable:
            _register(entry, 1, "Ascendancy Notable")

    for entry in tree_block.get("notables") or ():
        if isinstance(entry, Mapping):
            _register(entry, 2, "Notable")

    if not raw_candidates:
        return [], 0, [], notes_out

    graph_has_edges = (
        tree_graph is not None
        and len(alloc_set) >= 2
        and any(bool(tree_graph.adjacency.get(nid, frozenset()) & alloc_set) for nid in alloc_set)
    )
    use_tree_graph = tree_graph is not None and (graph_has_edges or len(alloc_set) <= 1)

    orphans_by_id: dict[int, set[int]] = {}
    if use_tree_graph and tree_graph is not None:
        orphans_by_id = _compute_orphaned_nodes_map(
            tree_graph,
            alloc_set,
            list(raw_candidates.keys()),
            class_name=base_stats.class_name,
        )

    ordered_ids = sorted(
        raw_candidates.keys(),
        key=lambda nid: (
            raw_candidates[nid][0],
            0 if (raw_candidates[nid][0] == 2 and len(orphans_by_id.get(nid, ())) > 0) else 1,
            nid,
        ),
    )
    if len(ordered_ids) > max_candidates:
        notes_out.append(
            f"Node candidates capped to {max_candidates}/{len(ordered_ids)} allocated "
            "keystones/notables."
        )
    selected_ids = ordered_ids[:max_candidates]
    total = len(selected_ids)
    items: list[AblationItem] = []
    skipped: list[str] = []

    for nid in selected_ids:
        prio, name, ntype = raw_candidates[nid]
        target_id = f"node:{nid}"
        try:
            if use_tree_graph:
                orphaned_set = orphans_by_id.get(nid, set())
                remove_ids = [nid, *sorted(orphaned_set)]
                diff = service.diff_passive_nodes(
                    remove_node_ids=remove_ids,
                    slot=slot,
                    include_dependents=False,
                )
                orphaned_count = len(orphaned_set)
            else:
                diff = service.diff_passive_nodes(
                    remove_node_ids=[nid],
                    slot=slot,
                    include_dependents=True,
                )
                removed_nodes = diff.get("removedNodes") or ()
                orphaned_count = max(0, len(removed_nodes) - 1)
        except Exception as exc:
            skipped.append(f"{target_id}:{name} ({exc})")
            continue

        before_map = diff.get("before") or {}
        after_map = diff.get("after") or {}
        dps_before = _extract_stat_float(
            before_map, "EffectiveDPS", "FullDPS", "CombinedDPS", "TotalDPS"
        )
        if dps_before <= 0.0 and base_stats.effective_dps > 0.0:
            dps_before = base_stats.effective_dps
        dps_after = _extract_stat_float(
            after_map, "EffectiveDPS", "FullDPS", "CombinedDPS", "TotalDPS"
        )
        ehp_before = _extract_stat_float(before_map, "TotalEHP") or base_stats.total_ehp
        ehp_after = _extract_stat_float(after_map, "TotalEHP")

        dps_pct = _pct_delta(dps_before, dps_after)
        ehp_pct = _pct_delta(ehp_before, ehp_after)

        sp_before = _extract_stat_float(before_map, "Spirit", "SpiritUnreserved")
        sp_after = _extract_stat_float(after_map, "Spirit", "SpiritUnreserved")
        sp_diff = sp_after - sp_before
        spirit_delta = round(sp_diff, 2) if abs(sp_diff) > 1e-9 else None

        is_path = orphaned_count > 0
        role_label = "Ascendancy Notable" if prio == 1 else ntype
        item_notes: list[str] = []
        if is_path:
            item_notes.append(
                f"Path contribution: removing {name} orphans {orphaned_count} connected node(s)."
            )
        if abs(dps_pct) < 0.05 and abs(ehp_pct) < 0.05:
            item_notes.append("Zero measured DPS/EHP impact in PoB2.")

        items.append(
            AblationItem(
                kind="node",
                target_id=target_id,
                label=f"{name} ({role_label})",
                dps_before=round(dps_before, 2),
                dps_after=round(dps_after, 2),
                dps_delta_pct=dps_pct,
                ehp_before=round(ehp_before, 2),
                ehp_after=round(ehp_after, 2),
                ehp_delta_pct=ehp_pct,
                spirit_delta=spirit_delta,
                orphaned_nodes=orphaned_count,
                path_contribution=is_path,
                notes=item_notes,
            )
        )

    return items, total, skipped, notes_out


def _is_ablatable_config_entry(key: str, val: Any) -> bool:
    if key in _PERMANENT_CONFIG_KEYS or key in _NEUTRAL_CONFIG_KEYS:
        return False
    if key.startswith(_NEUTRAL_CONFIG_BOILERPLATE_PREFIXES):
        return False
    if val is None or val is False or val == "" or val == "None":
        return False
    if isinstance(val, bool):
        return val is True
    if isinstance(val, (int, float)):
        if key == "multiplierCurrentManaPercentage" and float(val) == 100.0:
            return False
        if key in ("multiplierNearbyEnemies", "multiplierNearbyRareOrUniqueEnemies") and val == 1:
            return False
        return float(val) != 0.0
    return False


def _ablate_configs(
    service: BuildService,
    slot: str,
    inspected: Mapping[str, Any],
    base_stats: BuildStats,
    max_candidates: int,
) -> tuple[list[AblationItem], int, list[str], list[str]]:
    cfg_block = inspected.get("config") or {}
    cfg_input = cfg_block.get("input") or {}
    custom_mods = str(cfg_block.get("customMods") or "").strip()

    # Tuple of (priority, sub_order, key, value, is_custom_mods)
    candidates: list[tuple[int, int, str, Any, bool]] = []
    if custom_mods:
        candidates.append((0, 0, "customMods", custom_mods, True))

    if isinstance(cfg_input, Mapping):
        for key, val in cfg_input.items():
            key_s = str(key)
            if not _is_ablatable_config_entry(key_s, val):
                continue
            hi_rank = _HIGH_IMPACT_CONFIG_ORDER.get(key_s)
            if hi_rank is not None:
                candidates.append((1, hi_rank, key_s, val, False))
            else:
                candidates.append((2, 0, key_s, val, False))

    candidates.sort(key=lambda row: (row[0], row[1], row[2]))
    notes_out: list[str] = []
    if len(candidates) > max_candidates:
        notes_out.append(
            f"Config candidates capped to {max_candidates}/{len(candidates)} active toggles."
        )
    selected = candidates[:max_candidates]
    if not selected:
        return [], 0, [], notes_out

    total = len(selected)
    items: list[AblationItem] = []
    skipped: list[str] = []
    base_dps = base_stats.effective_dps
    base_ehp = base_stats.total_ehp

    def _record_cfg_ablation(key: str, val: Any, is_custom: bool, after: BuildStats) -> None:
        target_id = f"config:{key}"
        dps_pct = _pct_delta(base_dps, after.effective_dps)
        ehp_pct = _pct_delta(base_ehp, after.total_ehp)
        sp_diff = float(after.spirit_unreserved - base_stats.spirit_unreserved)
        spirit_delta = round(sp_diff, 2) if abs(sp_diff) > 1e-9 else None

        if is_custom:
            preview = val.replace("\n", "; ")
            if len(preview) > 64:
                preview = preview[:61] + "..."
            label = f"customMods ({preview})"
        else:
            label = f"{key} = {val}"

        item_notes = [f"Original config value: {val!r}."]
        if dps_pct <= -10.0 or ehp_pct <= -10.0:
            item_notes.append(
                "High config leverage — verify sustainable uptime in real fights."
            )

        items.append(
            AblationItem(
                kind="config",
                target_id=target_id,
                label=label,
                dps_before=round(base_dps, 2),
                dps_after=round(after.effective_dps, 2),
                dps_delta_pct=dps_pct,
                ehp_before=round(base_ehp, 2),
                ehp_after=round(after.total_ehp, 2),
                ehp_delta_pct=ehp_pct,
                spirit_delta=spirit_delta,
                notes=item_notes,
            )
        )

    batch_scenarios: list[dict[str, Any]] = []
    for _prio, _sub, key, val, is_custom in selected:
        if is_custom:
            dc: dict[str, Any] = {"key": "customMods", "isCustomMods": True}
        elif isinstance(val, bool):
            dc = {"key": key, "value": False, "resetKey": False}
        else:
            dc = {"key": key, "value": 0, "resetKey": True}
        batch_scenarios.append({"id": f"config:{key}", "disableConfigs": [dc]})

    batch_res = _try_ablate_slots_batch(service, slot, batch_scenarios)
    fallback_selected: list[tuple[int, int, str, Any, bool]] = []
    if batch_res is not None:
        for row_spec in selected:
            _prio, _sub, key, val, is_custom = row_spec
            target_id = f"config:{key}"
            row = batch_res.get(target_id)
            if row is None or row[1]:
                fallback_selected.append(row_spec)
            elif row[0] is not None:
                _record_cfg_ablation(key, val, is_custom, row[0])
            else:
                skipped.append(f"{target_id} ({row[2] or 'batch ablation failed'})")
    else:
        fallback_selected = list(selected)

    if fallback_selected:
        with service._scratch_slot(slot, prefix="ablate_cfg", restore_slot=slot) as tmp:
            for _prio, _sub, key, val, is_custom in fallback_selected:
                target_id = f"config:{key}"
                try:
                    if is_custom:
                        after = service.set_config(custom_mods="", slot=tmp)
                    elif isinstance(val, bool):
                        after = service.set_config(values={key: False}, slot=tmp)
                    else:
                        after = service.set_config(values={key: 0}, reset_keys=[key], slot=tmp)
                except Exception as exc:
                    skipped.append(f"{target_id} ({exc})")
                    continue
                finally:
                    try:
                        _restore_scratch(service, slot, tmp)
                    except Exception:
                        pass
                _record_cfg_ablation(key, val, is_custom, after)

    return items, total, skipped, notes_out


def _extract_ablatable_affixes_detailed(
    raw_text: str,
) -> list[tuple[int, str, str, str, int, bool]]:
    """Parse PoB2 item raw text into `(idx, group, clean, without_text, line_idx, is_implicit)`."""
    lines = raw_text.splitlines()
    if not lines:
        return []

    implicits_idx: int | None = None
    implicit_count = 0
    for idx, ln in enumerate(lines):
        stripped = ln.strip()
        if stripped.startswith("Implicits:"):
            implicits_idx = idx
            m = re.search(r"\d+", stripped)
            if m:
                implicit_count = int(m.group(0))
            break

    affixes: list[tuple[int, str, str, str, int, bool]] = []
    if implicits_idx is not None:
        imp_start = implicits_idx + 1
        imp_end = min(len(lines), imp_start + implicit_count)
        for line_idx in range(imp_start, imp_end):
            raw_line = lines[line_idx].strip()
            if not raw_line:
                continue
            low = raw_line.lower()
            if "{rune}" in low:
                group = "rune"
            elif "{enchant}" in low:
                group = "enchant"
            else:
                group = "implicit"
            clean = _AFFIX_TAG_PREFIX_RE.sub("", raw_line).strip() or raw_line
            new_lines = list(lines)
            new_lines[implicits_idx] = f"Implicits: {max(0, implicit_count - 1)}"
            del new_lines[line_idx]
            affixes.append((len(affixes) + 1, group, clean, "\n".join(new_lines), line_idx, True))
        exp_start = imp_end
    else:
        exp_start = min(3, len(lines))

    for line_idx in range(exp_start, len(lines)):
        raw_line = lines[line_idx].strip()
        if not raw_line:
            continue
        low = raw_line.lower()
        if low in _ITEM_FOOTER_FLAGS or low.startswith(("limited to:", "note:", "radius:")):
            continue
        if "{fractured}" in low:
            group = "fractured"
        elif "{crafted}" in low:
            group = "crafted"
        elif "{desecrated}" in low:
            group = "desecrated"
        else:
            group = "explicit"
        clean = _AFFIX_TAG_PREFIX_RE.sub("", raw_line).strip() or raw_line
        new_lines = list(lines)
        del new_lines[line_idx]
        affixes.append((len(affixes) + 1, group, clean, "\n".join(new_lines), line_idx, False))

    return affixes


def _remove_affix_lines(
    raw_text: str,
    removals: list[tuple[int, bool]],
) -> str:
    """Remove multiple `(line_idx, is_implicit)` affix lines simultaneously from PoB2 item text."""
    lines = raw_text.splitlines()
    implicits_idx: int | None = None
    implicit_count = 0
    for idx, ln in enumerate(lines):
        stripped = ln.strip()
        if stripped.startswith("Implicits:"):
            implicits_idx = idx
            m = re.search(r"\d+", stripped)
            if m:
                implicit_count = int(m.group(0))
            break

    imp_removed = sum(1 for _li, is_imp in removals if is_imp)
    if implicits_idx is not None and imp_removed > 0:
        lines[implicits_idx] = f"Implicits: {max(0, implicit_count - imp_removed)}"

    for line_idx in sorted({li for li, _ in removals}, reverse=True):
        if 0 <= line_idx < len(lines):
            del lines[line_idx]

    return "\n".join(lines)


def _extract_ablatable_affixes(raw_text: str) -> list[tuple[int, str, str, str]]:
    """Parse PoB2 item raw text into `(affix_idx, mod_group, clean_line, text_without_affix)`."""
    detailed = _extract_ablatable_affixes_detailed(raw_text)
    return [(idx, group, clean, text_without) for idx, group, clean, text_without, _, _ in detailed]


def _ablate_affixes(
    service: BuildService,
    slot: str,
    inspected: Mapping[str, Any],
    base_stats: BuildStats,
    max_candidates: int,
    *,
    equip_slot: str,
) -> tuple[list[AblationItem], int, list[str], list[str], str, str]:
    raw_items = [it for it in (inspected.get("items") or ()) if isinstance(it, Mapping)]
    target_low = equip_slot.strip().lower()
    matched_item = next(
        (it for it in raw_items if str(it.get("slot") or "").strip().lower() == target_low),
        None,
    )
    if matched_item is None:
        raise ValueError(f"Slot {slot!r} has no equipped item in {equip_slot!r}.")

    canonical_slot = str(matched_item["slot"])
    item_name = str(
        matched_item.get("title")
        or matched_item.get("name")
        or matched_item.get("baseName")
        or canonical_slot
    )
    raw_text = str(matched_item.get("raw") or "")
    if not raw_text.strip():
        raise ValueError(f"Equipped item in {canonical_slot!r} has no raw PoB2 item text.")

    all_affixes = _extract_ablatable_affixes(raw_text)
    notes_out: list[str] = []
    if len(all_affixes) > max_candidates:
        notes_out.append(
            f"Affix candidates capped to {max_candidates}/{len(all_affixes)} mods on "
            f"{canonical_slot} ({item_name})."
        )
    selected = all_affixes[:max_candidates]
    if not selected:
        return [], 0, [], notes_out, canonical_slot, item_name

    total = len(selected)
    base_dps = base_stats.effective_dps
    base_ehp = base_stats.total_ehp
    items: list[AblationItem] = []
    skipped: list[str] = []

    batch_payload = [
        {
            "id": f"affix:{canonical_slot}:{idx}",
            "label": clean_line,
            "targetSlot": canonical_slot,
            "itemText": variant_text,
        }
        for idx, _group, clean_line, variant_text in selected
    ]

    diffs_by_idx: dict[int, Any] = {}
    used_batch = False
    try:
        diffs = service.diff_items_batch(batch_payload, target_slot=canonical_slot, slot=slot)
        if len(diffs) == len(selected):
            for (idx, _group, _clean, _var), diff_obj in zip(selected, diffs, strict=True):
                diffs_by_idx[idx] = diff_obj
            used_batch = True
    except Exception:
        used_batch = False

    if used_batch:
        for idx, group, clean_line, _variant_text in selected:
            diff_obj = diffs_by_idx.get(idx)
            target_id = f"affix:{canonical_slot}:{idx}"
            if diff_obj is None:
                skipped.append(f"{target_id}:{clean_line} (batch diff missing)")
                continue
            dps_after = float(diff_obj.full_dps_after)
            ehp_after = float(diff_obj.total_ehp_after)
            dps_pct = _pct_delta(base_dps, dps_after)
            ehp_pct = _pct_delta(base_ehp, ehp_after)
            sp_delta_raw = float(diff_obj.spirit_unreserved_delta)
            spirit_delta = round(sp_delta_raw, 2) if abs(sp_delta_raw) > 1e-9 else None

            item_notes = [f"{group} mod on {canonical_slot} ({item_name})."]
            if abs(float(diff_obj.life_delta)) >= 1.0:
                item_notes.append(f"Life Δ={diff_obj.life_delta:+.0f}.")
            if abs(float(diff_obj.es_delta)) >= 1.0:
                item_notes.append(f"ES Δ={diff_obj.es_delta:+.0f}.")
            res_bits = [
                f"{rk} {rv:+.0f}%"
                for rk, rv in (diff_obj.resist_deltas or {}).items()
                if abs(float(rv)) >= 1.0
            ]
            if res_bits:
                item_notes.append("Resists Δ: " + ", ".join(res_bits) + ".")
            if diff_obj.uncaps_resists:
                item_notes.append("Removing this affix uncaps resistances.")
            if diff_obj.breaks_spirit:
                item_notes.append("Removing this affix causes Spirit overflow.")
            if (
                abs(dps_pct) < 0.05
                and abs(ehp_pct) < 0.05
                and spirit_delta is None
                and not res_bits
            ):
                item_notes.append("Zero measured DPS/EHP impact in PoB2.")

            items.append(
                AblationItem(
                    kind="affix",
                    target_id=target_id,
                    label=f"[{group}] {clean_line}",
                    dps_before=round(base_dps, 2),
                    dps_after=round(dps_after, 2),
                    dps_delta_pct=dps_pct,
                    ehp_before=round(base_ehp, 2),
                    ehp_after=round(ehp_after, 2),
                    ehp_delta_pct=ehp_pct,
                    spirit_delta=spirit_delta,
                    notes=item_notes,
                )
            )
    else:
        with service._scratch_slot(slot, prefix="ablate_affix", restore_slot=slot) as tmp:
            for idx, group, clean_line, variant_text in selected:
                target_id = f"affix:{canonical_slot}:{idx}"
                try:
                    after = service.equip_item(variant_text, target_slot=canonical_slot, slot=tmp)
                except Exception as exc:
                    skipped.append(f"{target_id}:{clean_line} ({exc})")
                    continue
                finally:
                    try:
                        _restore_scratch(service, slot, tmp)
                    except (Pob2BridgeError, OSError):
                        pass

                dps_pct = _pct_delta(base_dps, after.effective_dps)
                ehp_pct = _pct_delta(base_ehp, after.total_ehp)
                sp_diff = float(after.spirit_unreserved - base_stats.spirit_unreserved)
                spirit_delta = round(sp_diff, 2) if abs(sp_diff) > 1e-9 else None
                item_notes = [f"{group} mod on {canonical_slot} ({item_name})."]
                if abs(dps_pct) < 0.05 and abs(ehp_pct) < 0.05 and spirit_delta is None:
                    item_notes.append("Zero measured DPS/EHP impact in PoB2.")
                items.append(
                    AblationItem(
                        kind="affix",
                        target_id=target_id,
                        label=f"[{group}] {clean_line}",
                        dps_before=round(base_dps, 2),
                        dps_after=round(after.effective_dps, 2),
                        dps_delta_pct=dps_pct,
                        ehp_before=round(base_ehp, 2),
                        ehp_after=round(after.total_ehp, 2),
                        ehp_delta_pct=ehp_pct,
                        spirit_delta=spirit_delta,
                        notes=item_notes,
                    )
                )

    return items, total, skipped, notes_out, canonical_slot, item_name


def _make_pairwise_item(
    first: AblationItem,
    second: AblationItem,
    *,
    base_dps: float,
    after_dps: float,
    base_ehp: float,
    after_ehp: float,
) -> PairwiseAblationItem:
    comb_dps_pct = _pct_delta(base_dps, after_dps)
    add_dps_pct = round(first.dps_delta_pct + second.dps_delta_pct, 2)
    syn_dps_pct = round(comb_dps_pct - add_dps_pct, 2)

    comb_ehp_pct = _pct_delta(base_ehp, after_ehp)
    add_ehp_pct = round(first.ehp_delta_pct + second.ehp_delta_pct, 2)
    syn_ehp_pct = round(comb_ehp_pct - add_ehp_pct, 2)

    notes: list[str] = []
    if syn_dps_pct <= -1.0:
        notes.append(
            f"Compounding DPS cliff ({syn_dps_pct:+.2f}% extra loss vs "
            f"additive {add_dps_pct:+.2f}%)."
        )
    elif syn_dps_pct >= 1.0:
        notes.append(
            f"Multiplicative/sub-additive DPS overlap ({syn_dps_pct:+.2f}% vs "
            f"additive {add_dps_pct:+.2f}%)."
        )
    if syn_ehp_pct <= -1.0:
        notes.append(
            f"Compounding EHP cliff ({syn_ehp_pct:+.2f}% extra loss vs "
            f"additive {add_ehp_pct:+.2f}%)."
        )
    elif syn_ehp_pct >= 1.0:
        notes.append(
            f"Sub-additive EHP overlap ({syn_ehp_pct:+.2f}% vs additive {add_ehp_pct:+.2f}%)."
        )

    return PairwiseAblationItem(
        first_kind=first.kind,
        first_target_id=first.target_id,
        first_label=first.label,
        second_kind=second.kind,
        second_target_id=second.target_id,
        second_label=second.label,
        first_dps_delta_pct=first.dps_delta_pct,
        second_dps_delta_pct=second.dps_delta_pct,
        combined_dps_delta_pct=comb_dps_pct,
        additive_expected_pct=add_dps_pct,
        synergy_dps_pct=syn_dps_pct,
        first_ehp_delta_pct=first.ehp_delta_pct,
        second_ehp_delta_pct=second.ehp_delta_pct,
        combined_ehp_delta_pct=comb_ehp_pct,
        additive_expected_ehp_pct=add_ehp_pct,
        synergy_ehp_pct=syn_ehp_pct,
        notes=notes,
    )


def _evaluate_pairwise_ablations(
    service: BuildService,
    slot: str,
    inspected: Mapping[str, Any],
    base_stats: BuildStats,
    top_entries: list[AblationItem],
    *,
    equip_slot: str | None = None,
) -> tuple[list[PairwiseAblationItem], list[str]]:
    """Evaluate simultaneous CoW removal of every unordered pair `(i, j)` in `top_entries`."""
    if len(top_entries) < 2:
        return [], []

    pair_indices = [
        (i, j) for i in range(len(top_entries)) for j in range(i + 1, len(top_entries))
    ]
    base_dps = base_stats.effective_dps
    base_ehp = base_stats.total_ehp
    out: list[PairwiseAblationItem] = []
    notes_out: list[str] = []

    # Fast batch path when all entries are affixes on the same equipped slot
    if all(e.kind == "affix" for e in top_entries) and equip_slot:
        raw_items = [it for it in (inspected.get("items") or ()) if isinstance(it, Mapping)]
        matched = next(
            (
                it
                for it in raw_items
                if str(it.get("slot") or "").strip().lower() == equip_slot.strip().lower()
            ),
            None,
        )
        raw_text = str(matched.get("raw") or "") if matched is not None else ""
        canonical_slot = str(matched["slot"]) if matched is not None else equip_slot
        detailed = _extract_ablatable_affixes_detailed(raw_text)
        line_meta_by_id = {
            f"affix:{canonical_slot}:{idx}": (line_idx, is_imp)
            for idx, _grp, _clean, _var, line_idx, is_imp in detailed
        }

        batch_items: list[dict[str, Any]] = []
        valid_pairs: list[tuple[AblationItem, AblationItem, str]] = []
        for i, j in pair_indices:
            e1, e2 = top_entries[i], top_entries[j]
            m1 = line_meta_by_id.get(e1.target_id)
            m2 = line_meta_by_id.get(e2.target_id)
            if m1 is None or m2 is None:
                continue
            combined_text = _remove_affix_lines(raw_text, [m1, m2])
            valid_pairs.append((e1, e2, combined_text))
            batch_items.append(
                {
                    "id": f"pair:{e1.target_id}+{e2.target_id}",
                    "label": f"{e1.label} + {e2.label}",
                    "targetSlot": canonical_slot,
                    "itemText": combined_text,
                }
            )

        if valid_pairs:
            used_batch = False
            try:
                diffs = service.diff_items_batch(
                    batch_items, target_slot=canonical_slot, slot=slot
                )
                if len(diffs) == len(valid_pairs):
                    for (e1, e2, _txt), diff_obj in zip(valid_pairs, diffs, strict=True):
                        out.append(
                            _make_pairwise_item(
                                e1,
                                e2,
                                base_dps=base_dps,
                                after_dps=float(diff_obj.full_dps_after),
                                base_ehp=base_ehp,
                                after_ehp=float(diff_obj.total_ehp_after),
                            )
                        )
                    used_batch = True
            except Exception:
                used_batch = False

            if not used_batch:
                with service._scratch_slot(slot, prefix="ablate_pair", restore_slot=slot) as tmp:
                    for idx_p, (e1, e2, combined_text) in enumerate(valid_pairs):
                        if idx_p > 0:
                            service.clone_slot(slot, tmp, activate=False)
                        try:
                            service.bridge.call(
                                "equip_item",
                                {
                                    "slot": tmp,
                                    "targetSlot": canonical_slot,
                                    "itemText": combined_text,
                                },
                            )
                            after = service.get_stats(slot=tmp)
                        except Exception as exc:
                            notes_out.append(
                                f"Skipped pair ({e1.target_id}, {e2.target_id}): {exc}"
                            )
                            continue
                        out.append(
                            _make_pairwise_item(
                                e1,
                                e2,
                                base_dps=base_dps,
                                after_dps=after.effective_dps,
                                base_ehp=base_ehp,
                                after_ehp=after.total_ehp,
                            )
                        )
        out.sort(
            key=lambda p: (
                -(abs(p.synergy_dps_pct) + 0.5 * abs(p.synergy_ehp_pct)),
                p.combined_dps_delta_pct,
                p.first_target_id,
                p.second_target_id,
            )
        )
        return out, notes_out

    # Prepare optional metadata needed by node / gem / config removals
    needs_nodes = any(e.kind == "node" for e in top_entries)
    needs_gems = any(e.kind == "gem" for e in top_entries)
    tree_graph: PassiveTree | None = None
    alloc_set: set[int] = set()
    use_tree_graph = False
    if needs_nodes:
        tree_block = inspected.get("tree") or {}
        alloc_set = {
            int(nid) for nid in (tree_block.get("allocatedNodeIds") or ()) if int(nid) < 65536
        }
        try:
            tree_graph = load_passive_tree()
            graph_has_edges = len(alloc_set) >= 2 and any(
                bool(tree_graph.adjacency.get(nid, frozenset()) & alloc_set) for nid in alloc_set
            )
            use_tree_graph = graph_has_edges or len(alloc_set) <= 1
        except (FileNotFoundError, OSError, ValueError):
            tree_graph = None
            use_tree_graph = False

    base_xml: str | None = None
    gem_lookup: dict[str, tuple[int, int, str, str | None, str | None]] = {}
    if needs_gems:
        try:
            base_xml = service.export_build(slot, fmt="xml")
        except Exception as exc:
            notes_out.append(f"Could not export XML for pairwise gem ablation: {exc}")
            base_xml = None
        skills_block = inspected.get("skills") or {}
        for grp in skills_block.get("socketGroups") or ():
            if not isinstance(grp, Mapping):
                continue
            g_grp_idx = int(grp.get("index") or 1)
            for gem in grp.get("gems") or ():
                if not isinstance(gem, Mapping):
                    continue
                g_idx = int(gem.get("index") or 0)
                gname = str(gem.get("name") or gem.get("nameSpec") or f"Support #{g_idx}").strip()
                tid = f"gem:{g_grp_idx}:{g_idx}:{gname}"
                gem_lookup[tid] = (
                    g_grp_idx,
                    g_idx,
                    gname,
                    str(gem["gemId"]) if gem.get("gemId") else None,
                    str(gem["skillId"]) if gem.get("skillId") else None,
                )

    cfg_input = dict((inspected.get("config") or {}).get("input") or {})

    # Fast read-only path when all entries are passive nodes
    if all(e.kind == "node" for e in top_entries):
        for i, j in pair_indices:
            e1, e2 = top_entries[i], top_entries[j]
            try:
                nid1 = int(e1.target_id.removeprefix("node:"))
                nid2 = int(e2.target_id.removeprefix("node:"))
                if use_tree_graph and tree_graph is not None:
                    orphans = _compute_orphaned_nodes_for_subset(
                        tree_graph,
                        alloc_set,
                        {nid1, nid2},
                        class_name=base_stats.class_name,
                    )
                    remove_ids = sorted({nid1, nid2} | orphans)
                    diff = service.diff_passive_nodes(
                        remove_node_ids=remove_ids,
                        slot=slot,
                        include_dependents=False,
                    )
                else:
                    diff = service.diff_passive_nodes(
                        remove_node_ids=[nid1, nid2],
                        slot=slot,
                        include_dependents=True,
                    )
            except Exception as exc:
                notes_out.append(f"Skipped pair ({e1.target_id}, {e2.target_id}): {exc}")
                continue
            after_map = diff.get("after") or {}
            after_dps = _extract_stat_float(
                after_map, "EffectiveDPS", "FullDPS", "CombinedDPS", "TotalDPS"
            )
            after_ehp = _extract_stat_float(after_map, "TotalEHP")
            out.append(
                _make_pairwise_item(
                    e1,
                    e2,
                    base_dps=base_dps,
                    after_dps=after_dps,
                    base_ehp=base_ehp,
                    after_ehp=after_ehp,
                )
            )
        out.sort(
            key=lambda p: (
                -(abs(p.synergy_dps_pct) + 0.5 * abs(p.synergy_ehp_pct)),
                p.combined_dps_delta_pct,
                p.first_target_id,
                p.second_target_id,
            )
        )
        return out, notes_out

    # Fast batched in-Lua CoW path when pairs contain no gem removals (items / configs / nodes)
    fallback_pair_indices: list[tuple[int, int]] = list(pair_indices)
    if not needs_gems:
        pair_scenarios: list[dict[str, Any]] = []
        for i, j in pair_indices:
            e1, e2 = top_entries[i], top_entries[j]
            unequip_slots: list[str] = []
            disable_configs: list[dict[str, Any]] = []
            rem_nodes: set[int] = set()
            for entry in (e1, e2):
                if entry.kind == "item":
                    unequip_slots.append(entry.target_id.removeprefix("item:"))
                elif entry.kind == "config":
                    cfg_key = entry.target_id.removeprefix("config:")
                    if cfg_key == "customMods":
                        disable_configs.append({"key": "customMods", "isCustomMods": True})
                    elif isinstance(cfg_input.get(cfg_key), bool):
                        disable_configs.append(
                            {"key": cfg_key, "value": False, "resetKey": False}
                        )
                    else:
                        disable_configs.append({"key": cfg_key, "value": 0, "resetKey": True})
                elif entry.kind == "node":
                    rem_nodes.add(int(entry.target_id.removeprefix("node:")))
            if rem_nodes and use_tree_graph and tree_graph is not None:
                rem_nodes |= _compute_orphaned_nodes_for_subset(
                    tree_graph,
                    alloc_set,
                    rem_nodes,
                    class_name=base_stats.class_name,
                )
            sc_obj: dict[str, Any] = {"id": f"pair:{i}:{j}"}
            if unequip_slots:
                sc_obj["unequipSlots"] = unequip_slots
            if disable_configs:
                sc_obj["disableConfigs"] = disable_configs
            if rem_nodes:
                sc_obj["removeNodeIds"] = sorted(rem_nodes)
            pair_scenarios.append(sc_obj)

        batch_pairs = _try_ablate_slots_batch(service, slot, pair_scenarios)
        if batch_pairs is not None:
            fallback_pair_indices = []
            for i, j in pair_indices:
                e1, e2 = top_entries[i], top_entries[j]
                row = batch_pairs.get(f"pair:{i}:{j}")
                if row is None or row[1]:
                    fallback_pair_indices.append((i, j))
                elif row[0] is not None:
                    out.append(
                        _make_pairwise_item(
                            e1,
                            e2,
                            base_dps=base_dps,
                            after_dps=row[0].effective_dps,
                            base_ehp=base_ehp,
                            after_ehp=row[0].total_ehp,
                        )
                    )
                else:
                    notes_out.append(
                        f"Skipped pair ({e1.target_id}, {e2.target_id}): "
                        f"{row[2] or 'batch ablation failed'}"
                    )

    if fallback_pair_indices:
        with service._scratch_slot(slot, prefix="ablate_pair", restore_slot=slot) as tmp:
            for pair_pos, (i, j) in enumerate(fallback_pair_indices):
                e1, e2 = top_entries[i], top_entries[j]
                pair_entries = (e1, e2)
                gem_entries = [e for e in pair_entries if e.kind == "gem"]
                non_gem_entries = [e for e in pair_entries if e.kind != "gem"]

                try:
                    if gem_entries:
                        if base_xml is None:
                            raise RuntimeError("Base XML unavailable for gem ablation.")
                        xml_cur = base_xml
                        target_group_idx: int | None = None
                        for ge in gem_entries:
                            meta = gem_lookup.get(ge.target_id)
                            if meta is None:
                                parts = ge.target_id.split(":", 3)
                                if len(parts) != 4:
                                    raise RuntimeError(f"Unparseable gem target {ge.target_id!r}")
                                meta = (int(parts[1]), int(parts[2]), parts[3], None, None)
                            g_grp_idx, g_idx, gname, gem_id, skill_id = meta
                            target_group_idx = g_grp_idx
                            toggled = _disable_gem_in_xml(
                                xml_cur,
                                group_index=g_grp_idx,
                                gem_index=g_idx,
                                gem_name=gname,
                                gem_id=gem_id,
                                skill_id=skill_id,
                            )
                            if toggled is None:
                                raise RuntimeError(f"Could not disable {ge.target_id} in XML")
                            xml_cur = toggled
                        try:
                            load_params: dict[str, Any] = {"slot": tmp, "xml": xml_cur}
                            if target_group_idx is not None:
                                load_params["skillGroup"] = target_group_idx
                            service.bridge.call("load_build_xml", load_params)
                        except Exception:
                            service.bridge.call("load_build_xml", {"slot": tmp, "xml": xml_cur})
                    elif pair_pos > 0:
                        service.clone_slot(slot, tmp, activate=False)

                    node_ids_to_remove: set[int] = set()
                    for entry in non_gem_entries:
                        if entry.kind == "item":
                            eq_s = entry.target_id.removeprefix("item:")
                            service.bridge.call("unequip_item", {"slot": tmp, "targetSlot": eq_s})
                        elif entry.kind == "config":
                            cfg_key = entry.target_id.removeprefix("config:")
                            if cfg_key == "customMods":
                                service.bridge.call("set_config", {"slot": tmp, "customMods": ""})
                            else:
                                orig_val = cfg_input.get(cfg_key)
                                if isinstance(orig_val, bool):
                                    service.bridge.call(
                                        "set_config", {"slot": tmp, "values": {cfg_key: False}}
                                    )
                                else:
                                    service.bridge.call(
                                        "set_config",
                                        {
                                            "slot": tmp,
                                            "values": {cfg_key: 0},
                                            "resetKeys": [cfg_key],
                                        },
                                    )
                        elif entry.kind == "node":
                            node_ids_to_remove.add(int(entry.target_id.removeprefix("node:")))

                    if node_ids_to_remove:
                        if use_tree_graph and tree_graph is not None:
                            orphans = _compute_orphaned_nodes_for_subset(
                                tree_graph,
                                alloc_set,
                                node_ids_to_remove,
                                class_name=base_stats.class_name,
                            )
                            node_ids_to_remove |= orphans
                        service.bridge.call(
                            "dealloc_nodes",
                            {"slot": tmp, "nodeIds": sorted(node_ids_to_remove)},
                        )

                    after = service.get_stats(slot=tmp)
                except Exception as exc:
                    notes_out.append(f"Skipped pair ({e1.target_id}, {e2.target_id}): {exc}")
                    continue

                out.append(
                    _make_pairwise_item(
                        e1,
                        e2,
                        base_dps=base_dps,
                        after_dps=after.effective_dps,
                        base_ehp=base_ehp,
                        after_ehp=after.total_ehp,
                    )
                )

    out.sort(
        key=lambda p: (
            -(abs(p.synergy_dps_pct) + 0.5 * abs(p.synergy_ehp_pct)),
            p.combined_dps_delta_pct,
            p.first_target_id,
            p.second_target_id,
        )
    )
    return out, notes_out


def ablate_build(
    service: BuildService,
    slot: str = "main",
    *,
    kind: AblationScope = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
    equip_slot: str | None = None,
    pairs: int = 0,
) -> BuildAblationReport:
    """Measure non-destructive DPS, EHP, and Spirit contributions of gems, items, nodes, config,
    or individual affixes on a single equipped item (`kind='affix', equip_slot=...`).

    When `pairs >= 2`, also runs pairwise synergy ablation over the top-`pairs` single-factor
    entries, measuring simultaneous CoW removal vs additive expectation.

    Never mutates `slot`: every probe runs in an isolated scratch slot or via PoB2's read-only
    calculator diff (`diff_passive_nodes` / `diff_items_batch`).
    """
    if kind not in _VALID_SCOPES:
        raise ValueError(
            f"Unsupported ablation kind {kind!r} "
            "(expected 'all', 'node', 'gem', 'item', 'config', or 'affix')"
        )
    if kind == "affix" and not (equip_slot and equip_slot.strip()):
        raise ValueError(
            "Pass --equip-slot <Slot> (e.g. 'Weapon 1', 'Body Armour', 'Ring 1') "
            "when kind='affix'."
        )
    eff_top_k = max(1, int(top_k))
    eff_max = max(1, int(max_candidates_per_kind))
    eff_pairs = max(0, int(pairs))

    inspected = service.inspect_build(slot, include_item_raw=(kind == "affix"))
    base_stats: BuildStats = inspected["stats"]
    baseline_dps = round(base_stats.effective_dps, 2)
    baseline_ehp = round(base_stats.total_ehp, 2)

    all_items: list[AblationItem] = []
    total_candidates = 0
    skipped_candidates: list[str] = []
    summary_notes: list[str] = []
    resolved_equip_slot: str | None = None
    resolved_item_name: str | None = None

    if kind == "affix":
        assert equip_slot is not None
        (
            k_items,
            k_total,
            k_skipped,
            k_notes,
            resolved_equip_slot,
            resolved_item_name,
        ) = _ablate_affixes(
            service,
            slot,
            inspected,
            base_stats,
            eff_max,
            equip_slot=equip_slot,
        )
        all_items.extend(k_items)
        total_candidates += k_total
        skipped_candidates.extend(k_skipped)
        summary_notes.extend(k_notes)
    else:
        kinds_to_run: tuple[AblationKind, ...] = (
            ("gem", "item", "node", "config") if kind == "all" else (kind,)
        )

        runners = {
            "gem": _ablate_gems,
            "item": _ablate_items,
            "node": _ablate_nodes,
            "config": _ablate_configs,
        }

        for sub_kind in kinds_to_run:
            k_items, k_total, k_skipped, k_notes = runners[sub_kind](
                service, slot, inspected, base_stats, eff_max
            )
            all_items.extend(k_items)
            total_candidates += k_total
            skipped_candidates.extend(k_skipped)
            summary_notes.extend(k_notes)

    all_items.sort(
        key=lambda e: (
            -_impact_score(e),
            e.dps_delta_pct,
            e.ehp_delta_pct,
            e.kind,
            e.target_id,
        )
    )
    evaluated_candidates = len(all_items)

    pairwise_entries: list[PairwiseAblationItem] = []
    if eff_pairs > 0:
        if eff_pairs < 2 or len(all_items) < 2:
            summary_notes.append(
                "Pairwise synergy ablation requires at least 2 entries (--pairs >= 2)."
            )
        else:
            pair_pool = all_items[: min(eff_pairs, len(all_items))]
            pairwise_entries, pair_notes = _evaluate_pairwise_ablations(
                service,
                slot,
                inspected,
                base_stats,
                pair_pool,
                equip_slot=resolved_equip_slot or equip_slot,
            )
            summary_notes.extend(pair_notes)

    if total_candidates == 0:
        complete = True
        summary_notes.append(f"No ablation candidates found for kind={kind!r} in slot {slot!r}.")
    elif evaluated_candidates == 0:
        complete = False
        summary_notes.append(
            f"Incomplete ablation: 0/{total_candidates} candidates evaluated "
            f"({len(skipped_candidates)} skipped)."
        )
    elif len(skipped_candidates) > total_candidates / 2:
        complete = False
        summary_notes.append(
            f"Incomplete ablation: {len(skipped_candidates)}/{total_candidates} candidates "
            "failed evaluation (>50% skipped)."
        )
    else:
        complete = True

    return BuildAblationReport(
        slot=slot,
        kind=kind,
        equip_slot=resolved_equip_slot,
        item_name=resolved_item_name,
        baseline_dps=baseline_dps,
        baseline_ehp=baseline_ehp,
        entries=all_items[:eff_top_k],
        pairwise_entries=pairwise_entries,
        complete=complete,
        total_candidates=total_candidates,
        evaluated_candidates=evaluated_candidates,
        skipped_candidates=skipped_candidates,
        summary_notes=summary_notes,
    )


__all__ = [
    "AblationItem",
    "AblationKind",
    "AblationScope",
    "BuildAblationReport",
    "PairwiseAblationItem",
    "ablate_build",
]
