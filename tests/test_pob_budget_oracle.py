# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import os
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.budget import BudgetObjective, BudgetOffer, plan_budget_upgrades

FIXTURE = Path(__file__).parents[1] / "benchmarks" / "fixtures" / "fixed-budget-oracle-offers.json"
CHARACTER = "https://poe.ninja/poe2/builds/forbiddenrites/character/0bibea-1410/FR_obi"
AMULET = "Entropy Noose Stellar Amulet"
RING = "Miracle Nail Unset Ring"
WAND = "Hate Scratch Attuned Wand"


@pytest.mark.skipif(os.environ.get("POE2_LIVE_TESTS") != "1", reason="Uses a poe.ninja snapshot")
@pytest.mark.parametrize(
    ("snapshot", "objective", "winner", "spent", "dps", "ehp"),
    [
        ("day-2", "dps", {WAND}, 260.3108, 28148.40, 8177.66),
        (
            "day-2",
            "defence",
            {AMULET, RING, "Entropy Carapace Vile Robe"},
            262.6942,
            27017.85,
            9566.57,
        ),
        ("day-3", "dps", {AMULET, RING}, 165.0777, 66514.22, 12111.90),
    ],
)
def test_budget_changes_with_character_and_objective(
    snapshot: str,
    objective: BudgetObjective,
    winner: set[str],
    spent: float,
    dps: float,
    ehp: float,
) -> None:
    offers = TypeAdapter(list[BudgetOffer]).validate_json(FIXTURE.read_bytes())
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        original = service.load_build(f"{CHARACTER}?timemachine={snapshot}", slot="oracle")
        report = plan_budget_upgrades(
            service, slot="oracle", offers=offers, budgets=[1, 100, 265], objective=objective
        )
        assert service.get_stats("oracle") == original
    keep, amulet, best = report.plans
    assert keep.picks == [] and keep.spent_exalted == 0
    assert [pick.label for pick in amulet.picks] == [AMULET]
    assert {pick.label for pick in best.picks} == winner
    assert best.spent_exalted == spent
    assert best.effective_dps == pytest.approx(dps, abs=0.01)
    assert best.total_ehp == pytest.approx(ehp, abs=0.01)
