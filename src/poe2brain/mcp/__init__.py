# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any

# Register all 6 pillar modules in canonical order so _MCP_TOOL_REGISTRY stays deterministic.
from poe2brain.mcp import common  # isort: skip
from poe2brain.mcp import knowledge_tools  # isort: skip
from poe2brain.mcp import pob_tools  # isort: skip
from poe2brain.mcp import trade_tools  # isort: skip
from poe2brain.mcp import crafting_tools  # isort: skip
from poe2brain.mcp import ninja_tools  # isort: skip
from poe2brain.mcp import filter_tools  # isort: skip
from poe2brain.mcp.common import _MCP_TOOL_REGISTRY, get_mcp_server, main  # isort: skip

__all__ = [
    "_MCP_TOOL_REGISTRY",
    "common",
    "crafting_tools",
    "filter_tools",
    "get_mcp_server",
    "knowledge_tools",
    "main",
    "ninja_tools",
    "pob_tools",
    "trade_tools",
]


def __getattr__(name: str) -> Any:
    if name == "mcp":
        return get_mcp_server()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
