# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import json

import pytest

from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.service import IncompletePlannerEquipment


def test_planner_item_fields_and_incomplete_reload() -> None:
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
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as svc:
        for field in ("items", "inventory_slots"):
            doc = {"name": "Planner round trip", field: [boots, flask]}
            expected = svc.load_build(json.dumps(doc), level=40)
            loaded = svc.inspect_build()
            assert {(i["slot"], i["baseName"]) for i in loaded["items"]} == {
                ("Boots", "Straw Sandals"),
                ("Flask 2", "Ultimate Mana Flask"),
            }
            for hint in (
                {"inventory_id": "Belt1", "additional_text": "Find a belt with more life"},
                {"inventory_id": "Ring1", "unique_name": "Kalandra's Touch"},
                {**flask, "slot_x": 7},
            ):
                with pytest.raises(IncompletePlannerEquipment) as exc:
                    svc.load_build(json.dumps({**doc, field: [boots, hint]}))
                assert exc.value.slots == [hint["inventory_id"]]
                saved = svc.inspect_build()
                assert saved["stats"] == expected
                assert saved["rev"] == loaded["rev"]
            with pytest.raises(RuntimeError, match="cannot be equipped in Weapon 2"):
                svc.load_build(json.dumps({**doc, field: [{**boots, "inventory_id": "Offhand1"}]}))
            assert svc.get_stats() == expected
