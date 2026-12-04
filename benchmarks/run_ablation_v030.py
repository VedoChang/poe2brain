# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Reproducible controlled ablation & v0.2.10-vs-v0.3.0 benchmark runner.

Runs 5 controlled per-component ablations offline (zero LLM API calls):
  1. Crafting Bellman MDP vs myopic greedy `cost/p` across 6 real crafts
  2. Rules-in-code + slim `.md` vs prose-only (`91 KB`) context bytes & enforcement rate
  3. Warm CLI PoB2 auto-daemon ON vs OFF latency (mean / p50 wall time)
  4. Swap brick filter + `min_spirit` auto-infer ON vs OFF
  5. Currency-floor exemption + Patch 0.5 Magic Alchemy ON vs OFF

Usage:
    uv run python benchmarks/run_ablation_v030.py --json
    uv run python benchmarks/run_ablation_v030.py --baseline-json baseline.json --out results.json
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

import poe2brain  # noqa: E402
from poe2brain.config import GameRealm, get_preferred_language  # noqa: E402
from poe2brain.crafting.next_step import recommend_craft_next  # noqa: E402
from poe2brain.crafting.planner import CraftingPlanner  # noqa: E402
from poe2brain.crafting.pool import (  # noqa: E402
    CraftingMod,
    CraftingState,
    ItemRarity,
    ModPoolEngine,
    RemovedLeverError,
)
from poe2brain.filters.neversink import NeverSinkAdapter  # noqa: E402
from poe2brain.mcp import filter_tools, knowledge_tools, ninja_tools, pob_tools  # noqa: E402
from poe2brain.mcp.common import _safe_tool_call, mcp  # noqa: E402
from poe2brain.models.builds import BuildStats, SlotStatWeights  # noqa: E402
from poe2brain.models.common import SaleType  # noqa: E402
from poe2brain.models.trade import TradeListing  # noqa: E402
from poe2brain.pob.service import BuildService  # noqa: E402
from poe2brain.pob.stats import _to_build_stats  # noqa: E402
from poe2brain.pob.upgrades import _to_item_upgrade_diff, find_live_slot_upgrades  # noqa: E402
from poe2brain.trade.trade2_client import summarize_price_check  # noqa: E402

MAGIC_COLD_GEMINI_BOW = """Item Class: Bows
Rarity: Magic
Crystalising Gemini Bow
--------
Item Level: 82
--------
Adds 76 to 118 Cold Damage
"""


# ---------------------------------------------------------------------------
# Ablation 1: Crafting Bellman MDP vs Myopic Greedy cost/p (6 real crafts)
# ---------------------------------------------------------------------------


def run_ablation_crafting_bellman(
    baseline_v0210: dict[str, Any] | None = None,
) -> dict[str, Any]:
    eng = ModPoolEngine()
    planner = CraftingPlanner(pool_engine=eng)
    base_craft = (baseline_v0210 or {}).get("crafting", {})

    def _run_plan(base: str, ilvl: int, targets: list[str], key: str) -> dict[str, Any]:
        t0 = time.perf_counter()
        plan = planner.plan_craft(base, ilvl=ilvl, target_mods=targets, n_sims=1000, seed=42)
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        v0210_entry = base_craft.get(key) or {}
        v0210_cost = v0210_entry.get("expected_cost_exalted")
        speedup_cost = (
            round(v0210_cost / plan.expected_cost_exalted, 2)
            if isinstance(v0210_cost, (int, float)) and plan.expected_cost_exalted > 0
            else None
        )
        return {
            "base": base,
            "ilvl": ilvl,
            "targets": targets,
            "bellman_v030": {
                "expected_cost_exalted": round(plan.expected_cost_exalted, 2),
                "p50_cost_exalted": round(plan.p50_cost_exalted, 2),
                "p80_cost_exalted": round(plan.p80_cost_exalted, 2),
                "p95_cost_exalted": round(plan.p95_cost_exalted, 2),
                "wall_ms": wall_ms,
                "steps": [
                    {
                        "when_state": s.when_state,
                        "action": s.recommended_action,
                        "p": round(s.transition_probability, 6),
                        "cost_ex": round(s.step_cost_exalted, 2),
                    }
                    for s in plan.policy_steps
                ],
                "warnings": list(plan.warnings),
            },
            "greedy_v0210": {
                "expected_cost_exalted": v0210_cost,
                "steps": v0210_entry.get("steps"),
            }
            if v0210_entry
            else None,
            "cost_reduction_factor": speedup_cost,
        }

    def _run_next_ablation(targets: list[str], key: str) -> dict[str, Any]:
        report = recommend_craft_next(
            eng,
            planner,
            item_text=MAGIC_COLD_GEMINI_BOW,
            target_mods=targets,
            offline_prices=True,
        )
        # Controlled myopic ablation on the EXACT same candidate options:
        # rank strictly by naive `action_cost_ex / hit_probability` ignoring miss cost.
        viable = [o for o in report.options if o.hit_probability > 0]
        myopic_sorted = sorted(
            viable, key=lambda o: o.action_cost_ex / max(o.hit_probability, 1e-12)
        )
        myopic_top = myopic_sorted[0] if myopic_sorted else None
        bellman_top = report.recommended_option
        return {
            "targets": targets,
            "bellman_v030_top": {
                "action": bellman_top.action_label if bellman_top else None,
                "action_cost_ex": round(bellman_top.action_cost_ex, 3) if bellman_top else None,
                "hit_probability": round(bellman_top.hit_probability, 6) if bellman_top else None,
                "expected_total_cost_ex": round(bellman_top.expected_total_cost_ex, 2)
                if bellman_top and getattr(bellman_top, "expected_total_cost_ex", None) is not None
                else None,
                "miss_cost_ex": round(bellman_top.miss_cost_ex, 2)
                if bellman_top and getattr(bellman_top, "miss_cost_ex", None) is not None
                else None,
            },
            "myopic_greedy_top": {
                "action": myopic_top.action_label if myopic_top else None,
                "naive_cost_over_p": round(
                    myopic_top.action_cost_ex / max(myopic_top.hit_probability, 1e-12), 3
                )
                if myopic_top
                else None,
                "true_bellman_total_cost_ex": round(myopic_top.expected_total_cost_ex, 2)
                if myopic_top and getattr(myopic_top, "expected_total_cost_ex", None) is not None
                else None,
            },
            "v0210_recommended": (base_craft.get(key) or {}).get("recommended"),
            "warnings": list(report.warnings),
        }

    return {
        "craft_1_bow_cold_t3crit_plan": _run_plan(
            "Gemini Bow",
            82,
            ["ColdDamage", "t3 CriticalStrikeChanceIncrease"],
            "bow_plan_cold_t3crit",
        ),
        "craft_2_bow_next_t3crit": _run_next_ablation(
            ["ColdDamage", "t3 CriticalStrikeChanceIncrease"], "bow_next_t3crit"
        ),
        "craft_3_bow_next_t1crit": _run_next_ablation(
            ["ColdDamage", "CriticalStrikeChanceIncrease"], "bow_next_t1crit"
        ),
        "craft_4_bow_cold_t1crit_plan": _run_plan(
            "Gemini Bow", 82, ["ColdDamage", "CriticalStrikeChanceIncrease"], "bow_plan_cold_t1crit"
        ),
        "craft_5_wand_plus5_cast_plan": _run_plan(
            "Dueling Wand",
            82,
            ["+5 to Level of all Spell Skills", "IncreasedCastSpeed"],
            "wand_plan_plus5_cast",
        ),
        "craft_6_boots_35ms_es_plan": _run_plan(
            "Sekhema Sandals", 82, ["MovementVelocity", "DefencesPercent"], "boots_plan_35ms_es"
        ),
    }


# ---------------------------------------------------------------------------
# Ablation 2: Rules-in-Code + Slim .md vs Prose-Only (91 KB)
# ---------------------------------------------------------------------------


def run_ablation_rules_in_code(
    baseline_v0210: dict[str, Any] | None = None,
) -> dict[str, Any]:
    parent_agents = REPO_ROOT.parent / "AGENTS.md"
    poe2_agents = REPO_ROOT / "AGENTS.md"
    skill_md = REPO_ROOT / ".agents/skills/poe2brain/SKILL.md"
    refs_dir = REPO_ROOT / ".agents/skills/poe2brain/references"
    cn_realm = REPO_ROOT / "docs/zh/CN_REALM.md"

    ref_files = {p.name: p.stat().st_size for p in sorted(refs_dir.glob("*.md"))}
    skill_text = skill_md.read_text(encoding="utf-8") if skill_md.is_file() else ""
    cn_linked_in_skill = "CN_REALM.md" in skill_text

    poe2_internal = poe2_agents.stat().st_size + skill_md.stat().st_size + sum(ref_files.values())
    active_context_bytes = (
        (parent_agents.stat().st_size if parent_agents.is_file() else 0)
        + poe2_internal
        + (cn_realm.stat().st_size if cn_linked_in_skill and cn_realm.is_file() else 0)
    )
    mcp_instr_bytes = len((getattr(mcp, "instructions", "") or "").encode("utf-8"))

    v0210_total = (
        (baseline_v0210 or {}).get("context_bytes", {}).get("total_context_md_bytes", 91305)
    )
    v0210_internal = (
        (baseline_v0210 or {}).get("context_bytes", {}).get("poe2brain_internal_md_bytes", 83405)
    )

    # Programmatic enforcement audit across 10 rules previously only in prose
    eng = ModPoolEngine()
    planner = CraftingPlanner(pool_engine=eng)
    bow = eng.resolve_base("Gemini Bow")
    cold_entry = eng.resolve_target(bow.poe2db_slug, "ColdDamage", ilvl=82).matching_entries[0]
    crit_target = eng.resolve_target(bow.poe2db_slug, "CriticalStrikeChanceIncrease", ilvl=82)
    rare_1mod = CraftingState(
        base=bow, ilvl=82, rarity=ItemRarity.RARE, mods=(CraftingMod.from_entry(cold_entry),)
    )

    checks: dict[str, bool] = {}

    # Rule 1: Bone x Base-Class guard
    try:
        eng.evaluate_action(rare_1mod, set(crit_target.matching_mod_ids), "Preserved Rib")
        checks["bone_base_class_guard"] = False
    except ValueError as exc:
        checks["bone_base_class_guard"] = "jawbone" in str(exc).lower()

    # Rule 2: PoE1 RemovedLeverError
    try:
        eng.evaluate_action(rare_1mod, set(crit_target.matching_mod_ids), "Orb of Scouring")
        checks["poe1_removed_lever_error"] = False
    except RemovedLeverError:
        checks["poe1_removed_lever_error"] = True
    except Exception:
        checks["poe1_removed_lever_error"] = False

    # Rule 3: 5-mod Fracture warning
    phys_entry = eng.resolve_target(
        bow.poe2db_slug, "LocalPhysicalDamagePercent", ilvl=82
    ).matching_entries[0]
    acc_entry = eng.resolve_target(
        bow.poe2db_slug, "LocalAccuracyRating", ilvl=82
    ).matching_entries[0]
    ias_entry = eng.resolve_target(
        bow.poe2db_slug, "IncreasedAttackSpeed", ilvl=82
    ).matching_entries[0]
    five_mod = CraftingState(
        base=bow,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=(
            CraftingMod.from_entry(cold_entry),
            CraftingMod.from_entry(phys_entry),
            CraftingMod.from_entry(acc_entry),
            CraftingMod.from_entry(crit_target.matching_entries[0]),
            CraftingMod.from_entry(ias_entry),
        ),
    )
    frac_ev = eng.evaluate_action(five_mod, {cold_entry.mod_id}, "Fracturing Orb")
    checks["five_mod_fracture_warning"] = any(
        tok in frac_ev.notes.lower() for tok in ("4-mod", "suboptimal", "25%", "warning")
    )

    # Rule 4: Omitted-tier Essence guarantee warning
    next_t1 = recommend_craft_next(
        eng,
        planner,
        item_text=MAGIC_COLD_GEMINI_BOW,
        target_mods=["ColdDamage", "CriticalStrikeChanceIncrease"],
        offline_prices=True,
    )
    checks["omitted_tier_essence_warning"] = any("Seeking" in w for w in next_t1.warnings)

    # Rule 5: MCP lang persistence (zero hardcoded lang="en")
    hardcoded_en = 0
    for mod in (pob_tools, ninja_tools, knowledge_tools, filter_tools):
        for name, fn in inspect.getmembers(mod, inspect.isfunction):
            if name.startswith("poe2_"):
                sig = inspect.signature(fn)
                if "lang" in sig.parameters and sig.parameters["lang"].default == "en":
                    hardcoded_en += 1
    checks["mcp_lang_no_hardcoded_en"] = hardcoded_en == 0

    # Rule 6: CN init -> auto zh-CN & _runtime_notices on unset realm
    with tempfile.TemporaryDirectory(prefix="p2b_abl_r6_") as tmp:
        old_cache = os.environ.get("POE2BRAIN_CACHE_DIR")
        old_lang = os.environ.pop("POE2BRAIN_LANG", None)
        old_realm = os.environ.pop("POE2BRAIN_REALM", None)
        try:
            os.environ["POE2BRAIN_CACHE_DIR"] = tmp
            unset_out = _safe_tool_call(lambda: {"ok": True})
            has_notice = "_runtime_notices" in unset_out
            knowledge_tools.poe2_init(realm=GameRealm.CN)
            auto_zh = get_preferred_language() == "zh-CN"
            checks["runtime_notices_and_cn_auto_zh"] = has_notice and auto_zh
        finally:
            if old_cache is None:
                os.environ.pop("POE2BRAIN_CACHE_DIR", None)
            else:
                os.environ["POE2BRAIN_CACHE_DIR"] = old_cache
            if old_lang is not None:
                os.environ["POE2BRAIN_LANG"] = old_lang
            if old_realm is not None:
                os.environ["POE2BRAIN_REALM"] = old_realm

    # Rule 7: Single-step audit_build(skill_group=...)
    checks["audit_build_skill_group_param"] = (
        "skill_group" in inspect.signature(BuildService.audit_build).parameters
    )

    # Rule 8: BuildStats import_warnings (skill_group_mismatch & dewater_recommended)
    st = _to_build_stats(
        {
            "EffectiveDPS": 10000.0,
            "CalculatedSkillGroup": 2,
            "SourceSkillGroup": 1,
        },
        skills={"sourceSocketGroup": 1, "mainSocketGroup": 2, "socketGroups": []},
        config={"enemyIsBoss": "None", "customMods": "+50% more Damage"},
    )
    joined_iw = " ".join(st.import_warnings).lower()
    checks["pob_stats_mismatch_and_dewater_warnings"] = ("mismatch" in joined_iw) and (
        "dewater" in joined_iw
    )

    # Rule 9: Filter restyle default base_only=True & overwrite block
    adapter = NeverSinkAdapter()
    base_only_default = (
        inspect.signature(NeverSinkAdapter.restyle_and_heal).parameters["base_only"].default is True
    )
    overwrite_blocked = False
    with tempfile.TemporaryDirectory(prefix="p2b_abl_r9_") as tmp:
        src = Path(tmp) / "src.filter"
        src.write_text('Show\n    Class == "Currency"\n    SetFontSize 40\n', encoding="utf-8")
        try:
            adapter.restyle_and_heal(
                source_filter_path=src, output_path=src, theme="default", use_live_economy=False
            )
        except Exception:
            overwrite_blocked = True
    checks["filter_base_only_and_overwrite_guard"] = base_only_default and overwrite_blocked

    # Rule 10: Trade 1-securable whisper-fixer defense
    t_res = summarize_price_check(
        [
            TradeListing(
                listing_id="w1",
                base_type="Gemini Bow",
                account_name="f1",
                price_amount=10,
                price_currency="exalted",
                price_exalted=10.0,
                sale_type=SaleType.WHISPER,
            ),
            TradeListing(
                listing_id="s1",
                base_type="Gemini Bow",
                account_name="s1",
                price_amount=100,
                price_currency="exalted",
                price_exalted=100.0,
                sale_type=SaleType.SECURABLE,
                fee=2500,
            ),
        ],
        league="Forbidden Rites",
    )
    checks["trade_1_securable_fixer_defense"] = (
        bool(t_res.fixer_warnings)
        and (getattr(t_res, "recommended_market_value_exalted", None) or 0.0) >= 90.0
    )

    passed = sum(1 for v in checks.values() if v)
    return {
        "context_bytes": {
            "v0210_total_context_bytes": v0210_total,
            "v030_active_context_bytes": active_context_bytes,
            "reduction_pct": round((1.0 - active_context_bytes / v0210_total) * 100.0, 2),
            "v0210_poe2brain_internal_bytes": v0210_internal,
            "v030_poe2brain_internal_bytes": poe2_internal,
            "internal_reduction_pct": round((1.0 - poe2_internal / v0210_internal) * 100.0, 2),
            "poe2brain_agents_bytes": poe2_agents.stat().st_size,
            "skill_md_bytes": skill_md.stat().st_size,
            "references_bytes": sum(ref_files.values()),
            "references_breakdown": ref_files,
            "cn_realm_linked_in_skill": cn_linked_in_skill,
            "mcp_instructions_bytes": mcp_instr_bytes,
        },
        "programmatic_enforcement": {
            "passed": passed,
            "total": len(checks),
            "pass_rate_pct": round((passed / len(checks)) * 100.0, 1),
            "v0210_prose_only_pass_count": 0,
            "checks": checks,
        },
    }


# ---------------------------------------------------------------------------
# Ablation 3: Warm CLI PoB2 Auto-Daemon ON vs OFF Latency
# ---------------------------------------------------------------------------


def run_ablation_pob_daemon_latency() -> dict[str, Any]:
    fixture_xml = str(REPO_ROOT / "benchmarks/fixtures/amazon_ice_shot_0_5_5.xml")
    pob2_dir = str((Path.home() / ".cache" / "poe2brain" / "pob2").resolve())
    cli_code = "from poe2brain.cli import app; app(prog_name='poe2')"

    def _measure(auto_daemon: bool) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix=f"p2b_abl_d{int(auto_daemon)}_") as tmp:
            env = os.environ.copy()
            env.pop("PYTEST_CURRENT_TEST", None)
            env.pop("POE2BRAIN_POB_SOCKET", None)
            env["POE2BRAIN_CACHE_DIR"] = tmp
            env["POE2BRAIN_POB2_DIR"] = pob2_dir
            env["POE2BRAIN_POB_AUTO_DAEMON"] = "1" if auto_daemon else "0"
            env["POE2BRAIN_DISABLE_UPDATE_CHECK"] = "1"
            try:
                times: list[float] = []
                rcs: list[int] = []
                for idx in range(4):
                    args = (
                        ["pob", "load", fixture_xml, "--slot", "bench", "--json"]
                        if idx == 0
                        else ["pob", "stats", "--slot", "bench", "--json"]
                    )
                    t0 = time.perf_counter()
                    proc = subprocess.run(
                        [sys.executable, "-c", cli_code, *args],
                        env=env,
                        text=True,
                        capture_output=True,
                        timeout=60,
                    )
                    times.append(round(time.perf_counter() - t0, 3))
                    rcs.append(proc.returncode)
                return {
                    "returncodes": rcs,
                    "call1_load_s": times[0],
                    "call2_stats_s": times[1],
                    "call3_stats_s": times[2],
                    "call4_stats_s": times[3],
                    "warm_mean_s": round(statistics.mean(times[1:]), 3),
                    "warm_p50_s": round(statistics.median(times[1:]), 3),
                }
            finally:
                stop_code = (
                    "from poe2brain.pob.daemon import stop_background_daemon; "
                    "stop_background_daemon()"
                )
                subprocess.run(
                    [sys.executable, "-c", stop_code],
                    env=env,
                    capture_output=True,
                    timeout=15,
                )

    off = _measure(auto_daemon=False)
    on = _measure(auto_daemon=True)
    speedup_p50 = round(off["warm_p50_s"] / max(on["warm_p50_s"], 0.001), 2)
    speedup_mean = round(off["warm_mean_s"] / max(on["warm_mean_s"], 0.001), 2)
    return {
        "daemon_off": off,
        "daemon_on": on,
        "warm_p50_speedup_x": speedup_p50,
        "warm_mean_speedup_x": speedup_mean,
    }


# ---------------------------------------------------------------------------
# Ablation 4: Swap Brick Filter + min_spirit Auto-Infer ON vs OFF
# ---------------------------------------------------------------------------


def run_ablation_swap_brick_filter() -> dict[str, Any]:
    before = {
        "EffectiveDPS": 100_000.0,
        "TotalDPS": 100_000.0,
        "TotalEHP": 25_000.0,
        "SpiritUnreserved": 10,
        "FireResist": 75.0,
        "ColdResist": 75.0,
        "LightningResist": 75.0,
        "ChaosResist": 50.0,
    }
    raw_candidates = [
        (
            "brick_spirit",
            {
                "targetSlot": "Body Armour",
                "label": "Glass Cannon (+40k DPS, -35 Spirit)",
                "before": before,
                "after": {
                    **before,
                    "EffectiveDPS": 140_000.0,
                    "TotalDPS": 140_000.0,
                    "SpiritUnreserved": -35,
                },
                "delta": {"EffectiveDPS": 40_000.0, "TotalDPS": 40_000.0, "SpiritUnreserved": -45},
                "pctChange": {"EffectiveDPS": 40.0, "TotalDPS": 40.0, "TotalEHP": 0.0},
                "warnings": ["Spirit unreserved drops to -35 (below 0)"],
            },
        ),
        (
            "brick_resist",
            {
                "targetSlot": "Body Armour",
                "label": "Resist Trap (+28k DPS, 52% ColdRes)",
                "before": before,
                "after": {
                    **before,
                    "EffectiveDPS": 128_000.0,
                    "TotalDPS": 128_000.0,
                    "ColdResist": 52.0,
                },
                "delta": {"EffectiveDPS": 28_000.0, "TotalDPS": 28_000.0, "ColdResist": -23.0},
                "pctChange": {"EffectiveDPS": 28.0, "TotalDPS": 28.0, "TotalEHP": 0.0},
                "warnings": ["Cold Resistance drops to 52% (uncapped)"],
            },
        ),
        (
            "clean_upgrade",
            {
                "targetSlot": "Body Armour",
                "label": "Clean Upgrade (+12k DPS, +2 Spirit)",
                "before": before,
                "after": {
                    **before,
                    "EffectiveDPS": 112_000.0,
                    "TotalDPS": 112_000.0,
                    "SpiritUnreserved": 12,
                },
                "delta": {"EffectiveDPS": 12_000.0, "TotalDPS": 12_000.0, "SpiritUnreserved": 2},
                "pctChange": {"EffectiveDPS": 12.0, "TotalDPS": 12.0, "TotalEHP": 0.0},
                "warnings": [],
            },
        ),
    ]
    diffs = [_to_item_upgrade_diff(raw, price_exalted=20.0) for _, raw in raw_candidates]

    # OFF (naive raw DPS ranking without brick demotion or min_spirit auto-inference)
    naive_ranked = sorted(
        zip([cid for cid, _ in raw_candidates], diffs, strict=True),
        key=lambda pair: pair[1].full_dps_delta,
        reverse=True,
    )

    # ON (live v0.3.0 find_live_slot_upgrades with stubbed trade search)
    import poe2brain.trade.upgrade_queries as uq_mod

    captured_queries: list[Any] = []
    orig_search = uq_mod.search_upgrade_listings

    def _stub_search(_client: Any, queries: list[tuple[str, dict[str, Any]]], **_kw: Any) -> Any:
        captured_queries.extend(queries)
        page = SimpleNamespace(id="q_abl", trade_url="https://example.org/q", total=3)
        listings = [
            TradeListing(
                listing_id=cid,
                item_name=cid,
                base_type="Sleek Jacket",
                account_name=f"seller_{cid}",
                price_amount=20,
                price_currency="exalted",
                price_exalted=20.0,
                sale_type=SaleType.SECURABLE,
                fee=500,
                pob_item_text=(
                    f"Rarity: RARE\n{cid}\nSleek Jacket\nImplicits: 0\n+10 to Maximum Life"
                ),
            )
            for cid, _ in raw_candidates
        ]
        return (
            [("broad", queries[0][1], page)],
            {cid: "https://example.org/q" for cid, _ in raw_candidates},
            listings,
            {},
        )

    class _StubBridge:
        def call(self, method: str, _params: dict[str, Any] | None = None) -> dict[str, Any]:
            assert method == "diff_items_batch"
            return {
                "results": [{"ok": True, "id": cid, **raw} for cid, raw in raw_candidates]
            }

    class _StubSvc:
        _trade_client = object()
        bridge = _StubBridge()

        def compute_slot_trade_weights(self, slot_name: str, **_kw: Any) -> SlotStatWeights:
            return SlotStatWeights(
                equipment_slot=slot_name,
                metric="FullDPS",
                trade2_weighted_filter={
                    "query": {
                        "status": {"option": "securable"},
                        "stats": [],
                        "filters": {
                            "type_filters": {"filters": {"category": {"option": "armour.chest"}}}
                        },
                    }
                },
            )

        def get_stats(self, _slot: str = "main") -> BuildStats:
            return BuildStats(
                level=90,
                spirit_total=150,
                spirit_reserved=140,
                spirit_unreserved=10,
                spirit_calculated=True,
            )

        def inspect_build(self, _slot: str = "main", **_kw: Any) -> dict[str, Any]:
            return {
                "items": [
                    {
                        "slot": "Body Armour",
                        "name": "Equipped Vest",
                        "base": "Sleek Jacket",
                        "raw": (
                            "Rarity: RARE\nEquipped Vest\nSleek Jacket\nImplicits: 0\n+45 to Spirit"
                        ),
                    }
                ],
                "stats": self.get_stats(_slot),
            }

        def diff_items_batch(self, _items: list[dict[str, Any]], **_kw: Any) -> list[Any]:
            return diffs

    uq_mod.search_upgrade_listings = _stub_search  # type: ignore[assignment]
    try:
        report = find_live_slot_upgrades(
            _StubSvc(),  # type: ignore[arg-type]
            "Body Armour",
            min_spirit=0,
            normalize_craft_topoff=False,
        )
    finally:
        uq_mod.search_upgrade_listings = orig_search

    broad_json = json.dumps(captured_queries[0][1]) if captured_queries else ""
    return {
        "filter_off_naive_dps": {
            "rank_1_id": naive_ranked[0][0],
            "rank_1_is_brick": naive_ranked[0][1].is_brick,
            "rank_1_dps_delta": naive_ranked[0][1].full_dps_delta,
            "min_spirit_inferred": 0,
        },
        "filter_on_v030": {
            "rank_1_id": report.candidates[0].listing.listing_id,
            "rank_1_is_brick": report.candidates[0].upgrade_diff.is_brick,
            "rank_1_dps_delta": report.candidates[0].upgrade_diff.full_dps_delta,
            "ranked_order": [c.listing.listing_id for c in report.candidates],
            "brick_flags": {
                c.listing.listing_id: c.upgrade_diff.is_brick for c in report.candidates
            },
            "warnings_preserved_count": sum(
                len(c.upgrade_diff.warnings) for c in report.candidates
            ),
            "min_spirit_auto_inferred_in_query": ('"min": 35' in broad_json),
            "min_spirit_warning": next(
                (w for w in report.warnings if "min_spirit=35" in w), None
            ),
        },
    }


# ---------------------------------------------------------------------------
# Ablation 5: Currency-Floor Exemption + Magic Alchemy ON vs OFF
# ---------------------------------------------------------------------------


def run_ablation_floor_and_magic_alchemy() -> dict[str, Any]:
    eng = ModPoolEngine()
    boots = eng.resolve_base("Sekhema Sandals")
    boots_state = CraftingState(base=boots, ilvl=82, rarity=ItemRarity.RARE)

    # Currency-floor exemption ON (actual PoE2 0.5.5 GGG rule via eligible_pool)
    elig_on = eng.eligible_pool(boots_state, source_pool="normal", min_mod_level=50)
    fams_on = {m.family_id for m, _ in elig_on}
    total_w_on = sum(w for _, w in elig_on)
    ms_w_on = sum(w for m, w in elig_on if m.mod_id == "MovementVelocity6")

    # Controlled OFF: strict `required_level >= 50` without low-cap family exemption
    all_normal = eng.eligible_pool(boots_state, source_pool="normal", min_mod_level=1)
    elig_strict_off = [(m, w) for m, w in all_normal if m.required_level >= 50]
    fams_off = {m.family_id for m, _ in elig_strict_off}
    total_w_off = sum(w for _, w in elig_strict_off)
    ms_w_off = sum(w for m, w in elig_strict_off if m.mod_id == "MovementVelocity6")

    # Magic Alchemy ON (v0.3.0) vs OFF (v0.2.10 Normal-only bug)
    bow = eng.resolve_base("Gemini Bow")
    cold_entry = eng.resolve_target(bow.poe2db_slug, "ColdDamage", ilvl=82).matching_entries[0]
    crit_target = eng.resolve_target(bow.poe2db_slug, "CriticalStrikeChanceIncrease", ilvl=82)
    magic_bow = CraftingState(
        base=bow, ilvl=82, rarity=ItemRarity.MAGIC, mods=(CraftingMod.from_entry(cold_entry),)
    )
    alch_ev = eng.evaluate_action(magic_bow, set(crit_target.matching_mod_ids), "Orb of Alchemy")
    mc_rares = 0
    mc_mod_counts: list[int] = []
    for seed in range(20):
        out = eng.sample_transition(
            magic_bow,
            "Orb of Alchemy",
            None,
            set(crit_target.matching_mod_ids),
            random.Random(seed),
        )
        if out.rarity == ItemRarity.RARE:
            mc_rares += 1
        mc_mod_counts.append(len(out.mods))

    return {
        "currency_floor_exemption": {
            "off_strict_floor_50": {
                "eligible_families": len(fams_off),
                "has_energy_shield_regen_lvl48": "EnergyShieldRegeneration" in fams_off,
                "total_weight": total_w_off,
                "p_35ms": round(ms_w_off / max(total_w_off, 1), 6),
            },
            "on_ggg_family_exemption": {
                "eligible_families": len(fams_on),
                "has_energy_shield_regen_lvl48": "EnergyShieldRegeneration" in fams_on,
                "preserved_low_cap_families": sorted(fams_on - fams_off),
                "total_weight": total_w_on,
                "p_35ms": round(ms_w_on / max(total_w_on, 1), 6),
            },
        },
        "magic_alchemy_patch_05": {
            "off_v0210_normal_only": {
                "evaluate_hit_prob": 0.0,
                "sample_transition_rare_rate": 0.0,
                "sample_mean_mods": 1.0,
            },
            "on_v030_magic_reroll": {
                "evaluate_hit_prob": round(alch_ev.hit_probability, 6),
                "sample_transition_rare_rate": round(mc_rares / 20.0, 2),
                "sample_mean_mods": round(statistics.mean(mc_mod_counts), 2),
            },
        },
    }


def run_all_ablations(baseline_path: Path | None = None) -> dict[str, Any]:
    baseline_v0210 = (
        json.loads(baseline_path.read_text(encoding="utf-8"))
        if baseline_path and baseline_path.is_file()
        else None
    )
    return {
        "poe2brain_version": poe2brain.__version__,
        "ablation_1_crafting_bellman_vs_greedy": run_ablation_crafting_bellman(baseline_v0210),
        "ablation_2_rules_in_code_vs_prose": run_ablation_rules_in_code(baseline_v0210),
        "ablation_3_pob_daemon_latency": run_ablation_pob_daemon_latency(),
        "ablation_4_swap_brick_filter": run_ablation_swap_brick_filter(),
        "ablation_5_floor_exemption_and_magic_alchemy": run_ablation_floor_and_magic_alchemy(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run v0.3.0 controlled ablations offline.")
    parser.add_argument(
        "--baseline-json", type=Path, default=None, help="Saved v0.2.10 baseline JSON"
    )
    parser.add_argument("--out", type=Path, default=None, help="Write JSON report to path")
    parser.add_argument("--json", action="store_true", help="Print JSON output to stdout")
    args = parser.parse_args()

    result = run_all_ablations(args.baseline_json)
    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")
    if args.json or not args.out:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
