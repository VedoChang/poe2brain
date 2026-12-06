# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Contract tests for modularized knowledge submodules, re-exports, and cold imports."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from poe2brain import knowledge
from poe2brain.knowledge import (
    inspectors,
    mechanics,
    meta,
    meta_catalog,
    regex,
    service,
    tablet,
)
from poe2brain.knowledge.regex import presets as regex_presets

REPO_ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE_DIR = REPO_ROOT / "src" / "poe2brain" / "knowledge"


@pytest.mark.parametrize(
    "module_name",
    [
        "poe2brain.knowledge",
        "poe2brain.knowledge.mechanics",
        "poe2brain.knowledge.inspectors",
        "poe2brain.knowledge.service",
        "poe2brain.knowledge.meta_catalog",
        "poe2brain.knowledge.meta",
        "poe2brain.knowledge.regex",
        "poe2brain.knowledge.regex.presets",
        "poe2brain.knowledge.regex.syntax",
        "poe2brain.knowledge.regex.catalog",
        "poe2brain.knowledge.regex.waystone_hazards",
        "poe2brain.knowledge.regex.builder",
        "poe2brain.knowledge.tablet",
        "poe2brain.knowledge.tablet.models",
        "poe2brain.knowledge.tablet.data",
        "poe2brain.knowledge.tablet.blueprints",
        "poe2brain.knowledge.tablet.catalog",
        "poe2brain.knowledge.tablet.inspect",
        "poe2brain.knowledge.tablet.regex",
        "poe2brain.knowledge.tablet.planner",
        "poe2brain.i18n",
        "poe2brain.pob.bridge",
    ],
)
def test_cold_imports_no_circular_dependencies(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Cold import failed for {module_name}:\n{proc.stderr}"


@pytest.mark.parametrize("filename", ["meta_catalog.py", "regex/presets.py"])
def test_leaf_data_modules_have_no_internal_imports(filename: str) -> None:
    src = (KNOWLEDGE_DIR / filename).read_text(encoding="utf-8")
    tree = ast.parse(src)
    internal_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("poe2brain"):
                    internal_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").startswith("poe2brain") or node.level > 0:
                internal_imports.append(node.module or f"relative({node.level})")
    assert internal_imports == [], f"{filename} must be a leaf module, found: {internal_imports}"


@pytest.mark.parametrize(
    "filename",
    [
        "inspectors.py",
        "mechanics.py",
        "meta_catalog.py",
        "regex/__init__.py",
        "regex/presets.py",
        "regex/syntax.py",
        "regex/catalog.py",
        "regex/waystone_hazards.py",
        "regex/builder.py",
        "tablet/__init__.py",
        "tablet/models.py",
        "tablet/data.py",
        "tablet/blueprints.py",
        "tablet/catalog.py",
        "tablet/inspect.py",
        "tablet/regex.py",
        "tablet/planner.py",
    ],
)
def test_new_submodules_carry_spdx_header(filename: str) -> None:
    lines = (KNOWLEDGE_DIR / filename).read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# SPDX-License-Identifier: GPL-3.0-only"
    expected_copyright = (
        "# Copyright (C) 2026 lifan-builds. poe2brain; "
        "Section 7 attribution terms in ATTRIBUTION.md."
    )
    assert lines[1] == expected_copyright


def test_regex_presets_reexport_parity() -> None:
    expected_symbols = (
        "WAYSTONE_REVIVES_BY_MOD_COUNT",
        "WAYSTONE_REVIVE_LABELS",
        "HazardSeverity",
        "REGEX_PRESETS",
        "TABLET_REGEX_PRESETS",
        "RELIC_REGEX_PRESETS",
        "VENDOR_REGEX_PRESETS",
        "KNOWN_WAYSTONE_HAZARDS",
        "DEFAULT_MAPPER_HAZARDS",
        "waystone_revives_for_mod_count",
    )
    for name in expected_symbols:
        assert getattr(regex, name) is getattr(regex_presets, name), name

    assert len(regex_presets.TABLET_REGEX_PRESETS) == 7
    assert set(regex_presets.TABLET_REGEX_PRESETS) == set(tablet.TABLET_REGEX_PRESET_SPECS)
    assert len(regex_presets.RELIC_REGEX_PRESETS) >= 4
    assert len(regex_presets.VENDOR_REGEX_PRESETS) >= 5
    assert len(regex_presets.REGEX_PRESETS) >= 30
    assert len(regex_presets.KNOWN_WAYSTONE_HAZARDS) == 20
    assert [regex_presets.waystone_revives_for_mod_count(i) for i in range(7)] == [
        5,
        5,
        4,
        3,
        2,
        1,
        0,
    ]
    assert len(regex.build_revive_schedule()) == 7


def test_meta_catalog_reexport_parity() -> None:
    expected_symbols = (
        "POE1_OR_UNRELEASED_TRAP_CLASSES",
        "ASCENDANCY_SHORTHAND_ALIASES",
        "_ASCENDANCY_PROFILES",
        "_DEMAND_ARCHETYPE_HINTS",
        "_SKIP_CONST_STATS",
        "_GRANTS_SKILL_RE",
        "_NON_ALNUM_RE",
        "_norm_key",
        "_extract_granted_skills",
        "_infer_demand_archetypes",
    )
    for name in expected_symbols:
        assert getattr(meta, name) is getattr(meta_catalog, name), name

    assert meta.MetaService._SKIP_CONST_STATS is meta_catalog._SKIP_CONST_STATS
    assert len(meta_catalog._ASCENDANCY_PROFILES) == 23
    assert "scion" in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    assert "shadow" in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    assert meta_catalog.ASCENDANCY_SHORTHAND_ALIASES["gemling"] == "Gemling Legionnaire"
    assert meta_catalog._norm_key("Blood Mage") == "bloodmage"
    assert meta_catalog._extract_granted_skills(["Grants Skill: Blink", "+10 Spirit"]) == ["Blink"]
    assert "Gemling Legionnaire" in meta_catalog._infer_demand_archetypes(
        "rakiata-s-flow", "Rakiata's Flow"
    )


def test_service_mechanics_and_inspectors_reexport_parity() -> None:
    mechanics_symbols = (
        "POSSESSIVE_RE",
        "TOKEN_RE",
        "PLUS_LEVEL_RE",
        "STALE_BASE_PREFIX_RE",
        "ROMAN_SUFFIX_RE",
        "POB_UNIQUE_META_PREFIXES",
        "FTS_STOPWORDS",
        "SPELLING_SYNONYMS",
        "TOPIC_ABBREVIATIONS",
        "MECHANIC_HINT_TERMS",
        "CATEGORY_DOC_TYPE_ALIASES",
        "POE1_BASE_TRAP_MAP",
        "BASE_NOUN_SLUG_HINTS",
        "GEM_GENERIC_TAGS",
        "KeywordEntry",
        "MechanicExplanation",
        "extract_query_tokens",
        "sanitize_fts5_query",
        "_clean_unique_lines",
        "_truncate_text",
    )
    for name in mechanics_symbols:
        assert getattr(service, name) is getattr(mechanics, name), name

    inspector_symbols = (
        "GemInspection",
        "TopAffixSummary",
        "BaseItemInspection",
        "UniqueInspection",
        "AugmentSummary",
        "RuneforgeRecipeSummary",
    )
    for name in inspector_symbols:
        assert getattr(service, name) is getattr(inspectors, name), name

    for pkg_sym in (
        "KnowledgeService",
        "MetaService",
        "KeywordEntry",
        "MechanicExplanation",
        "GemInspection",
        "TopAffixSummary",
        "BaseItemInspection",
        "UniqueInspection",
        "AugmentSummary",
        "RuneforgeRecipeSummary",
        "extract_query_tokens",
        "sanitize_fts5_query",
        "POE2_STASH_REGEX_MAX_CHARS",
        "WAYSTONE_REVIVES_BY_MOD_COUNT",
        "build_poe2_regex",
        "build_revive_schedule",
        "compile_int_range_regex",
        "compile_minimal_stash_regex",
        "evaluate_poe2_search_regex",
        "waystone_revives_for_mod_count",
    ):
        assert hasattr(knowledge, pkg_sym), pkg_sym


def test_knowledge_service_delegates_match_submodules_directly() -> None:
    ks = service.KnowledgeService()
    assert ks.explain_mechanic("chaos inoculation") == mechanics.explain_mechanic(
        ks.db, "chaos inoculation"
    )
    assert ks.inspect_gem("Spark") == inspectors.inspect_gem(ks.db, "Spark")
    assert ks.inspect_base_item("Vaal Regalia") == inspectors.inspect_base_item(
        ks.db, "Vaal Regalia"
    )
    assert ks.inspect_unique("Headhunter") == inspectors.inspect_unique(ks.db, "Headhunter")
    assert ks.inspect_augment("Iron Rune", limit=3) == inspectors.inspect_augment(
        ks.db, "Iron Rune", limit=3
    )
    assert ks.search_runeforge("remnant", limit=3) == inspectors.search_runeforge(
        ks.db, "remnant", limit=3
    )
