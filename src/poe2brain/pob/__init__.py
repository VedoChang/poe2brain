# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "BuildService": ("poe2brain.pob.service", "BuildService"),
    "GapFixReport": ("poe2brain.pob.fix_gaps", "GapFixReport"),
    "LiveSlotUpgradeReport": ("poe2brain.pob.service", "LiveSlotUpgradeReport"),
    "LiveUpgradeCandidate": ("poe2brain.pob.service", "LiveUpgradeCandidate"),
    "PassiveNodeUpgrade": ("poe2brain.pob.service", "PassiveNodeUpgrade"),
    "PassivePruneReport": ("poe2brain.pob.tree_ops", "PassivePruneReport"),
    "PassiveWheelReport": ("poe2brain.pob.tree_ops", "PassiveWheelReport"),
    "Pob2Bridge": ("poe2brain.pob.bridge", "Pob2Bridge"),
    "Pob2BridgeError": ("poe2brain.pob.bridge", "Pob2BridgeError"),
    "Pob2SocketDaemon": ("poe2brain.pob.daemon", "Pob2SocketDaemon"),
    "SpiritOptimizationReport": ("poe2brain.pob.spirit", "SpiritOptimizationReport"),
    "TreeToolMode": ("poe2brain.pob.tree_ops", "TreeToolMode"),
    "WeaponSetTreeReport": ("poe2brain.pob.tree_ops", "WeaponSetTreeReport"),
    "analyze_weapon_set_tree": ("poe2brain.pob.tree_ops", "analyze_weapon_set_tree"),
    "close_default_pob2_bridge": ("poe2brain.pob.bridge", "close_default_pob2_bridge"),
    "fix_build_gaps": ("poe2brain.pob.fix_gaps", "fix_build_gaps"),
    "get_default_build_service": ("poe2brain.pob.service", "get_default_build_service"),
    "get_default_pob2_bridge": ("poe2brain.pob.bridge", "get_default_pob2_bridge"),
    "optimize_spirit_reservations": (
        "poe2brain.pob.spirit",
        "optimize_spirit_reservations",
    ),
    "prune_passive_nodes": ("poe2brain.pob.tree_ops", "prune_passive_nodes"),
    "rank_passive_wheels": ("poe2brain.pob.tree_ops", "rank_passive_wheels"),
    "run_tree_tool": ("poe2brain.pob.tree_ops", "run_tree_tool"),
}

__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
