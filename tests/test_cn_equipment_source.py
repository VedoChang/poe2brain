# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import base64
import html
import zlib
from xml.etree import ElementTree as ET

import pytest

from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml
from poe2brain.pob.cn import read_cn_export_code


def build_code(*mods: str, implicits: int = 0) -> str:
    root = ET.Element("PathOfBuilding2")
    items = ET.SubElement(root, "Items")
    ET.SubElement(items, "Item", id="1").text = "\n".join(
        ["Rarity: RARE", "Test Belt", "Double Belt", f"Implicits: {implicits}", *mods]
    )
    item_set = ET.SubElement(items, "ItemSet", id="1")
    ET.SubElement(item_set, "Slot", name="Belt", itemId="1")
    return base64.urlsafe_b64encode(zlib.compress(ET.tostring(root))).decode()


def gear(*rows: str, slot: str = "Belt", rarity: str = "Rare") -> str:
    tip = html.escape("".join(rows), quote=True)
    return f'<img class="item frameType{rarity}" style="grid-area: {slot};" data-bs-title="{tip}">'


LIFE = '<div class="explicitMod">+10 生命上限</div>'
FIRE = '<div class="explicitMod"><a>火焰抗性</a> +33%</div>'
RUNE = '<div class="runeMod">冰霜抗性 +18%</div>'


def test_normalizes_only_independently_corroborated_modifier_and_preserves_tags() -> None:
    code = build_code(
        "{enchant}{rune}Cold Resistance is +18%", "+10 to maximum Life",
        "Fire Resistance is +33%", "Your Maximum Resistances are 80%", "Chaos Resistance is zero",
        implicits=1,
    )
    page = f'<input id="pobCode" value="{code}">' + gear(
        RUNE, LIFE, FIRE, '<div class="explicitMod">你的抗性上限为 80%</div>',
        '<div class="explicitMod">混沌抗性归零</div>', rarity="RunicRare",
    )
    notes = []
    result = read_cn_export_code(page, notes=notes)
    xml = decode_pob2_code_to_xml(result)
    assert "{enchant}{rune}+18% to Cold Resistance" in xml
    assert "+33% to Fire Resistance" in xml
    assert "Your Maximum Resistances are 80%" in xml
    assert "Chaos Resistance is zero" in xml
    assert len(notes) == 1


@pytest.mark.parametrize(
    ("rows", "mods"),
    [
        (gear(LIFE, FIRE, slot="Helmet"), []),
        (gear(LIFE, FIRE, rarity="Unique"), []),
        (gear(FIRE), []),
        (gear(LIFE, FIRE, FIRE), []),
        (gear(LIFE, FIRE), ["Fire Resistance is +33%"]),
        (gear(LIFE, FIRE), ["+33% to Fire Resistance"]),
        (gear(LIFE, FIRE.replace("33", "34")), []),
        (gear(LIFE, FIRE.replace("explicitMod", "implicitMod")), []),
        (gear(LIFE, FIRE) + gear(LIFE, FIRE), []),
    ],
)
def test_unverified_sources_keep_the_exact_share_code(rows: str, mods: list[str]) -> None:
    code = build_code("+10 to maximum Life", "Fire Resistance is +33%", *mods)
    assert read_cn_export_code(f'<input id="pobCode" value="{code}">{rows}') == code
