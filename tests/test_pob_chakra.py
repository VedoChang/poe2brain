# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from xml.etree import ElementTree as ET

import pytest

from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.bridge import Pob2BridgeError


def _build(*bindings: tuple[str, str]) -> str:
    root = ET.fromstring(
        '<PathOfBuilding2><Build level="70" targetVersion="0_1"/>'
        '<Tree activeSpec="1"><Spec treeVersion="0_5" classInternalId="10" '
        'ascendancyInternalId="Monk1" nodes="11495,20437,39552"/></Tree></PathOfBuilding2>'
    )
    items = ET.SubElement(root, "Items")
    ET.SubElement(items, "Item", id="10").text = (
        "Rarity: NORMAL\nDoubled Gauntlets\nSockets: S\nRune: Greater Iron Rune\nImplicits: 0"
    )
    item_set = ET.SubElement(items, "ItemSet", id="1")
    ET.SubElement(item_set, "Slot", name="Gloves", itemId="10")
    for index, (slot, name) in enumerate(bindings, 1):
        if slot == "Chakra":
            ET.SubElement(
                items, "Item", id=str(index)
            ).text = f"Rarity: MAGIC\n{name}\nImplicits: 0"
            ET.SubElement(item_set, "Slot", name=slot, itemId=str(index))
        else:
            ET.SubElement(item_set, "RuneSlot", slotName=slot, runeName=name)
    return ET.tostring(root, encoding="unicode")


def test_chakra_import_uses_pob_rune_effects_and_survives_reopen() -> None:
    native = [
        ("Boots Rune #1", "Farrul's Rune of the Chase"),
        ("Helmet Rune #1", "Saqawal's Rune of Memory"),
        ("Body Armour Rune #1", "Greater Desert Rune"),
        ("Body Armour Rune #2", "Greater Desert Rune"),
        ("Gloves Rune #1", "Rune of Culmination"),
    ]
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        empty = service.load_build(_build())
        expected = service.load_build(_build(*native))
        assert expected.movement_speed_mod > empty.movement_speed_mod
        loose = [("Chakra", name) for _, name in reversed(native)]
        assert service.load_build(_build(*loose)) == expected
        saved = service.export_build(fmt="xml")
        assert "Rune: Greater Iron Rune" in saved
        assert {
            (slot.get("slotName"), slot.get("runeName"))
            for slot in ET.fromstring(saved).findall("Items/ItemSet/RuneSlot")
        } == set(native)
        assert service.load_build(saved) == expected


def test_chakra_import_requires_determinate_effects_and_preserves_previous_slot() -> None:
    occupied = [
        ("Body Armour Rune #1", "Greater Desert Rune"),
        ("Body Armour Rune #2", "Greater Storm Rune"),
        ("Gloves Rune #1", "Rune of Culmination"),
    ]
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        expected = service.load_build(_build(*occupied, ("Helmet Rune #1", "Emergent Instinct")))
        assert service.load_build(_build(*occupied, ("Chakra", "Emergent Instinct"))) == expected
        with pytest.raises(Pob2BridgeError, match="positions are missing"):
            service.load_build(_build(("Chakra", "Emergent Instinct")))
        with pytest.raises(Pob2BridgeError, match="do not fit"):
            service.load_build(
                _build(
                    ("Chakra", "Farrul's Rune of the Chase"),
                    ("Chakra", "Farrul's Rune of the Chase"),
                )
            )
        assert service.get_stats() == expected
