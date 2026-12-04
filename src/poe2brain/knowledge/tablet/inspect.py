# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Precursor Tablet SQLite mod-pool inspector & Ctrl+C clipboard evaluator."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.tablet.catalog import (
    _ROLL_RANGE_CAPTURE_RE,
    _TABLET_IMPLICIT_LINE_RE,
    _USES_REMAINING_RE,
    _normalize_match_text,
    get_tablet_catalog,
    resolve_tablet_slug,
)
from poe2brain.knowledge.tablet.models import (
    MatchedTabletMod,
    TabletClipboardEvaluation,
    TabletInspectReport,
    TabletModOption,
    TabletVerdict,
    _TabletBaseRecord,
)
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem
from poe2brain.trade.item_parser import parse_clipboard_item


def _extract_uses_remaining(parsed: ParsedItem, raw_text: str) -> int | None:
    for m in parsed.mods:
        hit = _USES_REMAINING_RE.search(m.raw_text)
        if hit:
            return int(hit.group("uses"))
    hit_raw = _USES_REMAINING_RE.search(raw_text)
    if hit_raw:
        return int(hit_raw.group("uses"))
    return None


def _compute_roll_quality(raw_values: Sequence[float], template_text: str) -> float | None:
    ranges = list(_ROLL_RANGE_CAPTURE_RE.finditer(template_text))
    if not ranges or not raw_values:
        return 100.0 if raw_values else None
    scores: list[float] = []
    for val, m in zip(raw_values, ranges, strict=False):
        lo = float(m.group("lo"))
        hi = float(m.group("hi"))
        if hi <= lo:
            scores.append(100.0)
        else:
            pct = 100.0 * (val - lo) / (hi - lo)
            scores.append(max(0.0, min(100.0, pct)))
    return round(sum(scores) / len(scores), 1) if scores else None


def _match_tablet_explicit_mod(
    raw_line: str,
    affix_name: str | None,
    affix_side: AffixSide | None,
    raw_values: Sequence[float],
    pool: Sequence[TabletModOption],
) -> tuple[TabletModOption | None, float | None]:
    norm_line = _normalize_match_text(raw_line)
    for opt in pool:
        if _normalize_match_text(opt.stat_text) == norm_line:
            return opt, _compute_roll_quality(raw_values, opt.stat_text)

    for opt in pool:
        norm_opt = _normalize_match_text(opt.stat_text)
        if norm_line and (norm_line in norm_opt or norm_opt in norm_line):
            return opt, _compute_roll_quality(raw_values, opt.stat_text)

    if affix_name:
        an_low = affix_name.strip().lower()
        for opt in pool:
            if opt.affix_name.lower() == an_low:
                if affix_side is None or affix_side.value == opt.affix_side:
                    return opt, _compute_roll_quality(raw_values, opt.stat_text)

    return None, None


def _score_and_evaluate_clipboard(
    parsed: ParsedItem,
    raw_text: str,
    rec: _TabletBaseRecord,
    *,
    requested_mismatch_note: str | None = None,
) -> TabletClipboardEvaluation:
    full_pool: list[TabletModOption] = [*rec.prefixes, *rec.suffixes]
    uses_remaining = _extract_uses_remaining(parsed, raw_text)

    implicit_lines: list[str] = []
    matched_mods: list[MatchedTabletMod] = []
    unmatched_explicit: list[str] = []

    for mod in parsed.mods:
        line = mod.raw_text.strip()
        if not line:
            continue
        if mod.domain == ModDomain.IMPLICIT or _TABLET_IMPLICIT_LINE_RE.match(line):
            if line not in implicit_lines:
                implicit_lines.append(line)
            continue

        hit, roll_q = _match_tablet_explicit_mod(
            line,
            mod.affix_name,
            mod.affix_side,
            mod.values,
            full_pool,
        )
        if hit is not None:
            matched_mods.append(
                MatchedTabletMod(
                    raw_text=line,
                    domain=mod.domain.value,
                    matched=True,
                    mod_id=hit.mod_id,
                    affix_side=hit.affix_side,
                    affix_name=hit.affix_name,
                    canonical_stat_text=hit.stat_text,
                    roll_probability_pct=hit.roll_probability_pct,
                    roll_quality_pct=roll_q,
                    value_tags=list(hit.value_tags),
                )
            )
        else:
            unmatched_explicit.append(line)
            matched_mods.append(
                MatchedTabletMod(
                    raw_text=line,
                    domain=mod.domain.value,
                    matched=False,
                    affix_side=(
                        mod.affix_side.value
                        if mod.affix_side in (AffixSide.PREFIX, AffixSide.SUFFIX)
                        else None
                    ),
                    affix_name=mod.affix_name,
                )
            )

    prefix_count = sum(1 for m in matched_mods if m.affix_side == "prefix")
    suffix_count = sum(1 for m in matched_mods if m.affix_side == "suffix")

    if parsed.rarity == ItemRarity.NORMAL:
        max_p, max_s = 0, 0
    elif parsed.rarity == ItemRarity.MAGIC:
        max_p, max_s = 1, 1
    else:
        max_p, max_s = rec.max_prefixes, rec.max_suffixes

    open_p = max(0, max_p - prefix_count)
    open_s = max(0, max_s - suffix_count)

    score = 0.0
    top_tier_count = 0
    high_value_count = 0
    mechanic_top_suffix = False
    strong_prefix = False
    low_value_only = True

    mechanic_tag = rec.slug.replace("_Tablet", "").lower()
    if mechanic_tag == "overseer":
        mechanic_tag = "boss_rush"
    elif mechanic_tag == "irradiated":
        mechanic_tag = "waystone_sustain"

    for mm in matched_mods:
        if not mm.matched:
            continue
        tags = set(mm.value_tags)
        rq_frac = (mm.roll_quality_pct / 100.0) if mm.roll_quality_pct is not None else 0.5
        if "top_tier" in tags:
            score += 30.0 + 5.0 * rq_frac
            top_tier_count += 1
            low_value_only = False
            if mm.affix_side == "prefix":
                strong_prefix = True
            if mm.affix_side == "suffix" and mechanic_tag in tags:
                mechanic_top_suffix = True
        elif "high_value" in tags:
            score += 20.0 + 4.0 * rq_frac
            high_value_count += 1
            low_value_only = False
            if mm.affix_side == "prefix":
                strong_prefix = True
        elif "mid_value" in tags:
            score += 12.0 + 2.0 * rq_frac
            low_value_only = False
        elif "low_value" in tags:
            score += 4.0
        else:
            score += 9.0
            low_value_only = False

    if strong_prefix and mechanic_top_suffix:
        score += 12.0
    if top_tier_count >= 3:
        score += 8.0
    if uses_remaining is not None and uses_remaining <= 3:
        score -= 10.0

    score = round(max(0.0, min(100.0, score)), 1)

    verdict_reasons: list[str] = []
    action_hints: list[str] = []
    if requested_mismatch_note:
        verdict_reasons.append(requested_mismatch_note)

    if uses_remaining is not None and uses_remaining <= 3:
        verdict_reasons.append(
            f"Only {uses_remaining} use(s) remaining — reduced resale liquidity; "
            "better to self-run."
        )

    is_depleted = uses_remaining is not None and uses_remaining <= 3
    if (
        score >= 70.0 or (strong_prefix and mechanic_top_suffix and top_tier_count >= 2)
    ) and not is_depleted:
        verdict: TabletVerdict = "sell_high_value"
        verdict_reasons.append(
            f"High-synergy {rec.base_name} ({top_tier_count} top-tier mod(s), "
            f"{high_value_count} high-value mod(s), score {score}/100) — premium trade or "
            "flagship T15/T16 Map Device juicing piece."
        )
    elif score >= 34.0 or (top_tier_count >= 1 and not low_value_only):
        verdict = "keep"
        verdict_reasons.append(
            f"Playable {rec.base_name} ({top_tier_count} top-tier, {high_value_count} high-value "
            f"mod(s), score {score}/100) — worth running in the Map Device."
        )
    else:
        verdict = "reroll"
        if not matched_mods:
            verdict_reasons.append(
                f"No explicit modifiers present ({parsed.rarity.value.title()} {rec.base_name}) "
                "— craft before slotting into the Map Device."
            )
        else:
            verdict_reasons.append(
                f"Low-value modifier roll (score {score}/100) — lacks top-tier Pack Size / "
                "Rarity / mechanic-specific multipliers."
            )

    can_modify = not parsed.corrupted
    if parsed.corrupted:
        action_hints.append(
            "Tablet is Corrupted — affix slots are locked "
            "(cannot Augment, Regal, Exalt, or modify)."
        )
    elif parsed.rarity == ItemRarity.NORMAL:
        action_hints.append(
            "Normal (0 mods): apply Orb of Transmutation + Augmentation (1P+1S) or Orb of "
            "Alchemy (up to 2P+2S Rare) before slotting."
        )
    elif parsed.rarity == ItemRarity.MAGIC:
        if open_p > 0 or open_s > 0:
            missing_side = "prefix" if open_p > 0 else "suffix"
            action_hints.append(
                f"Magic tablet has an open {missing_side} slot (1P+1S cap) — slam Orb of "
                "Augmentation before running; Regal + Exalt to 2P+2S if both mods hit top-tier."
            )
        elif verdict in ("keep", "sell_high_value"):
            action_hints.append(
                "Full 1P+1S Magic tablet with strong rolls — run as-is or Regal + Exalt toward "
                "a 2P+2S Rare (optionally finish with Ancient Infuser if min-maxing)."
            )
        else:
            action_hints.append(
                "Reforge as a fresh Rare with an Orb of Alchemy (wipes Magic mods in Patch 0.5+), "
                "3-to-1 at the Reforging Bench, or spend on low-investment Atlas pathing maps."
            )
    else:
        if open_p > 0 or open_s > 0:
            action_hints.append(
                f"Rare tablet has open affix slot(s) ({open_p}P / {open_s}S open out of "
                f"{max_p}P+{max_s}S) — slam Exalted Orb(s) if existing mods are high-value."
            )
        elif verdict == "reroll":
            action_hints.append(
                "Full 2P+2S Rare with weak rolls — swap 1 random mod with a Chaos Orb, 3-to-1 "
                "at the Reforging Bench, or spend on low-investment Atlas pathing maps."
            )
        else:
            action_hints.append(
                "Full 2P+2S Rare ready for the personal Map Device (up to 3 Tablets per map)."
            )

    if unmatched_explicit:
        action_hints.append(
            f"{len(unmatched_explicit)} explicit line(s) did not match {rec.slug} SQLite "
            "mod_tiers (may be legacy phrasing or corruption-specific)."
        )

    return TabletClipboardEvaluation(
        item_name=parsed.name or parsed.base_type,
        resolved_base=rec.base_name,
        rarity=parsed.rarity.value,
        item_level=parsed.item_level,
        corrupted=parsed.corrupted,
        can_modify=can_modify,
        uses_remaining=uses_remaining,
        implicit_lines=implicit_lines,
        prefix_count=prefix_count,
        suffix_count=suffix_count,
        max_prefixes_for_rarity=max_p,
        max_suffixes_for_rarity=max_s,
        open_prefix_slots=open_p,
        open_suffix_slots=open_s,
        matched_mods=matched_mods,
        unmatched_explicit_lines=unmatched_explicit,
        score=score,
        verdict=verdict,
        verdict_reasons=verdict_reasons,
        action_hints=action_hints,
    )


def inspect_tablet(
    tablet: str | None = None,
    *,
    item_text: str | None = None,
    db_path: Path | None = None,
) -> TabletInspectReport:
    """Inspect a PoE2 0.5.5 Precursor Tablet's SQLite mod pool and/or evaluate a Ctrl+C tablet."""
    if not (tablet and tablet.strip()) and not (item_text and item_text.strip()):
        raise ValueError("Provide either `tablet` (e.g. 'breach' / '裂隙') or `item_text`.")

    catalog = get_tablet_catalog(db_path)

    parsed: ParsedItem | None = None
    parsed_slug: str | None = None
    if item_text and item_text.strip():
        parsed = parse_clipboard_item(item_text)
        header_lines = [
            ln.strip()
            for ln in item_text.split("--------", 1)[0].splitlines()
            if ln.strip() and not ln.strip().lower().startswith(("item class:", "rarity:"))
        ]
        probe_candidates = [parsed.base_type, parsed.name or "", *header_lines]
        for cand in probe_candidates:
            if not cand:
                continue
            try:
                parsed_slug = resolve_tablet_slug(cand, catalog)
                break
            except ValueError:
                continue

    mismatch_note: str | None = None
    if tablet and tablet.strip():
        slug = resolve_tablet_slug(tablet, catalog)
        if parsed_slug and parsed_slug != slug:
            mismatch_note = (
                f"Clipboard item appears to be {catalog[parsed_slug].base_name}, "
                f"evaluated against requested {catalog[slug].base_name} pool."
            )
    elif parsed_slug is not None:
        slug = parsed_slug
    else:
        raise ValueError(
            "Could not infer Precursor Tablet base from `item_text`; pass `tablet` explicitly."
        )

    rec = catalog[slug]
    evaluation = (
        _score_and_evaluate_clipboard(
            parsed,
            item_text or "",
            rec,
            requested_mismatch_note=mismatch_note,
        )
        if parsed is not None
        else None
    )

    notes = [
        "PoE2 0.5.5 Map Device Rule: Socket up to 3 Precursor Tablets directly into the personal "
        "Map Device alongside your Waystone (obsolete 0.1–0.3 Lost Tower slotting is removed).",
        f"Affix Caps: Magic tablets roll up to 1P+1S; Rare tablets roll up to "
        f"{rec.max_prefixes}P+{rec.max_suffixes}S. Each Tablet starts with {rec.default_uses} "
        "uses and consumes 1 use per Map activation (1 death on a 6-mod 0-revive Waystone "
        "forfeits the map's Tablet effects).",
        "Ancient Infuser (Vaal Temple currency) unpredictably modifies & Corrupts a Tablet.",
    ]
    if slug == "Ritual_Tablet":
        notes.append(
            "Patch 0.5.5 Forbidden Rites Synergy: Slotting Ritual Tablets on Sacred Bloom "
            "Atlas clusters directly increases Viridian Wildwood Wisp density."
        )
    elif slug == "Irradiated_Tablet":
        notes.append(
            "Irradiated adds +1 Area/Monster Level (pushing T15/T16 maps to ilvl 81/82 bases) "
            f"and has the tightest suffix pool ({len(rec.suffixes)} suffixes -> "
            f"{round(100.0 / max(1, len(rec.suffixes)), 2)}% per suffix roll)."
        )

    return TabletInspectReport(
        patch=POE2_PATCH,
        tablet_base=rec.base_name,
        base_group_slug=rec.slug,
        zh_name=rec.zh_name,
        item_class=rec.item_class,
        drop_level=rec.drop_level,
        max_prefixes=rec.max_prefixes,
        max_suffixes=rec.max_suffixes,
        implicit_effect=rec.implicit_effect,
        default_uses=rec.default_uses,
        prefix_pool_count=len(rec.prefixes),
        suffix_pool_count=len(rec.suffixes),
        prefix_total_weight=rec.prefix_total_weight,
        suffix_total_weight=rec.suffix_total_weight,
        prefixes=list(rec.prefixes),
        suffixes=list(rec.suffixes),
        excluded_corrupted_mod_count=rec.excluded_corrupted_count,
        item_evaluation=evaluation,
        map_device_notes=notes,
    )
