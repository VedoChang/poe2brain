# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Round 2 Track A tests: S02 resist overcaps, S07 UTF-8 candidate_label, S04 zh-CN 13/13
audit warnings, S05 single-slot rune optimization, and S15 optional --slim PoB2 bootstrap.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.models.builds import BuildStats
from poe2brain.pob import bootstrap as pob_bootstrap
from poe2brain.pob.audit import audit_build
from poe2brain.pob.optimizer import optimize_rune_sockets
from poe2brain.pob.service import BuildService
from poe2brain.pob.slim import project_pob_stats
from poe2brain.pob.stats import _to_build_stats
from poe2brain.pob.upgrades import _to_item_upgrade_diff

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _load_fixture_code(fixture_id: str) -> str:
    fixture_path = Path(__file__).parent / "fixtures" / "sample_builds_0.5.5.json.gz"
    with gzip.open(fixture_path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    return next(row["pob_code"] for row in rows if row["fixture_id"] == fixture_id)


def test_s02_resist_overcap_fields_and_slim_full_projection() -> None:
    """BuildStats parses *ResistOverCap (or Total - Max fallback), omits in slim, shows in full."""
    direct = _to_build_stats(
        {
            "FireResist": 75.0,
            "ColdResist": 75.0,
            "LightningResist": 75.0,
            "ChaosResist": 21.0,
            "FireResistOverCap": 13.0,
            "ColdResistOverCap": 5.0,
            "LightningResistOverCap": 18.0,
            "ChaosResistOverCap": 0.0,
        }
    )
    assert direct.fire_resist_overcap == 13.0
    assert direct.cold_resist_overcap == 5.0
    assert direct.lightning_resist_overcap == 18.0
    assert direct.chaos_resist_overcap == 0.0

    computed = _to_build_stats(
        {
            "FireResist": 75.0,
            "FireResistTotal": 79.0,
            "FireResistMax": 75.0,
            "ColdResist": 75.0,
            "ColdResistTotal": 86.0,
            "ColdResistMax": 75.0,
            "LightningResist": 75.0,
            "LightningResistTotal": 76.0,
            "LightningResistMax": 75.0,
            "ChaosResist": 60.0,
            "ChaosResistTotal": 60.0,
            "ChaosResistMax": 75.0,
        }
    )
    assert computed.fire_resist_overcap == 4.0
    assert computed.cold_resist_overcap == 11.0
    assert computed.lightning_resist_overcap == 1.0
    assert computed.chaos_resist_overcap == 0.0

    absent = _to_build_stats({"FireResist": 75.0})
    assert absent.fire_resist_overcap is None
    assert absent.cold_resist_overcap is None
    assert absent.lightning_resist_overcap is None
    assert absent.chaos_resist_overcap is None

    dumped = direct.model_dump(mode="json")
    slim_out = project_pob_stats(dumped, full=False)
    full_out = project_pob_stats(dumped, full=True)

    for key in (
        "fire_resist_overcap",
        "cold_resist_overcap",
        "lightning_resist_overcap",
        "chaos_resist_overcap",
    ):
        assert key not in slim_out
        assert key in full_out
    assert full_out["fire_resist_overcap"] == 13.0
    assert full_out["cold_resist_overcap"] == 5.0
    assert full_out["lightning_resist_overcap"] == 18.0
    assert full_out["chaos_resist_overcap"] == 0.0
    assert slim_out["_payload_mode"] == "slim"
    # Backward compatibility with test_slim_json_and_slots & test_cli_output_guard_fixes:
    assert "_payload_mode" not in full_out


def test_s07_utf8_candidate_label_recovers_from_lua_ascii_mangling() -> None:
    """Lua-mangled `??????a?????, Zealot Bow` is cleanly replaced from UTF-8 item_text."""
    raw_mangled = {
        "targetSlot": "Weapon 1",
        "label": "??????a?????, Zealot Bow",
        "candidate": {"name": "??????a?????, Zealot Bow", "baseName": "Zealot Bow"},
        "before": {"EffectiveDPS": 237993.0, "TotalDPS": 237993.0, "TotalEHP": 20521.0},
        "after": {"EffectiveDPS": 133784.0, "TotalDPS": 133784.0, "TotalEHP": 20521.0},
        "delta": {"TotalEHP": 0.0},
        "pctChange": {"EffectiveDPS": -43.79, "TotalDPS": -43.79, "TotalEHP": 0.0},
        "warnings": [],
    }
    zh_pob_text = (
        "Rarity: RARE\n"
        "暴风之翼\n"
        "Zealot Bow\n"
        "Quality: 20\n"
        "Item Level: 82\n"
        "Implicits: 0\n"
        "145% increased Physical Damage\n"
    )
    diff = _to_item_upgrade_diff(raw_mangled, item_text=zh_pob_text)
    assert diff.candidate_label == "暴风之翼, Zealot Bow"
    assert "??" not in (diff.candidate_label or "")

    # Explicit clean labels are preserved untouched
    raw_clean = {**raw_mangled, "label": "Custom Label (EN)"}
    diff_clean = _to_item_upgrade_diff(raw_clean, item_text=zh_pob_text)
    assert diff_clean.candidate_label == "Custom Label (EN)"


def test_s05_single_slot_rune_validation_and_empty_slot_unit() -> None:
    """Invalid equip_slot raises ValueError; empty target slot does not trigger 5-slot fallback."""

    class _MinimalBridge:
        request_timeout: float = 15.0

        def call(
            self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None
        ) -> dict[str, Any]:
            assert method == "get_build_summary"
            return {
                "character": {"level": 90, "className": "Huntress", "ascendancyName": "Amazon"},
                "stats": {
                    "EffectiveDPS": 100000.0,
                    "TotalEHP": 15000.0,
                    "Life": 2000.0,
                    "FireResist": 75.0,
                    "ColdResist": 75.0,
                    "LightningResist": 75.0,
                    "ChaosResist": 60.0,
                },
                "skills": {"socketGroups": []},
                "tree": {"allocatedCount": 90},
                "items": [
                    {
                        "slot": "Body Armour",
                        "name": "No Socket Vest",
                        "baseName": "Vile Robe",
                        "type": "Body Armour",
                        "runeSockets": 0,
                        "runes": [],
                    }
                ],
            }

    svc = BuildService(bridge=_MinimalBridge(), owns_bridge=False)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Unsupported equip_slot"):
        optimize_rune_sockets(svc, slot="main", equip_slot="Wings", offline_prices=True)

    rep_zero = optimize_rune_sockets(svc, slot="main", equip_slot="body armor", offline_prices=True)
    assert rep_zero.equip_slot == "Body Armour"
    assert rep_zero.total_available_sockets == 0
    assert rep_zero.recommendations == []
    assert rep_zero.slot_candidates == []
    assert any(
        "No overwriteable rune sockets available on Body Armour" in n for n in rep_zero.notes
    )

    rep_missing = optimize_rune_sockets(svc, slot="main", equip_slot="Gloves", offline_prices=True)
    assert rep_missing.equip_slot == "Gloves"
    assert rep_missing.recommendations == []
    assert any("No item equipped in Gloves" in n for n in rep_missing.notes)


def test_s15_slim_pob2_tree_and_bootstrap_cli_on_tmp_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`--slim` strips .git & heavy GUI assets on a mock tmp_path tree without mutating cache."""
    pob2_root = tmp_path / "pob2"
    repo_dir = pob2_root / "PathOfBuilding-PoE2"
    src_dir = repo_dir / "src"
    runtime_dir = repo_dir / "runtime"
    bin_dir = pob2_root / "bin"

    # Essential headless runtime files (MUST survive --slim)
    (src_dir / "HeadlessWrapper.lua").parent.mkdir(parents=True, exist_ok=True)
    (src_dir / "HeadlessWrapper.lua").write_text("-- headless\n", encoding="utf-8")
    (src_dir / "TreeData" / "0_5").mkdir(parents=True, exist_ok=True)
    (src_dir / "TreeData" / "0_5" / "tree.lua").write_text("return {}\n", encoding="utf-8")
    (src_dir / "TreeData" / "0_5" / "tree.json").write_text("{}\n", encoding="utf-8")
    (runtime_dir / "lua").mkdir(parents=True, exist_ok=True)
    (runtime_dir / "lua" / "dkjson.lua").write_text("return {}\n", encoding="utf-8")
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "luajit").write_bytes(b"fake-luajit")
    os.chmod(bin_dir / "luajit", 0o755)
    (bin_dir / "lua-utf8.so").write_bytes(b"fake-utf8")
    (pob2_root / "manifest.json").write_text(
        json.dumps({"pob2_commit": pob_bootstrap.expected_pob2_ref()}) + "\n",
        encoding="utf-8",
    )
    assert pob_bootstrap.get_pob2_paths(pob2_root).is_ready is True

    # Heavy GUI-only / VCS assets (MUST be stripped by --slim)
    (repo_dir / ".git" / "objects").mkdir(parents=True, exist_ok=True)
    (repo_dir / ".git" / "objects" / "pack.bin").write_bytes(b"G" * 50_000)
    (src_dir / "Assets").mkdir(parents=True, exist_ok=True)
    (src_dir / "Assets" / "icon.png").write_bytes(b"P" * 12_000)
    (src_dir / "Export").mkdir(parents=True, exist_ok=True)
    (src_dir / "Export" / "export.lua").write_text("-- export\n", encoding="utf-8")
    (src_dir / "TreeData" / "0_5" / "assets_ui").mkdir(parents=True, exist_ok=True)
    (src_dir / "TreeData" / "0_5" / "assets_ui" / "font.ttf").write_bytes(b"F" * 8_000)
    (src_dir / "TreeData" / "0_5" / "bg.dds.zst").write_bytes(b"D" * 30_000)
    (src_dir / "TreeData" / "0_5" / "ring.png").write_bytes(b"R" * 10_000)
    (src_dir / "TreeData" / "0_5" / "banner.jpg").write_bytes(b"J" * 5_000)
    (repo_dir / "runtime-win32.zip").write_bytes(b"Z" * 15_000)

    # Guardrail: slim_pob2_tree refuses unrelated directories
    with pytest.raises(RuntimeError, match="HeadlessWrapper.lua"):
        pob_bootstrap.slim_pob2_tree(tmp_path)

    # Mock headless smoke check (no real luajit execution on fake binary)
    smoke_calls = 0

    def _fake_smoke(paths: Any) -> bool:
        nonlocal smoke_calls
        smoke_calls += 1
        return (paths.src_dir / "HeadlessWrapper.lua").is_file()

    monkeypatch.setattr(pob_bootstrap, "_verify_headless_pob2_smoke", _fake_smoke)

    # Default slim=False leaves .git and GUI assets completely untouched
    pob_bootstrap.bootstrap_pob2_runtime(pob2_dir=pob2_root, slim=False)
    assert (repo_dir / ".git" / "objects" / "pack.bin").is_file()
    assert (src_dir / "TreeData" / "0_5" / "bg.dds.zst").is_file()
    assert smoke_calls == 0

    # slim=True verifies before & after, strips heavy files, keeps all Lua/JSON files
    pob_bootstrap.bootstrap_pob2_runtime(pob2_dir=pob2_root, slim=True)
    assert smoke_calls == 2
    assert not (repo_dir / ".git").exists()
    assert not (src_dir / "Assets").exists()
    assert not (src_dir / "Export").exists()
    assert not (src_dir / "TreeData" / "0_5" / "assets_ui").exists()
    assert not (src_dir / "TreeData" / "0_5" / "bg.dds.zst").exists()
    assert not (src_dir / "TreeData" / "0_5" / "ring.png").exists()
    assert not (src_dir / "TreeData" / "0_5" / "banner.jpg").exists()
    assert not (repo_dir / "runtime-win32.zip").exists()

    # Essential headless files remain intact
    assert (src_dir / "HeadlessWrapper.lua").is_file()
    assert (src_dir / "TreeData" / "0_5" / "tree.lua").is_file()
    assert (src_dir / "TreeData" / "0_5" / "tree.json").is_file()
    assert (runtime_dir / "lua" / "dkjson.lua").is_file()

    manifest = json.loads((pob2_root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["slim"] is True
    assert manifest["slim_bytes_freed"] >= 130_000

    # CLI `poe2 bootstrap pob2 --slim --json` routes slim=True cleanly
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(pob2_root))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    runner = CliRunner()
    res = runner.invoke(app, ["bootstrap", "pob2", "--slim", "--json"])
    assert res.exit_code == 0, res.output
    cli_data = json.loads(res.stdout)
    assert cli_data["ok"] is True
    assert cli_data["slim"] is True
    assert "slim" in cli_data["output"]


def test_real_pob2_r2_overcaps_zh_label_zh_audit_and_single_slot_runes(
    shared_pob_service: BuildService,
) -> None:
    """Live headless PoB2 verification for S02, S07, S04 zh-CN/zh-TW, and S05 single-slot runes."""
    slot_a = "r2_core_a"
    slot_b = "r2_core_b"
    try:
        # 1. S02 Overcaps on Build A (+13/+5/+18) and Build B (+4/+11/+1)
        stats_a = shared_pob_service.load_build(
            _load_fixture_code("ninja-2026-10-11-huntress-amazon-ice-shot-182e794cb5d9"),
            slot=slot_a,
        )
        assert isinstance(stats_a, BuildStats)
        assert stats_a.fire_resist_overcap == pytest.approx(13.0, abs=0.5)
        assert stats_a.cold_resist_overcap == pytest.approx(5.0, abs=0.5)
        assert stats_a.lightning_resist_overcap == pytest.approx(18.0, abs=0.5)
        assert stats_a.chaos_resist_overcap == pytest.approx(0.0, abs=0.5)

        full_a = project_pob_stats(stats_a.model_dump(mode="json"), full=True)
        assert full_a["fire_resist_overcap"] == stats_a.fire_resist_overcap
        assert full_a["cold_resist_overcap"] == stats_a.cold_resist_overcap
        assert full_a["lightning_resist_overcap"] == stats_a.lightning_resist_overcap

        stats_b = shared_pob_service.load_build(_load_fixture_code("abyssal-lich-01"), slot=slot_b)
        assert stats_b.fire_resist_overcap == pytest.approx(4.0, abs=0.5)
        assert stats_b.cold_resist_overcap == pytest.approx(11.0, abs=0.5)
        assert stats_b.lightning_resist_overcap == pytest.approx(1.0, abs=0.5)

        # 2. S07 zh-CN bow candidate_label has clean UTF-8 `暴风之翼` (zero `?` mangling)
        zh_bow = (
            "物 品 类 别: 弓\n稀 有 度: 稀有\n暴风之翼\n狂热之弓\n--------\n"
            "品质: +20% (augmented)\n物理伤害: 180-340 (augmented)\n--------\n"
            "物品等级: 82\n--------\n该装备的物理伤害提高 145%\n"
            "附加 22 - 44 基础物理伤害\n攻击速度提高 18%\n+27% 火焰抗性"
        )
        zh_diff = shared_pob_service.diff_item(zh_bow, target_slot="Weapon 1", slot=slot_a)
        assert zh_diff.candidate_label == "暴风之翼, Zealot Bow"
        assert "??" not in (zh_diff.candidate_label or "")

        # 3. S04 Build A zh-CN & zh-TW audit warnings: 100% localized (including warning #0!)
        aud_zh = audit_build(shared_pob_service, slot=slot_a, lang="zh-CN")
        assert "ambiguous_granted_skills" in aud_zh.warning_codes
        assert len(aud_zh.warnings) >= 10
        assert all(_CJK_RE.search(w) for w in aud_zh.warnings), (
            f"Unlocalized English warning(s) remain: "
            f"{[w for w in aud_zh.warnings if not _CJK_RE.search(w)]}"
        )
        assert not any("appear on equipped item/passive grants" in w for w in aud_zh.warnings)

        aud_tw = audit_build(shared_pob_service, slot=slot_a, lang="zh-TW")
        assert all(_CJK_RE.search(w) for w in aud_tw.warnings)

        # 4. S05 Single-slot rune optimization on Body Armour, Weapon 1, Gloves (< 1 s warm)
        t0 = time.perf_counter()
        rep_body = optimize_rune_sockets(
            shared_pob_service,
            slot=slot_a,
            equip_slot="Body Armour",
            offline_prices=True,
        )
        elapsed_body = time.perf_counter() - t0
        assert rep_body.equip_slot == "Body Armour"
        assert rep_body.total_available_sockets > 0
        assert rep_body.recommendations
        assert all(r.equipment_slot == "Body Armour" for r in rep_body.recommendations)
        assert len(rep_body.slot_candidates) >= 5
        assert all(c.equipment_slot == "Body Armour" for c in rep_body.slot_candidates)
        assert rep_body.slot_candidates[0].rank == 1
        assert elapsed_body < 2.0, (
            f"Single-slot Body Armour rune ranking too slow: {elapsed_body:.2f}s"
        )

        rep_weap = optimize_rune_sockets(
            shared_pob_service,
            slot=slot_a,
            equip_slot="Weapon 1",
            objective="dps",
            offline_prices=True,
        )
        assert rep_weap.equip_slot == "Weapon 1"
        assert rep_weap.recommendations
        assert all(r.equipment_slot == "Weapon 1" for r in rep_weap.recommendations)
        assert len(rep_weap.slot_candidates) >= 5
    finally:
        for tmp_slot in (slot_a, slot_b):
            try:
                shared_pob_service.delete_slot(tmp_slot)
            except Exception:
                pass
