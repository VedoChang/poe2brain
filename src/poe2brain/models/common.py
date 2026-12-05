# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict

from poe2brain.config import GameRealm

_DELIMITER_SPLIT_RE = re.compile(r"[,;\n]+")
_BUDGET_AMOUNT_RE = re.compile(
    r"^\s*([+-]?[0-9]+(?:\.[0-9]+)?)\s*(d|div|divine|divines|ex|exalt|exalted|exalteds)?\s*$",
    re.IGNORECASE,
)


def coerce_str_list(
    val: Sequence[str] | str | None,
    *,
    split_delimiters: bool = False,
    dedupe: bool = False,
) -> list[str]:
    """Coerce an optional string or sequence into stripped non-empty strings."""
    if val is None:
        return []
    raw_items = [val] if isinstance(val, str) else [str(x) for x in val]
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        parts = _DELIMITER_SPLIT_RE.split(item) if split_delimiters else [item]
        for part in parts:
            cleaned = part.strip()
            if not cleaned:
                continue
            if dedupe:
                if cleaned in seen:
                    continue
                seen.add(cleaned)
            out.append(cleaned)
    return out


def parse_unified_budget(
    raw: str | float | int | None,
    *,
    default_unit: Literal["ex", "div"] = "ex",
) -> tuple[float, Literal["ex", "div"]] | None:
    """Parse a currency budget (`'500'`, `'500ex'`, `'5d'`, `'5div'`) into `(amount, unit)`."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("Budget must be a finite positive number, not a boolean.")
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val) or val <= 0:
            raise ValueError(f"Budget must be a finite positive number, got {raw!r}.")
        return val, default_unit
    if not isinstance(raw, str):
        raise ValueError(f"Unsupported budget value {raw!r}.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    m = _BUDGET_AMOUNT_RE.match(cleaned)
    if not m:
        raise ValueError(
            f"Unsupported budget format {raw!r} (expected e.g. '500', '500ex', '5d', or '5div')."
        )
    val = float(m.group(1))
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"Budget must be positive, got {raw!r}.")
    unit_raw = m.group(2)
    if not unit_raw:
        return val, default_unit
    unit: Literal["ex", "div"] = "div" if unit_raw.lower().startswith("d") else "ex"
    return val, unit


class Poe2Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class AffixSide(StrEnum):
    PREFIX = "prefix"
    SUFFIX = "suffix"
    IMPLICIT = "implicit"
    ENCHANT = "enchant"
    SOCKETABLE = "socketable"
    CORRUPTED = "corrupted"
    SKILL = "skill"
    NONE = "none"


class SaleType(StrEnum):
    SECURABLE = "securable"
    WHISPER = "whisper"
    UNKNOWN = "unknown"


class StatRollRange(Poe2Model):
    min: float
    max: float


class PriceAmount(Poe2Model):
    amount: float
    currency: str
    exalted_equiv: float | None = None
    divine_equiv: float | None = None


class UpdateStatus(Poe2Model):
    checked_at: str | None = None
    latest_version: str | None = None
    latest_poe2_patch: str | None = None
    live_poe2_patch: str | None = None
    update_available: bool = False
    patch_outdated: bool = False
    should_notify: bool = False
    install_kind: str = "git"
    upgrade_command: str
    mcp_reload_hint: str
    auto_update_enabled: bool = True
    auto_updated_to: str | None = None
    synced_setup_version: str | None = None


class EngineStatus(Poe2Model):
    version: str
    attribution: str = "Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)"
    license: str = "GPL-3.0-only"
    patch: str
    default_league: str | None
    game_realm: GameRealm | None = None
    cache_dir: str
    bundled_data_dir: str
    gamedata_db_ready: bool
    pob2_runtime_ready: bool
    pob2_luajit_path: str | None = None
    pob2_src_dir: str | None = None
    pob2_commit: str | None = None
    pob2_commit_matches_pinned: bool | None = None
    browser_impersonation: bool = False
    update: UpdateStatus | None = None
