# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Non-destructive PoB2 build contribution ablation engine (gems, items, passives, config)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.knowledge.tree import PassiveTree, load_passive_tree
from poe2brain.models.builds import BuildStats
from poe2brain.models.common import Poe2Model

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

AblationKind = Literal["node", "gem", "item", "config"]
AblationScope = Literal["all", "node", "gem", "item", "config"]

_VALID_SCOPES: frozenset[str] = frozenset({"all", "node", "gem", "item", "config"})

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


class BuildAblationReport(Poe2Model):
    """Ranked non-destructive build contribution ablation report."""

    slot: str = "main"
    kind: str = "all"
    baseline_dps: float = 0.0
    baseline_ehp: float = 0.0
    entries: list[AblationItem] = Field(default_factory=list)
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

    with service._scratch_slot(slot, prefix="ablate_item", restore_slot=slot) as tmp:
        for it in selected:
            eq_slot = str(it["slot"])
            item_name = str(it.get("title") or it.get("name") or it.get("baseName") or eq_slot)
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

    # Collect allocated Keystones, Ascendancy Notables, and Main-tree Notables.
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

    with service._scratch_slot(slot, prefix="ablate_cfg", restore_slot=slot) as tmp:
        for _prio, _sub, key, val, is_custom in selected:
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

    return items, total, skipped, notes_out


def ablate_build(
    service: BuildService,
    slot: str = "main",
    *,
    kind: AblationScope = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
) -> BuildAblationReport:
    """Measure non-destructive DPS, EHP, and Spirit contributions of gems, items, nodes & config.

    Never mutates `slot`: every probe runs in an isolated scratch slot or via PoB2's read-only
    calculator diff (`diff_passive_nodes`).
    """
    if kind not in _VALID_SCOPES:
        raise ValueError(
            f"Unsupported ablation kind {kind!r} "
            "(expected 'all', 'node', 'gem', 'item', or 'config')"
        )
    eff_top_k = max(1, int(top_k))
    eff_max = max(1, int(max_candidates_per_kind))

    inspected = service.inspect_build(slot, include_item_raw=False)
    base_stats: BuildStats = inspected["stats"]
    baseline_dps = round(base_stats.effective_dps, 2)
    baseline_ehp = round(base_stats.total_ehp, 2)

    all_items: list[AblationItem] = []
    total_candidates = 0
    skipped_candidates: list[str] = []
    summary_notes: list[str] = []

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
        baseline_dps=baseline_dps,
        baseline_ehp=baseline_ehp,
        entries=all_items[:eff_top_k],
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
    "ablate_build",
]
