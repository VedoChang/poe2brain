# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Clean-room PoE2 0.5.5 Passive Tree Wheel Ranking, Leaf Pruning & Weapon Set Audit."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH, get_pob2_paths
from poe2brain.models.builds import GoldRespecEstimate, SkillWeaponSetBinding
from poe2brain.models.common import Poe2Model
from poe2brain.pob.optimizer import PassiveNodeUpgrade
from poe2brain.pob.stats import _to_build_stats
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

MAX_WEAPON_SET_POINTS: int = 24
TreeToolMode = Literal["rank-wheels", "prune", "weapon-set"]

_CURSE_MARK_HINTS: tuple[str, ...] = (
    "conductivity",
    "flammability",
    "hypothermia",
    "despair",
    "vulnerability",
    "temporal chains",
    "enfeeble",
    "elemental weakness",
    "blasphemy",
    "sniper's mark",
    "voltaic mark",
    "freezing mark",
    "bloodhound's mark",
    "mark",
    "curse",
)

_UTILITY_SETUP_HINTS: tuple[str, ...] = (
    "frost bomb",
    "orb of storms",
    "solar orb",
    "eye of winter",
    "sigil of power",
    "mana tempest",
    "flame wall",
    "frost wall",
    "pain offering",
    "soul offering",
    "unearth",
    "contagion",
    "voltaic grenade",
    "oil grenade",
    "gas arrow",
    "ball lightning",
    "infernal cry",
    "seismic cry",
    "warcry",
    "totem",
    "offering",
)

_BOSS_BURST_HINTS: tuple[str, ...] = (
    "comet",
    "hammer of the gods",
    "snipe",
    "plasma blast",
    "supercharged slam",
    "sunder",
    "tempest bell",
    "perfect strike",
    "shockburst",
    "voltaic lance",
    "barrage",
    "lightning conduit",
    "detonate dead",
)

_MOBILITY_HINTS: tuple[str, ...] = (
    "blink",
    "shield charge",
    "leap slam",
    "pounce",
    "shattering palm",
    "flicker strike",
    "whirling slash",
)

_PERSISTENT_BUFF_HINTS: tuple[str, ...] = (
    "herald",
    "archmage",
    "grim feast",
    "ghost dance",
    "wind dancer",
    "arctic armour",
    "cast on",
    "combat frenzy",
    "lingering illusion",
    "charge infusion",
    "withering presence",
    "scavenged plating",
    "overwhelming presence",
    "time of need",
    "berserk",
    "raging spirits",
    "skeletal ",
    "spectre",
)


@dataclass(frozen=True, slots=True)
class _TreeNodeInfo:
    node_id: int
    name: str
    group: int | None
    node_type: str
    is_notable: bool
    is_keystone: bool
    is_jewel_socket: bool
    is_class_start: bool
    is_ascendancy: bool
    ascendancy_name: str | None
    stats: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PassiveTreeGraph:
    """In-memory undirected passive tree graph parsed from PoB2 `TreeData/0_5/tree.json`."""

    source_path: Path
    nodes: Mapping[int, _TreeNodeInfo]
    adjacency: Mapping[int, frozenset[int]]
    group_notables: Mapping[int, tuple[str, ...]]


_TREE_GRAPH_CACHE: dict[tuple[Path, int, int], PassiveTreeGraph] = {}


def _default_tree_json_path() -> Path:
    return get_pob2_paths().src_dir / "TreeData" / "0_5" / "tree.json"


def load_passive_tree_graph(tree_path: Path | str | None = None) -> PassiveTreeGraph | None:
    """Load and mtime-cache PoB2 `0_5/tree.json` as an undirected graph; `None` if absent."""
    target = (Path(tree_path) if tree_path is not None else _default_tree_json_path()).expanduser()
    try:
        resolved = target.resolve()
        st = resolved.stat()
    except OSError:
        return None

    ck = (resolved, st.st_mtime_ns, st.st_size)
    if ck in _TREE_GRAPH_CACHE:
        return _TREE_GRAPH_CACHE[ck]

    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    raw_nodes = raw.get("nodes")
    if not isinstance(raw_nodes, Mapping):
        return None

    nodes: dict[int, _TreeNodeInfo] = {}
    adj_mut: dict[int, set[int]] = {}
    grp_notables_mut: dict[int, list[str]] = {}

    for raw_k, raw_v in raw_nodes.items():
        if not isinstance(raw_v, Mapping):
            continue
        try:
            nid = int(raw_v.get("skill") if raw_v.get("skill") is not None else raw_k)
        except (TypeError, ValueError):
            continue

        is_notable = bool(raw_v.get("isNotable"))
        is_keystone = bool(raw_v.get("isKeystone"))
        is_socket = bool(raw_v.get("isJewelSocket"))
        is_class_start = bool(
            raw_v.get("classesStart")
            or raw_v.get("classStartIndex") is not None
            or raw_v.get("isClassStart")
        )
        asc_name_raw = raw_v.get("ascendancyName")
        asc_name = str(asc_name_raw).strip() if asc_name_raw else None
        is_asc = bool(asc_name or raw_v.get("isAscendancyStart"))
        grp_raw = raw_v.get("group")
        grp_id = int(grp_raw) if isinstance(grp_raw, int) else None

        if is_class_start:
            ntype = "ClassStart"
        elif raw_v.get("isAscendancyStart"):
            ntype = "AscendClassStart"
        elif is_keystone:
            ntype = "Keystone"
        elif is_notable:
            ntype = "Notable"
        elif is_socket:
            ntype = "Socket"
        else:
            ntype = "Normal"

        name = str(raw_v.get("name") or "").strip()
        stats_tuple = tuple(str(s) for s in (raw_v.get("stats") or ()) if s)
        nodes[nid] = _TreeNodeInfo(
            node_id=nid,
            name=name,
            group=grp_id,
            node_type=ntype,
            is_notable=is_notable,
            is_keystone=is_keystone,
            is_jewel_socket=is_socket,
            is_class_start=is_class_start,
            is_ascendancy=is_asc,
            ascendancy_name=asc_name,
            stats=stats_tuple,
        )
        adj_mut.setdefault(nid, set())
        if is_notable and not is_asc and grp_id is not None and name:
            grp_notables_mut.setdefault(grp_id, []).append(name)

        # Symmetrize connections (PoE2 0_5/tree.json stores one-sided `connections` edges!)
        for conn_key in ("connections", "out", "in"):
            for entry in raw_v.get(conn_key) or ():
                try:
                    cid = int(entry["id"]) if isinstance(entry, Mapping) else int(entry)
                except (KeyError, TypeError, ValueError):
                    continue
                if cid == nid:
                    continue
                adj_mut.setdefault(nid, set()).add(cid)
                adj_mut.setdefault(cid, set()).add(nid)

    graph = PassiveTreeGraph(
        source_path=resolved,
        nodes=nodes,
        adjacency={nid: frozenset(nbrs) for nid, nbrs in adj_mut.items()},
        group_notables={
            gid: tuple(dict.fromkeys(names)) for gid, names in grp_notables_mut.items()
        },
    )
    _TREE_GRAPH_CACHE[ck] = graph
    return graph


class PassiveWheelCandidate(Poe2Model):
    rank: int = 1
    wheel_id: str
    wheel_label: str
    group_id: int | None = None
    notable_ids: list[int] = Field(default_factory=list)
    notable_names: list[str] = Field(default_factory=list)
    union_path_node_ids: list[int] = Field(default_factory=list)
    total_points_needed: int
    naive_sum_points: int
    shared_travel_points_saved: int = 0
    stat: str = "FullDPS"
    stat_delta: float = 0.0
    stat_pct: float = 0.0
    stat_gain_per_point: float = 0.0
    stat_pct_per_point: float = 0.0
    dps_delta: float = 0.0
    dps_pct: float = 0.0
    dps_gain_per_point: float = 0.0
    ehp_delta: float = 0.0
    ehp_pct: float = 0.0
    ehp_gain_per_point: float = 0.0
    respec_gold_if_swapped: int = 0
    notable_stats: list[str] = Field(default_factory=list)


class PassiveWheelReport(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    stat: str = "FullDPS"
    character_level: int = 1
    max_path_dist: int = 10
    used_tree_graph: bool = False
    gold_per_passive_point: int = 0
    notables_considered: int = 0
    wheels_grouped: int = 0
    wheels_evaluated: int = 0
    wheels: list[PassiveWheelCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PassivePruneCandidate(Poe2Model):
    rank: int = 1
    node_id: int
    name: str
    node_type: str = "Normal"
    is_leaf: bool = True
    allocated_degree: int = 1
    stats: list[str] = Field(default_factory=list)
    dps_delta: float = 0.0
    dps_pct: float = 0.0
    dps_loss_pct: float = 0.0
    ehp_delta: float = 0.0
    ehp_pct: float = 0.0
    ehp_loss_pct: float = 0.0
    combined_loss_pct: float = 0.0
    refund_gold_cost: int = 0


class PassivePruneReport(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    stat: str = "FullDPS"
    character_level: int = 1
    used_tree_graph: bool = False
    allocated_count: int = 0
    removable_leaf_count: int = 0
    evaluated_count: int = 0
    excluded_articulation_count: int = 0
    excluded_ascendancy_count: int = 0
    gold_per_passive_point: int = 0
    respec_estimate: GoldRespecEstimate
    candidates: list[PassivePruneCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class WeaponSetNodeInfo(Poe2Model):
    node_id: int
    name: str
    node_type: str = "Normal"
    weapon_set: Literal[1, 2]
    stats: list[str] = Field(default_factory=list)


class WeaponSetSplitRecommendation(Poe2Model):
    category: str
    target_weapon_set: Literal["Set 1", "Set 2", "Both"]
    skills: list[str] = Field(default_factory=list)
    suggested_passive_focus: list[str] = Field(default_factory=list)
    rationale: str


class WeaponSetTreeReport(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    class_name: str | None = None
    ascendancy_name: str | None = None
    character_level: int = 1
    active_weapon_set: int = 1
    ws1_points_used: int = 0
    ws2_points_used: int = 0
    max_weapon_set_points: int = MAX_WEAPON_SET_POINTS
    unused_weapon_set_capacity: int = MAX_WEAPON_SET_POINTS
    ws1_unused_points: int = MAX_WEAPON_SET_POINTS
    ws2_unused_points: int = MAX_WEAPON_SET_POINTS
    equipped_ws1_weapons: list[str] = Field(default_factory=list)
    equipped_ws2_weapons: list[str] = Field(default_factory=list)
    ws1_nodes: list[WeaponSetNodeInfo] = Field(default_factory=list)
    ws2_nodes: list[WeaponSetNodeInfo] = Field(default_factory=list)
    skill_weapon_sets: list[SkillWeaponSetBinding] = Field(default_factory=list)
    ws1_skills: list[str] = Field(default_factory=list)
    ws2_skills: list[str] = Field(default_factory=list)
    shared_skills: list[str] = Field(default_factory=list)
    recommendations: list[WeaponSetSplitRecommendation] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _extract_diff_metrics(
    diff: Mapping[str, Any],
    stat: str,
) -> tuple[float, float, float, float, float, float]:
    """Extract `(stat_delta, stat_pct, dps_delta, dps_pct, ehp_delta, ehp_pct)` from diff."""
    before = diff.get("before") or {}
    after = diff.get("after") or {}
    delta = diff.get("delta") or {}
    pct = diff.get("pctChange") or {}

    def _safe_f(mapping: Mapping[str, Any], *keys: str) -> float:
        for k in keys:
            if k in mapping and mapping[k] is not None:
                return float(mapping[k])
        return 0.0

    def _pct_change(b_val: float, d_val: float) -> float:
        if abs(b_val) > 1e-9:
            return (d_val / b_val) * 100.0
        return 100.0 if d_val > 0 else (-100.0 if d_val < 0 else 0.0)

    dps_before = _safe_f(before, "EffectiveDPS", "FullDPS", "CombinedDPS", "TotalDPS")
    dps_delta = _safe_f(delta, "EffectiveDPS", "FullDPS", "CombinedDPS", "TotalDPS")
    if "EffectiveDPS" in pct:
        dps_pct = float(pct["EffectiveDPS"])
    elif "FullDPS" in pct and abs(float(pct["FullDPS"])) > 1e-9:
        dps_pct = float(pct["FullDPS"])
    else:
        dps_pct = _pct_change(dps_before, dps_delta)

    ehp_before = _safe_f(before, "TotalEHP")
    ehp_delta = _safe_f(delta, "TotalEHP")
    ehp_pct = float(pct["TotalEHP"]) if "TotalEHP" in pct else _pct_change(ehp_before, ehp_delta)

    if stat in ("FullDPS", "EffectiveDPS"):
        full_b = _safe_f(before, "FullDPS")
        full_d = _safe_f(delta, "FullDPS")
        if full_b > 0 or abs(full_d) > 1e-9:
            stat_delta = full_d
            stat_pct = float(pct["FullDPS"]) if "FullDPS" in pct else _pct_change(full_b, full_d)
        else:
            stat_delta, stat_pct = dps_delta, dps_pct
    elif stat == "TotalEHP":
        stat_delta, stat_pct = ehp_delta, ehp_pct
    else:
        st_b = _safe_f(before, stat)
        if stat in delta and delta[stat] is not None:
            stat_delta = float(delta[stat])
        elif stat in after and stat in before:
            stat_delta = float(after[stat]) - st_b
        else:
            stat_delta = dps_delta
        stat_pct = float(pct[stat]) if stat in pct else _pct_change(st_b, stat_delta)

    return stat_delta, stat_pct, dps_delta, dps_pct, ehp_delta, ehp_pct


def _immediate_parent_travel_node(upgrade: PassiveNodeUpgrade) -> int | None:
    """Identify the nearest unallocated travel node adjacent to `upgrade.node_id` along its path."""
    path = [int(pid) for pid in upgrade.path_node_ids]
    if len(path) < 2:
        return None
    if path[-1] == upgrade.node_id:
        return path[-2]
    if path[0] == upgrade.node_id:
        return path[1]
    others = [pid for pid in path if pid != upgrade.node_id]
    return others[-1] if others else None


def _group_notables_into_wheels(
    notables: Sequence[PassiveNodeUpgrade],
    tree_graph: PassiveTreeGraph | None,
) -> list[tuple[str, int | None, list[PassiveNodeUpgrade]]]:
    """Group unallocated notables by `tree.json` group ID or nearest shared path prefix."""
    by_tree_group: dict[int, list[PassiveNodeUpgrade]] = {}
    fallback_items: list[PassiveNodeUpgrade] = []

    for u in notables:
        info = tree_graph.nodes.get(u.node_id) if tree_graph is not None else None
        if info is not None and info.group is not None:
            by_tree_group.setdefault(info.group, []).append(u)
        else:
            fallback_items.append(u)

    grouped: list[tuple[str, int | None, list[PassiveNodeUpgrade]]] = []
    for gid, members in by_tree_group.items():
        grouped.append((f"group:{gid}", gid, members))

    # Fallback clustering when `tree.json` is unavailable or node IDs are synthetic/unmapped:
    # union notables that share the same immediate parent travel node or pass through each other.
    if fallback_items:
        m = len(fallback_items)
        parent = list(range(m))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(a: int, b: int) -> None:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                parent[rb] = ra

        by_parent_node: dict[int, list[int]] = {}
        idx_by_notable_id: dict[int, int] = {
            item.node_id: idx for idx, item in enumerate(fallback_items)
        }
        for idx, item in enumerate(fallback_items):
            pnode = _immediate_parent_travel_node(item)
            if pnode is not None:
                by_parent_node.setdefault(pnode, []).append(idx)
                if pnode in idx_by_notable_id:
                    _union(idx, idx_by_notable_id[pnode])
            # Also merge if one notable lies directly on another notable's path
            for pid in item.path_node_ids:
                if pid != item.node_id and pid in idx_by_notable_id:
                    _union(idx, idx_by_notable_id[pid])

        for idxs in by_parent_node.values():
            for other in idxs[1:]:
                _union(idxs[0], other)

        clusters: dict[int, list[PassiveNodeUpgrade]] = {}
        for idx, item in enumerate(fallback_items):
            clusters.setdefault(_find(idx), []).append(item)

        for members in clusters.values():
            anchor = min(u.node_id for u in members)
            pnode = _immediate_parent_travel_node(members[0])
            wid = f"prefix:{pnode}" if pnode is not None else f"node:{anchor}"
            grouped.append((wid, None, members))

    return grouped


def rank_passive_wheels(
    service: BuildService,
    slot: str = "main",
    *,
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    tree_path: Path | str | None = None,
) -> PassiveWheelReport:
    """Group top unallocated notables into passive wheels and evaluate exact joint allocation."""
    eff_top_n = max(1, int(top_n))
    stats = service.get_stats(slot=slot)
    gold_per_pt = estimate_poe2_gold_respec(stats.level).gold_per_passive_point
    tree_graph = load_passive_tree_graph(tree_path)

    ranked_notables = service.rank_passive_upgrades(
        slot=slot,
        mode="perPoint",
        stat=stat,
        max_path_dist=max_path_dist,
        top_n=max(eff_top_n * 4, 30),
    )

    warnings: list[str] = []
    if tree_graph is None:
        warnings.append(
            "PoB2 TreeData/0_5/tree.json unavailable locally — grouped notables using nearest "
            "shared path prefix fallback."
        )

    raw_groups = _group_notables_into_wheels(ranked_notables, tree_graph)

    # Pre-rank wheels optimistically using deduplicated union point cost before exact PoB2 diff
    pre_scored: list[
        tuple[float, float, str, int | None, list[PassiveNodeUpgrade], list[int], int]
    ] = []
    for wheel_id, gid, members in raw_groups:
        ordered_members = sorted(
            members, key=lambda u: (-u.per_point_delta, -u.single_node_delta, u.node_id)
        )
        union_ids = list(
            dict.fromkeys(
                int(pid)
                for u in ordered_members
                for pid in (u.path_node_ids if u.path_node_ids else [u.node_id])
            )
        )
        if not union_ids:
            continue
        naive_pts = sum(
            u.path_dist
            if (u.path_dist is not None and u.path_dist > 0)
            else max(1, len(u.path_node_ids))
            for u in ordered_members
        )
        est_total_gain = sum(max(0.0, u.single_node_delta) for u in ordered_members)
        est_per_pt = est_total_gain / max(1, len(union_ids))
        pre_scored.append(
            (est_per_pt, est_total_gain, wheel_id, gid, ordered_members, union_ids, naive_pts)
        )

    pre_scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
    selected_for_eval = pre_scored[:eff_top_n]

    evaluated: list[PassiveWheelCandidate] = []
    for _, _, wheel_id, gid, members, union_ids, naive_pts in selected_for_eval:
        diff = service.diff_passive_nodes(add_node_ids=union_ids, slot=slot)
        stat_delta, stat_pct, dps_delta, dps_pct, ehp_delta, ehp_pct = _extract_diff_metrics(
            diff, stat
        )
        pts = max(1, len(union_ids))
        notable_names = [u.name or f"Node {u.node_id}" for u in members]
        if len(notable_names) == 1:
            label = notable_names[0]
        else:
            label = " + ".join(notable_names[:3]) + (
                f" (+{len(notable_names) - 3} more)" if len(notable_names) > 3 else ""
            )
        if gid is not None:
            label = f"{label} (Wheel #{gid})"

        collected_stats = list(dict.fromkeys(st for u in members for st in u.stats[:3] if st))[:8]

        evaluated.append(
            PassiveWheelCandidate(
                wheel_id=wheel_id,
                wheel_label=label,
                group_id=gid,
                notable_ids=[u.node_id for u in members],
                notable_names=notable_names,
                union_path_node_ids=union_ids,
                total_points_needed=len(union_ids),
                naive_sum_points=naive_pts,
                shared_travel_points_saved=max(0, naive_pts - len(union_ids)),
                stat=stat,
                stat_delta=round(stat_delta, 2),
                stat_pct=round(stat_pct, 3),
                stat_gain_per_point=round(stat_delta / pts, 2),
                stat_pct_per_point=round(stat_pct / pts, 3),
                dps_delta=round(dps_delta, 2),
                dps_pct=round(dps_pct, 3),
                dps_gain_per_point=round(dps_delta / pts, 2),
                ehp_delta=round(ehp_delta, 2),
                ehp_pct=round(ehp_pct, 3),
                ehp_gain_per_point=round(ehp_delta / pts, 2),
                respec_gold_if_swapped=len(union_ids) * gold_per_pt,
                notable_stats=collected_stats,
            )
        )

    evaluated.sort(
        key=lambda w: (-w.stat_gain_per_point, -w.stat_delta, w.total_points_needed, w.wheel_id)
    )
    for idx, wheel in enumerate(evaluated, start=1):
        wheel.rank = idx

    return PassiveWheelReport(
        patch=POE2_PATCH,
        slot=slot,
        stat=stat,
        character_level=stats.level,
        max_path_dist=max_path_dist,
        used_tree_graph=tree_graph is not None,
        gold_per_passive_point=gold_per_pt,
        notables_considered=len(ranked_notables),
        wheels_grouped=len(raw_groups),
        wheels_evaluated=len(evaluated),
        wheels=evaluated,
        warnings=warnings,
    )


def _find_safe_removable_nodes_from_graph(
    main_alloc: set[int],
    class_start_ids: set[int],
    adjacency: Mapping[int, frozenset[int]],
) -> tuple[list[tuple[int, bool, int]], int]:
    """Return `(safe_nodes[(nid, is_leaf, degree)], articulation_count)` on `G[main_alloc]`."""
    induced: dict[int, set[int]] = {
        u: {v for v in adjacency.get(u, ()) if v in main_alloc and v != u} for u in main_alloc
    }

    # Partition into connected components
    comp_id_by_node: dict[int, int] = {}
    components: list[set[int]] = []
    for u in sorted(main_alloc):
        if u in comp_id_by_node:
            continue
        cid = len(components)
        comp: set[int] = set()
        q: deque[int] = deque([u])
        comp_id_by_node[u] = cid
        while q:
            cur = q.popleft()
            comp.add(cur)
            for nbr in induced[cur]:
                if nbr not in comp_id_by_node:
                    comp_id_by_node[nbr] = cid
                    q.append(nbr)
        components.append(comp)

    safe: list[tuple[int, bool, int]] = []
    articulation_count = 0

    for nid in sorted(main_alloc):
        if nid in class_start_ids:
            continue
        comp = components[comp_id_by_node[nid]]
        deg = len(induced[nid])
        if len(comp) <= 1 or deg <= 1:
            safe.append((nid, True, deg))
            continue

        # Exact articulation-point check: removing `nid` must leave `comp - {nid}` connected
        start_v = next(v for v in comp if v != nid)
        visited: set[int] = {start_v}
        q = deque([start_v])
        while q:
            cur = q.popleft()
            for nbr in induced[cur]:
                if nbr != nid and nbr not in visited:
                    visited.add(nbr)
                    q.append(nbr)

        if len(visited) == len(comp) - 1:
            safe.append((nid, False, deg))
        else:
            articulation_count += 1

    return safe, articulation_count


def prune_passive_nodes(
    service: BuildService,
    slot: str = "main",
    *,
    stat: str = "FullDPS",
    top_n: int = 10,
    max_evals: int = 25,
    tree_path: Path | str | None = None,
) -> PassivePruneReport:
    """Find safe removable passive nodes (never articulation points/class start/ascendancy)
    and rank lowest DPS/EHP loss first with exact PoE2 0.5.5 Gold refund costs.
    """
    eff_top_n = max(1, int(top_n))
    eff_max_evals = max(1, int(max_evals))

    summary = service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    tree = summary.get("tree") or {}
    alloc_ids = list(
        dict.fromkeys(int(nid) for nid in (tree.get("allocatedNodeIds") or ()) if int(nid) < 65536)
    )
    tree_graph = load_passive_tree_graph(tree_path)

    # Index node metadata from both PoB summary and tree.json
    meta_by_id: dict[int, dict[str, Any]] = {}
    ascendancy_ids: set[int] = set()
    class_start_ids: set[int] = set()

    for bucket_key, default_type in (
        ("nodes", "Normal"),
        ("notables", "Notable"),
        ("keystones", "Keystone"),
        ("ascendancyNodes", "Notable"),
    ):
        for entry in tree.get(bucket_key) or ():
            if not isinstance(entry, Mapping) or entry.get("id") is None:
                continue
            nid = int(entry["id"])
            ntype = str(entry.get("type") or default_type)
            meta_by_id[nid] = {
                "name": str(entry.get("name") or ""),
                "type": ntype,
                "stats": [str(s) for s in (entry.get("stats") or ()) if s],
            }
            if (
                bucket_key == "ascendancyNodes"
                or entry.get("ascendancyName")
                or ntype == "AscendClassStart"
            ):
                ascendancy_ids.add(nid)
            if ntype == "ClassStart":
                class_start_ids.add(nid)

    if tree_graph is not None:
        for nid in alloc_ids:
            info = tree_graph.nodes.get(nid)
            if info is None:
                continue
            if info.is_ascendancy:
                ascendancy_ids.add(nid)
            if info.is_class_start:
                class_start_ids.add(nid)
            if nid not in meta_by_id:
                meta_by_id[nid] = {
                    "name": info.name,
                    "type": info.node_type,
                    "stats": list(info.stats),
                }
            else:
                if not meta_by_id[nid]["name"] and info.name:
                    meta_by_id[nid]["name"] = info.name
                if not meta_by_id[nid]["stats"] and info.stats:
                    meta_by_id[nid]["stats"] = list(info.stats)

    main_alloc = set(alloc_ids) - ascendancy_ids
    warnings: list[str] = []

    # Check whether tree_graph covers edges among these allocated nodes
    graph_has_edges = False
    if tree_graph is not None and len(main_alloc) >= 2:
        graph_has_edges = any(
            bool(tree_graph.adjacency.get(nid, frozenset()) & main_alloc) for nid in main_alloc
        )
    used_tree_graph = tree_graph is not None and (graph_has_edges or len(main_alloc) <= 1)

    gold_one = estimate_poe2_gold_respec(stats.level, refunded_passives=1)
    gold_per_pt = gold_one.gold_per_passive_point

    candidates: list[PassivePruneCandidate] = []
    excluded_articulation = 0
    removable_leaf_count = 0
    evaluated_count = 0

    def _build_candidate(
        nid: int,
        diff: Mapping[str, Any],
        *,
        is_leaf: bool,
        degree: int,
    ) -> PassivePruneCandidate:
        _, _, dps_delta, dps_pct, ehp_delta, ehp_pct = _extract_diff_metrics(diff, stat)
        dps_loss = round(-dps_pct, 4)
        ehp_loss = round(-ehp_pct, 4)
        if stat in ("TotalEHP", "Life", "EnergyShield"):
            combined_loss = round(ehp_loss + 0.5 * dps_loss, 4)
        else:
            combined_loss = round(dps_loss + ehp_loss, 4)

        meta = meta_by_id.get(nid) or {}
        removed_rows = diff.get("removedNodes") or []
        rem_first = removed_rows[0] if removed_rows and isinstance(removed_rows[0], Mapping) else {}
        node_name = str(meta.get("name") or rem_first.get("name") or f"Node {nid}")
        node_type = str(meta.get("type") or rem_first.get("type") or "Normal")
        return PassivePruneCandidate(
            node_id=nid,
            name=node_name,
            node_type=node_type,
            is_leaf=is_leaf,
            allocated_degree=degree,
            stats=list(meta.get("stats") or ()),
            dps_delta=round(dps_delta, 2),
            dps_pct=round(dps_pct, 3),
            dps_loss_pct=round(dps_loss, 3),
            ehp_delta=round(ehp_delta, 2),
            ehp_pct=round(ehp_pct, 3),
            ehp_loss_pct=round(ehp_loss, 3),
            combined_loss_pct=round(combined_loss, 3),
            refund_gold_cost=gold_per_pt,
        )

    if used_tree_graph and tree_graph is not None:
        safe_nodes, excluded_articulation = _find_safe_removable_nodes_from_graph(
            main_alloc, class_start_ids, tree_graph.adjacency
        )
        removable_leaf_count = len(safe_nodes)
        # Prioritize strict leaves and small/notable nodes before keystones when capping `max_evals`
        type_priority = {"Normal": 0, "Notable": 1, "Socket": 2, "Keystone": 3}
        safe_nodes.sort(
            key=lambda item: (
                0 if item[1] else 1,
                type_priority.get(str((meta_by_id.get(item[0]) or {}).get("type") or "Normal"), 1),
                item[0],
            )
        )
        for nid, is_leaf, deg in safe_nodes[:eff_max_evals]:
            diff = service.diff_passive_nodes(remove_node_ids=[nid], slot=slot)
            evaluated_count += 1
            # Secondary safety guard: skip if bridge still reports multiple disconnected nodes
            removed_nodes = diff.get("removedNodes") or []
            if len(removed_nodes) > 1 or int(diff.get("netPointDelta") or -1) < -1:
                excluded_articulation += 1
                removable_leaf_count = max(0, removable_leaf_count - 1)
                continue
            candidates.append(_build_candidate(nid, diff, is_leaf=is_leaf, degree=deg))
    else:
        warnings.append(
            "Passive tree graph edges unavailable for allocated IDs — falling back to "
            "`diff_passive_nodes(..., include_dependents=True)` to exclude bridge nodes."
        )
        probe_ids = sorted(main_alloc - class_start_ids)
        for nid in probe_ids[:eff_max_evals]:
            diff = service.diff_passive_nodes(
                remove_node_ids=[nid], slot=slot, include_dependents=True
            )
            evaluated_count += 1
            removed_nodes = diff.get("removedNodes") or []
            if len(removed_nodes) > 1 or int(diff.get("netPointDelta") or -1) < -1:
                excluded_articulation += 1
                continue
            removable_leaf_count += 1
            candidates.append(_build_candidate(nid, diff, is_leaf=True, degree=1))

    # Lowest combined impact first (least DPS + EHP lost per refunded passive point)
    candidates.sort(
        key=lambda c: (
            c.combined_loss_pct,
            c.ehp_loss_pct if stat in ("TotalEHP", "Life", "EnergyShield") else c.dps_loss_pct,
            c.node_id,
        )
    )
    trimmed = candidates[:eff_top_n]
    for rank_idx, cand in enumerate(trimmed, start=1):
        cand.rank = rank_idx

    respec_est = estimate_poe2_gold_respec(stats.level, refunded_passives=len(trimmed))
    return PassivePruneReport(
        patch=POE2_PATCH,
        slot=slot,
        stat=stat,
        character_level=stats.level,
        used_tree_graph=used_tree_graph,
        allocated_count=len(alloc_ids),
        removable_leaf_count=removable_leaf_count,
        evaluated_count=evaluated_count,
        excluded_articulation_count=excluded_articulation,
        excluded_ascendancy_count=len(ascendancy_ids),
        gold_per_passive_point=gold_per_pt,
        respec_estimate=respec_est,
        candidates=trimmed,
        warnings=warnings,
    )


def _extract_skill_weapon_set_bindings(
    skills_block: Mapping[str, Any],
) -> list[SkillWeaponSetBinding]:
    bindings: list[SkillWeaponSetBinding] = []
    for sg in skills_block.get("socketGroups") or ():
        if not isinstance(sg, Mapping) or not sg.get("enabled", True):
            continue
        active_nm = sg.get("mainActiveSkillName")
        if not active_nm:
            gems_raw = sg.get("gems") or ()
            active_nm = next(
                (
                    g.get("name")
                    for g in gems_raw
                    if isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport")
                ),
                None,
            )
        if not active_nm:
            continue
        ws_lbl = sg.get("weaponSet")
        if ws_lbl not in ("Set 1", "Set 2", "Both"):
            ws1_flag = sg.get("weaponSet1", True)
            ws2_flag = sg.get("weaponSet2", True)
            if ws1_flag and not ws2_flag:
                ws_lbl = "Set 1"
            elif ws2_flag and not ws1_flag:
                ws_lbl = "Set 2"
            else:
                ws_lbl = "Both"
        bindings.append(
            SkillWeaponSetBinding(
                group_index=int(sg.get("index") or 0),
                skill_name=str(active_nm),
                weapon_set=ws_lbl,
                weapon_set_locked=bool(sg.get("weaponSetLocked")),
                slot=str(sg["slot"]) if sg.get("slot") else None,
                source_item_name=str(sg["sourceItemName"]) if sg.get("sourceItemName") else None,
                include_in_full_dps=bool(sg.get("includeInFullDPS")),
            )
        )
    return bindings


def _classify_skill_roles(
    bindings: Sequence[SkillWeaponSetBinding],
    fallback_active_skills: Sequence[str],
    main_skill: str | None,
) -> dict[str, list[str]]:
    roles: dict[str, list[str]] = {
        "curse_mark": [],
        "utility_setup": [],
        "boss_burst": [],
        "mobility": [],
        "persistent": [],
        "primary_clear": [],
    }
    names = list(dict.fromkeys([b.skill_name for b in bindings] + list(fallback_active_skills)))
    for nm in names:
        low = nm.lower()
        if any(h in low for h in _CURSE_MARK_HINTS):
            roles["curse_mark"].append(nm)
        elif any(h in low for h in _MOBILITY_HINTS):
            roles["mobility"].append(nm)
        elif any(h in low for h in _UTILITY_SETUP_HINTS):
            roles["utility_setup"].append(nm)
        elif any(h in low for h in _BOSS_BURST_HINTS):
            roles["boss_burst"].append(nm)
        elif any(h in low for h in _PERSISTENT_BUFF_HINTS):
            roles["persistent"].append(nm)
        else:
            roles["primary_clear"].append(nm)

    if (
        main_skill
        and main_skill not in roles["primary_clear"]
        and main_skill not in roles["boss_burst"]
    ):
        roles["primary_clear"].insert(0, main_skill)
    return roles


def analyze_weapon_set_tree(
    service: BuildService,
    slot: str = "main",
    *,
    tree_path: Path | str | None = None,
) -> WeaponSetTreeReport:
    """Audit PoE2 0.5.5 Weapon Set 1 vs Weapon Set 2 passive split, skill bindings, and capacity."""
    summary = service.bridge.call(
        "get_build_summary",
        {"slot": slot, "includeItemRaw": False, "includeWeaponSwap": True},
    )
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    tree = summary.get("tree") or {}
    skills = summary.get("skills") or {}
    items = summary.get("items") or ()
    weapon_swap = summary.get("weaponSwap") or {}
    tree_graph = load_passive_tree_graph(tree_path)

    # Extract explicit WS1 / WS2 node records from `tree`
    ws1_map: dict[int, WeaponSetNodeInfo] = {}
    ws2_map: dict[int, WeaponSetNodeInfo] = {}

    def _register_ws_node(
        nid: int,
        ws_num: Literal[1, 2],
        name: str = "",
        ntype: str = "Normal",
        node_stats: Sequence[str] = (),
    ) -> None:
        info = tree_graph.nodes.get(nid) if tree_graph is not None else None
        resolved_name = name or (info.name if info is not None else f"Node {nid}")
        resolved_type = ntype if ntype != "Normal" or info is None else info.node_type
        resolved_stats = (
            list(node_stats) if node_stats else (list(info.stats) if info is not None else [])
        )
        rec = WeaponSetNodeInfo(
            node_id=nid,
            name=resolved_name,
            node_type=resolved_type,
            weapon_set=ws_num,
            stats=resolved_stats,
        )
        if ws_num == 1:
            ws1_map[nid] = rec
        else:
            ws2_map[nid] = rec

    for bucket_key, default_type in (
        ("nodes", "Normal"),
        ("notables", "Notable"),
        ("keystones", "Keystone"),
    ):
        for entry in tree.get(bucket_key) or ():
            if not isinstance(entry, Mapping) or entry.get("id") is None:
                continue
            ws_val = int(entry.get("weaponSet") or 0)
            if ws_val in (1, 2):
                _register_ws_node(
                    int(entry["id"]),
                    1 if ws_val == 1 else 2,
                    name=str(entry.get("name") or ""),
                    ntype=str(entry.get("type") or default_type),
                    node_stats=[str(s) for s in (entry.get("stats") or ()) if s],
                )

    for nid in tree.get("weaponSet1NodeIds") or ():
        if int(nid) not in ws1_map:
            _register_ws_node(int(nid), 1)
    for nid in tree.get("weaponSet2NodeIds") or ():
        if int(nid) not in ws2_map:
            _register_ws_node(int(nid), 2)

    ws1_items: list[str] = []
    ws2_items: list[str] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        eq_slot = str(it.get("slot") or "")
        label = str(it.get("name") or it.get("baseName") or eq_slot).strip()
        if eq_slot in ("Weapon 1", "Weapon 2") and label:
            ws1_items.append(f"{eq_slot}: {label}")
        elif eq_slot in ("Weapon 1 Swap", "Weapon 2 Swap") and label:
            ws2_items.append(f"{eq_slot}: {label}")

    ws1_reported = int(weapon_swap.get("weaponSet1Passives") or tree.get("weaponSet1Passives") or 0)
    ws2_reported = int(weapon_swap.get("weaponSet2Passives") or tree.get("weaponSet2Passives") or 0)

    skill_bindings = _extract_skill_weapon_set_bindings(skills)

    # Enrich from `audit_build` only if `weaponSwap` was absent on a build with swap weapons
    warnings: list[str] = []
    if not weapon_swap and ws2_items:
        try:
            audit = service.audit_build(slot=slot, apply_dewater=False)
            if audit.weapon_swap_audit is not None:
                ws1_reported = max(ws1_reported, audit.weapon_swap_audit.weapon_set1_passives)
                ws2_reported = max(ws2_reported, audit.weapon_swap_audit.weapon_set2_passives)
                warnings.extend(audit.weapon_swap_audit.swap_warnings)
            if not skill_bindings and audit.skill_weapon_sets:
                skill_bindings = list(audit.skill_weapon_sets)
        except Exception:
            pass

    ws1_points_used = max(ws1_reported, len(ws1_map))
    ws2_points_used = max(ws2_reported, len(ws2_map))
    ws1_unused = max(0, MAX_WEAPON_SET_POINTS - ws1_points_used)
    ws2_unused = max(0, MAX_WEAPON_SET_POINTS - ws2_points_used)
    unused_capacity = max(0, MAX_WEAPON_SET_POINTS - max(ws1_points_used, ws2_points_used))

    ws1_skills = [b.skill_name for b in skill_bindings if b.weapon_set == "Set 1"]
    ws2_skills = [b.skill_name for b in skill_bindings if b.weapon_set == "Set 2"]
    shared_skills = [b.skill_name for b in skill_bindings if b.weapon_set == "Both"]

    # Check alternate-set safety traps if `weaponSwap.alternateStats` is available
    alt_raw = weapon_swap.get("alternateStats")
    if isinstance(alt_raw, Mapping) and alt_raw:
        alt_stats = _to_build_stats(
            alt_raw,
            character=summary.get("character"),
            skills=skills,
            tree=tree,
        )
        if not alt_stats.attributes_met:
            warnings.append(
                f"Alternate Weapon Set fails attribute requirements "
                f"(Str {alt_stats.str_total}/{alt_stats.req_str}, "
                f"Dex {alt_stats.dex_total}/{alt_stats.req_dex}, "
                f"Int {alt_stats.int_total}/{alt_stats.req_int}) — swapping can disable gear/gems."
            )
        if alt_stats.spirit_calculated and alt_stats.spirit_unreserved < 0:
            warnings.append(
                f"Alternate Weapon Set over-reserves Spirit ({alt_stats.spirit_unreserved:+d} "
                "free) — unbind non-essential persistent buffs from Set 2."
            )
        if stats.total_ehp > 0:
            ehp_drop = (stats.total_ehp - alt_stats.total_ehp) / stats.total_ehp * 100.0
            if ehp_drop >= 20.0:
                warnings.append(
                    f"Swapping weapon sets drops TotalEHP by -{ehp_drop:.1f}% "
                    f"({stats.total_ehp:,.0f} -> {alt_stats.total_ehp:,.0f})."
                )

    if unused_capacity > 0:
        warnings.append(
            f"{unused_capacity}/{MAX_WEAPON_SET_POINTS} Weapon Set Passive Points are unused "
            "(PoE2 0.5.5 grants 24 independent WS1/WS2 passive points with 0ms instant swaps)."
        )
    if ws1_points_used != ws2_points_used and (ws1_points_used > 0 or ws2_points_used > 0):
        low_set = "Set 2" if ws2_points_used < ws1_points_used else "Set 1"
        diff_pts = abs(ws1_points_used - ws2_points_used)
        warnings.append(
            f"Asymmetric Weapon Set allocation (WS1={ws1_points_used}, WS2={ws2_points_used}): "
            f"{low_set} leaves {diff_pts} paired swap point(s) unspent."
        )
    if (
        (ws1_points_used > 0 or ws2_points_used > 0 or ws2_items)
        and not ws1_skills
        and not ws2_skills
    ):
        warnings.append(
            "All active skills are currently bound to 'Both' — lock clear skills to Set 1 and "
            "debuff/boss/mobility skills to Set 2 so PoE2 auto-swaps on cast."
        )

    # Concrete split recommendations grounded in the build's actual skills
    roles = _classify_skill_roles(skill_bindings, stats.active_skills, stats.main_skill)
    recommendations: list[WeaponSetSplitRecommendation] = []

    clear_skills = roles["primary_clear"] or ([stats.main_skill] if stats.main_skill else [])
    if clear_skills:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="clear_and_mapping",
                target_weapon_set="Set 1",
                skills=clear_skills[:4],
                suggested_passive_focus=[
                    "Area of Effect / Projectile Speed / Chain / Fork / Pierce",
                    "Attack or Cast Speed & Movement Speed",
                    "On-kill recovery / clear-speed damage clusters",
                ],
                rationale=(
                    f"Lock primary clear skill(s) ({', '.join(clear_skills[:3])}) to Weapon Set 1 "
                    "so mapping stays on your fastest clear/AoE passive branch."
                ),
            )
        )

    if roles["curse_mark"]:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="curse_and_mark_debuff",
                target_weapon_set="Set 2",
                skills=roles["curse_mark"][:4],
                suggested_passive_focus=[
                    "Curse Magnitude / Increased Effect of Curses & Marks",
                    "Curse Area of Effect & Reduced Activation Delay",
                    "Skill Effect Duration",
                ],
                rationale=(
                    f"Bind {', '.join(roles['curse_mark'][:3])} exclusively to Weapon Set 2: "
                    "casting auto-swaps in 0ms to snapshot full Curse/Mark Magnitude & Duration "
                    "passives, then immediately swaps back to Set 1 on your next primary cast."
                ),
            )
        )

    if roles["utility_setup"]:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="exposure_shock_setup",
                target_weapon_set="Set 2",
                skills=roles["utility_setup"][:4],
                suggested_passive_focus=[
                    "Increased Magnitude of Shock / Exposure / Ailments",
                    "Skill Effect Duration & Area of Effect",
                    "Warcry / Offering Buff Effect & Cooldown Recovery",
                ],
                rationale=(
                    f"Bind setup/debuff skill(s) ({', '.join(roles['utility_setup'][:3])}) to "
                    "Weapon Set 2 to scale Exposure, Shock Magnitude, or Duration with up to 24 "
                    "dedicated points without diluting Set 1 main-skill DPS nodes."
                ),
            )
        )

    if roles["boss_burst"]:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="single_target_boss_burst",
                target_weapon_set="Set 2",
                skills=roles["boss_burst"][:4],
                suggested_passive_focus=[
                    "Critical Damage Bonus & Elemental/Armour Penetration",
                    "Damage vs Rare & Unique Enemies / Boss Burst clusters",
                    "Energy Shield Recharge / Block / Single-target defensive layers",
                ],
                rationale=(
                    f"Bind single-target finisher(s) ({', '.join(roles['boss_burst'][:3])}) to "
                    "Weapon Set 2 with pure boss-DPS / penetration passives instead of clear AoE."
                ),
            )
        )

    if roles["mobility"] or not ws2_items:
        mob_skills = roles["mobility"] or ["Blink / Shield Charge (optional Set 2 utility)"]
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="mobility_and_defensive_swap",
                target_weapon_set="Set 2",
                skills=mob_skills[:3],
                suggested_passive_focus=[
                    "Cooldown Recovery Rate (for Blink / travel skills)",
                    "Block Chance / Shield Defences / Movement Speed",
                ],
                rationale=(
                    "Use Weapon Set 2 with a Block Shield / Cooldown-Recovery offhand and travel "
                    f"skill ({', '.join(mob_skills[:2])}) for instant defensive/mobility swaps."
                ),
            )
        )

    return WeaponSetTreeReport(
        patch=POE2_PATCH,
        slot=slot,
        class_name=stats.class_name,
        ascendancy_name=stats.ascendancy_name,
        character_level=stats.level,
        active_weapon_set=int(weapon_swap.get("activeSet") or stats.weapon_set or 1),
        ws1_points_used=ws1_points_used,
        ws2_points_used=ws2_points_used,
        max_weapon_set_points=MAX_WEAPON_SET_POINTS,
        unused_weapon_set_capacity=unused_capacity,
        ws1_unused_points=ws1_unused,
        ws2_unused_points=ws2_unused,
        equipped_ws1_weapons=ws1_items,
        equipped_ws2_weapons=ws2_items,
        ws1_nodes=sorted(ws1_map.values(), key=lambda x: x.node_id),
        ws2_nodes=sorted(ws2_map.values(), key=lambda x: x.node_id),
        skill_weapon_sets=skill_bindings,
        ws1_skills=ws1_skills,
        ws2_skills=ws2_skills,
        shared_skills=shared_skills,
        recommendations=recommendations,
        warnings=warnings,
    )


def run_tree_tool(
    service: BuildService,
    mode: TreeToolMode = "rank-wheels",
    *,
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    tree_path: Path | str | None = None,
) -> PassiveWheelReport | PassivePruneReport | WeaponSetTreeReport:
    """Unified entrypoint for CLI (`poe2 pob tree`) and MCP (`poe2_pob_tree`)."""
    norm_mode = mode.strip().lower().replace("_", "-")
    if norm_mode == "rank-wheels":
        return rank_passive_wheels(
            service,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            tree_path=tree_path,
        )
    if norm_mode == "prune":
        return prune_passive_nodes(
            service,
            slot=slot,
            stat=stat,
            top_n=top_n,
            max_evals=max_evals,
            tree_path=tree_path,
        )
    if norm_mode == "weapon-set":
        return analyze_weapon_set_tree(
            service,
            slot=slot,
            tree_path=tree_path,
        )
    raise ValueError(
        f"Unsupported tree tool mode {mode!r}; expected 'rank-wheels', 'prune', or 'weapon-set'."
    )


__all__ = [
    "MAX_WEAPON_SET_POINTS",
    "PassivePruneCandidate",
    "PassivePruneReport",
    "PassiveTreeGraph",
    "PassiveWheelCandidate",
    "PassiveWheelReport",
    "TreeToolMode",
    "WeaponSetNodeInfo",
    "WeaponSetSplitRecommendation",
    "WeaponSetTreeReport",
    "analyze_weapon_set_tree",
    "load_passive_tree_graph",
    "prune_passive_nodes",
    "rank_passive_wheels",
    "run_tree_tool",
]
