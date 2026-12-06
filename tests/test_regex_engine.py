# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Comprehensive tests for the general-purpose PoE2 regex engine across all top use cases."""

from __future__ import annotations

import json
import re

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.knowledge.regex import (
    POE2_STASH_REGEX_MAX_CHARS,
    REGEX_PRESETS,
    build_poe2_regex,
    compile_int_range_regex,
    evaluate_poe2_search_regex,
    get_mod_catalog,
    validate_poe2_regex_syntax,
)
from poe2brain.mcp_server import poe2_regex

GOOD_BOOTS_TOOLTIP = """Item Class: Boots
Rarity: Rare
Gale Stride
Feathered Sandals
--------
Quality: +20% (augmented)
Energy Shield: 112 (augmented)
--------
Sockets: S
--------
Item Level: 83
--------
35% increased Movement Speed
+94 to maximum Life
+25% to Chaos Resistance
+38% to Lightning Resistance
"""

LOW_ROLL_BOOTS_TOOLTIP = """Item Class: Boots
Rarity: Rare
Slow Treads
Feathered Sandals
--------
Item Level: 83
--------
25% increased Movement Speed
+94 to maximum Life
+25% to Chaos Resistance
"""

REGEN_BOOTS_TOOLTIP = """Item Class: Boots
Rarity: Rare
Troll Treads
Feathered Sandals
--------
Item Level: 83
--------
30% increased Movement Speed
+94 to maximum Life
+21% to Chaos Resistance
14 Life Regeneration per second
"""

LOW_CHAOS_T3_BOOTS_TOOLTIP = """Item Class: Boots
Rarity: Rare
Mid Treads
Feathered Sandals
--------
Item Level: 83
--------
30% increased Movement Speed
+94 to maximum Life
+18% to Chaos Resistance
"""

BREACH_TABLET_GOOD = """Item Class: Tablet
Rarity: Rare
Planar Challenge
Breach Precursor Tablet
--------
Item Level: 82
--------
10 uses remaining
--------
55% increased Quantity of Wombgifts found in Map
6% increased Pack Size in Map
"""

BREACH_TABLET_DEPLETED = """Item Class: Tablet
Rarity: Rare
Old Tablet
Breach Precursor Tablet
--------
Item Level: 82
--------
4 uses remaining
--------
55% increased Quantity of Wombgifts found in Map
"""

WAYSTONE_T15_JUICED = """Item Class: Waystones
Rarity: Rare
Blasted Control
Waystone (Tier 15)
--------
Revives Available: 0 (augmented)
Pack Size: +24% (augmented)
Waystone Drop Chance: +185% (augmented)
Item Rarity: +42% (augmented)
--------
Item Level: 80
--------
Players in Area are 40% Delirious
30% increased Monster Life
"""

WAYSTONE_T15_LOW_PACK = """Item Class: Waystones
Rarity: Rare
Empty Map
Waystone (Tier 15)
--------
Revives Available: 2 (augmented)
Pack Size: +12% (augmented)
Waystone Drop Chance: +185% (augmented)
--------
Item Level: 80
"""

GEM_20_20_5L = """Item Class: Skill Gems
Rarity: Gem
Spark
--------
Spell, AoE, Duration, Lightning, Projectile
Level: 20 (Max)
Quality: +20% (augmented)
--------
Sockets: G G G G G
"""

GEM_19_10_4L = """Item Class: Skill Gems
Rarity: Gem
Spark
--------
Level: 19
Quality: +10% (augmented)
--------
Sockets: G G G G
"""

EXCEPTIONAL_BASE = """Item Class: Body Armours
Rarity: Normal
Exceptional Hexer's Robe
--------
Quality: +24% (augmented)
--------
Item Level: 82
"""

SALVAGE_2S_ITEM = """Item Class: Gloves
Rarity: Magic
Fine Gloves
--------
Sockets: S S
--------
Item Level: 70
"""

CRIT_SAPPHIRE_ALT_TOOLTIP = """Item Class: Jewels
Rarity: Rare
Glimmering Heart
Sapphire
--------
Item Level: 82
--------
{ Prefix Modifier "Sparkling" (Tier: 1) }
14(10-15)% increased Critical Hit Chance for Spells
{ Suffix Modifier "of Potency" (Tier: 1) }
18(15-20)% increased Critical Damage Bonus
"""


@pytest.mark.parametrize(
    ("lo", "hi"),
    [
        (0, 0),
        (1, None),
        (5, 12),
        (10, None),
        (14, 16),
        (20, 27),
        (20, None),
        (30, None),
        (82, None),
        (82, 86),
        (100, None),
        (120, None),
        (125, None),
        (None, 2),
        (None, 45),
    ],
)
def test_compile_int_range_regex_mathematically_exact(lo: int | None, hi: int | None) -> None:
    pat = compile_int_range_regex(lo, hi)
    rx = re.compile(rf"^{pat}$")
    for n in range(0, 1250):
        expected = (lo is None or n >= lo) and (hi is None or n <= hi)
        actual = rx.match(str(n)) is not None
        assert actual is expected, f"Mismatch for range [{lo}, {hi}] pat={pat!r} at n={n}"


def test_poe2_search_evaluator_and_syntax_validator() -> None:
    # Multi-clause AND + OR + NOT
    expr = '"item class: boots" "movement speed" !"life regeneration"'
    assert validate_poe2_regex_syntax(expr) == []
    assert evaluate_poe2_search_regex(expr, GOOD_BOOTS_TOOLTIP).matched is True
    assert evaluate_poe2_search_regex(expr, REGEN_BOOTS_TOOLTIP).matched is False

    # Ctrl+Alt+C advanced tooltip normalization (strips inline roll ranges & headers)
    crit_expr = 'sapphire "14% increased critical hit chance" "18% increased critical damage"'
    assert evaluate_poe2_search_regex(crit_expr, CRIT_SAPPHIRE_ALT_TOOLTIP).matched is True

    # Rejects lookahead, unbalanced quotes, and `!` trapped inside quotes
    assert validate_poe2_regex_syntax('"(?=foo)bar"')
    assert validate_poe2_regex_syntax('"unterminated')
    assert validate_poe2_regex_syntax('"!corrupted"')
    assert validate_poe2_regex_syntax("a" * 251, max_chars=250)


def test_catalog_loads_all_base_groups_without_limit_2000_bug() -> None:
    cat = get_mod_catalog()
    assert len(cat.all_slugs) >= 80
    for expected_slug in (
        "Boots_int",
        "Rings",
        "Amulets",
        "Wands",
        "Ruby",
        "Time-Lost_Sapphire",
        "Life_Flasks",
        "Charms",
        "Breach_Tablet",
        "Urn_Relic",
        "Waystones_top_tier",
    ):
        assert expected_slug in cat.by_slug
        assert len(cat.by_slug[expected_slug]) > 10


def test_equipment_tier_roll_and_or_not_with_live_test_items() -> None:
    res = build_poe2_regex(
        domain="item",
        item_class=["Boots"],
        rarity=["rare"],
        min_ilvl=82,
        must_match=["movement speed >= 30", "t1-t2 chaos resistance"],
        any_match=["maximum life >= 80", "energy shield"],
        exclude=["life regeneration"],
        test_items=[
            GOOD_BOOTS_TOOLTIP,
            LOW_ROLL_BOOTS_TOOLTIP,
            REGEN_BOOTS_TOOLTIP,
            LOW_CHAOS_T3_BOOTS_TOOLTIP,
        ],
    )
    assert res.domain == "item"
    assert res.max_chars == POE2_STASH_REGEX_MAX_CHARS == 250
    assert res.within_client_limit is True
    assert res.false_negatives == 0
    assert res.false_positives == 0
    # Must NOT force waystone hazards onto equipment queries
    assert res.hazards is None
    assert res.brick_regex is None
    assert res.revive_schedule is None

    # Exact verification on all 4 boots tooltips:
    # #1 passes (35% MS, +25% T1 Chaos Res, +94 Life, no Regen)
    # #2 fails (25% MS < 30%)
    # #3 fails (has Life Regeneration)
    # #4 fails (+18% Chaos Res is T3, below T1-T2 20-27%)
    assert [tr.matched for tr in res.test_results] == [True, False, False, False]


def test_waystone_juicing_without_forced_hazards_and_opt_in_hazards() -> None:
    juice = build_poe2_regex(
        domain="waystone",
        min_tier=15,
        rarity=["rare"],
        max_revives=0,
        min_pack_size=20,
        min_waystone_drop=120,
        delirious=True,
        test_items=[WAYSTONE_T15_JUICED, WAYSTONE_T15_LOW_PACK],
    )
    assert juice.domain == "waystone"
    assert juice.within_client_limit is True
    assert juice.hazards is None
    assert juice.brick_regex is None
    assert [tr.matched for tr in juice.test_results] == [True, False]

    # Opt-in Waystone hazards work cleanly and pack <= 50c when requested
    haz = build_poe2_regex(domain="waystone", archetypes=["es_ci"], max_chars=50)
    assert haz.within_client_limit is True
    assert haz.char_length <= 50
    assert haz.regex.startswith('!"')
    assert haz.hazards is not None and len(haz.hazards) >= 5
    assert haz.brick_regex is not None
    assert haz.revive_schedule is not None and len(haz.revive_schedule) == 7


def test_tablet_uses_remaining_and_mod_value_thresholds() -> None:
    res = build_poe2_regex(
        domain="tablet",
        base_name=["Breach Precursor Tablet"],
        min_uses=10,
        any_match=["pack size >= 6", "wombgifts >= 50"],
        test_items=[BREACH_TABLET_GOOD, BREACH_TABLET_DEPLETED],
    )
    assert res.domain == "tablet"
    assert res.within_client_limit is True
    assert res.hazards is None
    assert [tr.matched for tr in res.test_results] == [True, False]


def test_relic_impossible_threshold_warning_and_shape_filtering() -> None:
    res = build_poe2_regex(
        domain="relic",
        base_name=["Urn Relic"],
        must_match=["honour resistance >= 30"],
    )
    assert res.domain == "relic"
    assert res.within_client_limit is True
    assert any("exceeds max natural SQLite roll" in w for w in res.warnings)


def test_vendor_salvage_exceptional_jewel_gem_and_chinese_queries() -> None:
    exceptional = build_poe2_regex(
        preset="exceptional_quality", test_items=[EXCEPTIONAL_BASE, SALVAGE_2S_ITEM]
    )
    assert [tr.matched for tr in exceptional.test_results] == [True, False]

    salvage = build_poe2_regex(
        preset="salvage_sockets", test_items=[SALVAGE_2S_ITEM, EXCEPTIONAL_BASE]
    )
    assert [tr.matched for tr in salvage.test_results] == [True, True]

    gem = build_poe2_regex(
        domain="gem",
        min_gem_level=20,
        min_quality=20,
        min_sockets=5,
        test_items=[GEM_20_20_5L, GEM_19_10_4L],
    )
    assert gem.within_client_limit is True
    assert [tr.matched for tr in gem.test_results] == [True, False]

    jewel_zh = build_poe2_regex(
        domain="jewel",
        base_name=["Sapphire"],
        must_match=["暴击", "爆伤"],
        test_items=[CRIT_SAPPHIRE_ALT_TOOLTIP],
    )
    assert jewel_zh.within_client_limit is True
    assert jewel_zh.test_results[0].matched is True

    raw_passthrough = build_poe2_regex(must_match=[r"re:^\+([4-9]|[1-9]\d) to level of"])
    assert raw_passthrough.within_client_limit is True
    assert r"^\+([4-9]|[1-9]\d) to level of" in raw_passthrough.regex


def test_cli_and_mcp_general_regex_and_preset_discovery() -> None:
    presets_out = poe2_regex(list_presets=True)
    assert presets_out["within_client_limit"] is True
    assert len(presets_out["available_presets"]) == len(REGEX_PRESETS)

    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "wiki",
            "regex",
            "--domain",
            "item",
            "--item-class",
            "Wands",
            "--must",
            "+4 spell skills",
            "--must",
            "cast speed",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["domain"] == "item"
    assert payload["within_client_limit"] is True
    assert "hazards" not in payload
    assert "wands" in payload["regex"]
    assert "cast speed" in payload["regex"]

    res_list = runner.invoke(app, ["wiki", "regex", "--list-presets", "--json"])
    assert res_list.exit_code == 0, res_list.output
    listed = json.loads(res_list.output)
    assert len(listed["available_presets"]) == len(REGEX_PRESETS)
