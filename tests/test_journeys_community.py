# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""End-to-end tests for community-sourced Reddit, Bilibili, and YouTube PoE2 0.5.5 user journeys."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from poe2brain.crafting.profit import CraftProfitScanner
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.waystone_regex import build_waystone_regex_plan
from poe2brain.mcp_server import (
    poe2_craft_odds,
    poe2_waystone_regex,
    split_multi_item_clipboard_dump,
)
from poe2brain.models.items import ItemRarity
from poe2brain.models.trade import CurrencyQuote
from poe2brain.pob.service import BuildService
from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.item_parser import parse_clipboard_item

CORPUS_PATH = (
    Path(__file__).resolve().parent / "fixtures/sample_builds_0.5.5.json.gz"
)


def test_generated_unique_jewels_and_strict_title_lookup() -> None:
    ks = KnowledgeService()
    for query, expected_name in (
        ("Megalomaniac", "Megalomaniac"),
        ("Against the Darkness", "Against the Darkness"),
        ("From Nothing", "From Nothing"),
        ("Prism of Belief", "Prism of Belief"),
        ("Heart of the Well", "Heart of the Well"),
        ("妄想症", "Megalomaniac"),
        ("力抗黑暗", "Against the Darkness"),
        ("无中生有", "From Nothing"),
        ("信仰棱镜", "Prism of Belief"),
    ):
        insp = ks.inspect_unique(query)
        assert insp.name == expected_name

    with pytest.raises(LookupError):
        ks.inspect_unique("Nonexistent PoE1 Darkness Ring XYZ")


def test_augments_filter_dnt_and_zh_runeforge() -> None:
    ks = KnowledgeService()
    augs = ks.inspect_augment("符文", limit=12)
    assert augs
    assert all("DNT" not in a.name for a in augs)
    assert all(a.is_live_poe2 for a in augs)

    recipes = ks.search_runeforge("维里西姆", limit=5)
    assert len(recipes) >= 1


def test_bilibili_zh_clipboard_spaced_headers_and_dump_triage() -> None:
    zh_boots = """物品类别: 鞋子
稀 有 度: 稀有
灵魂 步伐
丝绸长靴
--------
能量护盾: 148 (augmented)
--------
需求:
等级: 72
智慧: 112
--------
物品等级: 82
--------
移动速度提高 35%
+42 最大生命
+38% 火焰抗性"""
    zh_divine = """物品类别: 可堆叠通货
稀 有 度: 通货
神圣石
--------
堆叠数量: 1/20"""

    parsed_boots = parse_clipboard_item(zh_boots)
    assert parsed_boots.item_class == "Boots"
    assert parsed_boots.rarity == ItemRarity.RARE
    assert parsed_boots.item_level == 82
    assert parsed_boots.energy_shield == 148

    parsed_div = parse_clipboard_item(zh_divine)
    assert parsed_div.item_class == "Stackable Currency"
    assert parsed_div.rarity == ItemRarity.CURRENCY
    assert parsed_div.base_type == "Divine Orb"

    dump = f"{zh_boots}\n\n{zh_divine}"
    chunks = split_multi_item_clipboard_dump(dump)
    assert len(chunks) == 2

    advisor = TradeAdvisor()
    report = advisor.triage_clipboard_dump(dump, live_trade=False)
    assert report.total_items == 2


def test_magic_precursor_tablet_parsing_and_tablet_relic_craft_odds() -> None:
    tablet_txt = """Item Class: Tablets
Rarity: Magic
Surpassing Expedition Precursor Tablet of the Verisium
--------
Item Level: 82
--------
10 uses remaining
--------
Maps contain an Expedition Encounter
28% increased Rarity of Items found in your Maps"""
    parsed = parse_clipboard_item(tablet_txt)
    assert parsed.rarity == ItemRarity.MAGIC
    assert parsed.base_type == "Expedition Tablet"

    for base_q, tgt in (
        ("Precursor Tablet", "Rarity"),
        ("Expedition Precursor Tablet", "Logbooks"),
        ("裂隙碑牌", "Wombgifts"),
        ("Tapestry Relic", "Honour Resistance"),
        ("Sapphire", "Energy Shield"),
    ):
        res = poe2_craft_odds(base=base_q, ilvl=82, lever="Orb of Transmutation", target=tgt)
        assert res.get("ok", True) is True
        assert float(res["hit_probability"]) > 0.0


def test_journey11_vendor_sekhema_relic_and_tablet_regex_under_50_chars() -> None:
    plan = build_waystone_regex_plan(
        archetypes=["ci", "archmage_mom"],
        tablet_preset="expedition_verisium",
        vendor_preset="campaign_caster",
        relic_preset="sekhema_quant_farm",
    )
    for rx in (
        plan.brick_regex,
        plan.safe_runnable_regex,
        plan.tablet_regex,
        plan.vendor_regex,
        plan.relic_regex,
    ):
        assert rx is not None
        assert rx.within_client_limit is True
        assert rx.char_length <= 50

    mcp_out = poe2_waystone_regex(
        archetypes="ci",
        vendor_preset="salvage_sockets",
        relic_preset="sekhema_starter",
        stash_want_keywords="movement speed,spirit,rarity of items",
    )
    assert mcp_out["vendor_regex"]["within_client_limit"] is True
    assert mcp_out["relic_regex"]["within_client_limit"] is True
    assert mcp_out["custom_stash_regex"] is not None
    assert mcp_out["custom_stash_regex"]["within_client_limit"] is True
    assert mcp_out["custom_stash_regex"]["char_length"] <= 50
    assert mcp_out["custom_stash_regex"]["false_negatives"] == 0


def test_journey14_boss_ev_and_zh_economy_and_tablet_jewel_profit_recipes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    econ = EconomyService()
    mock_quotes = {
        "divine orb": 430.0,
        "exalted orb": 1.0,
        "fracturing orb": 2900.0,
        "an audience with the king": 6.0,
        "breachstone": 1400.0,
        "simulacrum": 1420.0,
        "faded crisis fragment": 2700.0,
        "ancient crisis fragment": 850.0,
        "weathered crisis fragment": 990.0,
        "expedition logbook": 80.0,
        "olroth's resolve": 9900.0,
        "svalinn": 400.0,
        "controlled metamorphosis": 930.0,
        "morior invictus": 1080.0,
        "against the darkness": 2300.0,
        "the adorned": 4650.0,
        "from nothing": 115.0,
        "ingenuity": 2.0,
        "megalomaniac": 2.0,
        "melting maelstrom": 30.0,
        "prism of belief": 1.0,
        "sacred flame": 120.0,
        "hand of wisdom and action": 250.0,
        "temporalis": 2500000.0,
    }

    class _FakeRates:
        divine_exalted = 430.0
        chaos_exalted = 35.0

    monkeypatch.setattr(econ, "get_reference_rates", lambda *a, **kw: _FakeRates())

    def _fake_get_price(query_or_id: str, *a: object, **kw: object) -> CurrencyQuote | None:
        from poe2brain.knowledge.zh_aliases import translate_zh_query

        norm = translate_zh_query(query_or_id.strip()).lower()
        val = mock_quotes.get(norm)
        if val is None:
            return None
        return CurrencyQuote(
            id=norm.replace(" ", "-"),
            name=query_or_id,
            category="currency",
            league="Forbidden Rites",
            exalted=val,
            chaos=val / 35.0,
            divine=val / 430.0,
        )

    monkeypatch.setattr(econ, "get_price", _fake_get_price)
    assert econ.get_price("神圣石") is not None
    assert econ.get_price("破裂宝珠") is not None

    boss_rep = econ.compare_boss_ev()
    assert len(boss_rep["encounters"]) == 7
    olroth = next(e for e in boss_rep["encounters"] if e["id"] == "olroth_expedition")
    assert olroth["entry_cost_exalted"] == 80.0
    assert olroth["jackpot_to_ticket_ratio"] > 100.0

    # Verify new Tablet & Sapphire Jewel profit recipes simulate cleanly offline
    scanner = CraftProfitScanner()
    report = scanner.scan(live_trade=False)
    ids = {r.recipe_id for r in report.evaluations}
    assert "expedition_tablet_verisium_roll" in ids
    assert "sapphire_es_caster_jewel" in ids


def test_journeys_12_and_13_pob2_weapon_swap_megalomaniac_and_rune_optimizer() -> None:
    with gzip.open(CORPUS_PATH, "rt", encoding="utf-8") as f:
        builds = json.load(f).get("builds", [])
    code = next(b["pob_code"] for b in builds if b.get("pob_code"))

    svc = BuildService()
    try:
        svc.load_build(code, slot="comm_j12")
        # Equip a Weapon 1 Swap to exercise Weapon Swap Safety Audit
        svc.bridge.call(
            "equip_item",
            {
                "slot": "comm_j12",
                "targetSlot": "Weapon 1 Swap",
                "itemText": "Rarity: Normal\nWooden Club\n",
            },
        )
        audit = svc.audit_build(slot="comm_j12")
        assert audit.attribute_margins
        assert audit.weapon_swap_audit is not None
        assert audit.weapon_swap_audit.has_weapon_swap is True
        assert audit.weapon_swap_audit.alternate_full_dps > 0

        # Journey 13a: Megalomaniac Build-Specific Finder + clickable Trade2 URL
        mega = svc.find_megalomaniac_upgrades(slot="comm_j12", top_notables=15, top_combos=5)
        assert mega.matched_trade2_stat_count >= 10
        assert len(mega.top_2_notable_combos) >= 3
        assert mega.trade_url and "pathofexile.com/trade2/search/poe2/" in mega.trade_url

        # Journey 13b: Rune & Soul Core Socket Optimizer with PoB2 verification
        before = svc.get_stats(slot="comm_j12")
        with patch.object(svc, "clone_slot", wraps=svc.clone_slot) as clone:
            runes = svc.optimize_rune_sockets(
                slot="comm_j12", objective="balanced", offline_prices=True
            )
        assert clone.call_count <= 1
        assert svc.list_slots()["activeSlot"] == "comm_j12"
        assert svc.get_stats(slot="comm_j12") == before
        assert runes.total_available_sockets > 0
        assert len(runes.recommendations) >= 2
        assert runes.pob_verified_dps_delta != 0.0
        assert runes.pob_verified_ehp_delta > 0
        assert runes.estimated_total_cost_exalted is None
        assert any("Locked socket-bound augment" in n for n in runes.notes)

        with patch("poe2brain.pob.service._rewrite_item_runes", return_value="Invalid item"):
            invalid = svc.optimize_rune_sockets(slot="comm_j12", offline_prices=True)
        assert any("Unrecognized PoE2 item base" in note for note in invalid.notes)
        assert svc.list_slots()["activeSlot"] == "comm_j12"
        assert svc.get_stats(slot="comm_j12") == before
    finally:
        svc.close()


def test_conditional_support_and_speed_padding_detection() -> None:
    from poe2brain.models.builds import BuildStats
    from poe2brain.pob.service import _detect_conditional_support_padding

    skills_padded = {
        "socketGroups": [
            {
                "enabled": True,
                "isMainSkill": True,
                "mainActiveSkillName": "Ice Shot",
                "gems": [
                    {"name": "Ice Shot", "enabled": True, "isSupport": False},
                    {"name": "Rageforged II", "enabled": True, "isSupport": True},
                    {"name": "Minion Pact I", "enabled": True, "isSupport": True},
                    {"name": "Ambush", "enabled": True, "isSupport": True},
                    {"name": "Martial Tempo", "enabled": True, "isSupport": True},
                ],
            }
        ]
    }
    stats_padded = BuildStats(
        attack_cast_speed=11.4,
        mana_regen=85.0,
        mana_per_second_cost=420.0,
        mana_sustainable=False,
    )
    flags = _detect_conditional_support_padding(skills_padded, stats_padded)
    joined = "\n".join(flags)
    assert "Rageforged II" in joined
    assert "Minion Pact I" in joined
    assert "Ambush" in joined
    assert "Martial Tempo" not in joined
    assert "11.40/s" in joined

    skills_clean = {
        "socketGroups": [
            {
                "enabled": True,
                "isMainSkill": True,
                "gems": [
                    {"name": "Spark", "enabled": True, "isSupport": False},
                    {"name": "Considered Casting", "enabled": True, "isSupport": True},
                ],
            }
        ]
    }
    stats_clean = BuildStats(
        attack_cast_speed=4.2,
        mana_regen=220.0,
        mana_per_second_cost=150.0,
        mana_sustainable=True,
    )
    assert _detect_conditional_support_padding(skills_clean, stats_clean) == []


def test_bilibili_untested_journeys_fuzzy_zh_10slot_budget_totem_swap_hc_and_non_c_pob(
    shared_pob_service: BuildService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pytest

    from poe2brain.config import normalize_league_name
    from poe2brain.knowledge import KnowledgeService, MetaService
    from poe2brain.mcp_server import execute_plan_upgrades
    from poe2brain.pob.budget import BudgetOffer
    from poe2brain.pob.local_sync import candidate_local_pob2_build_dirs

    # 1. Tri-locale (en + zh-CN + zh-TW) + CJK trigram FTS5 + PoB2 ground-truth SQLite tables
    ks = KnowledgeService()
    ms = MetaService()
    assert ks.inspect_unique("法血").name == "Mageblood"
    assert ks.inspect_unique("魔血").name == "Mageblood"
    assert ks.inspect_unique("斯瓦林").name == "Svalinn"
    assert ks.inspect_unique("不朽恨意").name == "Undying Hate"
    assert ks.inspect_unique("不朽之恨").name == "Undying Hate"
    assert ks.inspect_unique("从无到有").name == "From Nothing"
    assert ks.inspect_unique("无根之源").name == "From Nothing"
    assert ks.inspect_unique("英雄悲剧").name == "Heroic Tragedy"
    ice_strike = ks.inspect_gem("霜星連擊")
    assert ice_strike.name == "Ice Strike"
    assert ks.inspect_gem("幽寒打").name == "Ice Strike"
    assert ks.inspect_gem("冰击").name == "Ice Strike"
    assert ice_strike.skill_types and ice_strike.stat_sets
    arc_gem = ks.inspect_gem("Arc")
    assert arc_gem.cast_time == 1.1 and arc_gem.crit_chance == 9.0 and arc_gem.mana_cost_l20 == 81
    assert ks.inspect_gem("冰射").name == "Ice Shot"
    assert ms.inspect_ascendancy("武圣").ascendancies[0].name == "Martial Artist"
    spectre_hits = ks.search("Lightless Abomination", limit=5)
    assert any(h.kind == "spectre" and h.metadata.get("spectre_spirit") == 90 for h in spectre_hits)
    quest_hits = ks.search("Halls Of The Dead", limit=5)
    assert any(h.kind == "quest_reward" for h in quest_hits)
    cjk_tri_hits = ks.search("霜星连击", limit=5)
    assert any(h.title == "Ice Strike" for h in cjk_tri_hits)

    # 2. Hardcore / SSF Chinese & English league normalization (cnfwxs '专家服')
    assert normalize_league_name("专家服") == "HC Forbidden Rites"
    assert normalize_league_name("hc") == "HC Forbidden Rites"
    assert normalize_league_name("独狼") == "SSF Forbidden Rites"
    assert normalize_league_name("专家独狼") == "HC SSF Forbidden Rites"

    # 3. Non-C: drive portable PoB2 discovery on Windows (好想tt你)
    monkeypatch.setenv("LOCALAPPDATA", "D:/Users/Gamer/AppData/Local")
    win_dirs = [p.as_posix() for p in candidate_local_pob2_build_dirs(platform_override="win32")]
    assert "D:/Path of Building Community (PoE2)/Builds" in win_dirs
    assert (
        "D:/Users/Gamer/AppData/Local/Programs/Path of Building Community (PoE2)/Builds"
        in win_dirs
    )

    # 4. Native PoE2 Timeless Jewel (英雄悲剧 / Heroic Tragedy) socket & tribute evaluation (wan-so)
    slot = "bili_journeys_slot"
    shared_pob_service.create_character("Monk", "Invoker", level=85, slot=slot)
    shared_pob_service.set_gem_links(["Ice Strike 20/20"], slot=slot)
    timeless_rep = shared_pob_service.rank_radius_jewels("英雄悲剧", slot=slot, max_path_dist=15)
    assert timeless_rep.jewel_name == "Heroic Tragedy"
    assert len(timeless_rep.candidates) >= 1
    assert any("Tribute:" in c.ring_label for c in timeless_rep.candidates)
    with pytest.raises(ValueError, match="poe2_pob_eval_item"):
        shared_pob_service.rank_radius_jewels("从无到有", slot=slot)

    # 5. 10-slot full-character budget gear plan + '500d' ceiling (小浪奇遇记: never overspend)
    class _FakeRates:
        divine_exalted = 10.0

    monkeypatch.setattr(
        "poe2brain.mcp_server.get_economy_service",
        lambda: type("E", (), {"get_reference_rates": lambda self, lg=None: _FakeRates()})(),
    )
    monkeypatch.setattr("poe2brain.mcp_server.get_build_service", lambda: shared_pob_service)
    monkeypatch.setattr("poe2brain.mcp_server.ensure_pob_slot_loaded", lambda *a, **kw: None)

    ten_slots = [
        (
            "Weapon 1",
            "Wrapped Quarterstaff",
            "Adds 15 to 30 Physical Damage\n+40 to maximum Life",
        ),
        ("Helmet", "Woven Cap", "+60 to maximum Life\n+25% to Fire Resistance"),
        ("Body Armour", "Tattered Robe", "+80 to maximum Life\n+25% to Cold Resistance"),
        ("Gloves", "Linen Wraps", "+50 to maximum Life\n+25% to Lightning Resistance"),
        ("Boots", "Wrapped Sandals", "30% increased Movement Speed\n+50 to maximum Life"),
        ("Amulet", "Crimson Amulet", "+60 to maximum Life"),
        ("Ring 1", "Ruby Ring", "+40 to maximum Life\n+20% to Fire Resistance"),
        ("Ring 2", "Sapphire Ring", "+40 to maximum Life\n+20% to Cold Resistance"),
        ("Belt", "Rawhide Belt", "+70 to maximum Life"),
        ("Weapon 1 Swap", "Wrapped Quarterstaff", "+10 to maximum Life"),
    ]
    # 9 pieces @ 500 Ex + 1 piece @ 600 Ex = 5,100 Ex > 500d (5,000 Ex): never exceed ceiling!
    ten_offers = [
        BudgetOffer(
            slot=eq_slot,
            listing_id=f"item_{idx}",
            price_exalted=600.0 if idx == 9 else 500.0,
            item_text=f"Rarity: RARE\nPiece {idx}\n{base}\nImplicits: 0\n{mods}",
        )
        for idx, (eq_slot, base, mods) in enumerate(ten_slots)
    ]
    plan_out = execute_plan_upgrades(
        budgets=["500d"], offers=ten_offers, slot=slot, objective="defence"
    )
    best_plan = plan_out["plans"][0]
    assert best_plan["budget_exalted"] == 5000.0
    assert 4000.0 <= best_plan["spent_exalted"] <= 5000.0
    assert len(best_plan["picks"]) >= 8

    # 6. Weapon-swap Sceptre Aura (Malice) + Set 1 main weapon Spirit isolation (青鸟鸟鸟)
    swap_slot = "bili_swap_sceptre"
    shared_pob_service.create_character(
        "Mercenary", "Gemling Legionnaire", level=88, slot=swap_slot
    )
    shared_pob_service.set_gem_links(["Spark 20/20", "Archmage 20/20"], slot=swap_slot)
    shared_pob_service.equip_item(
        "Rarity: RARE\nSwap Sceptre\nOmen Sceptre\nImplicits: 1\n"
        "Grants Skill: Level 18 Malice\n+120 to Spirit",
        target_slot="Weapon 1 Swap",
        slot=swap_slot,
    )
    swap_audit = shared_pob_service.audit_build(swap_slot)
    assert swap_audit.weapon_swap_audit is not None
    assert swap_audit.weapon_swap_audit.alternate_spirit_unreserved > (
        swap_audit.sustainable_pinnacle_stats.spirit_unreserved
    )
    malice_bindings = [b for b in swap_audit.skill_weapon_sets if b.skill_name == "Malice"]
    assert malice_bindings and malice_bindings[0].weapon_set == "Set 2"
    assert "CriticalWeakness" in swap_audit.buff_provenance
    assert any(
        "Malice" in s and "Set 2" in s for s in swap_audit.buff_provenance["CriticalWeakness"]
    )
    assert swap_audit.active_skill_telemetry is not None
    assert len(swap_audit.active_skill_telemetry.parts) >= 1

    # 7. Passive Tree Graph Search & Steiner Multi-Cluster Pathing (Lv 1-90 survival routing)
    tree_plan = shared_pob_service.search_passive_tree(
        "Chaos Resistance", slot=swap_slot, max_path_dist=35, budget_points=25
    )
    assert len(tree_plan.matches) >= 1
    assert tree_plan.points_used <= 25
    assert len(tree_plan.planned_notables) >= 1
