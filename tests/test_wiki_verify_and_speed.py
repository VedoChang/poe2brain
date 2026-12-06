# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for P2-2 (wiki mechanic --verify, wiki companion) and P2-4 (budget/instill/rune speed)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server
from poe2brain.cli import app
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.pob import BuildService
from poe2brain.pob.budget import BudgetOffer, plan_budget_upgrades
from poe2brain.pob.optimizer import (
    _score_anoint_node,
    optimize_rune_sockets,
    rank_passive_upgrades,
)


@pytest.fixture(scope="module")
def knowledge_svc() -> KnowledgeService:
    return KnowledgeService()


def test_wiki_mechanic_verify_all_cards_fast_zero_conflicts(
    knowledge_svc: KnowledgeService,
) -> None:
    t0 = time.perf_counter()
    report = knowledge_svc.verify_mechanics()
    elapsed = time.perf_counter() - t0

    assert elapsed < 2.0, f"verify_mechanics took {elapsed:.2f}s (>2.0s)"
    assert report.checked_cards >= 50
    assert report.verified_count >= 25
    assert report.conflict_count == 0
    assert report.conflicts == []
    assert report.verified_count + report.static_only_count + report.conflict_count == (
        report.checked_cards
    )

    by_slug = {c.slug: c for c in report.cards}
    for key_slug in (
        "elemental_infusions_0_5_5",
        "crafting_liquid_emotions_jewel_crafting",
        "crafting_augment_sockets_overwrite_and_bonded",
        "spirit_reservation_and_weapon_sets",
        "lineage_supports_endgame",
        "tablets_in_map_device_and_towers",
        "waystone_revives_portal_scaling",
        "vaal_temple_incursion_currencies_0_4",
    ):
        assert key_slug in by_slug, f"Missing verified card {key_slug}"
        assert by_slug[key_slug].status == "verified", by_slug[key_slug]
        assert by_slug[key_slug].checks_passed >= 1

    if report.pob2_available:
        for pob_slug in (
            "armour_formula_and_before_resistances",
            "deflection_0_5_formula",
            "passive_block_cap_50_and_active_block",
            "energy_shield_chaos_2x_and_bleed_poison_bypass",
        ):
            assert by_slug[pob_slug].status == "verified", by_slug[pob_slug]


def test_wiki_mechanic_verify_sqlite_only_fallback(
    knowledge_svc: KnowledgeService, tmp_path: Path
) -> None:
    report = knowledge_svc.verify_mechanics(pob2_dir=tmp_path / "nonexistent_pob2")
    assert report.pob2_available is False
    assert report.conflict_count == 0
    assert report.verified_count >= 20


def test_wiki_mechanic_verify_cli_and_mcp() -> None:
    runner = CliRunner()

    res_all = runner.invoke(app, ["wiki", "mechanic", "--verify", "--json"])
    assert res_all.exit_code == 0, res_all.output
    data_all = json.loads(res_all.stdout)
    assert data_all["conflict_count"] == 0
    assert data_all["conflicts"] == []
    assert data_all["verified_count"] >= 25
    assert data_all["checked_cards"] >= 50

    res_topic = runner.invoke(app, ["wiki", "mechanic", "deflection", "--verify", "--json"])
    assert res_topic.exit_code == 0, res_topic.output
    data_topic = json.loads(res_topic.stdout)
    assert data_topic["conflict_count"] == 0
    assert data_topic["checked_cards"] >= 1
    assert any(c["slug"] == "deflection_0_5_formula" for c in data_topic["cards"])
    assert data_topic["facts"]

    res_inf = runner.invoke(app, ["wiki", "mechanic", "infusion", "--verify", "--json"])
    assert res_inf.exit_code == 0, res_inf.output
    data_inf = json.loads(res_inf.stdout)
    assert data_inf["conflict_count"] == 0
    assert any(
        c["slug"] == "elemental_infusions_0_5_5" and c["status"] == "verified"
        for c in data_inf["cards"]
    )

    mcp_res = mcp_server.poe2_explain_mechanic(verify=True)
    assert mcp_res["conflict_count"] == 0
    assert mcp_res["verified_count"] >= 25
    assert mcp_res["checked_cards"] >= 50

    # Missing topic without --verify should fail cleanly
    res_bad = runner.invoke(app, ["wiki", "mechanic"])
    assert res_bad.exit_code != 0


def test_wiki_companion_query_tameable_cli_and_mcp(
    knowledge_svc: KnowledgeService,
) -> None:
    all_rep = knowledge_svc.inspect_companion(limit=10)
    assert all_rep.total_catalog >= 600
    assert all_rep.total_tameable_beasts >= 150
    assert all_rep.count == 10
    assert all_rep.tame_beast_rule

    tame_rep = knowledge_svc.inspect_companion(tameable=True, limit=12)
    assert tame_rep.tameable_only is True
    assert tame_rep.count == 12
    assert all(c.is_tameable_beast for c in tame_rep.companions)
    assert all(c.monster_category == "Beast" for c in tame_rep.companions)

    beetle_rep = knowledge_svc.inspect_companion("Beetle", tameable=True, max_spirit=50, limit=5)
    assert beetle_rep.count >= 1
    assert all(c.is_tameable_beast for c in beetle_rep.companions)
    assert all((c.spectre_spirit or 0) <= 50 for c in beetle_rep.companions)

    demon_rep = knowledge_svc.inspect_companion(category="Demon", max_spirit_pct=40.0, limit=5)
    assert demon_rep.count >= 1
    assert all(c.monster_category == "Demon" for c in demon_rep.companions)
    assert all((c.companion_spirit_pct or 0.0) <= 40.0 for c in demon_rep.companions)

    empty_rep = knowledge_svc.inspect_companion(limit=0)
    assert empty_rep.count == 0 and empty_rep.companions == []

    runner = CliRunner()
    cli_res = runner.invoke(
        app, ["wiki", "companion", "Crab", "--tameable", "--limit", "5", "--json"]
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_data = json.loads(cli_res.stdout)
    assert cli_data["tameable_only"] is True
    assert cli_data["count"] >= 1
    assert all(c["is_tameable_beast"] for c in cli_data["companions"])

    # MCP facade execute_inspect_companion + poe2_search_knowledge category routing
    exec_data = mcp_server.execute_inspect_companion(query="Beetle", tameable=True, limit=5)
    assert exec_data["count"] >= 1
    assert all(c["is_tameable_beast"] for c in exec_data["companions"])

    mcp_search = mcp_server.poe2_search_knowledge("Beetle", category="tameable", limit=5)
    assert mcp_search["count"] >= 1
    assert all(c["is_tameable_beast"] for c in mcp_search["companions"])


def test_anoint_prescorer_avoids_per_denominator_inflation() -> None:
    cfg = {"conditionMoving": True, "conditionEnemyIgnited": True}
    kwargs: dict[str, Any] = dict(
        stat="FullDPS",
        weapon_hay="bow heavy bow quiver primed quiver",
        skill_hay="ice shot freezing mark herald of ice",
        cfg_input=cfg,
        is_attack=True,
        is_spell=False,
        is_minion=False,
        is_crit=True,
        has_mark=True,
        has_curse=False,
        has_herald=True,
        has_flask=True,
        has_totem=False,
        is_es_heavy=False,
    )
    falcon_score = _score_anoint_node(
        [
            "4% increased Attack Speed",
            "1% increased Attack Speed per 400 Accuracy Rating, up to 20%",
        ],
        **kwargs,
    )
    assert falcon_score < 200.0, f"per-400 denominator inflated score to {falcon_score}"

    stand_score = _score_anoint_node(
        [
            "Projectiles have 40% increased Critical Damage Bonus against Enemies within 2m",
            "Projectiles deal 25% increased Damage with Hits against Enemies within 2m",
        ],
        **kwargs,
    )
    marked_score = _score_anoint_node(
        [
            "Enemies you Mark have 10% reduced Accuracy Rating",
            "Enemies you Mark take 10% increased Damage",
        ],
        **kwargs,
    )
    stimulants_score = _score_anoint_node(
        ["16% increased Attack Speed during any Flask Effect"],
        **kwargs,
    )
    mace_score = _score_anoint_node(
        ["40% increased Damage with Maces", "15% increased Attack Speed with Maces"],
        **kwargs,
    )
    spell_score = _score_anoint_node(
        ["50% increased Spell Damage", "15% increased Cast Speed"],
        **kwargs,
    )
    assert stand_score > 70.0
    assert marked_score >= 60.0
    assert stimulants_score >= 60.0
    assert mace_score == 0.0
    assert spell_score == 0.0


def test_fast_budget_pipeline_prunes_monotonic_and_preserves_pair_synergy(
    shared_pob_service: BuildService,
) -> None:
    def make_ring(name: str, *mods: str, level_req: int = 10) -> str:
        return "\n".join(
            ["Rarity: RARE", name, "Gold Ring", f"LevelReq: {level_req}", "Implicits: 0", *mods]
        )

    shared_pob_service.create_character("Sorceress", "Stormweaver", level=85, slot="speed_budget")
    shared_pob_service.set_gem_links(["Spark 1/0"], slot="speed_budget", label="Spark")
    shared_pob_service.equip_item(
        make_ring("Base Fire", "+30% to Fire Resistance"),
        slot="speed_budget",
        target_slot="Ring 1",
    )
    shared_pob_service.equip_item(
        make_ring("Base Cold", "+30% to Cold Resistance"),
        slot="speed_budget",
        target_slot="Ring 2",
    )

    # >8 combinations to trigger the fast batch + monotonic-pruning pipeline
    offers = [
        BudgetOffer(
            slot="Ring 1",
            listing_id="r1-cold",
            price_exalted=1.0,
            item_text=make_ring(
                "Cold Loop", "+30% to Cold Resistance", "35% increased Lightning Damage"
            ),
        ),
        BudgetOffer(
            slot="Ring 1",
            listing_id="r1-mid",
            price_exalted=2.0,
            item_text=make_ring(
                "Fire Mid", "+30% to Fire Resistance", "15% increased Lightning Damage"
            ),
        ),
        BudgetOffer(
            slot="Ring 1",
            listing_id="r1-too-high",
            price_exalted=1.0,
            required_level=99,
            item_text=make_ring(
                "Future Ring",
                "+30% to Fire Resistance",
                "200% increased Lightning Damage",
                level_req=99,
            ),
        ),
        BudgetOffer(
            slot="Ring 2",
            listing_id="r2-fire",
            price_exalted=1.0,
            item_text=make_ring(
                "Fire Loop", "+30% to Fire Resistance", "40% increased Lightning Damage"
            ),
        ),
        BudgetOffer(
            slot="Ring 2",
            listing_id="r2-mid",
            price_exalted=2.0,
            item_text=make_ring(
                "Cold Mid", "+30% to Cold Resistance", "10% increased Lightning Damage"
            ),
        ),
        BudgetOffer(
            slot="Ring 2",
            listing_id="r2-too-high",
            price_exalted=1.0,
            required_level=99,
            item_text=make_ring(
                "Future Ring 2",
                "+30% to Cold Resistance",
                "200% increased Lightning Damage",
                level_req=99,
            ),
        ),
    ]

    orig_call = shared_pob_service.bridge.call
    rpc_counts: dict[str, int] = {}

    def counting_call(method: str, params: Any = None, **kwargs: Any) -> Any:
        rpc_counts[method] = rpc_counts.get(method, 0) + 1
        return orig_call(method, params, **kwargs)

    shared_pob_service.bridge.call = counting_call  # type: ignore[method-assign]
    try:
        report = plan_budget_upgrades(
            shared_pob_service,
            slot="speed_budget",
            offers=offers,
            budgets=[2.0, 5.0],
            objective="dps",
        )
    finally:
        shared_pob_service.bridge.call = orig_call  # type: ignore[method-assign]

    # Optimal pair (Cold Loop + Fire Loop) must win even though each individually breaks a resist
    for plan in report.plans:
        assert {p.listing_id for p in plan.picks} == {"r1-cold", "r2-fire"}
        assert plan.spent_exalted == 2.0
    assert report.rejection_counts.get("level_requirement", 0) >= 6
    # Fast pipeline must use diff_items_batch and skip redundant measure_budget_combination calls
    assert rpc_counts.get("diff_items_batch", 0) == 1
    assert rpc_counts.get("measure_budget_combination", 0) < 10


def test_fast_anoint_and_rune_single_rpc_verification(
    shared_pob_service: BuildService,
) -> None:
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=85, slot="speed_opt")
    shared_pob_service.set_gem_links(["Spark 20/0"], slot="speed_opt", label="Spark")
    shared_pob_service.equip_item(
        "\n".join(
            [
                "Rarity: RARE",
                "Test Robe",
                "Feathered Raiment",
                "Sockets: S S",
                "Implicits: 0",
                "+60 to maximum Energy Shield",
            ]
        ),
        slot="speed_opt",
        target_slot="Body Armour",
    )

    orig_call = shared_pob_service.bridge.call
    anoint_rpcs: list[str] = []

    def track_anoint(method: str, params: Any = None, **kwargs: Any) -> Any:
        anoint_rpcs.append(method)
        return orig_call(method, params, **kwargs)

    shared_pob_service.bridge.call = track_anoint  # type: ignore[method-assign]
    try:
        t0 = time.perf_counter()
        anoints = rank_passive_upgrades(
            shared_pob_service, slot="speed_opt", mode="anoint", top_n=5
        )
        dt_anoint = time.perf_counter() - t0
    finally:
        shared_pob_service.bridge.call = orig_call  # type: ignore[method-assign]

    assert anoints
    assert all(a.single_node_delta > 0 for a in anoints)
    assert all(a.anoint_emotions for a in anoints)
    assert "call_batch" in anoint_rpcs
    assert "rank_passive_notables" not in anoint_rpcs
    assert dt_anoint < 4.0

    rune_rpcs: list[str] = []

    def track_runes(method: str, params: Any = None, **kwargs: Any) -> Any:
        rune_rpcs.append(method)
        return orig_call(method, params, **kwargs)

    shared_pob_service.bridge.call = track_runes  # type: ignore[method-assign]
    try:
        rep = optimize_rune_sockets(shared_pob_service, slot="speed_opt", offline_prices=True)
    finally:
        shared_pob_service.bridge.call = orig_call  # type: ignore[method-assign]

    assert rep.recommendations
    assert "measure_budget_combination" in rune_rpcs
    assert "clone_slot" not in rune_rpcs
    assert "equip_item" not in rune_rpcs
    assert rune_rpcs.count("get_build_summary") == 1
