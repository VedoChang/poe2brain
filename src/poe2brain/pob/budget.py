# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from fractions import Fraction
from typing import Literal

from pydantic import Field

from poe2brain.models.builds import BuildStats
from poe2brain.models.common import Poe2Model
from poe2brain.pob.service import BuildService, _to_build_stats

MAX_BUDGET_SLOTS = 10
MAX_BUDGET_COMBINATIONS = 256
BudgetObjective = Literal["dps", "defence"]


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
    with svc._scratch_slot(slot, prefix="budget", restore_slot=active_slot) as scratch:
        baseline_summary = svc.bridge.call(
            "get_build_summary", {"slot": scratch, "includeItemRaw": False}
        )
        baseline_config = baseline_summary.get("config")
        baseline = _to_build_stats(
            baseline_summary.get("stats") or {},
            character=baseline_summary.get("character"),
            skills=baseline_summary.get("skills"),
            tree=baseline_summary.get("tree"),
            config=baseline_config,
        )
        feasible: list[tuple[Fraction, list[BudgetPick], BuildStats]] = [
            (Fraction(0), [], baseline)
        ]

        def _eval_selection(
            cost: Fraction, selection: tuple[BudgetOffer, ...]
        ) -> tuple[Fraction, list[BudgetPick], BuildStats] | None:
            nonlocal evaluated_count
            evaluated_count += 1
            result = svc.bridge.call(
                "measure_budget_combination",
                {
                    "slot": scratch,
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
                return None
            after = _to_build_stats(
                result["stats"],
                character=result["character"],
                skills=result["skills"],
                tree=result["tree"],
                config=baseline_config,
            )
            if reason := _rejection(baseline, after):
                rejected[reason] += 1
                return None
            picks = []
            for offer in selection:
                item = result["items"][offer.slot]
                picks.append(
                    BudgetPick(
                        slot=offer.slot,
                        listing_id=offer.listing_id,
                        price_exalted=offer.price_exalted,
                        price_amount=offer.price_amount,
                        price_currency=offer.price_currency,
                        label=offer.label or item["label"],
                        trade_url=offer.trade_url,
                        required_level=item["requiredLevel"],
                        gold_fee=offer.gold_fee,
                    )
                )
            return (cost, picks, after)

        if assignments is not None:
            for cost, selection in assignments:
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
