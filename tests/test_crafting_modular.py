# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from poe2brain import crafting
from poe2brain.crafting import pool, pool_catalog, profit, profit_pricing, profit_specs

_CRAFTING_DIR = Path(pool.__file__).resolve().parent


def _imported_module_names(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return imported


@pytest.mark.parametrize(
    "module_name",
    [
        "poe2brain.crafting.pool_catalog",
        "poe2brain.crafting.pool",
        "poe2brain.crafting.profit_specs",
        "poe2brain.crafting.profit_pricing",
        "poe2brain.crafting.profit",
        "poe2brain.crafting",
    ],
)
def test_cold_imports_succeed_in_fresh_interpreter(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Cold import failed for {module_name}: {proc.stderr}"


def test_leaf_modules_have_no_back_imports() -> None:
    pool_catalog_imports = _imported_module_names(_CRAFTING_DIR / "pool_catalog.py")
    assert "poe2brain.crafting.pool" not in pool_catalog_imports
    assert "poe2brain.crafting.profit" not in pool_catalog_imports
    assert "poe2brain.crafting.profit_specs" not in pool_catalog_imports
    assert "poe2brain.crafting.profit_pricing" not in pool_catalog_imports
    assert "poe2brain.crafting.planner" not in pool_catalog_imports

    profit_specs_imports = _imported_module_names(_CRAFTING_DIR / "profit_specs.py")
    assert "poe2brain.crafting.profit" not in profit_specs_imports
    assert "poe2brain.crafting.profit_pricing" not in profit_specs_imports
    assert "poe2brain.crafting.pool" not in profit_specs_imports
    assert "poe2brain.crafting.pool_catalog" not in profit_specs_imports
    assert "poe2brain.crafting.planner" not in profit_specs_imports

    profit_pricing_imports = _imported_module_names(_CRAFTING_DIR / "profit_pricing.py")
    assert "poe2brain.crafting.profit" not in profit_pricing_imports


def test_pool_reexport_parity() -> None:
    expected_catalog_symbols = (
        "MARK_OF_ABYSS_MOD_ID",
        "POB_CLASS_TO_SLUG_PREFIX",
        "RemovedLeverError",
        "BaseItemEntry",
        "ModEntry",
        "LeverEntry",
        "CraftingMod",
        "CraftingState",
        "TargetSpec",
        "PoolEvalResult",
        "PoolCatalog",
        "_RANGE_OR_NUM_TOKEN_RE",
        "_norm_key",
        "_extract_primary_roll_bounds",
        "_extract_all_roll_bounds",
        "_strip_numbers_to_pattern",
    )
    for name in expected_catalog_symbols:
        assert getattr(pool, name) is getattr(pool_catalog, name), f"pool.{name} mismatch"

    assert hasattr(pool, "ActionTransitionKernel")
    assert hasattr(pool, "OperatorKind")
    assert hasattr(pool, "ModPoolEngine")
    assert hasattr(pool, "exact_three_choice_unveil_prob")
    assert hasattr(pool, "exact_two_draw_hypergeometric_prob")
    assert hasattr(pool, "AffixSide")


def test_profit_reexport_parity() -> None:
    expected_spec_symbols = (
        "BudgetTier",
        "CraftStageKind",
        "MarketQuerySpec",
        "CraftStageSpec",
        "CraftRecipeSpec",
        "MarketQuoteSummary",
        "RecipeExecutionStep",
        "CraftProfitEvaluation",
        "CraftProfitScanReport",
        "default_curated_recipes",
    )
    for name in expected_spec_symbols:
        assert getattr(profit, name) is getattr(profit_specs, name), f"profit.{name} mismatch"

    expected_pricing_symbols = (
        "MIN_TRUSTED_EXCHANGE_VOLUME_DIV",
        "_TIER_ORDER_CHAINS",
        "classify_budget_tier",
        "build_sanitized_crafting_prices",
        "build_trade_query_from_market_spec",
    )
    for name in expected_pricing_symbols:
        assert getattr(profit, name) is getattr(profit_pricing, name), f"profit.{name} mismatch"

    assert hasattr(profit, "CraftProfitScanner")


def test_crafting_package_all_parity() -> None:
    for sym in crafting.__all__:
        assert hasattr(crafting, sym), f"Missing crafting.{sym}"
    assert crafting.ModPoolEngine is pool.ModPoolEngine
    assert crafting.CraftProfitScanner is profit.CraftProfitScanner
    assert crafting.default_curated_recipes is profit_specs.default_curated_recipes
    assert (
        crafting.build_sanitized_crafting_prices is profit_pricing.build_sanitized_crafting_prices
    )


def test_pool_engine_catalog_delegation_and_cache_aliasing() -> None:
    with pool.ModPoolEngine() as eng:
        assert eng._conn is eng._catalog._conn
        assert eng._levers_by_key is eng._catalog._levers_by_key
        assert eng._all_levers is eng._catalog._all_levers
        assert eng._mods_by_slug is eng._catalog._mods_by_slug
        assert eng._bases_cache is eng._catalog._bases_cache

        base = eng.resolve_base("Galvanic Wand")
        assert base.poe2db_slug == "Wands"
        lv = eng.resolve_lever("Celestial Alloy")
        forced = eng._lookup_forced_mod_entry(base, lv)
        assert forced is not None
        assert forced.is_alloy is True


def test_new_submodules_carry_spdx_header() -> None:
    expected_l1 = "# SPDX-License-Identifier: GPL-3.0-only"
    expected_l2 = (
        "# Copyright (C) 2026 lifan-builds. poe2brain; "
        "Section 7 attribution terms in ATTRIBUTION.md."
    )
    for fname in ("pool_catalog.py", "profit_specs.py", "profit_pricing.py"):
        lines = (_CRAFTING_DIR / fname).read_text(encoding="utf-8").splitlines()
        assert lines[0] == expected_l1, f"{fname} missing SPDX line 1"
        assert lines[1] == expected_l2, f"{fname} missing copyright line 2"
