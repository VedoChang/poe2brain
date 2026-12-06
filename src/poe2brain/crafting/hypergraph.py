# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Hypergraph Stochastic Shortest Path (SSP) v2 PoE2 0.5.5 crafting solver.

Supports:
- Conjunctive ``--want`` targets combined with disjunctive ``M-of-N`` ``--flex`` target groups
- ``--jackpot`` high-value alternative hits with stop-and-sell resale credit (``resale_ex``)
- Compressed hypergraph state transitions over active Patch 0.5.5 currency/omen/essence/bone levers
- Exact Tarjan-SCC sparse-linear Howard Policy Iteration for expected cost, clicks, and restarts
- Multi-profile Pareto recommendations: ``optimal_ev``, ``safe_steady``, and ``low_click``
- Exact continue-vs-restart stop-loss evaluation from any half-crafted item state
"""

from __future__ import annotations

import math
import random
import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting.planner import (
    _INT_TO_RARITY,
    _RARITY_TO_INT,
    MdpAction,
    PriceBook,
    _percentile,
    _tarjan_sccs,
)
from poe2brain.crafting.pool import (
    AffixSide,
    BaseItemEntry,
    CraftingMod,
    CraftingState,
    LeverEntry,
    ModEntry,
    ModPoolEngine,
    OperatorKind,
    TargetSpec,
    exact_three_choice_unveil_prob,
)
from poe2brain.models.crafting import (
    CraftActionEval,
    CraftPlanV2Result,
    CraftPolicyStep,
    CraftProfilePlan,
    FlexTargetGroupResult,
    JackpotValuationResult,
    TradeVsCraftComparison,
)
from poe2brain.models.items import ItemRarity, ParsedItem

__all__ = [
    "FlexGroupSpec",
    "HyperState",
    "HypergraphPlanSolution",
    "HypergraphSspSolver",
    "JackpotSpec",
    "parse_flex_expression",
    "parse_jackpot_expression",
    "plan_craft_v2",
]

# Compressed Hypergraph SSP state tuple:
# (rarity_int, hit_mask, blocked_mask, p_cnt, s_cnt, desec_flag,
#  jackpot_idx, has_fractured, locked_hit_mask, can_whittle_safely)
# where rarity_int in {0: NORMAL, 1: MAGIC, 2: RARE},
# desec_flag in {0: none, 1: desec_junk_p, 2: desec_junk_s, 3: desec_hit},
# jackpot_idx in {-1: none, 0..J-1: highest-value active jackpot mod on item}.
HyperState = tuple[int, int, int, int, int, int, int, bool, int, bool]

_TERM_ID = 0
_RESTART_ACTION = -1
_UNREACHABLE_ACTION = -2
_SELL_JACKPOT_ACTION = -3
_INF = float("inf")

_FLEX_COUNT_PREFIX_RE = re.compile(r"^\s*(\d+)\s*:\s*(.+)$")
_JACKPOT_PRICE_RE = re.compile(
    r"^(?P<mod>.+?)\s*:\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>ex|exalt|exalted|d|div|divine)?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class FlexGroupSpec:
    required_count: int
    expression: str
    atom_indices: tuple[int, ...]
    atom_mask: int
    alternatives: tuple[TargetSpec, ...]


@dataclass(frozen=True, slots=True)
class JackpotSpec:
    spec: TargetSpec
    resale_ex: float
    pricing_source: Literal["explicit", "auto_estimated"] = "explicit"


@dataclass(slots=True)
class _HyperPoolBucket:
    w_p: int
    w_s: int
    hit_w: tuple[int, ...]
    blk_w: tuple[int, ...]
    jackpot_w: tuple[int, ...]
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
class _HyperTransition:
    action_idx: int
    cost_ex: float
    outcomes: tuple[tuple[int, float], ...]
    extra_penalty_ex: float = 0.0
    collateral_brick_prob: float = 0.0


@dataclass(slots=True)
class _PolicyEvalMetrics:
    policy_local: list[int]
    values_net: list[float]
    alphas_gross: list[float]
    alphas_credit: list[float]
    alphas_clicks: list[float]
    betas: list[float]
    gammas: list[list[float]]  # gammas[j][s] = prob of stopping on jackpot j before goal
    restart_net_ex: float
    restart_gross_ex: float
    restart_credit_ex: float
    restart_clicks: float
    restart_restarts: float
    p_goal_normal: float
    p_jackpot_normal: float
    p_jackpot_by_idx: tuple[float, ...]
    credit_by_jackpot_idx: tuple[float, ...]


@dataclass(slots=True)
class HypergraphPlanSolution:
    states: list[HyperState | None]
    state_to_id: dict[HyperState, int]
    actions: list[MdpAction]
    transitions: list[list[_HyperTransition]]
    normal_state_id: int | None
    init_state_id: int
    can_restart: bool
    want_specs: list[TargetSpec]
    flex_groups: list[FlexGroupSpec]
    atom_specs: list[TargetSpec]
    jackpots: list[JackpotSpec]
    solver: HypergraphSspSolver
    optimal_metrics: _PolicyEvalMetrics

    def q_value_for_action(
        self,
        state_id: int,
        lever_name: str,
        omens: Sequence[str],
        metrics: _PolicyEvalMetrics | None = None,
    ) -> tuple[float, float, float, float] | None:
        """Return `(q_net_ex, miss_cost_ex, progress_prob, jackpot_prob)` for an action."""
        met = metrics or self.optimal_metrics
        key_om = tuple(omens)
        for tr in self.transitions[state_id]:
            if tr.action_idx < 0:
                continue
            act = self.actions[tr.action_idx]
            if act.lever.name == lever_name and tuple(o.name for o in act.omens) == key_om:
                return self._decompose_q(state_id, tr, met)
        return None

    def _decompose_q(
        self,
        state_id: int,
        tr: _HyperTransition,
        met: _PolicyEvalMetrics,
    ) -> tuple[float, float, float, float]:
        cur_st = self.states[state_id]
        cur_prog = self.solver._goal_progress_score(cur_st[1]) if cur_st is not None else 0
        q_net = tr.cost_ex + tr.extra_penalty_ex
        p_prog = 0.0
        p_jp = 0.0
        miss_ev = tr.extra_penalty_ex
        for nid, prob in tr.outcomes:
            vn = met.values_net[nid]
            q_net += prob * vn
            if nid == _TERM_ID:
                p_prog += prob
            else:
                nst = self.states[nid]
                if nst is not None:
                    if nst[6] >= 0 and (cur_st is None or cur_st[6] < 0):
                        p_jp += prob
                    if self.solver._goal_progress_score(nst[1]) > cur_prog:
                        p_prog += prob
                    else:
                        miss_ev += prob * max(0.0, vn)
        return q_net, miss_ev, p_prog, p_jp


def _guard_removed_lever_in_target(engine: ModPoolEngine, text: str) -> None:
    low = text.lower()
    if "homogenis" in low or "homogeniz" in low or "recombinat" in low:
        engine.resolve_lever(text)


def parse_flex_expression(expr: str) -> tuple[int, list[str]]:
    """Parse a disjunctive M-of-N flex target expression.

    Accepted formats:
    - ``"2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"``
    - ``"T1 Fire Resistance|T1 Cold Resistance"`` (defaults to ``M = 1``)
    """
    raw = expr.strip()
    if not raw:
        raise ValueError("Flex target expression cannot be empty.")

    m = _FLEX_COUNT_PREFIX_RE.match(raw)
    if m:
        required_count = int(m.group(1))
        body = m.group(2).strip()
    else:
        required_count = 1
        body = raw

    alts = [part.strip() for part in body.split("|") if part.strip()]
    if not alts:
        raise ValueError(f"Flex target {expr!r} must include at least one modifier alternative.")
    if required_count < 1 or required_count > len(alts):
        raise ValueError(
            f"Flex target {expr!r} requires M={required_count} of N={len(alts)} alternatives "
            f"(must satisfy 1 <= M <= N)."
        )
    return required_count, alts


def parse_jackpot_expression(
    expr: str,
    *,
    divine_rate_ex: float | None = None,
) -> tuple[str, float | None]:
    """Parse jackpot specs like ``'T1 Chaos Resistance:150'`` or ``'T1 Chaos Resistance'``."""
    raw = expr.strip()
    if not raw:
        raise ValueError("Jackpot expression cannot be empty.")
    m = _JACKPOT_PRICE_RE.match(raw)
    if not m:
        return raw, None

    mod_q = m.group("mod").strip()
    num = float(m.group("num"))
    unit = (m.group("unit") or "ex").lower()
    if num <= 0:
        raise ValueError(f"Jackpot resale value must be positive in {expr!r}, got {num}.")
    if unit in ("d", "div", "divine"):
        rate = divine_rate_ex if (divine_rate_ex is not None and divine_rate_ex > 0) else 450.0
        return mod_q, num * rate
    return mod_q, num


def _estimate_jackpot_resale_ex(
    engine: ModPoolEngine,
    base: BaseItemEntry,
    ilvl: int,
    spec: TargetSpec,
    price_book: PriceBook,
    base_cost_ex: float,
) -> float:
    """Conservatively auto-estimate positive resale value for a named jackpot mod."""
    probe = CraftingState(base=base, ilvl=ilvl, rarity=ItemRarity.RARE)
    elig = engine.eligible_pool(
        probe,
        source_pool="normal",
        target_rarity=ItemRarity.RARE,
        side_constraint=spec.affix_side,
        min_mod_level=1,
    )
    tot_w = sum(w for _, w in elig)
    hit_w = sum(w for m, w in elig if m.mod_id in spec.matching_mod_ids)
    p_hit = (hit_w / tot_w) if (tot_w > 0 and hit_w > 0) else 0.01
    exalt_lv = engine.resolve_lever("Exalted Orb")
    exalt_c = price_book.price_of(exalt_lv, use_category_fallback=True) or 1.0
    # Discounted market resale (~30% of single-mod rolling difficulty, clamped to realistic band)
    est = 0.30 * (max(1.0, base_cost_ex) + exalt_c) / max(0.002, p_hit)
    return round(max(10.0, min(600.0, est)), 1)


def _solve_multi_rhs_linear(
    n: int,
    rows: list[list[tuple[int, float]]],
    rhs_list: list[list[float]],
) -> list[list[float]]:
    """Single-elimination sparse-row Gaussian solver for multiple RHS vectors simultaneously."""
    mat: list[list[float]] = [[0.0] * n for _ in range(n)]
    for i, entries in enumerate(rows):
        row_i = mat[i]
        for j, val in entries:
            row_i[j] += val
    rhs = [vec[:] for vec in rhs_list]
    n_rhs = len(rhs)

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
            for vec in rhs:
                vec[col], vec[piv] = vec[piv], vec[col]
        row_c = mat[col]
        inv_d = 1.0 / row_c[col]
        nz_cols = [c for c in range(col + 1, n) if row_c[c] != 0.0]
        rc_vals = [rhs[k][col] for k in range(n_rhs)]
        for r in range(col + 1, n):
            row_r = mat[r]
            v_rc = row_r[col]
            if v_rc == 0.0:
                continue
            factor = v_rc * inv_d
            row_r[col] = 0.0
            for c in nz_cols:
                row_r[c] -= factor * row_c[c]
            for k in range(n_rhs):
                rhs[k][r] -= factor * rc_vals[k]

    sols = [[0.0] * n for _ in range(n_rhs)]
    for r in range(n - 1, -1, -1):
        row_r = mat[r]
        diag = row_r[r]
        if abs(diag) <= 1e-15:
            continue
        inv_d = 1.0 / diag
        nz_tail = [(c, row_r[c]) for c in range(r + 1, n) if row_r[c] != 0.0]
        for k in range(n_rhs):
            acc = rhs[k][r]
            sk = sols[k]
            for c, v in nz_tail:
                acc -= v * sk[c]
            sk[r] = acc * inv_d
    return sols


class HypergraphSspSolver:
    """Exact Hypergraph Stochastic Shortest Path solver with M-of-N flex & jackpot credit."""

    def __init__(
        self,
        engine: ModPoolEngine,
        base: BaseItemEntry,
        ilvl: int,
        *,
        want_specs: Sequence[TargetSpec],
        flex_raw_groups: Sequence[tuple[int, str, Sequence[TargetSpec]]],
        jackpots: Sequence[JackpotSpec],
        price_book: PriceBook,
        base_cost_ex: float,
        can_restart: bool,
        use_fallback_prices: bool,
        init_state: CraftingState,
        extra_protected_mods: Sequence[CraftingMod] = (),
        extra_protected_penalty_ex: float = 0.0,
    ) -> None:
        self.engine = engine
        self.base = base
        self.ilvl = ilvl
        self.price_book = price_book
        self.base_cost_ex = float(base_cost_ex)
        self.can_restart = can_restart
        self.use_fallback_prices = use_fallback_prices
        self.init_state = init_state
        self.max_p = base.max_prefixes
        self.max_s = base.max_suffixes
        self.use_catalyst = bool(init_state.quality > 0 and init_state.catalyst_tag)
        self.catalyst_tag = init_state.catalyst_tag
        self.quality = init_state.quality

        # Build deduplicated atom table: want atoms first, then flex alternatives
        atom_specs: list[TargetSpec] = []
        atom_key_to_idx: dict[tuple[str, frozenset[str]], int] = {}
        fam_to_atom_idx: dict[str, int] = {}

        def _register_atom(sp: TargetSpec, *, is_want: bool) -> int:
            key = (sp.family_id, sp.matching_mod_ids)
            if key in atom_key_to_idx:
                if is_want:
                    raise ValueError(f"Duplicate conjunctive target for family {sp.family_id!r}.")
                return atom_key_to_idx[key]
            if sp.family_id in fam_to_atom_idx:
                raise ValueError(
                    f"Conflicting tier specifications for mutually-exclusive family "
                    f"{sp.family_id!r}; combine them into one tier target."
                )
            idx = len(atom_specs)
            atom_specs.append(sp)
            atom_key_to_idx[key] = idx
            fam_to_atom_idx[sp.family_id] = idx
            return idx

        want_indices: list[int] = []
        for sp in want_specs:
            want_indices.append(_register_atom(sp, is_want=True))

        compiled_flex: list[FlexGroupSpec] = []
        for req_cnt, expr, alts in flex_raw_groups:
            grp_indices: list[int] = []
            for alt in alts:
                idx = _register_atom(alt, is_want=False)
                if idx not in grp_indices:
                    grp_indices.append(idx)
            if req_cnt > len(grp_indices):
                raise ValueError(
                    f"Flex target {expr!r} requires {req_cnt} distinct alternatives, "
                    f"but only {len(grp_indices)} unique families were resolved."
                )
            grp_mask = sum(1 << i for i in grp_indices)
            compiled_flex.append(
                FlexGroupSpec(
                    required_count=req_cnt,
                    expression=expr,
                    atom_indices=tuple(grp_indices),
                    atom_mask=grp_mask,
                    alternatives=tuple(atom_specs[i] for i in grp_indices),
                )
            )

        self.want_specs: list[TargetSpec] = list(want_specs)
        self.want_indices: tuple[int, ...] = tuple(want_indices)
        self.want_mask: int = sum(1 << i for i in want_indices)
        self.flex_groups: list[FlexGroupSpec] = compiled_flex
        self.atom_specs: list[TargetSpec] = atom_specs
        self.k: int = len(atom_specs)
        if self.k == 0:
            raise ValueError("Hypergraph solver requires at least one want or flex target.")

        # Validate slot feasibility (minimum prefixes/suffixes needed by want + flex)
        self._validate_slot_feasibility()

        # Filter jackpots: exclude any jackpot whose family overlaps a want atom
        want_fams = {sp.family_id for sp in self.want_specs}
        all_atom_fams = {sp.family_id for sp in self.atom_specs}
        clean_jackpots: list[JackpotSpec] = []
        seen_jp_fams: set[str] = set()
        for jp in sorted(jackpots, key=lambda j: -j.resale_ex):
            if jp.spec.family_id in want_fams or jp.spec.family_id in seen_jp_fams:
                continue
            if jp.spec.family_id in all_atom_fams:
                continue
            seen_jp_fams.add(jp.spec.family_id)
            clean_jackpots.append(jp)
        self.jackpots: list[JackpotSpec] = clean_jackpots
        self.n_jackpots: int = len(clean_jackpots)
        self.jackpot_is_prefix: tuple[bool, ...] = tuple(
            jp.spec.affix_side == AffixSide.PREFIX for jp in clean_jackpots
        )
        self.jackpot_fams: tuple[str, ...] = tuple(jp.spec.family_id for jp in clean_jackpots)
        self.jackpot_ids: tuple[frozenset[str], ...] = tuple(
            jp.spec.matching_mod_ids for jp in clean_jackpots
        )
        self.jackpot_resales: tuple[float, ...] = tuple(jp.resale_ex for jp in clean_jackpots)

        self.spec_is_prefix: tuple[bool, ...] = tuple(
            sp.affix_side == AffixSide.PREFIX for sp in self.atom_specs
        )
        self.spec_fams: tuple[str, ...] = tuple(sp.family_id for sp in self.atom_specs)
        self.spec_ids: tuple[frozenset[str], ...] = tuple(
            sp.matching_mod_ids for sp in self.atom_specs
        )
        self.spec_adds_no_tags: tuple[tuple[str, ...], ...] = tuple(
            tuple(sorted(t for t in sp.matching_entries[0].adds_tags if t.startswith("no_")))
            if sp.matching_entries
            else ()
            for sp in self.atom_specs
        )

        # Required levels for Whittling calculation
        hit_lvls: list[int] = []
        for sp in self.atom_specs:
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

        all_atom_ids = {mid for sp in self.atom_specs for mid in sp.matching_mod_ids}
        self.fixed_frac_junk_p = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_atom_ids and m.affix_side == AffixSide.PREFIX
        )
        self.fixed_frac_junk_s = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_atom_ids and m.affix_side == AffixSide.SUFFIX
        )
        self.fixed_extra_fams: frozenset[str] = frozenset(
            f
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_atom_ids
            for f in m.families
        ) | frozenset(f for m in extra_protected_mods for f in m.families)
        self.imp_prot_p = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.PREFIX
        )
        self.imp_prot_s = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.SUFFIX
        )
        self.imp_min_lvl = min((m.required_level for m in extra_protected_mods), default=999)
        self.imp_penalty_ex = float(extra_protected_penalty_ex)

        base_no = {t for t in base.tags if t.startswith("no_")}
        for m in init_state.mods:
            if m.fractured and m.mod_id not in all_atom_ids:
                base_no.update(t for t in m.adds_tags if t.startswith("no_"))
        self.base_no_tags: tuple[str, ...] = tuple(sorted(base_no))

        # Track exact blocked_mask on want atoms always, and on flex atoms when total <= 4
        normal_mods = engine.get_mod_tiers(base.poe2db_slug, "normal")
        has_blk = [False] * self.k
        for i, sp in enumerate(self.atom_specs):
            for m in normal_mods:
                if (
                    m.required_level <= ilvl
                    and m.weight > 0
                    and m.family_id == sp.family_id
                    and m.mod_id not in sp.matching_mod_ids
                ):
                    has_blk[i] = True
                    break
        if self.k <= 4:
            self.track_blocked_mask = sum((1 << i) for i in range(self.k) if has_blk[i])
        else:
            self.track_blocked_mask = sum((1 << i) for i in self.want_indices if has_blk[i])

        self._no_tags_cache: dict[int, tuple[str, ...]] = {}
        self._pool_cache: dict[tuple[Any, ...], _HyperPoolBucket] = {}
        self._single_draw_cache: dict[tuple[Any, ...], list[tuple[HyperState, float]]] = {}
        self._alchemy_cache: dict[AffixSide | None, list[tuple[HyperState, float]]] = {}
        self._unveil_cache: dict[
            tuple[Any, ...],
            tuple[float, list[tuple[int, float]], list[tuple[int, float]], float, float],
        ] = {}

        self.actions: list[MdpAction] = self._compile_actions()
        self._actions_normal = [
            a for a in self.actions if a.kind in (OperatorKind.TRANSMUTE, OperatorKind.ALCHEMY)
        ]
        self._actions_magic = [
            a
            for a in self.actions
            if a.kind
            in (
                OperatorKind.AUGMENT,
                OperatorKind.REGAL,
                OperatorKind.REGULAR_ESSENCE,
                OperatorKind.ALCHEMY,
            )
            or (a.kind == OperatorKind.ANNUL and not a.has_light and a.side_con is None)
        ]
        self._actions_rare_exalt = [a for a in self.actions if a.kind == OperatorKind.EXALT]
        self._actions_rare_chaos = [a for a in self.actions if a.kind == OperatorKind.CHAOS]
        self._actions_rare_annul = [a for a in self.actions if a.kind == OperatorKind.ANNUL]
        self._actions_rare_perf = [
            a for a in self.actions if a.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
        ]
        self._actions_rare_frac = [a for a in self.actions if a.kind == OperatorKind.FRACTURE]
        self._actions_rare_bone = [
            a for a in self.actions if a.kind == OperatorKind.DESECRATION_BONE
        ]
        # Exact symmetry quotient classes across flex atoms with identical transition distributions
        self._sym_classes: tuple[tuple[int, ...], ...] = self._detect_symmetry_classes()
        self._canon_cache: dict[tuple[int, int, int], tuple[int, int, int]] = {}

    def _detect_symmetry_classes(self) -> tuple[tuple[int, ...], ...]:
        """Group probabilistically isomorphic non-want flex atoms for lossless state compression."""
        if not self.flex_groups:
            return ()
        # Compute per-atom signature across normal pool floors & compiled essence/bone actions
        floors = sorted({1, *(a.floor for a in self.actions)})
        normal_mods = self.engine.get_mod_tiers(self.base.poe2db_slug, "normal")
        desec_mods = self.engine.get_mod_tiers(self.base.poe2db_slug, "desecrated")

        # Map atom_idx -> sorted tuple of forced essence (kind, cost_ex)
        ess_sig: dict[int, list[tuple[str, float]]] = {i: [] for i in range(self.k)}
        for a in self.actions:
            if a.forced_target_idx is not None:
                ess_sig[a.forced_target_idx].append((a.kind.value, round(a.cost_ex, 4)))

        # Map atom_idx -> which flex groups contain it
        grp_sig: dict[int, tuple[int, ...]] = {
            i: tuple(gi for gi, g in enumerate(self.flex_groups) if i in g.atom_indices)
            for i in range(self.k)
        }

        sig_buckets: dict[tuple[Any, ...], list[int]] = {}
        for i in range(self.k):
            if self.want_mask & (1 << i):
                continue  # Never merge conjunctive want atoms
            if not grp_sig[i]:
                continue
            sp = self.atom_specs[i]
            # Per-floor exact hit weight and block weight
            floor_weights: list[tuple[int, int, int]] = []
            for fl in floors:
                fam_mods = [
                    m
                    for m in normal_mods
                    if m.family_id == sp.family_id
                    and m.required_level <= self.ilvl
                    and m.weight > 0
                ]
                fmax = max((m.required_level for m in fam_mods), default=0)
                if fl > 1:
                    elig = [
                        m
                        for m in fam_mods
                        if (m.required_level >= fl if fmax >= fl else m.required_level == fmax)
                    ]
                else:
                    elig = fam_mods
                hw = sum(m.weight for m in elig if m.mod_id in sp.matching_mod_ids)
                bw = sum(m.weight for m in elig if m.mod_id not in sp.matching_mod_ids)
                floor_weights.append((fl, hw, bw))

            desec_hw = sum(
                m.weight
                for m in desec_mods
                if m.required_level <= self.ilvl and m.mod_id in sp.matching_mod_ids
            )
            desec_boss = tuple(
                sorted(
                    {
                        m.boss_tag or ""
                        for m in desec_mods
                        if m.required_level <= self.ilvl and m.mod_id in sp.matching_mod_ids
                    }
                )
            )
            sig = (
                sp.affix_side.value,
                grp_sig[i],
                tuple(floor_weights),
                self.spec_hit_req_lvls[i],
                self.spec_adds_no_tags[i],
                bool(self.track_blocked_mask & (1 << i)),
                tuple(sorted(ess_sig[i])),
                desec_hw,
                desec_boss,
            )
            sig_buckets.setdefault(sig, []).append(i)

        return tuple(tuple(idxs) for idxs in sig_buckets.values() if len(idxs) >= 2)

    def _validate_slot_feasibility(self) -> None:
        want_p = sum(
            1 for i in self.want_indices if self.atom_specs[i].affix_side == AffixSide.PREFIX
        )
        want_s = sum(
            1 for i in self.want_indices if self.atom_specs[i].affix_side == AffixSide.SUFFIX
        )
        if want_p > self.max_p or want_s > self.max_s:
            raise ValueError(
                f"Conjunctive targets require {want_p}P/{want_s}S, exceeding {self.base.name} "
                f"limits ({self.max_p}P/{self.max_s}S)."
            )
        min_extra_p = 0
        min_extra_s = 0
        for grp in self.flex_groups:
            non_want = [i for i in grp.atom_indices if not (self.want_mask & (1 << i))]
            already_w = len(grp.atom_indices) - len(non_want)
            rem_req = max(0, grp.required_count - already_w)
            n_p = sum(1 for i in non_want if self.atom_specs[i].affix_side == AffixSide.PREFIX)
            n_s = sum(1 for i in non_want if self.atom_specs[i].affix_side == AffixSide.SUFFIX)
            min_extra_p += max(0, rem_req - n_s)
            min_extra_s += max(0, rem_req - n_p)
        if want_p + min_extra_p > self.max_p or want_s + min_extra_s > self.max_s:
            raise ValueError(
                f"Targets + flex groups require at least {want_p + min_extra_p}P/"
                f"{want_s + min_extra_s}S, exceeding {self.base.name} limits "
                f"({self.max_p}P/{self.max_s}S)."
            )

    def is_goal(self, hit_mask: int) -> bool:
        if (hit_mask & self.want_mask) != self.want_mask:
            return False
        for grp in self.flex_groups:
            if (hit_mask & grp.atom_mask).bit_count() < grp.required_count:
                return False
        return True

    def _goal_progress_score(self, hit_mask: int) -> int:
        score = (hit_mask & self.want_mask).bit_count()
        for grp in self.flex_groups:
            score += min(grp.required_count, (hit_mask & grp.atom_mask).bit_count())
        return score

    def _total_required_hits(self) -> int:
        return len(self.want_indices) + sum(g.required_count for g in self.flex_groups)

    def _active_target_mask(self, hit_mask: int) -> int:
        """Bitmask of atoms that still contribute to reaching the goal from `hit_mask`."""
        active = self.want_mask & ~hit_mask
        for grp in self.flex_groups:
            if (hit_mask & grp.atom_mask).bit_count() < grp.required_count:
                active |= grp.atom_mask & ~hit_mask
        return active

    def _canonicalize_masks(
        self, hit_mask: int, blocked_mask: int, locked_hit_mask: int = 0
    ) -> tuple[int, int, int]:
        """Clear irrelevant blocked bits and apply exact symmetry quotient over flex classes."""
        ckey = (hit_mask, blocked_mask, locked_hit_mask)
        cached = self._canon_cache.get(ckey)
        if cached is not None:
            return cached
        active = self._active_target_mask(hit_mask)
        clean_blk = blocked_mask & active & self.track_blocked_mask & ~hit_mask
        clean_lock = locked_hit_mask & hit_mask
        h_out = hit_mask
        b_out = clean_blk
        l_out = clean_lock
        for cls_idxs in self._sym_classes:
            n_lock = 0
            n_hit = 0
            n_blk = 0
            for idx in cls_idxs:
                bit = 1 << idx
                if l_out & bit:
                    n_lock += 1
                elif h_out & bit:
                    n_hit += 1
                elif b_out & bit:
                    n_blk += 1
                h_out &= ~bit
                b_out &= ~bit
                l_out &= ~bit
            pos = 0
            for _ in range(n_lock):
                bit = 1 << cls_idxs[pos]
                h_out |= bit
                l_out |= bit
                pos += 1
            for _ in range(n_hit):
                bit = 1 << cls_idxs[pos]
                h_out |= bit
                pos += 1
            for _ in range(n_blk):
                bit = 1 << cls_idxs[pos]
                b_out |= bit
                pos += 1
        res = (h_out, b_out, l_out)
        self._canon_cache[ckey] = res
        return res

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

    def _min_hit_req_lvl(self, hit_mask: int, locked_hit_mask: int) -> int:
        lvls = [
            self.spec_hit_req_lvls[i]
            for i in range(self.k)
            if (hit_mask & (1 << i)) and not (locked_hit_mask & (1 << i))
        ]
        if self.imp_prot_p + self.imp_prot_s > 0:
            lvls.append(self.imp_min_lvl)
        return min(lvls) if lvls else 999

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

    def abstract_state(self, state: CraftingState) -> HyperState:
        hit_mask = 0
        blocked_mask = 0
        locked_hit_mask = 0
        for i, sp in enumerate(self.atom_specs):
            if sp.is_satisfied_by(state):
                hit_mask |= 1 << i
                if any(m.fractured and m.mod_id in sp.matching_mod_ids for m in state.mods):
                    locked_hit_mask |= 1 << i
            elif (self.track_blocked_mask & (1 << i)) and sp.is_family_blocked_by_junk(state):
                blocked_mask |= 1 << i

        hit_mask, blocked_mask, locked_hit_mask = self._canonicalize_masks(
            hit_mask, blocked_mask, locked_hit_mask
        )

        # Highest-value active jackpot mod on item (jackpots are sorted desc by resale_ex)
        jp_idx = -1
        for j, jp in enumerate(self.jackpots):
            if jp.spec.is_satisfied_by(state):
                jp_idx = j
                break

        all_hit_ids = {mid for sp in self.atom_specs for mid in sp.matching_mod_ids}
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
        can_whittle = self._canonicalize_whittle(
            rarity_int,
            hit_mask,
            blocked_mask,
            state.prefix_count,
            state.suffix_count,
            state.has_fractured,
            locked_hit_mask,
            rarity_int == 2 and min_junk_lvl < min_hit_lvl and min_hit_lvl < 999,
        )
        return (
            rarity_int,
            hit_mask,
            blocked_mask,
            state.prefix_count,
            state.suffix_count,
            desec_flag,
            jp_idx,
            state.has_fractured,
            locked_hit_mask,
            can_whittle,
        )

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

        # Regular Essences (cheapest per atom_idx)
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
            for ti, tsp in enumerate(self.atom_specs):
                if forced.mod_id in tsp.matching_mod_ids:
                    prev = best_reg_ess.get(ti)
                    if prev is None or cost < prev[0]:
                        best_reg_ess[ti] = (cost, sp.lever, forced)
        for ti, (_, lv, fmod) in best_reg_ess.items():
            _try_add(lv, (), OperatorKind.REGULAR_ESSENCE, forced_mod=fmod, forced_target_idx=ti)

        # Perfect/Corrupted Essences & Alloys (cheapest per atom_idx)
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
            for ti, tsp in enumerate(self.atom_specs):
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

        if self._total_required_hits() >= 2 or (self.imp_prot_p + self.imp_prot_s) > 0:
            for sp in kernel.operators_of_kind(OperatorKind.FRACTURE):
                _try_add(sp.lever, (), OperatorKind.FRACTURE)

        # Desecration Bones
        desec_mods = self.engine.get_mod_tiers(self.base.poe2db_slug, "desecrated")
        desec_mod_ids = {m.mod_id for m in desec_mods}
        has_desec_target = any(bool(sp.matching_mod_ids & desec_mod_ids) for sp in self.atom_specs)
        target_boss_tags: set[str] = {
            e.boss_tag
            for sp in self.atom_specs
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
        jp_idx: int,
        *,
        source_pool: str = "normal",
        boss_tag: str | None = None,
        floor: int = 1,
        use_catalyst: bool = False,
    ) -> _HyperPoolBucket:
        key = (no_tags, occ_mask, jp_idx, source_pool, boss_tag, floor, use_catalyst)
        cached = self._pool_cache.get(key)
        if cached is not None:
            return cached

        blocked_fams: set[str] = set(self.fixed_extra_fams)
        for i in range(self.k):
            if occ_mask & (1 << i):
                blocked_fams.add(self.spec_fams[i])
        if jp_idx >= 0:
            blocked_fams.add(self.jackpot_fams[jp_idx])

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
        jp_w = [0] * self.n_jackpots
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

            matched_atom = False
            for i in range(self.k):
                if (occ_mask & (1 << i)) == 0 and mod.mod_id in self.spec_ids[i]:
                    hit_w[i] += w
                    matched_atom = True
                    break
            if matched_atom:
                continue

            blk_ti = open_fam_to_idx.get(mod.family_id)
            if blk_ti is not None:
                blk_w[blk_ti] += w
                continue

            matched_jp = False
            for j in range(self.n_jackpots):
                if j != jp_idx and mod.mod_id in self.jackpot_ids[j]:
                    jp_w[j] += w
                    matched_jp = True
                    break
            if matched_jp:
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

        bucket = _HyperPoolBucket(
            w_p=w_p,
            w_s=w_s,
            hit_w=tuple(hit_w),
            blk_w=tuple(blk_w),
            jackpot_w=tuple(jp_w),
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
        state: HyperState,
        *,
        next_rarity_int: int,
        side_con: AffixSide | None,
        floor: int,
        use_catalyst: bool = False,
        junk_subtract_p: float = 0.0,
        junk_subtract_s: float = 0.0,
    ) -> list[tuple[HyperState, float]]:
        use_cache = junk_subtract_p == 0.0 and junk_subtract_s == 0.0
        if use_cache:
            ckey = (state, next_rarity_int, side_con, floor, use_catalyst)
            cached = self._single_draw_cache.get(ckey)
            if cached is not None:
                return cached

        _, hit_mask, blocked_mask, p_cnt, s_cnt, desec, jp_idx, has_frac, locked_mask, can_w = state
        max_p = 1 if next_rarity_int == 1 else self.max_p
        max_s = 1 if next_rarity_int == 1 else self.max_s
        open_p = p_cnt < max_p and side_con != AffixSide.SUFFIX
        open_s = s_cnt < max_s and side_con != AffixSide.PREFIX
        if not open_p and not open_s:
            if use_cache:
                self._single_draw_cache[ckey] = []
            return []

        no_tags = self._no_tags_for_hit_mask(hit_mask)
        bucket = self._get_pool_bucket(
            no_tags,
            hit_mask | blocked_mask,
            jp_idx,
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
        dist: dict[HyperState, float] = {}

        def _add_prob(st: HyperState, pr: float) -> None:
            if pr > 0.0:
                dist[st] = dist.get(st, 0.0) + pr

        active_mask = self._active_target_mask(hit_mask)
        min_hit_lvl = self._min_hit_req_lvl(hit_mask, locked_mask)
        extra_junk_p = 0.0
        extra_junk_s = 0.0

        for i in range(self.k):
            bit = 1 << i
            if (hit_mask | blocked_mask) & bit:
                continue
            is_p = self.spec_is_prefix[i]
            if is_p and not open_p:
                continue
            if not is_p and not open_s:
                continue

            hw = bucket.hit_w[i]
            bw = bucket.blk_w[i]

            # If atom belongs to an already-satisfied flex group, treat draws as regular junk
            if not (active_mask & bit):
                if is_p:
                    extra_junk_p += hw + bw
                else:
                    extra_junk_s += hw + bw
                continue

            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)

            if hw > 0:
                nhit, nblk, nlock = self._canonicalize_masks(
                    hit_mask | bit, blocked_mask, locked_mask
                )
                ncw = self._canonicalize_whittle(
                    next_rarity_int, nhit, nblk, np, ns, has_frac, nlock, can_w
                )
                _add_prob(
                    (next_rarity_int, nhit, nblk, np, ns, desec, jp_idx, has_frac, nlock, ncw),
                    hw * inv_w,
                )

            if bw > 0:
                if self.track_blocked_mask & bit:
                    nhit2, nblk2, nlock2 = self._canonicalize_masks(
                        hit_mask, blocked_mask | bit, locked_mask
                    )
                    cw_cand = (
                        True
                        if (next_rarity_int == 2 and not can_w and min_hit_lvl < 999)
                        else can_w
                    )
                    ncw2 = self._canonicalize_whittle(
                        next_rarity_int, nhit2, nblk2, np, ns, has_frac, nlock2, cw_cand
                    )
                    _add_prob(
                        (
                            next_rarity_int,
                            nhit2,
                            nblk2,
                            np,
                            ns,
                            desec,
                            jp_idx,
                            has_frac,
                            nlock2,
                            ncw2,
                        ),
                        bw * inv_w,
                    )
                else:
                    if is_p:
                        extra_junk_p += bw
                    else:
                        extra_junk_s += bw

        # Jackpot mod draws
        for j in range(self.n_jackpots):
            jw_j = bucket.jackpot_w[j]
            if jw_j <= 0:
                continue
            is_p = self.jackpot_is_prefix[j]
            if is_p and not open_p:
                continue
            if not is_p and not open_s:
                continue
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)
            # Keep the higher-value jackpot (smaller index since sorted desc by resale_ex)
            njp = j if (jp_idx < 0 or j < jp_idx) else jp_idx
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
                    njp,
                    has_frac,
                    locked_mask,
                    ncw,
                ),
                jw_j * inv_w,
            )

        # Regular junk draws
        for is_p, jw in ((True, eff_jp + extra_junk_p), (False, eff_js + extra_junk_s)):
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
                            jp_idx,
                            has_frac,
                            locked_mask,
                            cw_yes,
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
                            jp_idx,
                            has_frac,
                            locked_mask,
                            False,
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
                        jp_idx,
                        has_frac,
                        locked_mask,
                        ncw,
                    ),
                    pr,
                )

        res_list = list(dist.items())
        if use_cache:
            self._single_draw_cache[ckey] = res_list
        return res_list

    def _alchemy_dist(self, side_con: AffixSide | None) -> list[tuple[HyperState, float]]:
        cached = self._alchemy_cache.get(side_con)
        if cached is not None:
            return cached

        blank: HyperState = (2, 0, 0, 0, 0, 0, -1, False, 0, False)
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

        cur: dict[HyperState, float] = {blank: 1.0}
        for ds in sides:
            nxt: dict[HyperState, float] = {}
            for st, pr in cur.items():
                if pr <= 0.0:
                    continue
                if self.is_goal(st[1]):
                    nxt[st] = nxt.get(st, 0.0) + pr
                    continue
                b = self._get_pool_bucket(
                    self._no_tags_for_hit_mask(st[1]), st[1] | st[2], st[6], floor=1
                )
                hp, hs, bp, bs = self._mask_side_counts(st[1], st[2])
                jp_used = max(0, st[3] - hp - bp)
                js_used = max(0, st[4] - hs - bs)
                sub = self._single_draw_dist(
                    st,
                    next_rarity_int=2,
                    side_con=ds,
                    floor=1,
                    junk_subtract_p=jp_used * b.avg_junk_fam_w_p,
                    junk_subtract_s=js_used * b.avg_junk_fam_w_s,
                )
                if not sub:
                    nxt[st] = nxt.get(st, 0.0) + pr
                else:
                    for st2, p2 in sub:
                        nxt[st2] = nxt.get(st2, 0.0) + pr * p2
            cur = nxt

        res = list(cur.items())
        self._alchemy_cache[side_con] = res
        return res

    def _removal_dist(
        self,
        state: HyperState,
        *,
        side_con: AffixSide | None,
        has_whittling: bool,
        has_light: bool,
    ) -> tuple[list[tuple[HyperState, float]], float, float]:
        """Exact removal distribution `(outcomes, extra_penalty_ex, collateral_brick_prob)`."""
        (
            rarity_int,
            hit_mask,
            blocked_mask,
            p_cnt,
            s_cnt,
            desec,
            jp_idx,
            has_frac,
            locked_mask,
            can_w,
        ) = state

        # Omen of Light removes ONLY the desecrated modifier
        if has_light:
            if desec == 0:
                return [], 0.0, 0.0
            if desec == 1:
                if p_cnt <= 0:
                    return [], 0.0, 0.0
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt - 1,
                    s_cnt,
                    has_frac,
                    locked_mask,
                    False,
                )
                return (
                    [
                        (
                            (
                                rarity_int,
                                hit_mask,
                                blocked_mask,
                                p_cnt - 1,
                                s_cnt,
                                0,
                                jp_idx,
                                has_frac,
                                locked_mask,
                                ncw,
                            ),
                            1.0,
                        )
                    ],
                    0.0,
                    0.0,
                )
            if desec == 2:
                if s_cnt <= 0:
                    return [], 0.0, 0.0
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt - 1,
                    has_frac,
                    locked_mask,
                    False,
                )
                return (
                    [
                        (
                            (
                                rarity_int,
                                hit_mask,
                                blocked_mask,
                                p_cnt,
                                s_cnt - 1,
                                0,
                                jp_idx,
                                has_frac,
                                locked_mask,
                                ncw,
                            ),
                            1.0,
                        )
                    ],
                    0.0,
                    0.0,
                )
            return [], 0.0, 0.0

        hit_p, hit_s, blk_p, blk_s = self._mask_side_counts(hit_mask, blocked_mask)
        frac_junk_p = self.fixed_frac_junk_p
        frac_junk_s = self.fixed_frac_junk_s
        if has_frac and locked_mask == 0 and frac_junk_p + frac_junk_s == 0:
            if p_cnt - hit_p > 0:
                frac_junk_p = 1
            elif s_cnt - hit_s > 0:
                frac_junk_s = 1

        # Removable items on each side:
        # unfractured hits, blocked mods, active jackpot mod, implicit protected mods, regular junk
        unfrac_hits_p = [
            i
            for i in range(self.k)
            if (hit_mask & (1 << i)) and not (locked_mask & (1 << i)) and self.spec_is_prefix[i]
        ]
        unfrac_hits_s = [
            i
            for i in range(self.k)
            if (hit_mask & (1 << i)) and not (locked_mask & (1 << i)) and not self.spec_is_prefix[i]
        ]
        blks_p = [i for i in range(self.k) if (blocked_mask & (1 << i)) and self.spec_is_prefix[i]]
        blks_s = [
            i for i in range(self.k) if (blocked_mask & (1 << i)) and not self.spec_is_prefix[i]
        ]

        jp_on_p = 1 if (jp_idx >= 0 and self.jackpot_is_prefix[jp_idx]) else 0
        jp_on_s = 1 if (jp_idx >= 0 and not self.jackpot_is_prefix[jp_idx]) else 0

        imp_p = min(self.imp_prot_p, max(0, p_cnt - hit_p - blk_p - frac_junk_p))
        imp_s = min(self.imp_prot_s, max(0, s_cnt - hit_s - blk_s - frac_junk_s))
        junk_p = max(0, p_cnt - hit_p - blk_p - frac_junk_p - imp_p - jp_on_p)
        junk_s = max(0, s_cnt - hit_s - blk_s - frac_junk_s - imp_s - jp_on_s)

        # Omen of Whittling targets the lowest-required-level unfractured modifier
        if has_whittling and can_w:
            cand_p = len(blks_p) + junk_p
            cand_s = len(blks_s) + junk_s
            tot_w = cand_p + cand_s
            if tot_w > 0:
                out_w: dict[HyperState, float] = {}
                inv = 1.0 / tot_w
                for bi in blks_p:
                    nhit_w, nblk_w, nlock_w = self._canonicalize_masks(
                        hit_mask, blocked_mask & ~(1 << bi), locked_mask
                    )
                    ncw = self._canonicalize_whittle(
                        rarity_int, nhit_w, nblk_w, p_cnt - 1, s_cnt, has_frac, nlock_w, False
                    )
                    st2 = (
                        rarity_int,
                        nhit_w,
                        nblk_w,
                        p_cnt - 1,
                        s_cnt,
                        desec,
                        jp_idx,
                        has_frac,
                        nlock_w,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + inv
                for bi in blks_s:
                    nhit_w, nblk_w, nlock_w = self._canonicalize_masks(
                        hit_mask, blocked_mask & ~(1 << bi), locked_mask
                    )
                    ncw = self._canonicalize_whittle(
                        rarity_int, nhit_w, nblk_w, p_cnt, s_cnt - 1, has_frac, nlock_w, False
                    )
                    st2 = (
                        rarity_int,
                        nhit_w,
                        nblk_w,
                        p_cnt,
                        s_cnt - 1,
                        desec,
                        jp_idx,
                        has_frac,
                        nlock_w,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + inv
                if junk_p > 0:
                    nd = 0 if (desec == 1 and junk_p == 1) else desec
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        has_frac,
                        locked_mask,
                        False,
                    )
                    st2 = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        nd,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + junk_p * inv
                if junk_s > 0:
                    nd = 0 if (desec == 2 and junk_s == 1) else desec
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        has_frac,
                        locked_mask,
                        False,
                    )
                    st2 = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        nd,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + junk_s * inv
                return list(out_w.items()), 0.0, 0.0

        # Side filtering (Sinistral -> PREFIX only, Dextral -> SUFFIX only)
        if side_con == AffixSide.PREFIX:
            rem_hits = [(i, True) for i in unfrac_hits_p]
            rem_blks = [(i, True) for i in blks_p]
            rem_jp = [(jp_idx, True)] if jp_on_p else []
            rem_imp = imp_p
            rem_junk_p, rem_junk_s = junk_p, 0
        elif side_con == AffixSide.SUFFIX:
            rem_hits = [(i, False) for i in unfrac_hits_s]
            rem_blks = [(i, False) for i in blks_s]
            rem_jp = [(jp_idx, False)] if jp_on_s else []
            rem_imp = imp_s
            rem_junk_p, rem_junk_s = 0, junk_s
        else:
            rem_hits = [(i, True) for i in unfrac_hits_p] + [(i, False) for i in unfrac_hits_s]
            rem_blks = [(i, True) for i in blks_p] + [(i, False) for i in blks_s]
            rem_jp = ([(jp_idx, True)] if jp_on_p else []) + ([(jp_idx, False)] if jp_on_s else [])
            rem_imp = imp_p + imp_s
            rem_junk_p, rem_junk_s = junk_p, junk_s

        total_rem = len(rem_hits) + len(rem_blks) + len(rem_jp) + rem_imp + rem_junk_p + rem_junk_s
        if total_rem <= 0:
            return [], 0.0, 0.0

        inv = 1.0 / total_rem
        out: dict[HyperState, float] = {}
        extra_pen = 0.0
        collat_prob = (len(rem_hits) + rem_imp) * inv

        for hi, is_p in rem_hits:
            nhit, nblk, nlock = self._canonicalize_masks(
                hit_mask & ~(1 << hi), blocked_mask, locked_mask
            )
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            nd = 0 if (desec == 3 and nhit == 0) else desec
            ncw = self._canonicalize_whittle(rarity_int, nhit, nblk, np, ns, has_frac, nlock, can_w)
            st2 = (rarity_int, nhit, nblk, np, ns, nd, jp_idx, has_frac, nlock, ncw)
            out[st2] = out.get(st2, 0.0) + inv

        for bi, is_p in rem_blks:
            nhit, nblk, nlock = self._canonicalize_masks(
                hit_mask, blocked_mask & ~(1 << bi), locked_mask
            )
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            ncw = self._canonicalize_whittle(rarity_int, nhit, nblk, np, ns, has_frac, nlock, False)
            st2 = (rarity_int, nhit, nblk, np, ns, desec, jp_idx, has_frac, nlock, ncw)
            out[st2] = out.get(st2, 0.0) + inv

        for _j, is_p in rem_jp:
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            ncw = self._canonicalize_whittle(
                rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
            )
            st2 = (
                rarity_int,
                hit_mask,
                blocked_mask,
                np,
                ns,
                desec,
                -1,
                has_frac,
                locked_mask,
                ncw,
            )
            out[st2] = out.get(st2, 0.0) + inv

        if rem_imp > 0:
            extra_pen += rem_imp * inv * self.imp_penalty_ex
            if imp_p > 0 and side_con != AffixSide.SUFFIX:
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    max(0, p_cnt - 1),
                    s_cnt,
                    has_frac,
                    locked_mask,
                    False,
                )
                st2 = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    max(0, p_cnt - 1),
                    s_cnt,
                    desec,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out[st2] = out.get(st2, 0.0) + imp_p * inv
            if imp_s > 0 and side_con != AffixSide.PREFIX:
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    max(0, s_cnt - 1),
                    has_frac,
                    locked_mask,
                    False,
                )
                st2 = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    max(0, s_cnt - 1),
                    desec,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out[st2] = out.get(st2, 0.0) + imp_s * inv

        if rem_junk_p > 0:
            nd = 0 if (desec == 1 and rem_junk_p == 1) else desec
            ncw = self._canonicalize_whittle(
                rarity_int, hit_mask, blocked_mask, p_cnt - 1, s_cnt, has_frac, locked_mask, False
            )
            st2 = (
                rarity_int,
                hit_mask,
                blocked_mask,
                p_cnt - 1,
                s_cnt,
                nd,
                jp_idx,
                has_frac,
                locked_mask,
                ncw,
            )
            out[st2] = out.get(st2, 0.0) + rem_junk_p * inv

        if rem_junk_s > 0:
            nd = 0 if (desec == 2 and rem_junk_s == 1) else desec
            ncw = self._canonicalize_whittle(
                rarity_int, hit_mask, blocked_mask, p_cnt, s_cnt - 1, has_frac, locked_mask, False
            )
            st2 = (
                rarity_int,
                hit_mask,
                blocked_mask,
                p_cnt,
                s_cnt - 1,
                nd,
                jp_idx,
                has_frac,
                locked_mask,
                ncw,
            )
            out[st2] = out.get(st2, 0.0) + rem_junk_s * inv

        return list(out.items()), extra_pen, collat_prob

    def _desecrate_unveil_probs(
        self,
        no_tags: tuple[str, ...],
        occ_mask: int,
        jp_idx: int,
        *,
        open_p: bool,
        open_s: bool,
        boss_tag: str | None,
        floor: int,
        has_echoes: bool,
    ) -> tuple[float, list[tuple[int, float]], list[tuple[int, float]], float, float]:
        key = (no_tags, occ_mask, jp_idx, open_p, open_s, boss_tag, floor, has_echoes)
        cached = self._unveil_cache.get(key)
        if cached is not None:
            return cached

        bucket = self._get_pool_bucket(
            no_tags,
            occ_mask,
            jp_idx,
            source_pool="desecrated" if boss_tag is not None else "desecrated_combined",
            boss_tag=boss_tag,
            floor=floor,
        )
        elig: list[tuple[ModEntry, int]] = []
        if open_p:
            elig.extend(bucket.elig_p)
        if open_s:
            elig.extend(bucket.elig_s)
        if not elig:
            res = (0.0, [], [], 0.0, 0.0)
            self._unveil_cache[key] = res
            return res

        # Exact 3-choice unveil probability per open target atom (with Abyssal Echoes reroll)
        active_atoms = [
            i
            for i in range(self.k)
            if (occ_mask & (1 << i)) == 0
            and ((self.spec_is_prefix[i] and open_p) or (not self.spec_is_prefix[i] and open_s))
        ]
        all_t_ids = {mid for i in active_atoms for mid in self.spec_ids[i]}
        p_any_raw = exact_three_choice_unveil_prob(elig, all_t_ids) if all_t_ids else 0.0
        p_any = (1.0 - (1.0 - p_any_raw) ** 2) if has_echoes else p_any_raw

        per_atom_raw: list[tuple[int, float]] = []
        for i in active_atoms:
            pi = exact_three_choice_unveil_prob(elig, set(self.spec_ids[i]))
            if pi > 0.0:
                per_atom_raw.append((i, pi))
        sum_raw = sum(p for _, p in per_atom_raw)
        atom_probs: list[tuple[int, float]] = (
            [(i, p_any * (pi / sum_raw)) for i, pi in per_atom_raw]
            if (sum_raw > 0.0 and p_any > 0.0)
            else []
        )

        # Jackpot unveil probabilities (conditional on not hitting a target)
        p_rem = max(0.0, 1.0 - p_any)
        jp_probs: list[tuple[int, float]] = []
        if self.n_jackpots > 0 and p_rem > 0.0:
            active_jps = [
                j
                for j in range(self.n_jackpots)
                if j != jp_idx
                and (
                    (self.jackpot_is_prefix[j] and open_p)
                    or (not self.jackpot_is_prefix[j] and open_s)
                )
            ]
            all_jp_ids = {mid for j in active_jps for mid in self.jackpot_ids[j]}
            if all_jp_ids:
                p_jp_raw = exact_three_choice_unveil_prob(elig, all_jp_ids)
                p_jp_any = min(p_rem, (1.0 - (1.0 - p_jp_raw) ** 2) if has_echoes else p_jp_raw)
                per_jp: list[tuple[int, float]] = []
                for j in active_jps:
                    pj = exact_three_choice_unveil_prob(elig, set(self.jackpot_ids[j]))
                    if pj > 0.0:
                        per_jp.append((j, pj))
                sum_jp = sum(p for _, p in per_jp)
                if sum_jp > 0.0 and p_jp_any > 0.0:
                    jp_probs = [(j, p_jp_any * (pj / sum_jp)) for j, pj in per_jp]
                    p_rem = max(0.0, p_rem - p_jp_any)

        wp_miss = bucket.w_p if open_p else 0
        ws_miss = bucket.w_s if open_s else 0
        w_tot = wp_miss + ws_miss
        p_miss_p = p_rem * (wp_miss / w_tot) if w_tot > 0 else 0.0
        p_miss_s = p_rem * (ws_miss / w_tot) if w_tot > 0 else 0.0

        res = (p_any, atom_probs, jp_probs, p_miss_p, p_miss_s)
        self._unveil_cache[key] = res
        return res

    def _expand_action(
        self,
        state: HyperState,
        act: MdpAction,
        rem_cache: dict[
            tuple[AffixSide | None, bool, bool],
            tuple[list[tuple[HyperState, float]], float, float],
        ]
        | None = None,
    ) -> tuple[list[tuple[HyperState, float]], float, float] | None:
        """Expand `(state, act)` -> `(outcomes, extra_penalty_ex, collateral_brick_prob)`."""
        (
            rarity_int,
            hit_mask,
            blocked_mask,
            p_cnt,
            s_cnt,
            desec,
            jp_idx,
            has_frac,
            locked_mask,
            can_w,
        ) = state
        kind = act.kind

        if kind == OperatorKind.TRANSMUTE:
            if rarity_int != 0:
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.ALCHEMY:
            if rarity_int not in (0, 1) or has_frac:
                return None
            if rarity_int == 1 and (hit_mask != 0 or self.imp_prot_p + self.imp_prot_s > 0):
                return None
            dist = self._alchemy_dist(act.side_con)
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.AUGMENT:
            if rarity_int != 1 or p_cnt + s_cnt != 1:
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.REGAL:
            if rarity_int != 1:
                return None
            dist = self._single_draw_dist(
                state, next_rarity_int=2, side_con=act.side_con, floor=act.floor
            )
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.REGULAR_ESSENCE:
            if rarity_int != 1 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if (hit_mask | blocked_mask) & bit:
                return None
            if not (self._active_target_mask(hit_mask) & bit):
                return None
            is_p = self.spec_is_prefix[ti]
            if is_p and p_cnt >= self.max_p:
                return None
            if not is_p and s_cnt >= self.max_s:
                return None
            nhit, nblk, nlock = self._canonicalize_masks(hit_mask | bit, blocked_mask, locked_mask)
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)
            ncw = self._canonicalize_whittle(2, nhit, nblk, np, ns, has_frac, nlock, can_w)
            return [((2, nhit, nblk, np, ns, desec, jp_idx, has_frac, nlock, ncw), 1.0)], 0.0, 0.0

        if kind == OperatorKind.EXALT:
            if rarity_int != 2:
                return None
            if act.has_greater_exalt:
                # Adds 2 sequential mods
                d1 = self._single_draw_dist(
                    state,
                    next_rarity_int=2,
                    side_con=act.side_con,
                    floor=act.floor,
                    use_catalyst=act.has_catalysing,
                )
                if not d1:
                    return None
                acc: dict[HyperState, float] = {}
                for st1, p1 in d1:
                    if self.is_goal(st1[1]):
                        acc[st1] = acc.get(st1, 0.0) + p1
                        continue
                    d2 = self._single_draw_dist(
                        st1,
                        next_rarity_int=2,
                        side_con=act.side_con,
                        floor=act.floor,
                        use_catalyst=act.has_catalysing,
                    )
                    if not d2:
                        acc[st1] = acc.get(st1, 0.0) + p1
                    else:
                        for st2, p2 in d2:
                            acc[st2] = acc.get(st2, 0.0) + p1 * p2
                return list(acc.items()), 0.0, 0.0
            dist = self._single_draw_dist(
                state,
                next_rarity_int=2,
                side_con=act.side_con,
                floor=act.floor,
                use_catalyst=act.has_catalysing,
            )
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.ANNUL:
            if rarity_int not in (1, 2):
                return None
            if rarity_int == 1 and (act.side_con is not None or act.has_light):
                return None
            rkey = (act.side_con, False, act.has_light)
            if rem_cache is not None and rkey in rem_cache:
                rem_out, pen, col = rem_cache[rkey]
            else:
                rem_out, pen, col = self._removal_dist(
                    state, side_con=act.side_con, has_whittling=False, has_light=act.has_light
                )
                if rem_cache is not None:
                    rem_cache[rkey] = (rem_out, pen, col)
            return (rem_out, pen, col) if rem_out else None

        if kind == OperatorKind.CHAOS:
            if rarity_int != 2:
                return None
            if act.has_whittling and not can_w:
                return None
            rkey = (act.side_con, act.has_whittling, False)
            if rem_cache is not None and rkey in rem_cache:
                rem_out, pen, col = rem_cache[rkey]
            else:
                rem_out, pen, col = self._removal_dist(
                    state, side_con=act.side_con, has_whittling=act.has_whittling, has_light=False
                )
                if rem_cache is not None:
                    rem_cache[rkey] = (rem_out, pen, col)
            if not rem_out:
                return None
            acc_c: dict[HyperState, float] = {}
            for st_rem, p_rem in rem_out:
                d_add = self._single_draw_dist(
                    st_rem, next_rarity_int=2, side_con=None, floor=act.floor
                )
                if not d_add:
                    acc_c[st_rem] = acc_c.get(st_rem, 0.0) + p_rem
                else:
                    for st2, p2 in d_add:
                        acc_c[st2] = acc_c.get(st2, 0.0) + p_rem * p2
            return list(acc_c.items()), pen, col

        if kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            if rarity_int != 2 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if (hit_mask | blocked_mask) & bit:
                return None
            if not (self._active_target_mask(hit_mask) & bit):
                return None
            is_p = self.spec_is_prefix[ti]
            rkey = (act.side_con, False, False)
            if rem_cache is not None and rkey in rem_cache:
                rem_out, pen, col = rem_cache[rkey]
            else:
                rem_out, pen, col = self._removal_dist(
                    state, side_con=act.side_con, has_whittling=False, has_light=False
                )
                if rem_cache is not None:
                    rem_cache[rkey] = (rem_out, pen, col)
            if not rem_out:
                return None
            acc_p: dict[HyperState, float] = {}
            total_valid = 0.0
            for st_rem, p_rem in rem_out:
                rp, rs = st_rem[3], st_rem[4]
                if is_p and rp >= self.max_p:
                    continue
                if not is_p and rs >= self.max_s:
                    continue
                nhit, nblk, nlock = self._canonicalize_masks(st_rem[1] | bit, st_rem[2], st_rem[8])
                np = rp + (1 if is_p else 0)
                ns = rs + (0 if is_p else 1)
                ncw = self._canonicalize_whittle(2, nhit, nblk, np, ns, st_rem[7], nlock, st_rem[9])
                st2 = (2, nhit, nblk, np, ns, st_rem[5], st_rem[6], st_rem[7], nlock, ncw)
                acc_p[st2] = acc_p.get(st2, 0.0) + p_rem
                total_valid += p_rem
            if total_valid <= 0.0:
                return None
            if total_valid < 1.0 - 1e-9:
                return None
            return list(acc_p.items()), pen, col

        if kind == OperatorKind.FRACTURE:
            if rarity_int != 2 or has_frac or p_cnt + s_cnt < 4 or hit_mask == 0:
                return None
            total_mods = p_cnt + s_cnt
            inv = 1.0 / total_mods
            out_f: dict[HyperState, float] = {}
            hit_indices = [i for i in range(self.k) if hit_mask & (1 << i)]
            for hi in hit_indices:
                nhit_f, nblk_f, nlock_f = self._canonicalize_masks(
                    hit_mask, blocked_mask, locked_mask | (1 << hi)
                )
                ncw = self._canonicalize_whittle(
                    2, nhit_f, nblk_f, p_cnt, s_cnt, True, nlock_f, can_w
                )
                st2 = (2, nhit_f, nblk_f, p_cnt, s_cnt, desec, jp_idx, True, nlock_f, ncw)
                out_f[st2] = out_f.get(st2, 0.0) + inv
            miss_cnt = total_mods - len(hit_indices)
            if miss_cnt > 0:
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt, s_cnt, True, locked_mask, can_w
                )
                st_m = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt,
                    desec,
                    jp_idx,
                    True,
                    locked_mask,
                    ncw,
                )
                out_f[st_m] = out_f.get(st_m, 0.0) + miss_cnt * inv
            return list(out_f.items()), 0.0, miss_cnt * inv

        if kind == OperatorKind.DESECRATION_BONE:
            if rarity_int != 2 or desec != 0:
                return None
            open_p = p_cnt < self.max_p and act.side_con != AffixSide.SUFFIX
            open_s = s_cnt < self.max_s and act.side_con != AffixSide.PREFIX
            if not open_p and not open_s:
                return None
            _, atom_probs, jp_probs, p_miss_p, p_miss_s = self._desecrate_unveil_probs(
                self._no_tags_for_hit_mask(hit_mask),
                hit_mask | blocked_mask,
                jp_idx,
                open_p=open_p,
                open_s=open_s,
                boss_tag=act.boss_con,
                floor=act.floor,
                has_echoes=act.has_echoes,
            )
            out_d: dict[HyperState, float] = {}
            active_mask = self._active_target_mask(hit_mask)
            for ti, pt in atom_probs:
                if pt <= 0.0:
                    continue
                is_p = self.spec_is_prefix[ti]
                np = p_cnt + (1 if is_p else 0)
                ns = s_cnt + (0 if is_p else 1)
                if active_mask & (1 << ti):
                    nhit, nblk, nlock = self._canonicalize_masks(
                        hit_mask | (1 << ti), blocked_mask, locked_mask
                    )
                    ncw = self._canonicalize_whittle(2, nhit, nblk, np, ns, has_frac, nlock, can_w)
                    st2 = (2, nhit, nblk, np, ns, 3, jp_idx, has_frac, nlock, ncw)
                else:
                    nd = 1 if is_p else 2
                    ncw = self._canonicalize_whittle(
                        2, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                    )
                    st2 = (
                        2,
                        hit_mask,
                        blocked_mask,
                        np,
                        ns,
                        nd,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        ncw,
                    )
                out_d[st2] = out_d.get(st2, 0.0) + pt

            for j, pj in jp_probs:
                if pj <= 0.0:
                    continue
                is_p = self.jackpot_is_prefix[j]
                np = p_cnt + (1 if is_p else 0)
                ns = s_cnt + (0 if is_p else 1)
                njp = j if (jp_idx < 0 or j < jp_idx) else jp_idx
                nd = 1 if is_p else 2
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                st2 = (2, hit_mask, blocked_mask, np, ns, nd, njp, has_frac, locked_mask, ncw)
                out_d[st2] = out_d.get(st2, 0.0) + pj

            if p_miss_p > 0.0 and open_p:
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt + 1, s_cnt, has_frac, locked_mask, can_w
                )
                st2 = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt + 1,
                    s_cnt,
                    1,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out_d[st2] = out_d.get(st2, 0.0) + p_miss_p
            if p_miss_s > 0.0 and open_s:
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt, s_cnt + 1, has_frac, locked_mask, can_w
                )
                st2 = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt + 1,
                    2,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out_d[st2] = out_d.get(st2, 0.0) + p_miss_s
            return (list(out_d.items()), 0.0, 0.0) if out_d else None

        return None

    def _is_dead_on_zero_hits(self, st: HyperState) -> bool:
        """True if `st` has 0 hits, no jackpot, and can_restart is True with an impossible goal."""
        if not self.can_restart or st[1] != 0 or st[6] >= 0:
            return False
        # Check if any want target is blocked or any flex group cannot reach required_count
        blk = st[2]
        if blk & self.want_mask:
            return True
        for grp in self.flex_groups:
            unblocked = (grp.atom_mask & ~blk).bit_count()
            if unblocked < grp.required_count:
                return True
        return False

    def build_graph(
        self,
        *,
        include_normal_anchor: bool = False,
        max_states: int = 8000,
    ) -> tuple[
        list[HyperState | None],
        dict[HyperState, int],
        list[list[_HyperTransition]],
        int | None,
        int,
    ]:
        """Build the reachable compressed hypergraph over `(states, transitions)`."""
        states: list[HyperState | None] = [None]  # index 0 = _TERM_ID
        state_to_id: dict[HyperState, int] = {}
        transitions: list[list[_HyperTransition]] = [[]]
        queue: deque[int] = deque()

        def _intern(st: HyperState) -> int:
            if self.is_goal(st[1]):
                return _TERM_ID
            sid = state_to_id.get(st)
            if sid is not None:
                return sid
            if len(states) >= max_states:
                return -1
            sid = len(states)
            states.append(st)
            state_to_id[st] = sid
            transitions.append([])
            queue.append(sid)
            return sid

        normal_abs: HyperState = (0, 0, 0, 0, 0, 0, -1, False, 0, False)
        init_abs = self.abstract_state(self.init_state)

        normal_id: int | None = None
        if self.can_restart or include_normal_anchor or init_abs[0] == 0:
            normal_id = _intern(normal_abs)
        init_id = _intern(init_abs)

        min_trans = min((a.cost_ex for a in self._actions_normal), default=1.0)
        min_fresh_rare_cost = self.base_cost_ex + min_trans + 3.0
        brick_restart_id: int | None = None

        while queue:
            sid = queue.popleft()
            st = states[sid]
            assert st is not None
            (
                rarity_int,
                hit_mask,
                blocked_mask,
                p_cnt,
                s_cnt,
                desec,
                jp_idx,
                has_frac,
                locked_mask,
                can_w,
            ) = st
            is_init_node = sid == init_id

            # If a zero-hit non-init restartable state is already blocked/dead, leave only restart
            if not is_init_node and self._is_dead_on_zero_hits(st):
                continue

            # Exact jackpot decision-node compression: when a non-init state lands a jackpot,
            # the crafter either stops & sells immediately (_SELL_JACKPOT_ACTION) OR chooses to
            # keep crafting by forfeiting the standalone jackpot sale (0-cost edge to jp_idx=-1).
            # This preserves exact Bellman optimality while eliminating the Jx state blowup!
            if self.can_restart and jp_idx >= 0 and not is_init_node:
                if hit_mask != 0:
                    cont_st: HyperState = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt,
                        desec,
                        -1,
                        has_frac,
                        locked_mask,
                        can_w,
                    )
                    cont_id = _intern(cont_st)
                    if cont_id >= 0:
                        transitions[sid] = [
                            _HyperTransition(
                                action_idx=-1,  # 0-cost continue decision (forfeit jackpot sale)
                                cost_ex=0.0,
                                outcomes=((cont_id, 1.0),),
                                extra_penalty_ex=0.0,
                                collateral_brick_prob=0.0,
                            )
                        ]
                continue

            active_mask = self._active_target_mask(hit_mask)
            need_p = any((active_mask & (1 << i)) and self.spec_is_prefix[i] for i in range(self.k))
            need_s = any(
                (active_mask & (1 << i)) and not self.spec_is_prefix[i] for i in range(self.k)
            )
            zero_hit_restartable = self.can_restart and hit_mask == 0 and not is_init_node

            cand_acts: list[MdpAction] = []
            if rarity_int == 0:
                cand_acts.extend(self._actions_normal)
            elif rarity_int == 1:
                for a in self._actions_magic:
                    if a.kind == OperatorKind.ANNUL and not is_init_node and hit_mask == 0:
                        continue
                    if a.kind == OperatorKind.ALCHEMY and hit_mask != 0:
                        continue
                    if (
                        a.kind == OperatorKind.REGAL
                        and zero_hit_restartable
                        and a.cost_ex > min_fresh_rare_cost
                    ):
                        continue
                    cand_acts.append(a)
            else:
                # Rare state actions
                for a in self._actions_rare_exalt:
                    if not is_init_node:
                        if a.side_con == AffixSide.PREFIX and not need_p:
                            continue
                        if a.side_con == AffixSide.SUFFIX and not need_s:
                            continue
                        if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                            continue
                    cand_acts.append(a)

                # Chaos & Annul: skip on zero-hit restartable states (restarting dominates)
                if is_init_node or not zero_hit_restartable:
                    for a in self._actions_rare_chaos:
                        if a.has_whittling and not can_w:
                            continue
                        if (
                            not is_init_node
                            and hit_mask == 0
                            and a.cost_ex > min_fresh_rare_cost * 2
                        ):
                            continue
                        cand_acts.append(a)
                    for a in self._actions_rare_annul:
                        if a.has_light and desec == 0:
                            continue
                        cand_acts.append(a)
                    for a in self._actions_rare_perf:
                        if a.forced_target_idx is not None and not (
                            active_mask & (1 << a.forced_target_idx)
                        ):
                            continue
                        cand_acts.append(a)
                    if not has_frac and hit_mask != 0 and p_cnt + s_cnt >= 4:
                        cand_acts.extend(self._actions_rare_frac)

                if desec == 0 and not has_frac:
                    for a in self._actions_rare_bone:
                        if not is_init_node:
                            if a.side_con == AffixSide.PREFIX and not need_p:
                                continue
                            if a.side_con == AffixSide.SUFFIX and not need_s:
                                continue
                            if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                                continue
                        cand_acts.append(a)

            rem_cache: dict[
                tuple[AffixSide | None, bool, bool],
                tuple[list[tuple[HyperState, float]], float, float],
            ] = {}
            st_trs: list[_HyperTransition] = []

            for act in cand_acts:
                expanded = self._expand_action(st, act, rem_cache)
                if expanded is None:
                    continue
                raw_outcomes, extra_pen, collat = expanded
                if not raw_outcomes:
                    continue
                acc_ids: dict[int, float] = {}
                overflowed = False
                for nxt_st, prob in raw_outcomes:
                    if prob <= 0.0:
                        continue
                    if self.can_restart and nxt_st[7] and nxt_st[8] == 0 and nxt_st != init_abs:
                        if brick_restart_id is None:
                            brick_restart_id = len(states)
                            states.append(nxt_st)
                            state_to_id[nxt_st] = brick_restart_id
                            transitions.append([])
                        nid = brick_restart_id
                    else:
                        nid = _intern(nxt_st)
                    if nid < 0:
                        overflowed = True
                        break
                    acc_ids[nid] = acc_ids.get(nid, 0.0) + prob
                if overflowed or not acc_ids:
                    continue
                st_trs.append(
                    _HyperTransition(
                        action_idx=act.action_idx,
                        cost_ex=act.cost_ex,
                        outcomes=tuple(acc_ids.items()),
                        extra_penalty_ex=extra_pen,
                        collateral_brick_prob=collat,
                    )
                )
            transitions[sid] = st_trs

        return states, state_to_id, transitions, normal_id, init_id

    def evaluate_policy_exact(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
        policy_local: list[int],
    ) -> _PolicyEvalMetrics:
        """Exact Tarjan-SCC sparse linear evaluation of cost, jackpot credit, clicks & restarts."""
        n_states = len(states)
        adj: list[list[int]] = [[] for _ in range(n_states)]
        for s in range(1, n_states):
            pl = policy_local[s]
            if pl >= 0:
                adj[s] = [nid for nid, _ in transitions[s][pl].outcomes if nid != 0]

        sccs = _tarjan_sccs(n_states, adj)
        al_gross = [0.0] * n_states
        al_credit = [0.0] * n_states
        al_clicks = [0.0] * n_states
        be = [0.0] * n_states
        gammas = [[0.0] * n_states for _ in range(self.n_jackpots)]

        for comp in sccs:
            if len(comp) == 1:
                s = comp[0]
                pl = policy_local[s]
                if pl == _RESTART_ACTION:
                    be[s] = 1.0
                elif pl == _SELL_JACKPOT_ACTION:
                    st = states[s]
                    assert st is not None
                    j_idx = st[6]
                    al_credit[s] = self.jackpot_resales[j_idx] if j_idx >= 0 else 0.0
                    be[s] = 1.0
                    if 0 <= j_idx < self.n_jackpots:
                        gammas[j_idx][s] = 1.0
                elif pl < 0:
                    al_gross[s] = _INF
                else:
                    tr = transitions[s][pl]
                    p_self = 0.0
                    sg = tr.cost_ex + tr.extra_penalty_ex
                    sc = 0.0
                    sk = 0.0 if tr.action_idx < 0 else 1.0
                    sb = 0.0
                    s_gam = [0.0] * self.n_jackpots
                    for nid, pr in tr.outcomes:
                        if nid == s:
                            p_self += pr
                        elif nid != 0:
                            sg += pr * al_gross[nid]
                            sc += pr * al_credit[nid]
                            sk += pr * al_clicks[nid]
                            sb += pr * be[nid]
                            for j in range(self.n_jackpots):
                                s_gam[j] += pr * gammas[j][nid]
                    denom = 1.0 - p_self
                    if denom <= 1e-15:
                        al_gross[s] = _INF
                        be[s] = 1.0 if self.can_restart else 0.0
                    else:
                        inv_d = 1.0 / denom
                        al_gross[s] = sg * inv_d
                        al_credit[s] = sc * inv_d
                        al_clicks[s] = sk * inv_d
                        be[s] = sb * inv_d
                        for j in range(self.n_jackpots):
                            gammas[j][s] = s_gam[j] * inv_d
            else:
                m = len(comp)
                pos = {node: idx for idx, node in enumerate(comp)}
                if m <= 320:
                    rows: list[list[tuple[int, float]]] = []
                    rhs_g = [0.0] * m
                    rhs_b = [0.0] * m
                    rhs_c = [0.0] * m
                    rhs_k = [0.0] * m
                    rhs_gam = [[0.0] * m for _ in range(self.n_jackpots)]
                    for idx, s in enumerate(comp):
                        row_e: list[tuple[int, float]] = [(idx, 1.0)]
                        tr = transitions[s][policy_local[s]]
                        rg = tr.cost_ex + tr.extra_penalty_ex
                        rc = 0.0
                        rk = 0.0 if tr.action_idx < 0 else 1.0
                        rb = 0.0
                        for nid, pr in tr.outcomes:
                            j_pos = pos.get(nid)
                            if j_pos is not None:
                                row_e.append((j_pos, -pr))
                            elif nid != 0:
                                rg += pr * al_gross[nid]
                                rc += pr * al_credit[nid]
                                rk += pr * al_clicks[nid]
                                rb += pr * be[nid]
                                for j in range(self.n_jackpots):
                                    rhs_gam[j][idx] += pr * gammas[j][nid]
                        rows.append(row_e)
                        rhs_g[idx] = rg
                        rhs_b[idx] = rb
                        rhs_c[idx] = rc
                        rhs_k[idx] = rk
                    rhs_all: list[list[float]] = [rhs_g, rhs_b, rhs_c, rhs_k]
                    active_jp_rhs: list[int] = []
                    for j in range(self.n_jackpots):
                        if any(v > 0.0 for v in rhs_gam[j]):
                            rhs_all.append(rhs_gam[j])
                            active_jp_rhs.append(j)
                    sols = _solve_multi_rhs_linear(m, rows, rhs_all)
                    sol_g, sol_b, sol_c, sol_k = sols[0], sols[1], sols[2], sols[3]
                    for idx, s in enumerate(comp):
                        al_gross[s] = sol_g[idx]
                        be[s] = sol_b[idx]
                        al_credit[s] = sol_c[idx]
                        al_clicks[s] = sol_k[idx]
                    for offset, j in enumerate(active_jp_rhs):
                        sol_gj = sols[4 + offset]
                        for idx, s in enumerate(comp):
                            gammas[j][s] = sol_gj[idx]
                else:
                    for _ in range(600):
                        max_rel = 0.0
                        for s in comp:
                            tr = transitions[s][policy_local[s]]
                            ng = tr.cost_ex + tr.extra_penalty_ex
                            nc = 0.0
                            nk = 1.0
                            nb = 0.0
                            for nid, pr in tr.outcomes:
                                if nid != 0:
                                    ng += pr * al_gross[nid]
                                    nc += pr * al_credit[nid]
                                    nk += pr * al_clicks[nid]
                                    nb += pr * be[nid]
                            rg = abs(ng - al_gross[s]) / max(1.0, abs(ng))
                            rb = abs(nb - be[s])
                            al_gross[s] = ng
                            al_credit[s] = nc
                            al_clicks[s] = nk
                            be[s] = nb
                            max_rel = max(max_rel, rg, rb)
                        if max_rel < 1e-10:
                            break
                    for j in range(self.n_jackpots):
                        for _ in range(300):
                            max_d = 0.0
                            for s in comp:
                                tr = transitions[s][policy_local[s]]
                                ngj = sum(
                                    pr * gammas[j][nid] for nid, pr in tr.outcomes if nid != 0
                                )
                                max_d = max(max_d, abs(ngj - gammas[j][s]))
                                gammas[j][s] = ngj
                            if max_d < 1e-10:
                                break

        if self.can_restart and normal_id is not None:
            p_goal = max(0.0, min(1.0, 1.0 - be[normal_id]))
            if p_goal > 1e-15 and math.isfinite(al_gross[normal_id]):
                r_gross = (self.base_cost_ex + al_gross[normal_id]) / p_goal
                r_credit = al_credit[normal_id] / p_goal
                r_net = r_gross - r_credit
                r_clicks = al_clicks[normal_id] / p_goal
                r_restarts = be[normal_id] / p_goal
                p_jp_by = tuple(gammas[j][normal_id] for j in range(self.n_jackpots))
                cred_by = tuple(
                    (gammas[j][normal_id] * self.jackpot_resales[j]) / p_goal
                    for j in range(self.n_jackpots)
                )
            else:
                r_gross = r_net = r_clicks = r_restarts = _INF
                r_credit = 0.0
                p_jp_by = tuple(0.0 for _ in range(self.n_jackpots))
                cred_by = tuple(0.0 for _ in range(self.n_jackpots))

            vals_net = [0.0] + [
                (al_gross[s] - al_credit[s] + be[s] * r_net) if math.isfinite(al_gross[s]) else _INF
                for s in range(1, n_states)
            ]
        else:
            p_goal = 1.0
            r_gross = r_net = r_clicks = r_restarts = _INF
            r_credit = 0.0
            p_jp_by = tuple(0.0 for _ in range(self.n_jackpots))
            cred_by = tuple(0.0 for _ in range(self.n_jackpots))
            vals_net = [0.0] + [
                (al_gross[s] - al_credit[s]) if math.isfinite(al_gross[s]) else _INF
                for s in range(1, n_states)
            ]

        return _PolicyEvalMetrics(
            policy_local=list(policy_local),
            values_net=vals_net,
            alphas_gross=al_gross,
            alphas_credit=al_credit,
            alphas_clicks=al_clicks,
            betas=be,
            gammas=gammas,
            restart_net_ex=r_net,
            restart_gross_ex=r_gross,
            restart_credit_ex=r_credit,
            restart_clicks=r_clicks,
            restart_restarts=r_restarts,
            p_goal_normal=p_goal,
            p_jackpot_normal=sum(p_jp_by),
            p_jackpot_by_idx=p_jp_by,
            credit_by_jackpot_idx=cred_by,
        )

    def _solve_policy_iteration(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
        initial_policy: list[int],
        *,
        click_penalty_ex: float = 0.0,
        restart_penalty_ex: float = 0.0,
        collateral_penalty_ex: float = 0.0,
    ) -> list[int]:
        """Howard Policy Iteration over the hypergraph under a parameterized ergonomic objective."""
        n_states = len(states)
        policy_local = list(initial_policy)
        eff_base_cost = self.base_cost_ex + restart_penalty_ex

        packed_trs: list[list[tuple[float, tuple[tuple[int, float], ...]]]] = [
            [
                (
                    tr.cost_ex
                    + tr.extra_penalty_ex
                    + (0.0 if tr.action_idx < 0 else click_penalty_ex)
                    + collateral_penalty_ex * tr.collateral_brick_prob,
                    tr.outcomes,
                )
                for tr in trs
            ]
            for trs in transitions
        ]

        # Jackpot resales are capped during surrogate optimization so policies remain proper
        can_r = self.can_restart
        inf = _INF

        def _eval_surrogate() -> tuple[list[float], float, float]:
            adj: list[list[int]] = [[] for _ in range(n_states)]
            for s in range(1, n_states):
                pl = policy_local[s]
                if pl >= 0:
                    adj[s] = [nid for nid, _ in packed_trs[s][pl][1] if nid != 0]
            sccs = _tarjan_sccs(n_states, adj)
            al = [0.0] * n_states
            al_gross_s = [0.0] * n_states
            be = [0.0] * n_states
            for comp in sccs:
                if len(comp) == 1:
                    s = comp[0]
                    pl = policy_local[s]
                    if pl == _RESTART_ACTION:
                        be[s] = 1.0
                    elif pl == _SELL_JACKPOT_ACTION:
                        st = states[s]
                        assert st is not None
                        j_idx = st[6]
                        al[s] = -self.jackpot_resales[j_idx] if j_idx >= 0 else 0.0
                        be[s] = 1.0
                    elif pl < 0:
                        al[s] = inf
                        al_gross_s[s] = inf
                    else:
                        bc, outs = packed_trs[s][pl]
                        p_self = 0.0
                        sa = bc
                        sg = bc
                        sb = 0.0
                        for nid, pr in outs:
                            if nid == s:
                                p_self += pr
                            elif nid != 0:
                                sa += pr * al[nid]
                                sg += pr * al_gross_s[nid]
                                sb += pr * be[nid]
                        denom = 1.0 - p_self
                        if denom <= 1e-15:
                            al[s] = inf
                            al_gross_s[s] = inf
                            be[s] = 1.0 if can_r else 0.0
                        else:
                            inv_d = 1.0 / denom
                            al[s] = sa * inv_d
                            al_gross_s[s] = sg * inv_d
                            be[s] = sb * inv_d
                else:
                    m = len(comp)
                    pos = {node: idx for idx, node in enumerate(comp)}
                    if m <= 320:
                        rows: list[list[tuple[int, float]]] = []
                        ra = [0.0] * m
                        rg = [0.0] * m
                        rb = [0.0] * m
                        for idx, s in enumerate(comp):
                            re_l: list[tuple[int, float]] = [(idx, 1.0)]
                            bc, outs = packed_trs[s][policy_local[s]]
                            va = bc
                            vg = bc
                            vb = 0.0
                            for nid, pr in outs:
                                j = pos.get(nid)
                                if j is not None:
                                    re_l.append((j, -pr))
                                elif nid != 0:
                                    va += pr * al[nid]
                                    vg += pr * al_gross_s[nid]
                                    if can_r:
                                        vb += pr * be[nid]
                            rows.append(re_l)
                            ra[idx] = va
                            rg[idx] = vg
                            rb[idx] = vb
                        rhs_vec = [ra, rg, rb] if can_r else [ra, rg]
                        sols = _solve_multi_rhs_linear(m, rows, rhs_vec)
                        sa_l, sg_l = sols[0], sols[1]
                        sb_l = sols[2] if can_r else None
                        for idx, s in enumerate(comp):
                            al[s] = sa_l[idx]
                            al_gross_s[s] = sg_l[idx]
                            if sb_l is not None:
                                be[s] = sb_l[idx]
                    else:
                        for _ in range(500):
                            md = 0.0
                            for s in comp:
                                bc, outs = packed_trs[s][policy_local[s]]
                                na = bc
                                ng = bc
                                nb = 0.0
                                for nid, pr in outs:
                                    if nid != 0:
                                        na += pr * al[nid]
                                        ng += pr * al_gross_s[nid]
                                        nb += pr * be[nid]
                                md = max(md, abs(na - al[s]) / max(1.0, abs(na)), abs(nb - be[s]))
                                al[s] = na
                                al_gross_s[s] = ng
                                be[s] = nb
                            if md < 1e-9:
                                break

            if can_r and normal_id is not None:
                p_succ = 1.0 - be[normal_id]
                if p_succ > 1e-15 and math.isfinite(al[normal_id]):
                    # Keep effective restart value >= 25% of gross craft cost during PI so
                    # huge jackpots never make the policy abandon goal progress to farm jackpots!
                    gross_r = (eff_base_cost + al_gross_s[normal_id]) / p_succ
                    raw_r = (eff_base_cost + al[normal_id]) / p_succ
                    r_val = max(0.25 * gross_r, raw_r)
                else:
                    r_val = inf
                vals = [0.0] + [
                    (al[s] + be[s] * r_val) if math.isfinite(al[s]) else inf
                    for s in range(1, n_states)
                ]
            else:
                p_succ = 1.0
                r_val = inf
                vals = [0.0] + [al[s] for s in range(1, n_states)]
            return vals, r_val, p_succ

        for _ in range(25):
            vals, r_val, p_succ = _eval_surrogate()
            if can_r and p_succ <= 1e-15:
                break
            changed = False
            for s in range(1, n_states):
                cur_pl = policy_local[s]
                best_pl = cur_pl
                best_q = vals[s]
                tol = 1e-7 if best_q >= inf else max(1e-7, 1e-8 * abs(best_q))

                st = states[s]
                assert st is not None
                jp_idx = st[6]

                if can_r and s != normal_id:
                    if jp_idx >= 0:
                        # Cap optimization credit at 0.95 * r_val so we never loop-farm jackpots
                        eff_credit = (
                            min(self.jackpot_resales[jp_idx], 0.95 * r_val)
                            if math.isfinite(r_val)
                            else 0.0
                        )
                        sell_q = r_val - eff_credit
                        if sell_q < best_q - tol:
                            best_q = sell_q
                            best_pl = _SELL_JACKPOT_ACTION
                            tol = max(1e-7, 1e-8 * abs(best_q))
                    elif r_val < best_q - tol:
                        best_q = r_val
                        best_pl = _RESTART_ACTION
                        tol = max(1e-7, 1e-8 * abs(best_q))

                for local_i, (bc, outs) in enumerate(packed_trs[s]):
                    q = bc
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

        return policy_local

    def _build_proper_initial_policy(
        self,
        n_states: int,
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
    ) -> list[int]:
        rev_edges: list[list[tuple[int, int]]] = [[] for _ in range(n_states)]
        for s in range(1, n_states):
            for local_i, tr in enumerate(transitions[s]):
                for nid, _ in tr.outcomes:
                    rev_edges[nid].append((s, local_i))

        dist_to_term = [-1] * n_states
        dist_to_term[0] = 0
        policy_local = [_UNREACHABLE_ACTION] * n_states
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
                if policy_local[s] == _UNREACHABLE_ACTION and s != normal_id:
                    policy_local[s] = _RESTART_ACTION
        return policy_local

    def simulate_policy_percentiles(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        metrics: _PolicyEvalMetrics,
        start_id: int,
        *,
        include_initial_base_cost: bool,
        n_sims: int = 2500,
        seed: int = 42,
    ) -> tuple[float, float, float]:
        """Fast renewal-reward Monte Carlo `(p50, p80, p95)` directly on the exact policy graph."""
        if start_id == _TERM_ID:
            return 0.0, 0.0, 0.0
        exact_v = (
            metrics.restart_net_ex
            if (include_initial_base_cost and self.can_restart and start_id == self._normal_id_ref)
            else (self.base_cost_ex if include_initial_base_cost else 0.0)
            + metrics.values_net[start_id]
        )
        if not math.isfinite(exact_v):
            return 0.0, 0.0, 0.0

        policy_local = metrics.policy_local
        n_states = len(states)
        h_prob = [1.0] + [
            max(0.0, 1.0 - metrics.betas[s]) if self.can_restart else 1.0
            for s in range(1, n_states)
        ]
        rng = random.Random(seed)
        init_base = self.base_cost_ex if include_initial_base_cost else 0.0

        def _sample_success_cost(from_id: int, base_c: float) -> float:
            cur = from_id
            spend = base_c
            for _ in range(400):
                if cur == _TERM_ID:
                    return spend
                pl = policy_local[cur]
                if pl < 0:
                    return spend
                tr = transitions[cur][pl]
                spend += tr.cost_ex
                weighted = [
                    (nid, pr * h_prob[nid]) for nid, pr in tr.outcomes if pr * h_prob[nid] > 0.0
                ]
                tot = sum(w for _, w in weighted)
                if tot <= 0.0:
                    return spend
                r = rng.uniform(0.0, tot)
                acc = 0.0
                picked = weighted[-1][0]
                for nid, w in weighted:
                    acc += w
                    if r <= acc:
                        picked = nid
                        break
                cur = picked
            return spend

        def _sample_single_attempt(from_id: int, base_c: float) -> tuple[bool, float]:
            cur = from_id
            spend = base_c
            for _ in range(250):
                if cur == _TERM_ID:
                    return True, spend
                pl = policy_local[cur]
                if pl == _RESTART_ACTION:
                    return False, spend
                if pl == _SELL_JACKPOT_ACTION:
                    st = states[cur]
                    assert st is not None
                    j_idx = st[6]
                    credit = self.jackpot_resales[j_idx] if j_idx >= 0 else 0.0
                    return False, spend - credit
                if pl < 0:
                    return False, spend
                tr = transitions[cur][pl]
                spend += tr.cost_ex
                r = rng.random()
                acc = 0.0
                picked = tr.outcomes[-1][0]
                for nid, pr in tr.outcomes:
                    acc += pr
                    if r <= acc:
                        picked = nid
                        break
                cur = picked
            return False, spend

        p_succ_start = h_prob[start_id]
        if not self.can_restart or p_succ_start >= 1.0 - 1e-12:
            # Check deterministic single-path fast case
            if p_succ_start >= 1.0 - 1e-12:
                cur = start_id
                det_c = init_base
                is_det = True
                seen_d: set[int] = set()
                while cur != _TERM_ID:
                    if cur in seen_d:
                        is_det = False
                        break
                    seen_d.add(cur)
                    pl = policy_local[cur]
                    if pl < 0:
                        is_det = False
                        break
                    tr = transitions[cur][pl]
                    if len(tr.outcomes) != 1 or abs(tr.outcomes[0][1] - 1.0) > 1e-9:
                        is_det = False
                        break
                    det_c += tr.cost_ex
                    cur = tr.outcomes[0][0]
                if is_det:
                    return det_c, det_c, det_c
            samples = [_sample_success_cost(start_id, init_base) for _ in range(n_sims)]
            samples.sort()
            return (
                _percentile(samples, 0.50),
                _percentile(samples, 0.80),
                _percentile(samples, 0.95),
            )

        # Renewal-reward fast simulation from normal_id (and optional first attempt from start_id)
        norm_id = self._normal_id_ref if self._normal_id_ref is not None else start_id
        p_goal_norm = max(1e-12, metrics.p_goal_normal)
        beta_norm = max(0.0, min(1.0, 1.0 - p_goal_norm))

        succ_norm = [_sample_success_cost(norm_id, self.base_cost_ex) for _ in range(64)]
        mean_succ_norm = sum(succ_norm) / len(succ_norm)
        mean_att_norm = (
            self.base_cost_ex + metrics.alphas_gross[norm_id] - metrics.alphas_credit[norm_id]
        )
        exact_mean_fail = (
            (mean_att_norm - p_goal_norm * mean_succ_norm) / beta_norm
            if beta_norm > 1e-12
            else self.base_cost_ex
        )

        # Collect empirical non-goal attempt costs for dispersion (including jackpot credits)
        fail_samples: list[float] = []
        for _ in range(160):
            ok, c_att = _sample_single_attempt(norm_id, self.base_cost_ex)
            if not ok:
                fail_samples.append(c_att)
            if len(fail_samples) >= 80:
                break
        if fail_samples:
            emp_mean = sum(fail_samples) / len(fail_samples)
            shift = exact_mean_fail - emp_mean
            adj_fails = [x + shift for x in fail_samples]
            var_fail = sum((x - exact_mean_fail) ** 2 for x in adj_fails) / len(adj_fails)
            std_fail = math.sqrt(var_fail)
        else:
            adj_fails = []
            std_fail = 0.0

        log_q = math.log(max(1e-15, beta_norm)) if beta_norm > 0.0 else -1.0
        need_prefix_attempt = start_id != norm_id

        completed: list[float] = []
        for _ in range(n_sims):
            prefix_cost = 0.0
            if need_prefix_attempt:
                ok0, c0 = _sample_single_attempt(start_id, init_base)
                if ok0:
                    completed.append(c0)
                    continue
                prefix_cost = c0

            if beta_norm <= 1e-15:
                k_fails = 0
            else:
                u = max(1e-15, rng.random())
                k_fails = int(math.floor(math.log(u) / log_q))
            c_succ = rng.choice(succ_norm)
            if k_fails == 0:
                c_fail_sum = 0.0
            elif adj_fails and k_fails <= 24:
                c_fail_sum = sum(rng.choice(adj_fails) for _ in range(k_fails))
            elif std_fail > 0.0:
                c_fail_sum = k_fails * exact_mean_fail + math.sqrt(k_fails) * std_fail * rng.gauss(
                    0.0, 1.0
                )
            else:
                c_fail_sum = k_fails * exact_mean_fail
            completed.append(prefix_cost + c_fail_sum + c_succ)

        completed.sort()
        return (
            _percentile(completed, 0.50),
            _percentile(completed, 0.80),
            _percentile(completed, 0.95),
        )

    def extract_policy_steps(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        metrics: _PolicyEvalMetrics,
        start_id: int,
    ) -> tuple[list[CraftPolicyStep], list[str]]:
        """Extract canonical step-by-step playbook and jackpot stop-and-sell triggers."""
        steps: list[CraftPolicyStep] = []
        n_states = len(states)
        h_prob = [1.0] + [
            max(0.0, 1.0 - metrics.betas[s]) if self.can_restart else 1.0
            for s in range(1, n_states)
        ]
        cur_id = start_id
        visited: set[int] = set()
        step_idx = 0
        total_req = self._total_required_hits()

        while cur_id != _TERM_ID and cur_id not in visited and step_idx < 12:
            visited.add(cur_id)
            pl = metrics.policy_local[cur_id]
            if pl < 0:
                break
            tr = transitions[cur_id][pl]
            if tr.action_idx < 0:
                # Transparent 0-cost continue decision node (forfeiting jackpot sale)
                cur_id = tr.outcomes[0][0]
                continue
            act = self.actions[tr.action_idx]
            cur_st = states[cur_id]
            assert cur_st is not None
            cur_v = metrics.values_net[cur_id]
            cur_prog = self._goal_progress_score(cur_st[1])

            candidates: list[tuple[float, float, int, float]] = []
            for nid, pr in tr.outcomes:
                if nid == cur_id or nid in visited:
                    continue
                candidates.append((pr * h_prob[nid], -metrics.values_net[nid], nid, pr))
            if not candidates:
                break
            candidates.sort(reverse=True)
            top_win = candidates[0][0]
            best_nxt = candidates[0][2]
            for wm, _neg_v, nid, _pr in candidates:
                if top_win > 0.0 and wm < 0.20 * top_win:
                    break
                if nid == _TERM_ID:
                    best_nxt = _TERM_ID
                    break
                nst = states[nid]
                assert nst is not None
                if self._goal_progress_score(nst[1]) > cur_prog or nst[8] > cur_st[8]:
                    best_nxt = nid
                    break

            best_nxt_v = metrics.values_net[best_nxt]
            p_progress = sum(
                pr
                for nid, pr in tr.outcomes
                if nid == best_nxt
                or (nid != cur_id and metrics.values_net[nid] <= best_nxt_v + 1e-6)
            )
            step_idx += 1
            rarity_label = _INT_TO_RARITY[cur_st[0]].value.capitalize()
            when_desc = (
                f"{rarity_label} {self.base.name} "
                f"({cur_prog}/{total_req} goal progress"
                + (", fractured" if cur_st[8] != 0 else "")
                + f", {cur_st[3]}P/{cur_st[4]}S)"
            )
            miss_actions = {
                metrics.policy_local[nid]
                for nid, _ in tr.outcomes
                if nid != _TERM_ID and nid != best_nxt and metrics.values_net[nid] >= cur_v - 1e-6
            }
            if cur_st[8] != 0:
                on_miss = "repeat_on_fractured_base"
            elif not self.can_restart:
                on_miss = "repair_or_whittle"
            elif _SELL_JACKPOT_ACTION in miss_actions and _RESTART_ACTION in miss_actions:
                on_miss = "sell_jackpot_or_restart_base"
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

        # Collect active jackpot sell triggers under this policy
        jp_triggers: list[str] = []
        for j, jp in enumerate(self.jackpots):
            p_j = metrics.p_jackpot_by_idx[j] if j < len(metrics.p_jackpot_by_idx) else 0.0
            cred_j = (
                metrics.credit_by_jackpot_idx[j] if j < len(metrics.credit_by_jackpot_idx) else 0.0
            )
            if p_j > 0.0:
                jp_triggers.append(
                    f"Sell on {jp.spec.label} (+{jp.resale_ex:.1f} Ex resale, "
                    f"p={p_j * 100:.2f}%/base, E[credit]={cred_j:.2f} Ex)"
                )

        return steps, jp_triggers

    def solve_all_profiles(
        self,
        *,
        include_normal_anchor: bool = False,
        n_sims: int = 2500,
        seed: int = 42,
    ) -> tuple[HypergraphPlanSolution, dict[str, CraftProfilePlan]]:
        """Build hypergraph once and synthesize `optimal_ev`, `safe_steady`, and `low_click`."""
        states, state_to_id, transitions, normal_id, init_id = self.build_graph(
            include_normal_anchor=include_normal_anchor
        )
        self._normal_id_ref = normal_id
        n_states = len(states)
        base_policy = self._build_proper_initial_policy(n_states, transitions, normal_id)

        # 1. Exact optimal EV policy
        opt_pol = self._solve_policy_iteration(states, transitions, normal_id, base_policy)
        opt_met = self.evaluate_policy_exact(states, transitions, normal_id, opt_pol)

        start_is_normal = self.can_restart and normal_id is not None and init_id == normal_id
        ref_cost = (
            opt_met.restart_gross_ex
            if (start_is_normal and math.isfinite(opt_met.restart_gross_ex))
            else max(
                1.0,
                opt_met.values_net[init_id] if math.isfinite(opt_met.values_net[init_id]) else 10.0,
            )
        )

        # 2. Warm-started homotopy sweep on the SAME pre-built hypergraph (~6 fast solves)
        step_scale = max(0.5, self.base_cost_ex)
        sweep_params: list[tuple[float, float, float]] = [
            # (click_penalty_ex, restart_penalty_ex, collateral_penalty_ex)
            (0.0, 0.0, 0.0),
            # Steady / tail-compression frontier (gentle restart aversion, zero distortion)
            (0.0, 1.0 * step_scale, 0.0),
            (0.0, 2.5 * step_scale, 0.05 * ref_cost),
            # Low-click ergonomics frontier (penalize orb clicks + base restarts)
            (0.5, 1.5 * step_scale, 0.0),
            (2.5, 8.0 * step_scale, 0.0),
            (12.0, 35.0 * step_scale, 0.0),
        ]

        seen_policies: dict[tuple[int, ...], _PolicyEvalMetrics] = {tuple(opt_pol): opt_met}
        warm_pol = opt_pol
        for c_pen, r_pen, col_pen in sweep_params[1:]:
            pol = self._solve_policy_iteration(
                states,
                transitions,
                normal_id,
                warm_pol,
                click_penalty_ex=c_pen,
                restart_penalty_ex=r_pen,
                collateral_penalty_ex=col_pen,
            )
            warm_pol = pol
            key = tuple(pol)
            if key not in seen_policies:
                met = self.evaluate_policy_exact(states, transitions, normal_id, pol)
                if math.isfinite(met.values_net[init_id]) and (
                    not self.can_restart or met.p_goal_normal > 1e-12
                ):
                    seen_policies[key] = met

        # Evaluate percentiles with Common Random Numbers (same seed) for fair tail comparison
        evaluated: list[tuple[_PolicyEvalMetrics, float, float, float, float, float, float]] = []
        for met in seen_policies.values():
            if start_is_normal:
                ev_net = met.restart_net_ex
                ev_gross = met.restart_gross_ex
                ev_clicks = met.restart_clicks
            else:
                ev_net = self.base_cost_ex + met.values_net[init_id]
                ev_gross = (
                    self.base_cost_ex
                    + met.alphas_gross[init_id]
                    + (
                        met.betas[init_id] * met.restart_gross_ex
                        if self.can_restart and math.isfinite(met.restart_gross_ex)
                        else 0.0
                    )
                )
                ev_clicks = met.alphas_clicks[init_id] + (
                    met.betas[init_id] * met.restart_clicks
                    if self.can_restart and math.isfinite(met.restart_clicks)
                    else 0.0
                )

            p50, p80, p95 = self.simulate_policy_percentiles(
                states,
                transitions,
                met,
                init_id,
                include_initial_base_cost=True,
                n_sims=n_sims,
                seed=seed,
            )
            evaluated.append((met, ev_net, ev_gross, p50, p80, p95, ev_clicks))

        # Select optimal_ev
        best_ev_entry = min(evaluated, key=lambda x: (x[1], x[5], x[6]))
        opt_net_val = max(1.0, abs(best_ev_entry[1]))

        # Select safe_steady: lowest P95 / P80 tail risk; if tied on absolute P95, prefer
        # higher per-base success rate / tighter relative tail spread within +35% EV budget.
        safe_pool = [
            e for e in evaluated if e[1] <= best_ev_entry[1] + max(15.0, 0.35 * opt_net_val)
        ] or [best_ev_entry]
        strictly_lower_p95 = [e for e in safe_pool if e[5] < best_ev_entry[5] - 1.0]
        if strictly_lower_p95:
            safe_entry = min(strictly_lower_p95, key=lambda x: (x[5], x[4], x[1]))
        else:
            # Prefer higher p_succ (fewer restarts / tighter P95-P50 spread) within +35% EV
            safe_entry = min(
                safe_pool,
                key=lambda x: (
                    (x[5] - x[3]) / max(1.0, x[1]),  # relative tail spread (P95 - P50) / EV
                    -(x[0].p_goal_normal if start_is_normal else (1.0 - x[0].betas[init_id])),
                    x[5],
                    x[1],
                ),
            )

        # Select low_click: minimal expected clicks & base restarts within practical EV ceiling
        click_pool = [
            e for e in evaluated if e[1] <= best_ev_entry[1] + max(25.0, 2.5 * opt_net_val)
        ] or evaluated
        low_click_entry = min(
            click_pool,
            key=lambda x: (
                x[6] + 2.0 * (x[0].restart_restarts if start_is_normal else x[0].betas[init_id]),
                x[6],
                x[1],
            ),
        )

        def _build_profile_plan(
            name: Literal["optimal_ev", "safe_steady", "low_click"],
            entry: tuple[_PolicyEvalMetrics, float, float, float, float, float, float],
        ) -> CraftProfilePlan:
            met, ev_net, ev_gross, p50, p80, p95, ev_clicks = entry
            if start_is_normal:
                ev_restarts = met.restart_restarts
                ev_credit = met.restart_credit_ex
                p_succ = met.p_goal_normal
                p_jp = met.p_jackpot_normal
            else:
                ev_restarts = (
                    met.betas[init_id] * (1.0 + met.restart_restarts)
                    if (self.can_restart and math.isfinite(met.restart_restarts))
                    else 0.0
                )
                ev_credit = max(0.0, ev_gross - ev_net)
                p_succ = max(0.0, 1.0 - met.betas[init_id]) if self.can_restart else 1.0
                p_jp = sum(met.gammas[j][init_id] for j in range(self.n_jackpots))

            div_rate = self.price_book.divine_rate_ex
            ev_div = (ev_net / div_rate) if (div_rate and div_rate > 0) else None
            steps, jp_trigs = self.extract_policy_steps(states, transitions, met, init_id)

            if name == "optimal_ev":
                summary = (
                    f"Minimum net expected cost ({ev_net:.1f} Ex, "
                    f"{ev_clicks:.1f} clicks, {ev_restarts:.1f} restarts)."
                )
            elif name == "safe_steady":
                if met is best_ev_entry[0]:
                    summary = (
                        f"Already tail-risk optimal (P80={p80:.1f} Ex, P95={p95:.1f} Ex, "
                        f"p_succ={p_succ * 100:.2f}%/base)."
                    )
                else:
                    summary = (
                        f"Lower variance & tail risk (P80={p80:.1f} Ex, P95={p95:.1f} Ex vs "
                        f"{best_ev_entry[5]:.1f} Ex; EV={ev_net:.1f} Ex)."
                    )
            else:
                if met is best_ev_entry[0]:
                    summary = (
                        f"Already minimal clicks ({ev_clicks:.1f} clicks, "
                        f"{ev_restarts:.1f} restarts, EV={ev_net:.1f} Ex)."
                    )
                else:
                    summary = (
                        f"Reduced clicks/restarts ({ev_clicks:.1f} clicks vs "
                        f"{best_ev_entry[6]:.1f}, {ev_restarts:.1f} restarts; EV={ev_net:.1f} Ex)."
                    )

            return CraftProfilePlan(
                profile=name,
                summary=summary,
                expected_cost_ex=round(ev_net, 2),
                gross_expected_cost_ex=round(ev_gross, 2),
                expected_jackpot_credit_ex=round(ev_credit, 2),
                expected_cost_divine=round(ev_div, 3) if ev_div is not None else None,
                p50_ex=round(p50, 2),
                p80_ex=round(p80, 2),
                p95_ex=round(p95, 2),
                expected_clicks=round(ev_clicks, 2),
                expected_restarts=round(ev_restarts, 2),
                success_probability_per_base=round(p_succ, 6),
                jackpot_probability_per_base=round(p_jp, 6),
                policy_steps=steps,
                jackpot_triggers=jp_trigs,
            )

        profiles: dict[str, CraftProfilePlan] = {
            "optimal_ev": _build_profile_plan("optimal_ev", best_ev_entry),
            "safe_steady": _build_profile_plan("safe_steady", safe_entry),
            "low_click": _build_profile_plan("low_click", low_click_entry),
        }

        sol = HypergraphPlanSolution(
            states=states,
            state_to_id=state_to_id,
            actions=self.actions,
            transitions=transitions,
            normal_state_id=normal_id,
            init_state_id=init_id,
            can_restart=self.can_restart,
            want_specs=self.want_specs,
            flex_groups=self.flex_groups,
            atom_specs=self.atom_specs,
            jackpots=self.jackpots,
            solver=self,
            optimal_metrics=best_ev_entry[0],
        )
        return sol, profiles


def plan_craft_v2(
    engine: ModPoolEngine,
    *,
    base: str | BaseItemEntry,
    ilvl: int = 82,
    want_mods: Sequence[str] = (),
    flex_exprs: Sequence[str] = (),
    jackpot_exprs: Sequence[str] = (),
    currency_prices_ex: Mapping[str, float] | None = None,
    price_source: str = "fallback_reference_0.5.5",
    starting_state: CraftingState | ParsedItem | None = None,
    base_cost_ex: float = 0.0,
    buy_price_ex: float | None = None,
    trade_url: str | None = None,
    league: str = DEFAULT_LEAGUE,
    n_sims: int = 2500,
    seed: int = 42,
    use_fallback_prices: bool = True,
) -> CraftPlanV2Result:
    """Solve a PoE2 0.5.5 Hypergraph SSP v2 craft plan with `--want`, `--flex`, and `--jackpot`."""
    wants = [w.strip() for w in want_mods if w and w.strip()]
    flexes = [f.strip() for f in flex_exprs if f and f.strip()]
    jps_raw = [j.strip() for j in jackpot_exprs if j and j.strip()]
    if not wants and not flexes:
        raise ValueError("Provide at least one --target/--want or --flex modifier goal.")
    if base_cost_ex < 0:
        raise ValueError(f"base_cost_ex must be >= 0, got {base_cost_ex}.")

    for expr in wants:
        _guard_removed_lever_in_target(engine, expr)

    if isinstance(starting_state, CraftingState):
        init_state = starting_state.clone()
    elif isinstance(starting_state, ParsedItem):
        init_state = engine.parse_state_from_item(starting_state)
    else:
        b_entry = base if isinstance(base, BaseItemEntry) else engine.resolve_base(base)
        init_state = CraftingState(base=b_entry, ilvl=ilvl, rarity=ItemRarity.NORMAL)

    slug = init_state.base.poe2db_slug
    eff_ilvl = init_state.ilvl

    price_book = PriceBook.build(
        dict(currency_prices_ex) if currency_prices_ex is not None else None,
        use_fallback_prices=use_fallback_prices,
    )

    want_specs = [engine.resolve_target(slug, w, eff_ilvl) for w in wants]

    flex_raw_groups: list[tuple[int, str, list[TargetSpec]]] = []
    for f_expr in flexes:
        req_cnt, alts = parse_flex_expression(f_expr)
        for alt in alts:
            _guard_removed_lever_in_target(engine, alt)
        alt_specs = [engine.resolve_target(slug, alt, eff_ilvl) for alt in alts]
        flex_raw_groups.append((req_cnt, f_expr, alt_specs))

    jackpot_specs: list[JackpotSpec] = []
    warnings: list[str] = []
    for jp_expr in jps_raw:
        mod_q, explicit_ex = parse_jackpot_expression(
            jp_expr, divine_rate_ex=price_book.divine_rate_ex
        )
        _guard_removed_lever_in_target(engine, mod_q)
        jp_sp = engine.resolve_target(slug, mod_q, eff_ilvl)
        if explicit_ex is None:
            est_ex = _estimate_jackpot_resale_ex(
                engine, init_state.base, eff_ilvl, jp_sp, price_book, base_cost_ex
            )
            jackpot_specs.append(
                JackpotSpec(spec=jp_sp, resale_ex=est_ex, pricing_source="auto_estimated")
            )
            warnings.append(
                f"Auto-estimated jackpot resale for {jp_sp.label} at {est_ex:.1f} Ex "
                f"(pass '<mod>:<ex>' to set an exact market price)."
            )
        else:
            jackpot_specs.append(
                JackpotSpec(spec=jp_sp, resale_ex=explicit_ex, pricing_source="explicit")
            )

    if price_book.used_fallback:
        warnings.append(
            "Used reference Patch 0.5.5 fallback currency quotes for unpriced items; "
            "pass live EconomyService prices for real-time market accuracy."
        )

    all_target_specs = list(want_specs) + [sp for _, _, alts in flex_raw_groups for sp in alts]
    warnings.extend(engine.find_essence_tier_shortcuts(init_state.base, eff_ilvl, all_target_specs))

    can_restart = starting_state is None or init_state.rarity == ItemRarity.NORMAL
    solver = HypergraphSspSolver(
        engine,
        init_state.base,
        eff_ilvl,
        want_specs=want_specs,
        flex_raw_groups=flex_raw_groups,
        jackpots=jackpot_specs,
        price_book=price_book,
        base_cost_ex=base_cost_ex,
        can_restart=can_restart,
        use_fallback_prices=use_fallback_prices,
        init_state=init_state,
    )
    sol, profiles = solver.solve_all_profiles(n_sims=n_sims, seed=seed)
    opt_prof = profiles["optimal_ev"]

    # Build top single-step candidate evaluations from init_state
    from poe2brain.crafting.planner import CraftingPlanner

    planner = CraftingPlanner(engine)
    cand_evals: list[CraftActionEval] = planner.evaluate_step(
        init_state.base.name,
        eff_ilvl,
        solver.atom_specs,
        starting_state=init_state,
        currency_prices_ex=dict(currency_prices_ex) if currency_prices_ex is not None else None,
        use_fallback_prices=use_fallback_prices,
        max_collateral_prob=0.0 if starting_state is None else 1.0,
    )[:8]

    # Build jackpot valuation summaries under optimal_ev
    opt_met = sol.optimal_metrics
    jp_results: list[JackpotValuationResult] = []
    for j, jp in enumerate(solver.jackpots):
        p_j = opt_met.p_jackpot_by_idx[j] if j < len(opt_met.p_jackpot_by_idx) else 0.0
        cred_j = opt_met.credit_by_jackpot_idx[j] if j < len(opt_met.credit_by_jackpot_idx) else 0.0
        jp_results.append(
            JackpotValuationResult(
                label=jp.spec.label,
                family_id=jp.spec.family_id,
                affix_side=jp.spec.affix_side,
                resale_ex=round(jp.resale_ex, 2),
                pricing_source=jp.pricing_source,
                hit_probability_per_base=round(p_j, 6),
                expected_credit_ex=round(cred_j, 2),
            )
        )

    flex_results = [
        FlexTargetGroupResult(
            required_count=grp.required_count,
            total_alternatives=len(grp.alternatives),
            expression=grp.expression,
            alternatives=[sp.label for sp in grp.alternatives],
        )
        for grp in solver.flex_groups
    ]
    target_descs = [sp.label for sp in solver.want_specs] + [
        f"FLEX {g.required_count}/{g.total_alternatives}: {' | '.join(g.alternatives)}"
        for g in flex_results
    ]

    trade_cmp: TradeVsCraftComparison | None = None
    if buy_price_ex is not None:
        exp_c = opt_prof.expected_cost_ex
        diff = buy_price_ex - exp_c
        if abs(diff) <= 0.05 * max(buy_price_ex, abs(exp_c), 1.0):
            rec: Literal["buy", "craft", "tie", "craft_only"] = "tie"
            rat = (
                f"Market price ({buy_price_ex:.1f} Ex) is within 5% of net expected craft cost "
                f"({exp_c:.1f} Ex); buying avoids P80 tail risk ({opt_prof.p80_ex:.1f} Ex)."
            )
        elif buy_price_ex < exp_c:
            rec = "buy"
            rat = (
                f"Buy on market: saves {exp_c - buy_price_ex:.1f} Ex vs net crafting EV "
                f"({exp_c:.1f} Ex, P80={opt_prof.p80_ex:.1f} Ex)."
            )
        else:
            rec = "craft"
            rat = (
                f"Craft it: net expected cost ({exp_c:.1f} Ex, P80={opt_prof.p80_ex:.1f} Ex) "
                f"saves {buy_price_ex - exp_c:.1f} Ex vs market ({buy_price_ex:.1f} Ex)."
            )
        trade_cmp = TradeVsCraftComparison(
            recommendation=rec,
            market_price_exalted=round(buy_price_ex, 2),
            expected_craft_exalted=round(exp_c, 2),
            savings_exalted=round(diff, 2),
            trade_url=trade_url,
            rationale=rat,
        )

    return CraftPlanV2Result(
        base_type=init_state.base.name,
        base_group_slug=slug,
        item_level=eff_ilvl,
        league=league,
        price_source=price_source,
        want_targets=[sp.label for sp in solver.want_specs],
        flex_groups=flex_results,
        jackpots=jp_results,
        target_descriptions=target_descs,
        base_cost_exalted=round(base_cost_ex, 3),
        expected_cost_exalted=opt_prof.expected_cost_ex,
        gross_expected_cost_exalted=opt_prof.gross_expected_cost_ex,
        expected_jackpot_credit_exalted=opt_prof.expected_jackpot_credit_ex,
        expected_cost_divine=opt_prof.expected_cost_divine,
        p50_cost_exalted=opt_prof.p50_ex,
        p80_cost_exalted=opt_prof.p80_ex,
        p95_cost_exalted=opt_prof.p95_ex,
        expected_clicks=opt_prof.expected_clicks,
        expected_restarts=opt_prof.expected_restarts,
        success_probability_per_base=opt_prof.success_probability_per_base,
        jackpot_probability_per_base=opt_prof.jackpot_probability_per_base,
        recommended_profile="optimal_ev",
        profiles=profiles,
        policy_steps=opt_prof.policy_steps,
        candidate_actions=cand_evals,
        trade_vs_craft=trade_cmp,
        state_count=len(sol.states),
        action_count=len(sol.actions),
        warnings=warnings,
    )
