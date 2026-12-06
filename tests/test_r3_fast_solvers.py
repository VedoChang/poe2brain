# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Round 3 Track 3 (`r3-fast-solvers`) unit and live PoB2 parity/speed/CoW-drift tests.

Covers:
1. Batched single-RPC `probe_spirit_impacts` + duplicate-grant skip (`pob spirit`)
2. Batched single-RPC `rank_anoint_candidates` + `search_nodes(skipPaths, anointableOnly)`
3. Fast two-phase bitmask-pruned `rank_radius_jewel_sockets` on 16-socket Build B
4. Optimized single-slot `pob runes --equip-slot` with shared calc session + no-op short-circuit
"""

from __future__ import annotations

import gzip
import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from poe2brain.pob.optimizer import (
    optimize_rune_sockets,
    rank_passive_upgrades,
    rank_radius_jewels,
)
from poe2brain.pob.service import BuildService
from poe2brain.pob.spirit import optimize_spirit_reservations


def _load_fixture_code(fixture_id: str) -> str:
    fixture_path = Path(__file__).parent / "fixtures" / "sample_builds_0.5.5.json.gz"
    with gzip.open(fixture_path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    return next(row["pob_code"] for row in rows if row["fixture_id"] == fixture_id)


def test_spirit_single_rpc_probe_skips_calc_breakdown_and_duplicate_manual_group() -> None:
    """`optimize_spirit_reservations` calls `probe_spirit_impacts` once, skips `calc_breakdown`,
    and skips probing manual groups that duplicate an item-granted Spirit skill.
    """
    calls: list[tuple[str, dict[str, Any]]] = []

    class _FastSpiritMockBridge:
        request_timeout: float = 15.0
        supports_spirit_probe: bool = True

        def call(
            self,
            method: str,
            params: Mapping[str, Any] | None = None,
            timeout: float | None = None,
        ) -> dict[str, Any]:
            p = dict(params or {})
            calls.append((method, p))
            if method == "get_build_summary":
                return {
                    "character": {"level": 97, "className": "Huntress", "ascendancyName": "Amazon"},
                    "stats": {
                        "EffectiveDPS": 200000.0,
                        "TotalEHP": 20000.0,
                        "Life": 1800.0,
                        "EnergyShield": 200.0,
                        "Spirit": 139,
                        "SpiritReserved": 235,
                        "SpiritUnreserved": -96,
                        "SpiritCalculated": True,
                        "FireResist": 75.0,
                        "ColdResist": 75.0,
                        "LightningResist": 75.0,
                        "ChaosResist": 20.0,
                        "spiritBreakdown": [
                            {
                                "label": "Eternal Rage",
                                "groupIndex": 1,
                                "totalReserved": 0,
                                "flatReserved": 0,
                                "itemGranted": True,
                                "noReservation": True,
                                "sourceItemName": "Bear Talisman",
                                "weaponSet": "Both",
                            },
                            {
                                "label": "Eternal Rage",
                                "groupIndex": 2,
                                "totalReserved": 100,
                                "flatReserved": 100,
                                "itemGranted": False,
                                "noReservation": False,
                                "weaponSet": "Both",
                            },
                            {
                                "label": "Herald of Ice",
                                "groupIndex": 3,
                                "totalReserved": 30,
                                "flatReserved": 30,
                                "itemGranted": False,
                                "noReservation": False,
                                "weaponSet": "Both",
                            },
                        ],
                    },
                    "skills": {
                        "socketGroups": [
                            {"index": 1, "enabled": True, "gems": []},
                            {"index": 2, "enabled": True, "gems": []},
                            {"index": 3, "enabled": True, "gems": []},
                        ],
                        "spiritReservations": [
                            {
                                "groupIndex": 1,
                                "skillName": "Eternal Rage",
                                "enabled": True,
                                "weaponSet": "Both",
                                "totalReserved": 0,
                                "itemGranted": True,
                                "noReservation": True,
                                "sourceItemName": "Bear Talisman",
                            },
                            {
                                "groupIndex": 2,
                                "skillName": "Eternal Rage",
                                "enabled": True,
                                "weaponSet": "Both",
                                "totalReserved": 100,
                            },
                            {
                                "groupIndex": 3,
                                "skillName": "Herald of Ice",
                                "enabled": True,
                                "weaponSet": "Both",
                                "totalReserved": 30,
                            },
                        ],
                    },
                    "items": [],
                    "tree": {"allocatedCount": 100},
                    "config": {"unselectedQuestRewards": []},
                }
            if method == "probe_spirit_impacts":
                return {
                    "slot": p.get("slot", "main"),
                    "impacts": {
                        "herald of ice": {
                            "dpsPct": 8.2,
                            "ehpPct": 3.3,
                            "manaRegenPct": 0.0,
                            "lifeRegenPct": 0.0,
                        }
                    },
                    "spiritSources": [
                        {
                            "sourceType": "Quest",
                            "sourceLabel": "Quest:Act 1: Freythorn",
                            "amount": 30.0,
                            "modType": "BASE",
                        },
                        {
                            "sourceType": "Item",
                            "sourceLabel": "Test Amulet (Amulet)",
                            "amount": 39.0,
                            "modType": "BASE",
                        },
                    ],
                }
            raise AssertionError(f"Unexpected RPC: {method}({p})")

    svc = BuildService(bridge=_FastSpiritMockBridge(), owns_bridge=False)  # type: ignore[arg-type]
    rep = optimize_spirit_reservations(svc, slot="main")

    methods_called = [m for m, _ in calls]
    assert methods_called == ["get_build_summary", "probe_spirit_impacts"]
    probe_params = calls[1][1]
    probed_indices = [g["groupIndex"] for g in probe_params["equippedGroups"]]
    assert 2 not in probed_indices, "Manual duplicate group #2 should be skipped from probing"
    assert 3 in probed_indices
    assert rep.duplicate_granted_skills == ["Eternal Rage"]
    assert len(rep.spirit_sources) == 2
    assert any(
        s.skill_name == "Herald of Ice" and "+8.2% DPS" in s.rationale
        for s in rep.selected_skills
    )


def test_anoint_fast_rpc_uses_skip_paths_and_rank_anoint_candidates() -> None:
    """`_rank_anoints_fast` uses `search_nodes(skipPaths=True, anointableOnly=True)` and
    single-RPC `rank_anoint_candidates` instead of 45x `diff_passive_nodes`.
    """
    calls: list[tuple[str, dict[str, Any]]] = []

    class _FastAnointMockBridge:
        request_timeout: float = 15.0

        def call(
            self,
            method: str,
            params: Mapping[str, Any] | None = None,
            timeout: float | None = None,
        ) -> dict[str, Any]:
            p = dict(params or {})
            calls.append((method, p))
            if method == "get_build_summary":
                return {
                    "character": {"level": 97, "className": "Huntress", "ascendancyName": "Amazon"},
                    "stats": {
                        "EffectiveDPS": 200000.0,
                        "CombinedDPS": 200000.0,
                        "FullDPS": 0.0,
                        "TotalEHP": 20000.0,
                        "Life": 1800.0,
                        "EnergyShield": 200.0,
                        "CritChance": 45.0,
                        "CritMultiplier": 3.5,
                    },
                    "skills": {"mainSkillName": "Ice Shot", "socketGroups": []},
                    "items": [
                        {"slot": "Weapon 1", "type": "Bow", "baseName": "Heavy Bow", "raw": ""}
                    ],
                    "tree": {"allocatedCount": 100},
                    "config": {"input": {}},
                }
            if method == "search_nodes":
                assert p.get("skipPaths") is True
                assert p.get("anointableOnly") is True
                return {
                    "nodes": [
                        {
                            "id": 1001,
                            "name": "Alpha Notable",
                            "type": "Notable",
                            "allocated": False,
                            "recipe": ["Ire", "Greed", "Fear"],
                            "stats": ["30% increased Attack Damage"],
                        },
                        {
                            "id": 1002,
                            "name": "Beta Notable",
                            "type": "Notable",
                            "allocated": False,
                            "recipe": ["Envy", "Despair", "Isolation"],
                            "stats": ["15% increased Attack Speed"],
                        },
                    ]
                }
            if method == "call_batch":
                sub_calls = p.get("calls") or []
                assert len(sub_calls) == 1
                assert sub_calls[0]["method"] == "rank_anoint_candidates"
                sub_p = sub_calls[0]["params"]
                node_ids = sub_p["nodeIds"]
                deltas = {1001: 12000.0, 1002: 24000.0}
                return {
                    "results": [
                        {
                            "ok": True,
                            "method": "rank_anoint_candidates",
                            "result": {
                                "slot": "main",
                                "stat": "EffectiveDPS",
                                "baseValue": 200000.0,
                                "results": [
                                    {
                                        "nodeId": nid,
                                        "ok": True,
                                        "after": 200000.0 + deltas[nid],
                                        "delta": deltas[nid],
                                        "pct": deltas[nid] / 200000.0 * 100.0,
                                    }
                                    for nid in node_ids
                                ],
                            },
                        }
                    ]
                }
            raise AssertionError(f"Unexpected RPC: {method}({p})")

    svc = BuildService(bridge=_FastAnointMockBridge(), owns_bridge=False)  # type: ignore[arg-type]
    ranked = rank_passive_upgrades(svc, slot="main", mode="anoint", top_n=5)

    assert [m for m, _ in calls] == [
        "get_build_summary",
        "search_nodes",
        "call_batch",
    ]
    assert [u.name for u in ranked] == ["Beta Notable", "Alpha Notable"]
    assert ranked[0].single_node_delta == 24000.0
    assert ranked[0].single_node_pct == pytest.approx(12.0)


def test_single_slot_runes_short_circuits_noop_equipped_candidate() -> None:
    """Candidate rune matching currently equipped runes is scored 0.0 without sending to PoB2."""
    sent_batch_ids: list[str] = []

    class _RuneMockBridge:
        request_timeout: float = 15.0

        def call(
            self,
            method: str,
            params: Mapping[str, Any] | None = None,
            timeout: float | None = None,
        ) -> dict[str, Any]:
            p = dict(params or {})
            if method == "get_build_summary":
                return {
                    "character": {"level": 97, "className": "Huntress", "ascendancyName": "Amazon"},
                    "stats": {
                        "EffectiveDPS": 200000.0,
                        "TotalEHP": 20000.0,
                        "Life": 1800.0,
                        "EnergyShield": 200.0,
                        "FireResist": 75.0,
                        "ColdResist": 75.0,
                        "LightningResist": 75.0,
                        "ChaosResist": 60.0,
                        "Spirit": 100,
                        "SpiritUnreserved": 10,
                    },
                    "skills": {"socketGroups": []},
                    "tree": {"allocatedCount": 100},
                    "items": [
                        {
                            "slot": "Weapon 1",
                            "name": "Test Bow",
                            "baseName": "Heavy Bow",
                            "type": "Bow",
                            "runeSockets": 2,
                            "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                            "raw": (
                                "Rarity: RARE\nTest Bow\nHeavy Bow\nSockets: S S\n"
                                "Rune: Greater Iron Rune\nRune: Greater Iron Rune\nImplicits: 0\n"
                            ),
                        }
                    ],
                }
            if method == "diff_items_batch":
                assert p.get("omitBefore") is True
                assert p.get("skipWarnings") is True
                items = p.get("items") or []
                sent_batch_ids.extend(str(it["id"]) for it in items)
                return {
                    "results": [
                        {
                            "ok": True,
                            "id": it["id"],
                            "label": it["label"],
                            "delta": {
                                "EffectiveDPS": (
                                    5000.0 if it["id"] == "Greater Vision Rune" else -1000.0
                                ),
                                "TotalEHP": 0.0,
                                "SpiritUnreserved": 0.0,
                            },
                            "pctChange": {
                                "EffectiveDPS": 2.5 if it["id"] == "Greater Vision Rune" else -0.5,
                                "TotalEHP": 0.0,
                            },
                            "after": {
                                "EffectiveDPS": 205000.0,
                                "TotalEHP": 20000.0,
                                "FireResist": 75.0,
                                "ColdResist": 75.0,
                                "LightningResist": 75.0,
                                "ChaosResist": 60.0,
                            },
                        }
                        for it in items
                    ]
                }
            raise AssertionError(f"Unexpected RPC: {method}({p})")

    svc = BuildService(bridge=_RuneMockBridge(), owns_bridge=False)  # type: ignore[arg-type]
    rep = optimize_rune_sockets(svc, slot="main", equip_slot="Weapon 1", offline_prices=True)

    assert "Greater Iron Rune" not in sent_batch_ids, "No-op already-equipped rune must skip RPC"
    assert "Greater Vision Rune" in sent_batch_ids
    by_name = {c.augment_name: c for c in rep.slot_candidates}
    assert by_name["Greater Iron Rune"].dps_delta == 0.0
    assert by_name["Greater Iron Rune"].dps_pct == 0.0
    assert rep.slot_candidates[0].augment_name == "Greater Vision Rune"


def test_real_pob2_r3_all_four_fast_solvers_parity_speed_and_zero_cow_drift(
    shared_pob_service: BuildService,
) -> None:
    """Live headless PoB2 end-to-end verification of all 4 fast solvers on Build A and Build B:
    exact accuracy parity, sub-target latency, `--apply` integrity, and 0.00% CoW drift.
    """
    slot_a = "r3_fast_a"
    slot_a_apply = "r3_fast_a_apply"
    slot_b = "r3_fast_b"
    try:
        code_a = _load_fixture_code("ninja-2026-10-11-huntress-amazon-ice-shot-182e794cb5d9")
        code_b = _load_fixture_code("abyssal-lich-01")
        stats_a0 = shared_pob_service.load_build(code_a, slot=slot_a)

        # 1. Fast `pob spirit` on Build A (-96 -> +4, 0 DPS loss)
        t0 = time.perf_counter()
        rep_sp = optimize_spirit_reservations(shared_pob_service, slot=slot_a)
        dt_sp = (time.perf_counter() - t0) * 1000.0
        assert dt_sp < 2500.0, f"pob spirit took {dt_sp:.1f} ms (expected <2500 ms)"
        assert rep_sp.unreserved_after == 4
        assert rep_sp.reserved_after == 135
        assert rep_sp.duplicate_granted_skills == ["Eternal Rage"]
        assert len(rep_sp.spirit_sources) >= 4
        assert sum(s.amount for s in rep_sp.spirit_sources) == pytest.approx(139.0)
        selected_names = {s.skill_name for s in rep_sp.selected_skills}
        assert {"Eternal Rage", "Rhoa Mount", "Berserk", "Herald of Ice"} <= selected_names

        # 2. Fast `pob nodes --mode anoint` on Build A (exact top-5)
        t0 = time.perf_counter()
        anoints = rank_passive_upgrades(shared_pob_service, slot=slot_a, mode="anoint", top_n=10)
        dt_anoint = (time.perf_counter() - t0) * 1000.0
        assert dt_anoint < 3000.0, f"anoint took {dt_anoint:.1f} ms (expected <3000 ms)"
        assert [u.name for u in anoints[:5]] == [
            "Marked for Sickness",
            "Stimulants",
            "Stand and Deliver",
            "Spray and Pray",
            "Fulmination",
        ]
        # Cross-check #1 exact DPS against diff_passive_nodes
        diff_top = shared_pob_service.diff_passive_nodes(
            add_node_ids=[anoints[0].node_id], slot=slot_a
        )
        assert anoints[0].single_node_delta == pytest.approx(
            float(diff_top["delta"]["EffectiveDPS"]), abs=1.0
        )

        # Defence stat anoint still works cleanly
        ehp_anoints = rank_passive_upgrades(
            shared_pob_service, slot=slot_a, mode="anoint", stat="TotalEHP", top_n=5
        )
        assert len(ehp_anoints) >= 3 and ehp_anoints[0].single_node_delta > 0

        # 4. Fast `pob runes --equip-slot` on Build A (Weapon 1 & Body Armour)
        t0 = time.perf_counter()
        rep_w1 = optimize_rune_sockets(
            shared_pob_service, slot=slot_a, equip_slot="Weapon 1", offline_prices=True
        )
        dt_w1 = (time.perf_counter() - t0) * 1000.0
        assert dt_w1 < 2500.0, f"runes Weapon 1 took {dt_w1:.1f} ms"
        assert rep_w1.slot_candidates[0].augment_name == "Greater Vision Rune"
        assert rep_w1.slot_candidates[0].dps_pct == pytest.approx(10.197, abs=0.05)

        t0 = time.perf_counter()
        rep_ba = optimize_rune_sockets(
            shared_pob_service, slot=slot_a, equip_slot="Body Armour", offline_prices=True
        )
        dt_ba = (time.perf_counter() - t0) * 1000.0
        assert dt_ba < 2500.0, f"runes Body Armour took {dt_ba:.1f} ms"
        assert rep_ba.slot_candidates[0].augment_name == "Greater Ward Rune"
        assert rep_ba.slot_candidates[0].ehp_pct == pytest.approx(586.343, abs=0.5)

        # Zero CoW drift on Build A after all solvers
        stats_a1 = shared_pob_service.get_stats(slot=slot_a)
        assert stats_a1.effective_dps == stats_a0.effective_dps
        assert stats_a1.total_ehp == stats_a0.total_ehp
        assert stats_a1.spirit_unreserved == stats_a0.spirit_unreserved

        # Verify `--apply` on isolated clone produces +4 Spirit with 0 DPS loss
        shared_pob_service.load_build(code_a, slot=slot_a_apply)
        rep_sp_apply = optimize_spirit_reservations(
            shared_pob_service, slot=slot_a_apply, apply=True
        )
        assert rep_sp_apply.applied is True
        assert rep_sp_apply.pob_verified_unreserved_after == 4
        st_apply_after = shared_pob_service.get_stats(slot=slot_a_apply)
        assert st_apply_after.effective_dps == pytest.approx(stats_a0.effective_dps, rel=1e-6)

        # 3. Fast `pob radius-jewels` on 16-socket Build B (exact top-3, zero drift)
        stats_b0 = shared_pob_service.load_build(code_b, slot=slot_b)
        t0 = time.perf_counter()
        rep_rad = rank_radius_jewels(shared_pob_service, slot=slot_b, top_n=10)
        dt_rad = (time.perf_counter() - t0) * 1000.0
        assert dt_rad < 5000.0, f"radius-jewels took {dt_rad:.1f} ms"
        assert len(rep_rad.candidates) == 10
        assert rep_rad.candidates[0].socket_node_id == 55190
        assert "Fulmination" in rep_rad.candidates[0].ring_notables
        assert rep_rad.candidates[0].delta == pytest.approx(338779.49, abs=10.0)
        assert rep_rad.candidates[1].socket_node_id == 61419
        assert "Stormbreaker" in rep_rad.candidates[1].ring_notables

        # Against the Darkness path also works cleanly
        rep_atd = rank_radius_jewels(
            shared_pob_service, "Against the Darkness", slot=slot_b, top_n=5
        )
        assert len(rep_atd.candidates) >= 1

        # Zero CoW drift on Build B
        stats_b1 = shared_pob_service.get_stats(slot=slot_b)
        assert stats_b1.effective_dps == stats_b0.effective_dps
        assert stats_b1.total_ehp == stats_b0.total_ehp
    finally:
        for sl in (slot_a, slot_a_apply, slot_b):
            try:
                shared_pob_service.delete_slot(sl)
            except Exception:
                pass
