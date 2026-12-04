# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from fractions import Fraction
from xml.etree import ElementTree as ET

import pytest
from pydantic import ValidationError

from poe2brain.pob import BuildService, Pob2BridgeError
from poe2brain.pob.budget import BudgetOffer, plan_budget_upgrades
from poe2brain.trade import budget_offers


def ring(name: str, *mods: str) -> str:
    return "\n".join(["Rarity: RARE", name, "Gold Ring", "Implicits: 0", *mods])


@pytest.fixture(scope="module")
def buyer(shared_pob_service: BuildService) -> BuildService:
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=85, slot="buyer")
    shared_pob_service.set_gem_links(["Spark 1/0"], slot="buyer", label="Spark")
    shared_pob_service.equip_item(
        ring("Ember Band", "+30% to Fire Resistance"), slot="buyer", target_slot="Ring 1"
    )
    shared_pob_service.equip_item(
        ring("Rime Band", "+30% to Cold Resistance"), slot="buyer", target_slot="Ring 2"
    )
    return shared_pob_service


def offer(slot: str, name: str, price: float, *mods: str) -> BudgetOffer:
    return BudgetOffer(slot=slot, listing_id=name, price_exalted=price, item_text=ring(name, *mods))


def test_pair_offsets_resists_and_outperforms_costlier_single_on_actual_gear(
    buyer: BuildService,
) -> None:
    one = offer(
        "Ring 1", "Cold Loop", 0.1, "+30% to Cold Resistance", "30% increased Lightning Damage"
    )
    two = offer(
        "Ring 2", "Fire Loop", 0.2, "+30% to Fire Resistance", "35% increased Lightning Damage"
    )
    two.gold_fee = 12
    two.trade_url = "https://example.org/test-listing"
    two.price_amount = 1
    two.price_currency = "chaos"
    single = offer(
        "Ring 1", "Ember Coil", 0.31, "+30% to Fire Resistance", "45% increased Lightning Damage"
    )
    before = buyer.inspect_build("buyer", include_item_raw=True)
    report = plan_budget_upgrades(
        buyer, slot="buyer", offers=[one, two, single], budgets=[0.31, 0.1, 0.3]
    )
    winner, no_buy, exact = report.plans
    assert [p.listing_id for p in winner.picks] == [one.listing_id, two.listing_id]
    assert winner.picks == exact.picks and winner.spent_exalted == exact.spent_exalted == 0.3
    assert not no_buy.picks and no_buy.spent_exalted == 0 and no_buy.dps_delta == 0
    assert report.combinations_evaluated == 5 and exact.feasible_combinations == 2
    assert report.rejection_counts == {"fire_resistance": 1, "cold_resistance": 1}
    assert winner.picks[1].gold_fee == 12 and winner.picks[1].trade_url == two.trade_url
    assert (winner.picks[1].price_amount, winner.picks[1].price_currency) == (1, "chaos")
    buyer.clone_slot("buyer", "oracle")
    buyer.equip_item(one.item_text, target_slot="Ring 1", slot="oracle")
    pair = buyer.equip_item(two.item_text, target_slot="Ring 2", slot="oracle")
    assert pair == winner.after_stats
    buyer.clone_slot("buyer", "oracle")
    costly = buyer.equip_item(single.item_text, target_slot="Ring 1", slot="oracle")
    assert winner.effective_dps > costly.effective_dps > report.baseline.effective_dps
    assert buyer.inspect_build("buyer", include_item_raw=True) == before


def test_duplicate_listing_cannot_fill_both_rings_and_cheaper_tie_wins(buyer: BuildService) -> None:
    universal = [
        "+30% to Fire Resistance",
        "+30% to Cold Resistance",
        "25% increased Lightning Damage",
    ]
    first = offer("Ring 1", "Listed Once", 2, *universal)
    second = first.model_copy(update={"slot": "Ring 2"})
    dearer = offer("Ring 1", "Listed Dearer", 3, *universal)
    report = plan_budget_upgrades(
        buyer, slot="buyer", offers=[first, first, second, dearer], budgets=[4]
    )
    assert report.offers_received == 4 and report.offers_considered == 3
    assert report.combinations_evaluated == 4
    assert [p.listing_id for p in report.plans[0].picks] == [first.listing_id]
    assert report.plans[0].spent_exalted == 2


def test_budget_shortlist_preserves_each_budget_and_complementary_pair(
    buyer: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(budget_offers, "MAX_BUDGET_COMBINATIONS", 9)
    fire, cold = "+30% to Fire Resistance", "+30% to Cold Resistance"
    groups = [
        [
            offer("Ring 1", "Cheap Ember", 0.05, fire, "8% increased Lightning Damage"),
            offer("Ring 1", "Costly Ember", 0.3, fire, "45% increased Lightning Damage"),
            offer("Ring 1", "Cold Loop", 0.1, cold, "30% increased Lightning Damage"),
            offer("Ring 1", "Loses Fire", 0.05, "160% increased Lightning Damage"),
        ],
        [
            offer("Ring 2", "Cheap Frost", 0.05, cold, "4% increased Lightning Damage"),
            offer("Ring 2", "Fire Loop", 0.2, fire, "35% increased Lightning Damage"),
            offer("Ring 2", "Loses Cold", 0.05, "180% increased Lightning Damage"),
        ],
    ]
    ceiling = Fraction("0.3")
    assert budget_offers._over_combination_limit(groups, ceiling)
    selected = budget_offers._shortlist(buyer, "buyer", groups, [0.05, 0.3], "dps")
    assert not budget_offers._over_combination_limit(selected, ceiling)
    low, high = plan_budget_upgrades(
        buyer, slot="buyer", offers=[o for rows in selected for o in rows], budgets=[0.05, 0.3]
    ).plans
    assert [p.listing_id for p in low.picks] == ["Cheap Ember"]
    assert [p.listing_id for p in high.picks] == ["Cold Loop", "Fire Loop"]
    assert high.spent_exalted == 0.3


def test_budget_shortlists_only_when_affordable_assignments_exceed_limit() -> None:
    groups = [
        [offer(slot, f"{slot}-{i}", 0.2, "+1 to maximum Life") for i in range(20)]
        for slot in ("Ring 1", "Ring 2")
    ]
    assert not budget_offers._over_combination_limit(groups, Fraction("0.3"))
    assert budget_offers._over_combination_limit(groups, Fraction("0.4"))


def test_defence_objective_can_choose_life_over_damage(buyer: BuildService) -> None:
    wards = offer("Ring 1", "Warding Band", 4, "+30% to Fire Resistance", "+80 to maximum Life")
    spell = offer(
        "Ring 1", "Storm Band", 3, "+30% to Fire Resistance", "25% increased Lightning Damage"
    )
    dps = plan_budget_upgrades(buyer, slot="buyer", offers=[wards, spell], budgets=[4]).plans[0]
    defence = plan_budget_upgrades(
        buyer, slot="buyer", offers=[wards, spell], budgets=[4], objective="defence"
    ).plans[0]
    assert dps.picks[0].listing_id == spell.listing_id
    assert defence.picks[0].listing_id == wards.listing_id
    assert defence.ehp_delta > 0 and dps.dps_delta > 0


def test_equal_damage_and_cost_favor_the_safer_item(buyer: BuildService) -> None:
    mods = ["+30% to Fire Resistance", "25% increased Lightning Damage"]
    plain = offer("Ring 1", "First Band", 2, *mods)
    sturdy = offer("Ring 1", "Second Band", 2, *mods, "+80 to maximum Life")
    plan = plan_budget_upgrades(buyer, slot="buyer", offers=[plain, sturdy], budgets=[2]).plans[0]
    assert [pick.listing_id for pick in plan.picks] == [sturdy.listing_id]


def test_bad_level_slot_and_nonupgrade_leave_baseline(buyer: BuildService) -> None:
    native_level = BudgetOffer(
        slot="Ring 1",
        listing_id="level",
        price_exalted=1,
        item_text=(
            "Rarity: RARE\nFuture Band\nGold Ring\nLevelReq: 99\n"
            "Implicits: 0\n100% increased Lightning Damage"
        ),
    )
    listed_level = offer("Ring 1", "Listed Future", 1, "100% increased Lightning Damage")
    listed_level.required_level = 99
    wrong = offer("Helmet", "Impossible Ring", 1, "100% increased Lightning Damage")
    locked = offer("Ring 3", "Locked Ring", 1, "+150 to maximum Life")
    flat = offer("Ring 1", "Another Ember", 1, "+30% to Fire Resistance")
    report = plan_budget_upgrades(
        buyer, slot="buyer", offers=[native_level, listed_level, wrong, locked, flat], budgets=[1]
    )
    assert report.rejection_counts == {
        "level_requirement": 2,
        "incompatible_slot": 1,
        "inactive_slot": 1,
    }
    assert not report.plans[0].picks
    assert report.plans[0].after_stats == buyer.get_stats(slot="buyer")


def test_replacing_weapon_cannot_switch_main_skill_even_if_both_objectives_gain(
    buyer: BuildService,
) -> None:
    buyer.clone_slot("buyer", "siphon")
    wand = (
        "Rarity: RARE\nSiphon Branch\nSiphoning Wand\nLevelReq: 5\nImplicits: 1\n"
        "Grants Skill: Level 1 Power Siphon\n+20 to Intelligence"
    )
    buyer.equip_item(wand, target_slot="Weapon 1", slot="siphon")
    xml = ET.fromstring(buyer.export_build("siphon", fmt="xml"))
    group = next(
        i
        for i, group in enumerate(xml.findall("Skills/SkillSet/Skill"), 1)
        if "Siphon Branch" in group.get("source", "")
    )
    xml.find("Build").set("mainSocketGroup", str(group))
    before = buyer.load_build(ET.tostring(xml, encoding="unicode"), slot="siphon")
    assert before.main_skill == "Power Siphon"
    replacement = BudgetOffer(
        slot="Weapon 1",
        listing_id="other-wand",
        price_exalted=1,
        item_text=(
            "Rarity: RARE\nOther Branch\nAttuned Wand\nImplicits: 0\n"
            "180% increased Spell Damage\n+250 to maximum Life"
        ),
    )
    buyer.clone_slot("siphon", "other-wand")
    after = buyer.equip_item(replacement.item_text, target_slot="Weapon 1", slot="other-wand")
    assert after.main_skill == "Spark"
    assert after.effective_dps > before.effective_dps and after.total_ehp > before.total_ehp
    for objective in ("dps", "defence"):
        report = plan_budget_upgrades(
            buyer, slot="siphon", offers=[replacement], budgets=[1], objective=objective
        )
        assert report.rejection_counts == {"main_skill": 1}
        assert not report.plans[0].picks


@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan")])
def test_invalid_currency_is_rejected_before_entering_pob(
    buyer: BuildService, value: float
) -> None:
    with pytest.raises(ValidationError):
        offer("Ring 1", "Bad", value, "+1 to maximum Life")
    with pytest.raises(ValueError, match="finite"):
        plan_budget_upgrades(buyer, slot="buyer", offers=[], budgets=[value])


def test_failed_calculation_keeps_source_and_removes_scratch(
    buyer: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = buyer.inspect_build("buyer", include_item_raw=True)
    buyer.clone_slot("buyer", "previously-active", activate=True)
    original = buyer.bridge.call

    def fail(method, params=None, **kwargs):
        if method == "measure_budget_combination":
            raise Pob2BridgeError("interrupted calculation")
        return original(method, params, **kwargs)

    monkeypatch.setattr(buyer.bridge, "call", fail)
    with pytest.raises(Pob2BridgeError, match="interrupted"):
        plan_budget_upgrades(
            buyer,
            slot="buyer",
            offers=[offer("Ring 2", "Offer", 1, "+1 to maximum Life")],
            budgets=[1],
        )
    assert buyer.list_slots()["activeSlot"] == "previously-active"
    assert buyer.inspect_build("buyer", include_item_raw=True) == before
    assert not any(s["slot"].startswith("__budget_") for s in buyer.list_slots()["slots"])


def test_resource_cost_spirit_and_attribute_deficits_use_final_equipment(
    buyer: BuildService,
) -> None:
    buyer.create_character("Sorceress", "Stormweaver", level=12, slot="reservers")
    buyer.set_gem_links(["Spark 20/0"], slot="reservers")
    for gem in ["Arctic Armour 1/0", "Archmage 1/0"]:
        buyer.set_gem_links([gem], slot="reservers", set_main=False, include_in_full_dps=False)

    def resource_ring(name, *mods):
        return BudgetOffer(
            slot="Ring 1",
            listing_id=name,
            price_exalted=1,
            item_text=ring(name, *mods).replace("Gold Ring", "Iron Ring"),
        )

    mana, spirit, attr = "+200 to maximum Mana", "+80 to Spirit", "+120 to Intelligence"
    baseline = resource_ring("Sources", mana, spirit, attr)
    buyer.equip_item(baseline.item_text, slot="reservers", target_slot="Ring 1")
    proposals = [
        resource_ring("Too expensive to cast", spirit, attr, "1000% increased Mana Cost of Skills"),
        resource_ring("Too little Spirit", mana, attr),
        resource_ring("Worse Intelligence deficit", mana, spirit),
    ]
    report = plan_budget_upgrades(buyer, slot="reservers", offers=proposals, budgets=[1])
    assert report.baseline.mana_payable and report.baseline.spirit_unreserved == 50
    assert report.baseline.req_int > report.baseline.int_total
    assert report.rejection_counts == {
        "mana_cost": 1,
        "spirit_requirement": 1,
        "attribute_requirement": 1,
    }
    assert report.plans[0].feasible_combinations == 1 and not report.plans[0].picks


def test_effective_resistance_caps_chaos_and_ehp_floors(buyer: BuildService) -> None:
    buyer.clone_slot("buyer", "capped")
    base = ring(
        "Protected Loop",
        "+180% to Fire Resistance",
        "+30% to Chaos Resistance",
        "+80 to maximum Life",
    )
    buyer.equip_item(base, slot="capped", target_slot="Ring 1")
    gained = "30% increased Lightning Damage"
    equivalent = offer(
        "Ring 1",
        "Less Overcap",
        1,
        "+150% to Fire Resistance",
        "+30% to Chaos Resistance",
        "+80 to maximum Life",
        gained,
    )
    lost_chaos = offer(
        "Ring 1", "Less Chaos", 1, "+150% to Fire Resistance", "+150 to maximum Life", gained
    )
    lost_life = offer(
        "Ring 1", "Less EHP", 1, "+150% to Fire Resistance", "+30% to Chaos Resistance", gained
    )
    report = plan_budget_upgrades(
        buyer, slot="capped", offers=[lost_chaos, lost_life, equivalent], budgets=[1]
    )
    assert report.rejection_counts == {"chaos_resistance": 1, "total_ehp": 1}
    assert [pick.listing_id for pick in report.plans[0].picks] == [equivalent.listing_id]
    assert report.baseline.fire_resist == report.plans[0].after_stats.fire_resist == 75


def test_budget_limits_reject_instead_of_truncating(buyer: BuildService) -> None:
    slots = ["Ring 1", "Ring 2", "Boots", "Gloves"]
    many = [
        offer(slot, f"offer-{slot}-{index}", 1, "+5 to maximum Life")
        for slot in slots
        for index in range(4)
    ]
    with pytest.raises(ValueError, match="256"):
        plan_budget_upgrades(buyer, slot="buyer", offers=many, budgets=[10])
    eleven_slots = [
        "Weapon 1",
        "Weapon 2",
        "Helmet",
        "Body Armour",
        "Gloves",
        "Boots",
        "Amulet",
        "Ring 1",
        "Ring 2",
        "Belt",
        "Flask 1",
    ]
    with pytest.raises(ValueError, match="at most 10"):
        plan_budget_upgrades(
            buyer,
            slot="buyer",
            offers=[offer(s, f"eleven-{s}", 1, "+5 to maximum Life") for s in eleven_slots],
            budgets=[20],
        )
    empty = plan_budget_upgrades(buyer, slot="buyer", offers=many, budgets=[0.5])
    assert (
        empty.combinations_evaluated == 1
        and empty.offers_considered == 0
        and empty.offers_received == len(many)
    )
    assert empty.plans[0].feasible_combinations == 1 and not empty.plans[0].picks
    assert empty.plans[0].total_gold_fee == 0


def test_budget_plan_total_gold_fee_and_unresolved_slot_warning(buyer: BuildService) -> None:
    import json

    one = offer(
        "Ring 1", "Gold Fee Cold", 0.1, "+30% to Cold Resistance", "30% increased Lightning Damage"
    )
    one.gold_fee = 1250
    two = offer(
        "Ring 2", "Gold Fee Fire", 0.2, "+30% to Fire Resistance", "35% increased Lightning Damage"
    )
    two.gold_fee = 2400
    report = plan_budget_upgrades(buyer, slot="buyer", offers=[one, two], budgets=[0.3])
    assert report.plans[0].total_gold_fee == 3650
    assert report.warnings == []

    partial_doc = {
        "name": "Partial Budget Test",
        "items": [
            {
                "inventory_id": "Boots1",
                "additional_text": (
                    "Rarity: RARE\nTest Treads\nStraw Sandals\nImplicits: 0\n+23 to maximum Life"
                ),
            },
            {"inventory_id": "Belt1", "additional_text": "Placeholder belt note"},
        ],
    }
    buyer.load_build(json.dumps(partial_doc), level=40, slot="partial_budget")
    partial_rep = plan_budget_upgrades(buyer, slot="partial_budget", offers=[], budgets=[10])
    assert partial_rep.baseline.unresolved_equipment_slots == ["Belt1"]
    assert any("Belt1" in w for w in partial_rep.warnings)
