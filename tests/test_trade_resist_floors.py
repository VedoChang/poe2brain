# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from unittest.mock import Mock

from poe2brain.pob import BuildService
from poe2brain.trade.budget_offers import discover_budget_offers
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse


def test_budget_discovery_preserves_only_needed_resistances_on_one_query(
    shared_pob_service: BuildService,
) -> None:
    slot = "resist_floors_test"
    market = Mock(spec=Trade2Client)
    market.search.return_value = TradeSearchResponse(id="test", trade_url="https://example.com")
    bare = shared_pob_service.create_character("Sorceress", "Stormweaver", level=88, slot=slot)
    shared_pob_service.set_gem_links(["Comet 19/20"], include_in_full_dps=False, slot=slot)
    shared_pob_service.equip_item(
        "\n".join(
            [
                "Rarity: RARE",
                "Reserve Loop",
                "Gold Ring",
                "Implicits: 0",
                f"+{61 - int(bare.lightning_resist)}% to Lightning Resistance",
                f"+{90 - int(bare.fire_resist)}% to Fire Resistance",
            ]
        ),
        target_slot="Ring 1",
        slot=slot,
    )
    shared_pob_service.equip_item(
        "\n".join(
            [
                "Rarity: RARE",
                "Rift Pendant",
                "Lunar Amulet",
                "Implicits: 0",
                "+2 to Level of all Spell Skills",
                "+26% to Lightning Resistance",
                "+15% to Fire Resistance",
                "+13% to Chaos Resistance",
            ]
        ),
        target_slot="Amulet",
        slot=slot,
    )
    before = shared_pob_service.inspect_build(slot, include_item_raw=True)
    assert shared_pob_service.slot_resistance_floors("Amulet", build_slot=slot) == {
        "lightning": 14,
        "chaos": 13,
    }
    assert shared_pob_service.inspect_build(slot, include_item_raw=True) == before

    for slots in (["Amulet"], ["Amulet", "Ring 1"]):
        market.search.reset_mock()
        _, source = discover_budget_offers(
            shared_pob_service,
            market,
            slot=slot,
            equip_slots=slots,
            budgets=[10, 100],
            objective="dps",
            league="Forbidden Rites",
        )
        targeted = []
        for call in market.search.call_args_list:
            groups = call.args[0]["query"]["stats"]
            filters = {f["id"]: f["value"]["min"] for g in groups for f in g["filters"]}
            if any(k.startswith("pseudo.pseudo_total_") for k in filters):
                targeted.append(filters)
        if len(slots) == 1:
            assert targeted == [
                {
                    "explicit.stat_124131830": 2,
                    "explicit.stat_2974417149": 10,
                    "pseudo.pseudo_total_lightning_resistance": 14,
                    "pseudo.pseudo_total_chaos_resistance": 13,
                }
            ]
            assert [q["strategy"] for q in source["searches"][0]["queries"]] == [
                "broad",
                "high_impact_affix",
                "resistance_preserving",
            ]
        else:
            assert targeted == []
