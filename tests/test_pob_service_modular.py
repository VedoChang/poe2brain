# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import inspect

import poe2brain.pob.audit as pob_audit
import poe2brain.pob.hc_audit as pob_hc_audit
import poe2brain.pob.optimizer as pob_optimizer
import poe2brain.pob.service as pob_service
import poe2brain.pob.stats as pob_stats
import poe2brain.pob.upgrades as pob_upgrades
import poe2brain.pob.what_if as pob_what_if
from poe2brain.pob import (
    BuildService,
    LiveSlotUpgradeReport,
    LiveUpgradeCandidate,
    PassiveNodeUpgrade,
    get_default_build_service,
)

EXPECTED_BUILD_SERVICE_PUBLIC_METHODS = {
    "close",
    "list_slots",
    "switch_slot",
    "clone_slot",
    "reset_slot",
    "delete_slot",
    "undo",
    "redo",
    "load_build",
    "import_ggg_character_json",
    "export_build",
    "get_stats",
    "inspect_build",
    "list_classes",
    "create_character",
    "equip_item",
    "unequip_item",
    "set_gem_links",
    "list_valid_supports",
    "estimate_gold_respec_cost",
    "compare_slots",
    "set_config",
    "alloc_passive_nodes",
    "dealloc_passive_nodes",
    "search_passive_nodes",
    "audit_build",
    "audit_hc_rip_risks",
    "diff_item",
    "diff_items_batch",
    "rank_passive_upgrades",
    "search_passive_tree",
    "diff_passive_nodes",
    "slot_resistance_floors",
    "compute_slot_trade_weights",
    "find_live_slot_upgrades",
    "explain_calc",
    "rank_support_gems",
    "rank_radius_jewels",
    "what_if",
    "find_megalomaniac_upgrades",
    "optimize_rune_sockets",
    "fix_gaps",
    "optimize_spirit",
    "rank_passive_wheels",
    "prune_passive_nodes",
    "analyze_weapon_set_tree",
    "ablate_build",
}


def test_build_service_exposes_all_public_methods() -> None:
    actual_public = {
        name
        for name, member in inspect.getmembers(BuildService, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    assert EXPECTED_BUILD_SERVICE_PUBLIC_METHODS.issubset(actual_public)
    assert actual_public == EXPECTED_BUILD_SERVICE_PUBLIC_METHODS


def test_build_service_delegation_signatures_match_submodules() -> None:
    pairs = [
        (BuildService.audit_build, pob_audit.audit_build),
        (BuildService.audit_hc_rip_risks, pob_hc_audit.audit_hc_rip_risks),
        (BuildService.estimate_gold_respec_cost, pob_upgrades.estimate_gold_respec_cost),
        (BuildService.compare_slots, pob_upgrades.compare_slots),
        (BuildService.diff_item, pob_upgrades.diff_item),
        (BuildService.diff_items_batch, pob_upgrades.diff_items_batch),
        (BuildService.slot_resistance_floors, pob_upgrades.slot_resistance_floors),
        (BuildService.compute_slot_trade_weights, pob_upgrades.compute_slot_trade_weights),
        (BuildService.find_live_slot_upgrades, pob_upgrades.find_live_slot_upgrades),
        (BuildService.rank_passive_upgrades, pob_optimizer.rank_passive_upgrades),
        (BuildService.search_passive_tree, pob_optimizer.search_passive_tree),
        (BuildService.diff_passive_nodes, pob_optimizer.diff_passive_nodes),
        (BuildService.explain_calc, pob_optimizer.explain_calc),
        (BuildService.rank_support_gems, pob_optimizer.rank_support_gems),
        (BuildService.rank_radius_jewels, pob_optimizer.rank_radius_jewels),
        (BuildService.find_megalomaniac_upgrades, pob_optimizer.find_megalomaniac_upgrades),
        (BuildService.what_if, pob_what_if.what_if),
    ]
    for method, fn in pairs:
        method_params = list(inspect.signature(method).parameters.values())[1:]
        fn_params = list(inspect.signature(fn).parameters.values())[1:]
        assert [(p.name, p.kind, p.default) for p in method_params] == [
            (p.name, p.kind, p.default) for p in fn_params
        ], f"Signature drift on {method.__name__}"

    opt_method_params = list(
        inspect.signature(BuildService.optimize_rune_sockets).parameters.values()
    )[1:]
    opt_fn_params = [
        p
        for p in list(
            inspect.signature(pob_optimizer.optimize_rune_sockets).parameters.values()
        )[1:]
        if p.name != "rewrite_item_runes"
    ]
    assert [(p.name, p.kind, p.default) for p in opt_method_params] == [
        (p.name, p.kind, p.default) for p in opt_fn_params
    ]


def test_service_reexports_all_submodule_symbols() -> None:
    assert pob_service.BuildService is BuildService
    assert pob_service.get_default_build_service is get_default_build_service
    assert callable(pob_service._close_default_build_service)

    assert pob_service._to_build_stats is pob_stats._to_build_stats
    assert pob_service._active_skill_names is pob_stats._active_skill_names
    assert pob_service._parse_int_stat is pob_stats._parse_int_stat
    assert pob_service._spirit_reading is pob_stats._spirit_reading
    assert pob_service._elemental_resistances is pob_stats._elemental_resistances

    assert pob_service._CONDITIONAL_PADDING_SUPPORTS is pob_audit._CONDITIONAL_PADDING_SUPPORTS
    assert (
        pob_service._detect_conditional_support_padding
        is pob_audit._detect_conditional_support_padding
    )

    assert pob_service._evaluate_hc_rip_risks is pob_hc_audit._evaluate_hc_rip_risks

    assert pob_service.GOLD_RESPEC_PRICES_0_5_5 is pob_upgrades.GOLD_RESPEC_PRICES_0_5_5
    assert (
        pob_service.ASCENDANCY_RESPEC_MULTIPLIER_0_5_5
        is pob_upgrades.ASCENDANCY_RESPEC_MULTIPLIER_0_5_5
    )
    assert (
        pob_service.ATLAS_PASSIVE_RESPEC_GOLD_0_5_5
        is pob_upgrades.ATLAS_PASSIVE_RESPEC_GOLD_0_5_5
    )
    assert pob_service.estimate_poe2_gold_respec is pob_upgrades.estimate_poe2_gold_respec
    assert pob_service.LiveUpgradeCandidate is LiveUpgradeCandidate
    assert pob_service.LiveSlotUpgradeReport is LiveSlotUpgradeReport
    assert pob_service._to_item_upgrade_diff is pob_upgrades._to_item_upgrade_diff
    assert pob_service._classify_topoff_slot_profile is pob_upgrades._classify_topoff_slot_profile
    assert (
        pob_service._synthesize_topoff_pob_item_text
        is pob_upgrades._synthesize_topoff_pob_item_text
    )

    assert pob_service.AnointSsfTier is pob_optimizer.AnointSsfTier
    assert (
        pob_service.LIQUID_EMOTION_BY_RECIPE_TOKEN is pob_optimizer.LIQUID_EMOTION_BY_RECIPE_TOKEN
    )
    assert pob_service._resolve_anoint_emotions is pob_optimizer._resolve_anoint_emotions
    assert pob_service.PassiveNodeUpgrade is PassiveNodeUpgrade
    assert pob_service.PassiveTreeSearchReport is pob_optimizer.PassiveTreeSearchReport
    assert pob_service._rewrite_item_runes is pob_optimizer._rewrite_item_runes

    assert pob_service._edit_pob_item_text is pob_what_if._edit_pob_item_text


def test_submodule_pure_helpers_smoke() -> None:
    est = pob_upgrades.estimate_poe2_gold_respec(90, refunded_passives=2, refunded_ascendancy=1)
    assert est.character_level == 90
    assert est.total_gold_cost == 7 * est.gold_per_passive_point

    emotions, tier = pob_optimizer._resolve_anoint_emotions(["Ire", "Fear", "Melancholy"])
    assert emotions == [
        "Diluted Liquid Ire",
        "Concentrated Liquid Fear",
        "Potent Liquid Melancholy",
    ]
    assert tier == "endgame_simulacrum"

    rewritten = pob_optimizer._rewrite_item_runes(
        "Rarity: RARE\nTest\nSockets: S S\nRune: Old Rune\nImplicits: 0\n+50 to maximum Life",
        ["Locked Rune"],
        ["Greater Iron Rune"],
    )
    assert "Rune: Locked Rune" in rewritten
    assert "Rune: Greater Iron Rune" in rewritten
    assert "Rune: Old Rune" not in rewritten

    edited = pob_what_if._edit_pob_item_text(
        "Rarity: RARE\nTest\nImplicits: 0\n+20 to Strength\n+30 to maximum Life",
        add_mod_lines=["+40% to Fire Resistance"],
        remove_mod_substrings=["strength"],
        set_quality=20,
    )
    assert "Quality: 20" in edited
    assert "+40% to Fire Resistance" in edited
    assert "Strength" not in edited

    stats = pob_stats._to_build_stats(
        {
            "Life": 1200,
            "EnergyShield": 3000,
            "FireResist": 75,
            "ColdResist": 75,
            "LightningResist": 75,
            "ChaosResist": 0,
            "ChaosMaximumHitTaken": 3000,
        },
        character={"level": 85},
    )
    risks, pinnacle_ready, charms = pob_hc_audit._evaluate_hc_rip_risks(stats)
    assert not pinnacle_ready
    assert charms == []
    assert any(r.risk_id == "bleed_poison_es_bypass" for r in risks)
    assert any(r.risk_id == "chaos_2x_es_vulnerability" for r in risks)


def test_spirit_and_fix_gaps_subpackages_modular_contracts() -> None:
    import subprocess
    import sys
    from pathlib import Path

    import poe2brain.pob.fix_gaps as fix_gaps_pkg
    import poe2brain.pob.spirit as spirit_pkg
    from poe2brain.pob.fix_gaps import models as fg_models
    from poe2brain.pob.fix_gaps import parsers as fg_parsers
    from poe2brain.pob.fix_gaps import stages as fg_stages
    from poe2brain.pob.spirit import knapsack as sp_knapsack
    from poe2brain.pob.spirit import models as sp_models
    from poe2brain.pob.spirit import optimizer as sp_optimizer
    from poe2brain.pob.spirit import scoring as sp_scoring

    pob_dir = Path(__file__).resolve().parents[1] / "src" / "poe2brain" / "pob"
    assert not (pob_dir / "spirit.py").exists()
    assert not (pob_dir / "fix_gaps.py").exists()

    for rel_file in (
        "spirit/__init__.py",
        "spirit/models.py",
        "spirit/scoring.py",
        "spirit/knapsack.py",
        "spirit/optimizer.py",
        "fix_gaps/__init__.py",
        "fix_gaps/models.py",
        "fix_gaps/parsers.py",
        "fix_gaps/stages.py",
    ):
        lines = (pob_dir / rel_file).read_text(encoding="utf-8").splitlines()
        assert lines[0] == "# SPDX-License-Identifier: GPL-3.0-only", rel_file

    assert spirit_pkg.SpiritOptimizationReport is sp_models.SpiritOptimizationReport
    assert spirit_pkg._score_spirit_skill is sp_scoring._score_spirit_skill
    assert spirit_pkg.solve_spirit_knapsack is sp_knapsack.solve_spirit_knapsack
    assert spirit_pkg.optimize_spirit_reservations is sp_optimizer.optimize_spirit_reservations

    assert fix_gaps_pkg.GapFixReport is fg_models.GapFixReport
    assert fix_gaps_pkg._parse_stat_gains is fg_parsers._parse_stat_gains
    assert fix_gaps_pkg.fix_build_gaps is fg_stages.fix_build_gaps

    # Fresh-subprocess cross-order import checks across modularized packages
    orders = [
        [
            "poe2brain.knowledge.tablet.planner",
            "poe2brain.knowledge.tablet.regex",
            "poe2brain.knowledge.tablet.inspect",
            "poe2brain.knowledge.tablet.catalog",
            "poe2brain.pob.spirit.optimizer",
            "poe2brain.pob.fix_gaps.stages",
            "poe2brain.pob.service",
        ],
        [
            "poe2brain.pob.service",
            "poe2brain.pob.fix_gaps.parsers",
            "poe2brain.pob.spirit.knapsack",
            "poe2brain.knowledge.tablet",
            "poe2brain.mcp_server",
            "poe2brain.cli",
        ],
    ]
    for mod_seq in orders:
        stmt = "; ".join(f"import {m}" for m in mod_seq)
        proc = subprocess.run([sys.executable, "-c", stmt], capture_output=True, text=True)
        assert proc.returncode == 0, f"Cross-order import failed ({mod_seq}):\n{proc.stderr}"
