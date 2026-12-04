# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import base64
import gzip
import json
import math
import os
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from poe2brain.http import GGGRateLimiter, Poe2HttpClient
from poe2brain.models.common import SaleType
from poe2brain.pob import BuildService, Pob2Bridge, Pob2SocketDaemon
from poe2brain.pob.bridge import Pob2BridgeError, _close_live_bridges
from poe2brain.trade.economy import EconomyService

BASELINE_WAND = """Rarity: RARE
Storm Spire
Attuned Wand
Implicits: 0
55% increased Spell Damage
45% increased Lightning Damage
+2 to Level of all Lightning Spell Skills
+80 to maximum Mana
20% increased Cast Speed"""

BASELINE_CHEST = """Rarity: RARE
Glyph Wrap
Hexer's Robe
Implicits: 0
+180 to maximum Energy Shield
60% increased Energy Shield
+50 to Spirit
+42% to Fire Resistance
+40% to Cold Resistance
+38% to Lightning Resistance"""

BASELINE_FOCUS = """Rarity: RARE
Mind Ward
Hallowed Focus
Implicits: 0
+95 to maximum Energy Shield
45% increased Spell Damage
+1 to Level of all Spell Skills
+25% to Chaos Resistance"""

BASELINE_BOOTS = """Rarity: RARE
Wind Stride
Straw Sandals
Implicits: 0
+80 to Evasion Rating
25% increased Movement Speed
+35% to Fire Resistance
+35% to Cold Resistance
+40% to Lightning Resistance"""


@pytest.fixture(scope="module")
def build_service() -> Iterator[BuildService]:
    svc = BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True)
    try:
        svc.create_character(
            "Sorceress",
            "Stormweaver",
            level=85,
            slot="main",
            name="Stormweaver Spark",
        )
        svc.set_gem_links(
            ["Spark 20/20", "Rapid Casting", "Controlled Destruction"],
            slot="main",
            label="Main Spark",
            include_in_full_dps=True,
            set_main=True,
        )
        svc.set_gem_links(
            ["Archmage 20/20"],
            slot="main",
            label="Archmage",
            include_in_full_dps=False,
            set_main=False,
        )
        svc.equip_item(BASELINE_WAND, target_slot="Weapon 1", slot="main")
        svc.equip_item(BASELINE_FOCUS, target_slot="Weapon 2", slot="main")
        svc.equip_item(BASELINE_CHEST, target_slot="Body Armour", slot="main")
        svc.equip_item(BASELINE_BOOTS, target_slot="Boots", slot="main")

        near = svc.search_passive_nodes("", limit=12, slot="main")
        starter_ids = [
            int(n["id"])
            for n in near
            if not n.get("allocated") and isinstance(n.get("pathDist"), int) and n["pathDist"] <= 3
        ]
        assert len(starter_ids) >= 2
        svc.alloc_passive_nodes(starter_ids[:3], slot="main")
        yield svc
    finally:
        svc.close()


def test_compact_code_and_failed_import_preserve_slot() -> None:
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as build_service:
        notes = "".join(f"Target {n}\n" for n in range(45))
        xml = (
            '<PathOfBuilding2><Build level="88" targetVersion="0_1" mainSocketGroup="1"/>'
            '<Tree activeSpec="1"><Spec treeVersion="0_5" classInternalId="2" '
            'ascendancyInternalId="Ranger1" nodes=""/></Tree>'
            f"<Notes>{notes}</Notes></PathOfBuilding2>"
        )
        code = base64.urlsafe_b64encode(zlib.compress(xml.encode())).decode()
        assert 255 < len(code) < 512
        before = build_service.load_build(code, slot="复核")
        assert before.level == 88
        with pytest.raises(RuntimeError, match="Could not load PoB2 build"):
            build_service.load_build(
                '<PathOfBuilding2><Build level="99"/></PathOfBuilding2>', slot="复核"
            )
        assert build_service.get_stats(slot="复核") == before


def test_bridge_lifecycle_and_crash_recovery() -> None:
    with Pob2Bridge(use_daemon=False) as bridge:
        ping = bridge.ping()
        assert ping["ok"] is True
        assert ping["treeVersion"] == "0_5"
        assert bridge.is_running is True

        batch = bridge.call_batch(
            [
                {"method": "ping", "params": {}},
                {"method": "list_slots", "params": {}},
                {"method": "nonexistent_method", "params": {}},
            ]
        )
        assert len(batch) == 3
        assert batch[0]["ok"] is True
        assert batch[1]["ok"] is True
        assert batch[2]["ok"] is False

        # Simulate unexpected LuaJIT child death and verify transparent recovery
        assert bridge._proc is not None
        bridge._proc.kill()
        bridge._proc.wait(timeout=3.0)
        recovered = bridge.ping()
        assert recovered["ok"] is True
        assert bridge.is_running is True

    assert bridge.is_running is False


def test_bridge_atexit_cleanup_and_socket_daemon_reuse() -> None:
    def _is_pid_alive(pid: int) -> bool:
        if os.name == "nt":
            import ctypes

            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong(0)
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    # 1. Unclosed direct Pob2Bridge is cleaned up by _close_live_bridges()
    leaky_bridge = Pob2Bridge(use_daemon=False)
    assert leaky_bridge.ping()["ok"] is True
    assert leaky_bridge._proc is not None
    leaky_pid = leaky_bridge._proc.pid
    assert _is_pid_alive(leaky_pid)
    _close_live_bridges()
    assert not leaky_bridge.is_running
    assert not _is_pid_alive(leaky_pid)

    # 2. Pob2SocketDaemon shares one warm LuaJIT process across clients and closes cleanly
    with Pob2SocketDaemon(lazy=False) as daemon:
        assert daemon.bridge._proc is not None
        daemon_pid = daemon.bridge._proc.pid
        assert _is_pid_alive(daemon_pid)

        with Pob2Bridge(socket_path=daemon.socket_path) as c1:
            p1 = c1.ping()
            assert p1["ok"] is True
        # Closing client 1 must keep the shared daemon alive
        assert _is_pid_alive(daemon_pid)

        with Pob2Bridge(socket_path=daemon.socket_path) as c2:
            p2 = c2.ping()
            assert p2["ok"] is True
            assert p2["bootSeconds"] == p1["bootSeconds"]

    assert not _is_pid_alive(daemon_pid)
    assert not daemon.socket_path.exists()


def test_slots_clone_undo_redo_and_isolation(build_service: BuildService) -> None:
    base_main = build_service.get_stats("main")
    assert base_main.class_name == "Sorceress"
    assert base_main.ascendancy_name == "Stormweaver"
    assert base_main.level == 85
    assert base_main.full_dps > 400.0
    assert base_main.spirit_total >= 150
    assert 85 <= base_main.spirit_reserved <= 100
    assert base_main.spirit_unreserved == base_main.spirit_total - base_main.spirit_reserved

    classes = build_service.list_classes()
    assert {c["name"] for c in classes} >= {
        "Witch",
        "Ranger",
        "Warrior",
        "Sorceress",
        "Huntress",
        "Mercenary",
        "Monk",
        "Druid",
    }

    build_service.clone_slot("main", "candidate", activate=True)
    after_unequip = build_service.unequip_item("Weapon 1", slot="candidate")
    assert after_unequip.full_dps < base_main.full_dps * 0.6

    # 'main' must remain completely isolated
    still_main = build_service.get_stats("main")
    assert math.isclose(still_main.full_dps, base_main.full_dps, rel_tol=1e-6)

    # Undo & redo on 'candidate'
    undone = build_service.undo("candidate")
    assert math.isclose(undone.full_dps, base_main.full_dps, rel_tol=1e-6)
    redone = build_service.redo("candidate")
    assert math.isclose(redone.full_dps, after_unequip.full_dps, rel_tol=1e-6)

    # Create & delete temporary Monk slot
    monk_stats = build_service.create_character("Monk", "Invoker", level=70, slot="temp_monk")
    assert monk_stats.class_name == "Monk"
    assert monk_stats.ascendancy_name == "Invoker"
    slot_names = {s["slot"] for s in build_service.list_slots()["slots"]}
    assert {"main", "candidate", "temp_monk"} <= slot_names
    build_service.delete_slot("temp_monk")


def test_universal_load_and_export_formats(build_service: BuildService, tmp_path: Path) -> None:
    base_main = build_service.get_stats("main")

    # 1. PoB2 eN... share code (padded & unpadded)
    code = build_service.export_build("main", fmt="code")
    assert code.startswith("eN")
    from_code = build_service.load_build(code.rstrip("="), slot="ref_code")
    assert math.isclose(from_code.full_dps, base_main.full_dps, rel_tol=1e-6)

    # 2. Raw XML file round-trip
    xml_text = build_service.export_build("main", fmt="xml")
    xml_path = tmp_path / "stormweaver.xml"
    xml_path.write_text(xml_text, encoding="utf-8")
    from_xml = build_service.load_build(xml_path, slot="ref_xml")
    assert math.isclose(from_xml.full_dps, base_main.full_dps, rel_tol=1e-6)

    # 3. Official GGG .build JSON file round-trip
    ggg_json = build_service.export_build("main", fmt="ggg_json", name="Stormweaver Planner")
    parsed_ggg = json.loads(ggg_json)
    assert parsed_ggg["name"] == "Stormweaver Planner"
    assert len(parsed_ggg["skills"]) == 2
    assert len(parsed_ggg["inventory_slots"]) == 4
    ggg_path = tmp_path / "stormweaver.build"
    ggg_path.write_text(ggg_json, encoding="utf-8")
    from_ggg = build_service.load_build(ggg_path, slot="ref_ggg", level=85)
    assert from_ggg.class_name == "Sorceress"
    assert from_ggg.ascendancy_name == "Stormweaver"
    assert from_ggg.full_dps > 400.0

    # 4. pobb.in URL fetch via mocked HTTP transport
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://pobb.in/TestPaste99/raw"
        return httpx.Response(200, text=code)

    mock_http = Poe2HttpClient(sync_transport=httpx.MockTransport(handler))
    url_svc = BuildService(bridge=build_service.bridge, http_client=mock_http)
    try:
        from_url = url_svc.load_build("https://pobb.in/TestPaste99", slot="ref_url")
        assert math.isclose(from_url.full_dps, base_main.full_dps, rel_tol=1e-6)
    finally:
        mock_http.close()

    # 5. poe.ninja character URL + poe.ninja/poe2db/maxroll share URLs via NinjaBuildsService
    seen_remote_urls: list[str] = []

    def multisite_handler(request: httpx.Request) -> httpx.Response:
        seen_remote_urls.append(str(request.url))
        path = request.url.path
        if path.endswith("/build-index-state"):
            return httpx.Response(
                200,
                json={
                    "leagueBuilds": [
                        {
                            "leagueName": "Forbidden Rites",
                            "leagueUrl": "forbiddenrites",
                            "total": 124092,
                            "hardcore": False,
                            "statistics": [],
                        }
                    ]
                },
            )
        if path.endswith("/snapshot-versions"):
            return httpx.Response(
                200,
                json=[
                    {
                        "url": "forbiddenrites",
                        "name": "Forbidden Rites",
                        "version": "ab" * 32,
                        "snapshotName": "forbidden-rites",
                        "overviewType": 0,
                        "passiveTree": "PassiveTree-0.5",
                        "timeMachineLabels": ["week-3"],
                    }
                ],
            )
        if path == "/poe2/pob/raw/overview/code":
            assert request.url.params["overview"] == "forbidden-rites"
            assert request.url.params["account"] == "0bibea-1410"
            assert request.url.params["name"] == "FR_obi"
            assert request.url.params["timemachine"] == "week-3"
            return httpx.Response(200, text=code)
        if path in (
            "/poe2/pob/raw/NinjaShare42",
            "/pob/Poe2dbShare77/raw",
            "/poe2/api/pob/MaxrollShare88",
        ):
            return httpx.Response(200, text=code)
        raise AssertionError(f"Unexpected remote build URL: {request.url}")

    ms_http = Poe2HttpClient(sync_transport=httpx.MockTransport(multisite_handler))
    ms_svc = BuildService(bridge=build_service.bridge, http_client=ms_http)
    try:
        ninja_char_stats = ms_svc.load_build(
            "https://poe.ninja/poe2/builds/forbiddenrites/character/0bibea%231410/FR_obi?timemachine=week-3",
            slot="ref_url",
        )
        assert math.isclose(ninja_char_stats.full_dps, base_main.full_dps, rel_tol=1e-6)
        assert ms_svc.inspect_build("ref_url")["character"]["name"] == "FR_obi"

        for share_url in (
            "https://poe.ninja/poe2/pob/NinjaShare42",
            "https://poe2db.tw/pob/Poe2dbShare77",
            "https://maxroll.gg/poe2/pob/MaxrollShare88",
        ):
            st = ms_svc.load_build(share_url, slot="ref_url")
            assert math.isclose(st.full_dps, base_main.full_dps, rel_tol=1e-6)

        with pytest.raises(ValueError, match="protected"):
            ms_svc.load_build(
                "https://poe.ninja/api/protected/poe2/builds/xyz/search?overview=forbidden-rites",
                slot="ref_url",
            )
    finally:
        ms_svc.switch_slot("main")
        for tmp_slot in ("ref_code", "ref_xml", "ref_ggg", "ref_url"):
            ms_svc.delete_slot(tmp_slot)
        ms_http.close()


def test_audit_restores_boss_resistance_and_lists_unparsed_mods(
    build_service: BuildService,
) -> None:
    svc = build_service
    slot = "audit_resistance"
    svc.create_character("Sorceress", "Stormweaver", level=83, slot=slot)
    svc.set_gem_links(["Spark 20/20"], include_in_full_dps=False, set_main=True, slot=slot)
    item_line = "The caster wears shoes made of test lightning"
    custom_line = "Enemies count imaginary thunderbolts"
    svc.equip_item(BASELINE_WAND + "\n" + item_line, target_slot="Weapon 1", slot=slot)
    svc.set_config({"enemyIsBoss": "Pinnacle"}, slot=slot)
    baseline = svc.audit_build(slot).sustainable_pinnacle_stats
    boosted = svc.set_config({"enemyLightningResist": 0}, custom_mods=custom_line, slot=slot)
    audit = svc.audit_build(slot)
    assert boosted.effective_dps > baseline.effective_dps > 0
    assert audit.raw_stats.effective_dps_source == "player"
    assert audit.raw_stats.minion_skill_dps is None
    assert audit.sustainable_pinnacle_stats.effective_dps == pytest.approx(baseline.effective_dps)
    assert any(
        flag.flag == "enemyLightningResist" and flag.raw_value == 0 for flag in audit.stripped_flags
    )
    custom = next(flag for flag in audit.stripped_flags if flag.flag == "customMods")
    assert custom.raw_value == custom_line
    assert custom.dps_inflation_pct == 0
    assert [(mod.source, mod.line) for mod in audit.unparsed_modifiers] == [
        ("Weapon 1", item_line),
        ("Custom modifiers", custom_line),
    ]
    assert audit.unparsed_modifiers[0].item_name == "Storm Spire, Attuned Wand"
    assert svc.get_stats(slot).effective_dps == pytest.approx(boosted.effective_dps)
    svc.equip_item(
        "Rarity: NORMAL\nGargantuan Life Flask", target_slot="Flask 1", slot=slot, active=True
    )
    svc.equip_item("Rarity: NORMAL\nStone Charm", target_slot="Charm 1", slot=slot, active=True)
    for keep, stripped in [("flasks", "Charm 1"), ("charms", "Flask 1")]:
        flags = {f.flag for f in svc.audit_build(slot, keep=[keep]).stripped_flags}
        assert flags & {"Flask 1", "Charm 1"} == {stripped}


@pytest.fixture(scope="module")
def wolf_pack_code() -> str:
    with gzip.open(
        Path(__file__).parent / "fixtures/sample_builds_0.5.5.json.gz", "rt", encoding="utf-8"
    ) as handle:
        return next(
            row["pob_code"] for row in json.load(handle)["builds"] if row["fixture_id"] == "lich-05"
        )


def test_audit_cli_attributes_wolf_pack_damage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wolf_pack_code: str
) -> None:
    from typer.testing import CliRunner

    from poe2brain.cli import app
    from poe2brain.config import get_pob2_dir

    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    runner = CliRunner()
    command = ["pob", "audit", "--slot", "wolf"]
    response = runner.invoke(app, [*command, wolf_pack_code, "--json"])
    assert response.exit_code == 0, response.output
    audit = json.loads(response.stdout)
    for stats in (audit["raw_stats"], audit["sustainable_pinnacle_stats"]):
        assert stats["main_skill"] == "Wolf Pack"
        assert stats["effective_dps_source"] == "minion"
        assert stats["effective_dps"] == stats["minion_skill_dps"] > 0
        assert stats["player_skill_dps"] == stats["full_dps"] == 0
    output = runner.invoke(app, command)
    assert output.exit_code == 0, output.output
    assert f"Minion skill DPS {audit['raw_stats']['effective_dps']:,.1f}" in output.stdout
    chinese = runner.invoke(app, [*command, "--lang", "zh"])
    assert chinese.exit_code == 0, chinese.output
    assert "召唤物技能每秒伤害" in chinese.output and "精魂总量" in chinese.output
    assert "Dewatering Audit" not in chinese.output and "Warning:" not in chinese.output


def test_item_percent_and_ranking_include_minion_damage(
    build_service: BuildService, wolf_pack_code: str
) -> None:
    svc = build_service
    slot = "wolf_items"
    baseline = svc.load_build(wolf_pack_code, slot=slot)
    focus = (
        "Rarity: UNIQUE\nCarrion Call\nEngraved Focus\nImplicits: 0\n"
        "Minions deal {}% increased Damage"
    )
    candidates = [
        {"id": str(roll), "targetSlot": "Weapon 2", "itemText": focus.format(roll)}
        for roll in (20, 30)
    ]
    ranking = svc.bridge.call("diff_items_batch", {"slot": slot, "items": candidates})["ranking"]
    diff = svc.diff_item(focus.format(30), target_slot="Weapon 2", slot=slot)
    equipped = svc.equip_item(focus.format(30), target_slot="Weapon 2", slot=slot)
    assert baseline.effective_dps_source == equipped.effective_dps_source == "minion"
    assert diff.full_dps_delta == pytest.approx(equipped.effective_dps - baseline.effective_dps)
    assert [row["id"] for row in ranking] == ["30", "20"]
    assert ranking[0]["score"] == pytest.approx(diff.full_dps_delta)
    assert ranking[0]["score"] > ranking[1]["score"] > 0
    assert diff.full_dps_pct == pytest.approx(100 * diff.full_dps_delta / baseline.effective_dps)
    assert ranking[0]["effectiveDpsPct"] == pytest.approx(diff.full_dps_pct)


def test_poe2_inspection_and_dewater_audit(build_service: BuildService) -> None:
    inspected = build_service.inspect_build("main", include_item_raw=True)
    assert inspected["raw_pob_stats"]["BlockChanceMax"] == 50
    assert inspected["raw_pob_stats"]["DeflectEffect"] == 40
    supports = build_service.list_valid_supports("main", group_index=1)
    assert len(supports) > 50

    build_service.clone_slot("main", "warrior_slot", activate=True)
    inflated = build_service.set_config(
        {
            "enemyIsBoss": "None",
            "resistancePenalty": 0,
            "usePowerCharges": True,
            "useFrenzyCharges": True,
            "buffOnslaught": True,
            "conditionEnemyShocked": True,
            "conditionShockEffect": 60,
            "enemyLightningResist": -40,
        },
        custom_mods="80% more Spell Damage\n+250 to maximum Energy Shield",
        slot="warrior_slot",
    )

    # Non-destructive audit (apply_dewater=False)
    audit = build_service.audit_build("warrior_slot", apply_dewater=False)
    assert audit.dps_inflation_pct > 100.0
    assert audit.raw_stats.effective_dps_source == "full_dps"
    assert (audit.configured_boss, audit.audited_boss) == ("None", "Pinnacle")
    assert audit.raw_stats.full_dps > audit.sustainable_pinnacle_stats.full_dps * 2.0
    stripped_names = {f.flag for f in audit.stripped_flags}
    assert "customMods" in stripped_names
    assert "resistancePenalty" in stripped_names
    assert any("inflated" in w for w in audit.warnings)

    # Verify warrior_slot remained unchanged when apply_dewater=False
    after_readonly = build_service.get_stats("warrior_slot")
    assert math.isclose(after_readonly.full_dps, inflated.full_dps, rel_tol=1e-5)

    # Regression check: export eN... share code -> load into fresh slot -> audit_build
    # must preserve BOTH lines of multi-line customMods (<CustomModifierBlock>) AND strip them!
    warrior_code = build_service.export_build("warrior_slot", fmt="code")
    reloaded_warrior = build_service.load_build(warrior_code, slot="warrior_reloaded")
    assert math.isclose(reloaded_warrior.full_dps, inflated.full_dps, rel_tol=1e-5)
    assert math.isclose(reloaded_warrior.energy_shield, inflated.energy_shield, rel_tol=1e-5)
    reloaded_audit = build_service.audit_build("warrior_reloaded", apply_dewater=False)
    reloaded_flags = {f.flag: f for f in reloaded_audit.stripped_flags}
    assert "customMods" in reloaded_flags
    assert "+250 to maximum Energy Shield" in str(reloaded_flags["customMods"].raw_value)
    assert math.isclose(
        reloaded_audit.sustainable_pinnacle_stats.full_dps,
        audit.sustainable_pinnacle_stats.full_dps,
        rel_tol=1e-5,
    )

    # Apply dewatering persistently (apply_dewater=True) + verify 1-step undo
    applied_audit = build_service.audit_build("warrior_slot", apply_dewater=True)
    now_sust = build_service.get_stats("warrior_slot")
    assert math.isclose(
        now_sust.full_dps,
        applied_audit.sustainable_pinnacle_stats.full_dps,
        rel_tol=1e-5,
    )
    reverted = build_service.undo("warrior_slot")
    assert math.isclose(reverted.full_dps, inflated.full_dps, rel_tol=1e-5)


def test_item_diffs_and_passive_ranking(build_service: BuildService) -> None:
    gg_wand = """Rarity: RARE
Cataclysm Branch
Siphoning Wand
Implicits: 0
115% increased Spell Damage
90% increased Lightning Damage
+5 to Level of all Lightning Spell Skills
+180 to maximum Mana
35% increased Cast Speed"""

    weak_wand = """Rarity: RARE
Broken Stick
Attuned Wand
Implicits: 0
10% increased Spell Damage"""

    single = build_service.diff_item(
        gg_wand, target_slot="Weapon 1", slot="main", price_exalted=25.0
    )
    assert single.full_dps_delta > 300.0
    assert single.dps_per_exalted is not None and single.dps_per_exalted > 10.0

    batch = build_service.diff_items_batch(
        [
            {"label": "GG Wand", "item_text": gg_wand, "price_exalted": 25.0},
            {"label": "Weak Wand", "item_text": weak_wand, "price_exalted": 2.0},
            {
                "label": "Invalid PoE1 Base",
                "item_text": "Rarity: RARE\nBad\nProphecy Wand\nImplicits: 0",
            },
        ],
        target_slot="Weapon 1",
        slot="main",
    )
    assert len(batch) == 2  # Invalid base cleanly skipped
    assert batch[0].full_dps_delta > 300.0
    assert batch[1].full_dps_delta < 0.0

    # Reachable notable ranking + diff_passive_nodes consistency
    notables = build_service.rank_passive_upgrades(
        "main", mode="perPoint", stat="FullDPS", max_path_dist=8, top_n=8
    )
    assert len(notables) >= 3
    top = notables[0]
    assert top.per_point_delta > 0
    node_diff = build_service.diff_passive_nodes(
        add_node_ids=[top.node_id], slot="main", include_path=True
    )
    assert math.isclose(node_diff["delta"]["FullDPS"], top.full_path_delta, rel_tol=1e-4)

    # Full-tree anoint ranking (fast pre-pass + exact FullDPS refinement)
    anoints = build_service.rank_passive_upgrades("main", mode="anoint", top_n=5)
    assert len(anoints) == 5
    assert anoints[0].single_node_delta >= top.single_node_delta


def test_slot_stat_weights_occupied_and_empty(build_service: BuildService) -> None:
    wand_w = build_service.compute_slot_trade_weights(
        "Weapon 1",
        build_slot="main",
        metric="FullDPS",
        max_price_exalted=40.0,
        securable_only=True,
        top_n=15,
    )
    assert len(wand_w.weights) >= 8
    assert wand_w.weights[0].dps_per_unit > 0
    q = wand_w.trade2_weighted_filter["query"]
    assert q["status"]["option"] == "securable"
    assert q["filters"]["trade_filters"]["filters"]["price"] == {"max": 40.0}

    # Empty slot ('Ring 1')
    ring_w = build_service.compute_slot_trade_weights(
        "Ring 1",
        build_slot="main",
        metric="balanced",
        min_rune_sockets=1,
        top_n=15,
    )
    assert len(ring_w.weights) >= 5
    assert any(w.dps_per_unit > 0 and w.ehp_per_unit == 0 for w in ring_w.weights)
    assert any(w.ehp_per_unit > 0 and w.dps_per_unit == 0 for w in ring_w.weights)
    rq = ring_w.trade2_weighted_filter["query"]
    assert rq["filters"]["equipment_filters"]["filters"]["rune_sockets"]["min"] == 1


def test_find_live_slot_upgrades_mocked_closed_loop(
    build_service: BuildService, tmp_path: Path
) -> None:
    fetch_items = [
        {
            "id": "listing_steal_securable",
            "listing": {
                "indexed": "2026-11-23T02:00:00Z",
                "fee": 14200,
                "account": {"name": "HonestCaster", "online": None},
                "price": {"type": "~b/o", "amount": 20, "currency": "exalted"},
            },
            "item": {
                "rarity": "Rare",
                "name": "Tempest Horn",
                "baseType": "Siphoning Wand",
                "ilvl": 82,
                "explicitMods": [
                    {
                        "description": "105% increased [SpellDamage|Spell Damage]",
                        "domain": "explicit",
                    },
                    {
                        "description": "80% increased [Lightning|Lightning] Damage",
                        "domain": "explicit",
                    },
                    {
                        "description": "+5 to Level of all [Lightning|Lightning] Spell Skills",
                        "domain": "explicit",
                    },
                    {"description": "+160 to [MaximumMana|maximum Mana]", "domain": "explicit"},
                    {"description": "30% increased [CastSpeed|Cast Speed]", "domain": "explicit"},
                ],
            },
        },
        {
            "id": "listing_duplicate_same_account",
            "listing": {
                "indexed": "2026-11-23T02:01:00Z",
                "fee": 14200,
                "account": {"name": "HonestCaster", "online": None},
                "price": {"type": "~b/o", "amount": 22, "currency": "exalted"},
            },
            "item": {
                "rarity": "Rare",
                "name": "Clone Horn",
                "baseType": "Siphoning Wand",
                "ilvl": 82,
                "explicitMods": [
                    {"description": "110% increased Spell Damage", "domain": "explicit"},
                    {"description": "25% increased Cast Speed", "domain": "explicit"},
                    {
                        "description": "+5 to Level of all Lightning Spell Skills",
                        "domain": "explicit",
                    },
                ],
            },
        },
        {
            "id": "listing_expensive_whisper",
            "listing": {
                "indexed": "2026-11-23T02:05:00Z",
                "whisper": "@MirrorCrafter Hi, I would like to buy your Apocalypse Spire",
                "account": {"name": "MirrorCrafter", "online": {"league": "Forbidden Rites"}},
                "price": {"type": "~price", "amount": 1, "currency": "divine"},
            },
            "item": {
                "rarity": "Rare",
                "name": "Apocalypse Spire",
                "baseType": "Siphoning Wand",
                "ilvl": 84,
                "explicitMods": [
                    {"description": "120% increased Spell Damage", "domain": "explicit"},
                    {"description": "95% increased Lightning Damage", "domain": "explicit"},
                    {
                        "description": "+5 to Level of all Lightning Spell Skills",
                        "domain": "explicit",
                    },
                    {"description": "+190 to maximum Mana", "domain": "explicit"},
                    {"description": "35% increased Cast Speed", "domain": "explicit"},
                ],
            },
        },
    ]

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/api/trade2/search/poe2/" in url:
            body = json.loads(request.content.decode("utf-8"))
            if body["sort"] == {"price": "desc"}:
                assert body["query"]["stats"][0]["type"] == "count"
                assert len(body["query"]["stats"][0]["filters"]) >= 4
            return httpx.Response(
                200,
                json={
                    "id": "q_mock_storm",
                    "total": 3,
                    "result": [e["id"] for e in fetch_items],
                },
            )
        if "/api/trade2/fetch/" in url:
            return httpx.Response(200, json={"result": fetch_items})
        if "/ReferenceCurrencies" in url:
            return httpx.Response(200, json=[{"ApiId": "divine", "RelativePrice": 480.0}])
        if "/Items" in url:
            return httpx.Response(200, json=[])
        raise AssertionError(f"Unexpected URL in mock test: {url}")

    limiter = GGGRateLimiter(sleep_sync=lambda _: None)
    mock_http = Poe2HttpClient(
        rate_limiter=limiter, sync_transport=httpx.MockTransport(mock_handler)
    )
    econ = EconomyService(http_client=mock_http, cache_dir=tmp_path, ninja_exchange_types=())
    closed_loop_svc = BuildService(
        bridge=build_service.bridge, http_client=mock_http, economy_service=econ
    )
    try:
        # 1. Ranked by raw FullDPS gain
        report = closed_loop_svc.find_live_slot_upgrades(
            "Weapon 1",
            build_slot="main",
            metric="FullDPS",
            league="Forbidden Rites",
            max_price_exalted=500.0,
            candidate_limit=5,
            securable_only=False,
            stat_filters=["cast speed >= 25"],
        )
        requested = report.slot_weights.trade2_weighted_filter["query"]["stats"][-1]
        assert requested["type"] == "and"
        assert requested["filters"][0]["value"] == {"min": 25}
        assert report.query_id == "q_mock_storm"
        assert (
            report.trade_url
            == "https://www.pathofexile.com/trade2/search/poe2/Forbidden%20Rites/q_mock_storm"
        )
        assert len(report.candidates) == 3
        assert report.candidates[2].listing.item_name == "Clone Horn"
        assert report.candidates[0].listing.item_name == "Apocalypse Spire"
        assert report.candidates[0].listing.sale_type == SaleType.WHISPER
        assert report.candidates[0].listing.price_exalted == 480.0
        assert any("No market quote" in warning for warning in report.candidates[0].warnings)
        assert report.candidates[0].effective_total_cost_exalted == 480.0
        assert report.candidates[1].listing.item_name == "Tempest Horn"
        assert report.candidates[1].listing.sale_type == SaleType.SECURABLE
        assert report.candidates[1].listing.is_instant_buyout is True
        assert (
            report.candidates[0].upgrade_diff.full_dps_delta
            > report.candidates[1].upgrade_diff.full_dps_delta
            > 300.0
        )

        # 2. Ranked by DPS-per-Exalted value efficiency -> 20ex Tempest Horn wins!
        value_report = closed_loop_svc.find_live_slot_upgrades(
            "Weapon 1",
            build_slot="main",
            metric="FullDPS",
            league="Forbidden Rites",
            max_price_exalted=500.0,
            candidate_limit=5,
            securable_only=False,
            sort_by_value=True,
        )
        assert value_report.candidates[0].listing.item_name == "Tempest Horn"
        whisper = next(
            c for c in value_report.candidates if c.listing.sale_type == SaleType.WHISPER
        )
        assert (
            value_report.candidates[0].dps_gain_per_exalted is not None
            and whisper.dps_gain_per_exalted is not None
            and value_report.candidates[0].dps_gain_per_exalted > whisper.dps_gain_per_exalted * 10
        )
        buyouts = closed_loop_svc.find_live_slot_upgrades("Weapon 1", max_price_exalted=500)
        assert [c.listing.item_name for c in buyouts.candidates] == ["Tempest Horn", "Clone Horn"]
        capped = closed_loop_svc.find_live_slot_upgrades(
            "Weapon 1", max_price_exalted=25, securable_only=False
        )
        assert [c.listing.item_name for c in capped.candidates] == ["Tempest Horn", "Clone Horn"]
    finally:
        mock_http.close()


def test_morior_invictus_socketed_items_evaluates_per_socket_filled_in_pob2(
    build_service: BuildService,
) -> None:
    from poe2brain.trade.item_parser import trade2_fetch_to_pob2_text

    build_service.create_character("Monk", "Martial Artist", level=90, slot="morior_test")
    base_stats = build_service.get_stats(slot="morior_test")

    morior_fetch = {
        "item": {
            "name": "Morior Invictus",
            "baseType": "Grand Regalia",
            "rarity": "Unique",
            "ilvl": 82,
            "sockets": [
                {"group": 0, "type": "rune"},
                {"group": 1, "type": "rune"},
                {"group": 2, "type": "rune"},
                {"group": 3, "type": "rune"},
            ],
            "socketedItems": [
                {"socket": 0, "baseType": "Soul Core of Citaqualotl"},
                {"socket": 1, "baseType": "Soul Core of Citaqualotl"},
                {"socket": 2, "baseType": "Soul Core of Citaqualotl"},
                {"socket": 3, "baseType": "Soul Core of Tacati"},
            ],
            "explicitMods": [
                {
                    "description": "300% increased Armour, Evasion and Energy Shield",
                    "domain": "explicit",
                },
                {"description": "+14 to [Spirit] per Socket filled", "domain": "explicit"},
                {
                    "description": (
                        "+10% to all [ElementalResistances|Elemental Resistances] per Socket filled"
                    ),
                    "domain": "explicit",
                },
            ],
        }
    }
    pob_txt = trade2_fetch_to_pob2_text(morior_fetch)
    diff = build_service.diff_item(pob_txt, target_slot="Body Armour", slot="morior_test")
    assert diff.spirit_unreserved_delta == 56
    equipped = build_service.equip_item(pob_txt, target_slot="Body Armour", slot="morior_test")
    assert equipped.spirit_total == base_stats.spirit_total + 56
    assert equipped.fire_resist >= base_stats.fire_resist + 55.0


@pytest.mark.skipif(
    os.environ.get("POE2_LIVE_TESTS") != "1",
    reason="Set POE2_LIVE_TESTS=1 to run live GGG trade2 closed-loop test",
)
def test_find_live_slot_upgrades_real_trade2(build_service: BuildService) -> None:
    report = build_service.find_live_slot_upgrades(
        "Weapon 1",
        build_slot="main",
        metric="FullDPS",
        league="Forbidden Rites",
        max_price_exalted=30.0,
        securable_only=True,
        candidate_limit=3,
    )
    assert report.query_id is not None
    assert report.total_market_matches >= 0


def test_explain_calc_provenance_and_skill_group_warning(build_service: BuildService) -> None:
    build_service.clone_slot("main", "calc_prov_slot")
    report = build_service.explain_calc("EnergyShield", slot="calc_prov_slot")
    assert report.query == "EnergyShield"
    assert len(report.matched_stats) >= 1
    assert report.modifier_count_total >= 2
    source_cats = {m.source_type for m in report.modifiers}
    assert "Item" in source_cats
    assert any(st.source_type == "Item" and st.mod_count >= 2 for st in report.source_totals)

    dps_report = build_service.explain_calc("FullDPS", slot="calc_prov_slot")
    assert "Spark" in dps_report.active_skill_name
    assert len(dps_report.matched_stats) >= 1

    # Point Calcs tab at group 2 (Archmage) and verify automatic main-skill mismatch warning
    xml_raw = build_service.export_build(slot="calc_prov_slot", fmt="xml")
    skewed_xml = xml_raw.replace(
        '<Input name="skill_number" number="1"/>',
        '<Input name="skill_number" number="2"/>',
    )
    if 'name="skill_number"' not in skewed_xml:
        skewed_xml = skewed_xml.replace(
            "<Calcs>",
            '<Calcs><Input name="skill_number" number="2"/>',
            1,
        )
    build_service.load_build(skewed_xml, slot="calc_prov_skew")
    skew_report = build_service.explain_calc("AverageDamage", slot="calc_prov_skew")
    assert skew_report.skill_group == 1
    assert any("group #2" in w or "skill_number" in w for w in skew_report.warnings)


def test_audit_tracks_saved_skill_and_spirit_on_each_weapon_set(
    build_service: BuildService,
) -> None:
    from poe2brain.knowledge.zh_aliases import format_audit_zh

    slot = "skill_and_weapon_context"
    build_service.create_character("Sorceress", "Stormweaver", level=85, slot=slot)
    for gem in ("Spark 20/20", "Archmage 20/20", "Herald of Thunder 20/20"):
        build_service.set_gem_links(
            [gem], slot=slot, set_main=gem.startswith("Spark"), include_in_full_dps=False
        )
    build_service.equip_item(
        "Rarity: RARE\nAsh Vow\nOmen Sceptre\nImplicits: 0\n+100 to Spirit",
        target_slot="Weapon 1 Swap",
        slot=slot,
    )
    audit = build_service.audit_build(slot=slot)
    main = audit.sustainable_pinnacle_stats
    assert main.stats_source == "pob2_calculation"
    assert main.calculated_skill_group == main.source_skill_group == 1
    assert main.weapon_set == main.item_tab_weapon_set == 1 and main.spirit_calculated
    assert (main.spirit_total, main.spirit_reserved, main.spirit_unreserved) == (100, 121, -21)
    swap = audit.weapon_swap_audit
    assert swap and swap.alternate_set == 2 and swap.alternate_spirit_calculated
    assert (swap.alternate_spirit_total, swap.alternate_spirit_reserved) == (300, 121)
    assert swap.alternate_spirit_unreserved == 179
    assert any("-21 free" in w and "+179 free" in w for w in audit.warnings)
    assert all(r.risk_id != "negative_spirit_reservation" for r in audit.hc_rip_risks)
    assert all("Spirit" not in advice for advice in audit.bottlenecks)
    chinese = format_audit_zh(audit.model_dump())
    assert "武器组 1 精魂总量 100，保留 121，剩余 -21" in chinese
    assert "武器组 2 精魂总量 300，保留 121，剩余 +179" in chinese
    assert {b.skill_name: b.weapon_set for b in audit.skill_weapon_sets}.items() >= {
        "Spark": "Both",
        "Archmage": "Both",
        "Herald of Thunder": "Both",
    }.items()
    assert "unselected_quest_rewards" in audit.warning_codes
    assert any(q.area == "Qimah" for q in audit.unselected_quest_rewards)
    assert "剧情永久奖励未勾选" in chinese

    xml = ET.fromstring(build_service.export_build(slot=slot, fmt="xml"))
    xml.find("Build").set("mainSocketGroup", "2")
    imported = build_service.load_build(ET.tostring(xml, encoding="unicode"), slot=slot)
    assert (imported.source_skill_group, imported.source_main_skill) == (2, "Archmage")
    assert (imported.calculated_skill_group, imported.main_skill) == (1, "Spark")
    reopened = build_service.load_build(build_service.export_build(slot=slot), slot="reopened")
    assert reopened.source_skill_group == imported.source_skill_group
    assert reopened.calculated_skill_group == imported.calculated_skill_group
    audit = build_service.audit_build(slot="reopened")
    assert any("Confirm the intended skill" in warning for warning in audit.warnings)
    assert audit.bottlenecks == []
    assert "先确认你平时用哪组" in format_audit_zh(audit.model_dump())

    confirmed = build_service.load_build(
        build_service.export_build(slot=slot), slot="confirmed", skill_group=2
    )
    assert confirmed.skill_groups[2] == confirmed.main_skill == "Archmage"
    assert confirmed.calculated_skill_group == 2 and confirmed.skill_group_confirmed
    again = build_service.load_build(build_service.export_build(slot="confirmed"), slot="confirmed")
    assert again.main_skill == "Archmage" and again.skill_group_confirmed
    with pytest.raises(Pob2BridgeError, match="enabled skill group"):
        build_service.load_build(
            ET.tostring(xml, encoding="unicode"), slot="confirmed", skill_group=99
        )
    assert build_service.get_stats(slot="confirmed").main_skill == "Archmage"

    xml.find("Build").set("mainSocketGroup", "1")
    spark = xml.find("./Skills/SkillSet/Skill")
    spark.set("set1", "false")
    spark.set("set2", "true")
    pinned = build_service.load_build(ET.tostring(xml, encoding="unicode"), slot=slot)
    assert pinned.item_tab_weapon_set == 1 and pinned.weapon_set == 2
    pinned_audit = build_service.audit_build(slot=slot)
    assert pinned_audit.weapon_swap_audit is None
    assert any("No separate calculation for Weapon Set 1" in w for w in pinned_audit.warnings)


def test_rank_support_gems_tiers_and_lineage_conflicts(build_service: BuildService) -> None:
    build_service.clone_slot("main", "supp_test")
    report_all = build_service.rank_support_gems(slot="supp_test", top_n=12)
    assert "Spark" in report_all.active_skill_label
    assert report_all.total_valid >= 25
    assert len(report_all.candidates) == 12
    assert report_all.candidates[0].dps_delta > 0.0

    # Tier filter (max_tier=2 excludes Tier 3-5, Tier 0 unassigned, and Lineage supports)
    report_t2 = build_service.rank_support_gems(
        slot="supp_test",
        max_tier=2,
        include_lineage=False,
        top_n=10,
    )
    assert all(not c.is_lineage for c in report_t2.candidates)
    assert all(
        c.support_tier is not None and 1 <= c.support_tier <= 2 for c in report_t2.candidates
    )

    # Equip top Lineage candidate on a secondary group and verify conflict detection
    lineage_cands = [c for c in report_all.candidates if c.is_lineage]
    if lineage_cands:
        chosen_lin = lineage_cands[0].name
        build_service.set_gem_links(
            ["Orb of Storms 20/20", chosen_lin],
            slot="supp_test",
            label="Secondary Orb",
            include_in_full_dps=False,
            set_main=False,
        )
        conflict_rep = build_service.rank_support_gems(slot="supp_test", top_n=25)
        flagged = [c for c in conflict_rep.candidates if c.name == chosen_lin]
        assert flagged and flagged[0].lineage_conflict_skill is not None

        filtered_rep = build_service.rank_support_gems(
            slot="supp_test",
            exclude_lineage_conflicts=True,
            top_n=25,
        )
        assert all(c.name != chosen_lin for c in filtered_rep.candidates)


def test_rank_radius_jewels_controlled_metamorphosis_and_against_darkness(
    build_service: BuildService,
) -> None:
    cm_report = build_service.rank_radius_jewels(
        "Controlled Metamorphosis",
        slot="main",
        max_path_dist=15,
        top_n=6,
    )
    assert cm_report.jewel_name == "Controlled Metamorphosis"
    assert cm_report.measurement == "passive_allocation"
    assert len(cm_report.candidates) >= 1
    top = cm_report.candidates[0]
    assert top.ring_label != ""
    assert len(top.ring_notables) >= 1
    assert top.per_point_delta >= 0.0

    amazon = Path(__file__).resolve().parents[1] / "benchmarks/fixtures/amazon_ice_shot_0_5_5.xml"
    baseline = build_service.load_build(amazon, slot="socket_oracle")
    atd_report = build_service.rank_radius_jewels(
        "Against the Darkness", slot="socket_oracle", max_path_dist=0, top_n=5
    )
    assert atd_report.jewel_name == "Against the Darkness"
    assert all(c.ring_index == 1 and c.ring_label == "Small Radius" for c in atd_report.candidates)
    leader = atd_report.candidates[0]
    raw_item = "\n".join(
        [
            "Rarity: UNIQUE",
            "Against the Darkness",
            "Time-Lost Diamond",
            "Radius: Small",
            "Implicits: 0",
            *atd_report.sample_rolls,
        ]
    )
    evaluated = build_service.diff_item(
        raw_item, target_slot=f"Jewel {leader.socket_node_id}", slot="socket_oracle"
    )
    assert evaluated.full_dps_delta == pytest.approx(leader.delta)
    assert build_service.get_stats(slot="socket_oracle") == baseline
    equipped = build_service.equip_item(
        raw_item, target_slot=f"Jewel {leader.socket_node_id}", slot="socket_oracle"
    )
    assert leader.delta == pytest.approx(equipped.effective_dps - baseline.effective_dps)
    with pytest.raises(RuntimeError, match="Unsupported radius jewel"):
        build_service.rank_radius_jewels("Glorious Vanity", slot="main")


def test_what_if_transactional_rollback_and_borrow_attribution(
    build_service: BuildService,
) -> None:
    build_service.clone_slot("main", "wi_base")
    build_service.clone_slot("main", "wi_ref")
    build_service.equip_item(
        """Rarity: RARE
God Wand
Attuned Wand
Quality: 20
Sockets: S
Rune: Greater Iron Rune
Implicits: 0
140% increased Spell Damage
110% increased Lightning Damage
+5 to Level of all Lightning Spell Skills
+220 to maximum Mana
38% increased Cast Speed""",
        target_slot="Weapon 1",
        slot="wi_ref",
    )

    before_stats = build_service.get_stats(slot="wi_base")
    wi_report = build_service.what_if(
        slot="wi_base",
        edit_slot="Body Armour",
        add_mod_lines=["+120 to maximum Energy Shield"],
        set_quality=20,
        borrow_from_slot="wi_ref",
        borrow_slots=["Weapon 1"],
        include_scenario_matrix=True,
        apply=False,
    )
    assert wi_report.applied is False
    assert wi_report.rolled_back is True
    assert wi_report.effective_dps_delta > 200.0
    assert wi_report.after_stats.energy_shield > wi_report.baseline_stats.energy_shield
    assert len(wi_report.piece_attributions) >= 2
    assert len(wi_report.scenario_matrix) >= 3

    # Verify non-destructive rollback on wi_base
    after_rollback = build_service.get_stats(slot="wi_base")
    assert after_rollback.full_dps == pytest.approx(before_stats.full_dps, rel=1e-6)
    assert after_rollback.energy_shield == pytest.approx(before_stats.energy_shield, rel=1e-6)

    # Verify apply=True commits the mutation
    applied = build_service.what_if(
        slot="wi_base",
        edit_slot="Body Armour",
        set_quality=20,
        apply=True,
    )
    assert applied.applied is True
    assert applied.rolled_back is False
    after_apply = build_service.get_stats(slot="wi_base")
    assert after_apply.energy_shield > before_stats.energy_shield


def test_find_live_slot_upgrades_craft_topoff_beats_prefinished_corrupted(
    build_service: BuildService,
    tmp_path: Path,
) -> None:
    fetch_items = [
        {
            "id": "corrupt_prefinished",
            "listing": {
                "fee": 2500,
                "account": {"name": "CorruptSeller"},
                "price": {"type": "~price", "amount": 40, "currency": "exalted"},
            },
            "item": {
                "name": "Vaal Rod",
                "baseType": "Attuned Wand",
                "rarity": "Rare",
                "ilvl": 82,
                "corrupted": True,
                "sockets": [{"group": 0, "type": "rune"}],
                "socketedItems": [
                    {"socket": 0, "baseType": "Greater Iron Rune"},
                ],
                "runeMods": ["30% increased Spell Damage"],
                "explicitMods": [
                    {"description": "80% increased Spell Damage", "domain": "explicit"},
                    {
                        "description": "+3 to Level of all Lightning Spell Skills",
                        "domain": "explicit",
                    },
                    {"description": "25% increased Cast Speed", "domain": "explicit"},
                ],
            },
        },
        {
            "id": "clean_unfinished",
            "listing": {
                "fee": 2500,
                "account": {"name": "RawCraftSeller"},
                "price": {"type": "~price", "amount": 35, "currency": "exalted"},
            },
            "item": {
                "name": "Clean Spire",
                "baseType": "Attuned Wand",
                "rarity": "Rare",
                "ilvl": 82,
                "explicitMods": [
                    {"description": "95% increased Spell Damage", "domain": "explicit"},
                    {
                        "description": "+3 to Level of all Lightning Spell Skills",
                        "domain": "explicit",
                    },
                    {"description": "25% increased Cast Speed", "domain": "explicit"},
                ],
            },
        },
    ]

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/api/trade2/search/poe2/" in url:
            return httpx.Response(
                200,
                json={
                    "id": "q_topoff_test",
                    "total": 2,
                    "result": [e["id"] for e in fetch_items],
                },
            )
        if "/api/trade2/fetch/" in url:
            return httpx.Response(200, json={"result": fetch_items})
        if "/ReferenceCurrencies" in url:
            return httpx.Response(
                200,
                json=[
                    {"ApiId": "artificers-orb", "RelativePrice": 2.0},
                    {"ApiId": "greater-iron-rune", "RelativePrice": 3.0},
                ],
            )
        if "/Items" in url:
            return httpx.Response(200, json=[])
        raise AssertionError(f"Unexpected URL: {url}")

    limiter = GGGRateLimiter(sleep_sync=lambda _: None)
    mock_http = Poe2HttpClient(
        rate_limiter=limiter, sync_transport=httpx.MockTransport(mock_handler)
    )
    econ = EconomyService(http_client=mock_http, cache_dir=tmp_path, ninja_exchange_types=())
    svc = BuildService(bridge=build_service.bridge, http_client=mock_http, economy_service=econ)
    try:
        raw_only = svc.find_live_slot_upgrades(
            "Weapon 1",
            build_slot="main",
            normalize_craft_topoff=False,
        )
        # Without top-off, the pre-socketed (+30% rune) corrupt wand has 110% inc vs 95% inc!
        assert raw_only.candidates[0].listing.item_name == "Vaal Rod"
        assert raw_only.candidates[0].top_off_applied == []

        topped = svc.find_live_slot_upgrades(
            "Weapon 1",
            build_slot="main",
            normalize_craft_topoff=True,
        )
        # With top-off, Clean Spire gets +1x Greater Iron Rune (+30% Spell Damage) and wins
        clean_cand = next(c for c in topped.candidates if c.listing.item_name == "Clean Spire")
        corrupt_cand = next(c for c in topped.candidates if c.listing.item_name == "Vaal Rod")
        assert corrupt_cand.top_off_applied == []
        assert len(clean_cand.top_off_applied) >= 1
        assert clean_cand.top_off_cost_exalted == 5.0
        assert clean_cand.effective_total_cost_exalted == 40.0
        capped = svc.find_live_slot_upgrades("Weapon 1", max_price_exalted=36)
        assert len(capped.candidates) == 1
        assert capped.candidates[0].top_off_applied == []
        assert capped.candidates[0].effective_total_cost_exalted == 35.0
        assert clean_cand.raw_full_dps_delta is not None
        assert clean_cand.upgrade_diff.full_dps_delta > clean_cand.raw_full_dps_delta
        assert topped.candidates[0].listing.item_name == "Clean Spire"
    finally:
        mock_http.close()


def test_average_hit_skill_uses_hit_rate_in_upgrade_ranking(build_service: BuildService) -> None:
    slot = "grim-pillars"
    build_service.create_character("Druid", "Oracle", level=87, slot=slot)
    baseline = build_service.set_gem_links(
        ["Grim Pillars 15/0"], slot=slot, include_in_full_dps=False
    )
    assert baseline.effective_dps == baseline.total_dps > baseline.combined_dps
    ring = "Rarity: RARE\nStorm Loop\nGold Ring\nImplicits: 0\n20% increased Cast Speed"
    forecast = build_service.diff_item(ring, target_slot="Ring 1", slot=slot)
    equipped = build_service.equip_item(ring, target_slot="Ring 1", slot=slot)
    assert equipped.combined_dps == pytest.approx(baseline.combined_dps)
    assert equipped.effective_dps > baseline.effective_dps
    assert forecast.full_dps_delta == pytest.approx(
        equipped.effective_dps - baseline.effective_dps, abs=0.01
    )


def test_leveling_resistance_audit_uses_equipped_caps(build_service: BuildService) -> None:
    from poe2brain.knowledge.zh_aliases import format_audit_zh

    for level in (24, 60, 90):
        slot = f"resistance-{level}"
        build_service.create_character("Sorceress", "Stormweaver", level=level, slot=slot)
        build_service.set_gem_links(["Spark 1/0"], slot=slot)
        audit = build_service.audit_build(slot)
        gaps = {r.risk_id: r for r in audit.hc_rip_risks if r.risk_id.startswith("uncapped_")}
        assert set(gaps) == {f"uncapped_{name}_resist" for name in ("fire", "cold", "lightning")}
        assert all(r.metric_value < 0 and r.threshold_value == 75 for r in gaps.values())
        assert "先补足火焰、冰霜、闪电抗性" in format_audit_zh(audit.model_dump())

    armour = (
        "Rarity: RARE\nTest Ward\nHexer's Robe\nImplicits: 0\n"
        "+130% to all Elemental Resistances\n+7% to maximum Fire Resistance"
    )
    build_service.equip_item(armour, target_slot="Body Armour", slot="resistance-60")
    audit = build_service.audit_build("resistance-60")
    gaps = [r for r in audit.hc_rip_risks if r.risk_id.startswith("uncapped_")]
    assert [(r.risk_id, r.metric_value, r.threshold_value) for r in gaps] == [
        ("uncapped_fire_resist", 80, 82)
    ]

    uncertain = "Rarity: RARE\nTest Ring\nGold Ring\nImplicits: 0\nFire Resistance is +33%"
    build_service.equip_item(uncertain, target_slot="Ring 1", slot="resistance-24")
    audit = build_service.audit_build("resistance-24")
    gaps = {r.risk_id for r in audit.hc_rip_risks if r.risk_id.startswith("uncapped_")}
    assert gaps == {"uncapped_cold_resist", "uncapped_lightning_resist"}
    zh = format_audit_zh(audit.model_dump())
    assert "先补足冰霜、闪电抗性" in zh
    assert "抗性词缀未计入面板" in zh


def test_eval_item_warnings_brick_demotion_and_auto_inferred_min_spirit(
    build_service: BuildService, tmp_path: Path
) -> None:
    slot = "brick_safety_slot"
    build_service.create_character("Sorceress", "Stormweaver", level=85, slot=slot)
    build_service.set_gem_links(["Spark 20/20"], slot=slot, include_in_full_dps=True, set_main=True)
    build_service.set_gem_links(
        ["Archmage 20/20"], slot=slot, include_in_full_dps=False, set_main=False
    )
    build_service.set_gem_links(
        ["Arctic Armour 20/0"], slot=slot, include_in_full_dps=False, set_main=False
    )
    equipped_amulet = (
        "Rarity: RARE\nScholar Band\nAmber Amulet\nImplicits: 0\n+220 to Intelligence"
    )
    build_service.equip_item(equipped_amulet, target_slot="Amulet", slot=slot)
    equipped_chest = (
        "Rarity: RARE\nSpirit Guard\nHexer's Robe\nImplicits: 0\n"
        "+50 to Spirit\n+130% to all Elemental Resistances"
    )
    st = build_service.equip_item(equipped_chest, target_slot="Body Armour", slot=slot)
    assert st.attributes_met is True
    assert st.spirit_unreserved >= 0
    assert st.fire_resist == 75.0 and st.cold_resist == 75.0 and st.lightning_resist == 75.0

    # Paper-DPS brick: +100% Spell Damage / +200 Mana, but drops Spirit < 0 & uncaps all resists!
    brick_chest = (
        "Rarity: RARE\nPaper Trap\nHexer's Robe\nImplicits: 0\n"
        "+250 to maximum Mana\n+150 to maximum Energy Shield"
    )
    clean_chest = (
        "Rarity: RARE\nSafe Upgrade\nHexer's Robe\nImplicits: 0\n"
        "+50 to Spirit\n+130% to all Elemental Resistances\n+120 to maximum Mana"
    )
    brick_diff = build_service.diff_item(brick_chest, target_slot="Body Armour", slot=slot)
    assert brick_diff.warnings
    assert brick_diff.spirit_unreserved_after is not None and brick_diff.spirit_unreserved_after < 0
    assert brick_diff.breaks_spirit is True
    assert brick_diff.uncaps_resists is True
    assert brick_diff.is_brick is True

    clean_diff = build_service.diff_item(clean_chest, target_slot="Body Armour", slot=slot)
    assert clean_diff.breaks_spirit is False
    assert clean_diff.uncaps_resists is False
    assert clean_diff.is_brick is False
    assert brick_diff.full_dps_delta > clean_diff.full_dps_delta > 0

    fetch_items = [
        {
            "id": "cand_brick",
            "listing": {
                "indexed": "2026-12-01T00:00:00Z",
                "fee": 8000,
                "account": {"name": "TrapSeller", "online": None},
                "price": {"type": "~b/o", "amount": 20, "currency": "exalted"},
            },
            "item": {
                "rarity": "Rare",
                "name": "Paper Trap",
                "baseType": "Hexer's Robe",
                "ilvl": 82,
                "explicitMods": [
                    {"description": "+250 to maximum Mana", "domain": "explicit"},
                    {"description": "+150 to maximum Energy Shield", "domain": "explicit"},
                ],
            },
        },
        {
            "id": "cand_clean",
            "listing": {
                "indexed": "2026-12-01T00:00:00Z",
                "fee": 9000,
                "account": {"name": "CleanSeller", "online": None},
                "price": {"type": "~b/o", "amount": 30, "currency": "exalted"},
            },
            "item": {
                "rarity": "Rare",
                "name": "Safe Upgrade",
                "baseType": "Hexer's Robe",
                "ilvl": 82,
                "explicitMods": [
                    {"description": "+50 to Spirit", "domain": "explicit"},
                    {"description": "+130% to all Elemental Resistances", "domain": "explicit"},
                    {"description": "+120 to maximum Mana", "domain": "explicit"},
                ],
            },
        },
    ]

    captured_search_bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/api/trade2/search/poe2/" in url:
            captured_search_bodies.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200, json={"id": "q_brick_test", "total": 2, "result": ["cand_brick", "cand_clean"]}
            )
        if "/api/trade2/fetch/" in url:
            return httpx.Response(200, json={"result": fetch_items})
        if "/ReferenceCurrencies" in url:
            return httpx.Response(200, json=[{"ApiId": "divine", "RelativePrice": 450.0}])
        if "/Items" in url:
            return httpx.Response(200, json=[])
        raise AssertionError(f"Unexpected URL: {url}")

    mock_http = Poe2HttpClient(
        rate_limiter=GGGRateLimiter(sleep_sync=lambda _: None),
        sync_transport=httpx.MockTransport(handler),
    )
    econ = EconomyService(http_client=mock_http, cache_dir=tmp_path, ninja_exchange_types=())
    svc = BuildService(bridge=build_service.bridge, http_client=mock_http, economy_service=econ)
    try:
        report = svc.find_live_slot_upgrades(
            "Body Armour",
            build_slot=slot,
            metric="FullDPS",
            max_price_exalted=100.0,
            min_spirit=0,
            normalize_craft_topoff=False,
        )
        expected_min_spirit = max(0, 50 - st.spirit_unreserved)
        assert expected_min_spirit > 0
        assert any(f"min_spirit={expected_min_spirit}" in w for w in report.warnings)
        # Verify the Spirit constraint was injected into trade2 search queries
        broad_stats = captured_search_bodies[0]["query"]["stats"]  # type: ignore[index]
        assert any(
            flt.get("value", {}).get("min") == expected_min_spirit
            for grp in broad_stats
            for flt in grp.get("filters", [])
        )
        # Clean candidate MUST outrank higher-Paper-DPS brick!
        assert [c.listing.item_name for c in report.candidates] == ["Safe Upgrade", "Paper Trap"]
        assert report.candidates[0].upgrade_diff.is_brick is False
        assert report.candidates[1].upgrade_diff.is_brick is True
        assert report.candidates[1].upgrade_diff.breaks_spirit is True
        assert report.candidates[1].upgrade_diff.uncaps_resists is True
        assert report.candidates[1].warnings
    finally:
        mock_http.close()


def test_import_warnings_skill_group_audit_and_duplicate_lineage_check(
    build_service: BuildService,
) -> None:
    xml = """<PathOfBuilding2>
      <Build level="85" targetVersion="0_1" mainSocketGroup="1"/>
      <Tree activeSpec="1">
        <Spec treeVersion="0_5" classInternalId="11" ascendancyInternalId="Sorceress1"/>
      </Tree>
      <Skills activeSkillSet="1">
        <SkillSet id="1">
          <Skill enabled="true" mainActiveSkill="1" label="Aura Group">
            <Gem nameSpec="Arctic Armour" level="18" quality="0" enabled="true"/>
          </Skill>
          <Skill enabled="true" mainActiveSkill="1" label="Primary Spark">
            <Gem nameSpec="Spark" level="20" quality="0" enabled="true"/>
            <Gem nameSpec="Arjun's Medal" level="1" quality="0" enabled="true"/>
          </Skill>
          <Skill enabled="true" mainActiveSkill="1" label="Secondary Arc">
            <Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>
            <Gem nameSpec="Arjun's Medal" level="1" quality="0" enabled="true"/>
          </Skill>
        </SkillSet>
      </Skills>
      <Config activeConfigSet="1">
        <ConfigSet id="1" title="Default">
          <Input name="enemyIsBoss" string="None"/>
        </ConfigSet>
      </Config>
    </PathOfBuilding2>"""

    slot = "guardrail_audit_slot"
    loaded = build_service.load_build(xml, slot=slot)
    assert any("skill_group_mismatch" in w for w in loaded.import_warnings)
    assert any("dewater_recommended" in w for w in loaded.import_warnings)

    # Audit directly with skill_group=3 (Arc) non-destructively (apply_dewater=False)
    audit_arc = build_service.audit_build(slot, apply_dewater=False, skill_group=3)
    assert audit_arc.sustainable_pinnacle_stats.calculated_skill_group == 3
    assert audit_arc.sustainable_pinnacle_stats.main_skill == "Arc"
    assert "duplicate_lineage_support" in audit_arc.warning_codes
    assert "duplicate_lineage_support" in audit_arc.bottleneck_codes
    assert any("Arjun's Medal" in w for w in audit_arc.warnings)
    # Original slot remains unmutated when apply_dewater=False!
    still_loaded = build_service.get_stats(slot)
    assert still_loaded.calculated_skill_group == loaded.calculated_skill_group

    # Dewater with enemyIsBoss=Pinnacle & empty customMods clears dewater_recommended
    build_service.set_config({"enemyIsBoss": "Pinnacle"}, custom_mods="", slot=slot)
    clean_cfg = build_service.get_stats(slot)
    assert not any("dewater_recommended" in w for w in clean_cfg.import_warnings)

    # Custom mods alone still triggers dewater_recommended even on Pinnacle Boss
    build_service.set_config(
        {"enemyIsBoss": "Pinnacle"}, custom_mods="10% increased Spell Damage", slot=slot
    )
    custom_cfg = build_service.get_stats(slot)
    assert any("dewater_recommended" in w for w in custom_cfg.import_warnings)
