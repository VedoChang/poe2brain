# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2DB CN character export HTML parser and equipment modifier reconciliation."""

from __future__ import annotations

import base64
import re
import zlib
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit
from xml.etree import ElementTree

from poe2brain.config import CN_IMPORT_HELP
from poe2brain.i18n import (
    canonical_item_modifier,
    contains_cjk,
    normalize_multiline_modifiers,
)


def cn_export_name(url: str) -> str | None:
    target = urlsplit(url)
    if target.hostname in {"wegame.com.cn", "www.wegame.com.cn"}:
        raise ValueError(CN_IMPORT_HELP)
    if (
        target.hostname in {"poe2db.tw", "www.poe2db.tw"}
        and target.path.rstrip("/") == "/cn/qq_build"
    ):
        name = parse_qs(target.query).get("name")
        if not name:
            raise ValueError(CN_IMPORT_HELP)
        return name[0]
    return None


def cn_export_url(name: str) -> str:
    return "https://poe2db.tw/cn/qq_build?" + urlencode({"name": name})


class _ItemTooltip(HTMLParser):
    def __init__(self, rarity: str) -> None:
        super().__init__()
        self.rarity = rarity
        self.modifiers: dict[bool, list[str]] = {True: [], False: []}
        self.group = ""
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "div":
            css = dict(attrs).get("class") or ""
            if css.endswith("Mod"):
                self.group = css.removesuffix("Mod")
                self.parts.clear()

    def handle_data(self, data: str) -> None:
        if self.group:
            self.parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self.group:
            text = canonical_item_modifier(" ".join("".join(self.parts).split()))
            if text:
                self.modifiers[self.group in {"implicit", "enchant", "rune"}].append(text)
            self.group = ""


# The character page uses GGG inventory keys; PoB names hands and weapon sets separately.
_EXPORT_SLOTS = {
    "Weapon": "Weapon 1",
    "Offhand": "Weapon 2",
    "Weapon2": "Weapon 1 Swap",
    "Offhand2": "Weapon 2 Swap",
    "Ring": "Ring 1",
    "Helm": "Helmet",
    "BodyArmour": "Body Armour",
}
_SET_RESIST = re.compile(r"(?P<stat>\w+ Resistance) is (?P<roll>[+-]?\d+)%")


def unverified_item_resistances(modifiers: list[dict[str, str]]) -> set[str]:
    elements = {
        match["stat"].removesuffix(" Resistance")
        for mod in modifiers
        if mod.get("item_name") and (match := _SET_RESIST.fullmatch(mod["line"].strip()))
    }
    if "Elemental" in elements:
        elements.update(("Fire", "Cold", "Lightning"))
    return elements


class _ExportPage(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.code = ""
        self.gear: dict[str, list[_ItemTooltip]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "input":
            if attr.get("id") == "pobCode":
                self.code = attr.get("value") or ""
        elif tag == "img" and "item" in (attr.get("class") or "").split():
            rarity = re.search(
                r"\bframeType(?:[A-Z][a-z]+)*?(Normal|Magic|Rare|Unique|Relic)\b",
                attr["class"] or "",
            )
            area = re.search(r"(?:^|;)\s*grid-area:\s*([\w]+)", attr.get("style") or "")
            title = attr.get("data-bs-title")
            if area and rarity and title:
                slot = _EXPORT_SLOTS.get(area[1]) or re.sub(
                    r"^(Ring|Flask|Charm)(\d+)$", r"\1 \2", area[1]
                )
                tooltip = _ItemTooltip(rarity[1].upper())
                tooltip.feed(title)
                self.gear.setdefault(slot, []).append(tooltip)


def _reconcile_item_resists(raw: str, tooltip: _ItemTooltip) -> str:
    lines = raw.splitlines(keepends=True)
    if not lines or lines[0].strip() != f"Rarity: {tooltip.rarity}":
        return raw
    for index, line in enumerate(lines):
        marker = re.fullmatch(r"Implicits: (\d+)", line.strip())
        if marker:
            first_mod = index + 1
            implicit_end = first_mod + int(marker[1])
            break
    else:
        return raw
    if implicit_end > len(lines):
        return raw
    bodies = [re.sub(r"^(?:\{[^}]+\})+", "", line.strip()) for line in lines]
    source_lines = set(tooltip.modifiers[True] + tooltip.modifiers[False])
    if not source_lines.intersection(bodies[first_mod:]):
        return raw
    for indices, source in (
        (range(first_mod, implicit_end), tooltip.modifiers[True]),
        (range(implicit_end, len(lines)), tooltip.modifiers[False]),
    ):
        candidates: dict[str, list[int]] = {}
        seen = Counter(bodies[index] for index in indices)
        for index in indices:
            match = _SET_RESIST.fullmatch(bodies[index])
            if match:
                additive = f"{match['roll']}% to {match['stat']}"
                candidates.setdefault(additive, []).append(index)
        source_counts = Counter(source)
        for additive, entries in candidates.items():
            # Every occurrence must have its own same-slot additive line in the source.
            if source_counts[additive] == seen[additive] + len(entries):
                for index in entries:
                    lines[index] = lines[index].replace(bodies[index], additive)
    return "".join(lines)


def _reconcile_equipment(code: str, gear: dict[str, list[_ItemTooltip]]) -> str:
    from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml

    xml = decode_pob2_code_to_xml(code)
    if not re.search(r"Resistance is [+-]?\d+%", xml):
        return code
    root = ElementTree.fromstring(xml)
    items = root.find("Items")
    if items is None:
        return code
    sets = items.findall("ItemSet")
    active = items.get("activeItemSet", "1")
    item_set = next((s for s in sets if s.get("id") == active), None) if sets else items
    if item_set is None:
        return code
    slots = item_set.findall("Slot")
    slot_counts = Counter(s.get("name") for s in slots if s.get("itemId", "0") != "0")
    item_counts = Counter(s.get("itemId") for s in slots)
    records = {item.get("id"): item for item in items.findall("Item")}
    changed = False
    for slot in slots:
        name = slot.get("name", "")
        hints = gear.get(name, [])
        item = records.get(slot.get("itemId"))
        if (
            item is None
            or not item.text
            or slot_counts[name] != 1
            or item_counts[item.get("id")] != 1
            or len(hints) != 1
        ):
            continue
        repaired = _reconcile_item_resists(item.text, hints[0])
        if repaired != item.text:
            item.text = repaired
            changed = True
    if changed:
        return base64.urlsafe_b64encode(zlib.compress(ElementTree.tostring(root, "utf-8"))).decode()
    return code


def read_cn_export_code(html: str, *, notes: list[str] | None = None) -> str:
    page = _ExportPage()
    page.feed(html)
    if not page.code:
        raise ValueError(f"此角色页没有可导入的 PoB Code。{CN_IMPORT_HELP}")
    code = _reconcile_equipment(page.code, page.gear) if page.gear else page.code
    if code != page.code and notes is not None:
        notes.append("已按同页装备词缀核对并修正国服导出的抗性加成。")
    return code


_ITEMS_SECTION_RE = re.compile(r"<Items\b.*?</Items>", re.DOTALL)


def normalize_export_item_modifiers(xml: str) -> str:
    """Translate recognized modifiers in PoB item records."""
    items_match = _ITEMS_SECTION_RE.search(xml)
    if not items_match or not contains_cjk(items_match.group(0)):
        return xml
    root = ElementTree.fromstring(xml)
    changed = False
    for item in root.findall("Items/Item"):
        raw = item.text or ""
        if not contains_cjk(raw):
            continue
        lines = raw.splitlines(keepends=True)
        for index, line in enumerate(lines):
            if line.strip().startswith("Implicits:"):
                mods = "".join(lines[index + 1 :])
                fixed = normalize_multiline_modifiers(mods)
                if fixed != mods:
                    item.text = "".join(lines[: index + 1]) + fixed
                    changed = True
                break
    return ElementTree.tostring(root, encoding="unicode") if changed else xml
