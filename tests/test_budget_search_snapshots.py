# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import json
import os
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.budget import BudgetOffer, plan_budget_upgrades

FIXTURE = Path(__file__).parents[1] / "benchmarks/fixtures/automatic-upgrade-offers.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.skipif(os.environ.get("POE2_LIVE_TESTS") != "1", reason="Uses poe.ninja snapshots")
@pytest.mark.parametrize("character", CASES)
def test_replay_automatic_market_sample(character: str) -> None:
    case = CASES[character]
    offers = TypeAdapter(list[BudgetOffer]).validate_python(case["offers"])
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        original = service.load_build(case["snapshot"], slot=character)
        report = plan_budget_upgrades(
            service,
            slot=character,
            offers=offers,
            budgets=[row["budget"] for row in case["expected"]],
        )
        assert service.get_stats(character) == original
    for plan, expected in zip(report.plans, case["expected"], strict=True):
        assert [p.label for p in plan.picks] == expected["picks"]
        assert plan.spent_exalted == expected["spent"]
        assert plan.effective_dps == pytest.approx(expected["dps"], abs=0.01)
        assert plan.total_ehp == pytest.approx(expected["ehp"], abs=0.01)
