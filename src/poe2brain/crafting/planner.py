# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import random
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting.pool import (
    AffixSide,
    BaseItemEntry,
    CraftingMod,
    CraftingState,
    LeverEntry,
    ModEntry,
    ModPoolEngine,
    OperatorKind,
    PoolCatalog,
    PoolEvalResult,
    TargetSpec,
    _norm_key,
    exact_three_choice_unveil_prob,
)
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.crafting import (
    CraftActionEval,
    CraftPlanResult,
    CraftPolicyStep,
    TradeVsCraftComparison,
)
from poe2brain.models.items import ItemRarity, ParsedItem

# Abstract MDP state tuple:
# (rarity_int, hit_mask, blocked_mask, P, S, has_desecrated, has_fractured,
#  locked_hit_mask, can_whittle_safely, no_tags)
# where rarity_int in {0: NORMAL, 1: MAGIC, 2: RARE}, and has_desecrated in
# {0: none, 1: desecrated_junk_prefix, 2: desecrated_junk_suffix, 3: desecrated_hit}.
MdpState = tuple[int, int, int, int, int, int, bool, int, bool, tuple[str, ...]]

_RARITY_TO_INT: dict[ItemRarity, int] = {
    ItemRarity.NORMAL: 0,
    ItemRarity.MAGIC: 1,
    ItemRarity.RARE: 2,
}
_INT_TO_RARITY: tuple[ItemRarity, ...] = (
    ItemRarity.NORMAL,
    ItemRarity.MAGIC,
    ItemRarity.RARE,
)

_TERM_ID = 0
_RESTART_ACTION = -1
_INF = float("inf")


@cache
def load_reference_crafting_prices() -> tuple[dict[str, float], dict[str, float]]:
    items: dict[str, float] = {}
    categories: dict[str, float] = {}
    with GamedataDB() as db:
        for row in db.query_all("SELECT key, kind, exalted FROM reference_crafting_prices"):
            target = categories if str(row["kind"]) == "category" else items
            target[str(row["key"])] = float(row["exalted"])
    return items, categories


def get_reference_crafting_prices() -> dict[str, float]:
    items, _ = load_reference_crafting_prices()
    return dict(items)


@dataclass(slots=True)
class PriceBook:
    prices_by_key: dict[str, float]
    category_floors_ex: dict[str, float]
    divine_rate_ex: float | None
    used_fallback: bool = False

    @classmethod
    def build(
        cls,
        currency_prices_ex: dict[str, float] | None = None,
        *,
        use_fallback_prices: bool = True,
    ) -> PriceBook:
        table: dict[str, float] = {}
        cat_floors: dict[str, float] = {}
        used_fb = False
        if use_fallback_prices:
            ref_items, ref_cats = load_reference_crafting_prices()
            for k, v in ref_items.items():
                if v > 0:
                    table[_norm_key(k)] = float(v)
            cat_floors = dict(ref_cats)
            used_fb = currency_prices_ex is None or len(currency_prices_ex) < 10

        if currency_prices_ex:
            for k, v in currency_prices_ex.items():
                if v is not None and float(v) > 0:
                    table[_norm_key(k)] = float(v)

        table.setdefault("exalted_orb", 1.0)
        table.setdefault("exalted", 1.0)
        div_rate = table.get("divine_orb") or table.get("divine")
        return cls(
            prices_by_key=table,
            category_floors_ex=cat_floors,
            divine_rate_ex=div_rate if (div_rate and div_rate > 0) else None,
            used_fallback=used_fb,
        )

    def price_of(self, lever: LeverEntry, *, use_category_fallback: bool = True) -> float | None:
        direct = self.prices_by_key.get(lever.lever_id) or self.prices_by_key.get(
            _norm_key(lever.name)
        )
        if direct is not None and direct > 0:
            return direct
        if not use_category_fallback or not self.category_floors_ex:
            return None

        if lever.category == "essence":
            if lever.name.startswith("Lesser "):
                return self.category_floors_ex.get("essence_lesser")
            if lever.name.startswith("Greater "):
                return self.category_floors_ex.get("essence_greater")
            return self.category_floors_ex.get("essence_normal")
        if lever.category in ("perfect_or_corrupted_essence", "alloy", "liquid_emotion"):
            return self.category_floors_ex.get(lever.category)
        return None

    def action_cost(
        self,
        lever: LeverEntry,
        omens: list[LeverEntry] | tuple[LeverEntry, ...],
        *,
        use_category_fallback: bool = True,
    ) -> float | None:
        base_p = self.price_of(lever, use_category_fallback=use_category_fallback)
        if base_p is None or base_p <= 0:
            return None
        total = base_p
        for om in omens:
            op = self.price_of(om, use_category_fallback=use_category_fallback)
            if op is None or op <= 0:
                return None
            total += op
        return total


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


@cache
def _shared_catalog() -> PoolCatalog:
    return PoolCatalog()


def _bone_family_for_base(base: BaseItemEntry) -> str | None:
    """Return SQLite-backed Desecration Bone family for `base` (kept for cross-module imports)."""
    return _shared_catalog().bone_family_for_base(base)


@dataclass(frozen=True, slots=True)
class MdpAction:
    action_idx: int
    lever: LeverEntry
    omens: tuple[LeverEntry, ...]
    kind: OperatorKind
    cost_ex: float
    floor: int
    side_con: AffixSide | None
    boss_con: str | None
    has_whittling: bool
    has_light: bool
    has_echoes: bool
    has_catalysing: bool
    has_greater_exalt: bool
    forced_mod: ModEntry | None
    forced_target_idx: int | None
    label: str
    lever_ids: tuple[str, ...]
    is_recovery: bool = False


@dataclass(slots=True)
class _PoolBucket:
    w_p: int
    w_s: int
    hit_w: tuple[int, ...]
    blk_w: tuple[int, ...]
    junk_p: int
    junk_s: int
    junk_p_lvls: tuple[tuple[int, int], ...]
    junk_s_lvls: tuple[tuple[int, int], ...]
    avg_junk_fam_w_p: float
    avg_junk_fam_w_s: float
    elig_p: tuple[tuple[ModEntry, int], ...]
    elig_s: tuple[tuple[ModEntry, int], ...]

    def low_junk_frac(self, is_prefix: bool, threshold_lvl: int) -> float:
        tot = self.junk_p if is_prefix else self.junk_s
        if tot <= 0:
            return 0.0
        lvls = self.junk_p_lvls if is_prefix else self.junk_s_lvls
        acc = 0
        for req_lvl, w in lvls:
            if req_lvl < threshold_lvl:
                acc += w
            else:
                break
        return acc / tot


@dataclass(slots=True)
class _StateTransitions:
    action_idx: int
    cost_ex: float
    # Pairs of (next_state_id, probability). next_state_id == -1 denotes penalty/brick fallback.
    outcomes: tuple[tuple[int, float], ...]
    extra_penalty_ex: float = 0.0


@dataclass(slots=True)
class MdpSolution:
    states: list[MdpState | None]
    state_to_id: dict[MdpState, int]
    actions: list[MdpAction]
    transitions: list[list[_StateTransitions]]
    values: list[float]
    alphas: list[float]
    betas: list[float]
    policy: list[int]  # action_idx, or _RESTART_ACTION (-1), or -2 (terminal/unreachable)
    restart_cost_ex: float
    normal_state_id: int | None
    init_state_id: int
    can_restart: bool
    specs: list[TargetSpec]
    full_hit_mask: int
    # Helper closures / metadata for exact concrete-state abstraction & Q*(s, a) queries
    solver: CraftingMdpSolver

    def value_of(self, state_id: int) -> float:
        return self.values[state_id]

    def action_for_state(self, abs_state: MdpState) -> MdpAction | None:
        sid = self.state_to_id.get(abs_state)
        if sid is None and abs_state[8]:
            sid = self.state_to_id.get(
                (
                    abs_state[0],
                    abs_state[1],
                    abs_state[2],
                    abs_state[3],
                    abs_state[4],
                    abs_state[5],
                    abs_state[6],
                    abs_state[7],
                    False,
                    abs_state[9],
                )
            )
        if sid is None or sid == _TERM_ID:
            return None
        act_idx = self.policy[sid]
        if act_idx < 0:
            return None
        return self.actions[act_idx]

    def q_value_for_action(
        self,
        state_id: int,
        lever_name: str,
        omens: Sequence[str],
    ) -> tuple[float, float, float] | None:
        """Return `(q_total_ex, miss_cost_ex, hit_prob)` for `(state_id, lever, omens)`."""
        key_om = tuple(omens)
        for tr in self.transitions[state_id]:
            act = self.actions[tr.action_idx]
            if act.lever.name == lever_name and tuple(o.name for o in act.omens) == key_om:
                return self._decompose_q(state_id, tr)
        return None

    def eval_single_action_q(
        self,
        state_id: int,
        lever: LeverEntry,
        omens: tuple[LeverEntry, ...],
        cost_ex: float,
    ) -> tuple[float, float, float] | None:
        """Compute exact Bellman `(q_total_ex, miss_cost_ex, hit_prob)` for any legal action."""
        existing = self.q_value_for_action(state_id, lever.name, [o.name for o in omens])
        if existing is not None:
            return existing
        st = self.states[state_id]
        if st is None:
            return None
        spec = self.solver.engine.kernel.operator_for(lever)
        if spec is None:
            return None
        flags = self.solver.engine.kernel.parse_omen_flags(omens)
        forced_mod: ModEntry | None = None
        forced_ti: int | None = None
        if spec.is_deterministic_forced:
            forced_mod = self.solver.engine._lookup_forced_mod_entry(self.solver.base, lever)
            if forced_mod is not None:
                for ti, tsp in enumerate(self.specs):
                    if forced_mod.mod_id in tsp.matching_mod_ids:
                        forced_ti = ti
                        break
        tmp_act = MdpAction(
            action_idx=-1,
            lever=lever,
            omens=omens,
            kind=spec.kind,
            cost_ex=cost_ex,
            floor=spec.min_mod_level,
            side_con=flags.side_con,
            boss_con=flags.boss_con,
            has_whittling=flags.has_whittling,
            has_light=flags.has_light,
            has_echoes=flags.has_echoes,
            has_catalysing=flags.has_catalysing,
            has_greater_exalt=flags.has_greater_exalt,
            forced_mod=forced_mod,
            forced_target_idx=forced_ti,
            label=lever.name,
            lever_ids=(lever.lever_id, *(o.lever_id for o in omens)),
        )
        expanded = self.solver._expand_action(st, tmp_act)
        if expanded is None:
            return None
        raw_outcomes, extra_pen = expanded
        if not raw_outcomes:
            return None

        cur_hit = st[1]
        q_total = cost_ex + extra_pen
        p_hit = 0.0
        miss_ev = extra_pen
        for nxt_st, prob in raw_outcomes:
            if prob <= 0.0:
                continue
            if nxt_st[1] == self.full_hit_mask:
                p_hit += prob
                continue
            nid = self.state_to_id.get(nxt_st)
            if nid is None and nxt_st[8]:
                nid = self.state_to_id.get(
                    (
                        nxt_st[0],
                        nxt_st[1],
                        nxt_st[2],
                        nxt_st[3],
                        nxt_st[4],
                        nxt_st[5],
                        nxt_st[6],
                        nxt_st[7],
                        False,
                        nxt_st[9],
                    )
                )
            v_nxt = self.values[nid] if nid is not None else self.restart_cost_ex
            if not math.isfinite(v_nxt):
                return None
            q_total += prob * v_nxt
            if nxt_st[1].bit_count() > cur_hit.bit_count():
                p_hit += prob
            else:
                miss_ev += prob * v_nxt
        return q_total, miss_ev, p_hit

    def _decompose_q(self, state_id: int, tr: _StateTransitions) -> tuple[float, float, float]:
        cur_state = self.states[state_id]
        cur_hit_cnt = cur_state[1].bit_count() if cur_state is not None else 0
        q_total = tr.cost_ex + tr.extra_penalty_ex
        p_hit = 0.0
        miss_ev = tr.extra_penalty_ex
        for nxt_id, prob in tr.outcomes:
            v_nxt = self.values[nxt_id]
            q_total += prob * v_nxt
            if nxt_id == _TERM_ID:
                p_hit += prob
            else:
                nxt_st = self.states[nxt_id]
                nxt_hit_cnt = nxt_st[1].bit_count() if nxt_st is not None else 0
                if nxt_hit_cnt > cur_hit_cnt:
                    p_hit += prob
                else:
                    miss_ev += prob * v_nxt
        return q_total, miss_ev, p_hit


def _solve_sparse_linear(
    n: int,
    rows: list[list[tuple[int, float]]],
    b_a: list[float],
    b_b: list[float] | None = None,
) -> tuple[list[float], list[float]]:
    """Exact sparse-row Gaussian elimination with partial pivoting for SCC linear systems."""
    # Represent each row as a dense list (size n) but track nonzero columns during elimination
    mat: list[list[float]] = [[0.0] * n for _ in range(n)]
    for i, entries in enumerate(rows):
        row_i = mat[i]
        for j, val in entries:
            row_i[j] += val
    ra = b_a[:]
    rb = b_b[:] if b_b is not None else None

    # Track nonzero column indices for fast sparse elimination
    for col in range(n):
        piv = col
        max_v = abs(mat[col][col])
        for r in range(col + 1, n):
            av = abs(mat[r][col])
            if av > max_v:
                max_v = av
                piv = r
        if max_v <= 1e-15:
            continue
        if piv != col:
            mat[col], mat[piv] = mat[piv], mat[col]
            ra[col], ra[piv] = ra[piv], ra[col]
            if rb is not None:
                rb[col], rb[piv] = rb[piv], rb[col]
        row_c = mat[col]
        inv_d = 1.0 / row_c[col]
        nz_cols = [c for c in range(col + 1, n) if row_c[c] != 0.0]
        rc_a = ra[col]
        rc_b = rb[col] if rb is not None else 0.0
        for r in range(col + 1, n):
            row_r = mat[r]
            v_rc = row_r[col]
            if v_rc == 0.0:
                continue
            factor = v_rc * inv_d
            row_r[col] = 0.0
            for c in nz_cols:
                row_r[c] -= factor * row_c[c]
            ra[r] -= factor * rc_a
            if rb is not None:
                rb[r] -= factor * rc_b

    xa = [0.0] * n
    xb = [0.0] * n
    for r in range(n - 1, -1, -1):
        row_r = mat[r]
        diag = row_r[r]
        if abs(diag) <= 1e-15:
            continue
        sa = ra[r]
        sb = rb[r] if rb is not None else 0.0
        for c in range(r + 1, n):
            v = row_r[c]
            if v != 0.0:
                sa -= v * xa[c]
                if rb is not None:
                    sb -= v * xb[c]
        inv_d = 1.0 / diag
        xa[r] = sa * inv_d
        if rb is not None:
            xb[r] = sb * inv_d
    return xa, xb


def _tarjan_sccs(
    n_nodes: int,
    adj: list[list[int]],
) -> list[list[int]]:
    """Iterative Tarjan SCC over nodes `1..n_nodes-1` in reverse topological order."""
    index_counter = 0
    indices = [-1] * n_nodes
    lowlink = [0] * n_nodes
    on_stack = [False] * n_nodes
    stack: list[int] = []
    sccs: list[list[int]] = []

    for start in range(1, n_nodes):
        if indices[start] != -1:
            continue
        call_stack: list[tuple[int, int]] = [(start, 0)]
        indices[start] = lowlink[start] = index_counter
        index_counter += 1
        stack.append(start)
        on_stack[start] = True

        while call_stack:
            v, edge_i = call_stack[-1]
            nbrs = adj[v]
            if edge_i < len(nbrs):
                call_stack[-1] = (v, edge_i + 1)
                w = nbrs[edge_i]
                if w == 0:
                    continue
                if indices[w] == -1:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack[w] = True
                    call_stack.append((w, 0))
                elif on_stack[w]:
                    if indices[w] < lowlink[v]:
                        lowlink[v] = indices[w]
            else:
                call_stack.pop()
                if lowlink[v] == indices[v]:
                    comp: list[int] = []
                    while True:
                        w = stack.pop()
                        on_stack[w] = False
                        comp.append(w)
                        if w == v:
                            break
                    sccs.append(comp)
                if call_stack:
                    parent = call_stack[-1][0]
                    if lowlink[v] < lowlink[parent]:
                        lowlink[parent] = lowlink[v]
    return sccs


class CraftingMdpSolver:
    """Exact Howard Policy Iteration Bellman MDP solver over compact PoE2 crafting states."""

    def __init__(
        self,
        engine: ModPoolEngine,
        base: BaseItemEntry,
        ilvl: int,
        specs: list[TargetSpec],
        price_book: PriceBook,
        base_cost_ex: float,
        *,
        can_restart: bool,
        use_fallback_prices: bool,
        init_state: CraftingState,
        extra_protected_mods: Sequence[CraftingMod] = (),
        extra_protected_penalty_ex: float = 0.0,
    ) -> None:
        self.engine = engine
        self.base = base
        self.ilvl = ilvl
        self.specs = list(specs)
        self.k = len(specs)
        self.full_hit_mask = (1 << self.k) - 1
        self.price_book = price_book
        self.base_cost_ex = base_cost_ex
        self.can_restart = can_restart
        self.use_fallback_prices = use_fallback_prices
        self.init_state = init_state
        self.max_p = base.max_prefixes
        self.max_s = base.max_suffixes
        self.use_catalyst = bool(init_state.quality > 0 and init_state.catalyst_tag)
        self.catalyst_tag = init_state.catalyst_tag
        self.quality = init_state.quality

        # Per-spec metadata
        self.spec_is_prefix: tuple[bool, ...] = tuple(
            sp.affix_side == AffixSide.PREFIX for sp in specs
        )
        self.spec_fams: tuple[str, ...] = tuple(sp.family_id for sp in specs)
        self.spec_ids: tuple[frozenset[str], ...] = tuple(sp.matching_mod_ids for sp in specs)
        self.spec_adds_no_tags: tuple[tuple[str, ...], ...] = tuple(
            tuple(sorted(t for t in sp.matching_entries[0].adds_tags if t.startswith("no_")))
            if sp.matching_entries
            else ()
            for sp in specs
        )

        # Hit required levels (prefer concrete level if already present on init_state)
        hit_lvls: list[int] = []
        for sp in specs:
            concrete = [
                m.required_level for m in init_state.mods if m.mod_id in sp.matching_mod_ids
            ]
            if concrete:
                hit_lvls.append(min(concrete))
            elif sp.matching_entries:
                hit_lvls.append(min(e.required_level for e in sp.matching_entries))
            else:
                hit_lvls.append(1)
        self.spec_hit_req_lvls: tuple[int, ...] = tuple(hit_lvls)

        # Fixed non-target fractured mods & implicit protected non-target mods on starting_state
        all_spec_ids = {mid for sp in specs for mid in sp.matching_mod_ids}
        self.fixed_frac_junk_p = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_spec_ids and m.affix_side == AffixSide.PREFIX
        )
        self.fixed_frac_junk_s = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_spec_ids and m.affix_side == AffixSide.SUFFIX
        )
        self.fixed_extra_fams: frozenset[str] = frozenset(
            f
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_spec_ids
            for f in m.families
        ) | frozenset(f for m in extra_protected_mods for f in m.families)

        self.imp_prot_p = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.PREFIX
        )
        self.imp_prot_s = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.SUFFIX
        )
        self.imp_min_lvl = min((m.required_level for m in extra_protected_mods), default=999)
        self.imp_penalty_ex = extra_protected_penalty_ex

        base_no = {t for t in base.tags if t.startswith("no_")}
        for m in init_state.mods:
            if m.fractured and m.mod_id not in all_spec_ids:
                base_no.update(t for t in m.adds_tags if t.startswith("no_"))
        self.base_no_tags: tuple[str, ...] = tuple(sorted(base_no))

        self._no_tags_cache: dict[int, tuple[str, ...]] = {}
        self._pool_cache: dict[tuple[Any, ...], _PoolBucket] = {}
        self._single_draw_cache: dict[tuple[Any, ...], list[tuple[MdpState, float]]] = {}
        self._alchemy_cache: dict[AffixSide | None, list[tuple[MdpState, float]]] = {}
        self._unveil_cache: dict[
            tuple[Any, ...], tuple[float, list[tuple[int, float]], float, float]
        ] = {}

        # Precompute which targets have non-target blocking tiers in the normal pool
        self.has_blocking_tiers: list[bool] = [False] * self.k
        normal_mods = engine.get_mod_tiers(base.poe2db_slug, "normal")
        for i, sp in enumerate(specs):
            for m in normal_mods:
                if (
                    m.required_level <= ilvl
                    and m.weight > 0
                    and m.family_id == sp.family_id
                    and m.mod_id not in sp.matching_mod_ids
                ):
                    self.has_blocking_tiers[i] = True
                    break

        self.actions: list[MdpAction] = self._compile_actions()
        self._has_perf_ess: bool = any(
            a.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY for a in self.actions
        )
        self._prefix_target_mask: int = sum(
            (1 << i) for i in range(self.k) if self.spec_is_prefix[i]
        )
        self._suffix_target_mask: int = sum(
            (1 << i) for i in range(self.k) if not self.spec_is_prefix[i]
        )
        self._actions_normal: list[MdpAction] = [
            a for a in self.actions if a.kind in (OperatorKind.TRANSMUTE, OperatorKind.ALCHEMY)
        ]
        self._actions_magic: list[MdpAction] = [
            a
            for a in self.actions
            if (
                a.kind
                in (
                    OperatorKind.AUGMENT,
                    OperatorKind.REGAL,
                    OperatorKind.REGULAR_ESSENCE,
                    OperatorKind.ALCHEMY,
                )
                or (a.kind == OperatorKind.ANNUL and not a.has_light and a.side_con is None)
            )
        ]
        self._actions_rare_exalt: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.EXALT
        ]
        self._actions_rare_chaos: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.CHAOS
        ]
        self._actions_rare_annul: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.ANNUL
        ]
        self._actions_rare_perf: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
        ]
        self._actions_rare_frac: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.FRACTURE
        ]
        self._actions_rare_bone: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.DESECRATION_BONE
        ]

    def _no_tags_for_hit_mask(self, hit_mask: int) -> tuple[str, ...]:
        cached = self._no_tags_cache.get(hit_mask)
        if cached is not None:
            return cached
        tags = set(self.base_no_tags)
        for i in range(self.k):
            if hit_mask & (1 << i):
                tags.update(self.spec_adds_no_tags[i])
        res = tuple(sorted(tags))
        self._no_tags_cache[hit_mask] = res
        return res

    def _min_hit_req_lvl(self, hit_mask: int, locked_hit_mask: int) -> int:
        lvls = [
            self.spec_hit_req_lvls[i]
            for i in range(self.k)
            if (hit_mask & (1 << i)) and not (locked_hit_mask & (1 << i))
        ]
        if self.imp_prot_p + self.imp_prot_s > 0:
            lvls.append(self.imp_min_lvl)
        return min(lvls) if lvls else 999

    def abstract_state(self, state: CraftingState) -> MdpState:
        hit_mask = 0
        blocked_mask = 0
        locked_hit_mask = 0
        for i, sp in enumerate(self.specs):
            if sp.is_satisfied_by(state):
                hit_mask |= 1 << i
                if any(m.fractured and m.mod_id in sp.matching_mod_ids for m in state.mods):
                    locked_hit_mask |= 1 << i
            elif sp.is_family_blocked_by_junk(state):
                blocked_mask |= 1 << i

        all_hit_ids = {mid for sp in self.specs for mid in sp.matching_mod_ids}
        if not state.has_desecrated:
            desec_flag = 0
        else:
            junk_desec = [
                m
                for m in state.mods
                if m.is_desecrated and not m.fractured and m.mod_id not in all_hit_ids
            ]
            if junk_desec:
                desec_flag = 1 if junk_desec[0].affix_side == AffixSide.PREFIX else 2
            else:
                desec_flag = 3

        rarity_int = _RARITY_TO_INT.get(state.rarity, 2)
        min_junk_lvl = min(
            (
                m.required_level
                for m in state.mods
                if not m.fractured
                and m.mod_id not in all_hit_ids
                and (
                    self.imp_prot_p + self.imp_prot_s == 0
                    or not (m.display_tier <= 3 or m.is_desecrated)
                )
            ),
            default=999,
        )
        min_hit_lvl = min(
            (
                m.required_level
                for m in state.mods
                if not m.fractured
                and (
                    m.mod_id in all_hit_ids
                    or (
                        self.imp_prot_p + self.imp_prot_s > 0
                        and (m.display_tier <= 3 or m.is_desecrated)
                    )
                )
            ),
            default=999,
        )
        can_whittle = rarity_int == 2 and min_junk_lvl < min_hit_lvl and min_hit_lvl < 999
        no_tags = self._no_tags_for_hit_mask(hit_mask)
        return (
            rarity_int,
            hit_mask,
            blocked_mask,
            state.prefix_count,
            state.suffix_count,
            desec_flag,
            state.has_fractured,
            locked_hit_mask,
            can_whittle,
            no_tags,
        )

    def _canonicalize_whittle(
        self,
        rarity_int: int,
        hit_mask: int,
        blocked_mask: int,
        p_cnt: int,
        s_cnt: int,
        has_fractured: bool,
        locked_hit_mask: int,
        can_whittle: bool,
    ) -> bool:
        if rarity_int != 2 or not can_whittle:
            return False
        unfrac_hits = (hit_mask & ~locked_hit_mask).bit_count() + self.imp_prot_p + self.imp_prot_s
        if unfrac_hits <= 0:
            return False
        hit_p, hit_s, _, _ = self._mask_side_counts(hit_mask, blocked_mask)
        rem_nonhits = (p_cnt - hit_p - self.imp_prot_p - self.fixed_frac_junk_p) + (
            s_cnt - hit_s - self.imp_prot_s - self.fixed_frac_junk_s
        )
        if (
            has_fractured
            and locked_hit_mask == 0
            and self.fixed_frac_junk_p + self.fixed_frac_junk_s == 0
        ):
            rem_nonhits -= 1
        return rem_nonhits > 0

    def _mask_side_counts(self, hit_mask: int, blocked_mask: int) -> tuple[int, int, int, int]:
        hp = hs = bp = bs = 0
        for i in range(self.k):
            bit = 1 << i
            if hit_mask & bit:
                if self.spec_is_prefix[i]:
                    hp += 1
                else:
                    hs += 1
            elif blocked_mask & bit:
                if self.spec_is_prefix[i]:
                    bp += 1
                else:
                    bs += 1
        return hp, hs, bp, bs

    def _compile_actions(self) -> list[MdpAction]:
        compiled: list[MdpAction] = []
        kernel = self.engine.kernel

        def _try_add(
            lever: LeverEntry,
            omen_names: tuple[str, ...],
            kind: OperatorKind,
            *,
            forced_mod: ModEntry | None = None,
            forced_target_idx: int | None = None,
            is_recovery: bool = False,
        ) -> None:
            omen_entries = tuple(self.engine.resolve_lever(o) for o in omen_names)
            cost = self.price_book.action_cost(
                lever, omen_entries, use_category_fallback=self.use_fallback_prices
            )
            if cost is None or cost <= 0.0:
                return
            flags = kernel.parse_omen_flags(omen_entries)
            label = (
                f"{lever.name} + {' + '.join(o.name for o in omen_entries)}"
                if omen_entries
                else lever.name
            )
            compiled.append(
                MdpAction(
                    action_idx=len(compiled),
                    lever=lever,
                    omens=omen_entries,
                    kind=kind,
                    cost_ex=cost,
                    floor=lever.min_mod_level_floor or 1,
                    side_con=flags.side_con,
                    boss_con=flags.boss_con,
                    has_whittling=flags.has_whittling,
                    has_light=flags.has_light,
                    has_echoes=flags.has_echoes,
                    has_catalysing=flags.has_catalysing,
                    has_greater_exalt=flags.has_greater_exalt,
                    forced_mod=forced_mod,
                    forced_target_idx=forced_target_idx,
                    label=label,
                    lever_ids=(lever.lever_id, *(o.lever_id for o in omen_entries)),
                    is_recovery=is_recovery,
                )
            )

        # Additive orbs
        for sp in kernel.operators_of_kind(OperatorKind.TRANSMUTE):
            _try_add(sp.lever, (), OperatorKind.TRANSMUTE)
        for sp in kernel.operators_of_kind(OperatorKind.AUGMENT):
            _try_add(sp.lever, (), OperatorKind.AUGMENT)
        for sp in kernel.operators_of_kind(OperatorKind.ALCHEMY):
            _try_add(sp.lever, (), OperatorKind.ALCHEMY)
            _try_add(sp.lever, ("Omen of Sinistral Alchemy",), OperatorKind.ALCHEMY)
            _try_add(sp.lever, ("Omen of Dextral Alchemy",), OperatorKind.ALCHEMY)
        for sp in kernel.operators_of_kind(OperatorKind.REGAL):
            _try_add(sp.lever, (), OperatorKind.REGAL)
            _try_add(sp.lever, ("Omen of Sinistral Coronation",), OperatorKind.REGAL)
            _try_add(sp.lever, ("Omen of Dextral Coronation",), OperatorKind.REGAL)
        ge_omen_price = self.price_book.price_of(
            self.engine.resolve_lever("Omen of Greater Exaltation"),
            use_category_fallback=self.use_fallback_prices,
        )
        for sp in kernel.operators_of_kind(OperatorKind.EXALT):
            _try_add(sp.lever, (), OperatorKind.EXALT)
            _try_add(sp.lever, ("Omen of Sinistral Exaltation",), OperatorKind.EXALT)
            _try_add(sp.lever, ("Omen of Dextral Exaltation",), OperatorKind.EXALT)
            ex_price = self.price_book.price_of(
                sp.lever, use_category_fallback=self.use_fallback_prices
            )
            # Exalt + Greater Exaltation beats two sequential Exalts only when c(Omen) < c(Exalt)
            if ge_omen_price is not None and ex_price is not None and ge_omen_price < ex_price:
                _try_add(sp.lever, ("Omen of Greater Exaltation",), OperatorKind.EXALT)
            if self.use_catalyst:
                _try_add(sp.lever, ("Omen of Catalysing Exaltation",), OperatorKind.EXALT)
        for sp in kernel.operators_of_kind(OperatorKind.CHAOS):
            _try_add(sp.lever, (), OperatorKind.CHAOS)
            _try_add(sp.lever, ("Omen of Whittling",), OperatorKind.CHAOS)
            _try_add(sp.lever, ("Omen of Sinistral Erasure",), OperatorKind.CHAOS)
            _try_add(sp.lever, ("Omen of Dextral Erasure",), OperatorKind.CHAOS)
        for sp in kernel.operators_of_kind(OperatorKind.ANNUL):
            _try_add(sp.lever, (), OperatorKind.ANNUL, is_recovery=True)
            _try_add(
                sp.lever, ("Omen of Sinistral Annulment",), OperatorKind.ANNUL, is_recovery=True
            )
            _try_add(sp.lever, ("Omen of Dextral Annulment",), OperatorKind.ANNUL, is_recovery=True)
            _try_add(sp.lever, ("Omen of Light",), OperatorKind.ANNUL, is_recovery=True)

        # Regular Essences (keep cheapest per target_idx)
        best_reg_ess: dict[int, tuple[float, LeverEntry, ModEntry]] = {}
        for sp in kernel.operators_of_kind(OperatorKind.REGULAR_ESSENCE):
            forced = self.engine._lookup_forced_mod_entry(self.base, sp.lever)
            if forced is None:
                continue
            cost = self.price_book.price_of(
                sp.lever, use_category_fallback=self.use_fallback_prices
            )
            if cost is None or cost <= 0:
                continue
            for ti, tsp in enumerate(self.specs):
                if forced.mod_id in tsp.matching_mod_ids:
                    prev = best_reg_ess.get(ti)
                    if prev is None or cost < prev[0]:
                        best_reg_ess[ti] = (cost, sp.lever, forced)
        for ti, (_, lv, fmod) in best_reg_ess.items():
            _try_add(lv, (), OperatorKind.REGULAR_ESSENCE, forced_mod=fmod, forced_target_idx=ti)

        # Perfect/Corrupted Essences & Alloys (keep cheapest per target_idx)
        best_perf_ess: dict[int, tuple[float, LeverEntry, ModEntry]] = {}
        for sp in kernel.operators_of_kind(OperatorKind.PERFECT_ESSENCE_OR_ALLOY):
            if sp.lever.name == "Essence of the Abyss":
                continue
            forced = self.engine._lookup_forced_mod_entry(self.base, sp.lever)
            if forced is None:
                continue
            cost = self.price_book.price_of(
                sp.lever, use_category_fallback=self.use_fallback_prices
            )
            if cost is None or cost <= 0:
                continue
            for ti, tsp in enumerate(self.specs):
                if forced.mod_id in tsp.matching_mod_ids:
                    prev = best_perf_ess.get(ti)
                    if prev is None or cost < prev[0]:
                        best_perf_ess[ti] = (cost, sp.lever, forced)
        for ti, (_, lv, fmod) in best_perf_ess.items():
            _try_add(
                lv, (), OperatorKind.PERFECT_ESSENCE_OR_ALLOY, forced_mod=fmod, forced_target_idx=ti
            )
            _try_add(
                lv,
                ("Omen of Sinistral Crystallisation",),
                OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
                forced_mod=fmod,
                forced_target_idx=ti,
            )
            _try_add(
                lv,
                ("Omen of Dextral Crystallisation",),
                OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
                forced_mod=fmod,
                forced_target_idx=ti,
            )

        # Fracturing Orb (useful whenever >=2 targets OR existing implicit protected mods)
        if self.k >= 2 or (self.imp_prot_p + self.imp_prot_s) > 0:
            for sp in kernel.operators_of_kind(OperatorKind.FRACTURE):
                _try_add(sp.lever, (), OperatorKind.FRACTURE)

        # Desecration Bones backed by SQLite target_classes
        desec_mods = self.engine.get_mod_tiers(self.base.poe2db_slug, "desecrated")
        desec_mod_ids = {m.mod_id for m in desec_mods}
        has_desec_target = any(bool(sp.matching_mod_ids & desec_mod_ids) for sp in self.specs)
        # Only compile boss omens for boss_tags that actually match at least one target!
        target_boss_tags: set[str] = {
            e.boss_tag
            for sp in self.specs
            for e in sp.matching_entries
            if e.source_pool == "desecrated" and e.boss_tag is not None
        }
        boss_tag_to_omen = {
            "amanamu": "Omen of the Liege",
            "kurgal": "Omen of the Blackblooded",
            "ulaman": "Omen of the Sovereign",
        }
        for sp in kernel.operators_of_kind(OperatorKind.DESECRATION_BONE):
            if sp.lever.lever_id == "altered_collarbone":
                continue
            if not self.engine.lever_matches_base_class(self.base, sp.lever):
                continue
            if sp.max_item_level is not None and self.ilvl > sp.max_item_level:
                continue
            _try_add(sp.lever, (), OperatorKind.DESECRATION_BONE)
            _try_add(sp.lever, ("Omen of Sinistral Necromancy",), OperatorKind.DESECRATION_BONE)
            _try_add(sp.lever, ("Omen of Dextral Necromancy",), OperatorKind.DESECRATION_BONE)
            if has_desec_target:
                _try_add(sp.lever, ("Omen of Abyssal Echoes",), OperatorKind.DESECRATION_BONE)
                if "omen_of_the_liege" in sp.compatible_omens:
                    for b_tag, b_omen in boss_tag_to_omen.items():
                        if b_tag in target_boss_tags:
                            _try_add(sp.lever, (b_omen,), OperatorKind.DESECRATION_BONE)
                            _try_add(
                                sp.lever,
                                (b_omen, "Omen of Abyssal Echoes"),
                                OperatorKind.DESECRATION_BONE,
                            )

        return compiled

    def _get_pool_bucket(
        self,
        no_tags: tuple[str, ...],
        occ_mask: int,
        *,
        source_pool: str = "normal",
        boss_tag: str | None = None,
        floor: int = 1,
        use_catalyst: bool = False,
    ) -> _PoolBucket:
        key = (no_tags, occ_mask, source_pool, boss_tag, floor, use_catalyst)
        cached = self._pool_cache.get(key)
        if cached is not None:
            return cached

        blocked_fams: set[str] = set(self.fixed_extra_fams)
        for i in range(self.k):
            if occ_mask & (1 << i):
                blocked_fams.add(self.spec_fams[i])

        eff_tags = set(self.base.tags)
        eff_tags.update(no_tags)
        eff_tags.add("default")

        pools_to_scan = (
            [source_pool] if source_pool != "desecrated_combined" else ["normal", "desecrated"]
        )
        raw_cands: list[tuple[ModEntry, int]] = []
        for pname in pools_to_scan:
            for mod in self.engine.get_mod_tiers(self.base.poe2db_slug, pname):
                if mod.affix_side not in (AffixSide.PREFIX, AffixSide.SUFFIX):
                    continue
                if mod.required_level > self.ilvl:
                    continue
                if boss_tag is not None and mod.boss_tag != boss_tag:
                    continue
                if any(f in blocked_fams for f in mod.families):
                    continue
                if not self.engine._is_tag_eligible(mod, eff_tags):
                    continue
                w = 1000 if (boss_tag is not None and pname == "desecrated") else mod.weight
                if w <= 0:
                    continue
                if use_catalyst and self.catalyst_tag and self.quality > 0:
                    if self.catalyst_tag in mod.mod_tags:
                        w = int(round(w * (1.0 + self.quality / 20.0)))
                raw_cands.append((mod, w))

        if floor > 1:
            max_lvl_by_fam: dict[str, int] = {}
            for mod, _ in raw_cands:
                prev = max_lvl_by_fam.get(mod.family_id)
                if prev is None or mod.required_level > prev:
                    max_lvl_by_fam[mod.family_id] = mod.required_level
            elig: list[tuple[ModEntry, int]] = []
            for mod, w in raw_cands:
                fmax = max_lvl_by_fam[mod.family_id]
                if fmax >= floor:
                    if mod.required_level >= floor:
                        elig.append((mod, w))
                elif mod.required_level == fmax:
                    elig.append((mod, w))
        else:
            elig = raw_cands

        hit_w = [0] * self.k
        blk_w = [0] * self.k
        w_p = 0
        w_s = 0
        junk_p = 0
        junk_s = 0
        jp_lvl_map: dict[int, int] = {}
        js_lvl_map: dict[int, int] = {}
        jfam_p: dict[str, int] = {}
        jfam_s: dict[str, int] = {}
        elig_p: list[tuple[ModEntry, int]] = []
        elig_s: list[tuple[ModEntry, int]] = []

        # Map family_id -> target index for open targets
        open_fam_to_idx: dict[str, int] = {}
        for i in range(self.k):
            if not (occ_mask & (1 << i)):
                open_fam_to_idx[self.spec_fams[i]] = i

        for mod, w in elig:
            is_p = mod.affix_side == AffixSide.PREFIX
            if is_p:
                w_p += w
                elig_p.append((mod, w))
            else:
                w_s += w
                elig_s.append((mod, w))

            matched_target = False
            for i in range(self.k):
                if (occ_mask & (1 << i)) == 0 and mod.mod_id in self.spec_ids[i]:
                    hit_w[i] += w
                    matched_target = True
                    break
            if matched_target:
                continue

            blk_ti = open_fam_to_idx.get(mod.family_id)
            if blk_ti is not None:
                blk_w[blk_ti] += w
                continue

            if is_p:
                junk_p += w
                jp_lvl_map[mod.required_level] = jp_lvl_map.get(mod.required_level, 0) + w
                jfam_p[mod.family_id] = jfam_p.get(mod.family_id, 0) + w
            else:
                junk_s += w
                js_lvl_map[mod.required_level] = js_lvl_map.get(mod.required_level, 0) + w
                jfam_s[mod.family_id] = jfam_s.get(mod.family_id, 0) + w

        avg_jp = sum(v * v for v in jfam_p.values()) / junk_p if junk_p > 0 else 0.0
        avg_js = sum(v * v for v in jfam_s.values()) / junk_s if junk_s > 0 else 0.0

        bucket = _PoolBucket(
            w_p=w_p,
            w_s=w_s,
            hit_w=tuple(hit_w),
            blk_w=tuple(blk_w),
            junk_p=junk_p,
            junk_s=junk_s,
            junk_p_lvls=tuple(sorted(jp_lvl_map.items())),
            junk_s_lvls=tuple(sorted(js_lvl_map.items())),
            avg_junk_fam_w_p=avg_jp,
            avg_junk_fam_w_s=avg_js,
            elig_p=tuple(elig_p),
            elig_s=tuple(elig_s),
        )
        self._pool_cache[key] = bucket
        return bucket

    def _single_draw_dist(
        self,
        state: MdpState,
        *,
        next_rarity_int: int,
        side_con: AffixSide | None,
        floor: int,
        use_catalyst: bool = False,
        junk_subtract_p: float = 0.0,
        junk_subtract_s: float = 0.0,
    ) -> list[tuple[MdpState, float]]:
        """Exact single-draw transition distribution from `state`."""
        use_cache = junk_subtract_p == 0.0 and junk_subtract_s == 0.0
        if use_cache:
            ckey = (state, next_rarity_int, side_con, floor, use_catalyst)
            cached = self._single_draw_cache.get(ckey)
            if cached is not None:
                return cached
        _, hit_mask, blocked_mask, p_cnt, s_cnt, desec, has_frac, locked_mask, can_w, no_tags = (
            state
        )
        max_p = 1 if next_rarity_int == 1 else self.max_p
        max_s = 1 if next_rarity_int == 1 else self.max_s
        open_p = p_cnt < max_p and side_con != AffixSide.SUFFIX
        open_s = s_cnt < max_s and side_con != AffixSide.PREFIX
        if not open_p and not open_s:
            if use_cache:
                self._single_draw_cache[ckey] = []
            return []

        bucket = self._get_pool_bucket(
            no_tags,
            hit_mask | blocked_mask,
            source_pool="normal",
            floor=floor,
            use_catalyst=use_catalyst,
        )
        eff_jp = max(0.0, bucket.junk_p - junk_subtract_p) if open_p else 0.0
        eff_js = max(0.0, bucket.junk_s - junk_subtract_s) if open_s else 0.0
        wp = (bucket.w_p - bucket.junk_p + eff_jp) if open_p else 0.0
        ws = (bucket.w_s - bucket.junk_s + eff_js) if open_s else 0.0
        w_tot = wp + ws
        if w_tot <= 0.0:
            return []

        inv_w = 1.0 / w_tot
        dist: dict[MdpState, float] = {}

        def _add_prob(st: MdpState, pr: float) -> None:
            if pr <= 0.0:
                return
            dist[st] = dist.get(st, 0.0) + pr

        min_hit_lvl = self._min_hit_req_lvl(hit_mask, locked_mask)

        # Target hits and target-family blocks
        for i in range(self.k):
            bit = 1 << i
            if (hit_mask | blocked_mask) & bit:
                continue
            is_p = self.spec_is_prefix[i]
            if is_p and not open_p:
                continue
            if not is_p and not open_s:
                continue
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)

            hw = bucket.hit_w[i]
            if hw > 0:
                nhit = hit_mask | bit
                ntags = self._no_tags_for_hit_mask(nhit)
                # Adding a hit mod keeps existing low-ilvl junk whittlable if already true
                ncw = self._canonicalize_whittle(
                    next_rarity_int, nhit, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                _add_prob(
                    (
                        next_rarity_int,
                        nhit,
                        blocked_mask,
                        np,
                        ns,
                        desec,
                        has_frac,
                        locked_mask,
                        ncw,
                        ntags,
                    ),
                    hw * inv_w,
                )

            bw = bucket.blk_w[i]
            if bw > 0:
                nblk = blocked_mask | bit
                if next_rarity_int == 2 and not can_w and min_hit_lvl < 999:
                    # Lower-tier blocking mod usually has req_lvl < min_hit_lvl
                    cw_yes = self._canonicalize_whittle(
                        next_rarity_int, hit_mask, nblk, np, ns, has_frac, locked_mask, True
                    )
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            nblk,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            cw_yes,
                            no_tags,
                        ),
                        bw * inv_w,
                    )
                else:
                    ncw = self._canonicalize_whittle(
                        next_rarity_int, hit_mask, nblk, np, ns, has_frac, locked_mask, can_w
                    )
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            nblk,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            ncw,
                            no_tags,
                        ),
                        bw * inv_w,
                    )

        # Generic junk prefix / suffix
        for is_p, jw in ((True, eff_jp), (False, eff_js)):
            if jw <= 0.0:
                continue
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)
            pr = jw * inv_w
            if next_rarity_int == 2 and not can_w and min_hit_lvl < 999:
                p_low = bucket.low_junk_frac(is_p, min_hit_lvl)
                if p_low > 0.0:
                    cw_yes = self._canonicalize_whittle(
                        next_rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, True
                    )
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            blocked_mask,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            cw_yes,
                            no_tags,
                        ),
                        pr * p_low,
                    )
                if p_low < 1.0:
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            blocked_mask,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            False,
                            no_tags,
                        ),
                        pr * (1.0 - p_low),
                    )
            else:
                ncw = self._canonicalize_whittle(
                    next_rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                _add_prob(
                    (
                        next_rarity_int,
                        hit_mask,
                        blocked_mask,
                        np,
                        ns,
                        desec,
                        has_frac,
                        locked_mask,
                        ncw,
                        no_tags,
                    ),
                    pr,
                )

        res_list = list(dist.items())
        if use_cache:
            self._single_draw_cache[ckey] = res_list
        return res_list

    def _alchemy_dist(self, side_con: AffixSide | None) -> list[tuple[MdpState, float]]:
        cached = self._alchemy_cache.get(side_con)
        if cached is not None:
            return cached

        blank: MdpState = (2, 0, 0, 0, 0, 0, False, 0, False, self.base_no_tags)
        if side_con == AffixSide.PREFIX:
            n_p = min(4, self.max_p)
            sides: list[AffixSide | None] = [AffixSide.PREFIX] * n_p + [AffixSide.SUFFIX] * max(
                0, 4 - n_p
            )
        elif side_con == AffixSide.SUFFIX:
            n_s = min(4, self.max_s)
            sides = [AffixSide.SUFFIX] * n_s + [AffixSide.PREFIX] * max(0, 4 - n_s)
        else:
            sides = [None] * min(4, self.max_p + self.max_s)

        cur: dict[MdpState, float] = {blank: 1.0}
        for ds in sides:
            nxt: dict[MdpState, float] = {}
            for st, pr in cur.items():
                if pr <= 0.0:
                    continue
                if st[1] == self.full_hit_mask:
                    nxt[st] = nxt.get(st, 0.0) + pr
                    continue
                b = self._get_pool_bucket(st[9], st[1] | st[2], floor=1)
                hp, hs, bp, bs = self._mask_side_counts(st[1], st[2])
                jp_used = max(0, st[3] - hp - bp)
                js_used = max(0, st[4] - hs - bs)
                sub_dist = self._single_draw_dist(
                    st,
                    next_rarity_int=2,
                    side_con=ds,
                    floor=1,
                    junk_subtract_p=jp_used * b.avg_junk_fam_w_p,
                    junk_subtract_s=js_used * b.avg_junk_fam_w_s,
                )
                if not sub_dist:
                    nxt[st] = nxt.get(st, 0.0) + pr
                else:
                    for st2, p2 in sub_dist:
                        nxt[st2] = nxt.get(st2, 0.0) + pr * p2
            cur = nxt

        res = list(cur.items())
        self._alchemy_cache[side_con] = res
        return res

    def _remove_one_dist(
        self,
        state: MdpState,
        *,
        side_con: AffixSide | None,
        whittling: bool = False,
        only_desecrated: bool = False,
    ) -> tuple[list[tuple[MdpState, float]], float]:
        """Exact removal distribution `(outcomes, imp_protected_hit_prob)`.

        `imp_protected_hit_prob` is the probability of destroying an implicit protected
        non-target mod (only nonzero when `imp_prot_p + imp_prot_s > 0`).
        """
        rarity_int, hit_mask, blocked_mask, p_cnt, s_cnt, desec, has_frac, locked_mask, can_w, _ = (
            state
        )
        hp, hs, bp, bs = self._mask_side_counts(hit_mask, blocked_mask)
        frac_junk_p = self.fixed_frac_junk_p
        frac_junk_s = self.fixed_frac_junk_s
        if has_frac and locked_mask == 0 and frac_junk_p + frac_junk_s == 0:
            # 1 generic fractured junk mod (assign conservatively to whichever side has junk)
            if p_cnt - hp - bp > 0:
                frac_junk_p = 1
            elif s_cnt - hs - bs > 0:
                frac_junk_s = 1

        rem_junk_p = max(0, p_cnt - hp - bp - self.imp_prot_p - frac_junk_p)
        rem_junk_s = max(0, s_cnt - hs - bs - self.imp_prot_s - frac_junk_s)

        if only_desecrated:
            if rarity_int != 2 or desec not in (1, 2):
                return [], 0.0
            # Omen of Light removes the Desecrated mod strictly on its side (1=prefix, 2=suffix)
            out_l: dict[MdpState, float] = {}
            if desec == 1:
                tot_p_nh = rem_junk_p + bp
                if tot_p_nh <= 0:
                    return [], 0.0
                inv_nh = 1.0 / tot_p_nh
                if rem_junk_p > 0:
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        has_frac,
                        locked_mask,
                        can_w,
                    )
                    st_n = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        0,
                        has_frac,
                        locked_mask,
                        ncw,
                        state[9],
                    )
                    out_l[st_n] = out_l.get(st_n, 0.0) + rem_junk_p * inv_nh
                for i in range(self.k):
                    bit = 1 << i
                    if (blocked_mask & bit) and self.spec_is_prefix[i]:
                        nblk = blocked_mask & ~bit
                        ncw = self._canonicalize_whittle(
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt - 1,
                            s_cnt,
                            has_frac,
                            locked_mask,
                            can_w,
                        )
                        st_n = (
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt - 1,
                            s_cnt,
                            0,
                            has_frac,
                            locked_mask,
                            ncw,
                            state[9],
                        )
                        out_l[st_n] = out_l.get(st_n, 0.0) + inv_nh
            else:
                tot_s_nh = rem_junk_s + bs
                if tot_s_nh <= 0:
                    return [], 0.0
                inv_nh = 1.0 / tot_s_nh
                if rem_junk_s > 0:
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        has_frac,
                        locked_mask,
                        can_w,
                    )
                    st_n = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        0,
                        has_frac,
                        locked_mask,
                        ncw,
                        state[9],
                    )
                    out_l[st_n] = out_l.get(st_n, 0.0) + rem_junk_s * inv_nh
                for i in range(self.k):
                    bit = 1 << i
                    if (blocked_mask & bit) and not self.spec_is_prefix[i]:
                        nblk = blocked_mask & ~bit
                        ncw = self._canonicalize_whittle(
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt,
                            s_cnt - 1,
                            has_frac,
                            locked_mask,
                            can_w,
                        )
                        st_n = (
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt,
                            s_cnt - 1,
                            0,
                            has_frac,
                            locked_mask,
                            ncw,
                            state[9],
                        )
                        out_l[st_n] = out_l.get(st_n, 0.0) + inv_nh
            return list(out_l.items()), 0.0

        # Build removable buckets
        rem_hits: list[int] = []
        rem_blks: list[int] = []
        for i in range(self.k):
            bit = 1 << i
            is_p = self.spec_is_prefix[i]
            if side_con == AffixSide.PREFIX and not is_p:
                continue
            if side_con == AffixSide.SUFFIX and is_p:
                continue
            if (hit_mask & bit) and not (locked_mask & bit):
                rem_hits.append(i)
            elif blocked_mask & bit:
                rem_blks.append(i)

        rj_p = rem_junk_p if side_con != AffixSide.SUFFIX else 0
        rj_s = rem_junk_s if side_con != AffixSide.PREFIX else 0
        ri_p = self.imp_prot_p if side_con != AffixSide.SUFFIX else 0
        ri_s = self.imp_prot_s if side_con != AffixSide.PREFIX else 0

        if whittling:
            n_nonhit = len(rem_blks) + rj_p + rj_s
            n_unfrac_hit = len(rem_hits) + ri_p + ri_s
            if n_unfrac_hit == 0 or (can_w and n_nonhit > 0):
                # Safely targets lowest-ilvl junk/blocked mod (0% collateral!)
                rem_hits = []
                ri_p = 0
                ri_s = 0
            elif n_unfrac_hit > 0:
                # Hit mod is <= lowest junk ilvl -> Whittling snipes a hit mod (100% collateral)
                rem_blks = []
                rj_p = 0
                rj_s = 0

        n_rem = len(rem_hits) + len(rem_blks) + rj_p + rj_s + ri_p + ri_s
        if n_rem <= 0:
            return [], 0.0

        inv_n = 1.0 / n_rem
        out: dict[MdpState, float] = {}
        imp_prob = (ri_p + ri_s) * inv_n

        # Removing a removable hit
        for i in rem_hits:
            bit = 1 << i
            nhit = hit_mask & ~bit
            np = p_cnt - (1 if self.spec_is_prefix[i] else 0)
            ns = s_cnt - (0 if self.spec_is_prefix[i] else 1)
            ntags = self._no_tags_for_hit_mask(nhit)
            nd = 0 if (desec == 3 and nhit == 0) else desec
            ncw = self._canonicalize_whittle(
                rarity_int, nhit, blocked_mask, np, ns, has_frac, locked_mask, can_w
            )
            st_n = (rarity_int, nhit, blocked_mask, np, ns, nd, has_frac, locked_mask, ncw, ntags)
            out[st_n] = out.get(st_n, 0.0) + inv_n

        # Removing a blocking mod (clear desec flag only when removing from desecrated side)
        tot_p_nh_all = bp + rem_junk_p
        tot_s_nh_all = bs + rem_junk_s
        p_clear_desec_p = (1.0 / tot_p_nh_all) if (desec == 1 and tot_p_nh_all > 0) else 0.0
        p_clear_desec_s = (1.0 / tot_s_nh_all) if (desec == 2 and tot_s_nh_all > 0) else 0.0

        for i in rem_blks:
            bit = 1 << i
            nblk = blocked_mask & ~bit
            is_p = self.spec_is_prefix[i]
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            p_clr = p_clear_desec_p if is_p else p_clear_desec_s
            ncw = self._canonicalize_whittle(
                rarity_int,
                hit_mask,
                nblk,
                np,
                ns,
                has_frac,
                locked_mask,
                False if whittling else can_w,
            )
            if p_clr > 0.0:
                st_c = (rarity_int, hit_mask, nblk, np, ns, 0, has_frac, locked_mask, ncw, state[9])
                out[st_c] = out.get(st_c, 0.0) + inv_n * p_clr
            if p_clr < 1.0:
                st_k = (
                    rarity_int,
                    hit_mask,
                    nblk,
                    np,
                    ns,
                    desec,
                    has_frac,
                    locked_mask,
                    ncw,
                    state[9],
                )
                out[st_k] = out.get(st_k, 0.0) + inv_n * (1.0 - p_clr)

        # Removing generic junk prefix / suffix
        for is_p, cnt in ((True, rj_p), (False, rj_s)):
            if cnt <= 0:
                continue
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            p_clr = p_clear_desec_p if is_p else p_clear_desec_s
            ncw = self._canonicalize_whittle(
                rarity_int,
                hit_mask,
                blocked_mask,
                np,
                ns,
                has_frac,
                locked_mask,
                False if whittling else can_w,
            )
            pr = cnt * inv_n
            if p_clr > 0.0:
                st_c = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    np,
                    ns,
                    0,
                    has_frac,
                    locked_mask,
                    ncw,
                    state[9],
                )
                out[st_c] = out.get(st_c, 0.0) + pr * p_clr
            if p_clr < 1.0:
                st_k = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    np,
                    ns,
                    desec,
                    has_frac,
                    locked_mask,
                    ncw,
                    state[9],
                )
                out[st_k] = out.get(st_k, 0.0) + pr * (1.0 - p_clr)

        return list(out.items()), imp_prob

    def _bone_unveil_probs(
        self,
        no_tags: tuple[str, ...],
        occ_mask: int,
        open_p: bool,
        open_s: bool,
        side_con: AffixSide | None,
        boss_con: str | None,
        floor: int,
        has_echoes: bool,
    ) -> tuple[float, list[tuple[int, float]], float, float]:
        """Return `(p_any_hit, [(target_idx, p_i)], p_miss_p, p_miss_s)` for 3-choice unveil."""
        key = (no_tags, occ_mask, open_p, open_s, side_con, boss_con, floor, has_echoes)
        cached = self._unveil_cache.get(key)
        if cached is not None:
            return cached

        eff_p = open_p and side_con != AffixSide.SUFFIX
        eff_s = open_s and side_con != AffixSide.PREFIX
        if not eff_p and not eff_s:
            res = (0.0, [], 0.0, 0.0)
            self._unveil_cache[key] = res
            return res

        pool_mode = "desecrated" if boss_con else "desecrated_combined"
        bucket = self._get_pool_bucket(
            no_tags, occ_mask, source_pool=pool_mode, boss_tag=boss_con, floor=floor
        )
        elig: list[tuple[ModEntry, int]] = []
        if eff_p:
            elig.extend(bucket.elig_p)
        if eff_s:
            elig.extend(bucket.elig_s)
        if not elig:
            res = (0.0, [], 0.0, 0.0)
            self._unveil_cache[key] = res
            return res

        missing_ids: set[str] = set()
        open_targets: list[int] = []
        for i in range(self.k):
            if (occ_mask & (1 << i)) == 0:
                if (self.spec_is_prefix[i] and eff_p) or (not self.spec_is_prefix[i] and eff_s):
                    if bucket.hit_w[i] > 0:
                        missing_ids.update(self.spec_ids[i])
                        open_targets.append(i)

        if not missing_ids:
            p_any = 0.0
            per_target: list[tuple[int, float]] = []
        else:
            p_any = exact_three_choice_unveil_prob(elig, missing_ids)
            if has_echoes:
                p_any = 1.0 - (1.0 - p_any) ** 2
            if len(open_targets) == 1:
                per_target = [(open_targets[0], p_any)]
            else:
                raw_ps: list[tuple[int, float]] = []
                for ti in open_targets:
                    pi = exact_three_choice_unveil_prob(elig, set(self.spec_ids[ti]))
                    if has_echoes:
                        pi = 1.0 - (1.0 - pi) ** 2
                    raw_ps.append((ti, pi))
                s_pi = sum(p for _, p in raw_ps)
                scale = (p_any / s_pi) if s_pi > 0 else 0.0
                per_target = [(ti, p * scale) for ti, p in raw_ps if p > 0]

        miss_w_p = bucket.w_p if eff_p else 0
        miss_w_s = bucket.w_s if eff_s else 0
        miss_tot = miss_w_p + miss_w_s
        p_miss_p = (miss_w_p / miss_tot) if miss_tot > 0 else 0.0
        p_miss_s = (miss_w_s / miss_tot) if miss_tot > 0 else 0.0
        res = (p_any, per_target, p_miss_p, p_miss_s)
        self._unveil_cache[key] = res
        return res

    def _expand_action(
        self,
        state: MdpState,
        act: MdpAction,
        rem_cache: dict[
            tuple[AffixSide | None, bool, bool], tuple[list[tuple[MdpState, float]], float]
        ]
        | None = None,
    ) -> tuple[list[tuple[MdpState, float]], float] | None:
        """Compute `(next_state_probs, extra_penalty_ex)` or `None` if illegal."""
        (
            rarity_int,
            hit_mask,
            blocked_mask,
            p_cnt,
            s_cnt,
            desec,
            has_frac,
            locked_mask,
            can_w,
            no_tags,
        ) = state

        def _get_rem(
            side_c: AffixSide | None, *, whit: bool = False, light: bool = False
        ) -> tuple[list[tuple[MdpState, float]], float]:
            if rem_cache is None:
                return (
                    self._remove_one_dist(state, side_constraint_dummy=None)
                    if False
                    else self._remove_one_dist(
                        state, side_con=side_c, whittling=whit, only_desecrated=light
                    )
                )
            ckey = (side_c, whit, light)
            got = rem_cache.get(ckey)
            if got is None:
                got = self._remove_one_dist(
                    state, side_con=side_c, whittling=whit, only_desecrated=light
                )
                rem_cache[ckey] = got
            return got

        if act.kind == OperatorKind.TRANSMUTE:
            if rarity_int != 0:
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.AUGMENT:
            if rarity_int != 1 or (p_cnt >= 1 and s_cnt >= 1):
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.ALCHEMY:
            if rarity_int not in (0, 1):
                return None
            if rarity_int == 1 and has_frac:
                return None
            # Wipes Magic mods (including any implicit protected mods on Magic)
            pen = (
                self.imp_penalty_ex
                if (rarity_int == 1 and self.imp_prot_p + self.imp_prot_s > 0)
                else 0.0
            )
            dist = self._alchemy_dist(act.side_con)
            return (dist, pen) if dist else None

        if act.kind == OperatorKind.REGAL:
            if rarity_int != 1:
                return None
            dist = self._single_draw_dist(
                state, next_rarity_int=2, side_con=act.side_con, floor=act.floor
            )
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.EXALT:
            if rarity_int != 2:
                return None
            open_p = self.max_p - p_cnt
            open_s = self.max_s - s_cnt
            if act.side_con == AffixSide.PREFIX:
                open_s = 0
            elif act.side_con == AffixSide.SUFFIX:
                open_p = 0
            if open_p + open_s <= 0:
                return None
            if act.has_greater_exalt:
                if open_p + open_s < 2:
                    return None
                # Exact 2-draw composition without replacement
                d1 = self._single_draw_dist(
                    state,
                    next_rarity_int=2,
                    side_con=act.side_con,
                    floor=act.floor,
                    use_catalyst=act.has_catalysing,
                )
                if not d1:
                    return None
                b0 = self._get_pool_bucket(
                    no_tags,
                    hit_mask | blocked_mask,
                    floor=act.floor,
                    use_catalyst=act.has_catalysing,
                )
                out2: dict[MdpState, float] = {}
                for st1, pr1 in d1:
                    if st1[1] == self.full_hit_mask:
                        out2[st1] = out2.get(st1, 0.0) + pr1
                        continue
                    added_jp = (
                        (st1[3] > p_cnt) and (st1[1] == hit_mask) and (st1[2] == blocked_mask)
                    )
                    added_js = (
                        (st1[4] > s_cnt) and (st1[1] == hit_mask) and (st1[2] == blocked_mask)
                    )
                    d2 = self._single_draw_dist(
                        st1,
                        next_rarity_int=2,
                        side_con=act.side_con,
                        floor=act.floor,
                        use_catalyst=act.has_catalysing,
                        junk_subtract_p=b0.avg_junk_fam_w_p if added_jp else 0.0,
                        junk_subtract_s=b0.avg_junk_fam_w_s if added_js else 0.0,
                    )
                    if not d2:
                        out2[st1] = out2.get(st1, 0.0) + pr1
                    else:
                        for st2, pr2 in d2:
                            out2[st2] = out2.get(st2, 0.0) + pr1 * pr2
                return list(out2.items()), 0.0

            dist = self._single_draw_dist(
                state,
                next_rarity_int=2,
                side_con=act.side_con,
                floor=act.floor,
                use_catalyst=act.has_catalysing,
            )
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.REGULAR_ESSENCE:
            if rarity_int != 1 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if (hit_mask | blocked_mask) & bit:
                return None
            is_p = act.forced_mod.affix_side == AffixSide.PREFIX
            if is_p and p_cnt >= self.max_p:
                return None
            if not is_p and s_cnt >= self.max_s:
                return None
            nhit = hit_mask | bit
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)
            ntags = self._no_tags_for_hit_mask(nhit)
            ncw = self._canonicalize_whittle(2, nhit, blocked_mask, np, ns, False, 0, False)
            nxt_st: MdpState = (2, nhit, blocked_mask, np, ns, 0, False, 0, ncw, ntags)
            return [(nxt_st, 1.0)], 0.0

        if act.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            if rarity_int != 2 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if hit_mask & bit:
                return None
            rem_dist, imp_prob = _get_rem(act.side_con)
            if not rem_dist and imp_prob <= 0.0:
                return None
            is_p = act.forced_mod.affix_side == AffixSide.PREFIX
            out_pe: dict[MdpState, float] = {}
            any_added = False
            for sub_st, pr in rem_dist:
                sr, sh, sb, sp_c, ss_c, sd, sf, sl, scw, snt = sub_st
                can_fit = (sp_c < self.max_p if is_p else ss_c < self.max_s) and (
                    (sh | sb) & bit
                ) == 0
                if can_fit:
                    any_added = True
                    nh = sh | bit
                    np = sp_c + (1 if is_p else 0)
                    ns = ss_c + (0 if is_p else 1)
                    nt = self._no_tags_for_hit_mask(nh)
                    ncw = self._canonicalize_whittle(sr, nh, sb, np, ns, sf, sl, scw)
                    nxt_st = (sr, nh, sb, np, ns, sd, sf, sl, ncw, nt)
                else:
                    nxt_st = sub_st
                out_pe[nxt_st] = out_pe.get(nxt_st, 0.0) + pr
            if not any_added:
                return None
            return list(out_pe.items()), imp_prob * self.imp_penalty_ex

        if act.kind == OperatorKind.ANNUL:
            if rarity_int not in (1, 2) or (p_cnt + s_cnt) <= 0:
                return None
            if act.has_light and (rarity_int != 2 or desec not in (1, 2)):
                return None
            if rarity_int == 1 and act.side_con is not None:
                return None
            rem_dist, imp_prob = _get_rem(act.side_con, light=act.has_light)
            if not rem_dist:
                return None
            return rem_dist, imp_prob * self.imp_penalty_ex

        if act.kind == OperatorKind.CHAOS:
            if rarity_int != 2 or (p_cnt + s_cnt) <= 0:
                return None
            rem_dist, imp_prob = _get_rem(act.side_con, whit=act.has_whittling)
            if not rem_dist:
                return None
            out_ch: dict[MdpState, float] = {}
            for sub_st, pr in rem_dist:
                add_dist = self._single_draw_dist(
                    sub_st, next_rarity_int=2, side_con=None, floor=act.floor
                )
                if not add_dist:
                    out_ch[sub_st] = out_ch.get(sub_st, 0.0) + pr
                else:
                    for st2, pr2 in add_dist:
                        out_ch[st2] = out_ch.get(st2, 0.0) + pr * pr2
            return list(out_ch.items()), imp_prob * self.imp_penalty_ex

        if act.kind == OperatorKind.FRACTURE:
            if rarity_int != 2 or has_frac or (p_cnt + s_cnt) < 4:
                return None
            if hit_mask == 0:
                return None
            k_mods = p_cnt + s_cnt
            inv_k = 1.0 / k_mods
            out_fr: dict[MdpState, float] = {}
            n_hits = 0
            for i in range(self.k):
                bit = 1 << i
                if hit_mask & bit:
                    n_hits += 1
                    ncw = self._canonicalize_whittle(
                        2, hit_mask, blocked_mask, p_cnt, s_cnt, True, bit, can_w
                    )
                    st_l: MdpState = (
                        2,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt,
                        desec,
                        True,
                        bit,
                        ncw,
                        no_tags,
                    )
                    out_fr[st_l] = out_fr.get(st_l, 0.0) + inv_k
            n_non = k_mods - n_hits
            if n_non > 0:
                ncw_j = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt, s_cnt, True, 0, can_w
                )
                st_j: MdpState = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt,
                    desec,
                    True,
                    0,
                    ncw_j,
                    no_tags,
                )
                out_fr[st_j] = out_fr.get(st_j, 0.0) + n_non * inv_k
            return list(out_fr.items()), 0.0

        if act.kind == OperatorKind.DESECRATION_BONE:
            if rarity_int != 2 or desec != 0:
                return None
            needs_overwrite = (
                (p_cnt + s_cnt) >= (self.max_p + self.max_s)
                or (act.side_con == AffixSide.PREFIX and p_cnt >= self.max_p)
                or (act.side_con == AffixSide.SUFFIX and s_cnt >= self.max_s)
            )
            if needs_overwrite:
                pre_dist, imp_prob = _get_rem(act.side_con)
                if not pre_dist:
                    return None
            else:
                pre_dist = [(state, 1.0)]
                imp_prob = 0.0

            out_b: dict[MdpState, float] = {}
            any_unveil = False
            for sub_st, pr in pre_dist:
                sr, sh, sb, sp_c, ss_c, _, sf, sl, scw, snt = sub_st
                p_any, per_t, p_mp, p_ms = self._bone_unveil_probs(
                    snt,
                    sh | sb,
                    sp_c < self.max_p,
                    ss_c < self.max_s,
                    act.side_con,
                    act.boss_con,
                    act.floor,
                    act.has_echoes,
                )
                if p_any <= 0.0 and p_mp <= 0.0 and p_ms <= 0.0:
                    # Boss omen or side constraint has zero eligible mods on this post-remove side;
                    # preserve full probability mass (never drop mass to terminal!).
                    out_b[sub_st] = out_b.get(sub_st, 0.0) + pr
                    continue
                any_unveil = True
                used_p = 0.0
                for ti, p_ti in per_t:
                    bit = 1 << ti
                    nh = sh | bit
                    np = sp_c + (1 if self.spec_is_prefix[ti] else 0)
                    ns = ss_c + (0 if self.spec_is_prefix[ti] else 1)
                    nt = self._no_tags_for_hit_mask(nh)
                    ncw = self._canonicalize_whittle(sr, nh, sb, np, ns, sf, sl, scw)
                    st_h: MdpState = (sr, nh, sb, np, ns, 3, sf, sl, ncw, nt)
                    out_b[st_h] = out_b.get(st_h, 0.0) + pr * p_ti
                    used_p += p_ti
                p_miss = max(0.0, 1.0 - used_p)
                if p_miss > 0.0:
                    m_p = p_mp if sp_c < self.max_p else 0.0
                    m_s = p_ms if ss_c < self.max_s else 0.0
                    m_tot = m_p + m_s
                    if m_tot <= 0.0:
                        out_b[sub_st] = out_b.get(sub_st, 0.0) + pr * p_miss
                    else:
                        if m_p > 0.0:
                            ncw = self._canonicalize_whittle(
                                sr, sh, sb, sp_c + 1, ss_c, sf, sl, scw
                            )
                            st_mp: MdpState = (sr, sh, sb, sp_c + 1, ss_c, 1, sf, sl, ncw, snt)
                            out_b[st_mp] = out_b.get(st_mp, 0.0) + pr * p_miss * (m_p / m_tot)
                        if m_s > 0.0:
                            ncw = self._canonicalize_whittle(
                                sr, sh, sb, sp_c, ss_c + 1, sf, sl, scw
                            )
                            st_ms: MdpState = (sr, sh, sb, sp_c, ss_c + 1, 2, sf, sl, ncw, snt)
                            out_b[st_ms] = out_b.get(st_ms, 0.0) + pr * p_miss * (m_s / m_tot)
            if not any_unveil or not out_b:
                return None
            return list(out_b.items()), imp_prob * self.imp_penalty_ex

        return None

    def _compute_fast_restart_upper_bound(self) -> tuple[float, dict[MdpState, float]]:
        """Compute a fast, guaranteed valid upper bound `(R_ub, V_ub_by_state)` (< 2ms).

        Uses only the core forward subset (Transmute, Augment, Alchemy, Regal, Exalt,
        Regular/Perfect Essences, Alloys) without Fracture/Whittling/Bones/Annul.
        Since restricting actions can only increase V*(s), any action on state `s` with
        `cost_ex >= min(R_ub, V_ub(s))` is strictly dominated and can never be optimal.
        """
        if not self.can_restart:
            return _INF, {}

        normal_abs: MdpState = (0, 0, 0, 0, 0, 0, False, 0, False, self.base_no_tags)
        core_normal = self._actions_normal
        core_magic = [
            a
            for a in self._actions_magic
            if a.kind
            in (
                OperatorKind.AUGMENT,
                OperatorKind.REGAL,
                OperatorKind.REGULAR_ESSENCE,
            )
            and a.side_con is None
        ]
        # Keep Sinistral/Dextral Coronation only if Perfect Essence / Alloy exists
        if self._has_perf_ess:
            core_magic = [
                a
                for a in self._actions_magic
                if a.kind
                in (
                    OperatorKind.AUGMENT,
                    OperatorKind.REGAL,
                    OperatorKind.REGULAR_ESSENCE,
                )
            ]
        core_rare = [
            a
            for a in (*self._actions_rare_exalt, *self._actions_rare_perf)
            if not a.has_greater_exalt and (self._has_perf_ess or a.side_con is None)
        ]

        st_list: list[MdpState | None] = [None]
        s2id: dict[MdpState, int] = {}
        trs: list[list[tuple[float, tuple[tuple[int, float], ...]]]] = [[]]
        q: deque[int] = deque()

        def _intern_ub(st: MdpState) -> int:
            if st[1] == self.full_hit_mask:
                return _TERM_ID
            # Canonicalize can_whittle=False in fast forward upper bound (no Whittling)
            if st[8]:
                st = (st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7], False, st[9])
            sid = s2id.get(st)
            if sid is not None:
                return sid
            sid = len(st_list)
            st_list.append(st)
            s2id[st] = sid
            trs.append([])
            q.append(sid)
            return sid

        norm_id = _intern_ub(normal_abs)
        while q:
            sid = q.popleft()
            st = st_list[sid]
            assert st is not None
            ri = st[0]
            if ri == 0:
                cands = core_normal
            elif ri == 1:
                cands = core_magic
            else:
                if st[3] >= self.max_p and st[4] >= self.max_s and not self._has_perf_ess:
                    continue
                cands = core_rare
            st_t: list[tuple[float, tuple[tuple[int, float], ...]]] = []
            rem_c: dict[
                tuple[AffixSide | None, bool, bool], tuple[list[tuple[MdpState, float]], float]
            ] = {}
            for act in cands:
                exp = self._expand_action(st, act, rem_c)
                if exp is None:
                    continue
                raw_o, _ = exp
                acc: dict[int, float] = {}
                for nst, pr in raw_o:
                    if pr > 0.0:
                        nid = _intern_ub(nst)
                        acc[nid] = acc.get(nid, 0.0) + pr
                if acc:
                    st_t.append((act.cost_ex, tuple(acc.items())))
            trs[sid] = st_t

        n_st = len(st_list)
        if n_st <= 1:
            return _INF, {}

        # Reverse-BFS proper init policy
        rev: list[list[tuple[int, int]]] = [[] for _ in range(n_st)]
        for s in range(1, n_st):
            for li, (_, outs) in enumerate(trs[s]):
                for nid, _ in outs:
                    rev[nid].append((s, li))
        dist = [-1] * n_st
        dist[0] = 0
        pol = [_RESTART_ACTION] * n_st
        pol[norm_id] = -2
        bq: deque[int] = deque([0])
        while bq:
            u = bq.popleft()
            for ps, li in rev[u]:
                if dist[ps] == -1:
                    dist[ps] = dist[u] + 1
                    pol[ps] = li
                    bq.append(ps)
        if pol[norm_id] < 0:
            return _INF, {}

        r_val = _INF
        vals: list[float] = [0.0] + [_INF] * (n_st - 1)
        for _ in range(12):
            adj = [
                [nid for nid, _ in trs[s][pol[s]][1] if nid != 0] if pol[s] >= 0 else []
                for s in range(n_st)
            ]
            sccs = _tarjan_sccs(n_st, adj)
            al = [0.0] * n_st
            be = [0.0] * n_st
            for comp in sccs:
                if len(comp) == 1:
                    s = comp[0]
                    pl = pol[s]
                    if pl == _RESTART_ACTION:
                        be[s] = 1.0
                    elif pl < 0:
                        al[s] = _INF
                    else:
                        bc, outs = trs[s][pl]
                        pself = 0.0
                        sa = bc
                        sb = 0.0
                        for nid, pr in outs:
                            if nid == s:
                                pself += pr
                            elif nid != 0:
                                sa += pr * al[nid]
                                sb += pr * be[nid]
                        denom = 1.0 - pself
                        if denom <= 1e-15:
                            al[s] = _INF
                            be[s] = 1.0
                        else:
                            al[s] = sa / denom
                            be[s] = sb / denom
                else:
                    m = len(comp)
                    pos = {node: i for i, node in enumerate(comp)}
                    rows = []
                    ra_v = [0.0] * m
                    rb_v = [0.0] * m
                    for i, s in enumerate(comp):
                        ent = [(i, 1.0)]
                        bc, outs = trs[s][pol[s]]
                        ra = bc
                        rb = 0.0
                        for nid, pr in outs:
                            j = pos.get(nid)
                            if j is not None:
                                ent.append((j, -pr))
                            elif nid != 0:
                                ra += pr * al[nid]
                                rb += pr * be[nid]
                        rows.append(ent)
                        ra_v[i] = ra
                        rb_v[i] = rb
                    sa_v, sb_v = _solve_sparse_linear(m, rows, ra_v, rb_v)
                    for i, s in enumerate(comp):
                        al[s] = sa_v[i]
                        be[s] = sb_v[i]
            p_s = 1.0 - be[norm_id]
            if p_s <= 1e-15 or al[norm_id] >= _INF:
                return _INF, {}
            r_val = (self.base_cost_ex + al[norm_id]) / p_s
            vals = [0.0] + [al[s] + be[s] * r_val for s in range(1, n_st)]
            changed = False
            for s in range(1, n_st):
                best_pl = pol[s]
                best_q = vals[s]
                tol = max(1e-7, 1e-8 * abs(best_q))
                if s != norm_id and r_val < best_q - tol:
                    best_q = r_val
                    best_pl = _RESTART_ACTION
                for li, (bc, outs) in enumerate(trs[s]):
                    qv = bc
                    for nid, pr in outs:
                        qv += pr * vals[nid]
                    if qv < best_q - tol:
                        best_q = qv
                        best_pl = li
                if best_pl != pol[s]:
                    pol[s] = best_pl
                    changed = True
            if not changed:
                break
        v_map = {st_list[s]: vals[s] for s in range(1, n_st) if st_list[s] is not None}
        return r_val, v_map

    def solve(self, *, include_normal_anchor: bool = False) -> MdpSolution:
        """Build reachable abstract MDP graph and solve exact Howard Policy Iteration."""
        init_abs = self.abstract_state(self.init_state)
        normal_abs: MdpState = (0, 0, 0, 0, 0, 0, False, 0, False, self.base_no_tags)

        # Exact upper bound (R_ub, V_ub): any action on state s with cost >= min(R_ub, V_ub(s))
        # is strictly dominated (still kept on init_id for craft_next Q* reporting).
        if self.can_restart:
            r_ub, v_ub_map = self._compute_fast_restart_upper_bound()
        else:
            r_ub, v_ub_map = _INF, {}
        whittle_possible = any(
            a.has_whittling and a.cost_ex < r_ub for a in self._actions_rare_chaos
        )
        if not whittle_possible:
            init_abs = (
                init_abs[0],
                init_abs[1],
                init_abs[2],
                init_abs[3],
                init_abs[4],
                init_abs[5],
                init_abs[6],
                init_abs[7],
                False,
                init_abs[9],
            )

        states: list[MdpState | None] = [None]  # index 0 = terminal (hit_mask == full_hit_mask)
        state_to_id: dict[MdpState, int] = {}
        transitions: list[list[_StateTransitions]] = [[]]
        queue: deque[int] = deque()

        def _intern(st: MdpState) -> int:
            if st[1] == self.full_hit_mask:
                return _TERM_ID
            if not whittle_possible and st[8]:
                st = (st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7], False, st[9])
            sid = state_to_id.get(st)
            if sid is not None:
                return sid
            sid = len(states)
            states.append(st)
            state_to_id[st] = sid
            transitions.append([])
            queue.append(sid)
            return sid

        init_id = _intern(init_abs)
        normal_id: int | None = None
        if self.can_restart or include_normal_anchor:
            normal_id = _intern(normal_abs)

        # Collapse dominated fractured-junk states when restartable (worse than unfractured)
        brick_restart_id: int | None = None

        # Pre-filter active actions under exact upper bound R_ub for non-init states
        act_magic_ub = [a for a in self._actions_magic if a.cost_ex < r_ub]
        act_exalt_ub = [a for a in self._actions_rare_exalt if a.cost_ex < r_ub]
        act_chaos_ub = [a for a in self._actions_rare_chaos if a.cost_ex < r_ub]
        act_annul_ub = [a for a in self._actions_rare_annul if a.cost_ex < r_ub]
        act_perf_ub = [a for a in self._actions_rare_perf if a.cost_ex < r_ub]
        act_frac_ub = [a for a in self._actions_rare_frac if a.cost_ex < r_ub]
        act_bone_ub = [a for a in self._actions_rare_bone if a.cost_ex < r_ub]
        min_fresh_rare_cost = min(
            (
                self.base_cost_ex + a.cost_ex
                for a in self._actions_normal
                if a.kind == OperatorKind.ALCHEMY
            ),
            default=_INF,
        )

        while queue:
            sid = queue.popleft()
            st = states[sid]
            assert st is not None
            # When restartable and fractured a non-target mod (and not the caller's starting item),
            # optimal move is always RESTART — no need to expand its unpromising subtree.
            if self.can_restart and st[6] and st[7] == 0 and sid != init_id and sid != normal_id:
                continue

            st_trs: list[_StateTransitions] = []
            rarity_i = st[0]
            missing_mask = self.full_hit_mask & ~st[1]
            need_p = bool(missing_mask & self._prefix_target_mask) or self._has_perf_ess
            need_s = bool(missing_mask & self._suffix_target_mask) or self._has_perf_ess
            is_init_node = sid == init_id
            st_key_ub = (
                (st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7], False, st[9])
                if st[8]
                else st
            )
            state_ub = _INF if is_init_node else min(r_ub, v_ub_map.get(st_key_ub, _INF))

            if rarity_i == 0:
                cand_acts = self._actions_normal
            elif rarity_i == 1:
                src_m = self._actions_magic if is_init_node else act_magic_ub
                cand_acts = [
                    a
                    for a in src_m
                    if is_init_node
                    or (
                        a.cost_ex <= state_ub + 1e-9
                        and not (
                            a.kind == OperatorKind.REGAL
                            and (
                                (a.side_con == AffixSide.PREFIX and not need_p)
                                or (a.side_con == AffixSide.SUFFIX and not need_s)
                            )
                        )
                    )
                ]
            else:
                cand_acts = []
                p_c, s_c = st[3], st[4]
                zero_hit_restartable = self.can_restart and st[1] == 0 and not is_init_node
                src_ex = self._actions_rare_exalt if is_init_node else act_exalt_ub
                src_ch = self._actions_rare_chaos if is_init_node else act_chaos_ub
                src_an = self._actions_rare_annul if is_init_node else act_annul_ub
                src_pe = self._actions_rare_perf if is_init_node else act_perf_ub
                src_fr = self._actions_rare_frac if is_init_node else act_frac_ub
                src_bn = self._actions_rare_bone if is_init_node else act_bone_ub

                if p_c < self.max_p or s_c < self.max_s:
                    for a in src_ex:
                        if not is_init_node:
                            if a.cost_ex > state_ub + 1e-9:
                                continue
                            if a.side_con == AffixSide.PREFIX and (p_c >= self.max_p or not need_p):
                                continue
                            if a.side_con == AffixSide.SUFFIX and (s_c >= self.max_s or not need_s):
                                continue
                            if a.has_greater_exalt and (self.max_p - p_c + self.max_s - s_c) < 2:
                                continue
                        cand_acts.append(a)
                if p_c + s_c > 0:
                    for a in src_ch:
                        if not is_init_node:
                            if a.cost_ex > state_ub + 1e-9:
                                continue
                            if a.has_whittling and not st[8]:
                                continue
                            if a.side_con == AffixSide.PREFIX and p_c == 0:
                                continue
                            if a.side_con == AffixSide.SUFFIX and s_c == 0:
                                continue
                            if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                                continue
                        cand_acts.append(a)
                    for a in src_an:
                        if a.has_light and st[5] not in (1, 2):
                            continue
                        if not is_init_node and a.cost_ex > state_ub + 1e-9:
                            continue
                        if a.side_con == AffixSide.PREFIX and p_c == 0:
                            continue
                        if a.side_con == AffixSide.SUFFIX and s_c == 0:
                            continue
                        if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                            continue
                        cand_acts.append(a)
                    if src_pe:
                        for a in src_pe:
                            if is_init_node or a.cost_ex <= state_ub + 1e-9:
                                cand_acts.append(a)
                if not st[6] and p_c + s_c >= 4 and st[1] != 0:
                    for a in src_fr:
                        if is_init_node or a.cost_ex <= state_ub + 1e-9:
                            cand_acts.append(a)
                if st[5] == 0:
                    for a in src_bn:
                        if not is_init_node:
                            if a.cost_ex > state_ub + 1e-9:
                                continue
                            if a.side_con == AffixSide.PREFIX and not need_p:
                                continue
                            if a.side_con == AffixSide.SUFFIX and not need_s:
                                continue
                            if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                                continue
                        cand_acts.append(a)

            rem_cache: dict[
                tuple[AffixSide | None, bool, bool], tuple[list[tuple[MdpState, float]], float]
            ] = {}
            for act in cand_acts:
                expanded = self._expand_action(st, act, rem_cache)
                if expanded is None:
                    continue
                raw_outcomes, extra_pen = expanded
                if not raw_outcomes:
                    continue
                acc_ids: dict[int, float] = {}
                prob_sum = 0.0
                for nxt_st, prob in raw_outcomes:
                    if prob <= 0.0:
                        continue
                    prob_sum += prob
                    if self.can_restart and nxt_st[6] and nxt_st[7] == 0 and nxt_st != init_abs:
                        if brick_restart_id is None:
                            brick_restart_id = len(states)
                            states.append(nxt_st)
                            state_to_id[nxt_st] = brick_restart_id
                            transitions.append([])
                        nid = brick_restart_id
                    else:
                        nid = _intern(nxt_st)
                    acc_ids[nid] = acc_ids.get(nid, 0.0) + prob
                if not acc_ids:
                    continue
                # Enforce probability conservation when no implicit-protected brick branch exists
                if extra_pen == 0.0 and abs(prob_sum - 1.0) > 1e-5:
                    raise RuntimeError(
                        f"MDP transition probability conservation violated for {act.label} "
                        f"on state {st}: sum={prob_sum:.6f}"
                    )
                st_trs.append(
                    _StateTransitions(
                        action_idx=act.action_idx,
                        cost_ex=act.cost_ex,
                        outcomes=tuple(acc_ids.items()),
                        extra_penalty_ex=extra_pen,
                    )
                )
            transitions[sid] = st_trs

        n_states = len(states)

        # Reverse-BFS from TERM (0) to construct a guaranteed proper initial policy pi_0
        rev_edges: list[list[tuple[int, int]]] = [[] for _ in range(n_states)]
        for s in range(1, n_states):
            for local_i, tr in enumerate(transitions[s]):
                for nid, _ in tr.outcomes:
                    rev_edges[nid].append((s, local_i))

        dist_to_term = [-1] * n_states
        dist_to_term[0] = 0
        # policy_local[s] stores index into transitions[s], or _RESTART_ACTION (-1), or -2 (none)
        policy_local = [-2] * n_states
        bfs_q: deque[int] = deque([0])
        while bfs_q:
            u = bfs_q.popleft()
            du = dist_to_term[u]
            for prev_s, local_i in rev_edges[u]:
                if dist_to_term[prev_s] == -1:
                    dist_to_term[prev_s] = du + 1
                    policy_local[prev_s] = local_i
                    bfs_q.append(prev_s)

        if self.can_restart:
            for s in range(1, n_states):
                if policy_local[s] == -2 and s != normal_id:
                    policy_local[s] = _RESTART_ACTION

        values = [0.0] + [_INF] * (n_states - 1)
        alphas = [0.0] * n_states
        betas = [0.0] * n_states
        restart_cost = _INF

        def _evaluate_policy(
            prev_al: list[float], prev_be: list[float]
        ) -> tuple[list[float], list[float], list[float], float]:
            adj: list[list[int]] = [[] for _ in range(n_states)]
            for s in range(1, n_states):
                pl = policy_local[s]
                if pl >= 0:
                    adj[s] = [nid for nid, _ in packed_trs[s][pl][1] if nid != 0]

            sccs = _tarjan_sccs(n_states, adj)
            al = [0.0] * n_states
            be = [0.0] * n_states

            for comp in sccs:
                if len(comp) == 1:
                    s = comp[0]
                    pl = policy_local[s]
                    if pl == _RESTART_ACTION:
                        al[s] = 0.0
                        be[s] = 1.0
                    elif pl < 0:
                        al[s] = _INF
                        be[s] = 0.0
                    else:
                        base_c, outs = packed_trs[s][pl]
                        p_self = 0.0
                        sum_a = base_c
                        sum_b = 0.0
                        for nid, pr in outs:
                            if nid == s:
                                p_self += pr
                            elif nid != 0:
                                sum_a += pr * al[nid]
                                sum_b += pr * be[nid]
                        denom = 1.0 - p_self
                        if denom <= 1e-15:
                            al[s] = _INF
                            be[s] = 1.0 if self.can_restart else 0.0
                        else:
                            inv_d = 1.0 / denom
                            al[s] = sum_a * inv_d
                            be[s] = sum_b * inv_d
                else:
                    m = len(comp)
                    pos = {node: idx for idx, node in enumerate(comp)}
                    if m <= 320:
                        rows: list[list[tuple[int, float]]] = []
                        rhs_a = [0.0] * m
                        rhs_b = [0.0] * m if self.can_restart else None
                        for idx, s in enumerate(comp):
                            row_entries: list[tuple[int, float]] = [(idx, 1.0)]
                            base_c, outs = packed_trs[s][policy_local[s]]
                            ra = base_c
                            rb = 0.0
                            for nid, pr in outs:
                                j = pos.get(nid)
                                if j is not None:
                                    row_entries.append((j, -pr))
                                elif nid != 0:
                                    ra += pr * al[nid]
                                    if rhs_b is not None:
                                        rb += pr * be[nid]
                            rows.append(row_entries)
                            rhs_a[idx] = ra
                            if rhs_b is not None:
                                rhs_b[idx] = rb
                        sol_a, sol_b = _solve_sparse_linear(m, rows, rhs_a, rhs_b)
                        for idx, s in enumerate(comp):
                            al[s] = sol_a[idx]
                            if rhs_b is not None:
                                be[s] = sol_b[idx]
                    else:
                        # Warm-started Gauss-Seidel fallback only for giant SCCs (m > 320)
                        for s in comp:
                            if prev_al[s] < _INF:
                                al[s] = prev_al[s]
                                be[s] = prev_be[s]
                        for _ in range(600):
                            max_rel = 0.0
                            for s in comp:
                                base_c, outs = packed_trs[s][policy_local[s]]
                                na = base_c
                                nb = 0.0
                                for nid, pr in outs:
                                    if nid != 0:
                                        na += pr * al[nid]
                                        nb += pr * be[nid]
                                ra = abs(na - al[s]) / max(1.0, abs(na))
                                rb = abs(nb - be[s])
                                al[s] = na
                                be[s] = nb
                                if ra > max_rel:
                                    max_rel = ra
                                if rb > max_rel:
                                    max_rel = rb
                            if max_rel < 1e-10:
                                break

            if self.can_restart and normal_id is not None:
                p_succ = 1.0 - be[normal_id]
                if p_succ > 1e-15 and al[normal_id] < _INF:
                    r_val = (self.base_cost_ex + al[normal_id]) / p_succ
                else:
                    r_val = _INF
                vals = [0.0] + [
                    (al[s] + be[s] * r_val) if al[s] < _INF else _INF for s in range(1, n_states)
                ]
            else:
                r_val = _INF
                vals = [0.0] + [al[s] for s in range(1, n_states)]
            return al, be, vals, r_val

        # Pre-pack `(cost_plus_pen, outcomes)` tuples for fast Policy Improvement loop
        packed_trs: list[list[tuple[float, tuple[tuple[int, float], ...]]]] = [
            [(tr.cost_ex + tr.extra_penalty_ex, tr.outcomes) for tr in trs] for trs in transitions
        ]

        # Exact Howard Policy Iteration loop (typically converges in 4-10 iterations!)
        inf = _INF
        can_r = self.can_restart
        for _ in range(25):
            alphas, betas, values, restart_cost = _evaluate_policy(alphas, betas)
            vals = values
            changed = False
            for s in range(1, n_states):
                cur_pl = policy_local[s]
                best_pl = cur_pl
                best_q = vals[s]
                tol = 1e-7 if best_q >= inf else max(1e-7, 1e-8 * abs(best_q))

                if can_r and s != normal_id and restart_cost < best_q - tol:
                    best_q = restart_cost
                    best_pl = _RESTART_ACTION
                    tol = max(1e-7, 1e-8 * abs(best_q))

                for local_i, (base_c, outs) in enumerate(packed_trs[s]):
                    q = base_c
                    for nid, pr in outs:
                        vn = vals[nid]
                        if vn >= inf:
                            q = inf
                            break
                        q += pr * vn
                    if q < best_q - tol:
                        best_q = q
                        best_pl = local_i
                        tol = max(1e-7, 1e-8 * abs(best_q))

                if best_pl != cur_pl:
                    policy_local[s] = best_pl
                    changed = True

            if not changed:
                break

        policy_global = [-2] * n_states
        for s in range(1, n_states):
            pl = policy_local[s]
            if pl == _RESTART_ACTION:
                policy_global[s] = _RESTART_ACTION
            elif pl >= 0:
                policy_global[s] = transitions[s][pl].action_idx

        return MdpSolution(
            states=states,
            state_to_id=state_to_id,
            actions=self.actions,
            transitions=transitions,
            values=values,
            alphas=alphas,
            betas=betas,
            policy=policy_global,
            restart_cost_ex=restart_cost,
            normal_state_id=normal_id,
            init_state_id=init_id,
            can_restart=self.can_restart,
            specs=self.specs,
            full_hit_mask=self.full_hit_mask,
            solver=self,
        )


class CraftingPlanner:
    """Exact single-step evaluator & Bellman Policy-Iteration PoE2 0.5.5 crafting planner."""

    def __init__(self, pool_engine: ModPoolEngine | None = None) -> None:
        self.engine = pool_engine or ModPoolEngine()

    def _coerce_state(
        self,
        base: str | BaseItemEntry,
        ilvl: int,
        starting_state: CraftingState | ParsedItem | None,
    ) -> CraftingState:
        if isinstance(starting_state, CraftingState):
            return starting_state.clone()
        if isinstance(starting_state, ParsedItem):
            return self.engine.parse_state_from_item(starting_state)
        b_entry = base if isinstance(base, BaseItemEntry) else self.engine.resolve_base(base)
        return CraftingState(base=b_entry, ilvl=ilvl, rarity=ItemRarity.NORMAL)

    def _format_action_label(self, lever_name: str, omens: list[str] | tuple[str, ...]) -> str:
        if not omens:
            return lever_name
        return f"{lever_name} + {' + '.join(omens)}"

    def _identify_implicit_protected_mods(
        self,
        state: CraftingState,
        specs: Sequence[TargetSpec],
    ) -> list[CraftingMod]:
        """Identify existing unfractured high-tier mods when caller passed only missing targets."""
        if not state.mods or any(sp.is_satisfied_by(state) for sp in specs):
            return []
        blocked_target_fams = {sp.family_id for sp in specs if sp.is_family_blocked_by_junk(state)}
        return [
            m
            for m in state.mods
            if not m.fractured
            and (m.display_tier <= 3 or m.is_desecrated)
            and not any(f in blocked_target_fams for f in m.families)
        ]

    def _spec_for_existing_mod(self, base_slug: str, mod: CraftingMod) -> TargetSpec:
        """Create an exact `TargetSpec` matching `mod` (and higher tiers in the same ladder)."""
        same_ladder = [
            e
            for e in self.engine.get_mod_tiers(base_slug)
            if e.family_id == mod.family_id
            and e.affix_side == mod.affix_side
            and (
                e.mod_id == mod.mod_id
                or (e.source_pool == "normal" and e.display_tier <= mod.display_tier)
            )
        ]
        if not same_ladder:
            same_ladder = [
                e for e in self.engine.get_mod_tiers(base_slug) if e.mod_id == mod.mod_id
            ]
        mids = frozenset({mod.mod_id, *(e.mod_id for e in same_ladder)})
        return TargetSpec(
            label=f"{mod.stat_text.splitlines()[0]} (<=T{mod.display_tier})",
            affix_side=mod.affix_side,
            mod_type=mod.mod_type,
            family_id=mod.family_id,
            matching_mod_ids=mids,
            matching_entries=tuple(same_ladder),
            max_display_tier=mod.display_tier,
            defaulted_to_t1=False,
        )

    def _estimate_protected_reacquire_penalty(
        self,
        base: BaseItemEntry,
        ilvl: int,
        prot_mods: Sequence[CraftingMod],
        price_book: PriceBook,
        base_cost_ex: float,
        *,
        use_fallback_prices: bool,
    ) -> float:
        """Compute exact pool-derived replacement cost for implicit protected non-target mods."""
        if not prot_mods:
            return 0.0
        norm = CraftingState(base=base, ilvl=ilvl, rarity=ItemRarity.NORMAL)
        trans_lv = self.engine.resolve_lever("Orb of Transmutation")
        trans_c = price_book.price_of(trans_lv, use_category_fallback=use_fallback_prices) or 0.02
        joint_p = 1.0
        for pm in prot_mods:
            ev = self.engine.evaluate_action(norm, {pm.mod_id}, "Orb of Transmutation")
            p_m = max(1e-5, ev.hit_probability)
            joint_p *= p_m
        # Scale by joint odds to reflect true difficulty of re-hitting multiple T1s together
        return min(1_000_000.0, max(500.0, (base_cost_ex + trans_c + 1.0) / max(1e-7, joint_p)))

    def solve_mdp(
        self,
        base: str | BaseItemEntry,
        ilvl: int,
        specs: list[TargetSpec],
        price_book: PriceBook,
        *,
        starting_state: CraftingState | None = None,
        base_cost_ex: float = 0.0,
        can_restart: bool | None = None,
        use_fallback_prices: bool = True,
        protect_existing: bool = True,
        include_normal_anchor: bool = False,
    ) -> MdpSolution:
        """Solve the exact Bellman MDP over `(base, ilvl, specs)` for `plan_craft` & `next_step`."""
        init_state = self._coerce_state(base, ilvl, starting_state)
        eff_can_restart = (
            (starting_state is None or init_state.rarity == ItemRarity.NORMAL)
            if can_restart is None
            else can_restart
        )

        mdp_specs = list(specs)
        extra_prot_mods: list[CraftingMod] = []
        extra_prot_penalty = 0.0

        if protect_existing and starting_state is not None:
            implicit_mods = self._identify_implicit_protected_mods(init_state, specs)
            if implicit_mods:
                # Promote <= 2 implicit protected mods (total <= 3) directly to exact MDP targets
                if len(specs) + len(implicit_mods) <= 3:
                    existing_fams = {sp.family_id for sp in mdp_specs}
                    for pm in implicit_mods:
                        if pm.family_id not in existing_fams:
                            mdp_specs.append(
                                self._spec_for_existing_mod(init_state.base.poe2db_slug, pm)
                            )
                            existing_fams.add(pm.family_id)
                else:
                    extra_prot_mods = implicit_mods
                    extra_prot_penalty = self._estimate_protected_reacquire_penalty(
                        init_state.base,
                        init_state.ilvl,
                        implicit_mods,
                        price_book,
                        base_cost_ex,
                        use_fallback_prices=use_fallback_prices,
                    )

        solver = CraftingMdpSolver(
            self.engine,
            init_state.base,
            init_state.ilvl,
            mdp_specs,
            price_book,
            base_cost_ex,
            can_restart=eff_can_restart,
            use_fallback_prices=use_fallback_prices,
            init_state=init_state,
            extra_protected_mods=extra_prot_mods,
            extra_protected_penalty_ex=extra_prot_penalty,
        )
        return solver.solve(include_normal_anchor=include_normal_anchor)

    def evaluate_step(
        self,
        base: str,
        ilvl: int,
        target_mods: list[str | dict[str, Any] | TargetSpec],
        *,
        starting_state: CraftingState | ParsedItem | None = None,
        lever: str | None = None,
        omens: list[str] | None = None,
        currency_prices_ex: dict[str, float] | None = None,
        use_fallback_prices: bool = True,
        max_collateral_prob: float = 1.0,
        protect_existing_targets: bool = True,
    ) -> list[CraftActionEval]:
        state = self._coerce_state(base, ilvl, starting_state)
        specs = [
            self.engine.resolve_target(state.base.poe2db_slug, t, state.ilvl) for t in target_mods
        ]
        unsatisfied = [sp for sp in specs if not sp.is_satisfied_by(state)]
        active_specs = unsatisfied or specs

        target_ids: set[str] = set()
        for sp in active_specs:
            target_ids.update(sp.matching_mod_ids)

        protected_ids: set[str] = set()
        if protect_existing_targets:
            for sp in specs:
                if sp.is_satisfied_by(state):
                    protected_ids.update(sp.matching_mod_ids)
            if starting_state is not None and not protected_ids and state.mods:
                for m in self._identify_implicit_protected_mods(state, specs):
                    protected_ids.add(m.mod_id)

        price_book = PriceBook.build(currency_prices_ex, use_fallback_prices=use_fallback_prices)

        if lever is not None:
            pairs: list[tuple[str, list[str]]] = [(lever, omens or [])]
        else:
            legal = self.engine.enumerate_legal_actions(
                state, target_ids, include_recovery=False, protected_ids=protected_ids
            )
            pairs = [(a.lever_name, list(a.omens)) for a in legal]

        scored_evals: list[tuple[float, CraftActionEval]] = []
        for lv_name, om_list in pairs:
            res: PoolEvalResult = self.engine.evaluate_action(
                state,
                target_ids,
                lv_name,
                om_list,
                protected_mod_ids=protected_ids,
            )
            if lever is None and res.hit_probability <= 0:
                continue
            if res.collateral_remove_probability > max_collateral_prob:
                continue

            step_cost = price_book.action_cost(
                res.lever, res.omens, use_category_fallback=use_fallback_prices
            )
            if step_cost is None:
                if lever is not None:
                    raise ValueError(
                        f"Missing positive market price for {lv_name!r} (+ {om_list}); "
                        "refusing to price unknown currencies at 0."
                    )
                continue

            exp_att = (1.0 / res.hit_probability) if res.hit_probability > 0 else None
            exp_cost = (step_cost * exp_att) if exp_att is not None else None
            note = res.notes
            if res.collateral_remove_probability > 0:
                col_str = f"collateral_risk={res.collateral_remove_probability:.1%}"
                note = f"{note}; {col_str}" if note else col_str
            elif protect_existing_targets and protected_ids:
                safe_str = "collateral_risk=0.0%"
                note = f"{note}; {safe_str}" if note else safe_str

            lever_id_full = res.lever.lever_id
            if res.omens:
                lever_id_full = "+".join([res.lever.lever_id, *(o.lever_id for o in res.omens)])

            scored_evals.append(
                (
                    res.collateral_remove_probability,
                    CraftActionEval(
                        lever_id=lever_id_full,
                        action_label=self._format_action_label(
                            res.lever.name, [o.name for o in res.omens]
                        ),
                        step_cost_exalted=round(step_cost, 4),
                        hit_probability=round(res.hit_probability, 6),
                        expected_attempts_to_hit=round(exp_att, 3) if exp_att is not None else None,
                        expected_cost_to_hit_exalted=(
                            round(exp_cost, 3) if exp_cost is not None else None
                        ),
                        eligible_pool_weight=res.eligible_pool_weight,
                        target_weight=res.target_weight,
                        notes=note or None,
                    ),
                )
            )

        scored_evals.sort(
            key=lambda item: (
                (0 if item[0] == 0.0 else 1) if (protect_existing_targets and protected_ids) else 0,
                round(item[0], 6) if (protect_existing_targets and protected_ids) else 0.0,
                (
                    item[1].expected_cost_to_hit_exalted
                    if item[1].expected_cost_to_hit_exalted is not None
                    else _INF
                ),
                -item[1].hit_probability,
            )
        )
        return [ev for _, ev in scored_evals]

    def _extract_policy_steps(
        self,
        sol: MdpSolution,
        base_name: str,
        user_specs_count: int,
    ) -> list[CraftPolicyStep]:
        """Extract canonical optimal playbook along the most-likely winning path under `pi*`."""
        steps: list[CraftPolicyStep] = []
        h_prob = [1.0] + [
            max(0.0, 1.0 - sol.betas[s]) if sol.can_restart else 1.0
            for s in range(1, len(sol.states))
        ]
        cur_id = sol.init_state_id
        visited: set[int] = set()
        step_idx = 0

        while cur_id != _TERM_ID and cur_id not in visited and step_idx < 12:
            visited.add(cur_id)
            act_idx = sol.policy[cur_id]
            if act_idx < 0:
                break
            act = sol.actions[act_idx]
            cur_st = sol.states[cur_id]
            assert cur_st is not None
            cur_v = sol.values[cur_id]
            cur_hit_cnt = cur_st[1].bit_count()

            tr = next((t for t in sol.transitions[cur_id] if t.action_idx == act_idx), None)
            if tr is None:
                break

            # Select canonical forward successor by Doob winning weight P(s'|s) * h(s'),
            # prioritizing states that strictly make progress (hit / fracture lock / lower V*) and
            # avoiding vanishingly rare miracle teleports or revisiting visited states.
            candidates: list[tuple[float, float, int, float]] = []
            for nid, pr in tr.outcomes:
                if nid == cur_id or nid in visited:
                    continue
                win_mass = pr * h_prob[nid]
                vn = sol.values[nid]
                # Prefer outcomes that actually win with meaningful conditional share
                candidates.append((win_mass, -vn, nid, pr))
            if not candidates:
                break
            # Among outcomes that advance state (prefer hitting a target or locking fracture when
            # its winning share is within 5x of the top winning path, else follow dominant path)
            candidates.sort(reverse=True)
            top_win = candidates[0][0]
            best_nxt = candidates[0][2]
            for wm, _neg_v, nid, _pr in candidates:
                if top_win > 0.0 and wm < 0.20 * top_win:
                    break
                if nid == _TERM_ID:
                    best_nxt = _TERM_ID
                    break
                nst = sol.states[nid]
                assert nst is not None
                if nst[1].bit_count() > cur_hit_cnt or nst[7] > cur_st[7]:
                    best_nxt = nid
                    break

            best_nxt_v = sol.values[best_nxt]
            p_progress = sum(
                pr
                for nid, pr in tr.outcomes
                if nid == best_nxt or (nid != cur_id and sol.values[nid] <= best_nxt_v + 1e-6)
            )

            step_idx += 1
            rarity_label = _INT_TO_RARITY[cur_st[0]].value.capitalize()
            hit_now = cur_hit_cnt
            locked_now = cur_st[7] != 0
            when_desc = (
                f"{rarity_label} {base_name} "
                f"({min(hit_now, user_specs_count)}/{user_specs_count} targets hit"
                + (", fractured" if locked_now else "")
                + f", {cur_st[3]}P/{cur_st[4]}S)"
            )
            miss_actions = {
                sol.policy[nid]
                for nid, _ in tr.outcomes
                if nid != _TERM_ID and nid != best_nxt and sol.values[nid] >= cur_v - 1e-6
            }
            if locked_now:
                on_miss = "repeat_on_fractured_base"
            elif not sol.can_restart:
                on_miss = "repair_or_whittle"
            elif miss_actions == {_RESTART_ACTION}:
                on_miss = "restart_base"
            elif _RESTART_ACTION in miss_actions:
                on_miss = "restart_base_or_continue"
            else:
                on_miss = "continue_policy"

            steps.append(
                CraftPolicyStep(
                    step_index=step_idx,
                    when_state=when_desc,
                    recommended_action=act.label,
                    lever_ids=list(act.lever_ids),
                    step_cost_exalted=round(act.cost_ex, 4),
                    transition_probability=round(min(1.0, max(0.0, p_progress)), 6),
                    on_miss=on_miss,
                )
            )
            cur_id = best_nxt

        return steps

    def _simulate_tail_risk_costs(
        self,
        sol: MdpSolution,
        init_state: CraftingState,
        base_cost_ex: float,
        *,
        n_sims: int,
        seed: int,
    ) -> tuple[float, float, float]:
        """Compute `(p50, p80, p95)` via Monte Carlo rollouts under optimal policy `pi*(s)`."""
        rng = random.Random(seed)
        all_target_ids = {mid for sp in sol.specs for mid in sp.matching_mod_ids}
        init_id = sol.init_state_id
        exact_v = (
            sol.restart_cost_ex
            if (sol.can_restart and init_id == sol.normal_state_id)
            else base_cost_ex + sol.values[init_id]
        )

        if init_id == _TERM_ID:
            return 0.0, 0.0, 0.0

        # Deterministic zero-variance fast check (p_succ == 1.0 and every policy step is p == 1.0)
        p_succ_exact = max(0.0, min(1.0, 1.0 - sol.betas[init_id])) if sol.can_restart else 1.0
        if p_succ_exact >= 1.0 - 1e-12:
            # Verify whether the optimal policy is strictly deterministic (zero variance)
            cur = init_id
            det_cost = base_cost_ex
            is_det = True
            seen_d: set[int] = set()
            while cur != _TERM_ID:
                if cur in seen_d:
                    is_det = False
                    break
                seen_d.add(cur)
                a_idx = sol.policy[cur]
                if a_idx < 0:
                    is_det = False
                    break
                tr = next(t for t in sol.transitions[cur] if t.action_idx == a_idx)
                if len(tr.outcomes) != 1 or abs(tr.outcomes[0][1] - 1.0) > 1e-9:
                    is_det = False
                    break
                det_cost += tr.cost_ex
                cur = tr.outcomes[0][0]
            if is_det:
                return det_cost, det_cost, det_cost

        # Concrete-kernel single-base rollout under optimal policy pi*(s)
        def _run_concrete_attempt() -> tuple[bool, float]:
            st = init_state.clone()
            spend = base_cost_ex
            max_steps = 250 if not sol.can_restart else 20
            for _ in range(max_steps):
                abs_st = sol.solver.abstract_state(st)
                if abs_st[1] == sol.full_hit_mask:
                    return True, spend
                act = sol.action_for_state(abs_st)
                if act is None:
                    return False, spend
                spend += act.cost_ex
                st = self.engine.sample_transition(
                    st, act.lever.name, [o.name for o in act.omens], all_target_ids, rng
                )
            return False, spend

        # Conditional-on-success rollout via Doob h-transform of pi*(s) (for rare crafts)
        h_prob = [1.0] + [
            max(0.0, 1.0 - sol.betas[s]) if sol.can_restart else 1.0
            for s in range(1, len(sol.states))
        ]

        def _sample_success_attempt_cost() -> float:
            cur = init_id
            spend = base_cost_ex
            for _ in range(500):
                if cur == _TERM_ID:
                    return spend
                a_idx = sol.policy[cur]
                if a_idx < 0:
                    return spend
                tr = next(t for t in sol.transitions[cur] if t.action_idx == a_idx)
                spend += tr.cost_ex
                weighted_next = [
                    (nid, pr * h_prob[nid]) for nid, pr in tr.outcomes if pr * h_prob[nid] > 0.0
                ]
                tot = sum(w for _, w in weighted_next)
                if tot <= 0.0:
                    return spend
                r = rng.uniform(0.0, tot)
                acc = 0.0
                picked = weighted_next[-1][0]
                for nid, w in weighted_next:
                    acc += w
                    if r <= acc:
                        picked = nid
                        break
                cur = picked
            return spend

        # Run bounded concrete kernel rollouts (<3ms) to collect empirical fail/succ samples
        concrete_budget = min(40, max(16, n_sims // 25))
        fail_costs: list[float] = []
        succ_costs: list[float] = []
        for _ in range(concrete_budget):
            ok, c_att = _run_concrete_attempt()
            if ok:
                succ_costs.append(c_att)
                if len(succ_costs) >= 20 and (not sol.can_restart or len(fail_costs) >= 20):
                    break
            else:
                fail_costs.append(c_att)

        # Build n_sims tail-risk samples using exact renewal-reward geometry under pi*(s)
        completed: list[float] = []
        if not sol.can_restart:
            completed.extend(succ_costs)
            while len(completed) < n_sims:
                completed.append(_sample_success_attempt_cost())
        else:
            if len(succ_costs) < 20:
                for _ in range(32):
                    succ_costs.append(_sample_success_attempt_cost())
            mean_succ = sum(succ_costs) / len(succ_costs)
            mean_attempt = base_cost_ex + sol.alphas[init_id]
            beta_0 = max(0.0, min(1.0, sol.betas[init_id]))
            # Exact unbiased mean fail cost from Bellman renewal identity:
            # E[C_attempt] = p_succ * E[C|succ] + beta_0 * E[C|fail]
            if beta_0 > 1e-12:
                exact_mean_fail = max(
                    base_cost_ex, (mean_attempt - p_succ_exact * mean_succ) / beta_0
                )
            else:
                exact_mean_fail = base_cost_ex
            if fail_costs:
                emp_mean = sum(fail_costs) / len(fail_costs)
                # Preserve exact Bellman mean while keeping empirical dispersion when available
                scale_f = (exact_mean_fail / emp_mean) if emp_mean > 1e-9 else 1.0
                adj_fails = [x * scale_f for x in fail_costs]
                var_fail = sum((x - exact_mean_fail) ** 2 for x in adj_fails) / len(adj_fails)
                std_fail = math.sqrt(var_fail)
            else:
                adj_fails = []
                std_fail = 0.0

            log_q = math.log(max(1e-15, beta_0)) if beta_0 > 0.0 else -1.0
            for _ in range(n_sims):
                if p_succ_exact >= 1.0 - 1e-12 or beta_0 <= 1e-15:
                    k_fails = 0
                else:
                    u = max(1e-15, rng.random())
                    k_fails = int(math.floor(math.log(u) / log_q))
                c_succ = rng.choice(succ_costs)
                if k_fails == 0:
                    c_fail_sum = 0.0
                elif adj_fails and k_fails <= 16:
                    c_fail_sum = sum(rng.choice(adj_fails) for _ in range(k_fails))
                elif std_fail > 0.0:
                    c_fail_sum = max(
                        0.0,
                        k_fails * exact_mean_fail
                        + math.sqrt(k_fails) * std_fail * rng.gauss(0.0, 1.0),
                    )
                else:
                    c_fail_sum = k_fails * exact_mean_fail
                completed.append(c_fail_sum + c_succ)

        completed.sort()
        p50 = _percentile(completed, 0.50)
        p80 = _percentile(completed, 0.80)
        p95 = _percentile(completed, 0.95)
        if not math.isfinite(p50):
            p50 = p80 = p95 = exact_v
        return p50, p80, p95

    def plan_craft(
        self,
        base: str,
        ilvl: int = 82,
        target_mods: list[str | dict[str, Any] | TargetSpec] | None = None,
        currency_prices_ex: dict[str, float] | None = None,
        *,
        starting_state: CraftingState | ParsedItem | None = None,
        base_cost_ex: float = 0.0,
        buy_price_ex: float | None = None,
        trade_url: str | None = None,
        league: str = DEFAULT_LEAGUE,
        n_sims: int = 3000,
        seed: int = 42,
        use_fallback_prices: bool = True,
    ) -> CraftPlanResult:
        if not target_mods:
            raise ValueError("plan_craft requires at least 1 target modifier.")

        init_state = self._coerce_state(base, ilvl, starting_state)
        specs = [
            self.engine.resolve_target(init_state.base.poe2db_slug, t, init_state.ilvl)
            for t in target_mods
        ]

        req_p = sum(1 for s in specs if s.affix_side == AffixSide.PREFIX)
        req_s = sum(1 for s in specs if s.affix_side == AffixSide.SUFFIX)
        if req_p > init_state.base.max_prefixes or req_s > init_state.base.max_suffixes:
            raise ValueError(
                f"Targets require {req_p}P/{req_s}S, exceeding {init_state.base.name} "
                f"slot limits ({init_state.base.max_prefixes}P/{init_state.base.max_suffixes}S)."
            )
        fam_sides = [s.family_id for s in specs]
        if len(set(fam_sides)) < len(fam_sides):
            raise ValueError(
                f"Target modifiers share mutually-exclusive family_id in {fam_sides!r} "
                "and cannot coexist on the same item."
            )

        price_book = PriceBook.build(currency_prices_ex, use_fallback_prices=use_fallback_prices)
        warnings: list[str] = []
        if price_book.used_fallback:
            warnings.append(
                "Used reference Patch 0.5.5 fallback currency quotes for unpriced items; "
                "pass live EconomyService prices for real-time market accuracy."
            )

        unmeasured_specs = [
            sp.label
            for sp in specs
            if any(e.weight_confidence == "equal_unmeasured" for e in sp.matching_entries)
        ]
        if unmeasured_specs:
            joined_specs = ", ".join(unmeasured_specs)
            warnings.append(
                f"Uniform tier weights assumed on non-recombinatable pool for: {joined_specs}."
            )

        # Surface T2-T4 Essence shortcuts whenever unqualified targets defaulted to <=T1
        warnings.extend(
            self.engine.find_essence_tier_shortcuts(init_state.base, init_state.ilvl, specs)
        )

        candidate_actions = self.evaluate_step(
            init_state.base.name,
            init_state.ilvl,
            specs,
            starting_state=init_state,
            currency_prices_ex=currency_prices_ex,
            use_fallback_prices=use_fallback_prices,
            max_collateral_prob=0.0 if starting_state is None else 1.0,
        )[:8]

        # Exact Howard Policy Iteration Bellman MDP solve
        sol = self.solve_mdp(
            init_state.base,
            init_state.ilvl,
            specs,
            price_book,
            starting_state=init_state if starting_state is not None else None,
            base_cost_ex=base_cost_ex,
            can_restart=(starting_state is None or init_state.rarity == ItemRarity.NORMAL),
            use_fallback_prices=use_fallback_prices,
            protect_existing=True,
        )

        policy_steps = self._extract_policy_steps(sol, init_state.base.name, len(specs))

        if sol.init_state_id == _TERM_ID:
            exp_cost_ex = 0.0
            p_succ_eff = 1.0
        elif sol.can_restart and sol.init_state_id == sol.normal_state_id:
            exp_cost_ex = sol.restart_cost_ex
            p_succ_eff = max(1e-9, min(1.0, 1.0 - sol.betas[sol.init_state_id]))
        else:
            exp_cost_ex = base_cost_ex + sol.values[sol.init_state_id]
            p_succ_eff = (
                max(1e-9, min(1.0, 1.0 - sol.betas[sol.init_state_id])) if sol.can_restart else 1.0
            )

        if not math.isfinite(exp_cost_ex):
            exp_cost_ex = 0.0
            p50 = p80 = p95 = 0.0
            warnings.append("No finite-cost crafting path found from the current item state.")
        else:
            p50, p80, p95 = self._simulate_tail_risk_costs(
                sol, init_state, base_cost_ex, n_sims=n_sims, seed=seed
            )

        exp_div = (
            exp_cost_ex / price_book.divine_rate_ex
            if (price_book.divine_rate_ex is not None and price_book.divine_rate_ex > 0)
            else None
        )

        trade_cmp: TradeVsCraftComparison | None = None
        if buy_price_ex is not None:
            diff = buy_price_ex - exp_cost_ex
            if abs(diff) <= 0.05 * max(buy_price_ex, exp_cost_ex, 1.0):
                rec = "tie"
                rationale = (
                    f"Market price ({buy_price_ex:.1f} Ex) is within 5% of expected craft cost "
                    f"({exp_cost_ex:.1f} Ex); buying avoids p80 tail risk ({p80:.1f} Ex)."
                )
            elif buy_price_ex < exp_cost_ex:
                rec = "buy"
                rationale = (
                    f"Buy on market: saves {exp_cost_ex - buy_price_ex:.1f} Ex on average vs "
                    f"crafting ({exp_cost_ex:.1f} Ex expected, {p80:.1f} Ex p80)."
                )
            else:
                rec = "craft"
                rationale = (
                    f"Craft it: expected cost ({exp_cost_ex:.1f} Ex, p80={p80:.1f} Ex) saves "
                    f"{buy_price_ex - exp_cost_ex:.1f} Ex vs market ({buy_price_ex:.1f} Ex)."
                )
            trade_cmp = TradeVsCraftComparison(
                recommendation=rec,
                market_price_exalted=round(buy_price_ex, 2),
                expected_craft_exalted=round(exp_cost_ex, 2),
                savings_exalted=round(diff, 2),
                trade_url=trade_url,
                rationale=rationale,
            )

        return CraftPlanResult(
            base_type=init_state.base.name,
            item_level=init_state.ilvl,
            league=league,
            target_descriptions=[s.label for s in specs],
            base_cost_exalted=round(base_cost_ex, 3),
            expected_cost_exalted=round(exp_cost_ex, 2),
            expected_cost_divine=round(exp_div, 3) if exp_div is not None else None,
            p50_cost_exalted=round(p50, 2),
            p80_cost_exalted=round(p80, 2),
            p95_cost_exalted=round(p95, 2),
            success_probability_per_base=round(p_succ_eff, 6),
            policy_steps=policy_steps,
            candidate_actions=candidate_actions,
            trade_vs_craft=trade_cmp,
            warnings=warnings,
        )
