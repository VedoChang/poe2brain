# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from xml.etree import ElementTree as ET

from poe2brain.pob import BuildService


def test_bind_imported_supports_to_actual_item_and_passive_grants(
    build_service: BuildService,
) -> None:
    def character(skill: str, spec: str = "", items: str = "", sets: str = "") -> str:
        return f"""<PathOfBuilding2>
<Build level="69" targetVersion="0_1" mainSocketGroup="1"/>
<Skills><SkillSet id="1"><Skill enabled="true" label="Linked group" {sets}>
<Gem nameSpec="{skill}" level="21" quality="0" enabled="true"/>
<Gem nameSpec="Magnified Area II" level="1" quality="0" enabled="true"/>
</Skill></SkillSet></Skills>{spec}{items}</PathOfBuilding2>"""

    def equipment(slots: list[str]) -> str:
        items, assignments = [], []
        for index, slot in enumerate(slots, 1):
            items.append(
                f'<Item id="{index}">Rarity: RARE\nArc Wand\nAttuned Wand\nImplicits: 0\n'
                "Grants Skill: Level 17 Lightning Bolt</Item>"
            )
            assignments.append(f'<Slot name="{slot}" itemId="{index}"/>')
        return f'<Items>{"".join(items)}<ItemSet id="1">{"".join(assignments)}</ItemSet></Items>'

    spec = (
        '<Tree><Spec treeVersion="0_5" classInternalId="10" ascendancyInternalId="Monk1" '
        'nodes="11495,34081,19370"/></Tree>'
    )
    slot = "granted_skill_test"
    for skill, source, xml in (
        ("Hollow Focus", "Tree:19370", character("Hollow Focus", spec=spec)),
        (
            "Lightning Bolt",
            "Item:1:",
            character("Lightning Bolt", items=equipment(["Weapon 1"])),
        ),
    ):
        imported = build_service.load_build(xml, slot=slot)
        saved = build_service.export_build(slot=slot, fmt="xml")
        matches = [
            group
            for group in ET.fromstring(saved).findall("Skills/SkillSet/Skill")
            if group.find("Gem").get("nameSpec") == skill
        ]
        assert len(matches) == 1
        assert matches[0].get("source").startswith(source)
        assert matches[0].get("label") == "Linked group"
        assert [gem.get("nameSpec") for gem in matches[0]] == [skill, "Magnified Area II"]
        assert matches[0].find("Gem").get("level") != "21"
        assert imported.main_skill == skill and imported.calculated_skill_group == 1
        assert build_service.load_build(saved, slot=slot) == imported

    two_wands = equipment(["Weapon 1", "Weapon 1 Swap"])
    ambiguous = build_service.load_build(character("Lightning Bolt", items=two_wands), slot=slot)
    assert any("Lightning Bolt" in w for w in ambiguous.import_warnings)

    build_service.load_build(
        character("Lightning Bolt", items=two_wands, sets='set2="false"'), slot=slot
    )
    groups = ET.fromstring(build_service.export_build(slot=slot, fmt="xml")).findall(
        "Skills/SkillSet/Skill"
    )
    lightning = {
        g.get("slot"): g for g in groups if g.find("Gem").get("nameSpec") == "Lightning Bolt"
    }
    assert len(lightning["Weapon 1"].findall("Gem")) == 2
    assert len(lightning["Weapon 1 Swap"].findall("Gem")) == 1

    amulet = (
        '<Items><Item id="1">Rarity: RARE\nTest Amulet\nJade Amulet\nImplicits: 0\n'
        'Grants Skill: Level 20 Archmage</Item><ItemSet id="1">'
        '<Slot name="Amulet" itemId="1"/></ItemSet></Items>'
    )
    loaded_arch = build_service.load_build(character("Archmage", items=amulet), slot=slot)
    assert any("Archmage" in w and "Spirit" in w for w in loaded_arch.import_warnings)
    arch_audit = build_service.audit_build(slot)
    assert "ambiguous_granted_skills" in arch_audit.warning_codes
    groups = ET.fromstring(build_service.export_build(slot=slot, fmt="xml")).findall(
        "Skills/SkillSet/Skill"
    )
    archmages = [g for g in groups if g.find("Gem").get("nameSpec") == "Archmage"]
    assert len(archmages) == 2
    assert {g.get("slot") for g in archmages} == {None, "Amulet"}
