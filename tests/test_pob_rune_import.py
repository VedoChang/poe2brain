# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from xml.etree import ElementTree as ET

from poe2brain.pob import BuildService


def test_granted_skill_in_socket_list_preserves_named_runes_across_saves(
    shared_pob_service: BuildService,
) -> None:
    def character(sockets: str, rune_lines: str, damage: int) -> str:
        return f"""<PathOfBuilding2>
<Build level="80" targetVersion="0_1" mainSocketGroup="1"/>
<Skills><SkillSet id="1"><Skill enabled="true">
<Gem nameSpec="Spark" level="16" quality="0" enabled="true"/>
</Skill></SkillSet></Skills>
<Items><Item id="1">Rarity: RARE
Test Wand
Attuned Wand
Sockets: {sockets}
{rune_lines}
Implicits: 1
{{enchant}}{{rune}}{damage}% increased Spell Damage
200% increased effect of Socketed Runes</Item>
<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items>
</PathOfBuilding2>"""

    slot = "rune_import_test"
    runes = "Rune: Perfect Iron Rune\nRune: Perfect Iron Rune\nRune: None"
    expected = shared_pob_service.load_build(character("S S S", runes, 210), slot=slot)
    assert expected.effective_dps > 0
    for skill, damage in (("Sigil of Power", 210), ("Spellslinger", 630)):
        received = character("S S S S", runes + f"\nRune: {skill}", damage)
        loaded_dps = shared_pob_service.load_build(received, slot=slot).effective_dps
        assert loaded_dps == expected.effective_dps
        for _ in range(2):
            xml = shared_pob_service.export_build(slot=slot, fmt="xml")
            item = ET.fromstring(xml).findtext("Items/Item")
            assert item and "Sockets: S S S\n" in item and runes in item
            assert skill not in item
            assert "{rune}210% increased Spell Damage" in item
            reloaded_dps = shared_pob_service.load_build(xml, slot=slot).effective_dps
            assert reloaded_dps == expected.effective_dps
    unknown = character(
        "S S S S S S S", runes + "\nRune: None" * 3 + "\nRune: Unknown Augment", 210
    )
    first = shared_pob_service.load_build(unknown, slot=slot)
    for _ in range(2):
        xml = shared_pob_service.export_build(slot=slot, fmt="xml")
        item = ET.fromstring(xml).findtext("Items/Item")
        assert item and "Rune: Unknown Augment" in item
        assert "{rune}210% increased Spell Damage" in item
        assert shared_pob_service.load_build(xml, slot=slot).effective_dps == first.effective_dps
