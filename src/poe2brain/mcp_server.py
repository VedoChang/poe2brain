# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Backward-compatible facade over the modular ``poe2brain.mcp`` package."""
from __future__ import annotations

import sys
import types
from typing import Any

from poe2brain.mcp import (
    common,
    crafting_tools,
    filter_tools,
    knowledge_tools,
    main,
    ninja_tools,
    pob_tools,
    trade_tools,
)

_SUBMODULES: tuple[types.ModuleType, ...] = (
    common,
    knowledge_tools,
    pob_tools,
    trade_tools,
    crafting_tools,
    ninja_tools,
    filter_tools,
)
_EXPLICIT_EXPORTS: dict[str, types.ModuleType] = {
    "_MCP_TOOL_REGISTRY": common,
    "_MCP_SERVERS": common,
    "_KNOWLEDGE_SVC": common,
    "_META_SVC": common,
    "_ECONOMY_SVC": common,
    "_TRADE2_CLIENT": common,
    "_TRADE_ADVISOR": common,
    "_CRAFTING_PLANNER": common,
    "_CRAFT_PROFIT_SCANNER": common,
    "_ARBITRAGE_SCANNER": common,
    "_BUILD_SVC": common,
    "_NINJA_SVC": common,
    "_FILTER_GEN": common,
    "_NEVERSINK_ADAPTER": common,
    "_HYDRATED_SLOTS": common,
    "get_pob_slot_snapshot_path": common,
    "parse_unified_budget": common,
    "split_multi_item_clipboard_dump": trade_tools,
}


class _AttrProxy:
    """Data descriptor forwarding reads/writes (and pytest monkeypatches) to the owning module."""

    __slots__ = ("_mod", "_name")

    def __init__(self, mod: types.ModuleType, name: str) -> None:
        self._mod = mod
        self._name = name

    def __get__(self, obj: object, objtype: object = None) -> Any:
        return getattr(self._mod, self._name)

    def __set__(self, obj: object, value: Any) -> None:
        setattr(self._mod, self._name, value)

    def __delete__(self, obj: object) -> None:
        delattr(self._mod, self._name)


def _build_facade() -> types.ModuleType:
    namespace: dict[str, Any] = {"mcp": property(lambda self: common.get_mcp_server())}
    exported: set[str] = {"mcp"}
    for name, owner in _EXPLICIT_EXPORTS.items():
        namespace[name] = _AttrProxy(owner, name)
        exported.add(name)
    for mod in _SUBMODULES:
        for name, val in vars(mod).items():
            if name.startswith("__") or name in namespace:
                continue
            if getattr(val, "__module__", None) == mod.__name__:
                namespace[name] = _AttrProxy(mod, name)
                exported.add(name)
    namespace["__dir__"] = lambda self: sorted(set(object.__dir__(self)) | exported)
    facade_cls = type("_McpServerFacade", (types.ModuleType,), namespace)
    facade = facade_cls(__name__, __doc__)
    for meta in ("__file__", "__package__", "__spec__", "__loader__"):
        setattr(facade, meta, globals().get(meta))
    facade.__all__ = sorted(exported)
    return facade


if __name__ != "__main__":
    sys.modules[__name__] = _build_facade()
else:
    main()
