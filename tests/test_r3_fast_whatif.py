# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Round 3 fast in-Lua CoW tests for `what-if`, `verify`, `ablate --pairs`, and `compare`."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from poe2brain.config import REPO_ROOT
from poe2brain.models.builds import BuildStats
from poe2brain.pob.ablate import ablate_build
from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.daemon import Pob2SocketDaemon
from poe2brain.pob.service import BuildService
from poe2brain.pob.what_if import (
    attribute_compare_slots,
    verify_expectation,
    what_if,
)

AMAZON_FIXTURE = REPO_ROOT / "benchmarks" / "fixtures" / "amazon_ice_shot_0_5_5.xml"
BENCH_INPUTS_DIR = Path(os.environ.get("POE2_BENCH_INPUTS_DIR", ""))
BUILD_A_XML = BENCH_INPUTS_DIR / "builds" / "build_a_amazon_ice_shot.xml"
BUILD_B_XML = BENCH_INPUTS_DIR / "builds" / "build_b_abyssal_lich_comet.xml"
BUILD_C_XML = BENCH_INPUTS_DIR / "builds" / "build_c_flawed_witchhunter.xml"
BUILD_D_XML = BENCH_INPUTS_DIR / "builds" / "build_d_oracle_resist_gap.xml"
BUILD_E_XML = BENCH_INPUTS_DIR / "builds" / "build_e_oracle_baseline.xml"
ITEM_RING_TRAP = BENCH_INPUTS_DIR / "items" / "item_ring_downgrade_trap.txt"
ITEM_RING_FIX = BENCH_INPUTS_DIR / "items" / "item_ring_resist_fix.txt"


def _has_bench_inputs() -> bool:
    return (
        bool(os.environ.get("POE2_BENCH_INPUTS_DIR"))
        and BUILD_A_XML.is_file()
        and BUILD_B_XML.is_file()
        and BUILD_C_XML.is_file()
        and BUILD_D_XML.is_file()
        and BUILD_E_XML.is_file()
    )


def _assert_zero_cow_drift(
    pre_stats: BuildStats,
    post_stats: BuildStats,
    pre_xml: str,
    post_xml: str,
    *,
    label: str,
) -> None:
    assert post_stats == pre_stats, (
        f"CoW stat drift on {label}: "
        f"DPS {pre_stats.effective_dps} != {post_stats.effective_dps}, "
        f"EHP {pre_stats.total_ehp} != {post_stats.total_ehp}, "
        f"Spirit {pre_stats.spirit_unreserved} != {post_stats.spirit_unreserved}"
    )
    assert post_xml == pre_xml, f"CoW XML drift on {label}"


def test_daemon_read_only_cow_rpcs_preserve_summary_cache(tmp_path: Path) -> None:
    """Fast CoW read-only RPCs must NOT evict or invalidate warm SlotSummaryCache entries."""

    class _FakeBridge:
        def __init__(self) -> None:
            self.state_epoch = 0
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def close(self) -> None:
            return None

        def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
            p = dict(params or {})
            self.calls.append((method, p))
            if method == "get_build_summary":
                return {
                    "slot": p.get("slot", "main"),
                    "rev": 1,
                    "stats": {"FullDPS": 123_456.0, "TotalEHP": 20_000.0},
                }
            return {"fastCoW": True, "ok": True}

    daemon = Pob2SocketDaemon(socket_path=tmp_path / "r3_cache.sock", lazy=True)
    fake = _FakeBridge()
    daemon._bridge = fake  # type: ignore[assignment]

    def rpc(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        resp = daemon._dispatch_line(raw)
        assert "error" not in resp, resp
        return resp["result"]

    first = rpc("get_build_summary", {"slot": "slot_a", "includeItemRaw": False})
    assert first["stats"]["FullDPS"] == 123_456.0
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 1

    # Invoke every new read-only CoW RPC
    rpc("simulate_what_if_fast", {"slot": "slot_a", "setConfig": {"conditionEnemyShocked": True}})
    rpc("ablate_slots_batch", {"slot": "slot_a", "scenarios": []})
    rpc("dewater_export_snapshot", {"slot": "slot_a"})
    rpc("dewater_export_pair", {"slotA": "slot_a", "slotB": "slot_a"})
    rpc("eval_xml_snapshots_batch", {"restoreSlot": "slot_a", "snapshots": []})

    # Summary cache MUST still hit with zero extra Lua get_build_summary calls!
    second = rpc("get_build_summary", {"slot": "slot_a", "includeItemRaw": False})
    assert second == first
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 1


def test_ablate_slots_batch_partial_fallback_only_touches_scratch_for_flagged_item() -> None:
    """When one scenario flags `fallbackRequired`, only that item uses `_scratch_slot`."""

    class _PartialFallbackService:
        def __init__(self) -> None:
            self.scratch_unequips: list[str] = []
            self.bridge = MagicMock()

            def _call(method: str, params: dict[str, Any] | None = None) -> Any:
                if method == "ablate_slots_batch":
                    return {
                        "fastCoW": True,
                        "slot": "main",
                        "character": {"level": 95},
                        "skills": {},
                        "tree": {},
                        "config": {},
                        "items": [],
                        "results": [
                            {
                                "id": "item:Weapon 1",
                                "ok": True,
                                "fallbackRequired": False,
                                "stats": {"FullDPS": 40_000.0, "TotalEHP": 20_000.0},
                            },
                            {
                                "id": "item:Amulet",
                                "ok": False,
                                "fallbackRequired": True,
                                "reason": "main_skill_item_grant",
                            },
                        ],
                    }
                return {"ok": True}

            self.bridge.call.side_effect = _call

        @contextmanager
        def _scratch_slot(self, source_slot: str, **_kwargs: Any) -> Iterator[str]:
            _ = source_slot
            yield "__tmp"

        def clone_slot(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {"ok": True}

        def undo(self, *_args: Any, **_kwargs: Any) -> BuildStats:
            return BuildStats(effective_dps=100_000.0, total_ehp=20_000.0)

        def unequip_item(self, target_slot: str, *, slot: str = "main") -> BuildStats:
            self.scratch_unequips.append(f"{slot}:{target_slot}")
            return BuildStats(effective_dps=70_000.0, total_ehp=18_000.0)

        def inspect_build(self, slot: str, *, include_item_raw: bool = False) -> dict[str, Any]:
            _ = include_item_raw
            return {
                "slot": slot,
                "stats": BuildStats(effective_dps=100_000.0, total_ehp=20_000.0),
                "items": [
                    {"slot": "Weapon 1", "title": "Storm Bow"},
                    {"slot": "Amulet", "title": "Choir of the Storm"},
                ],
                "skills": {},
                "tree": {},
                "config": {},
            }

    svc = _PartialFallbackService()
    rep = ablate_build(svc, slot="main", kind="item", top_k=5)  # type: ignore[arg-type]
    assert rep.complete is True
    assert len(rep.entries) == 2
    by_id = {e.target_id: e for e in rep.entries}
    assert by_id["item:Weapon 1"].dps_delta_pct == pytest.approx(-60.0)
    assert by_id["item:Amulet"].dps_delta_pct == pytest.approx(-30.0)
    # Only the flagged Amulet touched the scratch slot!
    assert svc.scratch_unequips == ["__tmp:Amulet"]


@pytest.fixture(scope="module")
def live_r3_service() -> Iterator[BuildService]:
    bridge = Pob2Bridge(use_daemon=False)
    svc = BuildService(bridge=bridge, owns_bridge=True)
    try:
        yield svc
    finally:
        svc.close()


def test_live_fast_whatif_and_ablate_on_amazon_fixture(live_r3_service: BuildService) -> None:
    """Smoke & parity check on repository fixture (runs even without external bench_inputs)."""
    base = live_r3_service.load_build(AMAZON_FIXTURE, slot="r3_amz")
    pre_xml = live_r3_service.export_build("r3_amz", fmt="xml")

    t0 = time.perf_counter()
    shock = what_if(live_r3_service, slot="r3_amz", set_config={"conditionEnemyShocked": True})
    shock_ms = (time.perf_counter() - t0) * 1000.0
    assert shock_ms < 350.0, f"In-process what_if shock took {shock_ms:.1f} ms (>350 ms)"
    assert shock.rolled_back is True
    assert shock.no_op is False
    assert shock.effective_dps_pct > 15.0

    t0 = time.perf_counter()
    lvl = what_if(live_r3_service, slot="r3_amz", level=100)
    lvl_ms = (time.perf_counter() - t0) * 1000.0
    assert lvl_ms < 350.0, f"In-process what_if level 100 took {lvl_ms:.1f} ms (>350 ms)"
    assert lvl.level_before == 97
    assert lvl.level_after == 100
    assert lvl.total_ehp_pct > 0.0

    t0 = time.perf_counter()
    ver = verify_expectation(
        live_r3_service,
        slot="r3_amz",
        expect="up",
        set_config={"conditionEnemyShocked": True},
    )
    ver_ms = (time.perf_counter() - t0) * 1000.0
    assert ver_ms < 350.0, f"In-process verify took {ver_ms:.1f} ms (>350 ms)"
    assert ver.passed is True
    assert ver.rolled_back is True

    t0 = time.perf_counter()
    ab = ablate_build(live_r3_service, slot="r3_amz", kind="item", top_k=5, pairs=3)
    ab_ms = (time.perf_counter() - t0) * 1000.0
    assert ab_ms < 2500.0, f"In-process ablate item+pairs took {ab_ms:.1f} ms (>2500 ms)"
    assert ab.complete is True
    assert len(ab.entries) == 5
    assert len(ab.pairwise_entries) == 3

    post_stats = live_r3_service.get_stats("r3_amz")
    post_xml = live_r3_service.export_build("r3_amz", fmt="xml")
    _assert_zero_cow_drift(base, post_stats, pre_xml, post_xml, label="r3_amz")
    live_r3_service.delete_slot("r3_amz")


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_live_fast_whatif_verify_ablate_zero_drift_builds_abc(
    live_r3_service: BuildService,
) -> None:
    """Verify <350 ms fast what-if/verify, <2 s ablate --pairs, and 0.00% drift across A/B/C."""
    for slot_id, xml_path in (
        ("r3_a", BUILD_A_XML),
        ("r3_b", BUILD_B_XML),
        ("r3_c", BUILD_C_XML),
    ):
        pre_stats = live_r3_service.load_build(xml_path, slot=slot_id)
        pre_xml = live_r3_service.export_build(slot_id, fmt="xml")

        # 1. Config toggle: Shock
        t0 = time.perf_counter()
        r_shock = what_if(live_r3_service, slot=slot_id, set_config={"conditionEnemyShocked": True})
        assert (time.perf_counter() - t0) * 1000.0 < 350.0
        assert r_shock.rolled_back is True
        assert r_shock.no_op is False

        # 2. Config toggle: enemyIsBoss=None
        t0 = time.perf_counter()
        r_none = what_if(live_r3_service, slot=slot_id, set_config={"enemyIsBoss": "None"})
        assert (time.perf_counter() - t0) * 1000.0 < 350.0
        assert r_none.rolled_back is True

        # 3. NO-OP short-circuit: enemyIsBoss=Pinnacle (already Pinnacle on A/B/C)
        t0 = time.perf_counter()
        r_noop = what_if(live_r3_service, slot=slot_id, set_config={"enemyIsBoss": "Pinnacle"})
        assert (time.perf_counter() - t0) * 1000.0 < 100.0
        assert r_noop.no_op is True
        assert r_noop.effective_dps_pct == 0.0

        # 4. Level change
        target_lvl = 99 if pre_stats.level == 100 else 100
        t0 = time.perf_counter()
        r_lvl = what_if(live_r3_service, slot=slot_id, level=target_lvl)
        assert (time.perf_counter() - t0) * 1000.0 < 350.0
        assert r_lvl.level_before == pre_stats.level
        assert r_lvl.level_after == target_lvl

        # 5. Build A exact R2 parity assertions (verify + compound dewater + ablate --pairs)
        if slot_id == "r3_a":
            assert r_shock.effective_dps_pct == pytest.approx(23.27, abs=0.05)
            assert r_none.effective_dps_pct == pytest.approx(-36.52, abs=0.05)
            assert r_lvl.total_ehp_pct == pytest.approx(2.01, abs=0.05)

            r_dw = what_if(
                live_r3_service,
                slot=slot_id,
                set_config={
                    "conditionEnemyIgnited": False,
                    "conditionEnemyBleeding": False,
                    "multiplierRage": 0,
                },
            )
            assert r_dw.effective_dps_pct == pytest.approx(-34.43, abs=0.05)

            if ITEM_RING_TRAP.is_file() and ITEM_RING_FIX.is_file():
                v_trap = verify_expectation(
                    live_r3_service,
                    slot=slot_id,
                    expect="down",
                    equip_items={"Ring 2": ITEM_RING_TRAP.read_text(encoding="utf-8")},
                )
                assert v_trap.passed is True
                assert v_trap.delta_pct == pytest.approx(-6.50, abs=0.05)

                v_fix = verify_expectation(
                    live_r3_service,
                    slot=slot_id,
                    metric="ehp",
                    expect="up",
                    equip_items={"Ring 2": ITEM_RING_FIX.read_text(encoding="utf-8")},
                )
                assert v_fix.passed is True
                assert v_fix.delta_pct == pytest.approx(37.23, abs=0.05)

            t0 = time.perf_counter()
            ab = ablate_build(live_r3_service, slot=slot_id, kind="item", top_k=5, pairs=3)
            ab_ms = (time.perf_counter() - t0) * 1000.0
            assert ab_ms < 2000.0
            assert len(ab.entries) == 5
            assert len(ab.pairwise_entries) == 3
            pair_map = {
                frozenset({p.first_target_id, p.second_target_id}): p
                for p in ab.pairwise_entries
            }
            assert pair_map[frozenset({"item:Weapon 1", "item:Gloves"})].synergy_dps_pct == (
                pytest.approx(26.15, abs=0.05)
            )
            assert pair_map[frozenset({"item:Gloves", "item:Belt"})].synergy_ehp_pct == (
                pytest.approx(7.57, abs=0.05)
            )

        post_stats = live_r3_service.get_stats(slot_id)
        post_xml = live_r3_service.export_build(slot_id, fmt="xml")
        _assert_zero_cow_drift(pre_stats, post_stats, pre_xml, post_xml, label=slot_id)
        live_r3_service.delete_slot(slot_id)


@pytest.mark.skipif(not _has_bench_inputs(), reason="bench_inputs fixtures not present")
def test_live_compare_dewater_attribute_fast_parity_and_zero_drift(
    live_r3_service: BuildService,
) -> None:
    pre_d = live_r3_service.load_build(BUILD_D_XML, slot="r3_d")
    pre_d_xml = live_r3_service.export_build("r3_d", fmt="xml")
    pre_e = live_r3_service.load_build(BUILD_E_XML, slot="r3_e")
    pre_e_xml = live_r3_service.export_build("r3_e", fmt="xml")

    rep = attribute_compare_slots(live_r3_service, "r3_d", "r3_e", dewater=True)
    assert rep.dewatered is True
    assert rep.total_dps_pct == pytest.approx(72.27, abs=0.05)
    by_dom = {d.domain: d for d in rep.domains}
    assert by_dom["items"].dps_pct == pytest.approx(128.57, abs=0.05)
    assert by_dom["support_gems"].dps_pct == pytest.approx(-22.97, abs=0.05)
    assert by_dom["passive_tree"].dps_pct == pytest.approx(-5.83, abs=0.05)

    _assert_zero_cow_drift(
        pre_d,
        live_r3_service.get_stats("r3_d"),
        pre_d_xml,
        live_r3_service.export_build("r3_d", fmt="xml"),
        label="r3_d",
    )
    _assert_zero_cow_drift(
        pre_e,
        live_r3_service.get_stats("r3_e"),
        pre_e_xml,
        live_r3_service.export_build("r3_e", fmt="xml"),
        label="r3_e",
    )
    live_r3_service.delete_slot("r3_d")
    live_r3_service.delete_slot("r3_e")
