# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression tests for PoE2 1.0-readiness architectural invariants (P0 + P2)."""

from __future__ import annotations

import gzip
import json
import sys
import zipfile
from pathlib import Path

import pytest

from poe2brain import config
from poe2brain.filters import grammar
from poe2brain.knowledge.meta import MetaService
from poe2brain.pob.bootstrap import _candidate_github_urls
from poe2brain.setup import updater


def _write_mock_1_0_tree(tmp_path: Path) -> Path:
    raw = {
        "classes": [
            {
                "name": "Duelist",
                "base_str": 15,
                "base_dex": 15,
                "base_int": 7,
                "ascendancies": [
                    {"id": "Slayer", "name": "Slayer"},
                    {"id": "Gladiator", "name": "Gladiator"},
                ],
            },
            {
                "name": "Shadow",
                "base_str": 7,
                "base_dex": 15,
                "base_int": 15,
                "ascendancies": [
                    {"id": "Assassin", "name": "Assassin"},
                    {"id": "Infiltrator", "name": "Infiltrator"},
                ],
            },
        ],
        "nodes": {
            "1": {
                "skill": 1,
                "name": "Duelist",
                "classStartIndex": 0,
                "out": ["10"],
                "in": [],
            },
            "10": {
                "skill": 10,
                "name": "Slayer",
                "ascendancyName": "Slayer",
                "isAscendancyStart": True,
                "out": ["11"],
                "in": ["1"],
            },
            "11": {
                "skill": 11,
                "name": "Bane of Legends",
                "ascendancyName": "Slayer",
                "isNotable": True,
                "stats": ["20% more Damage with Hits against Unique Enemies"],
                "out": [],
                "in": ["10"],
            },
            "20": {
                "skill": 20,
                "name": "Assassin",
                "ascendancyName": "Assassin",
                "isAscendancyStart": True,
                "out": ["21"],
                "in": [],
            },
            "21": {
                "skill": 21,
                "name": "Ambush and Assassinate",
                "ascendancyName": "Assassin",
                "isNotable": True,
                "stats": ["+100% to Critical Damage Bonus"],
                "out": [],
                "in": ["20"],
            },
            "30": {
                "skill": 30,
                "name": "Infiltrator",
                "ascendancyName": "Infiltrator",
                "isAscendancyStart": True,
                "out": [],
                "in": [],
            },
            "40": {
                "skill": 40,
                "name": "Gladiator",
                "ascendancyName": "Gladiator",
                "isAscendancyStart": True,
                "out": [],
                "in": [],
            },
        },
    }
    tree_path = tmp_path / "1_0" / "tree.json"
    tree_path.parent.mkdir(parents=True, exist_ok=True)
    tree_path.write_text(json.dumps(raw), encoding="utf-8")
    return tree_path


def test_meta_live_tree_wins_over_poe1_trap_guard_for_1_0_classes(tmp_path: Path) -> None:
    svc = MetaService(tree_path=_write_mock_1_0_tree(tmp_path))

    duelist_ascs = svc.list_ascendancies(class_name="Duelist")
    assert {a.name for a in duelist_ascs} == {"Slayer", "Gladiator"}

    shadow_insp = svc.inspect_ascendancy("Shadow")
    assert shadow_insp.matched_kind == "class"
    assert shadow_insp.class_name == "Shadow"
    assert {a.name for a in shadow_insp.ascendancies} == {"Assassin", "Infiltrator"}

    assassin_insp = svc.inspect_ascendancy("Assassin")
    assert assassin_insp.matched_kind == "ascendancy"
    assert assassin_insp.primary is not None
    assert assassin_insp.primary.name == "Assassin"

    assert svc._resolve_character_class_and_ascendancy("Duelist") == ("Duelist", None)
    assert svc._resolve_character_class_and_ascendancy("Slayer") == ("Duelist", "Slayer")
    assert svc._resolve_character_class_and_ascendancy("Assassin") == ("Shadow", "Assassin")
    # Classes genuinely absent from the loaded tree still raise trap guidance
    with pytest.raises(LookupError, match="Scion"):
        svc.inspect_ascendancy("Scion")


def test_target_gamedata_db_path_has_no_stale_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "poe2_0.5.5.sqlite").write_bytes(b"old")
    monkeypatch.setattr(config, "BUNDLED_DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "POE2_PATCH", "1.0.0")
    monkeypatch.delenv("POE2BRAIN_PATCH", raising=False)

    assert config.get_target_gamedata_db_path() == tmp_path / "poe2_1.0.0.sqlite"
    assert config.get_gamedata_db_path() == tmp_path / "poe2_0.5.5.sqlite"


def test_filter_metadata_loader_falls_back_on_patch_bump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fdir = tmp_path / "filter"
    fdir.mkdir()
    (fdir / "item_classes_0.5.5.json").write_text(
        json.dumps({"patch": "0.5.5", "item_classes": {"Bow": "Bows"}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(grammar, "BUNDLED_DATA_DIR", tmp_path)
    monkeypatch.setattr(grammar, "POE2_PATCH", "1.0.0")

    loaded = grammar._load_filter_metadata_json()
    assert loaded["item_classes"]["Bow"] == "Bows"


def test_sync_gamedata_zh_seed_fallback_and_stale_db_prune(tmp_path: Path) -> None:
    scripts_dir = str(config.REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import sync_gamedata  # type: ignore[import-not-found]

    old_seed = tmp_path / "zh_localization_0.5.5.json.gz"
    with gzip.open(old_seed, "wt", encoding="utf-8") as gz:
        json.dump({"patch": "0.5.5", "build_names": {}}, gz)
    assert sync_gamedata._resolve_zh_localization_seed(tmp_path, patch="1.0.0") == old_seed

    old_db = tmp_path / "poe2_0.5.5.sqlite"
    new_db = tmp_path / "poe2_1.0.0.sqlite"
    old_db.write_bytes(b"old")
    new_db.write_bytes(b"new")
    pruned = sync_gamedata._prune_stale_gamedata_dbs(new_db)
    assert pruned == [old_db]
    assert not old_db.exists()
    assert new_db.exists()


def test_cn_gitcode_always_precedes_exported_github_mirror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("POE2BRAIN_GITHUB_MIRROR", "https://ghfast.top/")
    raw = "https://github.com/lifan-builds/poe2brain/releases/download/v0.3.2/pob2-engine.zip"
    urls = _candidate_github_urls(raw, cn=True)
    assert urls[0] == "https://gitcode.com/lifan-builds/poe2brain/releases/download/v0.3.2/pob2-engine.zip"
    assert f"https://ghfast.top/{raw}" in urls
    assert f"https://gh-proxy.com/{raw}" in urls


def test_archive_upgrade_rolls_back_on_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "install"
    (root / "src").mkdir(parents=True)
    (root / "data").mkdir(parents=True)
    (root / "src" / "keep.py").write_text("old_src", encoding="utf-8")
    (root / "data" / "keep.db").write_text("old_data", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname="poe2brain"\n', encoding="utf-8")

    zip_path = tmp_path / "new.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("poe2brain-main/pyproject.toml", '[project]\nname="poe2brain"\n')
        zf.writestr("poe2brain-main/src/keep.py", "new_src")
        zf.writestr("poe2brain-main/data/keep.db", "new_data")

    orig_rename = Path.rename

    def _fail_on_data_rename(self: Path, target: Path) -> Path:
        if self == root / "data":
            raise PermissionError("WinError 32 simulated lock")
        return orig_rename(self, target)

    import httpx

    zip_bytes = zip_path.read_bytes()
    orig_client = httpx.Client

    def _mock_client(*args: object, **kwargs: object) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(
            lambda _req: httpx.Response(200, content=zip_bytes)
        )
        return orig_client(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "rename", _fail_on_data_rename)
    monkeypatch.setattr(updater.httpx, "Client", _mock_client)

    with pytest.raises(RuntimeError, match="File locked during upgrade"):
        updater._refresh_archive_checkout(root, archive_urls=["https://example.test/main.zip"])

    # src/ must be rolled back intact instead of deleted
    assert (root / "src" / "keep.py").read_text(encoding="utf-8") == "old_src"
    assert (root / "data" / "keep.db").read_text(encoding="utf-8") == "old_data"
