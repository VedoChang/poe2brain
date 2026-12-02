# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import shutil
from pathlib import Path
from xml.etree import ElementTree as ET

from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.bridge import BRIDGE_LUA_PATH


def test_named_slots_keep_independent_attribute_choices_after_reload(tmp_path: Path) -> None:
    xml = (
        '<PathOfBuilding2><Build level="90" targetVersion="0_1"/>'
        '<Tree activeSpec="1"><Spec treeVersion="0_5" classInternalId="2" '
        'ascendancyInternalId="Ranger1" nodes="13828,1140"><Overrides>'
        '<AttributeOverride strNodes="" dexNodes="1140" intNodes=""/>'
        "</Overrides></Spec></Tree></PathOfBuilding2>"
    )
    shutil.copytree(BRIDGE_LUA_PATH.parent / "modules", tmp_path / "modules")
    probe = tmp_path / "attribute_template.lua"
    probe.write_text(
        BRIDGE_LUA_PATH.read_text(encoding="utf-8").replace(
            "ctx.runRpcLoop()",
            """ctx.methods.attribute_template_keys = function()
    local keys = {}
    for key in pairs(ctx.build.spec.tree.nodes[1140].modList) do
        keys[#keys + 1] = tostring(key)
    end
    table.sort(keys)
    return { keys = keys }
end
ctx.runRpcLoop()""",
            1,
        ),
        encoding="utf-8",
    )
    bridge = Pob2Bridge(use_daemon=False, bridge_lua_path=probe)
    with BuildService(bridge=bridge, owns_bridge=True) as service:
        original_keys = bridge.call("attribute_template_keys")
        dexterity = service.load_build(xml, slot="dexterity")
        strength = service.load_build(
            xml.replace('strNodes="" dexNodes="1140"', 'strNodes="1140" dexNodes=""'),
            slot="strength",
        )
        assert dexterity.dex_total - strength.dex_total == 5
        assert strength.str_total - dexterity.str_total == 5
        for _ in range(3):
            for slot, key, stats in [
                ("dexterity", "dexNodes", dexterity),
                ("strength", "strNodes", strength),
            ]:
                assert service.get_stats(slot=slot) == stats
                saved = ET.fromstring(service.export_build(slot=slot, fmt="xml"))
                choices = saved.find("Tree/Spec/Overrides/AttributeOverride")
                assert choices is not None
                assert {name: ids for name, ids in choices.attrib.items() if ids} == {key: "1140"}
        assert bridge.call("attribute_template_keys") == original_keys
