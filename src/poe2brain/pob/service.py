# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import atexit
import re
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

import httpx

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.http import Poe2HttpClient
from poe2brain.models.builds import (
    BuildSlotComparison,
    BuildStats,
    CalcBreakdownReport,
    DewateredAudit,
    GoldRespecEstimate,
    HcRipAuditReport,
    ItemUpgradeDiff,
    MegalomaniacSearchReport,
    RadiusJewelRankingReport,
    RuneOptimizationReport,
    SlotStatWeights,
    SupportGemRankingReport,
)
from poe2brain.pob.audit import (
    _CONDITIONAL_PADDING_SUPPORTS as _CONDITIONAL_PADDING_SUPPORTS,
)
from poe2brain.pob.audit import (
    _detect_conditional_support_padding as _detect_conditional_support_padding,
)
from poe2brain.pob.audit import (
    audit_build as _audit_build,
)
from poe2brain.pob.bridge import (
    Pob2Bridge,
    Pob2BridgeError,
    close_default_pob2_bridge,
    get_default_pob2_bridge,
)
from poe2brain.pob.fix_gaps import GapFixReport
from poe2brain.pob.fix_gaps import fix_build_gaps as _fix_build_gaps
from poe2brain.pob.hc_audit import (
    _evaluate_hc_rip_risks as _evaluate_hc_rip_risks,
)
from poe2brain.pob.hc_audit import (
    audit_hc_rip_risks as _audit_hc_rip_risks,
)
from poe2brain.pob.local_sync import build_input_file
from poe2brain.pob.optimizer import (
    LIQUID_EMOTION_BY_RECIPE_TOKEN as LIQUID_EMOTION_BY_RECIPE_TOKEN,
)
from poe2brain.pob.optimizer import (
    AnointSsfTier as AnointSsfTier,
)
from poe2brain.pob.optimizer import (
    PassiveNodeUpgrade as PassiveNodeUpgrade,
)
from poe2brain.pob.optimizer import (
    PassiveTreeSearchReport as PassiveTreeSearchReport,
)
from poe2brain.pob.optimizer import (
    _resolve_anoint_emotions as _resolve_anoint_emotions,
)
from poe2brain.pob.optimizer import (
    _rewrite_item_runes as _rewrite_item_runes,
)
from poe2brain.pob.optimizer import (
    diff_passive_nodes as _diff_passive_nodes,
)
from poe2brain.pob.optimizer import (
    explain_calc as _explain_calc,
)
from poe2brain.pob.optimizer import (
    find_megalomaniac_upgrades as _find_megalomaniac_upgrades,
)
from poe2brain.pob.optimizer import (
    optimize_rune_sockets as _optimize_rune_sockets,
)
from poe2brain.pob.optimizer import (
    rank_passive_upgrades as _rank_passive_upgrades,
)
from poe2brain.pob.optimizer import (
    rank_radius_jewels as _rank_radius_jewels,
)
from poe2brain.pob.optimizer import (
    rank_support_gems as _rank_support_gems,
)
from poe2brain.pob.optimizer import (
    search_passive_tree as _search_passive_tree,
)
from poe2brain.pob.spirit import SpiritObjective, SpiritOptimizationReport
from poe2brain.pob.spirit import optimize_spirit_reservations as _optimize_spirit_reservations
from poe2brain.pob.stats import (
    _active_skill_names as _active_skill_names,
)
from poe2brain.pob.stats import (
    _elemental_resistances as _elemental_resistances,
)
from poe2brain.pob.stats import (
    _parse_int_stat as _parse_int_stat,
)
from poe2brain.pob.stats import (
    _spirit_reading as _spirit_reading,
)
from poe2brain.pob.stats import (
    _to_build_stats as _to_build_stats,
)
from poe2brain.pob.tree_ops import (
    PassivePruneReport,
    PassiveWheelReport,
    SteinerTreeReport,
    WeaponSetTreeReport,
)
from poe2brain.pob.tree_ops import (
    analyze_weapon_set_tree as _analyze_weapon_set_tree,
)
from poe2brain.pob.tree_ops import (
    prune_passive_nodes as _prune_passive_nodes,
)
from poe2brain.pob.tree_ops import (
    rank_passive_wheels as _rank_passive_wheels,
)
from poe2brain.pob.tree_ops import (
    solve_steiner_tree as _solve_steiner_tree,
)
from poe2brain.pob.upgrades import (
    ASCENDANCY_RESPEC_MULTIPLIER_0_5_5 as ASCENDANCY_RESPEC_MULTIPLIER_0_5_5,
)
from poe2brain.pob.upgrades import (
    ATLAS_PASSIVE_RESPEC_GOLD_0_5_5 as ATLAS_PASSIVE_RESPEC_GOLD_0_5_5,
)
from poe2brain.pob.upgrades import (
    GOLD_RESPEC_PRICES_0_5_5 as GOLD_RESPEC_PRICES_0_5_5,
)
from poe2brain.pob.upgrades import (
    LiveSlotUpgradeReport as LiveSlotUpgradeReport,
)
from poe2brain.pob.upgrades import (
    LiveUpgradeCandidate as LiveUpgradeCandidate,
)
from poe2brain.pob.upgrades import (
    _classify_topoff_slot_profile as _classify_topoff_slot_profile,
)
from poe2brain.pob.upgrades import (
    _synthesize_topoff_pob_item_text as _synthesize_topoff_pob_item_text,
)
from poe2brain.pob.upgrades import (
    _to_item_upgrade_diff as _to_item_upgrade_diff,
)
from poe2brain.pob.upgrades import (
    compare_slots as _compare_slots,
)
from poe2brain.pob.upgrades import (
    compute_slot_trade_weights as _compute_slot_trade_weights,
)
from poe2brain.pob.upgrades import (
    diff_item as _diff_item,
)
from poe2brain.pob.upgrades import (
    diff_items_batch as _diff_items_batch,
)
from poe2brain.pob.upgrades import (
    estimate_gold_respec_cost as _estimate_gold_respec_cost,
)
from poe2brain.pob.upgrades import (
    estimate_poe2_gold_respec as estimate_poe2_gold_respec,
)
from poe2brain.pob.upgrades import (
    find_live_slot_upgrades as _find_live_slot_upgrades,
)
from poe2brain.pob.upgrades import (
    slot_resistance_floors as _slot_resistance_floors,
)
from poe2brain.pob.what_if import (
    CompareAttributionReport,
    VerifyExpectationReport,
    WhatIfSimulationReport,
)
from poe2brain.pob.what_if import (
    _edit_pob_item_text as _edit_pob_item_text,
)
from poe2brain.pob.what_if import (
    attribute_compare_slots as _attribute_compare_slots,
)
from poe2brain.pob.what_if import (
    verify_expectation as _verify_expectation,
)
from poe2brain.pob.what_if import (
    what_if as _what_if,
)

_POBBIN_URL_RE = re.compile(
    r"^https?://(?:www\.)?pobb\.in/(?:u/[^/]+/)?([A-Za-z0-9_-]+)(?:/raw)?/?$"
)


def _format_gem_paste_line(raw_gem: str) -> str:
    trimmed = raw_gem.strip()
    if not trimmed:
        return ""
    # Already in PoB socket-group format ("Spark 20/20  1" or "Slot: Amulet")
    if trimmed.lower().startswith("slot:") or re.search(r"\d+/\d+\s+\d+$", trimmed):
        return trimmed
    # Match optional trailing "20/20" or "Lv20"
    m = re.match(r"^(.*?)\s+(\d+)/(\d+)$", trimmed)
    if m:
        return f"{m.group(1).strip()} {m.group(2)}/{m.group(3)}  1"
    m_lvl = re.match(r"^(.*?)\s+(?:lv|lvl|level)\s*(\d+)$", trimmed, flags=re.IGNORECASE)
    if m_lvl:
        return f"{m_lvl.group(1).strip()} {m_lvl.group(2)}/0  1"
    return f"{trimmed} 20/0  1"


class BuildService:
    """High-level PoE2 Build & Path of Building 2 intelligence service."""

    def __init__(
        self,
        *,
        bridge: Pob2Bridge | None = None,
        owns_bridge: bool | None = None,
        http_client: Poe2HttpClient | None = None,
        trade_client: Any = None,
        economy_service: Any = None,
    ) -> None:
        self._owns_bridge = False if owns_bridge is None else bool(owns_bridge)
        self.bridge = bridge if bridge is not None else get_default_pob2_bridge()
        self._owns_http = http_client is None
        self.http_client = http_client or Poe2HttpClient()
        from poe2brain.trade.economy import EconomyService
        from poe2brain.trade.trade2_client import Trade2Client

        self._economy_service = economy_service or EconomyService(client=self.http_client)
        self._trade_client = trade_client or Trade2Client(
            http_client=self.http_client, economy=self._economy_service
        )
        self._scoped_dewatered_stats: dict[str, BuildStats] | None = None

    def close(self) -> None:
        if self._owns_bridge:
            self.bridge.close()
        if self._owns_http:
            self.http_client.close()

    def __enter__(self) -> BuildService:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def list_slots(self) -> dict[str, Any]:
        return dict(self.bridge.call("list_slots"))

    def switch_slot(self, slot: str, *, create_if_missing: bool = True) -> BuildStats:
        self.bridge.call("switch_slot", {"slot": slot, "createIfMissing": create_if_missing})
        return self.get_stats(slot=slot)

    def clone_slot(
        self,
        source: str = "main",
        target: str = "candidate",
        *,
        activate: bool = False,
    ) -> dict[str, Any]:
        return dict(
            self.bridge.call(
                "clone_slot",
                {"source": source, "target": target, "activate": activate},
            )
        )

    def reset_slot(
        self,
        slot: str = "main",
        *,
        class_name: str | None = None,
        ascendancy: str | None = None,
        level: int | None = None,
        name: str | None = None,
    ) -> BuildStats:
        params: dict[str, Any] = {"slot": slot}
        if class_name is not None:
            params["className"] = class_name
        if ascendancy is not None:
            params["ascendancy"] = ascendancy
        if level is not None:
            params["level"] = level
        if name is not None:
            params["name"] = name
        self.bridge.call("reset_slot", params)
        return self.get_stats(slot=slot)

    def delete_slot(self, slot: str) -> dict[str, Any]:
        return dict(self.bridge.call("delete_slot", {"slot": slot}))

    @contextmanager
    def _scratch_slot(
        self,
        source_slot: str,
        *,
        prefix: str = "tmp",
        dewater: bool = False,
        restore_slot: str | None = None,
    ) -> Iterator[str]:
        """Clone `source_slot` into an isolated scratch slot and always clean it up on exit."""
        scratch = f"__{prefix}_{uuid.uuid4().hex[:8]}"
        self.clone_slot(source_slot, scratch, activate=False)
        try:
            if dewater:
                self.audit_build(slot=scratch, apply_dewater=True)
            yield scratch
        finally:
            try:
                if restore_slot is not None:
                    self.bridge.call(
                        "switch_slot", {"slot": restore_slot, "createIfMissing": False}
                    )
            finally:
                try:
                    self.bridge.call("delete_slot", {"slot": scratch})
                except Exception:
                    pass

    def _push_undo_snapshot(self, slot: str = "main") -> dict[str, Any] | None:
        if slot.startswith("__") or not hasattr(self.bridge, "push_undo_snapshot"):
            return None
        try:
            return self.bridge.push_undo_snapshot(slot)
        except (Pob2BridgeError, OSError):
            return None

    def _undo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = (
            self.bridge.undo_slot(slot)
            if hasattr(self.bridge, "undo_slot")
            else dict(self.bridge.call("undo", {"slot": slot}))
        )
        stats = self.get_stats(slot=slot)
        return {
            "slot": slot,
            "action": "undo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": stats,
        }

    def _redo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = (
            self.bridge.redo_slot(slot)
            if hasattr(self.bridge, "redo_slot")
            else dict(self.bridge.call("redo", {"slot": slot}))
        )
        stats = self.get_stats(slot=slot)
        return {
            "slot": slot,
            "action": "redo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": stats,
        }

    def _history_status(self, slot: str = "main") -> dict[str, Any]:
        if hasattr(self.bridge, "history_status"):
            return self.bridge.history_status(slot)
        return {"slot": slot, "undoDepth": 0, "redoDepth": 0, "maxDepth": 30}

    @contextmanager
    def _reuse_dewatered_stats(
        self,
        stats_by_slot: Mapping[str, BuildStats],
    ) -> Iterator[None]:
        prev = self._scoped_dewatered_stats
        self._scoped_dewatered_stats = dict(stats_by_slot)
        try:
            yield
        finally:
            self._scoped_dewatered_stats = prev

    def _attribute_compare_slots(
        self,
        slot_a: str,
        slot_b: str,
        *,
        dewater: bool = False,
        precomputed_a: tuple[dict[str, Any], str, BuildStats] | None = None,
        precomputed_b: tuple[dict[str, Any], str, BuildStats] | None = None,
    ) -> CompareAttributionReport:
        return _attribute_compare_slots(
            self,
            slot_a,
            slot_b,
            dewater=dewater,
            precomputed_a=precomputed_a,
            precomputed_b=precomputed_b,
        )

    def _solve_steiner_tree(
        self,
        targets: Sequence[str | int] | str,
        *,
        slot: str = "main",
        stat: str = "FullDPS",
        tree_path: Path | str | None = None,
    ) -> SteinerTreeReport:
        return _solve_steiner_tree(
            self,
            targets,
            slot=slot,
            stat=stat,
            tree_path=tree_path,
        )

    def undo(self, slot: str = "main") -> BuildStats:
        if hasattr(self.bridge, "undo_slot"):
            self.bridge.undo_slot(slot)
        else:
            self.bridge.call("undo", {"slot": slot})
        return self.get_stats(slot=slot)

    def redo(self, slot: str = "main") -> BuildStats:
        if hasattr(self.bridge, "redo_slot"):
            self.bridge.redo_slot(slot)
        else:
            self.bridge.call("redo", {"slot": slot})
        return self.get_stats(slot=slot)

    def _fetch_pobbin_code(self, url: str) -> str:
        match = _POBBIN_URL_RE.match(url.strip())
        if not match:
            raise ValueError(f"Unsupported pobb.in URL format: {url!r}")
        paste_id = match.group(1)
        raw_url = f"https://pobb.in/{paste_id}/raw"
        resp = self.http_client.get_response(
            raw_url,
            headers={"Accept": "text/plain, */*"},
            browser_url=f"https://pobb.in/{paste_id}",
        )
        resp.raise_for_status()
        code = resp.text.strip()
        if not code:
            raise ValueError(f"Empty share code returned from {raw_url}")
        return code

    def _fetch_remote_poe2_build_xml(self, url: str) -> tuple[str, str | None]:
        import tempfile

        from poe2brain.ninja.service import NinjaBuildsService
        from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml

        is_mocked = self.http_client._sync_transport is not None
        if is_mocked:
            with tempfile.TemporaryDirectory(prefix="poe2brain_mock_url_") as tmp_dir:
                ninja_svc = NinjaBuildsService(
                    http_client=self.http_client,
                    cache_dir=Path(tmp_dir),
                    min_uncached_char_interval_seconds=0.0,
                )
                imp = ninja_svc.fetch_character(url, load_into_pob=False, force_refresh=True)
        else:
            ninja_svc = NinjaBuildsService(http_client=self.http_client)
            imp = ninja_svc.fetch_character(url, load_into_pob=False)
        return decode_pob2_code_to_xml(imp.pob_code), imp.character

    def load_build(
        self,
        source: str | Path,
        *,
        slot: str = "main",
        name: str | None = None,
        level: int | None = None,
        skill_group: int | None = None,
    ) -> BuildStats:
        text: str
        inferred_name = name
        if isinstance(source, Path):
            if not source.is_file():
                raise FileNotFoundError(f"Build file does not exist: {source}")
            text = source.read_text(encoding="utf-8")
            inferred_name = inferred_name or source.stem
        else:
            raw_str = str(source).strip()
            if not raw_str:
                raise ValueError("Build source cannot be empty")
            if _POBBIN_URL_RE.match(raw_str):
                text = self._fetch_pobbin_code(raw_str)
            elif raw_str.lower().startswith(("https://", "http://")):
                text, char_name = self._fetch_remote_poe2_build_xml(raw_str)
                inferred_name = inferred_name or char_name
            elif (p := build_input_file(raw_str)) is not None:
                text = p.read_text(encoding="utf-8")
                inferred_name = inferred_name or p.stem
            else:
                text = raw_str

        stripped = text.strip()
        params: dict[str, Any] = {"slot": slot}
        if skill_group is not None:
            params["skillGroup"] = skill_group
        if stripped.startswith("{"):
            params["json"] = stripped
            if level is not None:
                params["level"] = level
            self.bridge.call("load_ggg_build", params)
        else:
            from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml
            from poe2brain.pob.cn import normalize_export_item_modifiers

            xml = normalize_export_item_modifiers(decode_pob2_code_to_xml(stripped))
            self.bridge.call("load_build_xml", {**params, "xml": xml, "name": inferred_name})
        return self.get_stats(slot=slot)

    def import_ggg_character_json(
        self,
        character_json: str,
        *,
        slot: str = "main",
        name: str | None = None,
    ) -> BuildStats:
        """Import official GGG OAuth `/character/poe2/{name}` JSON via PoB2 ImportTab."""
        params: dict[str, Any] = {"slot": slot, "characterJson": character_json}
        if name is not None:
            params["name"] = name
        self.bridge.call("import_ggg_character_json", params)
        return self.get_stats(slot=slot)

    def export_build(
        self,
        slot: str = "main",
        *,
        fmt: Literal["code", "xml", "ggg_json"] = "code",
        name: str | None = None,
        author: str | None = None,
    ) -> str:
        if fmt == "code":
            res = self.bridge.call("export_build_code", {"slot": slot})
            return str(res["code"])
        if fmt == "xml":
            res = self.bridge.call("export_build_xml", {"slot": slot})
            return str(res["xml"])
        if fmt == "ggg_json":
            params: dict[str, Any] = {"slot": slot}
            if name is not None:
                params["name"] = name
            if author is not None:
                params["author"] = author
            res = self.bridge.call("export_ggg_build", params)
            return str(res["json"])
        raise ValueError(
            f"Unsupported export format {fmt!r} (expected 'code', 'xml', or 'ggg_json')"
        )

    def get_stats(self, slot: str = "main") -> BuildStats:
        summary = self.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
        return _to_build_stats(
            summary.get("stats") or {},
            character=summary.get("character"),
            skills=summary.get("skills"),
            tree=summary.get("tree"),
            config=summary.get("config"),
            items=summary.get("items"),
        )

    def inspect_build(
        self,
        slot: str = "main",
        *,
        include_item_raw: bool = False,
    ) -> dict[str, Any]:
        raw = self.bridge.call(
            "get_build_summary",
            {"slot": slot, "includeItemRaw": include_item_raw},
        )
        typed_stats = _to_build_stats(
            raw.get("stats") or {},
            character=raw.get("character"),
            skills=raw.get("skills"),
            tree=raw.get("tree"),
            config=raw.get("config"),
            items=raw.get("items"),
        )
        return {
            "slot": raw.get("slot", slot),
            "rev": raw.get("rev", 1),
            "character": raw.get("character") or {},
            "stats": typed_stats,
            "raw_pob_stats": raw.get("stats") or {},
            "skills": raw.get("skills") or {},
            "tree": raw.get("tree") or {},
            "items": raw.get("items") or [],
            "config": raw.get("config") or {},
        }

    def ablate_build(
        self,
        slot: str = "main",
        *,
        kind: Literal["all", "node", "gem", "item", "config", "affix"] = "all",
        top_k: int = 12,
        max_candidates_per_kind: int = 10,
        equip_slot: str | None = None,
        pairs: int = 0,
    ) -> Any:
        from poe2brain.pob.ablate import ablate_build as _ablate_build

        return _ablate_build(
            self,
            slot=slot,
            kind=kind,
            top_k=top_k,
            max_candidates_per_kind=max_candidates_per_kind,
            equip_slot=equip_slot,
            pairs=pairs,
        )

    def list_classes(self) -> list[dict[str, Any]]:
        res = self.bridge.call("list_classes")
        return list(res.get("classes") or [])

    def create_character(
        self,
        class_name: str,
        ascendancy: str | None = None,
        *,
        level: int = 1,
        slot: str = "main",
        name: str | None = None,
    ) -> BuildStats:
        return self.reset_slot(
            slot=slot,
            class_name=class_name,
            ascendancy=ascendancy,
            level=level,
            name=name,
        )

    def equip_item(
        self,
        item_text: str,
        *,
        target_slot: str | None = None,
        slot: str = "main",
        active: bool | None = None,
    ) -> BuildStats:
        self._push_undo_snapshot(slot)
        params: dict[str, Any] = {"slot": slot, "itemText": item_text}
        if target_slot is not None:
            params["targetSlot"] = target_slot
        if active is not None:
            params["active"] = active
        self.bridge.call("equip_item", params)
        return self.get_stats(slot=slot)

    def unequip_item(self, target_slot: str, *, slot: str = "main") -> BuildStats:
        self._push_undo_snapshot(slot)
        self.bridge.call("unequip_item", {"slot": slot, "targetSlot": target_slot})
        return self.get_stats(slot=slot)

    def set_gem_links(
        self,
        gems_or_paste_text: str | Sequence[str],
        *,
        slot: str = "main",
        label: str | None = None,
        slot_name: str | None = None,
        include_in_full_dps: bool = True,
        set_main: bool = True,
    ) -> BuildStats:
        if isinstance(gems_or_paste_text, str):
            lines = [_format_gem_paste_line(ln) for ln in gems_or_paste_text.splitlines()]
        else:
            lines = [_format_gem_paste_line(str(g)) for g in gems_or_paste_text]
        paste_text = "\n".join(ln for ln in lines if ln) + "\n"
        params: dict[str, Any] = {
            "slot": slot,
            "text": paste_text,
            "includeInFullDPS": include_in_full_dps,
            "setMain": set_main,
        }
        if label is not None:
            params["label"] = label
        if slot_name is not None:
            params["slotName"] = slot_name
        self.bridge.call("paste_socket_group", params)
        return self.get_stats(slot=slot)

    def list_valid_supports(
        self,
        slot: str = "main",
        *,
        group_index: int | None = None,
        tier: int | None = None,
        include_lineage: bool = True,
        rank_by_dps: bool = False,
        top_n: int | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "slot": slot,
            "includeLineage": include_lineage,
            "rankByDps": rank_by_dps,
        }
        if group_index is not None:
            params["groupIndex"] = int(group_index)
        if tier is not None:
            params["tier"] = int(tier)
        if top_n is not None:
            params["topN"] = int(top_n)
        res = self.bridge.call("list_valid_supports", params)
        return list(res.get("supports") or [])

    def estimate_gold_respec_cost(
        self,
        level: int | None = None,
        *,
        refunded_passives: int = 0,
        refunded_ascendancy: int = 0,
        allocated_new: int = 0,
        slot: str = "main",
    ) -> GoldRespecEstimate:
        return _estimate_gold_respec_cost(
            self,
            level=level,
            refunded_passives=refunded_passives,
            refunded_ascendancy=refunded_ascendancy,
            allocated_new=allocated_new,
            slot=slot,
        )

    def compare_slots(
        self,
        slot_a: str,
        slot_b: str,
        *,
        dewater: bool = False,
    ) -> BuildSlotComparison:
        """Compare two loaded PoB2 slots (e.g. early league vs current) across stats, gear,
        skills/supports, passives/keystones, and exact PoE2 0.5.5 Gold respec cost.
        """
        return _compare_slots(self, slot_a, slot_b, dewater=dewater)

    def set_config(
        self,
        values: Mapping[str, Any] | None = None,
        *,
        custom_mods: str | None = None,
        reset_keys: Sequence[str] | None = None,
        slot: str = "main",
    ) -> BuildStats:
        self._push_undo_snapshot(slot)
        params: dict[str, Any] = {"slot": slot}
        if values is not None:
            params["values"] = dict(values)
        if custom_mods is not None:
            params["customMods"] = custom_mods
        if reset_keys is not None:
            params["resetKeys"] = list(reset_keys)
        self.bridge.call("set_config", params)
        return self.get_stats(slot=slot)

    def alloc_passive_nodes(
        self,
        node_ids: Sequence[int],
        *,
        slot: str = "main",
        connect_path: bool = True,
    ) -> BuildStats:
        self._push_undo_snapshot(slot)
        self.bridge.call(
            "alloc_nodes",
            {"slot": slot, "nodeIds": [int(n) for n in node_ids], "connectPath": connect_path},
        )
        return self.get_stats(slot=slot)

    def dealloc_passive_nodes(self, node_ids: Sequence[int], *, slot: str = "main") -> BuildStats:
        self._push_undo_snapshot(slot)
        self.bridge.call(
            "dealloc_nodes",
            {"slot": slot, "nodeIds": [int(n) for n in node_ids]},
        )
        return self.get_stats(slot=slot)

    def search_passive_nodes(
        self,
        query: str = "",
        *,
        node_type: str | None = None,
        limit: int = 25,
        slot: str = "main",
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"slot": slot, "query": query, "limit": limit}
        if node_type is not None:
            params["nodeType"] = node_type
        res = self.bridge.call("search_nodes", params)
        return list(res.get("nodes") or [])

    def audit_build(
        self,
        slot: str = "main",
        *,
        apply_dewater: bool = False,
        keep: Sequence[str] | None = None,
        skill_group: int | None = None,
        overcap_target: int = 15,
        lang: str | None = None,
    ) -> DewateredAudit:
        if (
            not apply_dewater
            and keep is None
            and skill_group is None
            and self._scoped_dewatered_stats is not None
            and slot in self._scoped_dewatered_stats
        ):
            cached_st = self._scoped_dewatered_stats[slot]
            return DewateredAudit(
                slot_name=slot,
                raw_stats=cached_st,
                sustainable_pinnacle_stats=cached_st,
            )
        if apply_dewater:
            self._push_undo_snapshot(slot)
        return _audit_build(
            self,
            slot=slot,
            apply_dewater=apply_dewater,
            keep=keep,
            skill_group=skill_group,
            overcap_target=overcap_target,
            lang=lang,
        )

    def audit_hc_rip_risks(
        self,
        slot: str = "main",
        *,
        apply_dewater: bool = False,
        top_defensive_nodes: int = 5,
        overcap_target: int = 15,
        lang: str | None = None,
    ) -> HcRipAuditReport:
        """Run a Hardcore Pinnacle Boss (Arbiter/Xesht) survivability, ES-bypass, Chaos 2x ES,
        Max-Hit, and Gold-respec defensive audit on `slot`.
        """
        if apply_dewater:
            self._push_undo_snapshot(slot)
        return _audit_hc_rip_risks(
            self,
            slot=slot,
            apply_dewater=apply_dewater,
            top_defensive_nodes=top_defensive_nodes,
            overcap_target=overcap_target,
            lang=lang,
        )

    def diff_item(
        self,
        item_text: str,
        *,
        target_slot: str | None = None,
        slot: str = "main",
        label: str | None = None,
        price_exalted: float | None = None,
    ) -> ItemUpgradeDiff:
        return _diff_item(
            self,
            item_text,
            target_slot=target_slot,
            slot=slot,
            label=label,
            price_exalted=price_exalted,
        )

    def diff_items_batch(
        self,
        items: Sequence[Mapping[str, Any] | str],
        *,
        target_slot: str | None = None,
        slot: str = "main",
    ) -> list[ItemUpgradeDiff]:
        return _diff_items_batch(self, items, target_slot=target_slot, slot=slot)

    def rank_passive_upgrades(
        self,
        slot: str = "main",
        *,
        mode: Literal["perPoint", "total", "anoint"] = "perPoint",
        stat: str = "FullDPS",
        max_path_dist: int = 8,
        top_n: int = 15,
        include_keystones: bool = False,
    ) -> list[PassiveNodeUpgrade]:
        return _rank_passive_upgrades(
            self,
            slot=slot,
            mode=mode,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            include_keystones=include_keystones,
        )

    def search_passive_tree(
        self,
        query: str,
        *,
        slot: str = "main",
        max_path_dist: int = 30,
        top_n: int = 12,
        budget_points: int = 0,
    ) -> PassiveTreeSearchReport:
        return _search_passive_tree(
            self,
            query,
            slot=slot,
            max_path_dist=max_path_dist,
            top_n=top_n,
            budget_points=budget_points,
        )

    def diff_passive_nodes(
        self,
        *,
        add_node_ids: Sequence[int] | None = None,
        remove_node_ids: Sequence[int] | None = None,
        slot: str = "main",
        include_path: bool = False,
        include_dependents: bool = False,
    ) -> dict[str, Any]:
        return _diff_passive_nodes(
            self,
            add_node_ids=add_node_ids,
            remove_node_ids=remove_node_ids,
            slot=slot,
            include_path=include_path,
            include_dependents=include_dependents,
        )

    def slot_resistance_floors(self, target_slot: str, *, build_slot: str) -> dict[str, int]:
        """Resistance needed from a replacement to preserve this build's effective resistances."""
        return _slot_resistance_floors(self, target_slot, build_slot=build_slot)

    def compute_slot_trade_weights(
        self,
        slot_name: str,
        *,
        build_slot: str = "main",
        metric: Literal["FullDPS", "TotalEHP", "balanced"] = "FullDPS",
        league: str = DEFAULT_LEAGUE,
        max_price_exalted: float | None = None,
        securable_only: bool = True,
        min_rune_sockets: int = 0,
        top_n: int = 35,
    ) -> SlotStatWeights:
        return _compute_slot_trade_weights(
            self,
            slot_name,
            build_slot=build_slot,
            metric=metric,
            league=league,
            max_price_exalted=max_price_exalted,
            securable_only=securable_only,
            min_rune_sockets=min_rune_sockets,
            top_n=top_n,
        )

    def _resolve_currency_to_exalted(
        self, currency: str, amount: float, league: str
    ) -> float | None:
        try:
            return self._economy_service.convert_to_exalted(amount, currency, league=league)
        except (httpx.HTTPError, OSError):
            return None

    def find_live_slot_upgrades(
        self,
        slot_name: str,
        *,
        build_slot: str = "main",
        metric: Literal["FullDPS", "TotalEHP", "balanced"] = "FullDPS",
        league: str = DEFAULT_LEAGUE,
        max_price_exalted: float | None = None,
        min_spirit: int = 0,
        stat_filters: Sequence[str] | None = None,
        securable_only: bool = True,
        min_rune_sockets: int = 0,
        candidate_limit: int = 10,
        sort_by_value: bool = False,
        normalize_craft_topoff: bool = True,
        pob_lock: Any | None = None,
    ) -> LiveSlotUpgradeReport:
        return _find_live_slot_upgrades(
            self,
            slot_name,
            build_slot=build_slot,
            metric=metric,
            league=league,
            max_price_exalted=max_price_exalted,
            min_spirit=min_spirit,
            stat_filters=stat_filters,
            securable_only=securable_only,
            min_rune_sockets=min_rune_sockets,
            candidate_limit=candidate_limit,
            sort_by_value=sort_by_value,
            normalize_craft_topoff=normalize_craft_topoff,
            pob_lock=pob_lock,
        )

    def explain_calc(
        self,
        query: str,
        *,
        slot: str = "main",
        skill_group: int | None = None,
        max_mods: int = 40,
    ) -> CalcBreakdownReport:
        """Return full PoB2 calculation breakdown & modifier provenance (`BASE`/`INC`/`MORE`/`FLAG`)
        for any stat or damage/defense mechanic on `slot`.
        """
        return _explain_calc(
            self,
            query,
            slot=slot,
            skill_group=skill_group,
            max_mods=max_mods,
        )

    def rank_support_gems(
        self,
        *,
        slot: str = "main",
        group_index: int | None = None,
        replace_gem_slot: int | None = None,
        replace_gem: str | None = None,
        best_swap: bool = False,
        dewater: bool = False,
        max_tier: int | None = None,
        include_lineage: bool = True,
        exclude_lineage_conflicts: bool = False,
        top_n: int = 15,
    ) -> SupportGemRankingReport:
        """Rank every compatible PoE2 0.5.5 Support Gem (Tier I-III + Lineage) for `group_index`,
        returning DPS/EHP deltas alongside Mana sustain, Spirit reservation, and Lineage conflicts.
        """
        return _rank_support_gems(
            self,
            slot=slot,
            group_index=group_index,
            replace_gem_slot=replace_gem_slot,
            replace_gem=replace_gem,
            best_swap=best_swap,
            dewater=dewater,
            max_tier=max_tier,
            include_lineage=include_lineage,
            exclude_lineage_conflicts=exclude_lineage_conflicts,
            top_n=top_n,
        )

    def rank_radius_jewels(
        self,
        jewel_name: str = "Controlled Metamorphosis",
        *,
        slot: str = "main",
        stat: str = "FullDPS",
        max_path_dist: int = 10,
        top_n: int = 10,
    ) -> RadiusJewelRankingReport:
        """Rank every Passive Tree jewel socket x radius ring for a PoE2 radius jewel
        (`Controlled Metamorphosis` or `Against the Darkness`).
        """
        return _rank_radius_jewels(
            self,
            jewel_name=jewel_name,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
        )

    def what_if(
        self,
        *,
        slot: str = "main",
        equip_items: Mapping[str, str] | None = None,
        edit_slot: str | None = None,
        add_mod_lines: Sequence[str] | None = None,
        remove_mod_substrings: Sequence[str] | None = None,
        set_quality: int | None = None,
        alloc_node_ids: Sequence[int] | None = None,
        dealloc_node_ids: Sequence[int] | None = None,
        set_config: Mapping[str, Any] | None = None,
        level: int | None = None,
        borrow_from_slot: str | None = None,
        borrow_slots: Sequence[str] | None = None,
        borrow_main_skill: bool = False,
        include_scenario_matrix: bool = False,
        apply: bool = False,
    ) -> WhatIfSimulationReport:
        """Run an atomic, rollback-safe multi-mutation PoB2 sandbox on `slot`:
        - Character level overrides (`level=1..100`)
        - In-place item mod surgery (`edit_slot` + `add_mod_lines` / `remove_mod_substrings`)
        - Direct multi-slot item swaps (`equip_items`)
        - Isolated piece attribution and combined effects when borrowing from `borrow_from_slot`
        - Passive tree node swaps (`alloc_node_ids` / `dealloc_node_ids`) & `set_config`
        - Optional 3-preset scenario matrix (`as_configured`, `sustainable_pinnacle`, `mapping`)
        Never mutates `slot` unless `apply=True`.
        """
        return _what_if(
            self,
            slot=slot,
            equip_items=equip_items,
            edit_slot=edit_slot,
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
            alloc_node_ids=alloc_node_ids,
            dealloc_node_ids=dealloc_node_ids,
            set_config=set_config,
            level=level,
            borrow_from_slot=borrow_from_slot,
            borrow_slots=borrow_slots,
            borrow_main_skill=borrow_main_skill,
            include_scenario_matrix=include_scenario_matrix,
            apply=apply,
        )

    def _verify_expectation(
        self,
        *,
        expect: str,
        metric: str = "dps",
        slot: str = "main",
        tolerance_pct: float = 0.05,
        equip_items: Mapping[str, str] | None = None,
        edit_slot: str | None = None,
        add_mod_lines: Sequence[str] | None = None,
        remove_mod_substrings: Sequence[str] | None = None,
        set_quality: int | None = None,
        alloc_node_ids: Sequence[int] | None = None,
        dealloc_node_ids: Sequence[int] | None = None,
        set_config: Mapping[str, Any] | None = None,
        level: int | None = None,
    ) -> VerifyExpectationReport:
        """Run a non-destructive CoW `what-if` and verify directional change (`up|down|flat`)."""
        return _verify_expectation(
            self,
            expect=expect,
            metric=metric,
            slot=slot,
            tolerance_pct=tolerance_pct,
            equip_items=equip_items,
            edit_slot=edit_slot,
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
            alloc_node_ids=alloc_node_ids,
            dealloc_node_ids=dealloc_node_ids,
            set_config=set_config,
            level=level,
        )

    def find_megalomaniac_upgrades(
        self,
        slot: str = "main",
        *,
        stat: str = "FullDPS",
        top_notables: int = 20,
        top_combos: int = 10,
        min_match_count: int = 2,
        max_exalted: float | None = None,
        securable_only: bool = True,
        league: str = DEFAULT_LEAGUE,
    ) -> MegalomaniacSearchReport:
        """Rank unallocated Notables for a Megalomaniac Jewel and compile a Trade2 search."""
        return _find_megalomaniac_upgrades(
            self,
            slot=slot,
            stat=stat,
            top_notables=top_notables,
            top_combos=top_combos,
            min_match_count=min_match_count,
            max_exalted=max_exalted,
            securable_only=securable_only,
            league=league,
        )

    def optimize_rune_sockets(
        self,
        slot: str = "main",
        *,
        objective: Literal["balanced", "dps", "ehp", "spirit", "rarity"] = "balanced",
        max_budget_exalted: float | None = None,
        league: str = DEFAULT_LEAGUE,
        offline_prices: bool = False,
        equip_slot: str | None = None,
    ) -> RuneOptimizationReport:
        """Solve Resist Tetris & optimal Armour/Weapon Rune/Soul Core socket allocation in PoB2."""
        return _optimize_rune_sockets(
            self,
            slot=slot,
            objective=objective,
            max_budget_exalted=max_budget_exalted,
            league=league,
            offline_prices=offline_prices,
            equip_slot=equip_slot,
            rewrite_item_runes=_rewrite_item_runes,
        )

    def fix_gaps(
        self,
        slot: str = "main",
        *,
        target_ele_resist: float = 75.0,
        target_chaos_resist: float = 60.0,
        attr_buffer: int = 0,
        max_passive_points: int = 3,
        verify_in_pob: bool = True,
        apply: bool = False,
    ) -> GapFixReport:
        """Solve resistance and attribute deficits via zero-buy quests, runes, catalysts, nodes."""
        if apply:
            self._push_undo_snapshot(slot)
        return _fix_build_gaps(
            self,
            slot=slot,
            target_ele_resist=target_ele_resist,
            target_chaos_resist=target_chaos_resist,
            attr_buffer=attr_buffer,
            max_passive_points=max_passive_points,
            verify_in_pob=verify_in_pob,
            apply=apply,
        )

    def optimize_spirit(
        self,
        slot: str = "main",
        *,
        weapon_set: int | None = None,
        extra_spirit: int = 0,
        include_skills: Sequence[str] | None = None,
        exclude_skills: Sequence[str] | None = None,
        candidate_skills: Sequence[str] | None = None,
        objective: SpiritObjective = "balanced",
        apply: bool = False,
    ) -> SpiritOptimizationReport:
        """Audit Weapon Set 1/2 Spirit pools and solve exact 0/1 knapsack reservations."""
        return _optimize_spirit_reservations(
            self,
            slot=slot,
            weapon_set=weapon_set,
            extra_spirit=extra_spirit,
            include_skills=include_skills,
            exclude_skills=exclude_skills,
            candidate_skills=candidate_skills,
            objective=objective,
            apply=apply,
        )

    def rank_passive_wheels(
        self,
        slot: str = "main",
        *,
        stat: str = "FullDPS",
        max_path_dist: int = 10,
        top_n: int = 8,
        tree_path: Path | str | None = None,
    ) -> PassiveWheelReport:
        """Group top unallocated notables into passive wheels and evaluate exact joint gain."""
        return _rank_passive_wheels(
            self,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            tree_path=tree_path,
        )

    def prune_passive_nodes(
        self,
        slot: str = "main",
        *,
        stat: str = "FullDPS",
        top_n: int = 10,
        max_evals: int = 25,
        tree_path: Path | str | None = None,
    ) -> PassivePruneReport:
        """Find safe removable leaf passives ranked by lowest DPS/EHP loss and Gold cost."""
        return _prune_passive_nodes(
            self,
            slot=slot,
            stat=stat,
            top_n=top_n,
            max_evals=max_evals,
            tree_path=tree_path,
        )

    def analyze_weapon_set_tree(
        self,
        slot: str = "main",
        *,
        tree_path: Path | str | None = None,
    ) -> WeaponSetTreeReport:
        """Audit Weapon Set 1/2 passive split, skill bindings, and 24-point capacity."""
        return _analyze_weapon_set_tree(
            self,
            slot=slot,
            tree_path=tree_path,
        )


_DEFAULT_SERVICE: BuildService | None = None


def get_default_build_service() -> BuildService:
    global _DEFAULT_SERVICE
    if _DEFAULT_SERVICE is None:
        _DEFAULT_SERVICE = BuildService()
    return _DEFAULT_SERVICE


def _close_default_build_service() -> None:
    global _DEFAULT_SERVICE
    if _DEFAULT_SERVICE is not None:
        try:
            _DEFAULT_SERVICE.close()
        except Exception:
            pass
        _DEFAULT_SERVICE = None
    close_default_pob2_bridge()


atexit.register(_close_default_build_service)
