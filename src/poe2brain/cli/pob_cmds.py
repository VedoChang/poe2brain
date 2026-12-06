# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import (
    BuildLangOpt,
    FullOpt,
    JsonOpt,
    _display_effective_dps,
    _display_pob_selection,
    _read_item_input,
    _render_audited_spirit,
    _render_build_stats,
    _run_cli,
    console,
)
from poe2brain.config import (
    DEFAULT_LEAGUE,
    get_pob_slot_snapshot_path,
    get_preferred_language,
)


def Table(*args: Any, **kwargs: Any) -> Any:
    from rich.table import Table as _RichTable

    return _RichTable(*args, **kwargs)


def _normalize_locale(lang: Any) -> Any:
    from poe2brain.i18n.resolver import _normalize_locale as _impl

    return _impl(lang)


def is_zh_language(lang: Any) -> bool:
    from poe2brain.i18n.resolver import is_zh_language as _impl

    return _impl(lang)


def format_audit_zh(data: dict[str, Any], *, locale: Any) -> str:
    from poe2brain.knowledge.zh_aliases import format_audit_zh as _impl

    return _impl(data, locale=locale)


def _mcp() -> Any:
    from poe2brain import mcp_server

    return mcp_server


_CLI_LIGHT_SVC: Any = None
_CLI_HYDRATED_SLOTS: dict[tuple[int, int, str], dict[str, str]] = {}


def _close_cli_pob_service() -> None:
    global _CLI_LIGHT_SVC
    if _CLI_LIGHT_SVC is not None:
        full_svc = getattr(_CLI_LIGHT_SVC, "_full_svc", None)
        if full_svc is not None:
            try:
                full_svc.close()
            except Exception:
                pass
        _CLI_LIGHT_SVC = None
    _CLI_HYDRATED_SLOTS.clear()


class _LightPobService:
    """Lightweight CLI BuildService facade avoiding eager `mcp_server`/`BuildService` imports."""

    def __init__(self, bridge: Any) -> None:
        self.bridge = bridge
        self._full_svc: Any = None
        self._scoped_dewatered_stats: dict[str, Any] | None = None

    def _full(self) -> Any:
        if self._full_svc is None:
            from poe2brain.pob.service import BuildService

            self._full_svc = BuildService(bridge=self.bridge, owns_bridge=False)
        return self._full_svc

    def get_stats(self, slot: str = "main") -> Any:
        from poe2brain.pob.stats import _to_build_stats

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
        self, slot: str = "main", *, include_item_raw: bool = False
    ) -> dict[str, Any]:
        from poe2brain.pob.stats import _to_build_stats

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

    def export_build(
        self,
        slot: str = "main",
        *,
        fmt: str = "code",
        name: str | None = None,
        author: str | None = None,
    ) -> str:
        if fmt == "xml":
            return str(self.bridge.call("export_build_xml", {"slot": slot})["xml"])
        if fmt == "code":
            return str(self.bridge.call("export_build_code", {"slot": slot})["code"])
        return str(self._full().export_build(slot=slot, fmt=fmt, name=name, author=author))

    def diff_item(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.upgrades import diff_item as _diff_item

        return _diff_item(self, *args, **kwargs)

    def explain_calc(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import explain_calc as _explain_calc

        return _explain_calc(self, *args, **kwargs)

    def optimize_rune_sockets(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import optimize_rune_sockets as _opt_runes

        return _opt_runes(self, *args, **kwargs)

    def rank_support_gems(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_support_gems as _rank_supports

        return _rank_supports(self, *args, **kwargs)

    def rank_radius_jewels(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_radius_jewels as _rank_rj

        return _rank_rj(self, *args, **kwargs)

    def rank_passive_upgrades(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_passive_upgrades as _rank_nodes

        return _rank_nodes(self, *args, **kwargs)

    def search_passive_tree(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import search_passive_tree as _search_tree

        return _search_tree(self, *args, **kwargs)

    def diff_passive_nodes(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import diff_passive_nodes as _diff_nodes

        return _diff_nodes(self, *args, **kwargs)

    def optimize_spirit(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations as _opt_spirit

        return _opt_spirit(self, *args, **kwargs)

    def ablate_build(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.ablate import ablate_build as _ablate

        return _ablate(self, *args, **kwargs)

    def what_if(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import what_if as _what_if

        return _what_if(self, *args, **kwargs)

    def _verify_expectation(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import verify_expectation as _verify

        return _verify(self, *args, **kwargs)

    def _undo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = (
            self.bridge.undo_slot(slot)
            if hasattr(self.bridge, "undo_slot")
            else dict(self.bridge.call("undo", {"slot": slot}))
        )
        return {
            "slot": slot,
            "action": "undo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": self.get_stats(slot=slot),
        }

    def _redo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = (
            self.bridge.redo_slot(slot)
            if hasattr(self.bridge, "redo_slot")
            else dict(self.bridge.call("redo", {"slot": slot}))
        )
        return {
            "slot": slot,
            "action": "redo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": self.get_stats(slot=slot),
        }

    def __getattr__(self, name: str) -> Any:
        return getattr(self._full(), name)


def _use_direct_cli_pob() -> bool:
    return "poe2brain.mcp_server" not in sys.modules


def _default_get_build_service() -> Any:
    if not _use_direct_cli_pob():
        return _mcp().get_build_service()
    global _CLI_LIGHT_SVC
    from poe2brain.pob.bridge import get_default_pob2_bridge

    bridge = get_default_pob2_bridge()
    if _CLI_LIGHT_SVC is None or _CLI_LIGHT_SVC.bridge is not bridge:
        _CLI_LIGHT_SVC = _LightPobService(bridge)
    return _CLI_LIGHT_SVC


def _cli_slot_bucket(svc: Any) -> dict[str, str]:
    from poe2brain.config import get_pob_slots_dir

    key = (id(svc.bridge), getattr(svc.bridge, "state_epoch", 0), str(get_pob_slots_dir()))
    if key not in _CLI_HYDRATED_SLOTS:
        _CLI_HYDRATED_SLOTS.clear()
    return _CLI_HYDRATED_SLOTS.setdefault(key, {})


def _default_ensure_pob_slot_loaded(
    svc: Any,
    slot: str = "main",
    *,
    require_existing: bool = True,
) -> bool:
    if not _use_direct_cli_pob():
        return bool(
            _mcp().ensure_pob_slot_loaded(svc, slot=slot, require_existing=require_existing)
        )
    hydrated = _cli_slot_bucket(svc)
    snap_path = get_pob_slot_snapshot_path(slot)
    if snap_path.is_file():
        xml_text = snap_path.read_text(encoding="utf-8")
        tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
        if getattr(svc.bridge, "socket_path", None) is not None:
            state = svc.bridge.call("slot_sync_tag", {"slot": slot})
            if state.get("exists") and state.get("syncTag") == tag:
                hydrated[slot] = tag
                return True
        elif hydrated.get(slot) == tag:
            return True
        svc.bridge.call(
            "load_build_xml", {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag}
        )
        hydrated[slot] = tag
        return True
    if require_existing:
        raise ValueError(
            f"No PoB2 build loaded in slot {slot!r}. "
            f"Load one first via poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
        )
    return False


get_build_service = _default_get_build_service
ensure_pob_slot_loaded = _default_ensure_pob_slot_loaded


def save_pob_slot_snapshot(svc: Any, slot: str = "main") -> Path:
    if not _use_direct_cli_pob():
        return _mcp().save_pob_slot_snapshot(svc, slot)
    import os
    import tempfile

    xml_text = svc.export_build(slot=slot, fmt="xml")
    tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
    snap_path = get_pob_slot_snapshot_path(slot)
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=snap_path.parent, prefix=".tmp_slot_", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(xml_text)
        os.replace(tmp_name, snap_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    _cli_slot_bucket(svc)[slot] = tag
    if getattr(svc.bridge, "socket_path", None) is not None:
        svc.bridge.call("slot_sync_tag", {"slot": slot, "setTag": tag})
    return snap_path


def delete_pob_slot_snapshot(svc: Any, slot: str) -> None:
    if not _use_direct_cli_pob():
        _mcp().delete_pob_slot_snapshot(svc, slot)
        return
    snap_path = get_pob_slot_snapshot_path(slot)
    if snap_path.is_file():
        snap_path.unlink()
    for bucket in _CLI_HYDRATED_SLOTS.values():
        bucket.pop(slot, None)


def normalize_item_text_for_pob2(raw_text: str) -> str:
    if not _use_direct_cli_pob():
        return str(_mcp().normalize_item_text_for_pob2(raw_text))
    stripped = raw_text.strip().replace("\r\n", "\n")
    if not stripped:
        raise ValueError("Item text cannot be empty.")
    if "\n--------\n" in stripped or stripped.startswith("Item Class:"):
        from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

        return parsed_item_to_pob2_text(parse_clipboard_item(stripped))
    return stripped


def _normalize_pob2_item_text_full(raw_text: str) -> str:
    from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

    return normalize_item_text_for_pob2(normalize_cn_item_text(raw_text))


def normalize_pob_objective(objective: str) -> Any:
    if not _use_direct_cli_pob():
        return _mcp().normalize_pob_objective(objective)
    norm = objective.strip().lower()
    if norm in ("dps", "fulldps", "full_dps", "totaldps", "offence", "offense"):
        return "FullDPS"
    if norm in ("ehp", "totalehp", "total_ehp", "defence", "defense", "tank"):
        return "TotalEHP"
    if norm in ("balanced", "both", "hybrid"):
        return "balanced"
    raise ValueError(
        f"Unsupported objective {objective!r} "
        "(expected 'balanced', 'dps'/'FullDPS', or 'ehp'/'TotalEHP')."
    )


def parse_config_kv_pairs(pairs: Any) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(_mcp().parse_config_kv_pairs(pairs))
    from collections.abc import Mapping

    if pairs is None:
        return {}
    if isinstance(pairs, Mapping):
        return {str(k): v for k, v in pairs.items()}
    items = [pairs] if isinstance(pairs, str) else list(pairs)
    out: dict[str, Any] = {}
    for pair in items:
        if "=" not in pair:
            raise ValueError(f"Expected key=value config override, got {pair!r}")
        k, raw_v = pair.split("=", 1)
        low_v = raw_v.strip().lower()
        if low_v == "true":
            out[k.strip()] = True
        elif low_v == "false":
            out[k.strip()] = False
        else:
            try:
                out[k.strip()] = int(raw_v.strip()) if "." not in raw_v else float(raw_v.strip())
            except ValueError:
                out[k.strip()] = raw_v.strip()
    return out


def _coerce_str_list_cli(val: Any, *, split_delimiters: bool = False) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        parts = [p.strip() for p in val.split(",")] if split_delimiters else [val.strip()]
    else:
        parts = []
        for item in val:
            s = str(item).strip()
            if split_delimiters:
                parts.extend(p.strip() for p in s.split(","))
            else:
                parts.append(s)
    cleaned = [p for p in parts if p]
    return list(dict.fromkeys(cleaned)) if split_delimiters else cleaned


def _resolve_equip_items_arg(equip_items: Any) -> dict[str, str]:
    from collections.abc import Mapping

    resolved: dict[str, str] = {}
    if isinstance(equip_items, Mapping):
        for eq_s, raw_txt in equip_items.items():
            resolved[str(eq_s)] = _normalize_pob2_item_text_full(str(raw_txt))
    elif equip_items:
        for entry in equip_items:
            if "=" not in entry:
                raise ValueError(f"Expected 'Slot=ItemTextOrPath' for equip_items, got {entry!r}")
            eq_s, rhs = entry.split("=", 1)
            rhs_str = rhs.strip()
            cand_p = Path(rhs_str).expanduser()
            if "\n" not in rhs_str and cand_p.is_file():
                rhs_str = cand_p.read_text(encoding="utf-8")
            resolved[eq_s.strip()] = _normalize_pob2_item_text_full(
                rhs_str.replace("\\n", "\n")
            )
    return resolved


def poe2_pob_export(slot: str = "main", fmt: str = "code") -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(_mcp().poe2_pob_export(slot=slot, fmt=fmt))
    if fmt in ("xml", "code"):
        snap_path = get_pob_slot_snapshot_path(slot)
        if snap_path.is_file():
            xml_text = snap_path.read_text(encoding="utf-8")
            if fmt == "xml":
                return {"slot": slot, "format": fmt, "exported": xml_text}
            import base64
            import zlib

            compressed = zlib.compress(xml_text.encode("utf-8"), 9)
            code = base64.urlsafe_b64encode(compressed).decode("ascii")
            return {"slot": slot, "format": fmt, "exported": code}
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return {"slot": slot, "format": fmt, "exported": svc.export_build(slot=slot, fmt=fmt)}


def execute_pob_ablate(
    *,
    slot: str = "main",
    kind: Any = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
    equip_slot: str | None = None,
    pairs: int = 0,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_ablate(
                slot=slot,
                kind=kind,
                top_k=top_k,
                max_candidates_per_kind=max_candidates_per_kind,
                equip_slot=equip_slot,
                pairs=pairs,
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.ablate_build(
            slot=slot,
            kind=kind,
            top_k=top_k,
            max_candidates_per_kind=max_candidates_per_kind,
            equip_slot=equip_slot,
            pairs=pairs,
        ).model_dump(mode="json")
    )


def execute_pob_calc_breakdown(
    *,
    query: str,
    slot: str = "main",
    skill_group: int | None = None,
    max_mods: int = 40,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_calc_breakdown(
                query=query, slot=slot, skill_group=skill_group, max_mods=max_mods
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.explain_calc(
            query, slot=slot, skill_group=skill_group, max_mods=max_mods
        ).model_dump(mode="json")
    )


def execute_pob_compare(
    *,
    slot_a: str = "early",
    slot_b: str = "main",
    dewater: bool = False,
    attribute: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_compare(
                slot_a=slot_a, slot_b=slot_b, dewater=dewater, attribute=attribute
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot_a, require_existing=True)
    ensure_pob_slot_loaded(svc, slot=slot_b, require_existing=True)
    if dewater and attribute and hasattr(svc, "_reuse_dewatered_stats"):
        from poe2brain.pob.what_if import _export_dewatered_snapshot

        dw_a = _export_dewatered_snapshot(svc, slot_a)
        dw_b = _export_dewatered_snapshot(svc, slot_b)
        with svc._reuse_dewatered_stats({slot_a: dw_a[2], slot_b: dw_b[2]}):
            comp = svc.compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=True)
        out = comp.model_dump(mode="json")
        attr = svc._attribute_compare_slots(
            slot_a=slot_a,
            slot_b=slot_b,
            dewater=True,
            precomputed_a=dw_a,
            precomputed_b=dw_b,
        )
        out["attribution"] = attr.model_dump(mode="json")
        return dict(out)
    comp = svc.compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
    out = comp.model_dump(mode="json")
    if attribute:
        attr = svc._attribute_compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
        out["attribution"] = attr.model_dump(mode="json")
    return dict(out)


def execute_pob_fix_gaps(
    *,
    slot: str = "main",
    target_ele_resist: float = 75.0,
    target_chaos_resist: float = 60.0,
    attr_buffer: int = 0,
    max_passive_points: int = 3,
    verify_in_pob: bool = True,
    apply: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_fix_gaps(
                slot=slot,
                target_ele_resist=target_ele_resist,
                target_chaos_resist=target_chaos_resist,
                attr_buffer=attr_buffer,
                max_passive_points=max_passive_points,
                verify_in_pob=verify_in_pob,
                apply=apply,
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.fix_gaps(
        slot=slot,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
        max_passive_points=max_passive_points,
        verify_in_pob=verify_in_pob,
        apply=apply,
    )
    if apply and report.applied:
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


def execute_pob_hc_audit(
    *,
    source: str | None = None,
    slot: str = "main",
    top_nodes: int = 5,
    apply_dewater: bool = False,
    overcap_target: int = 15,
    lang: Any = None,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_hc_audit(
                source=source,
                slot=slot,
                top_nodes=top_nodes,
                apply_dewater=apply_dewater,
                overcap_target=overcap_target,
                lang=lang,
            )
        )
    svc = get_build_service()
    if source and source.strip():
        svc.load_build(source.strip(), slot=slot)
        save_pob_slot_snapshot(svc, slot)
    else:
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.audit_hc_rip_risks(
        slot=slot,
        apply_dewater=apply_dewater,
        top_defensive_nodes=top_nodes,
        overcap_target=overcap_target,
        lang=lang,
    )
    if apply_dewater:
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


def execute_pob_import_character(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return dict(_mcp().execute_pob_import_character(*args, **kwargs))


def execute_pob_import_local(
    *,
    name_or_path: str | None = None,
    builds_dir: str | None = None,
    slot: str = "main",
    list_only: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_import_local(
                name_or_path=name_or_path,
                builds_dir=builds_dir,
                slot=slot,
                list_only=list_only,
            )
        )
    from poe2brain.pob.local_sync import discover_local_pob2_builds, resolve_local_pob2_build

    dir_path = Path(builds_dir).expanduser() if builds_dir else None
    if list_only:
        return dict(discover_local_pob2_builds(builds_dir=dir_path).model_dump(mode="json"))
    target_xml = resolve_local_pob2_build(name_or_path, builds_dir=dir_path)
    svc = get_build_service()
    stats = svc.load_build(target_xml, slot=slot, name=target_xml.stem)
    save_pob_slot_snapshot(svc, slot=slot)
    return {
        "slot": slot,
        "source_path": str(target_xml),
        "build_name": target_xml.stem,
        "stats": stats.model_dump(mode="json"),
    }


def execute_pob_radius_jewels(
    *,
    jewel_name: str = "Controlled Metamorphosis",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_radius_jewels(
                jewel_name=jewel_name,
                slot=slot,
                stat=stat,
                max_path_dist=max_path_dist,
                top_n=top_n,
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.rank_radius_jewels(
            jewel_name=jewel_name,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
        ).model_dump(mode="json")
    )


def execute_pob_redo(*, slot: str = "main") -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(_mcp().execute_pob_redo(slot=slot))
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._redo_with_history(slot=slot)
    save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


def execute_pob_spirit(
    *,
    slot: str = "main",
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: Any = None,
    exclude_skills: Any = None,
    candidate_skills: Any = None,
    objective: str = "balanced",
    apply: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_spirit(
                slot=slot,
                weapon_set=weapon_set,
                extra_spirit=extra_spirit,
                include_skills=include_skills,
                exclude_skills=exclude_skills,
                candidate_skills=candidate_skills,
                objective=objective,
                apply=apply,
            )
        )
    norm = normalize_pob_objective(objective)
    obj = "dps" if norm == "FullDPS" else ("ehp" if norm == "TotalEHP" else "balanced")
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.optimize_spirit(
        slot=slot,
        weapon_set=weapon_set,
        extra_spirit=extra_spirit,
        include_skills=_coerce_str_list_cli(include_skills, split_delimiters=True) or None,
        exclude_skills=_coerce_str_list_cli(exclude_skills, split_delimiters=True) or None,
        candidate_skills=_coerce_str_list_cli(candidate_skills, split_delimiters=True) or None,
        objective=obj,
        apply=apply,
    )
    if apply and report.applied:
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


def execute_pob_supports(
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
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_supports(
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
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.rank_support_gems(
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
        ).model_dump(mode="json")
    )


def execute_pob_tree(
    *,
    mode: Any = "rank-wheels",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    targets: Any = None,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_tree(
                mode=mode,
                slot=slot,
                stat=stat,
                max_path_dist=max_path_dist,
                top_n=top_n,
                max_evals=max_evals,
                targets=targets,
            )
        )
    from poe2brain.pob.tree_ops import run_tree_tool

    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        run_tree_tool(
            svc,
            mode=mode,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            max_evals=max_evals,
            targets=targets,
        ).model_dump(mode="json")
    )


def execute_pob_undo(*, slot: str = "main") -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(_mcp().execute_pob_undo(slot=slot))
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._undo_with_history(slot=slot)
    save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


def execute_pob_what_if(
    *,
    slot: str = "main",
    equip_items: Any = None,
    edit_slot: str | None = None,
    add_mod_lines: Any = None,
    remove_mod_substrings: Any = None,
    set_quality: int | None = None,
    alloc_node_ids: Any = None,
    dealloc_node_ids: Any = None,
    set_config: Any = None,
    level: int | None = None,
    borrow_from_slot: str | None = None,
    borrow_slots: Any = None,
    borrow_main_skill: bool = False,
    include_scenario_matrix: bool = False,
    apply: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_what_if(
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
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    if borrow_from_slot:
        ensure_pob_slot_loaded(svc, slot=borrow_from_slot, require_existing=True)
    resolved_equips = _resolve_equip_items_arg(equip_items)
    report = svc.what_if(
        slot=slot,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=_coerce_str_list_cli(add_mod_lines) or None,
        remove_mod_substrings=_coerce_str_list_cli(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=parse_config_kv_pairs(set_config) or None,
        level=level,
        borrow_from_slot=borrow_from_slot,
        borrow_slots=_coerce_str_list_cli(borrow_slots, split_delimiters=True) or None,
        borrow_main_skill=borrow_main_skill,
        include_scenario_matrix=include_scenario_matrix,
        apply=apply,
    )
    if apply and report.applied:
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


def execute_pob_verify(
    *,
    expect: str,
    metric: str = "dps",
    slot: str = "main",
    tolerance_pct: float = 0.05,
    equip_items: Any = None,
    equip_slot: str | None = None,
    item_text: str | None = None,
    item_file: str | Path | None = None,
    edit_slot: str | None = None,
    add_mod_lines: Any = None,
    remove_mod_substrings: Any = None,
    set_quality: int | None = None,
    alloc_node_ids: Any = None,
    dealloc_node_ids: Any = None,
    set_config: Any = None,
    level: int | None = None,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_verify(
                expect=expect,
                metric=metric,
                slot=slot,
                tolerance_pct=tolerance_pct,
                equip_items=equip_items,
                equip_slot=equip_slot,
                item_text=item_text,
                item_file=item_file,
                edit_slot=edit_slot,
                add_mod_lines=add_mod_lines,
                remove_mod_substrings=remove_mod_substrings,
                set_quality=set_quality,
                alloc_node_ids=alloc_node_ids,
                dealloc_node_ids=dealloc_node_ids,
                set_config=set_config,
                level=level,
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    resolved_equips = _resolve_equip_items_arg(equip_items)
    if equip_slot:
        raw_single: str | None = None
        if item_file is not None:
            p = Path(item_file).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"Item file not found: {p}")
            raw_single = p.read_text(encoding="utf-8")
        elif item_text is not None and item_text.strip():
            raw_single = item_text
        if not raw_single:
            raise ValueError(
                "Pass --item-file <path> or --item-text <text> when --equip-slot is provided."
            )
        resolved_equips[equip_slot.strip()] = _normalize_pob2_item_text_full(raw_single)
    elif item_file is not None or (item_text is not None and item_text.strip()):
        raise ValueError("Pass --equip-slot <Slot> alongside --item-file / --item-text.")
    report = svc._verify_expectation(
        expect=expect,
        metric=metric,
        slot=slot,
        tolerance_pct=tolerance_pct,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=_coerce_str_list_cli(add_mod_lines) or None,
        remove_mod_substrings=_coerce_str_list_cli(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=parse_config_kv_pairs(set_config) or None,
        level=level,
    )
    return dict(report.model_dump(mode="json"))


def _fast_pob_stats(slot: str, *, full: bool, json_output: bool) -> dict[str, Any]:
    """Direct bridge fast-path for `poe2 pob stats` avoiding full `mcp_server` import cost."""
    from poe2brain.pob.bridge import get_default_pob2_bridge
    from poe2brain.pob.slim import project_pob_stats
    from poe2brain.pob.stats import _to_build_stats

    snap_path = get_pob_slot_snapshot_path(slot)
    if not snap_path.is_file():
        raise ValueError(
            f"No PoB2 build loaded in slot {slot!r}. "
            f"Load one first via poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
        )
    xml_text = snap_path.read_text(encoding="utf-8")
    tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
    bridge = get_default_pob2_bridge()
    need_load = True
    if bridge.socket_path is not None:
        state = bridge.call("slot_sync_tag", {"slot": slot})
        if state.get("exists") and state.get("syncTag") == tag:
            need_load = False
    if need_load:
        bridge.call(
            "load_build_xml",
            {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag},
        )
    summary = bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
        config=summary.get("config"),
        items=summary.get("items"),
    )
    out = stats.model_dump(mode="json")
    out["slot"] = slot
    return project_pob_stats(out, full=full) if json_output else out

pob_app = typer.Typer(
    help="Pillar 2: Headless Path of Building 2 builds, dewatering audits, and upgrades.",
    no_args_is_help=True,
)


@pob_app.command("load")
def pob_load_cmd(
    source: Annotated[
        str,
        typer.Argument(
            help="PoB2 eN... share code, pobb.in URL, XML file, or GGG .build JSON file."
        ),
    ],
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    level: Annotated[
        int | None,
        typer.Option("--level", help="Optional character level override for GGG .build JSON."),
    ] = None,
    skill_group: Annotated[
        int | None, typer.Option("--skill-group", help="Use this enabled main skill group.")
    ] = None,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Load a PoB2 share code, pobb.in URL, XML, or GGG .build JSON into a persistent named slot."""

    def _compute() -> dict[str, Any]:
        svc = get_build_service()
        stats = svc.load_build(source, slot=slot, level=level, skill_group=skill_group)
        snap = save_pob_slot_snapshot(svc, slot)
        out = stats.model_dump(mode="json")
        out["slot"] = slot
        out["snapshot_path"] = str(snap)
        return out

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_build_stats(d, "Loaded PoB2 Build", lang),
        lang=lang,
    )


@pob_app.command("stats")
def pob_stats_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    full: FullOpt = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Extract FullDPS, TotalEHP, Life/ES/Mana, Spirit, resistances, Block, and Deflection."""

    def _compute() -> dict[str, Any]:
        if (
            get_build_service is _default_get_build_service
            and ensure_pob_slot_loaded is _default_ensure_pob_slot_loaded
            and "poe2brain.mcp_server" not in sys.modules
        ):
            return _fast_pob_stats(slot, full=full, json_output=json_output)

        from poe2brain.pob.slim import project_pob_stats

        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        out = svc.get_stats(slot=slot).model_dump(mode="json")
        out["slot"] = slot
        return project_pob_stats(out, full=full) if json_output else out

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_build_stats(d, lang=lang),
        lang=lang,
        full_output=full,
    )


@pob_app.command("audit")
def pob_audit_cmd(
    source: Annotated[
        str | None, typer.Argument(help="Optional build code/URL/file to load before auditing.")
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    apply_dewater: Annotated[
        bool,
        typer.Option("--apply", help="Persistently strip inflated PoB-warrior flags on the slot."),
    ] = False,
    skill_group: Annotated[
        int | None,
        typer.Option("--skill-group", help="Audit this enabled main skill group."),
    ] = None,
    overcap: Annotated[
        int,
        typer.Option("--overcap", help="Minimum elemental resist overcap margin % to enforce."),
    ] = 15,
    full: FullOpt = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Dewatering audit: strip unsustainable config inflation vs Pinnacle Boss baseline."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.slim import project_pob_audit

        svc = get_build_service()
        if source:
            svc.load_build(source, slot=slot, skill_group=skill_group)
            save_pob_slot_snapshot(svc, slot)
        else:
            ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        audit = svc.audit_build(
            slot=slot,
            apply_dewater=apply_dewater,
            skill_group=skill_group,
            overcap_target=overcap,
            lang=lang,
        )
        if apply_dewater:
            save_pob_slot_snapshot(svc, slot)
        out = audit.model_dump(mode="json")
        return project_pob_audit(out, full=full) if json_output else out

    def _render(data: dict[str, Any]) -> None:
        raw_s = data["raw_stats"]
        sus_s = data["sustainable_pinnacle_stats"]
        eff_lang = lang if lang is not None else get_preferred_language()
        console.print(_display_pob_selection(sus_s, eff_lang), markup=False)
        if is_zh_language(eff_lang):
            typer.echo(format_audit_zh(data, locale=_normalize_locale(eff_lang)))
            return
        console.print(
            f"[bold cyan]Dewatering Audit[/bold cyan] ({data['slot_name']}) "
            f"Enemy {data['configured_boss']} -> {data['audited_boss']} | "
            f"{_display_effective_dps(raw_s)} -> "
            f"[bold green]{_display_effective_dps(sus_s)}[/bold green] "
            f"(inflation {data['dps_inflation_pct']:+.1f}%) | "
            f"TotalEHP {raw_s['total_ehp']:,.1f} -> [bold]{sus_s['total_ehp']:,.1f}[/bold] "
            f"(inflation {data['ehp_inflation_pct']:+.1f}%)"
        )
        _render_audited_spirit(data)
        for sf in data.get("stripped_flags", []):
            value = sf["sustainable_value"]
            target = repr(value) if value is not None else "default"
            console.print(
                f"  • {sf['flag']} {sf['raw_value']!r} -> {target} "
                f"({sf['dps_inflation_pct']:+.1f}% DPS, {sf['ehp_inflation_pct']:+.1f}% EHP)",
                markup=False,
            )
        for mod in data["unparsed_modifiers"]:
            source = mod["source"] + (f" ({mod['item_name']})" if mod["item_name"] else "")
            console.print(f"  {source} — unparsed modifier “{mod['line']}”", markup=False)
        for w in data.get("warnings", []):
            console.print(f"  [yellow]Warning:[/yellow] {w}")
        for bn in data.get("bottlenecks", []):
            console.print(f"  [magenta]Bottleneck:[/magenta] {bn}")

    _run_cli(json_output, _compute, _render, lang=lang, full_output=full)


@pob_app.command("compare")
def pob_compare_cmd(
    slot_a: Annotated[
        str, typer.Option("--slot-a", help="Baseline/earlier persisted PoB2 slot name.")
    ] = "early",
    slot_b: Annotated[
        str, typer.Option("--slot-b", help="Target/current persisted PoB2 slot name.")
    ] = "main",
    dewater: Annotated[
        bool,
        typer.Option("--dewater", help="Compare sustainable Pinnacle Boss dewatered stats."),
    ] = False,
    attribute: Annotated[
        bool,
        typer.Option(
            "--attribute",
            help="Run 5-domain counterfactual swaps (Items, Tree, Main Skill, Supports, Config).",
        ),
    ] = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Compare two persisted PoB2 slots across DPS/EHP, gear, skills, passives, and Gold respec."""

    def _compute() -> dict[str, Any]:
        return execute_pob_compare(
            slot_a=slot_a,
            slot_b=slot_b,
            dewater=dewater,
            attribute=attribute,
        )

    def _render(data: dict[str, Any]) -> None:
        respec = data["respec_estimate"]
        console.print(
            f"[bold cyan]PoB2 Slot Comparison[/bold cyan]  {data['slot_a']} -> {data['slot_b']} "
            f"(Lv Δ={data['level_delta']:+d} | dewatered={data['dewatered']})"
        )
        console.print(
            f"  Effective DPS : {data['effective_dps_before']:,.1f} -> "
            f"[bold green]{data['effective_dps_after']:,.1f}[/bold green] "
            f"({data['effective_dps_pct']:+.1f}%)"
        )
        console.print(
            f"  Total EHP     : {data['total_ehp_before']:,.1f} -> "
            f"[bold]{data['total_ehp_after']:,.1f}[/bold] ({data['total_ehp_pct']:+.1f}%)"
        )
        changed_gear = [
            f"{change['equipment_slot']} ({change['change_type']})"
            for change in data["equipment_changes"]
            if change["change_type"] != "unchanged"
        ]
        if changed_gear:
            console.print("  Gear  " + ", ".join(changed_gear), markup=False)
        if data.get("added_uniques"):
            console.print(f"  Added Uniques : {', '.join(data['added_uniques'])}")
        console.print(
            f"  Gold Respec   : [yellow]{respec['total_gold_cost']:,} Gold[/yellow] "
            f"({respec['refunded_passive_points']} passives, "
            f"{respec['refunded_ascendancy_points']} Ascendancy)"
        )
        attr = data.get("attribution")
        if isinstance(attr, dict) and attr.get("domains"):
            bn_label = attr.get("top_bottleneck_label") or "-"
            table = Table(title=f"5-Domain Counterfactual Attribution (#1: {bn_label})")
            table.add_column("Rank", justify="right")
            table.add_column("Domain", style="bold cyan")
            table.add_column("DPS Δ%", justify="right")
            table.add_column("EHP Δ%", justify="right")
            table.add_column("Summary")
            for dom in attr["domains"]:
                table.add_row(
                    str(dom["rank"]),
                    str(dom["label"]),
                    f"{dom['dps_pct']:+.2f}%",
                    f"{dom['ehp_pct']:+.2f}%",
                    str(dom.get("summary") or ""),
                )
            console.print(table)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("hc-audit")
def pob_hc_audit_cmd(
    source: Annotated[
        str | None, typer.Argument(help="Optional build code/URL/file to load before HC auditing.")
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    top_nodes: Annotated[
        int, typer.Option("--top-nodes", help="Top defensive EHP passive clusters to rank.")
    ] = 5,
    apply_dewater: Annotated[
        bool,
        typer.Option("--apply", help="Persistently strip inflated PoB-warrior flags on the slot."),
    ] = False,
    overcap: Annotated[
        int,
        typer.Option("--overcap", help="Minimum elemental resist overcap margin % to enforce."),
    ] = 15,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Audit HC Pinnacle Boss Max Hits, Bleed/Poison ES bypass, Chaos 2x ES, & Gold respecs."""

    def _compute() -> dict[str, Any]:
        return execute_pob_hc_audit(
            source=source,
            slot=slot,
            top_nodes=top_nodes,
            apply_dewater=apply_dewater,
            overcap_target=overcap,
            lang=lang,
        )

    def _render(data: dict[str, Any]) -> None:
        mh = data["max_hits"]
        ready_lbl = (
            "[bold green]READY[/bold green]"
            if data["pinnacle_ready"]
            else "[bold red]AT RISK[/bold red]"
        )
        console.print(
            f"[bold cyan]HC Pinnacle Rip Audit[/bold cyan] [{data['slot_name']}]: {ready_lbl} "
            f"(Phys={mh.get('physical', 0):,.0f} | Chaos={mh.get('chaos', 0):,.0f} | "
            f"Light={mh.get('lightning', 0):,.0f})"
        )
        for r in data.get("rip_risks", []):
            col = "red" if r["severity"] in ("critical", "high") else "yellow"
            console.print(
                f"  [{col}][{r['severity'].upper()}][/{col}] {r['title']} — {r['summary']}"
            )
        for nd in data.get("top_defensive_passives", []):
            console.print(
                f"  • Respec -> [bold]{nd['name']}[/bold] ({nd['path_dist']} pts, "
                f"{nd['ehp_pct']:+.2f}% EHP, {nd['respec_gold_cost']:,} Gold)"
            )

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("eval-item")
def pob_eval_item_cmd(
    equip_slot: Annotated[
        str,
        typer.Option(
            "--equip-slot", help="PoB2 equipment slot (e.g. 'Weapon 1', 'Body Armour', 'Ring 1')."
        ),
    ],
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Candidate PoB2 or Ctrl+C item text.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Path to candidate item text file.")
    ] = None,
    price_exalted: Annotated[
        float | None,
        typer.Option("--price-exalted", help="Optional price in Exalted for DPS/Ex ROI."),
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Evaluate a candidate item non-destructively via PoB2 GetMiscCalculator()."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        raw_txt = _read_item_input(file_path=file_path, text=item_text)
        assert raw_txt is not None
        pob_txt = normalize_item_text_for_pob2(normalize_cn_item_text(raw_txt))
        diff = svc.diff_item(
            pob_txt,
            target_slot=equip_slot,
            slot=slot,
            price_exalted=price_exalted,
        )
        return diff.model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]Item Swap ({data['equipment_slot']})[/bold cyan]: "
            f"Effective DPS {data['full_dps_before']:,.1f} -> {data['full_dps_after']:,.1f} "
            f"({data['full_dps_pct']:+.1f}%) | "
            f"TotalEHP {data['total_ehp_before']:,.1f} -> {data['total_ehp_after']:,.1f} "
            f"({data['total_ehp_pct']:+.1f}%) | "
            f"Spirit Δ={data['spirit_unreserved_delta']:+d}"
        )

    _run_cli(json_output, _compute, _render)


@pob_app.command("weights")
def pob_weights_cmd(
    equip_slot: Annotated[
        str, typer.Option("--equip-slot", help="PoB2 equipment slot (e.g. 'Weapon 1', 'Amulet').")
    ],
    objective: Annotated[
        str, typer.Option("--objective", help="Weighting objective: balanced, dps, or ehp.")
    ] = "balanced",
    max_exalted: Annotated[
        float | None,
        typer.Option("--max-exalted", help="Optional max Exalted budget in trade2 filter."),
    ] = None,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Query buyout listings by default (pass --include-whisper to include whispers).",
        ),
    ] = True,
    league: Annotated[str, typer.Option("--league", help="Target PoE2 league.")] = DEFAULT_LEAGUE,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Compute marginal PoB2 stat weights for an equipment slot and generate a trade2 filter."""

    def _compute() -> dict[str, Any]:
        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        metric = normalize_pob_objective(objective)
        weights = svc.compute_slot_trade_weights(
            equip_slot,
            build_slot=slot,
            metric=metric,
            league=league,
            max_price_exalted=max_exalted,
            securable_only=securable_only,
        )
        return weights.model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=f"Marginal Stat Weights — {data['equipment_slot']} ({data['objective']})"
        )
        table.add_column("Stat ID", style="dim")
        table.add_column("Stat")
        table.add_column("Weight", justify="right")
        table.add_column("DPS/unit", justify="right")
        table.add_column("EHP/unit", justify="right")
        for w in data.get("weights", [])[:15]:
            table.add_row(
                w["stat_id"],
                w["stat_label"],
                f"{w['weight']:.3f}",
                f"{w['dps_per_unit']:.2f}",
                f"{w['ehp_per_unit']:.2f}",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@pob_app.command("nodes")
def pob_nodes_cmd(
    mode: Annotated[
        str,
        typer.Option(
            "--mode",
            help="Ranking mode: perPoint, total, anoint, megalomaniac, or search.",
        ),
    ] = "perPoint",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    top: Annotated[
        int, typer.Option("--top", help="Number of top notables/anoints/combos to return.")
    ] = 10,
    stat: Annotated[
        str, typer.Option("--stat", help="Target PoB2 stat (FullDPS or TotalEHP).")
    ] = "FullDPS",
    max_dist: Annotated[
        int, typer.Option("--max-dist", help="Max passive pathing distance for perPoint/total.")
    ] = 8,
    include_keystones: Annotated[
        bool, typer.Option("--include-keystones", help="Include Keystones in ranking.")
    ] = False,
    query: Annotated[
        str | None,
        typer.Option("--query", help="Stat or notable search query (for --mode search)."),
    ] = None,
    budget_points: Annotated[
        int,
        typer.Option("--budget-points", help="Passive point budget for multi-cluster pathing."),
    ] = 0,
    max_exalted: Annotated[
        float | None,
        typer.Option("--max-exalted", help="Optional max price in Exalted (megalomaniac mode)."),
    ] = None,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Query buyout listings by default in megalomaniac mode.",
        ),
    ] = True,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Rank reachable notables, anoints, Megalomaniac combos, or search/path the passive tree."""

    def _compute() -> dict[str, Any]:
        if mode not in ("perPoint", "total", "anoint", "megalomaniac", "search"):
            raise ValueError(
                f"Invalid --mode {mode!r}; expected perPoint, total, anoint, "
                "megalomaniac, or search."
            )
        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        if mode == "search" or query:
            if not query:
                raise ValueError(
                    "Pass --query (e.g. 'Chaos Resistance' or '格挡') with --mode search."
                )
            rep = svc.search_passive_tree(
                query,
                slot=slot,
                max_path_dist=max(max_dist, 30),
                top_n=top,
                budget_points=budget_points,
            )
            out = rep.model_dump(mode="json")
            out["mode"] = "search"
            return out
        if mode == "megalomaniac":
            rep = svc.find_megalomaniac_upgrades(
                slot=slot,
                stat=stat,
                top_notables=max(top, 15),
                top_combos=top,
                max_exalted=max_exalted,
                securable_only=securable_only,
                league=league,
            )
            out = rep.model_dump(mode="json")
            out["mode"] = "megalomaniac"
            return out
        nodes = svc.rank_passive_upgrades(
            slot=slot,
            mode=mode,  # type: ignore[arg-type]
            stat=stat,
            max_path_dist=max_dist,
            top_n=top,
            include_keystones=include_keystones,
        )
        return {
            "slot": slot,
            "mode": mode,
            "stat": stat,
            "count": len(nodes),
            "upgrades": [n.model_dump(mode="json") for n in nodes],
        }

    def _render(data: dict[str, Any]) -> None:
        if data.get("mode") == "search":
            table = Table(title=f"Passive Tree Search ({data.get('resolved_query')})")
            table.add_column("Notable", style="bold cyan")
            table.add_column("Dist", justify="right")
            table.add_column("DPS Δ", justify="right")
            for n in data.get("matches", []):
                dist = "-" if n["path_dist"] is None else str(n["path_dist"])
                table.add_row(n["name"], dist, f"{n['full_path_delta']:+,.1f}")
            console.print(table)
            if data.get("planned_notables"):
                console.print(
                    f"[green]Planned Path ({data['points_used']} pts)[/green]: "
                    + " -> ".join(data["planned_notables"])
                )
            return
        if data.get("mode") == "megalomaniac":
            table = Table(title=f"Top Megalomaniac 2-Notable Combos ({data['stat']})")
            table.add_column("Notables", style="bold cyan")
            table.add_column("Est Δ", justify="right")
            table.add_column("Est %", justify="right")
            for c in data.get("top_2_notable_combos", [])[:10]:
                table.add_row(
                    " + ".join(c["notables"]),
                    f"{c['combined_delta']:+,.1f}",
                    f"{c['combined_pct']:+.2f}%",
                )
            console.print(table)
            if data.get("trade_url"):
                console.print(f"[green]Trade2 URL[/green]: {data['trade_url']}")
            return
        table = Table(title=f"Top Passive Upgrades ({data['mode']} | {data['stat']})")
        table.add_column("Notable", style="bold cyan")
        table.add_column("Dist", justify="right")
        table.add_column("Full Δ", justify="right")
        table.add_column("Per-Pt %", justify="right")
        for n in data.get("upgrades", []):
            dist = "-" if n["path_dist"] is None else str(n["path_dist"])
            table.add_row(
                n["name"], dist, f"{n['full_path_delta']:+,.1f}", f"{n['per_point_pct']:+.2f}%"
            )
        console.print(table)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("runes")
def pob_runes_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    objective: Annotated[
        str,
        typer.Option("--objective", help="Socket priority: balanced, dps, ehp, spirit, rarity."),
    ] = "balanced",
    max_budget: Annotated[
        float | None,
        typer.Option("--max-budget", help="Optional max Exalted budget for Runes/Soul Cores."),
    ] = None,
    equip_slot: Annotated[
        str | None,
        typer.Option(
            "--equip-slot",
            help="Optional single equipment slot filter (e.g. 'Weapon 1', 'Body Armour').",
        ),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool, typer.Option("--offline-prices", help="Skip live economy quotes.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Solve Resist Tetris & optimal Armour/Weapon Rune and Soul Core sockets in PoB2."""

    def _compute() -> dict[str, Any]:
        if objective not in ("balanced", "dps", "ehp", "spirit", "rarity"):
            raise ValueError(
                f"Invalid --objective {objective!r}; "
                "expected balanced, dps, ehp, spirit, or rarity."
            )
        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        return svc.optimize_rune_sockets(
            slot=slot,
            objective=objective,  # type: ignore[arg-type]
            max_budget_exalted=max_budget,
            league=league,
            offline_prices=offline_prices,
            equip_slot=equip_slot,
        ).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=f"Rune & Soul Core Socket Plan ({data['slot_name']} | {data['objective']})"
        )
        table.add_column("Slot", style="cyan")
        table.add_column("Augment", style="bold")
        table.add_column("Qty", justify="right")
        table.add_column("Purpose")
        table.add_column("Est Ex", justify="right")
        for r in data.get("recommendations", []):
            cost_s = (
                f"{r['total_cost_exalted']:,.1f}"
                if r.get("total_cost_exalted") is not None
                else "-"
            )
            table.add_row(
                r["equipment_slot"],
                r["augment_name"],
                str(r["sockets_allocated"]),
                r["purpose"],
                cost_s,
            )
        console.print(table)
        cost_val = data.get("estimated_total_cost_exalted")
        cost_str = f"{cost_val:,.1f} ex" if isinstance(cost_val, (int, float)) else "unavailable"
        console.print(
            f"PoB2 Verified Δ: DPS {data['pob_verified_dps_delta']:+,.1f} | "
            f"EHP {data['pob_verified_ehp_delta']:+,.1f} | "
            f"Est Cost: {cost_str}"
        )

    _run_cli(json_output, _compute, _render)


@pob_app.command("calc-breakdown")
def pob_calc_breakdown_cmd(
    query: Annotated[
        str,
        typer.Argument(
            help="PoB2 stat or alias (e.g. FullDPS, ManaCost, EnergyShield, CritChance, Spirit)."
        ),
    ] = "FullDPS",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    skill_group: Annotated[
        int | None,
        typer.Option("--skill-group", help="Optional 1-based socket group override."),
    ] = None,
    max_mods: Annotated[
        int, typer.Option("--max-mods", help="Maximum modifier provenance rows to return.")
    ] = 40,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Explain exact PoB2 calculation formulas & modifier provenance (BASE/INC/MORE/FLAG)."""

    def _compute() -> dict[str, Any]:
        return execute_pob_calc_breakdown(
            query=query,
            slot=slot,
            skill_group=skill_group,
            max_mods=max_mods,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]PoB2 Calc Breakdown — {data['query']}[/bold cyan] "
            f"[{data['slot']} | Group #{data['skill_group']}: {data['active_skill_name']} | "
            f"mods={data['modifier_count_total']}]"
        )
        for w in data.get("warnings", []):
            console.print(f"  [yellow]Warning:[/yellow] {w}")
        for bn in data.get("bottlenecks", []):
            console.print(f"  [magenta]Bottleneck:[/magenta] {bn}")
        for st in data.get("matched_stats", [])[:6]:
            console.print(f"  • [bold]{st['key']}[/bold] = {st['value']}")
            for ln in st.get("lines", [])[:4]:
                console.print(f"      {ln}")
        if data.get("source_totals"):
            table = Table(title="Modifier Totals by Source")
            table.add_column("Source", style="bold cyan")
            table.add_column("Count", justify="right")
            table.add_column("BASE", justify="right")
            table.add_column("INC %", justify="right")
            table.add_column("MORE %", justify="right")
            for s in data["source_totals"]:
                table.add_row(
                    s["source_type"],
                    str(s["mod_count"]),
                    f"{s['base_total']:,.2f}",
                    f"{s['inc_total']:+.1f}%",
                    f"{s['more_pct']:+.2f}%",
                )
            console.print(table)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("supports")
def pob_supports_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    group_index: Annotated[
        int | None,
        typer.Option("--group", help="1-based socket group index (defaults to mainSkill)."),
    ] = None,
    replace_gem_slot: Annotated[
        int | None,
        typer.Option(
            "--replace-slot",
            help="1-based support ordinal to replace instead of appending.",
        ),
    ] = None,
    replace_gem: Annotated[
        str | None,
        typer.Option("--replace-gem", help="Existing support gem name substring to swap out."),
    ] = None,
    best_swap: Annotated[
        bool,
        typer.Option(
            "--best-swap",
            help="When 5/5 supports are filled, auto-replace the weakest socketed support.",
        ),
    ] = False,
    dewater: Annotated[
        bool,
        typer.Option(
            "--dewater",
            help="Rank supports against dewatered sustainable Pinnacle config (non-destructive).",
        ),
    ] = False,
    max_tier: Annotated[
        int | None,
        typer.Option("--max-tier", help="Maximum Uncut Support Gem Tier (1-5)."),
    ] = None,
    include_lineage: Annotated[
        bool,
        typer.Option("--lineage/--no-lineage", help="Include PoE2 Lineage Support Gems."),
    ] = True,
    exclude_lineage_conflicts: Annotated[
        bool,
        typer.Option(
            "--exclude-conflicts",
            help="Hide Lineage Supports already socketed in another skill group (copy=1).",
        ),
    ] = False,
    top: Annotated[
        int, typer.Option("--top", help="Number of top support gem candidates to return.")
    ] = 15,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Rank compatible PoE2 0.5.5 Support Gems (Tier I-III + Lineage) with Mana/Spirit checks."""

    def _compute() -> dict[str, Any]:
        return execute_pob_supports(
            slot=slot,
            group_index=group_index,
            replace_gem_slot=replace_gem_slot,
            replace_gem=replace_gem,
            best_swap=best_swap,
            dewater=dewater,
            max_tier=max_tier,
            include_lineage=include_lineage,
            exclude_lineage_conflicts=exclude_lineage_conflicts,
            top_n=top,
        )

    def _render(data: dict[str, Any]) -> None:
        for w in data.get("warnings", []):
            console.print(f"[yellow]Warning:[/yellow] {w}")
        cur_supps = ", ".join(data.get("current_supports", [])) or "none"
        table = Table(
            title=(
                f"Support Gem Ranking — {data['active_skill_label']} "
                f"(Group #{data['group_index']} | current={cur_supps})"
            )
        )
        table.add_column("Support Gem", style="bold cyan")
        table.add_column("Tier", justify="right")
        table.add_column("DPS %", justify="right")
        table.add_column("Mana", justify="right")
        table.add_column("Notes")
        for c in data.get("candidates", []):
            t_lbl = "Lineage" if c["is_lineage"] else f"T{c['support_tier'] or '?'}"
            notes: list[str] = []
            if c.get("already_socketed"):
                notes.append("equipped")
            if c.get("replaces_gem"):
                notes.append(f"replaces {c['replaces_gem']}")
            if c.get("lineage_conflict_skill"):
                notes.append(f"CONFLICT:{c['lineage_conflict_skill']}")
            if not c.get("mana_sustainable_after", True):
                notes.append("mana-unsustainable")
            if c.get("spirit_overflow"):
                notes.append("spirit-overflow")
            elif c.get("spirit_already_overflowing"):
                notes.append("spirit-already-over")
            if not c.get("attributes_met_after", True):
                notes.append("attr-short")
            table.add_row(
                c["name"],
                t_lbl,
                f"{c['dps_pct']:+.2f}%",
                f"{c['mana_cost_after']:.1f}",
                ", ".join(notes) or "ok",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("radius-jewels")
def pob_radius_jewels_cmd(
    jewel_name: Annotated[
        str,
        typer.Option(
            "--jewel",
            help="Radius jewel type ('Controlled Metamorphosis' or 'Against the Darkness').",
        ),
    ] = "Controlled Metamorphosis",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    stat: Annotated[
        str, typer.Option("--stat", help="Target PoB2 stat (FullDPS or TotalEHP).")
    ] = "FullDPS",
    max_dist: Annotated[
        int,
        typer.Option(
            "--max-dist",
            help="Maximum passive pathing distance to unallocated sockets.",
        ),
    ] = 10,
    top: Annotated[
        int, typer.Option("--top", help="Number of top socket × ring combinations to return.")
    ] = 10,
    json_output: JsonOpt = False,
) -> None:
    """Rank Passive Tree Jewel Sockets & rings for Controlled Metamorphosis / Against Darkness."""

    def _compute() -> dict[str, Any]:
        return execute_pob_radius_jewels(
            jewel_name=jewel_name,
            slot=slot,
            stat=stat,
            max_path_dist=max_dist,
            top_n=top,
        )

    def _render(data: dict[str, Any]) -> None:
        if data["measurement"] == "passive_allocation":
            console.print(
                "Projected gain from the listed passives, before replacing the socketed jewel."
            )
        for roll in data["sample_rolls"]:
            console.print(f"Sample roll: {roll}")
        table = Table(title=f"Radius Jewel Optimizer — {data['jewel_name']} ({data['stat']})")
        table.add_column("Socket", style="bold cyan")
        table.add_column("Ring")
        table.add_column("Pts", justify="right")
        table.add_column("Gain %", justify="right")
        table.add_column("%/Pt", justify="right")
        table.add_column("Notables")
        for c in data.get("candidates", []):
            table.add_row(
                f"#{c['socket_node_id']}{' (alloc)' if c['socket_allocated'] else ''}",
                c["ring_label"],
                str(c["total_points_spent"]),
                f"{c['pct']:+.2f}%",
                f"{c['per_point_pct']:+.2f}%",
                ", ".join(c.get("ring_notables", [])[:4]),
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@pob_app.command("what-if")
def pob_what_if_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    equip: Annotated[
        list[str] | None,
        typer.Option(
            "--equip",
            help="Equip override as 'Slot=ItemTextOrFilePath' (repeatable across multiple slots).",
        ),
    ] = None,
    edit_slot: Annotated[
        str | None,
        typer.Option("--edit-slot", help="Existing equipped slot to edit in place."),
    ] = None,
    add_mod: Annotated[
        list[str] | None,
        typer.Option(
            "--add-mod",
            help="Explicit modifier line to append to --edit-slot (repeatable).",
        ),
    ] = None,
    remove_mod: Annotated[
        list[str] | None,
        typer.Option(
            "--remove-mod",
            help="Substring of explicit mod line(s) to strip on --edit-slot.",
        ),
    ] = None,
    set_quality: Annotated[
        int | None,
        typer.Option("--set-quality", help="Override Quality % on --edit-slot."),
    ] = None,
    alloc_node: Annotated[
        list[int] | None,
        typer.Option("--alloc-node", help="Passive node ID to allocate (repeatable)."),
    ] = None,
    dealloc_node: Annotated[
        list[int] | None,
        typer.Option("--dealloc-node", help="Passive node ID to deallocate (repeatable)."),
    ] = None,
    config_kv: Annotated[
        list[str] | None,
        typer.Option("--config", help="Config key=value override (repeatable)."),
    ] = None,
    level: Annotated[
        int | None,
        typer.Option("--level", help="Override character level (1..100)."),
    ] = None,
    borrow_from: Annotated[
        str | None,
        typer.Option("--borrow-from", help="Reference PoB2 slot to transplant pieces from."),
    ] = None,
    borrow_slot: Annotated[
        list[str] | None,
        typer.Option(
            "--borrow-slot",
            help="Equipment slot to transplant from --borrow-from (repeatable).",
        ),
    ] = None,
    borrow_main_skill: Annotated[
        bool,
        typer.Option(
            "--borrow-main-skill",
            help="Also transplant mainSkill gem links from --borrow-from.",
        ),
    ] = False,
    scenario_matrix: Annotated[
        bool,
        typer.Option(
            "--scenario-matrix",
            help="Evaluate across configured, sustainable_pinnacle, and mapping_clear scenarios.",
        ),
    ] = False,
    apply: Annotated[
        bool,
        typer.Option("--apply", help="Persistently commit the simulated changes to --slot."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Run compound PoB2 what-if simulations (multi-slot, mod edits, passives, level, borrow)."""

    def _compute() -> dict[str, Any]:
        return execute_pob_what_if(
            slot=slot,
            equip_items=equip,
            edit_slot=edit_slot,
            add_mod_lines=add_mod,
            remove_mod_substrings=remove_mod,
            set_quality=set_quality,
            alloc_node_ids=alloc_node,
            dealloc_node_ids=dealloc_node,
            set_config=config_kv,
            level=level,
            borrow_from_slot=borrow_from,
            borrow_slots=borrow_slot,
            borrow_main_skill=borrow_main_skill,
            include_scenario_matrix=scenario_matrix,
            apply=apply,
        )

    def _render(data: dict[str, Any]) -> None:
        base_st = data["baseline_stats"]
        after_st = data["after_stats"]
        sp_delta = int(after_st["spirit_unreserved"]) - int(base_st["spirit_unreserved"])
        mode_tag = "NO-OP" if data.get("no_op") else ("applied" if data["applied"] else "preview")
        console.print(
            f"[bold cyan]PoB2 What-If Simulation[/bold cyan]  {data['slot']} ({mode_tag})"
        )
        console.print(
            f"  Effective DPS  {base_st['effective_dps']:,.1f} -> "
            f"[bold green]{after_st['effective_dps']:,.1f}[/bold green] "
            f"({data['effective_dps_pct']:+.2f}%)"
        )
        console.print(
            f"  Total EHP  {base_st['total_ehp']:,.1f} -> "
            f"[bold]{after_st['total_ehp']:,.1f}[/bold] "
            f"({data['total_ehp_pct']:+.2f}%) | Spirit Δ={sp_delta:+d}"
        )
        for attr in data.get("piece_attributions", []):
            console.print(
                f"    • {attr['label']} alone  DPS {attr['effective_dps_pct']:+.2f}%, "
                f"EHP {attr['total_ehp_pct']:+.2f}%"
            )
        if data["interaction_effective_dps_delta"] is not None:
            console.print(
                f"  Interaction  DPS {data['interaction_effective_dps_delta']:+,.2f}, "
                f"EHP {data['interaction_total_ehp_delta']:+,.2f}"
            )
        for warning in data["warnings"]:
            console.print(warning, markup=False)
        for sc in data.get("scenario_matrix", []):
            console.print(
                f"    {sc['scenario']}  DPS={sc['effective_dps']:,.1f} | EHP={sc['total_ehp']:,.1f}"
            )

    _run_cli(json_output, _compute, _render)


@pob_app.command("import-local")
def pob_import_local_cmd(
    name_or_path: Annotated[
        str | None,
        typer.Argument(
            help="Build name substring or .xml file path (omit to load the newest PoB2 build)."
        ),
    ] = None,
    builds_dir: Annotated[
        Path | None,
        typer.Option("--dir", help="Override local Path of Building (PoE2)/Builds directory."),
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    list_only: Annotated[
        bool,
        typer.Option("--list", help="List detected local PoB2 .xml builds without loading."),
    ] = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Discover or load saved local Path of Building (PoE2) .xml builds (zero-auth)."""

    def _compute() -> dict[str, Any]:
        return execute_pob_import_local(
            name_or_path=name_or_path,
            builds_dir=str(builds_dir) if builds_dir is not None else None,
            slot=slot,
            list_only=list_only,
        )

    def _render(data: dict[str, Any]) -> None:
        if list_only:
            table = Table(title="Local Path of Building (PoE2) Builds")
            table.add_column("Name", style="bold cyan")
            table.add_column("Class / Ascendancy")
            table.add_column("Lv", justify="right")
            table.add_column("Skill")
            table.add_column("Modified")
            for b in data.get("builds", []):
                asc = b.get("ascendancy_name") or b.get("class_name") or "?"
                table.add_row(
                    str(b["name"]),
                    str(asc),
                    str(b.get("level") or "-"),
                    str(b.get("main_skill") or "-"),
                    str(b["modified_at"])[:19],
                )
            console.print(table)
            return
        st = data["stats"]
        eff_lang = lang if lang is not None else get_preferred_language()
        if is_zh_language(eff_lang):
            _render_build_stats({**st, "slot": data["slot"]}, lang=eff_lang)
            return
        console.print(
            f"[bold green]Loaded local PoB2 build[/bold green] {data['build_name']} -> "
            f"[{data['slot']}] ({st.get('ascendancy_name') or st.get('class_name')} "
            f"Lv{st.get('level')}, DPS={st.get('effective_dps', 0):,.1f}, "
            f"EHP={st.get('total_ehp', 0):,.1f})"
        )

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("import-character")
def pob_import_character_cmd(
    character_name: Annotated[
        str | None,
        typer.Argument(help="GGG character name, or 国服 PoE2DB character URL / PoB Code."),
    ] = None,
    realm: Annotated[str, typer.Option("--realm", help="GGG realm (default: poe2).")] = "poe2",
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    list_only: Annotated[
        bool,
        typer.Option("--list", help="List characters on your GGG OAuth account."),
    ] = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Import a 国服 PoE2DB export or an international GGG account character."""

    def _compute() -> dict[str, Any]:
        return execute_pob_import_character(
            character_name=character_name,
            realm=realm,
            slot=slot,
            list_only=list_only,
        )

    def _render(data: dict[str, Any]) -> None:
        if "instructions" in data:
            typer.echo(data["instructions"])
            return
        if "characters" in data:
            table = Table(title=f"GGG Account Characters ({data['realm']})")
            table.add_column("Name", style="bold cyan")
            table.add_column("Class")
            table.add_column("Lv", justify="right")
            table.add_column("League")
            for c in data["characters"]:
                table.add_row(c["name"], c["class_name"], str(c["level"]), c["league"])
            console.print(table)
            return
        st = data["stats"]
        eff_lang = lang if lang is not None else get_preferred_language()
        if is_zh_language(eff_lang):
            _render_build_stats({**st, "slot": data["slot"]}, lang=eff_lang)
            return
        console.print(
            f"[bold green]Imported character[/bold green] ({data['realm']}) -> "
            f"[{data['slot']}] ({st.get('ascendancy_name') or st.get('class_name')} "
            f"Lv{st.get('level')}, DPS={st.get('effective_dps', 0):,.1f}, "
            f"EHP={st.get('total_ehp', 0):,.1f})"
        )

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("export")
def pob_export_cmd(
    fmt: Annotated[
        str, typer.Option("--format", "-f", help="Export format: code (eN...), xml, or ggg_json.")
    ] = "code",
    out_file: Annotated[
        Path | None, typer.Option("--out", "-o", help="Optional output file path.")
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Export a PoB2 build slot as an eN... share code, raw XML, or official GGG .build JSON."""

    def _compute() -> dict[str, Any]:
        if fmt not in ("code", "xml", "ggg_json"):
            raise ValueError(f"Unsupported --format {fmt!r}; expected code, xml, or ggg_json.")
        res = poe2_pob_export(slot=slot, fmt=fmt)  # type: ignore[arg-type]
        if res.get("ok") is False:
            raise RuntimeError(res["error"])
        if out_file is not None:
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(res["exported"], encoding="utf-8")
            res["out_file"] = str(out_file)
        return res

    def _render(data: dict[str, Any]) -> None:
        if data.get("out_file"):
            console.print(f"Exported [{data['slot']}] ({data['format']}) -> {data['out_file']}")
        else:
            typer.echo(data["exported"])

    _run_cli(json_output, _compute, _render)


@pob_app.command("equip")
def pob_equip_cmd(
    equip_slot: Annotated[
        str,
        typer.Option("--equip-slot", help="PoB2 equipment slot (e.g. 'Weapon 1', 'Body Armour')."),
    ],
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="PoB2 or Ctrl+C item text.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Path to item text file.")
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Persistently equip an item into a PoB2 build slot and return updated BuildStats."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        raw_txt = _read_item_input(file_path=file_path, text=item_text)
        assert raw_txt is not None
        pob_txt = normalize_item_text_for_pob2(normalize_cn_item_text(raw_txt))
        stats = svc.equip_item(pob_txt, target_slot=equip_slot, slot=slot)
        save_pob_slot_snapshot(svc, slot)
        out = stats.model_dump(mode="json")
        out["slot"] = slot
        out["equipped_slot"] = equip_slot
        return out

    _run_cli(json_output, _compute, lambda d: _render_build_stats(d, f"Equipped {equip_slot}"))


@pob_app.command("slots")
def pob_slots_cmd(
    clone_from: Annotated[
        str | None, typer.Option("--clone-from", help="Source slot to clone.")
    ] = None,
    clone_to: Annotated[
        str | None, typer.Option("--clone-to", help="Target slot for clone.")
    ] = None,
    delete_slot: Annotated[
        str | None, typer.Option("--delete", help="Delete a persisted build slot.")
    ] = None,
    create_slot: Annotated[
        str | None, typer.Option("--create", help="Create/reset a build slot.")
    ] = None,
    class_name: Annotated[
        str | None, typer.Option("--class", help="Class name when creating/resetting a slot.")
    ] = None,
    ascendancy: Annotated[
        str | None,
        typer.Option("--ascendancy", help="Ascendancy name when creating/resetting a slot."),
    ] = None,
    level: Annotated[
        int, typer.Option("--level", help="Character level when creating/resetting a slot.")
    ] = 85,
    gems: Annotated[
        list[str] | None,
        typer.Option("--gems", help="Socket group gem link text to add (repeatable)."),
    ] = None,
    custom_mods: Annotated[
        str | None,
        typer.Option("--custom-mods", help="Custom modifiers string to set on configTab."),
    ] = None,
    config_kv: Annotated[
        list[str] | None,
        typer.Option(
            "--config",
            help="Config key=value override (e.g. useFrenzyCharges=true, overrideShock=50).",
        ),
    ] = None,
    target_slot: Annotated[
        str, typer.Option("--slot", help="Slot for --gems / --custom-mods / --config mutations.")
    ] = "main",
    json_output: JsonOpt = False,
) -> None:
    """List, clone, create, configure, or delete persisted PoB2 build slots."""

    def _compute() -> dict[str, Any]:
        if delete_slot:
            delete_pob_slot_snapshot(None, delete_slot)
            return {"action": "deleted", "slot": delete_slot}

        if (
            not create_slot
            and not (clone_from and clone_to)
            and not gems
            and custom_mods is None
            and not config_kv
        ):
            slots_dir = get_pob_slot_snapshot_path("main").parent
            saved = sorted(p.stem for p in slots_dir.glob("*.xml")) if slots_dir.is_dir() else []
            return {"persisted_slots": saved, "slots_dir": str(slots_dir)}

        svc = get_build_service()

        if create_slot:
            stats = svc.create_character(
                class_name or "Sorceress",
                ascendancy,
                level=level,
                slot=create_slot,
            )
            save_pob_slot_snapshot(svc, create_slot)
            active_target = create_slot
        elif clone_from and clone_to:
            ensure_pob_slot_loaded(svc, slot=clone_from, require_existing=True)
            svc.clone_slot(clone_from, clone_to, activate=False)
            save_pob_slot_snapshot(svc, clone_to)
            active_target = clone_to
        else:
            active_target = target_slot

        if gems or custom_mods is not None or config_kv:
            if not create_slot and not (clone_from and clone_to):
                ensure_pob_slot_loaded(svc, slot=active_target, require_existing=True)
            for idx, gem_group in enumerate(gems or []):
                svc.set_gem_links(
                    gem_group.replace("\\n", "\n"),
                    slot=active_target,
                    include_in_full_dps=True,
                    set_main=(idx == 0),
                )
            cfg_dict = parse_config_kv_pairs(config_kv)
            if cfg_dict or custom_mods is not None:
                svc.set_config(cfg_dict or None, custom_mods=custom_mods, slot=active_target)
            save_pob_slot_snapshot(svc, active_target)
            stats = svc.get_stats(slot=active_target)
            out = stats.model_dump(mode="json")
            out["slot"] = active_target
            return out

        if create_slot or (clone_from and clone_to):
            out = svc.get_stats(slot=active_target).model_dump(mode="json")
            out["slot"] = active_target
            return out

        slots_dir = get_pob_slot_snapshot_path("main").parent
        saved = sorted(p.stem for p in slots_dir.glob("*.xml")) if slots_dir.is_dir() else []
        return {"persisted_slots": saved, "slots_dir": str(slots_dir)}

    def _render(data: dict[str, Any]) -> None:
        if "persisted_slots" in data:
            joined = ", ".join(data["persisted_slots"]) or "(none)"
            console.print(f"Persisted PoB2 slots ({data['slots_dir']}): {joined}")
        elif "action" in data:
            console.print(f"Slot {data['slot']!r}: {data['action']}")
        else:
            _render_build_stats(data, "Updated PoB2 Slot")

    _run_cli(json_output, _compute, _render)


@pob_app.command("day0-probe")
def pob_day0_probe_cmd(
    ascendancies: Annotated[
        list[str] | None,
        typer.Argument(help="Ascendancy name(s) to probe (omit to probe all live ascendancies)."),
    ] = None,
    template: Annotated[
        str,
        typer.Option(
            "--template",
            help="Geared L90 template: auto, caster_es_crit, attack_eva_crit, melee_armour_block.",
        ),
    ] = "auto",
    json_output: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Run version-agnostic geared L90 headless PoB2 Day-0 probes across ascendancies."""

    def _compute() -> dict[str, Any]:
        from typing import Literal, cast

        from poe2brain.pob.day0_probe import TemplateKind, run_day0_probe_suite

        valid = {"auto", "caster_es_crit", "attack_eva_crit", "melee_armour_block"}
        if template not in valid:
            raise ValueError(
                f"Unsupported --template {template!r} (expected one of {sorted(valid)})"
            )
        tpl = cast(TemplateKind | Literal["auto"], template)
        report = run_day0_probe_suite(ascendancies or None, template_override=tpl)
        return report.model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=f"Day-0 Geared L90 PoB2 Probes (tree {data.get('tree_version', '')})")
        table.add_column("Ascendancy", style="cyan")
        table.add_column("Template / Skill")
        table.add_column("Best 8pt DPS", justify="right", style="green")
        table.add_column("Best 8pt EHP", justify="right", style="yellow")
        table.add_column("Unmodeled Engine Tags")
        for p in data.get("probes") or []:
            bd = p.get("best_8pt_dps") or {}
            be = p.get("best_8pt_ehp") or {}
            unmod = sorted(
                {
                    t
                    for nd in (p.get("notable_deltas") or [])
                    for t in (nd.get("unmodeled_tags") or [])
                }
            )
            table.add_row(
                str(p.get("ascendancy_name", "")),
                f"{p.get('template', '')} / {p.get('skill_name', '')}",
                f"{bd.get('dps_mult', 1.0):.3f}x ({bd.get('points_spent', 0)}p)",
                f"{be.get('ehp_mult', 1.0):.3f}x ({be.get('points_spent', 0)}p)",
                ", ".join(unmod) or "-",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@pob_app.command("fix-gaps")
def pob_fix_gaps_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    target_ele: Annotated[
        float, typer.Option("--target-ele", help="Target Fire/Cold/Lightning resistance %.")
    ] = 75.0,
    target_chaos: Annotated[
        float, typer.Option("--target-chaos", help="Target Chaos resistance % (skipped if CI).")
    ] = 60.0,
    attr_buffer: Annotated[
        int, typer.Option("--attr-buffer", help="Extra Str/Dex/Int headroom above gem/gear reqs.")
    ] = 0,
    max_points: Annotated[
        int, typer.Option("--max-points", help="Max reachable passive points for Stage 4 fallback.")
    ] = 3,
    verify: Annotated[
        bool, typer.Option("--verify/--no-verify", help="Verify rune swaps in PoB2 scratch slot.")
    ] = True,
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Persistently apply solved quest/rune/catalyst/passive fixes to --slot.",
        ),
    ] = False,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Solve resistance & attribute gaps via quest rewards, runes, catalysts, and nearby nodes."""

    def _compute() -> dict[str, Any]:
        return execute_pob_fix_gaps(
            slot=slot,
            target_ele_resist=target_ele,
            target_chaos_resist=target_chaos,
            attr_buffer=attr_buffer,
            max_passive_points=max_points,
            verify_in_pob=verify,
            apply=apply,
        )

    def _render(data: dict[str, Any]) -> None:
        status = (
            "[green]RESOLVED[/green]"
            if data.get("all_gaps_resolved")
            else "[yellow]PARTIAL[/yellow]"
        )
        applied_tag = " [bold green](APPLIED)[/bold green]" if data.get("applied") else ""
        console.print(
            f"[bold cyan]PoB2 Gap Fixer ({data['slot_name']})[/bold cyan] — {status}{applied_tag}"
        )
        for idx, step in enumerate(data.get("steps") or [], start=1):
            v_tag = " [PoB2 verified]" if step.get("verified_in_pob") else ""
            console.print(
                f"  {idx}. [{step['stage']}] {step['action']} "
                f"({step['slot_or_target']}, {step['cost_summary']}){v_tag}"
            )
        for mut in data.get("applied_mutations") or []:
            console.print(f"  [green]Applied:[/green] {mut}")
        for rec in data.get("next_gear_recommendations") or []:
            console.print(f"  [yellow]Next gear fix:[/yellow] {rec}")

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("spirit")
def pob_spirit_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    weapon_set: Annotated[
        int | None, typer.Option("--weapon-set", help="Weapon set to optimize (1 or 2).")
    ] = None,
    extra_spirit: Annotated[
        int, typer.Option("--extra-spirit", help="Hypothetical extra Spirit headroom to simulate.")
    ] = 0,
    include: Annotated[
        list[str] | None,
        typer.Option("--include", help="Skills that must remain enabled (CSV/repeatable)."),
    ] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option("--exclude", help="Skills to exclude (CSV/repeatable)."),
    ] = None,
    candidates: Annotated[
        list[str] | None,
        typer.Option(
            "--candidates", help="Extra persistent buff/support candidates (CSV/repeatable)."
        ),
    ] = None,
    objective: Annotated[
        str, typer.Option("--objective", help="Optimization objective: balanced, dps, or ehp.")
    ] = "balanced",
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Persistently toggle equipped Spirit reservation gems in --slot (undoable).",
        ),
    ] = False,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Audit Weapon Set 1/2 Spirit pools and solve exact 0/1 knapsack Spirit reservations."""

    def _compute() -> dict[str, Any]:
        norm = normalize_pob_objective(objective)
        obj = "dps" if norm == "FullDPS" else ("ehp" if norm == "TotalEHP" else "balanced")
        return execute_pob_spirit(
            slot=slot,
            weapon_set=weapon_set,
            extra_spirit=extra_spirit,
            include_skills=include,
            exclude_skills=exclude,
            candidate_skills=candidates,
            objective=obj,
            apply=apply,
        )

    def _render(data: dict[str, Any]) -> None:
        applied_tag = " [bold green](APPLIED)[/bold green]" if data.get("applied") else ""
        console.print(
            f"[bold cyan]PoB2 Spirit Optimizer ({data['slot_name']})[/bold cyan]{applied_tag} "
            f"(WS{data['active_weapon_set']}, budget={data['capacity']}, "
            f"reserved={data['reserved_after']}, free={data['unreserved_after']})"
        )
        for chg in data.get("applied_changes") or []:
            console.print(f"  [green]Applied:[/green] {chg}")
        for pool in data.get("weapon_set_pools") or []:
            ov = " [red]OVERFLOW[/red]" if pool.get("is_overflowing") else ""
            console.print(
                f"  WS{pool['weapon_set']}: {pool['spirit_reserved']}/{pool['spirit_total']} "
                f"({pool['spirit_unreserved']:+d} free){ov}"
            )
        selected = ", ".join(
            f"{s['skill_name']}({s['cost']})" for s in (data.get("selected_skills") or [])
        )
        console.print(f"  [green]Selected:[/green] {selected or 'none'}")
        if data.get("dropped_skills"):
            dropped = ", ".join(f"{s['skill_name']}({s['cost']})" for s in data["dropped_skills"])
            console.print(f"  [yellow]Dropped :[/yellow] {dropped}")
        bp = data.get("next_breakpoint")
        if bp:
            console.print(
                f"  [cyan]Next breakpoint:[/cyan] +{bp['additional_spirit_needed']} Spirit "
                f"({bp['kind']}: {bp.get('target_skill') or 'resolve overflow'})"
            )

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("daemon")
def pob_daemon_cmd(
    action: Annotated[
        str, typer.Argument(help="Daemon action: status, start, or stop.")
    ] = "status",
    idle_timeout: Annotated[
        float, typer.Option("--idle-timeout", help="Idle auto-shutdown timeout in seconds.")
    ] = 300.0,
    json_output: JsonOpt = False,
) -> None:
    """Inspect, warm-start, or stop the local persistent headless PoB2 daemon."""
    from poe2brain.pob.daemon import (
        daemon_status,
        ensure_background_daemon,
        stop_background_daemon,
    )

    def _compute() -> dict[str, Any]:
        act = action.strip().lower()
        if act == "status":
            return daemon_status()
        if act == "start":
            sock = ensure_background_daemon(idle_timeout_seconds=idle_timeout)
            st = daemon_status(sock)
            st["started"] = bool(st["running"])
            return st
        if act == "stop":
            return stop_background_daemon()
        raise ValueError(f"Unsupported daemon action {action!r}; expected status, start, or stop.")

    def _render(data: dict[str, Any]) -> None:
        if "stopped" in data:
            console.print(
                f"PoB2 daemon stopped={data['stopped']} (was_running={data['was_running']}, "
                f"socket={data['socket_path']})"
            )
            return
        state = "[green]RUNNING[/green]" if data.get("running") else "[dim]STOPPED[/dim]"
        console.print(
            f"PoB2 daemon: {state} (pid={data.get('pid')}, socket={data.get('socket_path')})"
        )

    _run_cli(json_output, _compute, _render, suppress_update_notice=True)


@pob_app.command("tree")
def pob_tree_cmd(
    mode: Annotated[
        str,
        typer.Option("--mode", "-m", help="Mode: rank-wheels, prune, weapon-set, or steiner."),
    ] = "rank-wheels",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    stat: Annotated[
        str, typer.Option("--stat", help="Target stat (FullDPS, TotalEHP, Life, EnergyShield).")
    ] = "FullDPS",
    max_dist: Annotated[
        int, typer.Option("--max-dist", help="Max path distance for rank-wheels mode.")
    ] = 10,
    top: Annotated[int, typer.Option("--top", help="Top wheels or prune candidates.")] = 8,
    max_evals: Annotated[
        int, typer.Option("--max-evals", help="Max leaf evaluations in prune mode.")
    ] = 25,
    targets: Annotated[
        list[str] | None,
        typer.Option(
            "--targets",
            help="Comma-separated or repeatable target node names/IDs for --mode steiner.",
        ),
    ] = None,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Rank passive wheels, prune leaves, solve Steiner target paths, or analyze WS1/WS2 splits."""
    valid_modes = {"rank-wheels", "prune", "weapon-set", "steiner"}
    clean_mode = mode.strip().lower()
    if clean_mode not in valid_modes:
        raise typer.BadParameter(
            f"Unsupported --mode {mode!r}; expected rank-wheels, prune, weapon-set, or steiner."
        )

    def _compute() -> dict[str, Any]:
        return execute_pob_tree(
            mode=clean_mode,  # type: ignore[arg-type]
            slot=slot,
            stat=stat,
            max_path_dist=max_dist,
            top_n=top,
            max_evals=max_evals,
            targets=targets,
        )

    def _render(data: dict[str, Any]) -> None:
        slot_lbl = data.get("slot") or data.get("slot_name") or slot
        if data.get("mode") == "steiner" or "added_nodes" in data:
            console.print(
                f"[bold cyan]Steiner Passive Path ({slot_lbl})[/bold cyan] "
                f"targets={', '.join(data.get('resolved_target_names') or [])} | "
                f"{data.get('total_points_needed', 0)} pts "
                f"(saved {data.get('shared_travel_points_saved', 0)} vs naive "
                f"{data.get('naive_sum_points', 0)}) | "
                f"DPS {data.get('dps_pct', 0.0):+.2f}% | EHP {data.get('ehp_pct', 0.0):+.2f}%"
            )
            for nd in data.get("added_nodes") or []:
                mark = " [TARGET]" if nd.get("is_target") else ""
                console.print(
                    f"  {nd['step']}. {nd['name']} (id={nd['node_id']}, {nd['node_type']}){mark}"
                )
            for w in data.get("warnings") or []:
                console.print(f"  [yellow]Warning:[/yellow] {w}")
        elif "wheels" in data:
            console.print(
                f"[bold cyan]Passive Wheels ({slot_lbl}, stat={data['stat']})[/bold cyan]"
            )
            for idx, w in enumerate(data.get("wheels") or [], start=1):
                console.print(
                    f"  {idx}. {', '.join(w['notable_names'])} "
                    f"({w.get('total_points_needed', w.get('points_needed', 0))} pts, "
                    f"{w.get('stat_pct_per_point', w.get('per_point_pct', 0.0)):+.2f}%/pt, "
                    f"total {w.get('stat_pct', w.get('joint_pct', 0.0)):+.2f}%)"
                )
        elif "candidates" in data:
            console.print(
                f"[bold cyan]Prune Candidates ({slot_lbl}, stat={data['stat']})[/bold cyan]"
            )
            for idx, c in enumerate(data.get("candidates") or [], start=1):
                console.print(
                    f"  {idx}. {c['name']} (id={c['node_id']}, "
                    f"DPS {c.get('dps_pct', c.get('dps_delta_pct', 0.0)):+.2f}%, "
                    f"EHP {c.get('ehp_pct', c.get('ehp_delta_pct', 0.0)):+.2f}%, "
                    f"refund={c.get('refund_gold_cost', c.get('respec_gold_cost', 0)):,}g)"
                )
        else:
            console.print(
                f"[bold cyan]Weapon Set Tree Split ({slot_lbl})[/bold cyan] "
                f"WS1={data.get('ws1_points_used', 0)} / WS2={data.get('ws2_points_used', 0)} "
                f"(cap={data.get('max_weapon_set_points', 24)}, "
                f"unused={data.get('unused_weapon_set_capacity', 0)})"
            )
            for rec in data.get("recommendations") or []:
                ws_t = rec.get("target_weapon_set") or rec.get("weapon_set") or "Both"
                cat = rec.get("category") or rec.get("title") or ""
                console.print(f"  - [{ws_t}] {cat}: {rec['rationale']}")

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("ablate")
def pob_ablate_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    kind: Annotated[
        str,
        typer.Option("--kind", help="Contribution kind: all, node, gem, item, config, or affix."),
    ] = "all",
    equip_slot: Annotated[
        str | None,
        typer.Option(
            "--equip-slot",
            help="Equipment slot to ablate per-affix (required when --kind affix).",
        ),
    ] = None,
    top: Annotated[int, typer.Option("--top", help="Top N ranked contributions to return.")] = 12,
    max_per_kind: Annotated[
        int, typer.Option("--max-per-kind", help="Max candidates evaluated per kind.")
    ] = 10,
    pairs: Annotated[
        int,
        typer.Option(
            "--pairs",
            help="Run pairwise synergy ablation over top-K single-factor entries (0=off, >=2=on).",
        ),
    ] = 0,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Ablate nodes, support gems, items, config toggles, or per-item affixes non-destructively."""
    clean_kind = kind.strip().lower()
    if clean_kind not in {"all", "node", "gem", "item", "config", "affix"}:
        raise typer.BadParameter(
            f"Unsupported --kind {kind!r}; expected all, node, gem, item, config, or affix."
        )
    if clean_kind == "affix" and not (equip_slot and equip_slot.strip()):
        raise typer.BadParameter(
            "Pass --equip-slot <Slot> (e.g. 'Weapon 1', 'Body Armour') with --kind affix."
        )

    def _compute() -> dict[str, Any]:
        return execute_pob_ablate(
            slot=slot,
            kind=clean_kind,  # type: ignore[arg-type]
            top_k=top,
            max_candidates_per_kind=max_per_kind,
            equip_slot=equip_slot,
            pairs=pairs,
        )

    def _render(data: dict[str, Any]) -> None:
        status_tag = "complete" if data.get("complete") else "INCOMPLETE"
        eq_tag = f", slot={data['equip_slot']}" if data.get("equip_slot") else ""
        console.print(
            f"[bold cyan]PoB2 Ablation ({data['slot']}, kind={data['kind']}{eq_tag})[/bold cyan] "
            f"[{status_tag}] — Baseline DPS {data['baseline_dps']:,.1f} | "
            f"EHP {data['baseline_ehp']:,.1f} "
            f"({data['evaluated_candidates']}/{data['total_candidates']} evaluated)"
        )
        table = Table()
        table.add_column("Kind")
        table.add_column("Target", style="bold")
        table.add_column("DPS Δ%", justify="right")
        table.add_column("EHP Δ%", justify="right")
        table.add_column("Notes")
        for row in data.get("entries") or []:
            notes = list(row.get("notes") or [])
            if row.get("path_contribution"):
                notes.insert(0, f"path (+{row.get('orphaned_nodes', 0)} orphaned)")
            table.add_row(
                str(row["kind"]),
                str(row["label"]),
                f"{row['dps_delta_pct']:+.2f}%",
                f"{row['ehp_delta_pct']:+.2f}%",
                "; ".join(notes),
            )
        console.print(table)
        pair_rows = data.get("pairwise_entries") or []
        if pair_rows:
            ptable = Table(title="Pairwise Synergy Ablation")
            ptable.add_column("Pair", style="bold")
            ptable.add_column("Combined DPS%", justify="right")
            ptable.add_column("Additive%", justify="right")
            ptable.add_column("Synergy DPS%", justify="right")
            ptable.add_column("Synergy EHP%", justify="right")
            for prow in pair_rows:
                ptable.add_row(
                    f"{prow['first_label']} + {prow['second_label']}",
                    f"{prow['combined_dps_delta_pct']:+.2f}%",
                    f"{prow['additive_expected_pct']:+.2f}%",
                    f"{prow['synergy_dps_pct']:+.2f}%",
                    f"{prow['synergy_ehp_pct']:+.2f}%",
                )
            console.print(ptable)
        for note in data.get("summary_notes") or []:
            console.print(f"  [yellow]Note:[/yellow] {note}")

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("undo")
def pob_undo_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Undo the last mutation on a PoB2 build slot (up to 30 snapshots)."""

    def _compute() -> dict[str, Any]:
        return execute_pob_undo(slot=slot)

    def _render(data: dict[str, Any]) -> None:
        st = data["stats"]
        console.print(
            f"[bold cyan]Undone PoB2 Slot ({data['slot']})[/bold cyan] "
            f"(undo_depth={data['undo_depth']}, redo_depth={data['redo_depth']})"
        )
        _render_build_stats({**st, "slot": data["slot"]}, "Restored Build Stats", lang)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("redo")
def pob_redo_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Redo a previously undone mutation on a PoB2 build slot."""

    def _compute() -> dict[str, Any]:
        return execute_pob_redo(slot=slot)

    def _render(data: dict[str, Any]) -> None:
        st = data["stats"]
        console.print(
            f"[bold cyan]Redone PoB2 Slot ({data['slot']})[/bold cyan] "
            f"(undo_depth={data['undo_depth']}, redo_depth={data['redo_depth']})"
        )
        _render_build_stats({**st, "slot": data["slot"]}, "Restored Build Stats", lang)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("verify")
def pob_verify_cmd(
    expect: Annotated[
        str,
        typer.Option("--expect", help="Expected direction: up, down, or flat."),
    ],
    metric: Annotated[
        str,
        typer.Option("--metric", help="Metric to verify: dps or ehp."),
    ] = "dps",
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    tolerance: Annotated[
        float,
        typer.Option("--tolerance", help="Absolute % tolerance band treated as 'flat'."),
    ] = 0.05,
    fail_on_mismatch: Annotated[
        bool,
        typer.Option(
            "--fail-on-mismatch",
            help="Exit with code 1 when actual direction does not match --expect.",
        ),
    ] = False,
    equip: Annotated[
        list[str] | None,
        typer.Option(
            "--equip",
            help="Equip override as 'Slot=ItemTextOrFilePath' (repeatable).",
        ),
    ] = None,
    equip_slot: Annotated[
        str | None,
        typer.Option("--equip-slot", help="Equipment slot to test with --item-file/--item-text."),
    ] = None,
    item_file: Annotated[
        Path | None,
        typer.Option("--item-file", help="Path to candidate item text file for --equip-slot."),
    ] = None,
    item_text: Annotated[
        str | None,
        typer.Option("--item-text", help="Candidate item text for --equip-slot."),
    ] = None,
    edit_slot: Annotated[
        str | None,
        typer.Option("--edit-slot", help="Existing equipped slot to edit in place."),
    ] = None,
    add_mod: Annotated[
        list[str] | None,
        typer.Option("--add-mod", help="Explicit modifier line to append to --edit-slot."),
    ] = None,
    remove_mod: Annotated[
        list[str] | None,
        typer.Option("--remove-mod", help="Substring of explicit mod line(s) to strip."),
    ] = None,
    set_quality: Annotated[
        int | None,
        typer.Option("--set-quality", help="Override Quality % on --edit-slot."),
    ] = None,
    alloc_node: Annotated[
        list[int] | None,
        typer.Option("--alloc-node", help="Passive node ID to allocate (repeatable)."),
    ] = None,
    dealloc_node: Annotated[
        list[int] | None,
        typer.Option("--dealloc-node", help="Passive node ID to deallocate (repeatable)."),
    ] = None,
    config_kv: Annotated[
        list[str] | None,
        typer.Option("--config", help="Config key=value override (repeatable)."),
    ] = None,
    level: Annotated[
        int | None,
        typer.Option("--level", help="Override character level (1..100)."),
    ] = None,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Run a non-destructive CoW what-if and assert DPS/EHP direction (up, down, or flat)."""
    mismatch_exit = False

    def _compute() -> dict[str, Any]:
        nonlocal mismatch_exit
        data = execute_pob_verify(
            expect=expect,
            metric=metric,
            slot=slot,
            tolerance_pct=tolerance,
            equip_items=equip,
            equip_slot=equip_slot,
            item_text=item_text,
            item_file=str(item_file) if item_file is not None else None,
            edit_slot=edit_slot,
            add_mod_lines=add_mod,
            remove_mod_substrings=remove_mod,
            set_quality=set_quality,
            alloc_node_ids=alloc_node,
            dealloc_node_ids=dealloc_node,
            set_config=config_kv,
            level=level,
        )
        if fail_on_mismatch and not data.get("passed", False):
            mismatch_exit = True
        return data

    def _render(data: dict[str, Any]) -> None:
        badge = "[bold green]PASS[/bold green]" if data["passed"] else "[bold red]FAIL[/bold red]"
        console.print(
            f"[bold cyan]PoB2 Verify ({data['slot']} | {data['metric'].upper()})[/bold cyan] "
            f"{badge} — expected={data['expected']} actual={data['actual_direction']} "
            f"({data['delta_pct']:+.2f}%, {data['before']:,.2f} -> {data['after']:,.2f}) "
            f"[rolled_back={data['rolled_back']}]"
        )
        for warning in data.get("warnings") or []:
            console.print(f"  [yellow]Warning:[/yellow] {warning}", markup=False)

    _run_cli(json_output, _compute, _render, lang=lang)
    if mismatch_exit:
        raise typer.Exit(code=1)
