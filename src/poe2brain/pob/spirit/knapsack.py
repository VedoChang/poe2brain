# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exact 0/1 integer dynamic programming knapsack solver for Spirit reservations."""

from __future__ import annotations

import math
from collections.abc import Sequence

from poe2brain.pob.spirit.models import SpiritSkillReservation


def solve_spirit_knapsack(
    items: Sequence[SpiritSkillReservation],
    capacity: int,
) -> tuple[list[SpiritSkillReservation], list[SpiritSkillReservation], bool, str | None]:
    """Exact 0/1 integer dynamic programming knapsack over Spirit reservations.

    Guarantees global optimality over integer Spirit costs, respects `is_locked_include` locks,
    short-circuits in O(N) / O(1) space when remaining headroom covers all positive-value items,
    and breaks ties by preferring already-equipped skills and lower total Spirit cost.
    """
    cap = max(0, int(capacity))
    locked = [it for it in items if it.is_locked_include]
    optional = [it for it in items if not it.is_locked_include]

    locked_cost = sum(max(0, int(it.cost)) for it in locked)
    if locked_cost > cap:
        reason = (
            f"Locked include_skills require {locked_cost} Spirit, exceeding budget "
            f"{cap} (short by {locked_cost - cap} Spirit)."
        )
        return list(locked), list(optional), True, reason

    rem_cap = cap - locked_cost
    zero_cost_selected = [it for it in optional if it.cost <= 0 and it.value_score > 0]
    non_positive_dropped = [it for it in optional if it.value_score <= 0]
    dp_items = [it for it in optional if it.cost > 0 and it.value_score > 0]

    selected_opt: list[SpiritSkillReservation] = list(zero_cost_selected)
    dropped_opt: list[SpiritSkillReservation] = list(non_positive_dropped)

    total_opt_cost = sum(int(it.cost) for it in dp_items)
    if dp_items and rem_cap >= total_opt_cost:
        selected_opt.extend(dp_items)
    elif dp_items and rem_cap > 0:
        step = math.gcd(rem_cap, *(int(it.cost) for it in dp_items))
        step = max(1, step)
        scaled_cap = rem_cap // step
        n = len(dp_items)

        # State tuple: (scaled_value_int, equipped_count, -total_cost)
        dp: list[tuple[int, int, int]] = [(0, 0, 0)] * (scaled_cap + 1)
        keep: list[bytearray] = [bytearray(scaled_cap + 1) for _ in range(n)]

        for idx, item in enumerate(dp_items):
            c_raw = int(item.cost)
            c_scaled = c_raw // step
            if c_scaled > scaled_cap:
                continue
            v_int = int(round(item.value_score * 1000.0))
            eq_inc = 1 if item.is_equipped else 0
            row_keep = keep[idx]
            for w in range(scaled_cap, c_scaled - 1, -1):
                pv, peq, pneg_c = dp[w - c_scaled]
                cand = (pv + v_int, peq + eq_inc, pneg_c - c_raw)
                if cand > dp[w]:
                    dp[w] = cand
                    row_keep[w] = 1

        chosen_indices: set[int] = set()
        w = scaled_cap
        for idx in range(n - 1, -1, -1):
            if keep[idx][w]:
                chosen_indices.add(idx)
                w -= int(dp_items[idx].cost) // step

        for idx, item in enumerate(dp_items):
            if idx in chosen_indices:
                selected_opt.append(item)
            else:
                dropped_opt.append(item)
    else:
        dropped_opt.extend(dp_items)

    selected_all = [*locked, *selected_opt]
    return selected_all, dropped_opt, False, None
