# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib

import pytest

from poe2brain import mcp_server
from poe2brain.mcp import common
from poe2brain.setup_tools import CORE_MCP_TOOL_NAMES

EXPECTED_MCP_TOOL_NAMES: list[str] = [
    # Pillar 1: Knowledge, Meta, Waystone Regex, Tablets, Relics, Status/Init (13)
    "poe2_init",
    "poe2_status",
    "poe2_search_knowledge",
    "poe2_explain_mechanic",
    "poe2_inspect_gem",
    "poe2_inspect_base",
    "poe2_inspect_unique",
    "poe2_inspect_augment",
    "poe2_inspect_ascendancy",
    "poe2_meta_ladder",
    "poe2_waystone_regex",
    "poe2_tablet_plan",
    "poe2_relic_plan",
    # Pillar 2: Headless PoB2 (19)
    "poe2_pob_load",
    "poe2_pob_stats",
    "poe2_pob_audit",
    "poe2_pob_eval_item",
    "poe2_pob_stat_weights",
    "poe2_pob_suggest_nodes",
    "poe2_pob_optimize_runes",
    "poe2_pob_compare",
    "poe2_pob_hc_audit",
    "poe2_pob_calc_breakdown",
    "poe2_pob_supports",
    "poe2_pob_radius_jewels",
    "poe2_pob_what_if",
    "poe2_pob_import_local",
    "poe2_pob_import_character",
    "poe2_pob_export",
    "poe2_pob_fix_gaps",
    "poe2_pob_spirit",
    "poe2_pob_tree",
    # Pillar 3: Economy, Farming, Arbitrage, Trade & Triage (10)
    "poe2_currency_price",
    "poe2_market_scan",
    "poe2_boss_ev",
    "poe2_farming_strategy",
    "poe2_scan_arbitrage",
    "poe2_parse_item",
    "poe2_price_check",
    "poe2_find_upgrades",
    "poe2_plan_upgrades",
    "poe2_triage_dump",
    # Pillar 4: Crafting (5)
    "poe2_craft_odds",
    "poe2_craft_plan",
    "poe2_scan_craft_profit",
    "poe2_craft_next",
    "poe2_craft_sweetspot",
    # Pillar 5: poe.ninja (3)
    "poe2_ninja_snapshots",
    "poe2_ninja_search",
    "poe2_ninja_character",
    # Pillar 6: Loot Filter Studio (5)
    "poe2_filter_presets",
    "poe2_filter_generate",
    "poe2_filter_restyle",
    "poe2_filter_validate",
    "poe2_filter_heal",
]

EXPECTED_SUBMODULES: tuple[str, ...] = (
    "poe2brain.mcp",
    "poe2brain.mcp.common",
    "poe2brain.mcp.knowledge_tools",
    "poe2brain.mcp.pob_tools",
    "poe2brain.mcp.trade_tools",
    "poe2brain.mcp.crafting_tools",
    "poe2brain.mcp.ninja_tools",
    "poe2brain.mcp.filter_tools",
)


def test_mcp_tool_registry_exact_count_and_names() -> None:
    registered_names = [fn.__name__ for fn in mcp_server._MCP_TOOL_REGISTRY]
    assert len(registered_names) == 55
    assert registered_names == EXPECTED_MCP_TOOL_NAMES
    assert mcp_server._MCP_TOOL_REGISTRY is common._MCP_TOOL_REGISTRY

    full_tools = [t.name for t in mcp_server.get_mcp_server("full")._tool_manager.list_tools()]
    assert full_tools == EXPECTED_MCP_TOOL_NAMES
    assert mcp_server.mcp is mcp_server.get_mcp_server("full")


def test_core_mcp_tool_names_subset_and_profile() -> None:
    registered_set = {fn.__name__ for fn in mcp_server._MCP_TOOL_REGISTRY}
    assert CORE_MCP_TOOL_NAMES <= registered_set

    core_tools = {t.name for t in mcp_server.get_mcp_server("core")._tool_manager.list_tools()}
    assert core_tools == CORE_MCP_TOOL_NAMES


def test_mcp_submodules_import_and_entrypoint_callable() -> None:
    for mod_name in EXPECTED_SUBMODULES:
        mod = importlib.import_module(mod_name)
        assert mod is not None

    assert callable(mcp_server.main)
    assert mcp_server.main is common.main
    for tool_name in EXPECTED_MCP_TOOL_NAMES:
        assert callable(getattr(mcp_server, tool_name))


def test_facade_monkeypatching_propagates_to_common(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_meta = common._META_SVC
    sentinel = object()
    monkeypatch.setattr(mcp_server, "_META_SVC", sentinel)
    assert common._META_SVC is sentinel
    assert mcp_server._META_SVC is sentinel

    orig_getter = common.get_ninja_service
    fake_getter = lambda: sentinel  # noqa: E731
    monkeypatch.setattr("poe2brain.mcp_server.get_ninja_service", fake_getter)
    assert common.get_ninja_service is fake_getter
    assert mcp_server.get_ninja_service is fake_getter

    monkeypatch.undo()
    assert common._META_SVC is orig_meta
    assert common.get_ninja_service is orig_getter
