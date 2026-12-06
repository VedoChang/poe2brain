# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server
from poe2brain.cli import app
from poe2brain.models.builds import BuildStats, ItemUpgradeDiff, RuneOptimizationReport
from poe2brain.pob.ablate import ablate_build
from poe2brain.pob.bridge import SlotSummaryCache
from poe2brain.pob.daemon import Pob2SocketDaemon
from poe2brain.pob.service import BuildService
from poe2brain.pob.what_if import attribute_compare_slots, verify_expectation


class _FakeDaemonBridge:
    """Deterministic in-memory bridge double to verify daemon LRU cache & invalidation."""

    def __init__(self) -> None:
        self.state_epoch = 0
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.slots: dict[str, dict[str, Any]] = {
            "bench_a": {
                "xml": "<PathOfBuilding2>A</PathOfBuilding2>",
                "dps": 100_000.0,
                "tag": "tag_a",
            },
            "bench_b": {
                "xml": "<PathOfBuilding2>B</PathOfBuilding2>",
                "dps": 200_000.0,
                "tag": "tag_b",
            },
        }

    def close(self) -> None:
        return None

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        p = dict(params or {})
        self.calls.append((method, p))
        slot = str(p.get("slot") or "main")

        if method == "slot_sync_tag":
            entry = self.slots.get(slot)
            if entry is None:
                return {"exists": False, "syncTag": None}
            if p.get("setTag"):
                entry["tag"] = str(p["setTag"])
            return {"exists": True, "syncTag": entry.get("tag")}

        if method == "load_build_xml":
            xml = str(p.get("xml") or "")
            dps = 150_000.0 if "UPDATED" in xml else (100_000.0 if "A" in xml else 200_000.0)
            self.slots[slot] = {"xml": xml, "dps": dps, "tag": p.get("syncTag")}
            return {"slot": slot, "rev": 1}

        if method == "get_build_summary":
            entry = self.slots[slot]
            return {
                "slot": slot,
                "rev": 1,
                "stats": {"FullDPS": entry["dps"], "TotalEHP": 20_000.0},
                "items": [
                    {"slot": "Weapon 1", "raw": "raw"}
                    if p.get("includeItemRaw")
                    else {"slot": "Weapon 1"}
                ],
            }

        if method == "export_build_xml":
            return {"xml": self.slots[slot]["xml"]}

        if method == "equip_item":
            self.slots[slot]["dps"] += 25_000.0
            self.slots[slot]["tag"] = None
            return {"ok": True}

        if method == "set_config":
            self.slots[slot]["dps"] += 10_000.0
            self.slots[slot]["tag"] = None
            return {"ok": True}

        if method == "audit_build":
            if p.get("apply"):
                self.slots[slot]["dps"] *= 0.8
                self.slots[slot]["tag"] = None
            return {"ok": True}

        if method == "clone_slot":
            src = str(p["source"])
            dst = str(p["target"])
            self.slots[dst] = dict(self.slots[src])
            self.slots[dst]["tag"] = None
            return {"ok": True}

        if method == "delete_slot":
            self.slots.pop(slot, None)
            return {"ok": True}

        if method == "call_batch":
            return {"results": []}

        return {"ok": True}


def test_slot_summary_cache_lru_eviction_and_scratch_exclusion() -> None:
    cache = SlotSummaryCache(maxsize=3)
    for idx in range(4):
        s = f"slot_{idx}"
        cache.invalidate_slot(s, new_tag=f"sha_{idx}")
        cache.put(s, {"slot": s, "includeItemRaw": False}, {"slot": s, "v": idx})

    # slot_0 evicted because maxsize=3
    assert cache.get("slot_0", {"slot": "slot_0", "includeItemRaw": False}) is None
    assert cache.get("slot_1", {"slot": "slot_1", "includeItemRaw": False}) == {
        "slot": "slot_1",
        "v": 1,
    }
    assert cache.get("slot_3", {"slot": "slot_3", "includeItemRaw": False}) == {
        "slot": "slot_3",
        "v": 3,
    }

    # Scratch slots must never enter cache or evict real slots
    cache.put("__whatif_1234", {"slot": "__whatif_1234"}, {"slot": "__whatif_1234"})
    assert cache.get("__whatif_1234", {"slot": "__whatif_1234"}) is None
    assert cache.get("slot_2", {"slot": "slot_2", "includeItemRaw": False}) == {
        "slot": "slot_2",
        "v": 2,
    }

    # Epoch bump clears all entries cleanly
    assert cache.get("slot_2", {"slot": "slot_2", "includeItemRaw": False}, epoch=1) is None


def test_daemon_multi_slot_lru_hits_and_strict_invalidation(tmp_path: Path) -> None:
    daemon = Pob2SocketDaemon(socket_path=tmp_path / "test.sock", lazy=True)
    fake = _FakeDaemonBridge()
    daemon._bridge = fake  # type: ignore[assignment]

    def rpc(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        resp = daemon._dispatch_line(raw)
        assert "error" not in resp, resp
        return resp["result"]

    # Prime sync tags & summaries for bench_a and bench_b
    rpc("slot_sync_tag", {"slot": "bench_a"})
    res_a1 = rpc("get_build_summary", {"slot": "bench_a", "includeItemRaw": False})
    rpc("slot_sync_tag", {"slot": "bench_b"})
    res_b1 = rpc("get_build_summary", {"slot": "bench_b", "includeItemRaw": False})
    assert res_a1["stats"]["FullDPS"] == 100_000.0
    assert res_b1["stats"]["FullDPS"] == 200_000.0

    summary_calls_before = sum(1 for m, _ in fake.calls if m == "get_build_summary")
    assert summary_calls_before == 2

    # Cross-slot switch A -> B -> A must hit daemon LRU cache with zero extra Lua calls!
    res_a2 = rpc("get_build_summary", {"slot": "bench_a", "includeItemRaw": False})
    res_b2 = rpc("get_build_summary", {"slot": "bench_b", "includeItemRaw": False})
    res_a3 = rpc("get_build_summary", {"slot": "bench_a", "includeItemRaw": False})
    assert res_a2 == res_a1
    assert res_b2 == res_b1
    assert res_a3 == res_a1
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 2

    # Variant isolation: includeItemRaw=True misses the False cache entry
    res_a_raw = rpc("get_build_summary", {"slot": "bench_a", "includeItemRaw": True})
    assert res_a_raw["items"][0]["raw"] == "raw"
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 3

    # Mutating bench_a invalidates bench_a ONLY; bench_b stays warm!
    rpc("equip_item", {"slot": "bench_a", "targetSlot": "Ring 1", "itemText": "Rarity: Rare"})
    res_a_mut = rpc("get_build_summary", {"slot": "bench_a", "includeItemRaw": False})
    assert res_a_mut["stats"]["FullDPS"] == 125_000.0
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 4

    res_b3 = rpc("get_build_summary", {"slot": "bench_b", "includeItemRaw": False})
    assert res_b3["stats"]["FullDPS"] == 200_000.0
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 4

    # setTag re-keys the freshly cached bench_a without dropping it
    rpc("slot_sync_tag", {"slot": "bench_a", "setTag": "tag_a_v2"})
    res_a_rekeyed = rpc("get_build_summary", {"slot": "bench_a", "includeItemRaw": False})
    assert res_a_rekeyed["stats"]["FullDPS"] == 125_000.0
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 4

    # history_push + mutate + history_undo invalidates bench_a cleanly
    rpc("history_push", {"slot": "bench_a", "xml": "<PathOfBuilding2>UPDATED</PathOfBuilding2>"})
    rpc("history_undo", {"slot": "bench_a"})
    res_a_undone = rpc("get_build_summary", {"slot": "bench_a", "includeItemRaw": False})
    assert res_a_undone["stats"]["FullDPS"] == 150_000.0
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 5

    # Read-only audit_build(apply=False) does NOT invalidate bench_b; apply=True DOES
    rpc("audit_build", {"slot": "bench_b", "apply": False})
    rpc("get_build_summary", {"slot": "bench_b", "includeItemRaw": False})
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 5

    rpc("audit_build", {"slot": "bench_b", "apply": True})
    res_b_dw = rpc("get_build_summary", {"slot": "bench_b", "includeItemRaw": False})
    assert res_b_dw["stats"]["FullDPS"] == 160_000.0
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 6

    stats = rpc("summary_cache_stats")
    assert stats["hits"] >= 5
    assert stats["maxsize"] == 8


class _FakeVerifyService:
    """Minimal BuildService double for deterministic `verify_expectation` tests."""

    def __init__(self) -> None:
        self.bridge = MagicMock()
        self._state: dict[str, dict[str, Any]] = {
            "main": {"dps": 100_000.0, "ehp": 20_000.0, "level": 90, "cfg": {"shock": False}},
        }

        def _call(method: str, params: dict[str, Any] | None = None) -> Any:
            p = params or {}
            slot = str(p.get("slot") or "main")
            if method == "validate_config_keys":
                return {"unknown": []}
            if method == "set_config":
                vals = p.get("values") or {}
                self._state[slot]["cfg"].update(vals)
                if vals.get("conditionEnemyShocked") is True:
                    self._state[slot]["dps"] = 120_000.0
                elif vals.get("conditionEnemyShocked") is False:
                    self._state[slot]["dps"] = 100_000.0
                elif vals.get("enemyIsBoss") == "None":
                    self._state[slot]["dps"] = 70_000.0
                    self._state[slot]["ehp"] = 24_000.0
                elif vals.get("tinyNudge") is True:
                    self._state[slot]["dps"] = 100_030.0  # +0.03%, within 0.05% flat band
                return {"ok": True}
            if method == "set_level":
                lvl = int(p["level"])
                self._state[slot]["level"] = lvl
                self._state[slot]["ehp"] = 20_000.0 + (lvl - 90) * 150.0
                return {"ok": True}
            if method == "equip_item":
                if "UPGRADE" in str(p.get("itemText") or ""):
                    self._state[slot]["dps"] = 135_000.0
                else:
                    self._state[slot]["dps"] = 85_000.0
                return {"ok": True}
            return {"ok": True}

        self.bridge.call.side_effect = _call

    @contextmanager
    def _scratch_slot(self, source_slot: str, **_kwargs: Any):
        self._state["__work"] = {
            "dps": self._state[source_slot]["dps"],
            "ehp": self._state[source_slot]["ehp"],
            "level": self._state[source_slot]["level"],
            "cfg": dict(self._state[source_slot]["cfg"]),
        }
        try:
            yield "__work"
        finally:
            self._state.pop("__work", None)

    def inspect_build(self, slot: str, *, include_item_raw: bool = False) -> dict[str, Any]:
        st = self._state[slot]
        return {
            "slot": slot,
            "stats": BuildStats(
                level=st["level"],
                effective_dps=st["dps"],
                full_dps=st["dps"],
                total_dps=st["dps"],
                combined_dps=st["dps"],
                total_ehp=st["ehp"],
            ),
            "tree": {"allocatedNodeIds": [10, 20]},
            "config": {"input": dict(st["cfg"]), "customMods": ""},
            "items": [],
        }

    def get_stats(self, slot: str = "main") -> BuildStats:
        return self.inspect_build(slot)["stats"]

    def export_build(self, slot: str, *, fmt: str = "xml") -> str:
        st = self._state[slot]
        return f"<PathOfBuilding2 dps='{st['dps']}' ehp='{st['ehp']}' lvl='{st['level']}'/>"


def test_verify_expectation_directions_tolerance_and_cli_exit_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc = _FakeVerifyService()

    # 1. DPS up -> passed
    rep_up = verify_expectation(
        svc,  # type: ignore[arg-type]
        expect="up",
        metric="dps",
        set_config={"conditionEnemyShocked": True},
    )
    assert rep_up.passed is True
    assert rep_up.expected == "up"
    assert rep_up.actual_direction == "up"
    assert rep_up.delta_pct == pytest.approx(20.0)
    assert rep_up.before == 100_000.0
    assert rep_up.after == 120_000.0
    assert rep_up.rolled_back is True
    assert svc._state["main"]["dps"] == 100_000.0  # non-destructive

    # 2. DPS down, EHP up
    rep_down = verify_expectation(
        svc,  # type: ignore[arg-type]
        expect="down",
        metric="dps",
        set_config={"enemyIsBoss": "None"},
    )
    assert rep_down.passed is True
    assert rep_down.actual_direction == "down"
    assert rep_down.delta_pct == pytest.approx(-30.0)

    rep_ehp = verify_expectation(
        svc,  # type: ignore[arg-type]
        expect="up",
        metric="ehp",
        level=95,
    )
    assert rep_ehp.passed is True
    assert rep_ehp.metric == "ehp"
    assert rep_ehp.actual_direction == "up"
    assert rep_ehp.delta_pct == pytest.approx(3.75)

    # 3. Flat tolerance (±0.05%): +0.03% counts as flat!
    rep_flat = verify_expectation(
        svc,  # type: ignore[arg-type]
        expect="flat",
        metric="dps",
        set_config={"tinyNudge": True},
    )
    assert rep_flat.passed is True
    assert rep_flat.actual_direction == "flat"
    assert rep_flat.delta_pct == pytest.approx(0.03)

    # 4. Mismatch returns passed=False
    rep_mismatch = verify_expectation(
        svc,  # type: ignore[arg-type]
        expect="up",
        metric="dps",
        set_config={"enemyIsBoss": "None"},
    )
    assert rep_mismatch.passed is False
    assert rep_mismatch.actual_direction == "down"

    # 5. CLI `--fail-on-mismatch` exits 1 while STILL emitting valid JSON; without flag exits 0
    item_file = tmp_path / "downgrade_ring.txt"
    item_file.write_text("Rarity: Rare\nBad Ring\nRuby Ring\n", encoding="utf-8")

    monkeypatch.setattr(mcp_server, "get_build_service", lambda: svc)
    monkeypatch.setattr(mcp_server, "ensure_pob_slot_loaded", lambda *a, **kw: True)
    # Attach _verify_expectation to fake service
    svc._verify_expectation = lambda **kw: verify_expectation(svc, **kw)  # type: ignore[attr-defined]

    runner = CliRunner()
    res_no_fail = runner.invoke(
        app,
        [
            "pob",
            "verify",
            "--slot",
            "main",
            "--expect",
            "up",
            "--metric",
            "dps",
            "--equip-slot",
            "Ring 2",
            "--item-file",
            str(item_file),
            "--json",
        ],
    )
    assert res_no_fail.exit_code == 0, res_no_fail.output
    payload_no_fail = json.loads(res_no_fail.stdout)
    assert payload_no_fail["passed"] is False
    assert payload_no_fail["actual_direction"] == "down"
    assert payload_no_fail["rolled_back"] is True

    res_fail = runner.invoke(
        app,
        [
            "pob",
            "verify",
            "--slot",
            "main",
            "--expect",
            "up",
            "--metric",
            "dps",
            "--equip-slot",
            "Ring 2",
            "--item-file",
            str(item_file),
            "--fail-on-mismatch",
            "--json",
        ],
    )
    assert res_fail.exit_code == 1
    payload_fail = json.loads(res_fail.stdout)
    assert payload_fail["passed"] is False
    assert payload_fail["expected"] == "up"
    assert payload_fail["actual_direction"] == "down"


def test_ablate_pairwise_items_and_affixes_synergy() -> None:
    """Verify pairwise synergy ablation (`synergy = combined - additive`) on items & affixes."""

    class _FakeAblateService:
        def __init__(self) -> None:
            self.removed: dict[str, set[str]] = {"main": set()}
            self.bridge = MagicMock()

            def _call(method: str, params: dict[str, Any] | None = None) -> Any:
                p = params or {}
                slot = str(p.get("slot") or "main")
                if method == "unequip_item":
                    self.removed.setdefault(slot, set()).add(str(p["targetSlot"]))
                return {"ok": True}

            self.bridge.call.side_effect = _call

        @contextmanager
        def _scratch_slot(self, source_slot: str, **_kwargs: Any):
            self.removed["__tmp"] = set(self.removed[source_slot])
            try:
                yield "__tmp"
            finally:
                self.removed.pop("__tmp", None)

        def clone_slot(self, source: str, target: str, *, activate: bool = False) -> dict[str, Any]:
            self.removed[target] = set(self.removed[source])
            return {"ok": True}

        def undo(self, slot: str) -> BuildStats:
            self.removed[slot] = set()
            return self.get_stats(slot)

        def unequip_item(self, target_slot: str, *, slot: str = "main") -> BuildStats:
            self.removed.setdefault(slot, set()).add(target_slot)
            return self.get_stats(slot)

        def get_stats(self, slot: str = "main") -> BuildStats:
            rem = self.removed.get(slot, set())
            dps = 100_000.0
            ehp = 20_000.0
            if "Weapon 1" in rem:
                dps *= 0.60  # -40% alone
            if "Gloves" in rem:
                dps *= 0.80  # -20% alone
                ehp *= 0.90  # -10% alone
            if "Body Armour" in rem:
                dps *= 0.95  # -5% alone
                ehp *= 0.70  # -30% alone
            # Extra compounding cliff when BOTH Weapon 1 & Body Armour removed (attr break)
            # 100k * 0.60 * 0.95 * 0.50 = 28.5k (-71.5% vs -45% additive => -26.5% synergy)
            if "Weapon 1" in rem and "Body Armour" in rem:
                dps *= 0.50
            return BuildStats(
                effective_dps=dps,
                full_dps=dps,
                total_dps=dps,
                combined_dps=dps,
                total_ehp=ehp,
                spirit_total=100,
                spirit_unreserved=20,
            )

        def inspect_build(self, slot: str, *, include_item_raw: bool = False) -> dict[str, Any]:
            raw_bow = (
                "Rarity: Rare\n"
                "Storm Bow\n"
                "Zealot Bow\n"
                "Implicits: 1\n"
                "20% increased Elemental Damage\n"
                "200% increased Physical Damage\n"
                "+300 to Accuracy Rating\n"
            )
            return {
                "slot": slot,
                "stats": self.get_stats(slot),
                "items": [
                    {"slot": "Weapon 1", "title": "Storm Bow", "raw": raw_bow},
                    {"slot": "Gloves", "title": "Sol Claw", "raw": raw_bow},
                    {"slot": "Body Armour", "title": "Viper Vest", "raw": raw_bow},
                ],
                "skills": {},
                "tree": {},
                "config": {},
            }

        def diff_items_batch(
            self,
            items: list[dict[str, Any]],
            *,
            target_slot: str | None = None,
            slot: str = "main",
        ) -> list[ItemUpgradeDiff]:
            out: list[ItemUpgradeDiff] = []
            for entry in items:
                txt = str(entry["itemText"])
                dps = 100_000.0
                if "200% increased Physical Damage" not in txt:
                    dps *= 0.60
                if "+300 to Accuracy Rating" not in txt:
                    dps *= 0.80
                if "20% increased Elemental Damage" not in txt:
                    dps *= 0.90
                out.append(
                    ItemUpgradeDiff(
                        equipment_slot=target_slot or "Weapon 1",
                        candidate_label=str(entry.get("label") or ""),
                        full_dps_before=100_000.0,
                        full_dps_after=dps,
                        full_dps_delta=dps - 100_000.0,
                        full_dps_pct=((dps - 100_000.0) / 100_000.0) * 100.0,
                        total_ehp_before=20_000.0,
                        total_ehp_after=20_000.0,
                    )
                )
            return out

    svc = _FakeAblateService()

    # Item pairwise ablation over top 3 -> 3 unordered pairs
    rep = ablate_build(svc, slot="main", kind="item", top_k=5, pairs=3)  # type: ignore[arg-type]
    assert len(rep.entries) == 3
    assert len(rep.pairwise_entries) == 3

    # Strongest synergy pair is (Weapon 1, Body Armour) with compounding cliff -26.5%
    top_pair = rep.pairwise_entries[0]
    assert {top_pair.first_target_id, top_pair.second_target_id} == {
        "item:Weapon 1",
        "item:Body Armour",
    }
    assert top_pair.combined_dps_delta_pct == pytest.approx(-71.5)
    assert top_pair.additive_expected_pct == pytest.approx(-45.0)
    assert top_pair.synergy_dps_pct == pytest.approx(-26.5)

    # (Weapon 1, Gloves): multiplicative 0.6 * 0.8 = 0.48 (-52%) vs -40% + -20% = -60% => +8.0%
    wg_pair = next(
        p
        for p in rep.pairwise_entries
        if {p.first_target_id, p.second_target_id} == {"item:Weapon 1", "item:Gloves"}
    )
    assert wg_pair.combined_dps_delta_pct == pytest.approx(-52.0)
    assert wg_pair.additive_expected_pct == pytest.approx(-60.0)
    assert wg_pair.synergy_dps_pct == pytest.approx(8.0)

    # Affix pairwise ablation over top 2 -> 1 pair via diff_items_batch
    affix_rep = ablate_build(
        svc,  # type: ignore[arg-type]
        slot="main",
        kind="affix",
        equip_slot="Weapon 1",
        top_k=5,
        pairs=2,
    )
    assert len(affix_rep.pairwise_entries) == 1
    ap = affix_rep.pairwise_entries[0]
    assert ap.combined_dps_delta_pct == pytest.approx(-52.0)
    assert ap.additive_expected_pct == pytest.approx(-60.0)
    assert ap.synergy_dps_pct == pytest.approx(8.0)

    # pairs=1 emits a clean note and empty pairwise_entries
    one_rep = ablate_build(svc, slot="main", kind="item", pairs=1)  # type: ignore[arg-type]
    assert one_rep.pairwise_entries == []
    assert any("--pairs >= 2" in n for n in one_rep.summary_notes)


def test_runes_equip_slot_wiring_service_mcp_and_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []

    def _fake_opt(
        service: Any,
        slot: str = "main",
        *,
        objective: str = "balanced",
        max_budget_exalted: float | None = None,
        league: str = "Forbidden Rites",
        offline_prices: bool = False,
        equip_slot: str | None = None,
        rewrite_item_runes: Any = None,
    ) -> RuneOptimizationReport:
        captured.append(
            {
                "slot": slot,
                "objective": objective,
                "offline_prices": offline_prices,
                "equip_slot": equip_slot,
            }
        )
        return RuneOptimizationReport(slot_name=slot, objective=objective)

    monkeypatch.setattr("poe2brain.pob.service._optimize_rune_sockets", _fake_opt)
    svc = BuildService(bridge=MagicMock(), owns_bridge=False, http_client=MagicMock())
    rep = svc.optimize_rune_sockets(slot="main", offline_prices=True, equip_slot="Weapon 1")
    assert rep.slot_name == "main"
    assert captured[-1]["equip_slot"] == "Weapon 1"

    monkeypatch.setattr(mcp_server, "get_build_service", lambda: svc)
    monkeypatch.setattr(mcp_server, "ensure_pob_slot_loaded", lambda *a, **kw: True)

    mcp_res = mcp_server.poe2_pob_optimize_runes(
        slot="main", offline_prices=True, equip_slot="Body Armour"
    )
    assert mcp_res["slot_name"] == "main"
    assert captured[-1]["equip_slot"] == "Body Armour"

    runner = CliRunner()
    cli_res = runner.invoke(
        app,
        ["pob", "runes", "--slot", "main", "--equip-slot", "Gloves", "--offline-prices", "--json"],
    )
    assert cli_res.exit_code == 0, cli_res.output
    assert captured[-1]["equip_slot"] == "Gloves"


def test_compare_dewater_attribute_caches_dewatered_xml_once_per_slot() -> None:
    """Verify `attribute_compare_slots(..., dewater=True)` dewaters A & B once (2 calls, not 7)."""
    xml_a = (
        "<PathOfBuilding2><Build mainSocketGroup='1'/>"
        "<Items><Item id='1'>Rarity: Rare\nOld Bow\nZealot Bow</Item></Items>"
        "<Tree><Spec nodes='10,20'/></Tree>"
        "<Skills activeSkillSet='1'><SkillSet id='1'>"
        "<Skill><Gem nameSpec='Lightning Arrow' skillId='LightningArrow'/>"
        "<Gem nameSpec='Martial Tempo' skillId='SupportMartialTempo'/></Skill>"
        "</SkillSet></Skills>"
        "<Config><Input name='enemyIsBoss' string='None'/></Config></PathOfBuilding2>"
    )
    xml_b = (
        "<PathOfBuilding2><Build mainSocketGroup='1'/>"
        "<Items><Item id='1'>Rarity: Rare\nNew Bow\nZealot Bow</Item></Items>"
        "<Tree><Spec nodes='10,20,30'/></Tree>"
        "<Skills activeSkillSet='1'><SkillSet id='1'>"
        "<Skill><Gem nameSpec='Lightning Arrow' skillId='LightningArrow'/>"
        "<Gem nameSpec='Primal Armament' skillId='SupportPrimalArmament'/></Skill>"
        "</SkillSet></Skills>"
        "<Config><Input name='enemyIsBoss' string='None'/></Config></PathOfBuilding2>"
    )

    class _FakeCompareService:
        def __init__(self) -> None:
            self.slots: dict[str, str] = {"slot_a": xml_a, "slot_b": xml_b}
            self.audit_bridge_calls = 0
            self.audit_service_calls = 0
            self.bridge = MagicMock()

            def _call(method: str, params: dict[str, Any] | None = None) -> Any:
                p = params or {}
                if method == "audit_build":
                    self.audit_bridge_calls += 1
                    s = str(p["slot"])
                    if p.get("apply"):
                        self.slots[s] = self.slots[s].replace("string='None'", "string='Pinnacle'")
                    return {"ok": True, "sustainableStats": {}}
                if method == "load_build_xml":
                    self.slots[str(p["slot"])] = str(p["xml"])
                    return {"ok": True}
                return {"ok": True}

            self.bridge.call.side_effect = _call

        @contextmanager
        def _scratch_slot(self, source_slot: str, *, prefix: str = "tmp", **_kwargs: Any):
            name = f"__{prefix}_{source_slot}"
            self.slots[name] = self.slots[source_slot]
            try:
                yield name
            finally:
                self.slots.pop(name, None)

        def audit_build(self, slot: str, *, apply_dewater: bool = False) -> Any:
            self.audit_service_calls += 1
            raise AssertionError(
                "Should not re-run Python audit_build when bridge audit_build succeeds"
            )

        def export_build(self, slot: str, *, fmt: str = "xml") -> str:
            return self.slots[slot]

        def get_stats(self, slot: str = "main") -> BuildStats:
            xml = self.slots[slot]
            dps = 400_000.0
            if "New Bow" in xml:
                dps += 300_000.0
            if "10,20,30" in xml:
                dps += 50_000.0
            if "Primal Armament" in xml:
                dps -= 40_000.0
            if "Pinnacle" in xml:
                dps *= 0.9
            return BuildStats(
                effective_dps=dps,
                full_dps=dps,
                total_dps=dps,
                combined_dps=dps,
                total_ehp=20_000.0,
            )

        def inspect_build(self, slot: str, *, include_item_raw: bool = False) -> dict[str, Any]:
            return {
                "slot": slot,
                "stats": self.get_stats(slot),
                "skills": {
                    "mainSocketGroup": 1,
                    "socketGroups": [
                        {
                            "index": 1,
                            "gems": [
                                {"name": "Lightning Arrow", "isSupport": False},
                                {"name": "Martial Tempo", "isSupport": True},
                                {"name": "Primal Armament", "isSupport": True},
                            ],
                        }
                    ],
                },
                "items": [],
                "tree": {},
                "config": {},
            }

    svc = _FakeCompareService()
    rep = attribute_compare_slots(svc, "slot_a", "slot_b", dewater=True)  # type: ignore[arg-type]

    # Exactly 2 dewatering passes (once for slot_a, once for slot_b), ZERO in the 5-domain loop!
    assert svc.audit_bridge_calls == 2
    assert svc.audit_service_calls == 0
    assert rep.dewatered is True
    assert rep.top_bottleneck == "items"
    by_dom = {d.domain: d for d in rep.domains}
    assert by_dom["items"].dps_delta == pytest.approx(270_000.0)
    assert by_dom["passive_tree"].dps_delta == pytest.approx(45_000.0)
    assert by_dom["support_gems"].dps_delta == pytest.approx(-36_000.0)
    # Dewatered configs are now identical -> config skipped cleanly!
    assert by_dom["config"].changed is False
