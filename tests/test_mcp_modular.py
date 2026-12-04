# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib
import inspect
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server
from poe2brain.cli import app
from poe2brain.config import GameRealm, get_preferred_language, set_game_realm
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
    # Pillar 2: Headless PoB2 (20)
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
    "poe2_pob_ablate",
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
    # Pillar 4: Crafting (6)
    "poe2_craft_odds",
    "poe2_craft_plan",
    "poe2_scan_craft_profit",
    "poe2_craft_next",
    "poe2_craft_sweetspot",
    "poe2_craft_omens",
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
    assert len(registered_names) == 57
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


def test_mcp_lang_defaults_none_and_cn_auto_zh_cn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lang_tools = (
        "poe2_pob_load",
        "poe2_pob_stats",
        "poe2_pob_audit",
        "poe2_pob_suggest_nodes",
        "poe2_pob_compare",
        "poe2_pob_hc_audit",
        "poe2_pob_calc_breakdown",
        "poe2_pob_supports",
        "poe2_pob_import_local",
        "poe2_pob_import_character",
        "poe2_pob_fix_gaps",
        "poe2_pob_spirit",
        "poe2_pob_tree",
        "poe2_pob_ablate",
        "poe2_ninja_character",
    )
    for name in lang_tools:
        sig = inspect.signature(getattr(mcp_server, name))
        assert sig.parameters["lang"].default is None, f"{name} must default lang=None"

    audit_sig = inspect.signature(mcp_server.poe2_pob_audit)
    assert "skill_group" in audit_sig.parameters
    assert audit_sig.parameters["skill_group"].default is None

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    assert get_preferred_language() == "en"

    # CN realm auto-defaults preferred language to zh-CN when no explicit env/file exists
    init_cn = mcp_server.poe2_init(GameRealm.CN)
    assert init_cn == {"game_realm": "cn", "language": "zh-CN"}
    assert get_preferred_language() == "zh-CN"

    # Explicit lang on poe2_init overrides default
    init_tw = mcp_server.poe2_init(GameRealm.CN, lang="zh-TW")
    assert init_tw == {"game_realm": "cn", "language": "zh-TW"}
    assert get_preferred_language() == "zh-TW"

    # POE2BRAIN_LANG env takes highest precedence
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    assert get_preferred_language() == "en"

    # Switching back to CN + zh-CN flows through _safe_tool_call with lang=None
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    mcp_server.poe2_init(GameRealm.CN, lang="zh-CN")
    localized = common._safe_tool_call(
        lambda: {"ascendancy_name": "Deadeye", "main_skill": "Spark"}
    )
    assert localized["names_zh"]["ascendancy"]["Deadeye"] == "锐眼"
    assert localized["names_zh"]["skill"]["Spark"] == "电球"


def test_runtime_notices_mcp_and_cli_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)

    runner = CliRunner()

    # 1. Unset game_realm injects game_realm_unset on normal MCP & CLI JSON, skips status/init
    mech_mcp = mcp_server.poe2_explain_mechanic("block")
    assert "_runtime_notices" in mech_mcp
    assert any(n["code"] == "game_realm_unset" for n in mech_mcp["_runtime_notices"])

    mech_cli = runner.invoke(app, ["wiki", "mechanic", "block", "--json"])
    assert mech_cli.exit_code == 0, mech_cli.output
    mech_cli_json = json.loads(mech_cli.stdout)
    assert any(n["code"] == "game_realm_unset" for n in mech_cli_json["_runtime_notices"])

    assert "_runtime_notices" not in mcp_server.poe2_status()
    ver_cli = runner.invoke(app, ["version", "--json"])
    assert ver_cli.exit_code == 0
    assert "_runtime_notices" not in json.loads(ver_cli.stdout)

    # 2. Setting game_realm with clean cache makes _runtime_notices completely silent
    init_res = mcp_server.poe2_init(GameRealm.INTERNATIONAL)
    assert "_runtime_notices" not in init_res
    clean_mcp = mcp_server.poe2_explain_mechanic("block")
    assert "_runtime_notices" not in clean_mcp
    clean_cli = runner.invoke(app, ["wiki", "mechanic", "block", "--json"])
    assert clean_cli.exit_code == 0
    assert "_runtime_notices" not in json.loads(clean_cli.stdout)

    # 3. Cached patch_outdated injects patch_outdated with upgrade_command + mcp_reload_hint
    set_game_realm(GameRealm.INTERNATIONAL)
    (cache_dir / "update_check.json").write_text(
        json.dumps(
            {
                "checked_ts": 9_999_999_999.0,
                "checked_at": "2026-12-01T00:00:00Z",
                "latest_version": "1.0.0",
                "latest_poe2_patch": "1.0.0",
                "live_poe2_patch": "1.0.0",
            }
        ),
        encoding="utf-8",
    )
    stale_mcp = mcp_server.poe2_explain_mechanic("block")
    notices = stale_mcp.get("_runtime_notices") or []
    patch_notice = next(n for n in notices if n["code"] == "patch_outdated")
    assert patch_notice["live_patch"] == "1.0.0"
    assert patch_notice["upgrade_command"]
    assert patch_notice["mcp_reload_hint"]

    stale_cli = runner.invoke(app, ["wiki", "mechanic", "block", "--json"])
    assert stale_cli.exit_code == 0
    cli_notices = json.loads(stale_cli.stdout).get("_runtime_notices") or []
    assert any(n["code"] == "patch_outdated" for n in cli_notices)
    assert "_runtime_notices" not in mcp_server.poe2_status()
