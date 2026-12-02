# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from poe2brain.models.builds import (
    WhatIfPieceAttribution,
    WhatIfPieceKind,
    WhatIfReport,
    WhatIfScenarioPoint,
)
from poe2brain.pob.bridge import Pob2BridgeError

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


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
    borrow_from_slot: str | None = None,
    borrow_slots: Sequence[str] | None = None,
    borrow_main_skill: bool = False,
    include_scenario_matrix: bool = False,
    apply: bool = False,
) -> WhatIfReport:
    """Run an atomic, rollback-safe multi-mutation PoB2 sandbox on `slot`:
    - In-place item mod surgery (`edit_slot` + `add_mod_lines` / `remove_mod_substrings`)
    - Direct multi-slot item swaps (`equip_items`)
    - Isolated piece attribution and combined effects when borrowing from `borrow_from_slot`
    - Passive tree node swaps (`alloc_node_ids` / `dealloc_node_ids`) & `set_config`
    - Optional 3-preset scenario matrix (`as_configured`, `sustainable_pinnacle`, `mapping`)
    Never mutates `slot` unless `apply=True`.
    """
    with service._scratch_slot(slot, prefix="whatif", restore_slot=slot) as work_slot:
        baseline_stats = service.get_stats(slot=work_slot)
        base_dps = baseline_stats.effective_dps
        base_ehp = baseline_stats.total_ehp
        edited_item_text: str | None = None
        warnings: list[str] = []
        pieces: list[tuple[str, WhatIfPieceKind, Callable[[str], object]]] = []
        jewel_nodes: set[int] = set()

        def equip(equipment_slot: str, item_text: str) -> Callable[[str], object]:
            if match := re.fullmatch(r"Jewel (\d+)", equipment_slot):
                jewel_nodes.add(int(match[1]))
            return lambda target: service.bridge.call(
                "equip_item",
                {"slot": target, "targetSlot": equipment_slot, "itemText": item_text},
            )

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
            pieces.append((f"equip:{name}", "equipment_slot", equip(name, text)))

        if dealloc_node_ids or alloc_node_ids:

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

        if set_config:
            pieces.append(
                (
                    "Configuration",
                    "config",
                    lambda target: service.bridge.call(
                        "set_config", {"slot": target, "values": dict(set_config)}
                    ),
                )
            )

        for _, _, mutate in pieces:
            mutate(work_slot)
        after_build = service.inspect_build(work_slot)
        after_stats = after_build["stats"]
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
            # Preset 1: As Configured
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
            # Preset 2: Sustainable Pinnacle Boss (dewatered)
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
            # Preset 3: Mapping Clear (non-boss enemy + on-kill active)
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

        if apply:
            service.clone_slot(work_slot, slot, activate=True)

        dps_delta = after_stats.effective_dps - base_dps
        dps_pct = (dps_delta / base_dps * 100.0) if base_dps > 0 else 0.0
        ehp_delta = after_stats.total_ehp - base_ehp
        ehp_pct = (ehp_delta / base_ehp * 100.0) if base_ehp > 0 else 0.0

        return WhatIfReport(
            slot=slot,
            applied=apply,
            rolled_back=not apply,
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
