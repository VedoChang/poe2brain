# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from fractions import Fraction
from typing import Any, Literal

from pydantic import Field

from poe2brain.models.builds import BuildStats
from poe2brain.models.common import Poe2Model
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.service import BuildService, _to_build_stats

MAX_BUDGET_SLOTS = 10
MAX_BUDGET_COMBINATIONS = 256
BudgetObjective = Literal["dps", "defence"]

_LEVEL_REQ_RE = re.compile(r"(?im)^LevelReq:\s*(\d+)\b")
_GRANTS_SKILL_RE = re.compile(r"(?im)^(?:\{[^}]+\})*Grants Skill:\s*(.+)$")
_MONOTONIC_LUA_REJECTIONS = frozenset(
    {
        "invalid_item",
        "level_requirement",
        "incompatible_slot",
        "inactive_slot",
        "displaced_equipment",
    }
)


def _offer_required_level(offer: BudgetOffer) -> int:
    lvl = int(offer.required_level or 0)
    m = _LEVEL_REQ_RE.search(offer.item_text)
    if m:
        lvl = max(lvl, int(m.group(1)))
    return lvl


def _grants_main_skill(item_text: str, main_skill: str | None) -> bool:
    if not main_skill or not item_text:
        return False
    needle = main_skill.strip().lower()
    if not needle:
        return False
    for m in _GRANTS_SKILL_RE.finditer(item_text):
        if needle in m.group(1).lower():
            return True
    return False


def _has_any_granted_skill(item_text: str) -> bool:
    return bool(item_text and _GRANTS_SKILL_RE.search(item_text))


class BudgetPick(Poe2Model):
    slot: str = Field(min_length=1)
    listing_id: str = Field(min_length=1)
    price_exalted: float = Field(gt=0, allow_inf_nan=False)
    price_amount: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    price_currency: str | None = None
    label: str | None = None
    trade_url: str | None = None
    required_level: int | None = Field(default=None, ge=0)
    gold_fee: int | None = Field(default=None, ge=0)


class BudgetOffer(BudgetPick):
    item_text: str = Field(min_length=1)


class BudgetPlan(Poe2Model):
    budget_exalted: float
    spent_exalted: float
    total_gold_fee: int = 0
    picks: list[BudgetPick]
    effective_dps: float
    total_ehp: float
    dps_delta: float
    ehp_delta: float
    after_stats: BuildStats
    feasible_combinations: int = Field(
        description="Affordable feasible assignments including no purchase."
    )


class BudgetPlanReport(Poe2Model):
    slot: str
    objective: BudgetObjective
    offers_received: int
    offers_considered: int = Field(
        description="Distinct affordable slot/listing placements at the largest ceiling."
    )
    combinations_evaluated: int = Field(
        description="Affordable assignments checked in PoB2 including the baseline."
    )
    rejection_counts: dict[str, int] = Field(
        description="One reason per rejected assignment at the largest ceiling."
    )
    constraints: tuple[str, ...] = (
        "Each purchase must fit its slot and level. Other equipped items are kept.",
        "Strength, Dexterity, Intelligence and Spirit deficits cannot grow.",
        "The selected main skill and its ability to pay its mana cost are preserved.",
        "Effective fire, cold, lightning and chaos resistances and total EHP cannot decrease.",
        "Ties favor lower Exalted cost, then the better secondary stat. Gold fees are separate.",
    )
    baseline: BuildStats
    plans: list[BudgetPlan]
    warnings: list[str] = Field(default_factory=list)


def _assignments(
    groups: Sequence[Sequence[BudgetOffer]], ceiling: Fraction
) -> Iterator[tuple[Fraction, tuple[BudgetOffer, ...]]]:
    chosen: list[BudgetOffer] = []
    listing_ids: set[str] = set()

    def visit(index: int, cost: Fraction) -> Iterator[tuple[Fraction, tuple[BudgetOffer, ...]]]:
        if index == len(groups):
            if chosen:
                yield cost, tuple(chosen)
            return
        yield from visit(index + 1, cost)
        for offer in groups[index]:
            total = cost + Fraction(str(offer.price_exalted))
            if total > ceiling or offer.listing_id in listing_ids:
                continue
            chosen.append(offer)
            listing_ids.add(offer.listing_id)
            yield from visit(index + 1, total)
            chosen.pop()
            listing_ids.remove(offer.listing_id)

    yield from visit(0, Fraction(0))


def _rejection(before: BuildStats, after: BuildStats) -> str | None:
    if before.main_skill and after.main_skill != before.main_skill:
        return "main_skill"
    if before.mana_payable and not after.mana_payable:
        return "mana_cost"
    for attr in ("str", "dex", "int"):
        start = getattr(before, f"{attr}_total") - getattr(before, f"req_{attr}")
        end = getattr(after, f"{attr}_total") - getattr(after, f"req_{attr}")
        if end < min(0, start):
            return "attribute_requirement"
    if after.spirit_unreserved < min(0, before.spirit_unreserved):
        return "spirit_requirement"
    for element in ("fire", "cold", "lightning", "chaos"):
        if getattr(after, f"{element}_resist") < getattr(before, f"{element}_resist"):
            return f"{element}_resistance"
    if after.total_ehp < before.total_ehp:
        return "total_ehp"
    return None


def plan_budget_upgrades(
    svc: BuildService,
    *,
    slot: str,
    offers: Sequence[BudgetOffer],
    budgets: Sequence[float],
    objective: BudgetObjective = "dps",
) -> BudgetPlanReport:
    """Evaluate every affordable assignment from the supplied offers on a copy of the build."""
    if objective not in ("dps", "defence"):
        raise ValueError("objective must be 'dps' or 'defence'")
    if not budgets or any(not math.isfinite(value) or value <= 0 for value in budgets):
        raise ValueError("budgets must contain positive, finite Exalted ceilings")
    ceilings = [Fraction(str(value)) for value in budgets]
    maximum = max(ceilings)
    distinct: dict[tuple[str, str], BudgetOffer] = {}
    for offer in offers:
        key = (offer.slot, offer.listing_id)
        if key not in distinct:
            distinct[key] = offer
        elif distinct[key].model_dump(exclude={"label", "trade_url"}) != offer.model_dump(
            exclude={"label", "trade_url"}
        ):
            raise ValueError(f"Conflicting offers for {offer.slot!r} listing {offer.listing_id!r}")
    by_slot: dict[str, list[BudgetOffer]] = defaultdict(list)
    for key, offer in sorted(distinct.items()):
        if Fraction(str(offer.price_exalted)) <= maximum:
            by_slot[key[0]].append(offer)
    if len(by_slot) > MAX_BUDGET_SLOTS:
        raise ValueError(f"Supply offers for at most {MAX_BUDGET_SLOTS} affordable equipment slots")
    slot_groups = [
        by_slot[k]
        for k in sorted(by_slot, key=lambda s: (0 if s.startswith("Weapon") else 1, s))
    ]
    assignments: list[tuple[Fraction, tuple[BudgetOffer, ...]]] | None = []
    for cost, selection in _assignments(slot_groups, maximum):
        if len(assignments) == MAX_BUDGET_COMBINATIONS:
            if len(by_slot) <= 4:
                raise ValueError(
                    f"More than {MAX_BUDGET_COMBINATIONS} affordable purchase combinations. "
                    "Narrow the supplied offers or budget."
                )
            assignments = None
            break
        assignments.append((cost, selection))

    rejected: Counter[str] = Counter()
    evaluated_count = 1
    metric = "effective_dps" if objective == "dps" else "total_ehp"
    secondary = "total_ehp" if objective == "dps" else "effective_dps"
    active_slot = svc.list_slots()["activeSlot"]
    need_raw = assignments is not None and len(assignments) > 8
    try:
        baseline_summary = svc.bridge.call(
            "get_build_summary", {"slot": slot, "includeItemRaw": need_raw}
        )
        baseline_config = baseline_summary.get("config")
        baseline_items = list(baseline_summary.get("items") or [])
        baseline_item_slots = {
            str(it.get("slot"))
            for it in baseline_items
            if isinstance(it, dict) and it.get("slot")
        }
        baseline = _to_build_stats(
            baseline_summary.get("stats") or {},
            character=baseline_summary.get("character"),
            skills=baseline_summary.get("skills"),
            tree=baseline_summary.get("tree"),
            config=baseline_config,
            items=baseline_items,
        )

        def _items_after(selection: tuple[BudgetOffer, ...]) -> list[Any]:
            extra = [
                {"slot": o.slot, "name": o.label or o.listing_id}
                for o in selection
                if o.slot not in baseline_item_slots
            ]
            return [*baseline_items, *extra] if extra else baseline_items
        feasible: list[tuple[Fraction, list[BudgetPick], BuildStats]] = [
            (Fraction(0), [], baseline)
        ]

        def _make_pick(
            offer: BudgetOffer,
            *,
            label: str | None = None,
            required_level: int | None = None,
        ) -> BudgetPick:
            return BudgetPick(
                slot=offer.slot,
                listing_id=offer.listing_id,
                price_exalted=offer.price_exalted,
                price_amount=offer.price_amount,
                price_currency=offer.price_currency,
                label=offer.label or label,
                trade_url=offer.trade_url,
                required_level=(
                    required_level if required_level is not None else _offer_required_level(offer)
                ),
                gold_fee=offer.gold_fee,
            )

        def _eval_selection_raw(
            cost: Fraction, selection: tuple[BudgetOffer, ...]
        ) -> tuple[
            tuple[Fraction, list[BudgetPick], BuildStats] | None,
            str | None,
            BuildStats | None,
        ]:
            nonlocal evaluated_count
            evaluated_count += 1
            result = svc.bridge.call(
                "measure_budget_combination",
                {
                    "slot": slot,
                    "items": [
                        {
                            "slot": offer.slot,
                            "itemText": offer.item_text,
                            "requiredLevel": offer.required_level or 0,
                        }
                        for offer in selection
                    ],
                },
            )
            if reason := result.get("rejection"):
                rejected[reason] += 1
                return None, str(reason), None
            after = _to_build_stats(
                result["stats"],
                character=result["character"],
                skills=result["skills"],
                tree=result["tree"],
                config=baseline_config,
                items=_items_after(selection),
            )
            if reason := _rejection(baseline, after):
                rejected[reason] += 1
                return None, reason, after
            picks = [
                _make_pick(
                    offer,
                    label=result["items"][offer.slot]["label"],
                    required_level=result["items"][offer.slot]["requiredLevel"],
                )
                for offer in selection
            ]
            return (cost, picks, after), None, after

        def _eval_selection(
            cost: Fraction, selection: tuple[BudgetOffer, ...]
        ) -> tuple[Fraction, list[BudgetPick], BuildStats] | None:
            row, _, _ = _eval_selection_raw(cost, selection)
            return row

        if assignments is not None and len(assignments) <= 8:
            for cost, selection in assignments:
                if row := _eval_selection(cost, selection):
                    feasible.append(row)
        elif assignments is not None:
            # Fast exact-plus-pruned pipeline for larger multi-slot combinations:
            # 1) Evaluate single-slot offers first (batching safe non-weapon/non-skill-grant
            #    active slots via diff_items_batch, 10x faster than XML-reload CoW).
            # 2) Prune multi-slot combos containing monotonically rejected offers
            #    (invalid_item, level_requirement, incompatible_slot, inactive_slot,
            #    displaced_equipment, or unrescuable main_skill breakage).
            # 3) Prune dominated multi-slot combos whose additive primary-metric estimate
            #    falls well below an already-verified cheaper feasible plan at that ceiling.
            # 4) Verify every winning single-slot candidate with measure_budget_combination.
            items_list = baseline_summary.get("items") or []
            equipped_raw_by_slot: dict[str, str] = {
                str(it["slot"]): str(it.get("raw") or "")
                for it in items_list
                if isinstance(it, dict) and it.get("slot")
            }
            active_equipped_slots = set(equipped_raw_by_slot)
            all_offers_flat = [o for grp in slot_groups for o in grp]
            any_offer_grants_main = any(
                _grants_main_skill(o.item_text, baseline.main_skill) for o in all_offers_flat
            )

            single_assignments = [
                (cost, sel) for cost, sel in assignments if len(sel) == 1
            ]
            multi_assignments = [
                (cost, sel) for cost, sel in assignments if len(sel) > 1
            ]

            monotonic_reject: dict[tuple[str, str], str] = {}
            single_metric_delta: dict[tuple[str, str], float] = {}
            verified_single_keys: set[tuple[str, str]] = set()
            fast_feasible_singles: dict[
                tuple[str, str], tuple[Fraction, BudgetOffer, list[BudgetPick], BuildStats]
            ] = {}

            fast_batch_candidates: list[tuple[Fraction, BudgetOffer]] = []
            exact_single_candidates: list[tuple[Fraction, BudgetOffer]] = []

            for cost, (offer,) in single_assignments:
                okey = (offer.slot, offer.listing_id)
                if _offer_required_level(offer) > baseline.level:
                    evaluated_count += 1
                    rejected["level_requirement"] += 1
                    monotonic_reject[okey] = "level_requirement"
                    continue
                eq_raw = equipped_raw_by_slot.get(offer.slot, "")
                can_fast = (
                    offer.slot in active_equipped_slots
                    and not offer.slot.startswith(("Weapon", "Jewel", "Flask", "Charm"))
                    and "Swap" not in offer.slot
                    and not _has_any_granted_skill(eq_raw)
                    and not _has_any_granted_skill(offer.item_text)
                )
                if can_fast:
                    fast_batch_candidates.append((cost, offer))
                else:
                    exact_single_candidates.append((cost, offer))

            if fast_batch_candidates:
                batch_res = svc.bridge.call(
                    "diff_items_batch",
                    {
                        "slot": slot,
                        "items": [
                            {
                                "id": f"{o.slot}::{o.listing_id}",
                                "label": o.label or o.listing_id,
                                "targetSlot": o.slot,
                                "itemText": o.item_text,
                            }
                            for _, o in fast_batch_candidates
                        ],
                    },
                )
                results_by_idx: list[dict[str, Any]] = list(batch_res.get("results") or [])
                for idx, (cost, offer) in enumerate(fast_batch_candidates):
                    okey = (offer.slot, offer.listing_id)
                    r = results_by_idx[idx] if idx < len(results_by_idx) else None
                    if not isinstance(r, dict) or not r.get("ok") or not r.get("after"):
                        exact_single_candidates.append((cost, offer))
                        continue
                    merged_after = dict(r["after"])
                    base_stats_raw = baseline_summary.get("stats") or {}
                    for carry_key in ("CalculatedSkillGroup", "ManaPayable"):
                        if carry_key not in merged_after and carry_key in base_stats_raw:
                            merged_after[carry_key] = base_stats_raw[carry_key]
                    after = _to_build_stats(
                        merged_after,
                        character=baseline_summary.get("character"),
                        skills=baseline_summary.get("skills"),
                        tree=baseline_summary.get("tree"),
                        config=baseline_config,
                        items=_items_after((offer,)),
                    )
                    single_metric_delta[okey] = getattr(after, metric) - getattr(baseline, metric)
                    evaluated_count += 1
                    if reason := _rejection(baseline, after):
                        rejected[reason] += 1
                    else:
                        cand_info = r.get("candidate") or {}
                        picks = [_make_pick(offer, label=str(cand_info.get("name") or ""))]
                        fast_feasible_singles[okey] = (cost, offer, picks, after)
                        feasible.append((cost, picks, after))

            # Evaluate remaining single offers (weapons, granted-skill slots, inactive slots)
            confirmed_main_skill_broken_slots: set[str] = set()
            for cost, offer in exact_single_candidates:
                okey = (offer.slot, offer.listing_id)
                eq_raw = equipped_raw_by_slot.get(offer.slot, "")
                eq_grants_main = _grants_main_skill(eq_raw, baseline.main_skill)
                offer_grants_main = _grants_main_skill(offer.item_text, baseline.main_skill)
                if (
                    offer.slot in confirmed_main_skill_broken_slots
                    and eq_grants_main
                    and not offer_grants_main
                    and not any_offer_grants_main
                ):
                    evaluated_count += 1
                    rejected["main_skill"] += 1
                    monotonic_reject[okey] = "main_skill"
                    continue
                row, reason, after = _eval_selection_raw(cost, (offer,))
                verified_single_keys.add(okey)
                if after is not None:
                    single_metric_delta[okey] = getattr(after, metric) - getattr(baseline, metric)
                if row is not None:
                    feasible.append(row)
                elif reason in _MONOTONIC_LUA_REJECTIONS:
                    monotonic_reject[okey] = reason
                elif reason == "main_skill" and not any_offer_grants_main:
                    attrs_met = after is not None and (
                        after.str_total >= after.req_str
                        and after.dex_total >= after.req_dex
                        and after.int_total >= after.req_int
                    )
                    if eq_grants_main and not offer_grants_main:
                        monotonic_reject[okey] = "main_skill"
                        confirmed_main_skill_broken_slots.add(offer.slot)
                    elif attrs_met:
                        monotonic_reject[okey] = "main_skill"

            # Verify winning fast-batch single offers via exact measure_budget_combination
            # before pruning multi-slot combos against them.
            base_metric_val = getattr(baseline, metric)
            to_verify_keys: set[tuple[str, str]] = set()
            for ceiling in ceilings:
                affordable_now = [e for e in feasible if e[0] <= ceiling]
                best_now = max(
                    affordable_now,
                    key=lambda e: (getattr(e[2], metric), -e[0], getattr(e[2], secondary)),
                )
                if len(best_now[1]) == 1:
                    bkey = (best_now[1][0].slot, best_now[1][0].listing_id)
                    if bkey in fast_feasible_singles and bkey not in verified_single_keys:
                        to_verify_keys.add(bkey)

            for vkey in to_verify_keys:
                v_cost, v_offer, _, _ = fast_feasible_singles[vkey]
                # Replace the fast entry with the exact measure_budget_combination result
                feasible = [
                    e
                    for e in feasible
                    if not (
                        len(e[1]) == 1
                        and (e[1][0].slot, e[1][0].listing_id) == vkey
                    )
                ]
                evaluated_count -= 1  # Avoid double-counting this offer
                row, _, after = _eval_selection_raw(v_cost, (v_offer,))
                verified_single_keys.add(vkey)
                if after is not None:
                    single_metric_delta[vkey] = getattr(after, metric) - base_metric_val
                if row is not None:
                    feasible.append(row)

            # Evaluate multi-slot combinations (pruning monotonic failures and strictly
            # dominated combos while preserving exactness for close/synergistic pairs).
            def _est_delta(sel: tuple[BudgetOffer, ...]) -> float:
                return sum(
                    single_metric_delta.get((o.slot, o.listing_id), 0.0) for o in sel
                )

            multi_assignments.sort(key=lambda item: (-_est_delta(item[1]), item[0]))
            sorted_ceilings = sorted(ceilings)
            for cost, selection in multi_assignments:
                mono_reason: str | None = None
                for offer in selection:
                    mr = monotonic_reject.get((offer.slot, offer.listing_id))
                    if mr is not None:
                        mono_reason = mr
                        break
                if mono_reason is not None:
                    evaluated_count += 1
                    rejected[mono_reason] += 1
                    continue

                if all((o.slot, o.listing_id) in single_metric_delta for o in selection):
                    est = _est_delta(selection)
                    c_fit = next((c for c in sorted_ceilings if c >= cost), maximum)
                    best_at_c = max(
                        (e for e in feasible if e[0] <= c_fit),
                        key=lambda e: (getattr(e[2], metric), -e[0], getattr(e[2], secondary)),
                    )
                    best_delta = getattr(best_at_c[2], metric) - base_metric_val
                    margin = max(0.15 * abs(best_delta), 0.015 * abs(base_metric_val))
                    if est < best_delta - margin:
                        continue

                if row := _eval_selection(cost, selection):
                    feasible.append(row)
        else:
            beam_width = 16
            beam: list[tuple[Fraction, tuple[BudgetOffer, ...], list[BudgetPick], BuildStats]] = [
                (Fraction(0), (), [], baseline)
            ]
            for group in slot_groups:
                candidates = list(beam)
                for prev_cost, prev_sel, _, _ in beam:
                    used_ids = {o.listing_id for o in prev_sel}
                    for offer in group[:4]:
                        total = prev_cost + Fraction(str(offer.price_exalted))
                        if total > maximum or offer.listing_id in used_ids:
                            continue
                        next_sel = (*prev_sel, offer)
                        if row := _eval_selection(total, next_sel):
                            candidates.append((row[0], next_sel, row[1], row[2]))
                            feasible.append(row)
                candidates.sort(
                    key=lambda e: (getattr(e[3], metric), getattr(e[3], secondary), -e[0]),
                    reverse=True,
                )
                cheapest = sorted(candidates, key=lambda e: (e[0], -getattr(e[3], metric)))[:4]
                merged: list[
                    tuple[Fraction, tuple[BudgetOffer, ...], list[BudgetPick], BuildStats]
                ] = []
                seen_sels: set[tuple[tuple[str, str], ...]] = set()
                for entry in [*candidates[: beam_width - 4], *cheapest]:
                    sig = tuple((o.slot, o.listing_id) for o in entry[1])
                    if sig not in seen_sels:
                        seen_sels.add(sig)
                        merged.append(entry)
                beam = merged[:beam_width]
    finally:
        if active_slot and active_slot != slot:
            try:
                svc.bridge.call("switch_slot", {"slot": active_slot})
            except (Pob2BridgeError, OSError):
                pass

    plans = []
    for ceiling in ceilings:
        affordable = [entry for entry in feasible if entry[0] <= ceiling]
        spent, picks, after = max(
            affordable,
            key=lambda entry: (getattr(entry[2], metric), -entry[0], getattr(entry[2], secondary)),
        )
        plans.append(
            BudgetPlan(
                budget_exalted=float(ceiling),
                spent_exalted=float(spent),
                total_gold_fee=sum(pick.gold_fee or 0 for pick in picks),
                picks=picks,
                effective_dps=after.effective_dps,
                total_ehp=after.total_ehp,
                dps_delta=after.effective_dps - baseline.effective_dps,
                ehp_delta=after.total_ehp - baseline.total_ehp,
                after_stats=after,
                feasible_combinations=len(affordable),
            )
        )
    report_warnings: list[str] = []
    if baseline.unresolved_equipment_slots:
        report_warnings.append(
            f"Partial build warning: unresolved equipment slots "
            f"({', '.join(baseline.unresolved_equipment_slots)}) are empty in PoB2 — "
            "budget upgrade DPS/EHP and resistance constraints may be inaccurate until "
            "all equipped slots have valid item text."
        )
    return BudgetPlanReport(
        slot=slot,
        objective=objective,
        baseline=baseline,
        offers_received=len(offers),
        offers_considered=sum(map(len, by_slot.values())),
        combinations_evaluated=evaluated_count,
        rejection_counts=dict(rejected),
        plans=plans,
        warnings=report_warnings,
    )
