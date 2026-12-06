# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Opt-in PoE2 Waystone hazard detection, archetype inference, and revive schedule."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import Field

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.regex.catalog import ModCatalog, get_mod_catalog
from poe2brain.knowledge.regex.presets import (
    ARCHETYPE_ALIASES,
    DEFAULT_MAPPER_HAZARDS,
    KNOWN_WAYSTONE_HAZARDS,
    WAYSTONE_REVIVE_LABELS,
    WAYSTONE_REVIVES_BY_MOD_COUNT,
    HazardDefinition,
    HazardSeverity,
    waystone_revives_for_mod_count,
)
from poe2brain.knowledge.regex.syntax import (
    _STANDARD_TOOLTIP_BOILERPLATE,
    POE2_STASH_REGEX_MAX_CHARS,
    CompiledStashRegex,
    compile_minimal_stash_regex,
)
from poe2brain.models.builds import BuildStats, DewateredAudit
from poe2brain.models.common import Poe2Model


class WaystoneReviveRule(Poe2Model):
    """Official PoE2 Waystone modifier-count -> revive-count schedule entry."""

    mod_count: int
    revives_available: int
    total_portals: int
    label: str


class DetectedWaystoneHazard(Poe2Model):
    """A single Waystone hazard family matched to build archetypes or explicit avoid rules."""

    hazard_id: str
    severity: HazardSeverity
    mod_types: list[str]
    stat_lines: list[str]
    matched_archetypes: list[str] = Field(default_factory=list)
    reason: str
    mitigation: str


def build_revive_schedule() -> list[WaystoneReviveRule]:
    """Return the official PoE2 0..6 mod Waystone revive schedule."""
    return [
        WaystoneReviveRule(
            mod_count=m,
            revives_available=WAYSTONE_REVIVES_BY_MOD_COUNT[m],
            total_portals=WAYSTONE_REVIVES_BY_MOD_COUNT[m] + 1,
            label=WAYSTONE_REVIVE_LABELS[m],
        )
        for m in range(7)
    ]


def normalize_archetypes(archetypes: Sequence[str] | None) -> list[str]:
    """Expand archetype aliases (e.g. ``es_ci``, ``mana_heavy``) into canonical tags."""
    out: list[str] = []
    for raw in archetypes or ():
        key = re.sub(r"[\s\-]+", "_", str(raw).strip().lower())
        if not key:
            continue
        expanded = ARCHETYPE_ALIASES.get(key, (key,))
        for tag in expanded:
            if tag not in out:
                out.append(tag)
    return out


def detect_archetypes_from_build(
    build: BuildStats | DewateredAudit | Mapping[str, Any] | None,
) -> list[str]:
    """Infer Waystone hazard archetypes from a PoB2 `BuildStats`, `DewateredAudit`, or dict."""
    if build is None:
        return []

    if isinstance(build, DewateredAudit):
        stats = build.sustainable_pinnacle_stats.model_dump()
    elif isinstance(build, BuildStats):
        stats = build.model_dump()
    elif isinstance(build, Mapping):
        if "sustainable_pinnacle_stats" in build and isinstance(
            build["sustainable_pinnacle_stats"], Mapping
        ):
            stats = dict(build["sustainable_pinnacle_stats"])
        elif "stats" in build and isinstance(build["stats"], Mapping):
            stats = {**dict(build), **dict(build["stats"])}
        else:
            stats = dict(build)
    else:
        return []

    tags: list[str] = []

    def _add(t: str) -> None:
        if t not in tags:
            tags.append(t)

    life = float(stats.get("life") or stats.get("Life") or 0.0)
    es = float(stats.get("energy_shield") or stats.get("ES") or 0.0)
    mana = float(stats.get("mana") or stats.get("Mana") or 0.0)
    evasion = float(stats.get("evasion") or stats.get("Evasion") or 0.0)
    armour = float(stats.get("armour") or stats.get("Armour") or 0.0)
    block = float(stats.get("block_chance") or stats.get("Block") or 0.0)
    crit = float(stats.get("crit_chance") or stats.get("CritChance") or 0.0)

    blob_parts: list[str] = []
    for key in (
        "class_name",
        "ascendancy_name",
        "main_skill",
        "active_skills",
        "skills",
        "keystones",
    ):
        v = stats.get(key)
        if isinstance(v, str):
            blob_parts.append(v.lower())
        elif isinstance(v, Sequence):
            blob_parts.extend(str(x).lower() for x in v)
    blob = " | ".join(blob_parts)
    is_leech = bool(stats.get("is_leech", False)) or any(k in blob for k in ("leech", "vaal pact"))

    if stats.get("is_ci") or (0 < life <= 10.0 and es >= 100.0) or "chaos inoculation" in blob:
        _add("ci")
        _add("es")
    elif es >= max(500.0, life * 0.6):
        _add("es")
    elif life >= 500.0:
        _add("life")

    if (
        stats.get("is_archmage")
        or stats.get("is_mom")
        or mana >= 2000.0
        or any(
            k in blob for k in ("mind over matter", "eldritch battery", "archmage", "stormweaver")
        )
    ):
        _add("archmage_mom")
        _add("mana_stacker")

    if "acrobatics" in blob:
        _add("acrobatics")
        _add("evasion")
    elif evasion >= 4000.0:
        _add("evasion")

    if armour >= 4000.0 or block >= 25.0:
        _add("armour_block")

    if crit >= 30.0 or "crit" in blob:
        _add("crit")

    if is_leech:
        _add("leech")

    if any(k in blob for k in ("cast on", "trigger", "blink")):
        _add("trigger")
        _add("cooldown")

    if any(k in blob for k in ("skeleton", "minion", "spectre", "zombie", "raging spirit")):
        _add("minion")

    return tags


def compile_waystone_hazards(
    *,
    archetypes: Sequence[str] | None = None,
    build: BuildStats | DewateredAudit | Mapping[str, Any] | None = None,
    include_dangerous: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    catalog: ModCatalog | None = None,
    db: GamedataDB | None = None,
) -> tuple[list[str], list[DetectedWaystoneHazard], CompiledStashRegex, CompiledStashRegex]:
    """Compile opt-in Waystone hazard list + brick/safe regexes against SQLite Waystone mods."""
    cat = catalog or get_mod_catalog(db)
    ws_slugs = cat.slugs_for_domain("waystone")
    ws_rows = cat.rows_for_slugs(ws_slugs, include_special_pools=True)

    # Index Waystone mod families -> rendered tooltip samples.
    samples_by_mtype: dict[str, list[str]] = {}
    for r in ws_rows:
        bucket = samples_by_mtype.setdefault(r.mod_type, [])
        for s in (r.rendered_lo, r.rendered_hi):
            if s and s not in bucket:
                bucket.append(s)

    detected = normalize_archetypes(archetypes)
    for tag in detect_archetypes_from_build(build):
        if tag not in detected:
            detected.append(tag)

    severity_rank = {"brick": 0, "dangerous": 1, "annoying": 2}
    allowed_sevs: set[HazardSeverity] = {"brick", "dangerous"} if include_dangerous else {"brick"}

    def _select_hazards(
        arch_tags: list[str],
    ) -> list[tuple[HazardDefinition, HazardSeverity, list[str]]]:
        picked: list[tuple[HazardDefinition, HazardSeverity, list[str]]] = []
        if not arch_tags:
            for hdef in KNOWN_WAYSTONE_HAZARDS:
                if hdef.hazard_id in DEFAULT_MAPPER_HAZARDS:
                    picked.append((hdef, "brick", ["default"]))
            return picked

        for hdef in KNOWN_WAYSTONE_HAZARDS:
            matched_archs = [a for a in arch_tags if a in hdef.severity_by_archetype]
            if not matched_archs:
                continue
            worst = min(
                (hdef.severity_by_archetype[a] for a in matched_archs),
                key=lambda sev: severity_rank[sev],
            )
            if worst in allowed_sevs:
                picked.append((hdef, worst, matched_archs))
        picked.sort(key=lambda item: (severity_rank[item[1]], item[0].hazard_id))
        return picked

    selected = _select_hazards(detected)

    hazards: list[DetectedWaystoneHazard] = []
    target_groups: list[tuple[str, list[str]]] = []
    target_mtypes: set[str] = set()

    for hdef, sev, matched_archs in selected:
        stat_lines: list[str] = []
        present_mtypes: list[str] = []
        for mt in hdef.mod_types:
            samps = samples_by_mtype.get(mt, [])
            if samps:
                present_mtypes.append(mt)
                target_mtypes.add(mt)
                for s in samps:
                    first = s.splitlines()[0].strip()
                    if first and first not in stat_lines:
                        stat_lines.append(first)
                target_groups.append((mt, samps))
        if not present_mtypes and hdef.synthetic_samples:
            syn_list = list(hdef.synthetic_samples)
            present_mtypes.append(hdef.hazard_id)
            stat_lines.extend(syn_list)
            target_groups.append((hdef.hazard_id, syn_list))
        if present_mtypes:
            hazards.append(
                DetectedWaystoneHazard(
                    hazard_id=hdef.hazard_id,
                    severity=sev,
                    mod_types=present_mtypes,
                    stat_lines=stat_lines,
                    matched_archetypes=matched_archs,
                    reason=hdef.reason,
                    mitigation=hdef.mitigation,
                )
            )

    negative_texts: list[str] = list(_STANDARD_TOOLTIP_BOILERPLATE)
    for mt, samps in samples_by_mtype.items():
        if mt not in target_mtypes:
            negative_texts.extend(samps)

    brick_rx = compile_minimal_stash_regex(
        "waystone_brick",
        target_groups,
        negative_texts,
        negate=False,
        max_chars=max_chars,
        prefer_readable=False,
        usage_note="Highlights Waystones containing selected hazard modifiers.",
    )
    safe_rx = compile_minimal_stash_regex(
        "waystone_safe",
        target_groups,
        negative_texts,
        negate=True,
        max_chars=max_chars,
        prefer_readable=False,
        usage_note=(
            'Negated PoE2 Stash Search (`!"..."`) hiding Waystones with selected hazards.'
        ),
    )

    return detected, hazards, brick_rx, safe_rx


__all__ = [
    "DetectedWaystoneHazard",
    "HazardSeverity",
    "WAYSTONE_REVIVES_BY_MOD_COUNT",
    "WaystoneReviveRule",
    "build_revive_schedule",
    "compile_waystone_hazards",
    "detect_archetypes_from_build",
    "normalize_archetypes",
    "waystone_revives_for_mod_count",
]
