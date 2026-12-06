# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unified general-purpose PoE2 stash/vendor/map/tablet/relic/gear/jewel regex builder."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.regex.catalog import (
    ModCatalog,
    ModTierRow,
    ParsedClauseSpec,
    compile_header_regex,
    compile_tier_or_value_mod,
    get_mod_catalog,
    match_catalog_rows,
    parse_clause_spec,
    resolve_item_classes,
)
from poe2brain.knowledge.regex.presets import (
    PRESET_ALIASES,
    REGEX_PRESETS,
    RegexDomain,
    RegexPresetSpec,
)
from poe2brain.knowledge.regex.syntax import (
    _STANDARD_TOOLTIP_BOILERPLATE,
    POE2_STASH_REGEX_MAX_CHARS,
    CompiledStashRegex,
    compile_minimal_stash_regex,
    evaluate_poe2_search_regex,
    format_poe2_clause,
    validate_poe2_regex_syntax,
    wrap_regex_group,
)
from poe2brain.knowledge.regex.waystone_hazards import (
    DetectedWaystoneHazard,
    WaystoneReviveRule,
    build_revive_schedule,
    compile_waystone_hazards,
)
from poe2brain.models.builds import BuildStats, DewateredAudit
from poe2brain.models.common import Poe2Model

ClauseKind = Literal["meta", "threshold", "must", "any", "exclude", "hazard"]

_RARITY_CANONICAL: dict[str, tuple[str, str]] = {
    "normal": ("normal", "n"),
    "white": ("normal", "n"),
    "普通": ("normal", "n"),
    "白装": ("normal", "n"),
    "magic": ("magic", "m"),
    "blue": ("magic", "m"),
    "魔法": ("magic", "m"),
    "蓝装": ("magic", "m"),
    "rare": ("rare", "r"),
    "yellow": ("rare", "r"),
    "稀有": ("rare", "r"),
    "黄装": ("rare", "r"),
    "unique": ("unique", "u"),
    "传奇": ("unique", "u"),
    "暗金": ("unique", "u"),
    "gem": ("gem", "g"),
    "currency": ("currency", "c"),
}


class RegexClause(Poe2Model):
    """Structured explanation of one clause inside the compiled PoE2 search regex."""

    kind: ClauseKind
    label: str
    pattern: str
    formatted: str
    negated: bool = False
    matched_mods: list[str] = Field(default_factory=list)
    resolved_range: str | None = None


class RegexTestItemResult(Poe2Model):
    """Exact PoE2 search-bar match simulation result for a single pasted item tooltip."""

    index: int
    label: str
    matched: bool
    clauses_passed: list[str] = Field(default_factory=list)
    clauses_failed: list[str] = Field(default_factory=list)
    error: str | None = None


class PresetSummary(Poe2Model):
    """Compact summary entry for preset discovery (`list_presets=True`)."""

    name: str
    domain: str
    description: str


class PoE2RegexResult(Poe2Model):
    """Unified output of `build_poe2_regex` across all PoE2 stash/vendor/map/item domains."""

    patch: str = POE2_PATCH
    domain: str
    preset: str | None = None
    regex: str
    char_length: int
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS
    within_client_limit: bool
    clauses: list[RegexClause] = Field(default_factory=list)
    false_negatives: int = 0
    false_positives: int = 0
    omitted_clauses: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    resolved_base_groups: list[str] = Field(default_factory=list)
    test_results: list[RegexTestItemResult] = Field(default_factory=list)
    available_presets: list[PresetSummary] | None = None
    # Optional waystone-hazard / revive extras (ONLY populated when explicitly relevant).
    detected_archetypes: list[str] | None = None
    hazards: list[DetectedWaystoneHazard] | None = None
    brick_regex: CompiledStashRegex | None = None
    revive_schedule: list[WaystoneReviveRule] | None = None


def resolve_preset(preset: str) -> RegexPresetSpec:
    """Resolve a preset name or bilingual alias into its `RegexPresetSpec`."""
    raw = preset.strip()
    if raw in REGEX_PRESETS:
        return REGEX_PRESETS[raw]
    norm = re.sub(r"[\s\-]+", "_", raw.lower())
    if norm in REGEX_PRESETS:
        return REGEX_PRESETS[norm]
    alias_target = PRESET_ALIASES.get(raw) or PRESET_ALIASES.get(norm)
    if alias_target and alias_target in REGEX_PRESETS:
        return REGEX_PRESETS[alias_target]
    valid = ", ".join(sorted(REGEX_PRESETS))
    raise ValueError(f"Unknown regex preset {preset!r}. Valid presets: {valid}.")


def list_all_presets(domain: str | None = None) -> list[PresetSummary]:
    """List curated PoE2 regex presets, optionally filtered by domain."""
    dom = (domain or "").strip().lower()
    if dom == "equipment":
        dom = "item"
    out: list[PresetSummary] = []
    for spec in REGEX_PRESETS.values():
        if dom and dom != "auto" and spec.domain != dom:
            continue
        out.append(PresetSummary(name=spec.name, domain=spec.domain, description=spec.description))
    return out


def _infer_domain(
    explicit_domain: RegexDomain,
    preset_spec: RegexPresetSpec | None,
    resolved_slugs: Sequence[str],
    *,
    has_waystone_args: bool,
    has_tablet_args: bool,
    has_gem_args: bool,
) -> RegexDomain:
    if explicit_domain == "equipment":
        return "item"
    if explicit_domain != "auto":
        return explicit_domain
    if preset_spec is not None:
        return preset_spec.domain
    if has_waystone_args:
        return "waystone"
    if has_tablet_args:
        return "tablet"
    if has_gem_args:
        return "gem"
    if resolved_slugs:
        if all(s.startswith("Waystones_") for s in resolved_slugs):
            return "waystone"
        if all(s.endswith("_Tablet") for s in resolved_slugs):
            return "tablet"
        if all(s.endswith("_Relic") for s in resolved_slugs):
            return "relic"
        if all(
            s in ("Ruby", "Emerald", "Sapphire", "Diamond") or s.startswith("Time-Lost_")
            for s in resolved_slugs
        ):
            return "jewel"
        if all(s in ("Life_Flasks", "Mana_Flasks") for s in resolved_slugs):
            return "flask"
        if all(s == "Charms" for s in resolved_slugs):
            return "charm"
        return "item"
    return "stash"


def _compile_rarity_pattern(rarities: Sequence[str], *, compact: bool) -> str:
    canon_full: list[str] = []
    canon_short: list[str] = []
    for raw in rarities:
        key = raw.strip().lower()
        pair = _RARITY_CANONICAL.get(key) or _RARITY_CANONICAL.get(raw.strip())
        if pair is None:
            valid = "normal, magic, rare, unique, gem, currency"
            raise ValueError(f"Unknown item rarity {raw!r}. Valid values: {valid}.")
        full_n, short_n = pair
        if full_n not in canon_full:
            canon_full.append(full_n)
            canon_short.append(short_n)
    if not canon_full:
        return ""
    if compact:
        body = canon_short[0] if len(canon_short) == 1 else f"({'|'.join(canon_short)})"
        return f"y: {body}"
    body = canon_full[0] if len(canon_full) == 1 else f"({'|'.join(canon_full)})"
    return f"rarity: {body}"


def _compile_item_class_pattern(classes: Sequence[str], *, compact: bool) -> str:
    clean = [re.escape(c.strip().lower()).replace(r"\ ", " ") for c in classes if c.strip()]
    if not clean:
        return ""
    anchor = "class: " if compact else "item class: "
    if len(clean) == 1:
        return f"{anchor}{clean[0]}"
    return f"{anchor}({'|'.join(clean)})"


def _compile_base_name_pattern(base_names: Sequence[str]) -> str:
    clean = [re.escape(b.strip().lower()).replace(r"\ ", " ") for b in base_names if b.strip()]
    if not clean:
        return ""
    if len(clean) == 1:
        return clean[0]
    return f"({'|'.join(clean)})"


def _build_keyword_group_inputs(
    specs: Sequence[ParsedClauseSpec],
    scope_rows: Sequence[ModTierRow],
) -> tuple[
    list[tuple[str, list[str]]],
    list[tuple[str, str]],
    list[str],
    list[str],
]:
    """Resolve plain `mod_keyword` specs into SQLite target groups + literal fallback patterns."""
    matched_mtypes: set[str] = set()
    target_groups: list[tuple[str, list[str]]] = []
    literal_fallbacks: list[tuple[str, str]] = []
    matched_samples_summary: list[str] = []

    for spec in specs:
        hits = match_catalog_rows(spec.query, scope_rows)
        if not hits:
            lit = re.escape(spec.query).replace(r"\ ", " ")
            if lit:
                literal_fallbacks.append((spec.raw, lit))
            continue

        # Group matched rows by mod_type so set-cover naturally picks 1 shared token when
        # all families share a clean phrase, or multiple tokens when families differ.
        by_mtype: dict[str, list[str]] = {}
        for r in hits:
            matched_mtypes.add(r.mod_type)
            bucket = by_mtype.setdefault(r.mod_type, [])
            for s in (r.rendered_lo, r.rendered_hi):
                if s and s not in bucket:
                    bucket.append(s)
        for mt, samps in by_mtype.items():
            target_groups.append((mt, samps))
            first_line = samps[0].splitlines()[0].strip()
            if first_line and first_line not in matched_samples_summary:
                matched_samples_summary.append(first_line)

    neg_seen: set[str] = set()
    negative_texts: list[str] = list(_STANDARD_TOOLTIP_BOILERPLATE)
    for r in scope_rows:
        if r.mod_type in matched_mtypes:
            continue
        for s in (r.rendered_lo, r.rendered_hi):
            if s and s not in neg_seen:
                neg_seen.add(s)
                negative_texts.append(s)

    return target_groups, literal_fallbacks, negative_texts, matched_samples_summary


def _compile_spec_group(
    specs: Sequence[ParsedClauseSpec],
    scope_rows: Sequence[ModTierRow],
    *,
    purpose: str,
    negate: bool,
    budget: int,
    compact: bool,
    round_down_10: bool,
    extra_raw_tokens: Sequence[tuple[str, str]] = (),
) -> tuple[str, list[str], int, int, list[str], str | None]:
    """Compile a homogeneous group of specs into ONE OR-joined (or negated OR) regex string."""
    warnings: list[str] = []
    matched_mods: list[str] = []
    resolved_ranges: list[str] = []

    kw_specs: list[ParsedClauseSpec] = []
    raw_groups: list[tuple[str, str]] = list(extra_raw_tokens)

    for spec in specs:
        if spec.kind == "raw_regex":
            raw_groups.append((spec.raw, spec.query))
        elif spec.kind == "state":
            raw_groups.append((spec.raw, spec.query))
        elif spec.kind == "header":
            assert spec.header_key is not None
            pat = compile_header_regex(
                spec.header_key,
                spec.min_val,
                spec.max_val,
                compact=compact,
                round_down_10=round_down_10,
            )
            raw_groups.append((spec.raw, pat))
        elif spec.kind in ("mod_tier", "mod_value"):
            pat, samples, rlbl, warns = compile_tier_or_value_mod(
                spec, scope_rows, compact=compact, round_down_10=round_down_10
            )
            raw_groups.append((spec.raw, pat))
            warnings.extend(warns)
            for s in samples:
                if s not in matched_mods:
                    matched_mods.append(s)
            if rlbl:
                resolved_ranges.append(rlbl)
        else:
            if spec.query:
                kw_specs.append(spec)

    target_groups, lit_fallbacks, negative_texts, kw_samples = _build_keyword_group_inputs(
        kw_specs, scope_rows
    )
    raw_groups.extend(lit_fallbacks)
    for s in kw_samples[:8]:
        if s not in matched_mods:
            matched_mods.append(s)

    pref_phrases = [s.query for s in kw_specs if s.query]
    compiled = compile_minimal_stash_regex(
        purpose,
        target_groups,
        negative_texts,
        negate=negate,
        max_chars=budget,
        raw_regex_groups=raw_groups,
        prefer_readable=not compact,
        preferred_phrases=pref_phrases,
    )
    # Extract inner pattern (without surrounding quotes / `!`) for clause reporting.
    inner = "|".join(compiled.tokens)
    range_summary = ", ".join(resolved_ranges) if resolved_ranges else None
    return (
        inner,
        matched_mods[:10],
        compiled.false_negatives,
        compiled.false_positives,
        warnings,
        range_summary,
    )


def _extract_item_label(item_text: str, idx: int) -> str:
    """Derive a clean human label for a pasted item tooltip in `test_results`."""
    lines = [ln.strip() for ln in item_text.splitlines() if ln.strip()]
    filtered = [ln for ln in lines if not ln.startswith(("Item Class:", "Rarity:", "--------"))]
    if not filtered:
        return f"item_{idx + 1}"
    return filtered[0][:60]


def build_poe2_regex(
    *,
    # 1. Domain & Preset
    domain: RegexDomain = "auto",
    preset: str | None = None,
    # 2. Universal Boolean Mod/Text Logic
    must_match: Sequence[str] | None = None,
    any_match: Sequence[str] | None = None,
    exclude: Sequence[str] | None = None,
    # 3. Universal Item / Base / Metadata Filters
    item_class: Sequence[str] | None = None,
    base_name: Sequence[str] | None = None,
    rarity: Sequence[str] | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_req_level: int | None = None,
    max_req_level: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    min_sockets: int | None = None,
    corrupted: bool | None = None,
    unidentified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    mirrored: bool | None = None,
    sanctified: bool | None = None,
    exceptional: bool | None = None,
    # 4. Domain-Specific Numeric / Property Filters
    min_tier: int | None = None,
    max_tier: int | None = None,
    min_revives: int | None = None,
    max_revives: int | None = None,
    min_waystone_drop: int | None = None,
    min_pack_size: int | None = None,
    min_item_rarity: int | None = None,
    min_monster_rarity: int | None = None,
    min_monster_effectiveness: int | None = None,
    delirious: bool | None = None,
    min_delirious: int | None = None,
    min_uses: int | None = None,
    max_uses: int | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    # 5. Strictly Opt-In Waystone Hazard Avoidance
    avoid_hazards: bool = False,
    archetypes: Sequence[str] | None = None,
    build: BuildStats | DewateredAudit | Mapping[str, Any] | None = None,
    include_dangerous: bool = False,
    # 6. Budget, Formatting & Verification
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    round_down_10: bool = False,
    test_items: Sequence[str] | None = None,
    list_presets: bool = False,
    db: GamedataDB | None = None,
) -> PoE2RegexResult:
    """Compile a verified PoE2 stash/vendor/map/tablet/relic/gear/jewel search regex.

    General-purpose across ALL PoE2 use cases:
    - Equipment & Crafting Bases (AND/OR/NOT, T1-T2 tier bounds, roll ranges, ilvl/quality/sockets)
    - NPC Vendor shopping (campaign & endgame presets or custom filters)
    - Waystones / Maps (juicing, tier, revives, rarity, delirious — hazard avoidance opt-in)
    - Precursor Tablets (tablet types, `min_uses`, mod value thresholds, farming presets)
    - Trial of the Sekhemas Relics (relic shapes, mod value thresholds, presets)
    - Jewels & Time-Lost Jewels, Flasks & Charms, Gems, and arbitrary dump-tab/stash/tree searches
    """
    if list_presets and not any(
        [
            preset,
            must_match,
            any_match,
            exclude,
            item_class,
            base_name,
            rarity,
            archetypes,
            avoid_hazards,
            min_ilvl,
            min_quality,
            min_sockets,
            min_tier,
            min_uses,
            min_gem_level,
        ]
    ):
        return PoE2RegexResult(
            domain=domain,
            regex="",
            char_length=0,
            max_chars=max_chars,
            within_client_limit=True,
            available_presets=list_all_presets(domain),
        )

    preset_spec = resolve_preset(preset) if (preset and preset.strip()) else None

    # Merge preset defaults with explicit caller overrides/additions.
    eff_classes = list(item_class or ()) or list(preset_spec.item_classes if preset_spec else ())
    eff_bases = list(base_name or ()) or list(preset_spec.base_names if preset_spec else ())
    eff_rarity = list(rarity or ()) or list(preset_spec.rarity if preset_spec else ())
    eff_must = [*(preset_spec.must_match if preset_spec else ()), *(must_match or ())]
    eff_any = [*(preset_spec.any_match if preset_spec else ()), *(any_match or ())]
    eff_exclude = [*(preset_spec.exclude if preset_spec else ()), *(exclude or ())]

    def _pick(explicit: Any, fallback: Any) -> Any:
        return explicit if explicit is not None else fallback

    eff_min_ilvl = _pick(min_ilvl, preset_spec.min_ilvl if preset_spec else None)
    eff_max_ilvl = _pick(max_ilvl, preset_spec.max_ilvl if preset_spec else None)
    eff_min_quality = _pick(min_quality, preset_spec.min_quality if preset_spec else None)
    eff_min_sockets = _pick(min_sockets, preset_spec.min_sockets if preset_spec else None)
    eff_min_tier = _pick(min_tier, preset_spec.min_tier if preset_spec else None)
    eff_max_tier = _pick(max_tier, preset_spec.max_tier if preset_spec else None)
    eff_min_revives = _pick(min_revives, preset_spec.min_revives if preset_spec else None)
    eff_max_revives = _pick(max_revives, preset_spec.max_revives if preset_spec else None)
    eff_min_drop = _pick(min_waystone_drop, preset_spec.min_waystone_drop if preset_spec else None)
    eff_min_pack = _pick(min_pack_size, preset_spec.min_pack_size if preset_spec else None)
    eff_min_iir = _pick(min_item_rarity, preset_spec.min_item_rarity if preset_spec else None)
    eff_min_uses = _pick(min_uses, preset_spec.min_uses if preset_spec else None)
    eff_min_gem_level = _pick(min_gem_level, preset_spec.min_gem_level if preset_spec else None)
    eff_delirious = _pick(delirious, preset_spec.delirious if preset_spec else None)
    eff_corrupted = _pick(corrupted, preset_spec.corrupted if preset_spec else None)
    eff_unidentified = _pick(unidentified, preset_spec.unidentified if preset_spec else None)
    eff_exceptional = _pick(exceptional, preset_spec.exceptional if preset_spec else None)

    tooltip_classes, explicit_slugs = resolve_item_classes(eff_classes, eff_bases)

    wants_hazards = bool(
        avoid_hazards
        or (archetypes and any(str(a).strip() for a in archetypes))
        or include_dangerous
    )
    only_build_provided = (
        build is not None
        and domain in ("auto", "waystone")
        and preset_spec is None
        and not any(
            [
                eff_classes,
                eff_bases,
                eff_rarity,
                eff_must,
                eff_any,
                eff_exclude,
                eff_min_ilvl,
                eff_max_ilvl,
                eff_min_quality,
                max_quality,
                eff_min_sockets,
                eff_min_uses,
                max_uses,
                eff_min_gem_level,
                max_gem_level,
            ]
        )
    )
    if only_build_provided:
        wants_hazards = True
    has_waystone_args = (
        any(
            v is not None
            for v in (
                eff_min_tier,
                eff_max_tier,
                eff_min_revives,
                eff_max_revives,
                eff_min_drop,
                eff_min_pack,
                eff_min_iir,
                min_monster_rarity,
                min_monster_effectiveness,
                eff_delirious,
                min_delirious,
            )
        )
        or wants_hazards
    )
    has_tablet_args = eff_min_uses is not None or max_uses is not None
    has_gem_args = eff_min_gem_level is not None or max_gem_level is not None

    resolved_domain = _infer_domain(
        domain,
        preset_spec,
        explicit_slugs,
        has_waystone_args=has_waystone_args,
        has_tablet_args=has_tablet_args,
        has_gem_args=has_gem_args,
    )

    # Load full SQLite mod catalog (cached in memory, all 82 base groups, zero LIMIT truncation).
    catalog: ModCatalog = get_mod_catalog(db)
    scope_slugs = catalog.slugs_for_domain(resolved_domain, explicit_slugs)
    scope_rows = catalog.rows_for_slugs(scope_slugs, include_special_pools=False)

    # Opt-in Waystone hazards ONLY when explicitly requested (or waystone + build).
    if (
        build is not None
        and resolved_domain == "waystone"
        and not wants_hazards
        and not any(
            [
                eff_must,
                eff_any,
                eff_exclude,
                eff_min_tier,
                eff_min_drop,
                eff_min_pack,
                eff_min_iir,
                eff_delirious,
            ]
        )
    ):
        wants_hazards = True

    detected_archetypes: list[str] | None = None
    hazards_list: list[DetectedWaystoneHazard] | None = None
    brick_rx: CompiledStashRegex | None = None
    hazard_tokens: list[tuple[str, str]] = []
    if wants_hazards:
        det_archs, hz, b_rx, _ = compile_waystone_hazards(
            archetypes=archetypes,
            build=build,
            include_dangerous=include_dangerous,
            max_chars=max_chars,
            catalog=catalog,
            db=db,
        )
        detected_archetypes = det_archs
        hazards_list = hz
        brick_rx = b_rx
        hazard_tokens = [(f"hazard:{i}", tok) for i, tok in enumerate(b_rx.tokens)]

    # Helper that compiles all clauses for a given (compact, round_down_10) configuration.
    def _assemble(
        *,
        compact: bool,
        rd10: bool,
    ) -> tuple[list[RegexClause], int, int, list[str]]:
        clauses: list[RegexClause] = []
        total_fn = 0
        total_fp = 0
        warns: list[str] = []

        def _add(
            kind: ClauseKind,
            label: str,
            pat: str,
            *,
            negated: bool = False,
            matched_mods: list[str] | None = None,
            resolved_range: str | None = None,
        ) -> None:
            if not pat:
                return
            fmt = format_poe2_clause(pat, negated=negated)
            clauses.append(
                RegexClause(
                    kind=kind,
                    label=label,
                    pattern=pat,
                    formatted=fmt,
                    negated=negated,
                    matched_mods=matched_mods or [],
                    resolved_range=resolved_range,
                )
            )

        # 1. Item class / Base name / Rarity metadata
        if tooltip_classes:
            _add(
                "meta",
                f"item_class={','.join(tooltip_classes)}",
                _compile_item_class_pattern(tooltip_classes, compact=compact),
            )
        if eff_bases:
            _add("meta", f"base={','.join(eff_bases)}", _compile_base_name_pattern(eff_bases))
        if eff_rarity:
            _add(
                "meta",
                f"rarity={','.join(eff_rarity)}",
                _compile_rarity_pattern(eff_rarity, compact=compact),
            )

        # 2. Numeric header filters (ANDed)
        header_specs: list[tuple[str, str, int | None, int | None]] = [
            ("ilvl", "ilvl", eff_min_ilvl, eff_max_ilvl),
            ("req_level", "req_level", min_req_level, max_req_level),
            ("quality", "quality", eff_min_quality, max_quality),
            ("sockets", "sockets", eff_min_sockets, None),
            ("tier", "waystone_tier", eff_min_tier, eff_max_tier),
            ("revives", "revives", eff_min_revives, eff_max_revives),
            ("uses", "uses_remaining", eff_min_uses, max_uses),
            ("waystone_drop", "waystone_drop", eff_min_drop, None),
            ("pack_size", "pack_size", eff_min_pack, None),
            ("item_rarity", "item_rarity", eff_min_iir, None),
            ("monster_rarity", "monster_rarity", min_monster_rarity, None),
            ("monster_effectiveness", "monster_effectiveness", min_monster_effectiveness, None),
            ("delirious", "delirious_pct", min_delirious, None),
            ("gem_level", "gem_level", eff_min_gem_level, max_gem_level),
        ]
        for hkey, lbl, lo_v, hi_v in header_specs:
            if lo_v is None and hi_v is None:
                continue
            pat = compile_header_regex(hkey, lo_v, hi_v, compact=compact, round_down_10=rd10)
            rng_lbl = (
                f"{lo_v}-{hi_v}"
                if lo_v is not None and hi_v is not None
                else (f">={lo_v}" if lo_v is not None else f"<={hi_v}")
            )
            _add("threshold", f"{lbl} {rng_lbl}", pat, resolved_range=rng_lbl)

        # 3. Boolean item-state flags
        state_flags: list[tuple[str, bool | None]] = [
            ("corrupted", eff_corrupted),
            ("unidentified", eff_unidentified),
            ("fractured", fractured),
            ("desecrated", desecrated),
            ("mirrored", mirrored),
            ("sanctified", sanctified),
            ("exceptional", eff_exceptional),
            ("delirious", eff_delirious if min_delirious is None else None),
        ]
        for st_name, flag in state_flags:
            if flag is True:
                _add("meta", st_name, st_name, negated=False)
            elif flag is False:
                _add("meta", f"not {st_name}", st_name, negated=True)

        # 4. Universal AND (`must_match`) clauses (budget enforced after passes)
        unbounded_budget = max(max_chars, 4096)
        for raw_m in eff_must:
            text = str(raw_m).strip()
            if not text:
                continue
            spec = parse_clause_spec(text, domain=resolved_domain)
            inner, mmods, fn, fp, w, rlbl = _compile_spec_group(
                [spec],
                scope_rows,
                purpose=f"must:{text}",
                negate=False,
                budget=unbounded_budget,
                compact=compact,
                round_down_10=rd10,
            )
            total_fn += fn
            total_fp += fp
            warns.extend(w)
            _add("must", text, inner, negated=False, matched_mods=mmods, resolved_range=rlbl)

        # 5. Universal OR (`any_match`) clause
        any_specs = [
            parse_clause_spec(str(x).strip(), domain=resolved_domain)
            for x in eff_any
            if str(x).strip()
        ]
        if any_specs:
            inner, mmods, fn, fp, w, rlbl = _compile_spec_group(
                any_specs,
                scope_rows,
                purpose="any_match",
                negate=False,
                budget=unbounded_budget,
                compact=compact,
                round_down_10=rd10,
            )
            total_fn += fn
            total_fp += fp
            warns.extend(w)
            _add(
                "any",
                " OR ".join(s.raw for s in any_specs),
                inner,
                negated=False,
                matched_mods=mmods,
                resolved_range=rlbl,
            )

        # 6. Universal NOT (`exclude` + opt-in Waystone hazards) combined into one clean `!"..."`
        excl_specs = [
            parse_clause_spec(str(x).strip(), domain=resolved_domain)
            for x in eff_exclude
            if str(x).strip()
        ]
        if excl_specs or hazard_tokens:
            inner, mmods, fn, fp, w, rlbl = _compile_spec_group(
                excl_specs,
                scope_rows,
                purpose="exclude",
                negate=True,
                budget=unbounded_budget,
                compact=compact,
                round_down_10=rd10,
                extra_raw_tokens=hazard_tokens,
            )
            total_fn += fn
            total_fp += fp
            warns.extend(w)
            lbl_parts = [s.raw for s in excl_specs]
            if hazard_tokens:
                lbl_parts.append(
                    f"waystone_hazards({','.join(detected_archetypes or ['default'])})"
                )
            _add(
                "hazard" if (hazard_tokens and not excl_specs) else "exclude",
                "Exclude: " + ", ".join(lbl_parts),
                inner,
                negated=True,
                matched_mods=mmods,
                resolved_range=rlbl,
            )

        return clauses, total_fn, total_fp, warns

    # Pass 1: Readable & exact.
    clauses, total_fn, total_fp, warnings = _assemble(compact=False, rd10=round_down_10)
    joined = " ".join(c.formatted for c in clauses if c.formatted)

    # Pass 2: Auto-compact if over budget.
    if len(joined) > max_chars:
        clauses, total_fn, total_fp, warnings = _assemble(compact=True, rd10=round_down_10)
        joined = " ".join(c.formatted for c in clauses if c.formatted)

    # Pass 3: Round numeric lower bounds down to nearest 10 if still over budget.
    if len(joined) > max_chars and not round_down_10:
        clauses_r, fn_r, fp_r, warns_r = _assemble(compact=True, rd10=True)
        joined_r = " ".join(c.formatted for c in clauses_r if c.formatted)
        if len(joined_r) < len(joined):
            clauses, total_fn, total_fp, warnings = clauses_r, fn_r, fp_r, warns_r
            joined = joined_r
            warnings.append(
                "Rounded numeric lower bounds down to nearest 10 to fit within "
                f"max_chars={max_chars}."
            )

    # Pass 4: If STILL over max_chars, greedily pack clauses within budget and record omissions.
    omitted_clauses: list[str] = []
    if len(joined) > max_chars:
        kept: list[RegexClause] = []
        cur_len = 0
        for cl in clauses:
            add = len(cl.formatted) + (1 if kept else 0)
            if cur_len + add <= max_chars:
                kept.append(cl)
                cur_len += add
            else:
                omitted_clauses.append(cl.label)
        clauses = kept
        joined = " ".join(c.formatted for c in clauses if c.formatted)
        if omitted_clauses:
            warnings.append(
                f"Omitted {len(omitted_clauses)} clause(s) to stay within max_chars={max_chars}: "
                + ", ".join(omitted_clauses)
            )

    # Final syntax validation (catches invalid raw regex patterns cleanly).
    syntax_errors = validate_poe2_regex_syntax(joined, max_chars=max_chars)
    warnings.extend(syntax_errors)

    # Live exact PoE2 search-bar evaluation against pasted test tooltips.
    test_results: list[RegexTestItemResult] = []
    for idx, item_txt in enumerate(test_items or ()):
        if not str(item_txt).strip():
            continue
        ev = evaluate_poe2_search_regex(joined, str(item_txt))
        test_results.append(
            RegexTestItemResult(
                index=idx,
                label=_extract_item_label(str(item_txt), idx),
                matched=ev.matched,
                clauses_passed=ev.clauses_passed,
                clauses_failed=ev.clauses_failed,
                error=ev.error,
            )
        )

    # Include revive schedule ONLY when domain is waystone and user asked about revives/hazards.
    revive_sched: list[WaystoneReviveRule] | None = None
    if resolved_domain == "waystone" and (
        wants_hazards or eff_min_revives is not None or eff_max_revives is not None
    ):
        revive_sched = build_revive_schedule()

    # Deduplicate warnings while preserving order.
    dedup_warnings = list(dict.fromkeys(warnings))

    return PoE2RegexResult(
        patch=POE2_PATCH,
        domain=resolved_domain,
        preset=preset_spec.name if preset_spec else None,
        regex=joined,
        char_length=len(joined),
        max_chars=max_chars,
        within_client_limit=len(joined) <= max_chars and not syntax_errors,
        clauses=clauses,
        false_negatives=total_fn,
        false_positives=total_fp,
        omitted_clauses=omitted_clauses,
        warnings=dedup_warnings,
        resolved_base_groups=scope_slugs[:12],
        test_results=test_results,
        available_presets=list_all_presets(resolved_domain) if list_presets else None,
        detected_archetypes=detected_archetypes,
        hazards=hazards_list,
        brick_regex=brick_rx,
        revive_schedule=revive_sched,
    )


__all__ = [
    "ClauseKind",
    "PoE2RegexResult",
    "PresetSummary",
    "RegexClause",
    "RegexTestItemResult",
    "build_poe2_regex",
    "list_all_presets",
    "resolve_preset",
    "wrap_regex_group",
]
