# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Public contract tests for modularized `poe2brain.filters` and `scripts/sync_gamedata.py`."""

from __future__ import annotations

import gzip
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from poe2brain.config import POE2_PATCH, REPO_ROOT
from poe2brain.filters import coop, generator, sections
from poe2brain.filters.generator import (
    FilterGenerator,
    merge_build_filter_contexts,
)
from poe2brain.models.filters import BuildFilterContext, StrictnessTier

SCRIPTS_DIR = REPO_ROOT / "scripts"


def _import_sync_gamedata_modules():
    scripts_str = str(SCRIPTS_DIR)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    import gamedata
    import sync_gamedata
    from gamedata import ee2_parsers, pob_parsers, schema

    return sync_gamedata, gamedata, schema, pob_parsers, ee2_parsers


def test_cold_imports_in_fresh_subprocesses() -> None:
    filter_modules = (
        "poe2brain.filters",
        "poe2brain.filters.generator",
        "poe2brain.filters.sections",
        "poe2brain.filters.coop",
    )
    for mod in filter_modules:
        proc = subprocess.run(
            [sys.executable, "-c", f"import {mod}"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Cold import failed for {mod}: {proc.stderr}"

    sync_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; sys.path.insert(0, 'scripts'); "
                "from sync_gamedata import parse_pob_gems, build_database; "
                "import gamedata.schema, gamedata.pob_parsers, gamedata.ee2_parsers; "
                "assert callable(parse_pob_gems) and callable(build_database)"
            ),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert sync_proc.returncode == 0, sync_proc.stderr

    cli_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "sync_gamedata.py"), "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr
    assert "Build PoE2" in cli_proc.stdout


def test_filter_generator_facade_symbol_identity() -> None:
    coop_symbols = (
        "WEAPON_FILTER_CLASSES",
        "OFFHAND_FILTER_CLASSES",
        "ARMOUR_FILTER_CLASSES",
        "_SKILL_IMPLICIT_WEAPON_CLASSES",
        "_dedup_preserve_order",
        "merge_build_filter_contexts",
        "_infer_class_weapon_and_offhand_defaults",
        "_infer_class_armour_tags",
        "_build_filter_context_from_parts",
        "extract_build_filter_context_from_xml",
        "extract_build_filter_context",
        "_query_top_bases_for_context",
    )
    for name in coop_symbols:
        assert getattr(generator, name) is getattr(coop, name), f"Mismatch for {name}"

    section_symbols = (
        "StrictnessPolicy",
        "STRICTNESS_POLICIES",
        "OFFLINE_BASELINE_EXALTED",
        "CHANCING_BASES_055",
        "ENDGAME_JEWELLERY_BASES_055",
        "META_CRAFTING_BASES_055",
        "ULTIMATE_FLASKS_055",
        "_quote_list",
        "_style_lines",
        "_render_show_block",
    )
    for name in section_symbols:
        assert getattr(generator, name) is getattr(sections, name), f"Mismatch for {name}"


def test_filter_generator_output_parity_and_coop_sections() -> None:
    fg = FilterGenerator()

    carry = BuildFilterContext(
        class_name="Ranger",
        ascendancy_name="Deadeye",
        level=92,
        main_skill="Lightning Arrow",
        weapon_filter_classes=["Bows"],
        offhand_filter_classes=["Quivers"],
        preferred_armour_tags=["dex_armour"],
        uncapped_resists=["chaos"],
        equipped_bases=["Gemini Bow"],
    )
    support = BuildFilterContext(
        class_name="Huntress",
        ascendancy_name="Spirit Walker",
        level=90,
        main_skill="Companion Bond",
        weapon_filter_classes=["Spears"],
        offhand_filter_classes=["Bucklers"],
        preferred_armour_tags=["dex_int_armour"],
        uncapped_resists=["fire"],
        equipped_bases=[],
    )
    merged = merge_build_filter_contexts([carry, support])
    assert merged.weapon_filter_classes == ["Bows", "Spears"]
    assert merged.offhand_filter_classes == ["Quivers", "Bucklers"]
    assert merged.uncapped_resists == ["chaos", "fire"]
    assert len(merged.party_members) == 2

    res_a = fg.generate(
        filter_name="modular_parity_check",
        strictness=StrictnessTier.STRICT,
        theme="forbidden_abyss",
        use_live_economy=False,
        build_contexts=[carry, support],
    )
    res_b = fg.generate(
        filter_name="modular_parity_check",
        strictness=StrictnessTier.STRICT,
        theme="forbidden_abyss",
        use_live_economy=False,
        build_context=merged,
    )

    assert res_a.validation.valid is True
    assert res_a.filter_text == res_b.filter_text
    assert res_a.economy_tiered_items == res_b.economy_tiered_items
    assert res_a.injected_override_blocks == res_b.injected_override_blocks
    assert "# poe2brain Loot Filter" in res_a.filter_text
    assert "$type->build_upgrade $tier->pob_top_weapons_ilvl81" in res_a.filter_text
    assert "$type->build_upgrade $tier->pob_uncapped_resist_charms" in res_a.filter_text
    assert "$type->build_upgrade $tier->pob_azmeri_idols" in res_a.filter_text
    assert "$type->waystones $tier->waystone_t15_t16" in res_a.filter_text
    assert "$type->safety_fallback $tier->anyremaining" in res_a.filter_text

    # SSF league keeps core crafting orbs in Tier C even on Uber Strict
    ssf_res = fg.generate(
        strictness=StrictnessTier.UBER_STRICT,
        league="SSF Forbidden Rites",
        use_live_economy=False,
    )
    assert ssf_res.validation.valid is True
    assert '"Exalted Orb"' in ssf_res.filter_text
    assert "$type->hidelayer $tier->raresendgame" in ssf_res.filter_text

    # Empty merge fails loudly
    with pytest.raises(ValueError, match="at least one BuildFilterContext"):
        coop.merge_build_filter_contexts([])


def test_sync_gamedata_exports_and_schema_contract() -> None:
    sync_gamedata, gamedata, schema, pob_parsers, ee2_parsers = _import_sync_gamedata_modules()

    pob_names = (
        "parse_pob_uniques",
        "parse_pob_essences",
        "parse_pob_skills",
        "parse_pob_gems",
        "parse_verisium_crafts",
        "parse_pob_skill_mechanics",
        "parse_pob_spectres",
        "parse_pob_veiled_mods",
        "parse_pob_quest_rewards",
    )
    for name in pob_names:
        assert getattr(sync_gamedata, name) is getattr(pob_parsers, name)
        assert getattr(gamedata, name) is getattr(pob_parsers, name)

    ee2_names = (
        "REPOE_BASE_URL",
        "EE2_RAW_BASE_URL",
        "REPOE_FILES",
        "MARKUP_LINK_RE",
        "MARKUP_SINGLE_RE",
        "HTML_TAG_RE",
        "_download_if_missing",
        "ensure_upstream_cache",
        "clean_ggg_markup",
        "infer_keyword_category",
        "map_base_to_poe2db_slug",
        "gen_type_id_to_side",
    )
    for name in ee2_names:
        assert getattr(sync_gamedata, name) is getattr(ee2_parsers, name)
        assert getattr(gamedata, name) is getattr(ee2_parsers, name)

    assert ee2_parsers.clean_ggg_markup("[Ignite|Ignited] <b>hits</b>") == "Ignited hits"
    assert ee2_parsers.infer_keyword_category("k", "Ignite", "fire ailment") == "ailment"
    assert ee2_parsers.map_base_to_poe2db_slug("Bow", "Gemini Bow", ["bow"]) == "Bows"
    assert ee2_parsers.gen_type_id_to_side(1, None, "normal") == "prefix"

    conn = sqlite3.connect(":memory:")
    try:
        schema.init_schema(conn)
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        expected_tables = {
            "meta",
            "keywords",
            "mechanics_facts",
            "gems",
            "uniques",
            "base_items",
            "augments",
            "mod_tiers",
            "crafting_levers",
            "runeforge_recipes",
            "zh_build_names",
            "entity_names",
            "zh_item_modifiers",
            "reference_crafting_prices",
            "skill_mechanics",
            "spectres",
            "quest_rewards",
            "knowledge_fts",
            "knowledge_cjk_fts",
        }
        assert expected_tables.issubset(tables)
    finally:
        conn.close()


def test_sync_gamedata_build_database_synthetic_roundtrip(tmp_path: Path) -> None:
    sync_gamedata, _gd, _schema, _pob, _ee2 = _import_sync_gamedata_modules()

    repoe_dir = tmp_path / "repoe"
    ee2_dir = tmp_path / "ee2"
    pob_dir = tmp_path / "pob"
    bundled_dir = tmp_path / "bundled"
    for d in (repoe_dir, ee2_dir / "en", pob_dir / "Skills", pob_dir / "Uniques", bundled_dir):
        d.mkdir(parents=True, exist_ok=True)

    (repoe_dir / "base_items.min.json").write_text(
        json.dumps(
            {
                "Metadata/Items/Weapons/TwoHandWeapons/Bows/Bow1": {
                    "name": "Gemini Bow",
                    "item_class": "Bow",
                    "drop_level": 78,
                    "tags": ["bow", "weapon"],
                    "implicits": [],
                    "properties": {},
                },
                "Metadata/Items/Currency/CurrencyAddModToRare": {
                    "name": "Exalted Orb",
                    "item_class": "StackableCurrency",
                    "drop_level": 1,
                    "tags": ["currency"],
                    "implicits": [],
                    "properties": {"description": "Augments a Rare item with a new modifier"},
                },
            }
        ),
        encoding="utf-8",
    )
    (repoe_dir / "mods.min.json").write_text(
        json.dumps(
            {
                "LocalAddedPhysicalDamage1": {
                    "name": "Heavy",
                    "type": "LocalAddedPhysicalDamage",
                    "generation_type": "prefix",
                    "required_level": 1,
                    "groups": ["PhysicalDamage"],
                    "text": "Adds 1 to 2 Physical Damage",
                    "stats": [],
                }
            }
        ),
        encoding="utf-8",
    )
    (repoe_dir / "keywords.min.json").write_text(
        json.dumps({"Ignite": {"term": "Ignite", "definition": "[Ignite|Burning] damage"}}),
        encoding="utf-8",
    )
    (repoe_dir / "augments.min.json").write_text(
        json.dumps(
            {
                "Metadata/Items/Augments/IronRune": {
                    "name": "Iron Rune",
                    "type_name": "Rune",
                    "required_level": 1,
                    "categories": {"weapon": {"stat_text": ["20% increased Physical Damage"]}},
                }
            }
        ),
        encoding="utf-8",
    )
    (repoe_dir / "skill_gems.min.json").write_text(
        json.dumps(
            {
                "Metadata/Items/Gems/SkillGemLightningArrow": {
                    "color": "green",
                    "base_item": {"display_name": "Lightning Arrow"},
                    "recommended_supports": [],
                }
            }
        ),
        encoding="utf-8",
    )

    (ee2_dir / "en" / "items.ndjson").write_text(
        "\n".join(
            json.dumps({"name": nm, "refName": nm})
            for nm in ("Gemini Bow", "Exalted Orb", "Lightning Arrow", "Iron Rune", "Headhunter")
        )
        + "\n",
        encoding="utf-8",
    )
    (ee2_dir / "remnants.json").write_text(
        json.dumps(
            {
                "recipes": {"Sun|2|2": [0]},
                "rewards": [{"id": "2SlotReward", "refReward": "Exalted Orb", "count": 2}],
            }
        ),
        encoding="utf-8",
    )

    (pob_dir / "Gems.lua").write_text(
        (
            "return {\n"
            '\t["Metadata/Items/Gems/SkillGemLightningArrow"] = {\n'
            '\t\tname = "Lightning Arrow",\n'
            '\t\tbaseTypeName = "Lightning Arrow",\n'
            '\t\tgemType = "Skill",\n'
            '\t\tgrantedEffectId = "LightningArrowPlayer",\n'
            "\t\ttags = { attack = true, lightning = true },\n"
            "\t\treqDex = 100,\n"
            "\t},\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    (pob_dir / "Skills" / "act_dex.lua").write_text(
        (
            '\nskills["LightningArrowPlayer"] = {\n'
            '\tname = "Lightning Arrow",\n'
            '\tdescription = "Fires a charged arrow.",\n'
            "\tcastTime = 1.0,\n"
            "\tskillTypes = { [SkillType.Attack] = true },\n"
            "\tlevels = {\n"
            "\t\t[1] = { Mana = 6, critChance = 5 },\n"
            "\t},\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    (pob_dir / "Uniques" / "belt.lua").write_text(
        "return {\n[[\nHeadhunter\nHeavy Belt\nImplicits: 0\n+40 to Strength\n]],\n}\n",
        encoding="utf-8",
    )

    with gzip.open(bundled_dir / "modsview_weights.json.gz", "wt", encoding="utf-8") as gz:
        json.dump(
            {
                "classes": {
                    "Bows": {
                        "has_measured_normal_weights": True,
                        "pools": {
                            "normal": [
                                {
                                    "mod_id": "LocalAddedPhysicalDamage1",
                                    "gen_type_id": 1,
                                    "level": 1,
                                    "drop_chance": 1000,
                                }
                            ]
                        },
                    }
                }
            },
            gz,
        )
    (bundled_dir / "weights_overrides.json").write_text(
        json.dumps(
            {
                "defaults": {
                    "desecrated_unomen_weight": 500,
                    "corrupted_implicit_weight": 100,
                    "unmeasured_normal_pool_weight": 1000,
                },
                "reference_crafting_prices_ex": {"Exalted Orb": 1.0},
            }
        ),
        encoding="utf-8",
    )
    (bundled_dir / "mechanics_facts.json").write_text(
        json.dumps(
            [
                {
                    "slug": "test-fact",
                    "title": "Test Fact",
                    "category": "combat",
                    "tags": ["test"],
                    "poe1_or_stale_trap": "old rule",
                    "poe2_live_rule": "live rule",
                    "formula_expr": None,
                    "source_ref": "test",
                    "patch_verified": POE2_PATCH,
                }
            ]
        ),
        encoding="utf-8",
    )
    with gzip.open(
        bundled_dir / f"zh_localization_{POE2_PATCH}.json.gz", "wt", encoding="utf-8"
    ) as gz:
        json.dump(
            {
                "build_names": {"skill": {"Lightning Arrow": "闪电箭"}},
                "entity_aliases": [["skill", "Lightning Arrow", "zh-CN", "闪电箭"]],
                "item_modifiers": {},
            },
            gz,
        )

    out_db = tmp_path / "out.sqlite"
    counts = sync_gamedata.build_database(repoe_dir, ee2_dir, pob_dir, bundled_dir, out_db)
    assert out_db.is_file()
    assert counts["gems_count"] == "1"
    assert counts["uniques_count"] == "1"
    assert counts["base_items_count"] == "2"
    assert counts["mod_tiers_count"] == "1"
    assert counts["runeforge_recipes_count"] == "1"
    assert counts["skill_mechanics_count"] == "1"
    assert counts["zh_build_names_count"] == "1"

    conn = sqlite3.connect(out_db)
    try:
        fts_hits = conn.execute(
            "SELECT title FROM knowledge_fts WHERE knowledge_fts MATCH 'Lightning'"
        ).fetchall()
        assert any(row[0] == "Lightning Arrow" for row in fts_hits)
        cjk_hits = conn.execute(
            "SELECT title FROM knowledge_cjk_fts WHERE knowledge_cjk_fts MATCH '闪电箭'"
        ).fetchall()
        assert any(row[0] == "Lightning Arrow" for row in cjk_hits)
    finally:
        conn.close()
