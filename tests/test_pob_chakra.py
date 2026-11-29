# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from xml.etree import ElementTree as ET

from poe2brain.pob import BuildService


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


def test_chakra_import_uses_pob_rune_effects_and_survives_reopen(
    build_service: BuildService,
) -> None:
    slot = "chakra_reopen"
    native = [
        ("Boots Rune #1", "Farrul's Rune of the Chase"),
        ("Helmet Rune #1", "Saqawal's Rune of Memory"),
        ("Body Armour Rune #1", "Greater Desert Rune"),
        ("Body Armour Rune #2", "Greater Desert Rune"),
        ("Gloves Rune #1", "Rune of Culmination"),
    ]
    empty = build_service.load_build(_build(), slot=slot)
    expected = build_service.load_build(_build(*native), slot=slot)
    assert expected.movement_speed_mod > empty.movement_speed_mod
    loose = [("Chakra", name) for _, name in reversed(native)]
    assert build_service.load_build(_build(*loose), slot=slot) == expected
    saved = build_service.export_build(slot=slot, fmt="xml")
    assert "Rune: Greater Iron Rune" in saved
    assert {
        (s.get("slotName"), s.get("runeName"))
        for s in ET.fromstring(saved).findall("Items/ItemSet/RuneSlot")
    } == set(native)
    assert build_service.load_build(saved, slot=slot) == expected


def test_chakra_import_surfaces_ambiguous_or_overflow_runes_without_aborting(
    build_service: BuildService,
) -> None:
    slot = "chakra_ambiguous"
    occupied = [
        ("Body Armour Rune #1", "Greater Desert Rune"),
        ("Body Armour Rune #2", "Greater Storm Rune"),
        ("Gloves Rune #1", "Rune of Culmination"),
    ]
    expected = build_service.load_build(
        _build(*occupied, ("Helmet Rune #1", "Emergent Instinct")), slot=slot
    )
    assert (
        build_service.load_build(_build(*occupied, ("Chakra", "Emergent Instinct")), slot=slot)
        == expected
    )

    ambiguous = build_service.load_build(_build(("Chakra", "Emergent Instinct")), slot=slot)
    assert any("Emergent Instinct" in w for w in ambiguous.import_warnings)
    audit = build_service.audit_build(slot)
    assert any(
        m.source == "Chakra" and m.line == "Emergent Instinct" for m in audit.unparsed_modifiers
    )

    overflow = build_service.load_build(
        _build(
            ("Chakra", "Farrul's Rune of the Chase"),
            ("Chakra", "Farrul's Rune of the Chase"),
        ),
        slot=slot,
    )
    assert any("Farrul's Rune of the Chase" in w for w in overflow.import_warnings)
