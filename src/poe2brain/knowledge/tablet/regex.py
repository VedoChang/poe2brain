# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""SQLite-backed <=50-char PoE2 Stash Search regex compiler for Precursor Tablets."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.tablet.catalog import (
    _translate_tablet_keyword,
    get_tablet_catalog,
    resolve_tablet_slug,
)
from poe2brain.knowledge.tablet.data import (
    ALL_TABLET_SLUGS,
    PRESET_ALIASES,
    TABLET_REGEX_PRESET_SPECS,
)
from poe2brain.knowledge.tablet.models import (
    TabletModOption,
    TabletRegexReport,
    _RegexPresetSpec,
)
from poe2brain.knowledge.waystone_regex import (
    _STANDARD_TOOLTIP_BOILERPLATE,
    POE2_STASH_REGEX_MAX_CHARS,
    CompiledStashRegex,
    _render_roll_endpoints,
    compile_minimal_stash_regex,
)


def _build_mod_regex_inputs(
    matched_mods: Mapping[str, TabletModOption],
    all_scope_mods: Sequence[TabletModOption],
    *,
    custom_groups: Sequence[tuple[str, list[str]]] = (),
    neutral_mod_ids: set[str] | None = None,
) -> tuple[list[tuple[str, list[str]]], list[str]]:
    """Build deduplicated `(target_groups, negative_texts)` from matched & scope Tablet mods."""
    target_groups: list[tuple[str, list[str]]] = []
    for mod_id, m in matched_mods.items():
        lo_s, hi_s = _render_roll_endpoints(m.stat_text)
        target_groups.append((mod_id, [lo_s] if lo_s == hi_s else [lo_s, hi_s]))
    target_groups.extend(custom_groups)

    excluded_from_neg = set(matched_mods) | (neutral_mod_ids or set())
    neg_seen: set[str] = set()
    negative_texts: list[str] = list(_STANDARD_TOOLTIP_BOILERPLATE)
    for m in all_scope_mods:
        if m.mod_id in excluded_from_neg:
            continue
        lo_s, hi_s = _render_roll_endpoints(m.stat_text)
        for s in (lo_s, hi_s):
            if s not in neg_seen:
                neg_seen.add(s)
                negative_texts.append(s)

    return target_groups, negative_texts


def _compile_mods_stash_regex(
    purpose: str,
    target_mods: Sequence[TabletModOption],
    all_scope_mods: Sequence[TabletModOption],
    *,
    negate: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    usage_note: str = "",
    neutral_mod_ids: set[str] | None = None,
) -> CompiledStashRegex:
    dedup_targets: dict[str, TabletModOption] = {}
    for m in target_mods:
        if m.mod_id not in dedup_targets:
            dedup_targets[m.mod_id] = m

    target_groups, negative_texts = _build_mod_regex_inputs(
        dedup_targets,
        all_scope_mods,
        neutral_mod_ids=neutral_mod_ids,
    )
    return compile_minimal_stash_regex(
        purpose,
        target_groups,
        negative_texts,
        negate=negate,
        max_chars=max_chars,
        usage_note=usage_note,
    )


def _match_query_to_mods(
    query: str,
    scope_mods: Sequence[TabletModOption],
) -> list[TabletModOption]:
    translated = _translate_tablet_keyword(query)
    ql = translated.lower()
    raw_low = query.strip().lower()
    if not ql:
        return []

    tokens = [t for t in re.split(r"\s+", ql) if t]
    hits: list[TabletModOption] = []
    for m in scope_mods:
        hay = " ".join([m.mod_id, m.affix_name, m.stat_text, *m.value_tags]).lower()
        if ql in hay or (raw_low and raw_low in hay):
            hits.append(m)
            continue
        if len(tokens) > 1 and all(tok in hay for tok in tokens):
            hits.append(m)
    return hits


def _resolve_queries_against_scope(
    queries: Sequence[str],
    scope_mods: Sequence[TabletModOption],
    unmatched_out: list[str],
) -> tuple[dict[str, TabletModOption], list[tuple[str, list[str]]]]:
    matched: dict[str, TabletModOption] = {}
    custom_groups: list[tuple[str, list[str]]] = []
    for q in queries:
        hits = _match_query_to_mods(q, scope_mods)
        if hits:
            for h in hits:
                matched[h.mod_id] = h
        else:
            unmatched_out.append(q)
            translated = _translate_tablet_keyword(q)
            custom_groups.append((q, [translated or q]))
    return matched, custom_groups


def compile_tablet_regex(
    tablets: Sequence[str] | None = None,
    *,
    want: Sequence[str] | None = None,
    avoid: Sequence[str] | None = None,
    preset: str | None = None,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    db_path: Path | None = None,
) -> TabletRegexReport:
    """Compile verified <=50-char PoE2 Stash Search regex(es) against SQLite tablet mod pools."""
    catalog = get_tablet_catalog(db_path)

    preset_spec: _RegexPresetSpec | None = None
    if preset and preset.strip():
        pkey = re.sub(r"[\s-]+", "_", preset.strip().lower())
        canonical_preset = PRESET_ALIASES.get(pkey)
        if canonical_preset is None:
            valid_p = ", ".join(sorted(TABLET_REGEX_PRESET_SPECS))
            raise ValueError(f"Unknown tablet regex preset {preset!r}. Valid presets: {valid_p}.")
        preset_spec = TABLET_REGEX_PRESET_SPECS[canonical_preset]

    resolved_slugs: list[str] = []
    explicit_tablets = False
    if tablets:
        for t in tablets:
            if not str(t).strip():
                continue
            explicit_tablets = True
            s = resolve_tablet_slug(str(t), catalog)
            if s not in resolved_slugs:
                resolved_slugs.append(s)

    if not resolved_slugs:
        if preset_spec is not None:
            resolved_slugs = list(preset_spec.default_tablets)
        else:
            resolved_slugs = list(ALL_TABLET_SLUGS)
    elif explicit_tablets and preset_spec is not None:
        if set(resolved_slugs).isdisjoint(preset_spec.default_tablets):
            expected_bases = ", ".join(catalog[s].base_name for s in preset_spec.default_tablets)
            given_bases = ", ".join(catalog[s].base_name for s in resolved_slugs)
            raise ValueError(
                f"Preset {preset_spec.name!r} targets {expected_bases}, which is incompatible "
                f"with tablets=[{given_bases}]."
            )

    scope_by_id: dict[str, TabletModOption] = {}
    for slug in resolved_slugs:
        rec = catalog[slug]
        for m in (*rec.prefixes, *rec.suffixes):
            if m.mod_id not in scope_by_id:
                scope_by_id[m.mod_id] = m
    scope_mods = list(scope_by_id.values())

    want_queries = [q.strip() for q in (want or ()) if str(q).strip()]
    avoid_queries = [q.strip() for q in (avoid or ()) if str(q).strip()]
    unmatched_queries: list[str] = []

    matched_want: dict[str, TabletModOption] = {}
    if preset_spec is not None:
        for mid in preset_spec.target_mod_ids:
            if mid in scope_by_id:
                matched_want[mid] = scope_by_id[mid]

    queried_want, custom_want_groups = _resolve_queries_against_scope(
        want_queries, scope_mods, unmatched_queries
    )
    matched_want.update(queried_want)

    if not matched_want and not custom_want_groups:
        top_defaults = [m for m in scope_mods if "top_tier" in m.value_tags][:5]
        for m in top_defaults:
            matched_want[m.mod_id] = m

    want_target_groups, want_neg_texts = _build_mod_regex_inputs(
        matched_want,
        scope_mods,
        custom_groups=custom_want_groups,
    )
    want_rx = compile_minimal_stash_regex(
        f"tablet_want_{preset_spec.name}" if preset_spec else "tablet_want",
        want_target_groups,
        want_neg_texts,
        negate=False,
        max_chars=max_chars,
        usage_note=(
            preset_spec.description
            if preset_spec is not None
            else "Paste into PoE2 Stash Search to highlight matching Precursor Tablets."
        ),
    )

    matched_avoid: dict[str, TabletModOption] = {}
    avoid_rx: CompiledStashRegex | None = None
    if avoid_queries:
        matched_avoid, custom_avoid_groups = _resolve_queries_against_scope(
            avoid_queries, scope_mods, unmatched_queries
        )
        avoid_target_groups, avoid_neg_texts = _build_mod_regex_inputs(
            matched_avoid,
            scope_mods,
            custom_groups=custom_avoid_groups,
        )
        avoid_rx = compile_minimal_stash_regex(
            "tablet_avoid",
            avoid_target_groups,
            avoid_neg_texts,
            negate=True,
            max_chars=max_chars,
            usage_note=(
                'Negated PoE2 Stash Search (`!"..."`) hiding Precursor Tablets containing '
                f"avoided modifiers ({', '.join(avoid_queries)})."
            ),
        )

    combined_regex: str | None = None
    if avoid_rx is not None:
        cand_combined = f"{want_rx.regex} {avoid_rx.regex}"
        if len(cand_combined) <= max_chars:
            combined_regex = cand_combined
        char_length = len(cand_combined)
        within_limit = (
            want_rx.within_client_limit
            and avoid_rx.within_client_limit
            and len(cand_combined) <= max_chars
        )
    else:
        char_length = want_rx.char_length
        within_limit = want_rx.within_client_limit

    total_fn = want_rx.false_negatives + (avoid_rx.false_negatives if avoid_rx else 0)
    total_fp = want_rx.false_positives + (avoid_rx.false_positives if avoid_rx else 0)

    return TabletRegexReport(
        patch=POE2_PATCH,
        tablets=[catalog[s].base_name for s in resolved_slugs],
        preset=preset_spec.name if preset_spec else None,
        want_queries=want_queries,
        avoid_queries=avoid_queries,
        want_regex=want_rx,
        avoid_regex=avoid_rx,
        combined_regex=combined_regex,
        char_length=char_length,
        within_client_limit=within_limit,
        false_negatives=total_fn,
        false_positives=total_fp,
        matched_want_mods=list(matched_want.values()),
        matched_avoid_mods=list(matched_avoid.values()),
        unmatched_queries=unmatched_queries,
    )
