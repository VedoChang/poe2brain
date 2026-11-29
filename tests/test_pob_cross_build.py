# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from poe2brain.pob import BuildService, Pob2BridgeError

AMAZON = Path(__file__).resolve().parents[1] / "benchmarks/fixtures/amazon_ice_shot_0_5_5.xml"
JEWEL_SLOT = "Jewel 32763"
HONED_INSTINCTS = 28992


@pytest.fixture(scope="module")
def builds(shared_pob_service: BuildService) -> BuildService:
    shared_pob_service.load_build(AMAZON, slot="player")
    donor = ET.parse(AMAZON)
    emerald = donor.find("Items/Item[@id='2']")
    ring = donor.find("Items/Item[@id='20']")
    gloves = donor.find("Items/Item[@id='9']")
    assert emerald is not None and emerald.text
    assert ring is not None and ring.text
    assert gloves is not None and gloves.text
    emerald.text = emerald.text.replace(
        "15% increased Projectile Damage", "30% increased Projectile Damage"
    )
    ring.text = ring.text.replace("+86 to maximum Life", "+106 to maximum Life")
    gloves.text = re.sub(r"Unique ID: [^\n]+", "Unique ID: " + "a" * 64, gloves.text)
    shared_pob_service.load_build(ET.tostring(donor.getroot(), encoding="unicode"), slot="donor")
    return shared_pob_service


def test_same_named_roll_changes_on_equipment_and_socketed_jewels(builds: BuildService) -> None:
    comparison = builds.compare_slots("player", "donor")
    assert {
        change.equipment_slot: change.change_type
        for change in comparison.equipment_changes
        if change.change_type != "unchanged"
    } == {"Ring 2": "modified", JEWEL_SLOT: "modified"}
    assert comparison.stat_deltas["life"] == 21
    assert comparison.effective_dps_delta == pytest.approx(4862.02, abs=0.05)
    reverse = builds.compare_slots("donor", "player")
    assert reverse.effective_dps_delta == -comparison.effective_dps_delta
    assert reverse.stat_deltas["life"] == -comparison.stat_deltas["life"]


def test_isolated_gear_and_passive_changes_explain_combined_result(builds: BuildService) -> None:
    donor = builds.inspect_build("donor", include_item_raw=True)
    emerald = next(item["raw"] for item in donor["items"] if item["slot"] == JEWEL_SLOT)
    before = builds.get_stats("player")
    combined = builds.what_if(
        slot="player", equip_items={JEWEL_SLOT: emerald}, dealloc_node_ids=[HONED_INSTINCTS]
    )
    builds.clone_slot("player", "passive_only", activate=True)
    passive_only = builds.dealloc_passive_nodes([HONED_INSTINCTS], slot="passive_only")
    contributions = {p.kind: p.effective_dps_delta for p in combined.piece_attributions}
    assert contributions["equipment_slot"] == pytest.approx(4862.02, abs=0.05)
    assert contributions["passive_tree"] == pytest.approx(
        passive_only.effective_dps - before.effective_dps, abs=0.01
    )
    assert combined.interaction_effective_dps_delta == pytest.approx(
        combined.effective_dps_delta - sum(contributions.values()), abs=0.02
    )
    assert combined.interaction_effective_dps_delta == pytest.approx(-216.83, abs=0.05)
    assert combined.rolled_back and builds.get_stats("player") == before
    assert builds.inspect_build("donor", include_item_raw=True) == donor


def test_different_named_equipment_replacement_can_reduce_defence(builds: BuildService) -> None:
    xml = ET.parse(AMAZON)
    ring = xml.find("Items/Item[@id='20']")
    assert ring is not None and ring.text
    ring.text = ring.text.replace("Horror Finger", "Doom Band").replace(
        "+86 to maximum Life", "+20 to maximum Life"
    )
    builds.load_build(ET.tostring(xml.getroot(), encoding="unicode"), slot="weaker")
    diff = builds.compare_slots("player", "weaker")
    ring_change = next(
        change for change in diff.equipment_changes if change.equipment_slot == "Ring 2"
    )
    assert ring_change.change_type == "replaced"
    assert diff.stat_deltas["life"] == -69 and diff.total_ehp_delta < 0


def test_borrow_preserves_corrupted_skill_and_only_applies_to_recipient(
    builds: BuildService,
) -> None:
    builds.clone_slot("player", "recipient")
    player_before = builds.inspect_build("player", include_item_raw=True)
    donor_before = builds.inspect_build("donor", include_item_raw=True)
    result = builds.what_if(
        slot="recipient",
        borrow_from_slot="donor",
        borrow_slots=["Ring 2", JEWEL_SLOT, "Charm 1"],
        borrow_main_skill=True,
        apply=True,
    )
    assert result.applied and not result.rolled_back
    pieces = {p.label: p for p in result.piece_attributions}
    assert pieces["donor:Main Skill Links"].effective_dps_delta == 0.0
    assert pieces["donor:Charm 1"].kind == "equipment_slot"
    assert result.after_stats.effective_dps == pytest.approx(
        donor_before["stats"].effective_dps, abs=0.01
    )
    assert result.after_stats.life == donor_before["stats"].life
    native = ET.fromstring(builds.export_build("recipient", fmt="xml"))
    ice_shot = native.find(".//SkillSet/Skill/Gem[@nameSpec='Ice Shot']")
    assert ice_shot is not None and ice_shot.get("corruptLevel") == "1"
    assert ice_shot.get("corrupted") == "true"
    assert all(
        x.change_type == "unchanged"
        for x in builds.compare_slots("recipient", "donor").equipment_changes
    )
    assert builds.inspect_build("player", include_item_raw=True) == player_before
    assert builds.inspect_build("donor", include_item_raw=True) == donor_before


def test_socket_allocation_activates_borrowed_jewel(builds: BuildService) -> None:
    xml = ET.parse(AMAZON)
    spec = xml.find("Tree/Spec")
    assert spec is not None
    spec.set("nodes", ",".join(n for n in spec.attrib["nodes"].split(",") if n != "32763"))
    sockets = spec.find("Sockets")
    assert sockets is not None
    socket = sockets.find("Socket[@nodeId='32763']")
    assert socket is not None
    sockets.remove(socket)
    builds.load_build(ET.tostring(xml.getroot(), encoding="unicode"), slot="empty_socket")
    inactive = builds.what_if(
        slot="empty_socket", borrow_from_slot="donor", borrow_slots=[JEWEL_SLOT]
    )
    assert inactive.effective_dps_delta == 0
    assert any("Jewel 32763 is unallocated" in warning for warning in inactive.warnings)
    active = builds.what_if(
        slot="empty_socket",
        borrow_from_slot="donor",
        borrow_slots=[JEWEL_SLOT],
        alloc_node_ids=[32763],
    )
    assert all(p.effective_dps_delta == 0.0 for p in active.piece_attributions)
    assert active.effective_dps_delta > 10000
    assert active.interaction_effective_dps_delta == active.effective_dps_delta
    assert all("Jewel 32763 is unallocated" not in w for w in active.warnings)


def test_invalid_socket_item_rolls_back_entire_apply(builds: BuildService) -> None:
    donor = builds.inspect_build("donor", include_item_raw=True)
    player = builds.inspect_build("player", include_item_raw=True)
    ring = next(item["raw"] for item in donor["items"] if item["slot"] == "Ring 2")
    with pytest.raises(Pob2BridgeError, match="does not fit passive socket"):
        builds.what_if(
            slot="player",
            borrow_from_slot="donor",
            borrow_slots=["Ring 2"],
            equip_items={JEWEL_SLOT: ring},
            apply=True,
        )
    state = builds.list_slots()
    assert state["activeSlot"] == "player"
    assert not any(slot["slot"].startswith("__whatif") for slot in state["slots"])
    assert builds.inspect_build("player", include_item_raw=True) == player
    assert builds.inspect_build("donor", include_item_raw=True) == donor
