# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.models.builds import (
    BuildStats,
    WhatIfPieceAttribution,
    WhatIfPieceKind,
    WhatIfReport,
    WhatIfScenarioPoint,
)
from poe2brain.models.common import Poe2Model
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.stats import _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

CompareDomainKey = Literal["items", "passive_tree", "main_skill", "support_gems", "config"]
VerifyDirection = Literal["up", "down", "flat"]
VerifyMetric = Literal["dps", "ehp"]


class WhatIfSimulationReport(WhatIfReport):
    """Extended WhatIfReport carrying S10 NO-OP detection and character-level telemetry."""

    no_op: bool = False
    no_op_reasons: list[str] = Field(default_factory=list)
    level_before: int | None = None
    level_after: int | None = None


class VerifyExpectationReport(Poe2Model):
    """Structured directional assertion over a non-destructive CoW PoB2 `what-if` simulation."""

    slot: str = "main"
    metric: VerifyMetric = "dps"
    expected: VerifyDirection
    actual_direction: VerifyDirection
    passed: bool
    tolerance_pct: float = 0.05
    before: float = 0.0
    after: float = 0.0
    delta: float = 0.0
    delta_pct: float = 0.0
    dps_before: float = 0.0
    dps_after: float = 0.0
    dps_delta_pct: float = 0.0
    ehp_before: float = 0.0
    ehp_after: float = 0.0
    ehp_delta_pct: float = 0.0
    rolled_back: bool = True
    no_op: bool = False
    no_op_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    summary: str = ""


class CompareDomainAttribution(Poe2Model):
    """Single-domain counterfactual swap impact (Build B domain -> Build A baseline)."""

    rank: int = 1
    domain: CompareDomainKey
    label: str
    changed: bool = True
    dps_before: float = 0.0
    dps_after: float = 0.0
    dps_delta: float = 0.0
    dps_pct: float = 0.0
    ehp_before: float = 0.0
    ehp_after: float = 0.0
    ehp_delta: float = 0.0
    ehp_pct: float = 0.0
    summary: str = ""


class CompareAttributionReport(Poe2Model):
    """5-dimension counterfactual attribution explaining DPS/EHP gap from slot_a to slot_b."""

    slot_a: str
    slot_b: str
    dewatered: bool = False
    baseline_dps: float = 0.0
    baseline_ehp: float = 0.0
    target_dps: float = 0.0
    target_ehp: float = 0.0
    total_dps_delta: float = 0.0
    total_dps_pct: float = 0.0
    total_ehp_delta: float = 0.0
    total_ehp_pct: float = 0.0
    domains: list[CompareDomainAttribution] = Field(default_factory=list)
    top_bottleneck: CompareDomainKey | None = None
    top_bottleneck_label: str | None = None
    interaction_dps_delta: float = 0.0
    interaction_ehp_delta: float = 0.0
    warnings: list[str] = Field(default_factory=list)


def _normalize_equip_item_text(raw_text: str) -> str:
    """Normalize Chinese/clipboard item text for PoB2 using `pob.cn` when available."""
    try:
        from poe2brain.pob import cn as pob_cn

        fn = getattr(pob_cn, "normalize_item_text_for_pob2", None)
        if callable(fn):
            return str(fn(raw_text))
    except (ImportError, ValueError, OSError):
        pass
    return raw_text


def _stats_signature(stats: BuildStats) -> tuple[Any, ...]:
    return (
        stats.level,
        round(stats.effective_dps, 4),
        round(stats.total_ehp, 4),
        round(stats.life, 2),
        round(stats.energy_shield, 2),
        round(stats.mana, 2),
        stats.spirit_total,
        stats.spirit_reserved,
        stats.spirit_unreserved,
        round(stats.fire_resist, 2),
        round(stats.cold_resist, 2),
        round(stats.lightning_resist, 2),
        round(stats.chaos_resist, 2),
        stats.str_total,
        stats.dex_total,
        stats.int_total,
        stats.allocated_nodes,
        round(stats.attack_cast_speed, 4),
        round(stats.crit_chance, 4),
    )


def _try_export_xml(service: BuildService, slot_name: str) -> str | None:
    try:
        return service.export_build(slot_name, fmt="xml")
    except (Pob2BridgeError, OSError):
        return None


def _normalize_xml_for_diff(xml_text: str | None) -> str | None:
    if xml_text is None:
        return None
    return re.sub(r"Unique ID:\s*[0-9a-fA-F]+", "Unique ID: <id>", xml_text).strip()


def _edit_pob_item_text(
    raw_text: str,
    *,
    add_mod_lines: Sequence[str] | None = None,
    remove_mod_substrings: Sequence[str] | None = None,
    set_quality: int | None = None,
) -> str:
    """Apply surgical mod-line additions, substring removals, or Quality edits to a PoB2 item."""
    lines = raw_text.splitlines()
    if not lines:
        raise Pob2BridgeError("Cannot edit empty PoB2 item text")

    implicits_idx: int | None = None
    implicit_count = 0
    quality_idx: int | None = None
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("Quality:"):
            quality_idx = idx
        elif s.startswith("Implicits:"):
            implicits_idx = idx
            m = re.search(r"\d+", s)
            if m:
                implicit_count = int(m.group(0))
            break

    if set_quality is not None:
        q_line = f"Quality: {int(set_quality)}"
        if quality_idx is not None:
            lines[quality_idx] = q_line
        else:
            ins_at = implicits_idx if implicits_idx is not None else min(3, len(lines))
            lines.insert(ins_at, q_line)
            if implicits_idx is not None:
                implicits_idx += 1

    explicit_start = (
        (implicits_idx + 1 + implicit_count) if implicits_idx is not None else min(3, len(lines))
    )
    remove_subs = [s.strip().lower() for s in (remove_mod_substrings or ()) if s.strip()]
    if remove_subs:
        kept_head = lines[:explicit_start]
        kept_tail = [
            ln for ln in lines[explicit_start:] if not any(sub in ln.lower() for sub in remove_subs)
        ]
        lines = kept_head + kept_tail

    for mod_ln in add_mod_lines or ():
        cleaned = str(mod_ln).strip()
        if cleaned:
            lines.append(cleaned)

    return "\n".join(lines)


def _try_simulate_what_if_fast(
    service: BuildService,
    *,
    slot: str,
    equip_items: Mapping[str, str] | None,
    edit_slot: str | None,
    add_mod_lines: Sequence[str] | None,
    remove_mod_substrings: Sequence[str] | None,
    set_quality: int | None,
    alloc_node_ids: Sequence[int] | None,
    dealloc_node_ids: Sequence[int] | None,
    eff_config: Mapping[str, Any],
    eff_level: int | None,
) -> WhatIfSimulationReport | None:
    """Fast single-RPC in-Lua CoW simulation for non-destructive `what-if` / `verify`.

    Returns `None` to fall back cleanly to `_scratch_slot` when the bridge is a test double,
    an older bridge without `simulate_what_if_fast`, or an item/keystone requires `MAIN` mode.
    """
    if edit_slot and equip_items and edit_slot in equip_items:
        return None

    edited_item_text: str | None = None
    if edit_slot:
        before_raw = service.inspect_build(slot, include_item_raw=True)
        orig_item = next(
            (it for it in (before_raw.get("items") or ()) if it.get("slot") == edit_slot),
            None,
        )
        if orig_item is None or not isinstance(orig_item.get("raw"), str):
            raise Pob2BridgeError(f"Slot {slot!r} has no equipped item in {edit_slot!r} to edit")
        edited_item_text = _edit_pob_item_text(
            orig_item["raw"],
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
        )

    params: dict[str, Any] = {"slot": slot, "computeAttributions": True}
    if eff_level is not None:
        params["level"] = eff_level
    if eff_config:
        params["setConfig"] = dict(eff_config)
    if alloc_node_ids:
        params["allocNodeIds"] = [int(n) for n in alloc_node_ids]
    if dealloc_node_ids:
        params["deallocNodeIds"] = [int(n) for n in dealloc_node_ids]
    if equip_items:
        params["equipItems"] = {
            str(k): _normalize_equip_item_text(str(v)) for k, v in equip_items.items()
        }
    if edit_slot and edited_item_text is not None:
        params["editSlot"] = edit_slot
        params["editItemText"] = edited_item_text

    try:
        res = service.bridge.call("simulate_what_if_fast", params)
    except Pob2BridgeError as exc:
        if "Method not found" in str(exc):
            return None
        raise

    if not isinstance(res, Mapping) or res.get("fastCoW") is not True:
        return None

    skills_blk = res.get("skills")
    before_tree = res.get("beforeTree")
    after_tree = res.get("afterTree") or before_tree
    before_cfg = res.get("beforeConfig")
    after_cfg = res.get("afterConfig") or before_cfg
    before_items = res.get("beforeItems")
    after_items = res.get("afterItems") or before_items

    baseline_stats = _to_build_stats(
        res.get("beforeStats") or {},
        character=res.get("beforeCharacter"),
        skills=skills_blk,
        tree=before_tree,
        config=before_cfg,
        items=before_items,
    )
    after_stats = _to_build_stats(
        res.get("afterStats") or {},
        character=res.get("afterCharacter") or res.get("beforeCharacter"),
        skills=skills_blk,
        tree=after_tree,
        config=after_cfg,
        items=after_items,
    )

    warnings: list[str] = [str(w) for w in (res.get("warnings") or ())]
    no_op_reasons: list[str] = [str(r) for r in (res.get("noOpReasons") or ())]
    piece_rows = list(res.get("pieceResults") or ())

    stats_unchanged = _stats_signature(baseline_stats) == _stats_signature(after_stats)
    state_changed = bool(res.get("stateChanged"))
    is_no_op = (
        bool(res.get("noOp"))
        or (not piece_rows)
        or (not state_changed and stats_unchanged)
    )
    if is_no_op:
        if not no_op_reasons:
            no_op_reasons.append("Requested mutation produced zero state or stat change.")
        warnings.append("NO-OP: " + " ".join(no_op_reasons))

    after_alloc = {
        int(n) for n in ((after_tree or {}).get("allocatedNodeIds") or ())
    }
    jewel_nodes = {int(n) for n in (res.get("jewelNodeIds") or ())}
    for node in sorted(jewel_nodes.difference(after_alloc)):
        warnings.append(
            f"Jewel {node} is unallocated on the target tree. Its jewel is inactive."
        )

    base_dps = baseline_stats.effective_dps
    base_ehp = baseline_stats.total_ehp
    attributions: list[WhatIfPieceAttribution] = []
    interaction_dps = after_stats.effective_dps - base_dps
    interaction_ehp = after_stats.total_ehp - base_ehp

    for row in piece_rows:
        if not isinstance(row, Mapping):
            continue
        p_stats_raw = row.get("stats")
        if len(piece_rows) == 1:
            p_stats = after_stats
        else:
            p_stats = _to_build_stats(
                p_stats_raw if isinstance(p_stats_raw, Mapping) else {},
                character=res.get("beforeCharacter"),
                skills=skills_blk,
                tree=before_tree,
                config=before_cfg,
                items=before_items,
            )
        dps = p_stats.effective_dps - base_dps
        ehp = p_stats.total_ehp - base_ehp
        interaction_dps -= dps
        interaction_ehp -= ehp
        attributions.append(
            WhatIfPieceAttribution(
                label=str(row.get("label") or ""),
                kind=row.get("kind") or "config",
                effective_dps_delta=round(dps, 2),
                effective_dps_pct=round(100 * dps / base_dps, 2) if base_dps else 0.0,
                total_ehp_delta=round(ehp, 2),
                total_ehp_pct=round(100 * ehp / base_ehp, 2) if base_ehp else 0.0,
                spirit_unreserved_after=p_stats.spirit_unreserved,
                mana_sustainable_after=p_stats.mana_sustainable,
            )
        )

    if not after_stats.attributes_met:
        warnings.append(
            f"Unmet Attribute requirements after mutation "
            f"(Str {after_stats.str_total}/{after_stats.req_str}, "
            f"Dex {after_stats.dex_total}/{after_stats.req_dex}, "
            f"Int {after_stats.int_total}/{after_stats.req_int})."
        )
    if after_stats.spirit_unreserved < 0:
        warnings.append(
            f"Spirit overflow after mutation ({after_stats.spirit_reserved}/"
            f"{after_stats.spirit_total} reserved)."
        )
    if not after_stats.mana_payable:
        warnings.append(
            f"Main skill Mana cost ({after_stats.mana_cost:.0f}) exceeds "
            f"unreserved Mana ({after_stats.mana_unreserved:.0f})."
        )

    attributions.sort(key=lambda a: a.effective_dps_pct, reverse=True)

    dps_delta = after_stats.effective_dps - base_dps
    dps_pct = (dps_delta / base_dps * 100.0) if base_dps > 0 else 0.0
    ehp_delta = after_stats.total_ehp - base_ehp
    ehp_pct = (ehp_delta / base_ehp * 100.0) if base_ehp > 0 else 0.0

    return WhatIfSimulationReport(
        slot=slot,
        applied=False,
        rolled_back=True,
        no_op=is_no_op,
        no_op_reasons=no_op_reasons,
        level_before=baseline_stats.level,
        level_after=after_stats.level,
        baseline_stats=baseline_stats,
        after_stats=after_stats,
        effective_dps_delta=round(dps_delta, 2),
        effective_dps_pct=round(dps_pct, 2),
        total_ehp_delta=round(ehp_delta, 2),
        total_ehp_pct=round(ehp_pct, 2),
        edited_equipment_slot=edit_slot,
        edited_item_text=edited_item_text,
        borrowed_from_slot=None,
        piece_attributions=attributions,
        interaction_effective_dps_delta=round(interaction_dps, 2)
        if len(piece_rows) > 1
        else None,
        interaction_total_ehp_delta=round(interaction_ehp, 2) if len(piece_rows) > 1 else None,
        scenario_matrix=[],
        warnings=warnings,
    )


def what_if(
    service: BuildService,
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
    - Direct multi-slot item swaps (`equip_items`, with `zh-CN` normalization)
    - Isolated piece attribution and combined effects when borrowing from `borrow_from_slot`
    - Passive tree node swaps (`alloc_node_ids` / `dealloc_node_ids`) & `set_config`
    - Optional 3-preset scenario matrix (`as_configured`, `sustainable_pinnacle`, `mapping`)
    - Structured S10 `no_op` guard when requested mutations produce zero state change
    Never mutates `slot` unless `apply=True` (and pushes a 30-step undo snapshot before applying).
    """
    eff_config: dict[str, Any] = dict(set_config) if set_config else {}
    eff_level: int | None = level
    if eff_level is None and "level" in eff_config:
        raw_lvl = eff_config.pop("level")
        if isinstance(raw_lvl, bool) or not isinstance(raw_lvl, (int, float)):
            try:
                eff_level = int(str(raw_lvl).strip())
            except ValueError as exc:
                raise ValueError(
                    f"Invalid level value {raw_lvl!r} (expected integer 1..100)."
                ) from exc
        else:
            eff_level = int(raw_lvl)
    if eff_level is not None:
        if isinstance(eff_level, bool) or not (1 <= int(eff_level) <= 100):
            raise ValueError(f"Invalid character level {eff_level!r}; must be an integer 1..100.")
        eff_level = int(eff_level)

    if not apply and not borrow_from_slot and not include_scenario_matrix:
        fast_report = _try_simulate_what_if_fast(
            service,
            slot=slot,
            equip_items=equip_items,
            edit_slot=edit_slot,
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
            alloc_node_ids=alloc_node_ids,
            dealloc_node_ids=dealloc_node_ids,
            eff_config=eff_config,
            eff_level=eff_level,
        )
        if fast_report is not None:
            return fast_report

    with service._scratch_slot(slot, prefix="whatif", restore_slot=slot) as work_slot:
        before_build = service.inspect_build(work_slot, include_item_raw=bool(edit_slot))
        baseline_stats: BuildStats = before_build["stats"]
        before_xml = _normalize_xml_for_diff(_try_export_xml(service, work_slot))
        before_alloc = {int(n) for n in (before_build["tree"].get("allocatedNodeIds") or ())}
        before_cfg_input = dict((before_build.get("config") or {}).get("input") or {})
        before_custom_mods = str((before_build.get("config") or {}).get("customMods") or "")

        base_dps = baseline_stats.effective_dps
        base_ehp = baseline_stats.total_ehp
        edited_item_text: str | None = None
        warnings: list[str] = []
        no_op_reasons: list[str] = []
        all_pieces_noop = True
        pieces: list[tuple[str, WhatIfPieceKind, Callable[[str], object]]] = []
        jewel_nodes: set[int] = set()

        def equip(equipment_slot: str, item_text: str) -> Callable[[str], object]:
            normalized_text = _normalize_equip_item_text(item_text)
            if match := re.fullmatch(r"Jewel (\d+)", equipment_slot):
                jewel_nodes.add(int(match[1]))
            return lambda target: service.bridge.call(
                "equip_item",
                {"slot": target, "targetSlot": equipment_slot, "itemText": normalized_text},
            )

        if eff_level is not None:
            if eff_level == baseline_stats.level:
                no_op_reasons.append(f"Character level is already {eff_level}.")
            else:
                all_pieces_noop = False

            def set_lvl(target: str) -> object:
                try:
                    return service.bridge.call("set_level", {"slot": target, "level": eff_level})
                except Pob2BridgeError as exc:
                    if "Method not found" in str(exc):
                        return service.bridge.call(
                            "set_character", {"slot": target, "level": eff_level}
                        )
                    raise

            pieces.append((f"level:{eff_level}", "config", set_lvl))

        if borrow_from_slot:
            ref_summary = service.bridge.call(
                "get_build_summary", {"slot": borrow_from_slot, "includeItemRaw": True}
            )
            ref_items = {item["slot"]: item["raw"] for item in ref_summary["items"]}
            target_slots = borrow_slots
            if target_slots is None:
                target_slots = (
                    []
                    if borrow_main_skill
                    else [name for name in ref_items if not name.startswith(("Flask", "Charm"))]
                )
            for name in target_slots:
                if name in ref_items:
                    all_pieces_noop = False
                    pieces.append(
                        (
                            f"{borrow_from_slot}:{name}",
                            "equipment_slot",
                            equip(name, ref_items[name]),
                        )
                    )
                else:
                    warnings.append(
                        f"Reference slot {borrow_from_slot!r} has no item in {name!r}."
                    )
            if borrow_main_skill:
                all_pieces_noop = False
                pieces.append(
                    (
                        f"{borrow_from_slot}:Main Skill Links",
                        "main_skill_group",
                        lambda target: service.bridge.call(
                            "copy_main_skill_from_slot",
                            {"source": borrow_from_slot, "target": target},
                        ),
                    )
                )

        if edit_slot:
            orig_edit_item = next(
                (it for it in (before_build.get("items") or ()) if it.get("slot") == edit_slot),
                None,
            )
            edit_changed_text = True
            if orig_edit_item is not None and isinstance(orig_edit_item.get("raw"), str):
                preview_text = _edit_pob_item_text(
                    orig_edit_item["raw"],
                    add_mod_lines=add_mod_lines,
                    remove_mod_substrings=remove_mod_substrings,
                    set_quality=set_quality,
                )
                if preview_text == orig_edit_item["raw"]:
                    edit_changed_text = False
                    no_op_reasons.append(f"Item edit on {edit_slot!r} produced no text change.")
            if edit_changed_text:
                all_pieces_noop = False

            def edit_item(target: str) -> None:
                nonlocal edited_item_text
                summary = service.bridge.call(
                    "get_build_summary", {"slot": target, "includeItemRaw": True}
                )
                item = next(
                    (item for item in summary["items"] if item["slot"] == edit_slot), None
                )
                if item is None:
                    if target == work_slot:
                        raise Pob2BridgeError(
                            f"Slot {slot!r} has no equipped item in {edit_slot!r} to edit"
                        )
                    warnings.append(
                        f"The isolated edit of {edit_slot!r} needs an item from another change."
                    )
                    return
                text = _edit_pob_item_text(
                    item["raw"],
                    add_mod_lines=add_mod_lines,
                    remove_mod_substrings=remove_mod_substrings,
                    set_quality=set_quality,
                )
                service.bridge.call(
                    "equip_item", {"slot": target, "targetSlot": edit_slot, "itemText": text}
                )
                if target == work_slot:
                    edited_item_text = text

            pieces.append((f"edit:{edit_slot}", "edited_item", edit_item))

        for name, text in (equip_items or {}).items():
            all_pieces_noop = False
            pieces.append((f"equip:{name}", "equipment_slot", equip(name, text)))

        if dealloc_node_ids or alloc_node_ids:
            req_alloc = [int(n) for n in (alloc_node_ids or ())]
            req_dealloc = [int(n) for n in (dealloc_node_ids or ())]
            new_allocs = [n for n in req_alloc if n not in before_alloc]
            real_deallocs = [n for n in req_dealloc if n in before_alloc]
            if not new_allocs and not real_deallocs:
                no_op_reasons.append(
                    "Requested passive node allocation/deallocation matched current tree state."
                )
            else:
                all_pieces_noop = False

            def change_tree(target: str) -> None:
                if dealloc_node_ids:
                    service.bridge.call(
                        "dealloc_nodes", {"slot": target, "nodeIds": list(dealloc_node_ids)}
                    )
                if alloc_node_ids:
                    service.bridge.call(
                        "alloc_nodes", {"slot": target, "nodeIds": list(alloc_node_ids)}
                    )

            pieces.append(("Passive tree", "passive_tree", change_tree))

        unknown_cfg_keys: list[str] = []
        if eff_config:
            try:
                val_res = service.bridge.call(
                    "validate_config_keys", {"keys": list(eff_config.keys())}
                )
                if isinstance(val_res, Mapping) and isinstance(val_res.get("unknown"), list):
                    unknown_cfg_keys = [str(k) for k in val_res["unknown"]]
            except Exception:
                unknown_cfg_keys = []

            if unknown_cfg_keys:
                warnings.append(
                    f"Unrecognized PoB2 config key(s): {', '.join(unknown_cfg_keys)}."
                )

            cfg_changed_any = False
            unchanged_cfg_keys: list[str] = []
            for k, v in eff_config.items():
                if k in unknown_cfg_keys:
                    continue
                if k == "customMods":
                    if str(v or "") != before_custom_mods:
                        cfg_changed_any = True
                    else:
                        unchanged_cfg_keys.append(k)
                else:
                    cur_v = before_cfg_input.get(k)
                    if cur_v != v:
                        cfg_changed_any = True
                    else:
                        unchanged_cfg_keys.append(k)

            if not cfg_changed_any:
                if unknown_cfg_keys:
                    no_op_reasons.append(
                        f"Unknown PoB2 config key(s) had no effect: {', '.join(unknown_cfg_keys)}."
                    )
                if unchanged_cfg_keys:
                    no_op_reasons.append(
                        f"Config key(s) already set to requested value(s): "
                        f"{', '.join(unchanged_cfg_keys)}."
                    )
            else:
                all_pieces_noop = False

            pieces.append(
                (
                    "Configuration",
                    "config",
                    lambda target: service.bridge.call(
                        "set_config", {"slot": target, "values": dict(eff_config)}
                    ),
                )
            )

        if not pieces:
            no_op_reasons.append("No mutations were requested.")

        for _, _, mutate in pieces:
            mutate(work_slot)
        after_build = service.inspect_build(work_slot)
        after_stats: BuildStats = after_build["stats"]
        after_xml = _normalize_xml_for_diff(_try_export_xml(service, work_slot))

        stats_unchanged = _stats_signature(baseline_stats) == _stats_signature(after_stats)
        xml_unchanged = (
            before_xml is not None and after_xml is not None and before_xml == after_xml
        )
        is_no_op = (
            (not pieces)
            or (xml_unchanged and stats_unchanged)
            or (stats_unchanged and all_pieces_noop and bool(no_op_reasons))
        )
        if is_no_op:
            if not no_op_reasons:
                no_op_reasons.append("Requested mutation produced zero state or stat change.")
            warnings.append("NO-OP: " + " ".join(no_op_reasons))

        for node in sorted(jewel_nodes.difference(after_build["tree"]["allocatedNodeIds"])):
            warnings.append(
                f"Jewel {node} is unallocated on the target tree. Its jewel is inactive."
            )
        attributions: list[WhatIfPieceAttribution] = []
        interaction_dps = after_stats.effective_dps - base_dps
        interaction_ehp = after_stats.total_ehp - base_ehp
        for label, kind, mutate in pieces:
            piece_stats = after_stats
            if len(pieces) > 1:
                with service._scratch_slot(slot, prefix="whatif_probe") as probe:
                    mutate(probe)
                    piece_stats = service.get_stats(slot=probe)
            dps = piece_stats.effective_dps - base_dps
            ehp = piece_stats.total_ehp - base_ehp
            interaction_dps -= dps
            interaction_ehp -= ehp
            attributions.append(
                WhatIfPieceAttribution(
                    label=label,
                    kind=kind,
                    effective_dps_delta=round(dps, 2),
                    effective_dps_pct=round(100 * dps / base_dps, 2) if base_dps else 0.0,
                    total_ehp_delta=round(ehp, 2),
                    total_ehp_pct=round(100 * ehp / base_ehp, 2) if base_ehp else 0.0,
                    spirit_unreserved_after=piece_stats.spirit_unreserved,
                    mana_sustainable_after=piece_stats.mana_sustainable,
                )
            )
        if not after_stats.attributes_met:
            warnings.append(
                f"Unmet Attribute requirements after mutation "
                f"(Str {after_stats.str_total}/{after_stats.req_str}, "
                f"Dex {after_stats.dex_total}/{after_stats.req_dex}, "
                f"Int {after_stats.int_total}/{after_stats.req_int})."
            )
        if after_stats.spirit_unreserved < 0:
            warnings.append(
                f"Spirit overflow after mutation ({after_stats.spirit_reserved}/"
                f"{after_stats.spirit_total} reserved)."
            )
        if not after_stats.mana_payable:
            warnings.append(
                f"Main skill Mana cost ({after_stats.mana_cost:.0f}) exceeds "
                f"unreserved Mana ({after_stats.mana_unreserved:.0f})."
            )

        attributions.sort(key=lambda a: a.effective_dps_pct, reverse=True)

        scenario_matrix: list[WhatIfScenarioPoint] = []
        if include_scenario_matrix:
            as_cfg_d = after_stats.effective_dps - base_dps
            as_cfg_p = (as_cfg_d / base_dps * 100.0) if base_dps > 0 else 0.0
            scenario_matrix.append(
                WhatIfScenarioPoint(
                    scenario="as_configured",
                    effective_dps=round(after_stats.effective_dps, 2),
                    effective_dps_delta_vs_baseline=round(as_cfg_d, 2),
                    effective_dps_pct_vs_baseline=round(as_cfg_p, 2),
                    total_ehp=round(after_stats.total_ehp, 2),
                    total_ehp_delta_vs_baseline=round(after_stats.total_ehp - base_ehp, 2),
                    mana_sustainable=after_stats.mana_sustainable,
                    spirit_unreserved=after_stats.spirit_unreserved,
                )
            )
            base_dewater = service.audit_build(slot=slot, apply_dewater=False)
            after_dewater = service.audit_build(slot=work_slot, apply_dewater=False)
            b_sust = base_dewater.sustainable_pinnacle_stats
            a_sust = after_dewater.sustainable_pinnacle_stats
            sust_d = a_sust.effective_dps - b_sust.effective_dps
            sust_p = (
                (sust_d / b_sust.effective_dps * 100.0) if b_sust.effective_dps > 0 else 0.0
            )
            scenario_matrix.append(
                WhatIfScenarioPoint(
                    scenario="sustainable_pinnacle",
                    effective_dps=round(a_sust.effective_dps, 2),
                    effective_dps_delta_vs_baseline=round(sust_d, 2),
                    effective_dps_pct_vs_baseline=round(sust_p, 2),
                    total_ehp=round(a_sust.total_ehp, 2),
                    total_ehp_delta_vs_baseline=round(a_sust.total_ehp - b_sust.total_ehp, 2),
                    mana_sustainable=a_sust.mana_sustainable,
                    spirit_unreserved=a_sust.spirit_unreserved,
                )
            )
            map_cfg = {
                "enemyIsBoss": "None",
                "conditionKilledRecently": True,
                "conditionCritRecently": True,
            }
            with service._scratch_slot(slot, prefix="whatif_map") as probe_slot:
                service.bridge.call("set_config", {"slot": probe_slot, "values": map_cfg})
                b_map = service.get_stats(slot=probe_slot)

            with service._scratch_slot(work_slot, prefix="whatif_map") as probe_slot:
                service.bridge.call("set_config", {"slot": probe_slot, "values": map_cfg})
                a_map = service.get_stats(slot=probe_slot)

            map_d = a_map.effective_dps - b_map.effective_dps
            map_p = (map_d / b_map.effective_dps * 100.0) if b_map.effective_dps > 0 else 0.0
            scenario_matrix.append(
                WhatIfScenarioPoint(
                    scenario="mapping_clear",
                    effective_dps=round(a_map.effective_dps, 2),
                    effective_dps_delta_vs_baseline=round(map_d, 2),
                    effective_dps_pct_vs_baseline=round(map_p, 2),
                    total_ehp=round(a_map.total_ehp, 2),
                    total_ehp_delta_vs_baseline=round(a_map.total_ehp - b_map.total_ehp, 2),
                    mana_sustainable=a_map.mana_sustainable,
                    spirit_unreserved=a_map.spirit_unreserved,
                )
            )

        actually_applied = False
        if apply and not is_no_op:
            service._push_undo_snapshot(slot)
            service.clone_slot(work_slot, slot, activate=True)
            actually_applied = True

        dps_delta = after_stats.effective_dps - base_dps
        dps_pct = (dps_delta / base_dps * 100.0) if base_dps > 0 else 0.0
        ehp_delta = after_stats.total_ehp - base_ehp
        ehp_pct = (ehp_delta / base_ehp * 100.0) if base_ehp > 0 else 0.0

        return WhatIfSimulationReport(
            slot=slot,
            applied=actually_applied,
            rolled_back=not actually_applied,
            no_op=is_no_op,
            no_op_reasons=no_op_reasons,
            level_before=baseline_stats.level,
            level_after=after_stats.level,
            baseline_stats=baseline_stats,
            after_stats=after_stats,
            effective_dps_delta=round(dps_delta, 2),
            effective_dps_pct=round(dps_pct, 2),
            total_ehp_delta=round(ehp_delta, 2),
            total_ehp_pct=round(ehp_pct, 2),
            edited_equipment_slot=edit_slot,
            edited_item_text=edited_item_text,
            borrowed_from_slot=borrow_from_slot,
            piece_attributions=attributions,
            interaction_effective_dps_delta=round(interaction_dps, 2)
            if len(pieces) > 1
            else None,
            interaction_total_ehp_delta=round(interaction_ehp, 2) if len(pieces) > 1 else None,
            scenario_matrix=scenario_matrix,
            warnings=warnings,
        )


def _normalize_verify_direction(raw: str) -> VerifyDirection:
    norm = raw.strip().lower()
    if norm in ("up", "increase", "gain", "higher", "+"):
        return "up"
    if norm in ("down", "decrease", "drop", "lower", "-"):
        return "down"
    if norm in ("flat", "unchanged", "same", "neutral", "zero", "0"):
        return "flat"
    raise ValueError(f"Unsupported expected direction {raw!r}; expected 'up', 'down', or 'flat'.")


def _normalize_verify_metric(raw: str) -> VerifyMetric:
    norm = raw.strip().lower()
    if norm in (
        "dps",
        "fulldps",
        "full_dps",
        "effective_dps",
        "effectivedps",
        "offense",
        "offence",
    ):
        return "dps"
    if norm in ("ehp", "totalehp", "total_ehp", "defense", "defence"):
        return "ehp"
    raise ValueError(f"Unsupported metric {raw!r}; expected 'dps' or 'ehp'.")


def verify_expectation(
    service: BuildService,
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
    """Run a non-destructive CoW `what-if` and assert directional change on `dps` or `ehp`."""
    expected_dir = _normalize_verify_direction(expect)
    norm_metric = _normalize_verify_metric(metric)
    tol = max(0.0, float(tolerance_pct))

    sim = what_if(
        service,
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
        apply=False,
    )

    dps_before = float(sim.baseline_stats.effective_dps)
    dps_after = float(sim.after_stats.effective_dps)
    ehp_before = float(sim.baseline_stats.total_ehp)
    ehp_after = float(sim.after_stats.total_ehp)

    before_val, after_val = (
        (dps_before, dps_after) if norm_metric == "dps" else (ehp_before, ehp_after)
    )
    raw_delta = after_val - before_val
    if abs(before_val) > 1e-9:
        raw_delta_pct = (raw_delta / before_val) * 100.0
    elif abs(after_val) <= 1e-9:
        raw_delta_pct = 0.0
    else:
        raw_delta_pct = 100.0 if after_val > 0.0 else -100.0

    if abs(raw_delta_pct) <= tol:
        actual_dir: VerifyDirection = "flat"
    elif raw_delta_pct > tol:
        actual_dir = "up"
    else:
        actual_dir = "down"

    passed = actual_dir == expected_dir
    status_word = "PASS" if passed else "FAIL"
    summary = (
        f"{status_word}: {norm_metric.upper()} moved {actual_dir} ({raw_delta_pct:+.2f}%, "
        f"{before_val:,.2f} -> {after_val:,.2f}); expected {expected_dir} (tol=±{tol:.2f}%)."
    )

    return VerifyExpectationReport(
        slot=slot,
        metric=norm_metric,
        expected=expected_dir,
        actual_direction=actual_dir,
        passed=passed,
        tolerance_pct=tol,
        before=round(before_val, 2),
        after=round(after_val, 2),
        delta=round(raw_delta, 2),
        delta_pct=round(raw_delta_pct, 4),
        dps_before=round(dps_before, 2),
        dps_after=round(dps_after, 2),
        dps_delta_pct=sim.effective_dps_pct,
        ehp_before=round(ehp_before, 2),
        ehp_after=round(ehp_after, 2),
        ehp_delta_pct=sim.total_ehp_pct,
        rolled_back=True,
        no_op=sim.no_op,
        no_op_reasons=list(sim.no_op_reasons),
        warnings=list(sim.warnings),
        summary=summary,
    )


def _find_active_skill_set(root: ET.Element) -> ET.Element | None:
    skills_el = root.find("Skills")
    if skills_el is None:
        return None
    active_id = skills_el.get("activeSkillSet")
    sets = skills_el.findall("SkillSet")
    if sets:
        if active_id:
            matched = next((ss for ss in sets if ss.get("id") == active_id), None)
            if matched is not None:
                return matched
        return sets[0]
    return skills_el


def _main_socket_group_index(root: ET.Element, inspected: Mapping[str, Any]) -> int:
    skills_blk = inspected.get("skills") or {}
    raw_idx = skills_blk.get("mainSocketGroup")
    if isinstance(raw_idx, int) and raw_idx >= 1:
        return raw_idx
    build_el = root.find("Build")
    if build_el is not None:
        raw_attr = build_el.get("mainSocketGroup")
        if raw_attr and raw_attr.isdigit():
            return int(raw_attr)
    return 1


def _is_support_gem_el(gem_el: ET.Element, support_names: set[str]) -> bool:
    sid = str(gem_el.get("skillId") or "")
    gid = str(gem_el.get("gemId") or "")
    name = str(gem_el.get("nameSpec") or "").strip().lower()
    if sid.startswith("Support") or "SupportGem" in gid:
        return True
    return bool(name and name in support_names)


def _support_names_from_inspected(inspected: Mapping[str, Any], group_idx: int) -> set[str]:
    skills_blk = inspected.get("skills") or {}
    groups = skills_blk.get("socketGroups") or ()
    grp = next(
        (g for g in groups if isinstance(g, Mapping) and int(g.get("index") or 0) == group_idx),
        None,
    )
    if grp is None:
        return set()
    return {
        str(g.get("name") or g.get("nameSpec") or "").strip().lower()
        for g in (grp.get("gems") or ())
        if isinstance(g, Mapping) and g.get("isSupport")
    }


def _swap_xml_section(root_a: ET.Element, root_b: ET.Element, tag: str) -> bool:
    sec_b = root_b.find(tag)
    if sec_b is None:
        return False
    sec_a = root_a.find(tag)
    if sec_a is not None:
        if ET.tostring(sec_a, encoding="unicode") == ET.tostring(sec_b, encoding="unicode"):
            return False
        idx = list(root_a).index(sec_a)
        root_a.remove(sec_a)
        root_a.insert(idx, copy.deepcopy(sec_b))
    else:
        root_a.append(copy.deepcopy(sec_b))
    return True


def _build_domain_swapped_xml(
    domain: CompareDomainKey,
    xml_a: str,
    xml_b: str,
    insp_a: Mapping[str, Any],
    insp_b: Mapping[str, Any],
) -> tuple[str, bool, str]:
    root_a = ET.fromstring(xml_a)
    root_b = ET.fromstring(xml_b)

    if domain == "items":
        changed = _swap_xml_section(root_a, root_b, "Items")
        # Remap item-granted <Skill source="Item:<id>:..."> references to Build B's new item IDs
        # so Build A's support gems stay linked to granted skills (e.g. Choir of the Storm).
        b_source_by_slot: dict[str, str] = {}
        b_source_by_skill_id: dict[str, str] = {}
        ss_b = _find_active_skill_set(root_b)
        if ss_b is not None:
            for sg_b in ss_b.findall("Skill"):
                src_b = sg_b.get("source") or ""
                if not src_b.startswith("Item:"):
                    continue
                sl_b = sg_b.get("slot") or ""
                if sl_b:
                    b_source_by_slot.setdefault(sl_b, src_b)
                for g_b in sg_b.findall("Gem"):
                    sid_b = g_b.get("skillId") or ""
                    if sid_b and not sid_b.startswith("Support"):
                        b_source_by_skill_id.setdefault(sid_b, src_b)
        ss_a = _find_active_skill_set(root_a)
        if ss_a is not None:
            for sg_a in ss_a.findall("Skill"):
                src_a = sg_a.get("source") or ""
                if not src_a.startswith("Item:"):
                    continue
                sl_a = sg_a.get("slot") or ""
                new_src = None
                for g_a in sg_a.findall("Gem"):
                    sid_a = g_a.get("skillId") or ""
                    if sid_a and sid_a in b_source_by_skill_id:
                        new_src = b_source_by_skill_id[sid_a]
                        break
                if new_src is None and sl_a and sl_a in b_source_by_slot:
                    new_src = b_source_by_slot[sl_a]
                if new_src is not None:
                    sg_a.set("source", new_src)
                else:
                    sg_a.attrib.pop("source", None)
        # Align tree jewel <Sockets> itemId references with B's <Items> for A's allocated sockets.
        spec_a = root_a.find("Tree/Spec")
        spec_b = root_b.find("Tree/Spec")
        if spec_a is not None and spec_b is not None:
            alloc_a = {
                int(tok)
                for tok in (spec_a.get("nodes") or "").split(",")
                if tok.strip().isdigit()
            }
            socks_a = spec_a.find("Sockets")
            socks_b = spec_b.find("Sockets")
            if socks_a is not None:
                spec_a.remove(socks_a)
            if socks_b is not None:
                new_socks = ET.Element("Sockets")
                for s_el in socks_b.findall("Socket"):
                    nid = s_el.get("nodeId")
                    if nid and nid.isdigit() and int(nid) in alloc_a:
                        new_socks.append(copy.deepcopy(s_el))
                spec_a.append(new_socks)
        return (
            ET.tostring(root_a, encoding="unicode"),
            changed,
            "Swapped all equipped items and matching socketed jewels from Build B into Build A.",
        )

    if domain == "passive_tree":
        spec_a_orig = root_a.find("Tree/Spec")
        a_socket_items: list[tuple[str, str]] = []
        if spec_a_orig is not None:
            socks_a = spec_a_orig.find("Sockets")
            if socks_a is not None:
                for s_el in socks_a.findall("Socket"):
                    nid = s_el.get("nodeId") or ""
                    iid = s_el.get("itemId") or ""
                    if nid and iid and iid != "0":
                        a_socket_items.append((nid, iid))

        changed = _swap_xml_section(root_a, root_b, "Tree")
        build_a = root_a.find("Build")
        build_b = root_b.find("Build")
        if build_a is not None and build_b is not None:
            for attr in ("className", "ascendClassName"):
                if attr in build_b.attrib and build_a.get(attr) != build_b.get(attr):
                    build_a.set(attr, build_b.attrib[attr])
                    changed = True

        # Preserve Build A's equipped jewels in Build B's allocated jewel sockets.
        spec_new = root_a.find("Tree/Spec")
        if spec_new is not None:
            alloc_b = {
                int(tok)
                for tok in (spec_new.get("nodes") or "").split(",")
                if tok.strip().isdigit()
            }
            socks_b = spec_new.find("Sockets")
            b_socket_node_ids: list[str] = []
            if socks_b is not None:
                for s_el in socks_b.findall("Socket"):
                    nid = s_el.get("nodeId") or ""
                    if nid and nid.isdigit() and int(nid) in alloc_b:
                        b_socket_node_ids.append(nid)
                spec_new.remove(socks_b)
            preserved_socks = ET.Element("Sockets")
            used_nodes: set[str] = set()
            unplaced_iids: list[str] = []
            for nid, iid in a_socket_items:
                if nid.isdigit() and int(nid) in alloc_b and nid not in used_nodes:
                    ET.SubElement(preserved_socks, "Socket", {"nodeId": nid, "itemId": iid})
                    used_nodes.add(nid)
                else:
                    unplaced_iids.append(iid)
            for iid in unplaced_iids:
                avail = next((bn for bn in b_socket_node_ids if bn not in used_nodes), None)
                if avail is not None:
                    ET.SubElement(preserved_socks, "Socket", {"nodeId": avail, "itemId": iid})
                    used_nodes.add(avail)
            spec_new.append(preserved_socks)

        return (
            ET.tostring(root_a, encoding="unicode"),
            changed,
            "Swapped passive tree allocation (and ascendancy tree) from Build B into Build A.",
        )

    if domain in ("main_skill", "support_gems"):
        ss_a = _find_active_skill_set(root_a)
        ss_b = _find_active_skill_set(root_b)
        if ss_a is None or ss_b is None:
            return xml_a, False, "Missing <Skills> section in one of the builds."
        idx_a = _main_socket_group_index(root_a, insp_a)
        idx_b = _main_socket_group_index(root_b, insp_b)
        sgs_a = ss_a.findall("Skill")
        sgs_b = ss_b.findall("Skill")
        if not (1 <= idx_a <= len(sgs_a)) or not (1 <= idx_b <= len(sgs_b)):
            return xml_a, False, "Main socket group index out of range."
        grp_a = sgs_a[idx_a - 1]
        grp_b = sgs_b[idx_b - 1]
        sup_names_a = _support_names_from_inspected(insp_a, idx_a)
        sup_names_b = _support_names_from_inspected(insp_b, idx_b)

        gems_a = list(grp_a.findall("Gem"))
        gems_b = list(grp_b.findall("Gem"))
        actives_a = [g for g in gems_a if not _is_support_gem_el(g, sup_names_a)]
        supports_a = [g for g in gems_a if _is_support_gem_el(g, sup_names_a)]
        actives_b = [g for g in gems_b if not _is_support_gem_el(g, sup_names_b)]
        supports_b = [g for g in gems_b if _is_support_gem_el(g, sup_names_b)]

        if domain == "main_skill":
            before_sig = [ET.tostring(g, encoding="unicode") for g in actives_a]
            after_sig = [ET.tostring(g, encoding="unicode") for g in actives_b]
            changed = before_sig != after_sig
            new_gems = [
                *(copy.deepcopy(g) for g in actives_b),
                *(copy.deepcopy(g) for g in supports_a),
            ]
            b_names = [g.get("nameSpec") or "?" for g in actives_b]
            summary = f"Swapped main active gem ({', '.join(b_names) or 'none'}) from Build B."
        else:
            before_sig = [ET.tostring(g, encoding="unicode") for g in supports_a]
            after_sig = [ET.tostring(g, encoding="unicode") for g in supports_b]
            changed = before_sig != after_sig
            new_gems = [
                *(copy.deepcopy(g) for g in actives_a),
                *(copy.deepcopy(g) for g in supports_b),
            ]
            b_names = [g.get("nameSpec") or "?" for g in supports_b]
            summary = f"Swapped support gems ({', '.join(b_names) or 'none'}) from Build B."

        for old_g in gems_a:
            grp_a.remove(old_g)
        for new_g in new_gems:
            grp_a.append(new_g)

        return ET.tostring(root_a, encoding="unicode"), changed, summary

    # domain == "config"
    changed = _swap_xml_section(root_a, root_b, "Config")
    return (
        ET.tostring(root_a, encoding="unicode"),
        changed,
        "Swapped PoB2 configuration toggles & custom modifiers from Build B into Build A.",
    )


def _export_dewatered_snapshot(
    service: BuildService,
    slot_name: str,
) -> tuple[dict[str, Any], str, BuildStats]:
    """Dewater `slot_name` via fast in-Lua CoW (or scratch fallback)."""
    try:
        fast = service.bridge.call("dewater_export_snapshot", {"slot": slot_name})
    except Exception:
        fast = None
    if (
        isinstance(fast, Mapping)
        and fast.get("fastCoW") is True
        and isinstance(fast.get("xml"), str)
        and isinstance(fast.get("summary"), Mapping)
    ):
        raw = fast["summary"]
        typed_stats = _to_build_stats(
            raw.get("stats") or {},
            character=raw.get("character"),
            skills=raw.get("skills"),
            tree=raw.get("tree"),
            config=raw.get("config"),
            items=raw.get("items"),
        )
        insp = {
            "slot": raw.get("slot", slot_name),
            "rev": raw.get("rev", 1),
            "character": raw.get("character") or {},
            "stats": typed_stats,
            "raw_pob_stats": raw.get("stats") or {},
            "skills": raw.get("skills") or {},
            "tree": raw.get("tree") or {},
            "items": raw.get("items") or [],
            "config": raw.get("config") or {},
        }
        return insp, str(fast["xml"]), typed_stats

    with service._scratch_slot(slot_name, prefix="dw_snap", restore_slot=slot_name) as dw_slot:
        applied_via_bridge = False
        try:
            res = service.bridge.call("audit_build", {"slot": dw_slot, "apply": True})
            applied_via_bridge = isinstance(res, Mapping) and (
                "sustainableStats" in res or "rawStats" in res or "ok" in res
            )
        except Exception:
            applied_via_bridge = False
        if not applied_via_bridge:
            service.audit_build(dw_slot, apply_dewater=True)
        insp = service.inspect_build(dw_slot, include_item_raw=False)
        xml = service.export_build(dw_slot, fmt="xml")
        return insp, xml, insp["stats"]


def attribute_compare_slots(
    service: BuildService,
    slot_a: str,
    slot_b: str,
    *,
    dewater: bool = False,
    precomputed_a: tuple[dict[str, Any], str, BuildStats] | None = None,
    precomputed_b: tuple[dict[str, Any], str, BuildStats] | None = None,
) -> CompareAttributionReport:
    """Perform 5-domain single-variable counterfactual swaps (Build B -> Build A) via CoW.

    When `dewater=True`, exports the dewatered Pinnacle Boss XML snapshot once for Build A and
    once for Build B before running the 5 counterfactual swaps directly (avoiding repeated full
    dewatering passes on every swap).
    """
    in_place_config_stats: BuildStats | None = None
    if dewater:
        if precomputed_a is None and precomputed_b is None:
            try:
                pair_raw = service.bridge.call(
                    "dewater_export_pair",
                    {"slotA": slot_a, "slotB": slot_b, "evalConfigSwap": True},
                )
            except Exception:
                pair_raw = None
            if (
                isinstance(pair_raw, Mapping)
                and pair_raw.get("fastCoW") is True
                and isinstance(pair_raw.get("slotA"), Mapping)
                and isinstance(pair_raw.get("slotB"), Mapping)
            ):

                def _unpack_dw(
                    blk: Mapping[str, Any], s_name: str
                ) -> tuple[dict[str, Any], str, BuildStats]:
                    raw = blk["summary"]
                    typed_st = _to_build_stats(
                        raw.get("stats") or {},
                        character=raw.get("character"),
                        skills=raw.get("skills"),
                        tree=raw.get("tree"),
                        config=raw.get("config"),
                        items=raw.get("items"),
                    )
                    insp = {
                        "slot": raw.get("slot", s_name),
                        "rev": raw.get("rev", 1),
                        "character": raw.get("character") or {},
                        "stats": typed_st,
                        "raw_pob_stats": raw.get("stats") or {},
                        "skills": raw.get("skills") or {},
                        "tree": raw.get("tree") or {},
                        "items": raw.get("items") or [],
                        "config": raw.get("config") or {},
                    }
                    return insp, str(blk["xml"]), typed_st

                precomputed_a = _unpack_dw(pair_raw["slotA"], slot_a)
                precomputed_b = _unpack_dw(pair_raw["slotB"], slot_b)
                cfg_sm = pair_raw.get("configSwapSummary")
                if isinstance(cfg_sm, Mapping) and isinstance(cfg_sm.get("stats"), Mapping):
                    in_place_config_stats = _to_build_stats(
                        cfg_sm.get("stats") or {},
                        character=cfg_sm.get("character"),
                        skills=cfg_sm.get("skills"),
                        tree=cfg_sm.get("tree"),
                        config=cfg_sm.get("config"),
                        items=cfg_sm.get("items"),
                    )

        insp_a, xml_a, stats_a = (
            precomputed_a
            if precomputed_a is not None
            else _export_dewatered_snapshot(service, slot_a)
        )
        insp_b, xml_b, stats_b = (
            precomputed_b
            if precomputed_b is not None
            else _export_dewatered_snapshot(service, slot_b)
        )
    else:
        insp_a = service.inspect_build(slot_a, include_item_raw=False)
        insp_b = service.inspect_build(slot_b, include_item_raw=False)
        xml_a = service.export_build(slot_a, fmt="xml")
        xml_b = service.export_build(slot_b, fmt="xml")
        stats_a = insp_a["stats"]
        stats_b = insp_b["stats"]

    def _eff_dps(st: BuildStats) -> float:
        return st.full_dps if st.full_dps > 0 else st.effective_dps

    base_dps = _eff_dps(stats_a)
    base_ehp = stats_a.total_ehp
    target_dps = _eff_dps(stats_b)
    target_ehp = stats_b.total_ehp

    def _pct(before: float, delta: float) -> float:
        if abs(before) > 1e-9:
            return round((delta / before) * 100.0, 2)
        if abs(delta) <= 1e-9:
            return 0.0
        return 100.0 if delta > 0 else -100.0

    domain_specs: tuple[tuple[CompareDomainKey, str], ...] = (
        ("items", "Items"),
        ("passive_tree", "Passive Tree"),
        ("main_skill", "Main Skill"),
        ("support_gems", "Support Gems"),
        ("config", "Config"),
    )

    results: list[CompareDomainAttribution] = []
    warnings: list[str] = []

    prepared_domains: list[tuple[CompareDomainKey, str, str, bool, str]] = []
    cfg_a_blk = insp_a.get("config") if isinstance(insp_a.get("config"), Mapping) else None
    cfg_b_blk = insp_b.get("config") if isinstance(insp_b.get("config"), Mapping) else None
    for domain_key, domain_label in domain_specs:
        swapped_xml, changed, summary_txt = _build_domain_swapped_xml(
            domain_key, xml_a, xml_b, insp_a, insp_b
        )
        if (
            domain_key == "config"
            and changed
            and cfg_a_blk is not None
            and cfg_b_blk is not None
            and "input" in cfg_a_blk
            and "input" in cfg_b_blk
            and dict(cfg_a_blk.get("input") or {}) == dict(cfg_b_blk.get("input") or {})
            and str(cfg_a_blk.get("customMods") or "") == str(cfg_b_blk.get("customMods") or "")
        ):
            changed = False
        prepared_domains.append((domain_key, domain_label, swapped_xml, changed, summary_txt))

    changed_snapshots = [
        {"id": dk, "xml": s_xml}
        for dk, _dl, s_xml, chg, _stxt in prepared_domains
        if chg and not (dk == "config" and in_place_config_stats is not None)
    ]

    batch_eval: dict[str, tuple[BuildStats | None, str | None]] | None = None
    if changed_snapshots:
        try:
            raw_batch = service.bridge.call(
                "eval_xml_snapshots_batch",
                {"restoreSlot": slot_a, "snapshots": changed_snapshots},
            )
        except Exception:
            raw_batch = None
        if (
            isinstance(raw_batch, Mapping)
            and raw_batch.get("fastCoW") is True
            and isinstance(raw_batch.get("results"), list)
        ):
            batch_eval = {}
            for row in raw_batch["results"]:
                if not isinstance(row, Mapping):
                    continue
                rid = str(row.get("id") or "")
                if row.get("ok") is True and isinstance(row.get("summary"), Mapping):
                    sm = row["summary"]
                    st = _to_build_stats(
                        sm.get("stats") or {},
                        character=sm.get("character"),
                        skills=sm.get("skills"),
                        tree=sm.get("tree"),
                        config=sm.get("config"),
                        items=sm.get("items"),
                    )
                    batch_eval[rid] = (st, None)
                else:
                    batch_eval[rid] = (None, str(row.get("error") or "snapshot eval failed"))
    if in_place_config_stats is not None and batch_eval is not None:
        batch_eval["config"] = (in_place_config_stats, None)
    elif in_place_config_stats is not None and not changed_snapshots:
        batch_eval = {"config": (in_place_config_stats, None)}

    def _append_unchanged(domain_key: CompareDomainKey, domain_label: str) -> None:
        results.append(
            CompareDomainAttribution(
                domain=domain_key,
                label=domain_label,
                changed=False,
                dps_before=round(base_dps, 2),
                dps_after=round(base_dps, 2),
                dps_delta=0.0,
                dps_pct=0.0,
                ehp_before=round(base_ehp, 2),
                ehp_after=round(base_ehp, 2),
                ehp_delta=0.0,
                ehp_pct=0.0,
                summary=f"No differences in {domain_label} between {slot_a} and {slot_b}.",
            )
        )

    def _append_failed(domain_key: CompareDomainKey, domain_label: str, err_msg: str) -> None:
        warnings.append(f"Counterfactual swap for {domain_label} failed: {err_msg}")
        results.append(
            CompareDomainAttribution(
                domain=domain_key,
                label=domain_label,
                changed=True,
                dps_before=round(base_dps, 2),
                dps_after=round(base_dps, 2),
                dps_delta=0.0,
                dps_pct=0.0,
                ehp_before=round(base_ehp, 2),
                ehp_after=round(base_ehp, 2),
                ehp_delta=0.0,
                ehp_pct=0.0,
                summary=f"Swap failed: {err_msg}",
            )
        )

    def _append_changed(
        domain_key: CompareDomainKey,
        domain_label: str,
        after_st: BuildStats,
        summary_txt: str,
    ) -> None:
        after_dps = _eff_dps(after_st)
        after_ehp = after_st.total_ehp
        d_dps = round(after_dps - base_dps, 2)
        d_ehp = round(after_ehp - base_ehp, 2)
        results.append(
            CompareDomainAttribution(
                domain=domain_key,
                label=domain_label,
                changed=True,
                dps_before=round(base_dps, 2),
                dps_after=round(after_dps, 2),
                dps_delta=d_dps,
                dps_pct=_pct(base_dps, d_dps),
                ehp_before=round(base_ehp, 2),
                ehp_after=round(after_ehp, 2),
                ehp_delta=d_ehp,
                ehp_pct=_pct(base_ehp, d_ehp),
                summary=summary_txt,
            )
        )

    if batch_eval is not None or not changed_snapshots:
        for domain_key, domain_label, _swapped_xml, changed, summary_txt in prepared_domains:
            if not changed:
                _append_unchanged(domain_key, domain_label)
                continue
            assert batch_eval is not None
            after_st, err_msg = batch_eval.get(domain_key, (None, "missing batch result"))
            if after_st is None:
                _append_failed(domain_key, domain_label, err_msg or "snapshot eval failed")
            else:
                _append_changed(domain_key, domain_label, after_st, summary_txt)
    else:
        with service._scratch_slot(slot_a, prefix="cmp_attr", restore_slot=slot_a) as tmp:
            for domain_key, domain_label, swapped_xml, changed, summary_txt in prepared_domains:
                if not changed:
                    _append_unchanged(domain_key, domain_label)
                    continue
                try:
                    service.bridge.call(
                        "load_build_xml",
                        {"slot": tmp, "xml": swapped_xml, "name": tmp},
                    )
                    after_st = service.get_stats(slot=tmp)
                except Exception as exc:
                    _append_failed(domain_key, domain_label, str(exc))
                    continue
                _append_changed(domain_key, domain_label, after_st, summary_txt)

    results.sort(
        key=lambda r: (
            -abs(r.dps_pct),
            -abs(r.ehp_pct),
            -abs(r.dps_delta),
            r.domain,
        )
    )
    for idx, row in enumerate(results, start=1):
        row.rank = idx

    total_dps_delta = round(target_dps - base_dps, 2)
    total_ehp_delta = round(target_ehp - base_ehp, 2)

    top_dom: CompareDomainAttribution | None = None
    if total_dps_delta > 0:
        positives = [r for r in results if r.dps_delta > 0]
        if positives:
            top_dom = max(positives, key=lambda r: r.dps_delta)
        elif results:
            top_dom = results[0]
    elif results:
        top_dom = results[0]

    sum_dps = sum(r.dps_delta for r in results)
    sum_ehp = sum(r.ehp_delta for r in results)

    return CompareAttributionReport(
        slot_a=slot_a,
        slot_b=slot_b,
        dewatered=dewater,
        baseline_dps=round(base_dps, 2),
        baseline_ehp=round(base_ehp, 2),
        target_dps=round(target_dps, 2),
        target_ehp=round(target_ehp, 2),
        total_dps_delta=total_dps_delta,
        total_dps_pct=_pct(base_dps, total_dps_delta),
        total_ehp_delta=total_ehp_delta,
        total_ehp_pct=_pct(base_ehp, total_ehp_delta),
        domains=results,
        top_bottleneck=top_dom.domain if top_dom is not None else None,
        top_bottleneck_label=top_dom.label if top_dom is not None else None,
        interaction_dps_delta=round(total_dps_delta - sum_dps, 2),
        interaction_ehp_delta=round(total_ehp_delta - sum_ehp, 2),
        warnings=warnings,
    )
