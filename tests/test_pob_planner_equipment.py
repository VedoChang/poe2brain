# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import json

import pytest

from poe2brain.pob import BuildService


def test_planner_item_fields_and_unresolved_slots(build_service: BuildService) -> None:
    boots = {
        "inventory_id": "Boots1",
        "additional_text": (
            "Rarity: RARE\nTest Treads\nStraw Sandals\nImplicits: 0\n+23 to maximum Life"
        ),
    }
    flask = {
        "inventory_id": "Flask1",
        "slot_x": 1,
        "additional_text": "Rarity: NORMAL\nUltimate Mana Flask",
    }
    slot = "planner_test"
    for field in ("items", "inventory_slots"):
        doc = {"name": "Planner round trip", field: [boots, flask]}
        expected = build_service.load_build(json.dumps(doc), level=40, slot=slot)
        assert expected.unresolved_equipment_slots == []
        loaded = build_service.inspect_build(slot)
        assert {(i["slot"], i["baseName"]) for i in loaded["items"]} == {
            ("Boots", "Straw Sandals"),
            ("Flask 2", "Ultimate Mana Flask"),
        }
        for hint in (
            {"inventory_id": "Belt1", "additional_text": "Find a belt with more life"},
            {"inventory_id": "Ring1", "unique_name": "Kalandra's Touch"},
            {**flask, "slot_x": 7},
        ):
            partial = build_service.load_build(
                json.dumps({**doc, field: [boots, hint]}), level=40, slot=slot
            )
            assert partial.unresolved_equipment_slots == [hint["inventory_id"]]
            assert any(hint["inventory_id"] in w for w in partial.import_warnings)
            partial_items = build_service.inspect_build(slot)["items"]
            assert {(i["slot"], i["baseName"]) for i in partial_items} == {
                ("Boots", "Straw Sandals")
            }
            audit = build_service.audit_build(slot)
            assert any(hint["inventory_id"] in w for w in audit.warnings)

        before_err = build_service.load_build(json.dumps(doc), level=40, slot=slot)
        with pytest.raises(RuntimeError, match="cannot be equipped in Weapon 2"):
            build_service.load_build(
                json.dumps({**doc, field: [{**boots, "inventory_id": "Offhand1"}]}), slot=slot
            )
        assert build_service.get_stats(slot) == before_err
