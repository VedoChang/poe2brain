# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Clean-room PoE2 0.5.5 Passive Tree Wheel Ranking, Leaf Pruning & Weapon Set Audit."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.tree import PassiveTree, try_load_passive_tree
from poe2brain.models.builds import GoldRespecEstimate, SkillWeaponSetBinding
from poe2brain.models.common import Poe2Model
from poe2brain.pob.optimizer import PassiveNodeUpgrade
from poe2brain.pob.stats import _to_build_stats
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

MAX_WEAPON_SET_POINTS: int = 24
TreeToolMode = Literal["rank-wheels", "prune", "weapon-set"]
SkillRole = Literal[
    "curse_mark",
    "mobility",
    "utility_setup",
    "boss_burst",
    "persistent",
    "primary_clear",
]

# GGG PoE2 SkillType taxonomy buckets read from SQLite `skill_mechanics.skill_types_json`
_CURSE_MARK_SKILL_TYPES: frozenset[str] = frozenset({"AppliesCurse", "Mark", "IsBlasphemy"})
_MOBILITY_SKILL_TYPES: frozenset[str] = frozenset(
    {"Travel", "DodgeReplacement", "Movement", "Jumping"}
)
_PERSISTENT_SKILL_TYPES: frozenset[str] = frozenset(
    {
        "Persistent",
        "HasReservation",
        "OngoingSkill",
        "Aura",
        "Herald",
        "Meta",
        "Banner",
        "ReserveInAllSets",
    }
)
_UTILITY_SKILL_TYPES: frozenset[str] = frozenset(
    {
        "Warcry",
        "Offering",
        "SummonsTotem",
        "Orb",
        "Wall",
        "Grenade",
        "EmpowersOtherSkill",
        "ModifiesNextSkill",
        "GeneratesInfusion",
        "GeneratesRemnants",
        "CreatesGroundEffect",
        "CreatesGroundRune",
        "Hazard",
    }
)
_BOSS_BURST_SKILL_TYPES: frozenset[str] = frozenset(
    {
        "HasUsageCondition",
        "ComboStacking",
        "PerfectTiming",
        "Detonator",
        "ConsumesFullyBrokenArmour",
    }
)
# Minimal fallback ONLY for legacy/removed skills absent from SQLite `skill_mechanics`
_LEGACY_CURSE_NAMES: frozenset[str] = frozenset({"conductivity", "flammability", "hypothermia"})


@cache
def _load_skill_role_metadata(
    resolved_db_path: str | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, tuple[frozenset[str], frozenset[str]]]]:
    """Cache player-preferred `skill_mechanics` and live `gems` metadata from SQLite."""
    sm_by_name: dict[str, tuple[int, dict[str, Any]]] = {}
    gem_by_name: dict[str, tuple[set[str], set[str]]] = {}
    try:
        with GamedataDB(db_path=resolved_db_path, auto_sync=False) as db:
            for row in db.query_all(
                "SELECT skill_id, name, cast_time, cooldown, spirit_res_l1, spirit_res_l20, "
                "skill_types_json, stat_sets_json FROM skill_mechanics"
            ):
                key = str(row["name"] or "").strip().lower()
                if not key:
                    continue
                sid = str(row["skill_id"] or "")
                # Prefer canonical Player skills over monster/minion variants sharing a name
                priority = (
                    0
                    if sid.endswith("Player")
                    else (2 if any(w in sid for w in ("Monster", "Minion", "Boss")) else 1)
                )
                prev = sm_by_name.get(key)
                if prev is not None and prev[0] <= priority:
                    continue
                raw_types = json.loads(str(row["skill_types_json"] or "[]"))
                raw_sets = json.loads(str(row["stat_sets_json"] or "[]"))
                stat_keys = frozenset(
                    str(st)
                    for s in raw_sets
                    if isinstance(s, Mapping)
                    for st in (s.get("stats") or ())
                )
                sm_by_name[key] = (
                    priority,
                    {
                        "cast_time": (
                            float(row["cast_time"]) if row["cast_time"] is not None else 0.0
                        ),
                        "cooldown": float(row["cooldown"]) if row["cooldown"] is not None else None,
                        "has_spirit": (row["spirit_res_l1"] or 0) > 0
                        or (row["spirit_res_l20"] or 0) > 0,
                        "types": frozenset(str(t) for t in raw_types),
                        "stats": stat_keys,
                    },
                )
            for row in db.query_all(
                "SELECT name, gem_kind, tags_json FROM gems WHERE is_live_poe2 = 1"
            ):
                key = str(row["name"] or "").strip().lower()
                if not key:
                    continue
                kinds, tags = gem_by_name.setdefault(key, (set(), set()))
                if row["gem_kind"]:
                    kinds.add(str(row["gem_kind"]).lower())
                for t in json.loads(str(row["tags_json"] or "[]")):
                    tags.add(str(t).lower())
    except (FileNotFoundError, OSError, ValueError):
        return {}, {}

    return (
        {k: meta for k, (_prio, meta) in sm_by_name.items()},
        {k: (frozenset(kinds), frozenset(tags)) for k, (kinds, tags) in gem_by_name.items()},
    )


def classify_skill_role(
    skill_name: str,
    *,
    db_path: Path | str | None = None,
) -> SkillRole:
    """Classify a PoE2 skill's tactical weapon-set role using SQLite `skill_mechanics` metadata."""
    low = skill_name.strip().lower()
    if not low:
        return "primary_clear"
    resolved = str(Path(db_path).expanduser().resolve()) if db_path is not None else None
    sm_map, gem_map = _load_skill_role_metadata(resolved)
    sm = sm_map.get(low)
    gkinds, gtags = gem_map.get(low, (frozenset(), frozenset()))

    if sm is not None:
        types: frozenset[str] = sm["types"]
        stats: frozenset[str] = sm["stats"]
        if types & _CURSE_MARK_SKILL_TYPES:
            return "curse_mark"
        if types & _MOBILITY_SKILL_TYPES:
            return "mobility"
        if (types & _PERSISTENT_SKILL_TYPES) or sm["has_spirit"]:
            return "persistent"
        if (
            (types & _UTILITY_SKILL_TYPES)
            or (
                "Damage" not in types
                and "Attack" not in types
                and bool({"Buff", "Duration", "GainsStages", "DegenOnlySpellDamage"} & types)
            )
            or ("DegenOnlySpellDamage" in types and "Damage" not in types)
        ):
            return "utility_setup"
        if (
            (types & _BOSS_BURST_SKILL_TYPES)
            or ("Channel" in types and ("Attack" in types or "Damage" in types))
            or (
                sm["cooldown"] is not None
                and sm["cooldown"] >= 4.0
                and ("Damage" in types or "Attack" in types)
            )
            or (
                "base_skill_show_average_damage_instead_of_dps" in stats
                and sm["cast_time"] >= 1.0
            )
        ):
            return "boss_burst"
        return "primary_clear"

    # Secondary metadata from `gems` table when `skill_mechanics` has no matching row
    if gtags & {"curse", "mark"}:
        return "curse_mark"
    if gtags & {"travel", "movement"}:
        return "mobility"
    if (gkinds & {"spirit", "meta"}) or (
        gtags & {"persistent", "aura", "herald", "meta", "banner"}
    ):
        return "persistent"
    if gtags & {"warcry", "offering", "totem", "orb", "wall", "grenade", "hazard"}:
        return "utility_setup"

    # Minimal fallback ONLY when a skill has neither `skill_mechanics` nor `gems` tags
    if low in _LEGACY_CURSE_NAMES or "curse" in low or "mark" in low:
        return "curse_mark"
    if "warcry" in low or "totem" in low or "offering" in low:
        return "utility_setup"
    if "herald" in low or low.startswith(("cast on ", "skeletal ")):
        return "persistent"
    return "primary_clear"


def classify_skill_roles(
    skill_names: Sequence[str],
    *,
    main_skill: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, list[str]]:
    """Group PoE2 active skills into weapon-set roles backed by SQLite `skill_mechanics`."""
    roles: dict[str, list[str]] = {
        "curse_mark": [],
        "utility_setup": [],
        "boss_burst": [],
        "mobility": [],
        "persistent": [],
        "primary_clear": [],
    }
    for nm in dict.fromkeys(s for s in skill_names if s):
        role = classify_skill_role(nm, db_path=db_path)
        roles[role].append(nm)

    if (
        main_skill
        and main_skill not in roles["primary_clear"]
        and main_skill not in roles["boss_burst"]
    ):
        roles["primary_clear"].insert(0, main_skill)
    return roles


PassiveTreeGraph = PassiveTree


def load_passive_tree_graph(tree_path: Path | str | None = None) -> PassiveTree | None:
    """Load and mtime-cache the latest PoB2 `PassiveTree` undirected graph; `None` if absent."""
    return try_load_passive_tree(tree_path)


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
            "PoB2 TreeData unavailable locally — grouped notables using nearest "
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
        safe_nodes, excluded_articulation = tree_graph.safe_removable_nodes(
            main_alloc, class_start_ids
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
    names = list(dict.fromkeys([b.skill_name for b in bindings] + list(fallback_active_skills)))
    return classify_skill_roles(names, main_skill=main_skill)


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
    "SkillRole",
    "TreeToolMode",
    "WeaponSetNodeInfo",
    "WeaponSetSplitRecommendation",
    "WeaponSetTreeReport",
    "analyze_weapon_set_tree",
    "classify_skill_role",
    "classify_skill_roles",
    "load_passive_tree_graph",
    "prune_passive_nodes",
    "rank_passive_wheels",
    "run_tree_tool",
]
