# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 gem, base item, unique, augment, runeforge, and ascendancy inspectors."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.mechanics import (
    BASE_NOUN_SLUG_HINTS,
    FTS_STOPWORDS,
    GEM_GENERIC_TAGS,
    POE1_BASE_TRAP_MAP,
    ROMAN_SUFFIX_RE,
    STALE_BASE_PREFIX_RE,
    _clean_unique_lines,
    extract_query_tokens,
    sanitize_fts5_query,
)
from poe2brain.knowledge.meta import AscendancyInspection, MetaService
from poe2brain.knowledge.zh_aliases import (
    contains_cjk,
    resolve_fuzzy_zh_candidates,
    translate_zh_query,
)
from poe2brain.models.common import Poe2Model
from poe2brain.models.knowledge import (
    BaseItemSummary,
    CompanionSearchReport,
    CompanionSummary,
    GemSummary,
    UniqueSummary,
)


class GemInspection(GemSummary):
    color: str | None = None
    req_weights: dict[str, int] = Field(default_factory=dict)
    tier_variants: list[str] = Field(default_factory=list)
    quality_stats: list[str] = Field(default_factory=list)
    alt_quality_stats: list[str] = Field(default_factory=list)
    cast_time: float | None = None
    crit_chance: float | None = None
    cooldown: float | None = None
    mana_cost_l1: int | None = None
    mana_cost_l20: int | None = None
    spirit_reservation_l1: int | None = None
    spirit_reservation_l20: int | None = None
    skill_types: list[str] = Field(default_factory=list)
    stat_sets: list[dict[str, Any]] = Field(default_factory=list)
    copy_limit_rule: str = ""
    spirit_energy_rule: str | None = None
    recommended_supports: list[str] = Field(default_factory=list)
    compatible_gems: list[str] = Field(default_factory=list)
    resolved_from: str | None = None
    warning: str | None = None


class TopAffixSummary(Poe2Model):
    mod_id: str
    mod_type: str
    family_id: str
    affix_side: str
    affix_name: str
    display_tier: int
    required_level: int
    weight: int
    stat_text: str


class BaseItemInspection(BaseItemSummary):
    found: bool = True
    ilvl: int = 82
    is_poe1_base_trap: bool = False
    is_stale_prefix_trap: bool = False
    warning: str | None = None
    suggested_bases: list[str] = Field(default_factory=list)
    matching_bases: list[str] = Field(default_factory=list)
    top_prefixes: list[TopAffixSummary] = Field(default_factory=list)
    top_suffixes: list[TopAffixSummary] = Field(default_factory=list)


class UniqueInspection(UniqueSummary):
    slot_category: str = ""
    req_level: int | None = None
    is_live_poe2: bool = True
    has_variants: bool = False


class AugmentSummary(Poe2Model):
    id: str
    name: str
    augment_type: str
    required_level: int = 1
    limit_count: int | None = None
    limit_id: str | None = None
    is_ancient_augment: bool = False
    is_socket_bound: bool = False
    can_overwrite_in_socket: bool = True
    socket_rules: dict[str, bool] = Field(default_factory=dict)
    slot_effects: dict[str, list[str]] = Field(default_factory=dict)
    shaman_bonded_effects: dict[str, list[str]] = Field(default_factory=dict)
    description: str = ""
    is_live_poe2: bool = True


class RuneforgeRecipeSummary(Poe2Model):
    recipe_id: str
    category: str
    output_item: str
    source_base: str | None = None
    rune_sequence_ids: list[int] = Field(default_factory=list)
    result_implicits: list[str] = Field(default_factory=list)
    result_properties: dict[str, Any] = Field(default_factory=dict)


def inspect_ascendancy(
    meta_service: MetaService | None,
    name_or_class: str,
) -> AscendancyInspection:
    svc = meta_service if meta_service is not None else MetaService()
    return svc.inspect_ascendancy(name_or_class)


def merge_gem_rows(
    db: GamedataDB,
    rows: list[sqlite3.Row],
    *,
    resolved_from: str | None = None,
) -> GemInspection:
    non_unique = [
        r for r in rows if "Unique" not in str(r["id"]) and not str(r["id"]).endswith("SandPlayer")
    ]
    candidates = non_unique if non_unique else rows

    kind_priority = {
        "lineage_support": 5,
        "support": 4,
        "meta": 3,
        "spirit": 2,
        "active": 1,
    }

    def _row_rank(r: sqlite3.Row) -> tuple[int, int, int]:
        has_tags = 1 if str(r["tags_json"]) != "[]" else 0
        is_pob_id = 1 if "/Gems/" in str(r["id"]) else 0
        return (has_tags, kind_priority.get(str(r["gem_kind"]), 0), is_pob_id)

    primary = max(candidates, key=_row_rank)
    name = str(primary["name"])
    gem_kind = str(primary["gem_kind"])

    tags: list[str] = []
    req_weights: dict[str, int] = {}
    rec_support_ids: list[str] = []
    color: str | None = None
    support_tier: int | None = primary["support_tier"]
    max_copies: int | None = primary["max_copies_per_char"]
    description: str | None = None
    quality_stats: list[str] = []
    alt_quality_stats: list[str] = []
    row_keys = set(primary.keys())

    for r in candidates:
        for tg in json.loads(r["tags_json"]):
            if tg not in tags:
                tags.append(str(tg))
        rw = json.loads(r["req_weights_json"])
        if rw and not req_weights:
            req_weights = {str(k): int(v) for k, v in rw.items()}
        for sid in json.loads(r["recommended_supports_json"]):
            if sid not in rec_support_ids and "Unknown" not in str(sid):
                rec_support_ids.append(str(sid))
        if color is None and r["color"]:
            color = str(r["color"])
        if support_tier is None and r["support_tier"] is not None:
            support_tier = int(r["support_tier"])
        if max_copies is None and r["max_copies_per_char"] is not None:
            max_copies = int(r["max_copies_per_char"])
        if description is None and "description" in row_keys and r["description"]:
            description = str(r["description"])
        if "quality_stats_json" in row_keys and r["quality_stats_json"]:
            for qs in json.loads(r["quality_stats_json"]):
                if qs not in quality_stats:
                    quality_stats.append(str(qs))
        if "alt_quality_stats_json" in row_keys and r["alt_quality_stats_json"]:
            for aqs in json.loads(r["alt_quality_stats_json"]):
                if aqs not in alt_quality_stats:
                    alt_quality_stats.append(str(aqs))

    if gem_kind == "lineage_support":
        max_copies = 1

    # Discover tiered I/II/III family variants if applicable
    base_stem = ROMAN_SUFFIX_RE.sub("", name)
    variant_rows = db.query_all(
        """
        SELECT DISTINCT name, support_tier FROM gems
        WHERE is_live_poe2 = 1 AND (name = ? OR name LIKE ?)
        ORDER BY COALESCE(support_tier, 0) ASC, name ASC
        """,
        (base_stem, f"{base_stem} %"),
    )
    tier_variants = [
        str(vr["name"])
        for vr in variant_rows
        if ROMAN_SUFFIX_RE.sub("", str(vr["name"])) == base_stem
    ]

    # Resolve recommended_supports metadata IDs -> live gem names
    recommended_names: list[str] = []
    for sid in rec_support_ids:
        alt_sid = (
            sid.replace("/Gems/", "/Gem/") if "/Gems/" in sid else sid.replace("/Gem/", "/Gems/")
        )
        srow = db.query_one(
            "SELECT name FROM gems WHERE id = ? OR id = ? LIMIT 1",
            (sid, alt_sid),
        )
        if srow is not None:
            sname = str(srow["name"])
            if sname not in recommended_names:
                recommended_names.append(sname)

    # Tag-compatible gems (supports for active/spirit/meta; skills for supports)
    gameplay_tags = [t for t in tags if t not in GEM_GENERIC_TAGS]
    compatible_gems: list[str] = []
    if gem_kind in ("support", "lineage_support"):
        # First check active/spirit/meta skills that explicitly recommend this gem ID
        gem_ids = [str(r["id"]) for r in candidates]
        for gid in gem_ids[:2]:
            short_tail = gid.split("/")[-1]
            rec_by = db.query_all(
                """
                SELECT DISTINCT name FROM gems
                WHERE is_live_poe2 = 1
                  AND gem_kind IN ('active', 'spirit', 'meta')
                  AND recommended_supports_json LIKE ?
                ORDER BY name ASC LIMIT 10
                """,
                (f"%{short_tail}%",),
            )
            for rb in rec_by:
                gname = str(rb["name"])
                if gname not in compatible_gems:
                    compatible_gems.append(gname)

        if len(compatible_gems) < 8 and gameplay_tags:
            tag_clauses = " OR ".join("tags_json LIKE ?" for _ in gameplay_tags[:4])
            tag_params = [f'%"{t}"%' for t in gameplay_tags[:4]]
            tag_hits = db.query_all(
                f"""
                SELECT DISTINCT name, tags_json FROM gems
                WHERE is_live_poe2 = 1
                  AND gem_kind IN ('active', 'spirit', 'meta')
                  AND ({tag_clauses})
                LIMIT 30
                """,
                tag_params,
            )
            scored_compat: list[tuple[int, str]] = []
            for th in tag_hits:
                tset = set(json.loads(th["tags_json"]))
                overlap = len(tset.intersection(gameplay_tags))
                scored_compat.append((overlap, str(th["name"])))
            scored_compat.sort(key=lambda x: (-x[0], x[1]))
            for _ov, gname in scored_compat:
                if gname not in compatible_gems:
                    compatible_gems.append(gname)
                if len(compatible_gems) >= 10:
                    break
    elif gameplay_tags:
        tag_clauses = " OR ".join("tags_json LIKE ?" for _ in gameplay_tags[:4])
        tag_params = [f'%"{t}"%' for t in gameplay_tags[:4]]
        sup_hits = db.query_all(
            f"""
            SELECT DISTINCT name, gem_kind, support_tier, tags_json FROM gems
            WHERE is_live_poe2 = 1
              AND gem_kind IN ('support', 'lineage_support')
              AND ({tag_clauses})
            LIMIT 40
            """,
            tag_params,
        )
        scored_sups: list[tuple[int, int, str]] = []
        for sh in sup_hits:
            tset = set(json.loads(sh["tags_json"]))
            overlap = len(tset.intersection(gameplay_tags))
            tier_val = int(sh["support_tier"] or 1)
            scored_sups.append((overlap, tier_val, str(sh["name"])))
        scored_sups.sort(key=lambda x: (-x[0], -x[1], x[2]))
        for _ov, _tv, sname in scored_sups:
            if sname not in recommended_names and sname not in compatible_gems:
                compatible_gems.append(sname)
            if len(compatible_gems) >= 10:
                break

    spirit_energy_rule: str | None = None
    warning: str | None = None
    if gem_kind == "lineage_support":
        copy_rule = (
            "Lineage Support (drop-only endgame): strict max 1 copy per character "
            "(max_copies_per_char=1)."
        )
    elif gem_kind == "support":
        copy_rule = (
            "Standard Tiered Support (Patch 0.3+): unlimited copies across different skills; "
            "max 1 support from the same SupportGemCategory within a single skill."
        )
    elif gem_kind == "spirit":
        copy_rule = "Persistent Spirit Buff: max 1 active instance per character."
        spirit_energy_rule = (
            "Reserves Spirit (NOT Mana); Spirit reservation & passive tree links can be "
            "toggled independently per Weapon Set I / II (instant 0ms swap)."
        )
    elif gem_kind == "meta":
        copy_rule = "Meta-Gem: reserves Spirit and sockets triggerable active spells."
        spirit_energy_rule = (
            "Builds Energy from specific trigger conditions up to max Energy dependent on "
            "socketed spells' cast times. Triggered skills CANNOT generate Energy and "
            "cannot bypass skill cooldowns."
        )
    else:
        copy_rule = (
            "Active Skill Gem: holds up to 5 support sockets directly on the gem "
            "(Lesser -> 3, Greater -> 4, Perfect Jeweller's Orb -> 5 sockets)."
        )

    if name.lower() == "grim feast":
        warning = (
            "STALE 0.1 TRAP: Grim Feast is NO LONGER an Energy Shield doubling/overflow aura! "
            "In Patch 0.5.5 it is a Spirit-reserving Minion Revival remnant skill."
        )
    elif resolved_from and resolved_from.lower() != name.lower():
        warning = f"Resolved query '{resolved_from}' to live Patch {POE2_PATCH} gem '{name}'."

    stat_lines: list[str] = []
    if description:
        stat_lines.append(description)
    for qs in quality_stats:
        stat_lines.append(f"Quality: {qs}")
    for aqs in alt_quality_stats:
        stat_lines.append(f"Gemling Advanced Thaumaturgy: {aqs}")
    stat_lines.append(copy_rule)
    if spirit_energy_rule:
        stat_lines.append(spirit_energy_rule)
    if warning:
        stat_lines.append(warning)

    mech_row = db.query_one(
        "SELECT * FROM skill_mechanics WHERE lower(name) = lower(?) ORDER BY skill_id ASC LIMIT 1",
        (name,),
    )

    def _mfloat(col: str) -> float | None:
        return float(mech_row[col]) if mech_row and mech_row[col] is not None else None

    def _mint(col: str) -> int | None:
        return int(mech_row[col]) if mech_row and mech_row[col] is not None else None

    cast_time = _mfloat("cast_time")
    crit_chance = _mfloat("crit_chance")
    cooldown = _mfloat("cooldown")
    sp_l1 = _mint("spirit_res_l1")
    sp_l20 = _mint("spirit_res_l20")
    mn_l1 = _mint("mana_cost_l1")
    mn_l20 = _mint("mana_cost_l20")
    sk_types = json.loads(mech_row["skill_types_json"]) if mech_row else []
    st_sets = json.loads(mech_row["stat_sets_json"]) if mech_row else []

    return GemInspection(
        id=str(primary["id"]),
        name=name,
        gem_kind=gem_kind,
        support_tier=support_tier,
        max_copies_per_char=max_copies,
        spirit_cost=sp_l20 or sp_l1,
        description=description,
        tags=tags,
        stat_lines=stat_lines,
        color=color,
        req_weights=req_weights,
        tier_variants=tier_variants,
        quality_stats=quality_stats,
        alt_quality_stats=alt_quality_stats,
        cast_time=cast_time,
        crit_chance=crit_chance,
        cooldown=cooldown,
        mana_cost_l1=mn_l1,
        mana_cost_l20=mn_l20,
        spirit_reservation_l1=sp_l1,
        spirit_reservation_l20=sp_l20,
        skill_types=sk_types,
        stat_sets=st_sets,
        copy_limit_rule=copy_rule,
        spirit_energy_rule=spirit_energy_rule,
        recommended_supports=recommended_names[:12],
        compatible_gems=compatible_gems[:10],
        resolved_from=resolved_from,
        warning=warning,
    )


def inspect_gem(db: GamedataDB, name_or_id: str) -> GemInspection:
    orig_raw = name_or_id.strip()
    q = translate_zh_query(orig_raw)
    if q == orig_raw and contains_cjk(orig_raw):
        skill_cands = resolve_fuzzy_zh_candidates(orig_raw, category="skill")
        if len(skill_cands) == 1:
            q = skill_cands[0][1]
        elif len(skill_cands) > 1:
            opts = ", ".join(f"{zh} ({en})" for zh, en in skill_cands[:5])
            raise LookupError(
                f"Ambiguous Chinese skill abbreviation {orig_raw!r}; matches: {opts}."
            )
    if not q:
        raise LookupError("Gem query cannot be empty.")

    q_norm = q.replace("\u2019", "'")

    by_id = db.query_all(
        "SELECT * FROM gems WHERE lower(id) = lower(?) AND is_live_poe2 = 1",
        (q_norm,),
    )
    if by_id:
        siblings = db.query_all(
            "SELECT * FROM gems WHERE name = ? AND is_live_poe2 = 1",
            (by_id[0]["name"],),
        )
        res_from = orig_raw if orig_raw.lower() != str(by_id[0]["name"]).lower() else None
        return merge_gem_rows(db, siblings or by_id, resolved_from=res_from)

    stripped_sup = re.sub(r"\s+support$", "", q_norm, flags=re.IGNORECASE).strip()
    for candidate in (q_norm, stripped_sup):
        by_name = db.query_all(
            "SELECT * FROM gems WHERE lower(name) = lower(?) AND is_live_poe2 = 1",
            (candidate,),
        )
        if by_name:
            resolved = orig_raw if orig_raw.lower() != str(by_name[0]["name"]).lower() else None
            return merge_gem_rows(db, by_name, resolved_from=resolved)

    for roman in ("I", "II", "III"):
        tiered_name = f"{stripped_sup} {roman}"
        by_tier = db.query_all(
            "SELECT * FROM gems WHERE lower(name) = lower(?) AND is_live_poe2 = 1",
            (tiered_name,),
        )
        if by_tier:
            return merge_gem_rows(db, by_tier, resolved_from=q)

    # Internal metadata ID match for renamed 0.1 gems (e.g. "Persistence")
    condensed = re.sub(r"[^A-Za-z0-9]", "", stripped_sup).lower()
    if condensed:
        id_matches = db.query_all(
            """
            SELECT * FROM gems
            WHERE is_live_poe2 = 1 AND (
                lower(id) LIKE ? OR lower(id) LIKE ? OR lower(id) LIKE ?
            )
            ORDER BY COALESCE(support_tier, 99) ASC, length(id) ASC
            LIMIT 6
            """,
            (
                f"%/supportgem{condensed}",
                f"%/skillgem{condensed}",
                f"%/skillgem{condensed}support",
            ),
        )
        if id_matches:
            target_name = str(id_matches[0]["name"])
            siblings = db.query_all(
                "SELECT * FROM gems WHERE name = ? AND is_live_poe2 = 1",
                (target_name,),
            )
            return merge_gem_rows(db, siblings or id_matches, resolved_from=q)

    fuzzy = db.query_all(
        """
        SELECT * FROM gems
        WHERE is_live_poe2 = 1 AND lower(name) LIKE lower(?)
        ORDER BY length(name) ASC, name ASC
        LIMIT 6
        """,
        (f"%{stripped_sup}%",),
    )
    if fuzzy:
        target_name = str(fuzzy[0]["name"])
        siblings = db.query_all(
            "SELECT * FROM gems WHERE name = ? AND is_live_poe2 = 1",
            (target_name,),
        )
        return merge_gem_rows(db, siblings or fuzzy, resolved_from=q)

    raise LookupError(f"No live PoE2 {POE2_PATCH} gem found matching '{name_or_id}'.")


def top_affixes_for_slug(
    db: GamedataDB,
    slug: str | None,
    ilvl: int,
    side: str,
    limit: int = 10,
) -> list[TopAffixSummary]:
    if not slug:
        return []
    rows = db.query_all(
        """
        SELECT mod_id, mod_type, family_id, affix_side, affix_name,
               display_tier, required_level, weight, stat_text
        FROM mod_tiers
        WHERE base_group_slug = ?
          AND source_pool = 'normal'
          AND affix_side = ?
          AND display_tier = 1
          AND required_level <= ?
        ORDER BY required_level DESC, weight ASC, mod_type ASC
        """,
        (slug, side, ilvl),
    )
    if not rows:
        # Fallback for low-ilvl queries where T1 requires a higher ilvl
        all_eligible = db.query_all(
            """
            SELECT mod_id, mod_type, family_id, affix_side, affix_name,
                   display_tier, required_level, weight, stat_text
            FROM mod_tiers
            WHERE base_group_slug = ?
              AND source_pool = 'normal'
              AND affix_side = ?
              AND required_level <= ?
            ORDER BY display_tier ASC, required_level DESC, weight ASC
            """,
            (slug, side, ilvl),
        )
        seen_types: set[str] = set()
        deduped: list[sqlite3.Row] = []
        for r in all_eligible:
            mt = str(r["mod_type"])
            if mt not in seen_types:
                seen_types.add(mt)
                deduped.append(r)
        rows = deduped

    return [
        TopAffixSummary(
            mod_id=str(r["mod_id"]),
            mod_type=str(r["mod_type"]),
            family_id=str(r["family_id"]),
            affix_side=str(r["affix_side"]),
            affix_name=str(r["affix_name"]),
            display_tier=int(r["display_tier"]),
            required_level=int(r["required_level"]),
            weight=int(r["weight"]),
            stat_text=str(r["stat_text"]),
        )
        for r in rows[:limit]
    ]


def top_live_bases_for_slug(db: GamedataDB, slug: str, limit: int = 6) -> list[str]:
    rows = db.query_all(
        """
        SELECT DISTINCT name, drop_level FROM base_items
        WHERE poe2db_slug = ?
          AND is_live_poe2 = 1
          AND name NOT LIKE 'Runeforged %'
          AND name NOT LIKE 'Runemastered %'
        ORDER BY drop_level DESC, name ASC
        LIMIT ?
        """,
        (slug, limit),
    )
    return [str(r["name"]) for r in rows]


def infer_slug_from_name(name: str) -> tuple[str, str | None]:
    low = name.lower().strip()
    if low in POE1_BASE_TRAP_MAP:
        ic, slug, _note = POE1_BASE_TRAP_MAP[low]
        return ic, slug
    for noun, ic, slug in BASE_NOUN_SLUG_HINTS:
        if re.search(rf"\b{re.escape(noun)}\b", low):
            return ic, slug
    return "Unknown", None


def row_to_base_inspection(
    db: GamedataDB,
    row: sqlite3.Row,
    *,
    ilvl: int,
    matching_bases: list[str] | None = None,
    warning: str | None = None,
) -> BaseItemInspection:
    slug = str(row["poe2db_slug"]) if row["poe2db_slug"] else None
    return BaseItemInspection(
        id=str(row["id"]),
        name=str(row["name"]),
        item_class=str(row["item_class"]),
        poe2db_slug=slug,
        drop_level=int(row["drop_level"]),
        max_prefixes=int(row["max_prefixes"]),
        max_suffixes=int(row["max_suffixes"]),
        tags=json.loads(row["tags_json"]),
        implicits=json.loads(row["implicits_json"]),
        properties=json.loads(row["properties_json"]),
        is_live_poe2=bool(row["is_live_poe2"]),
        found=True,
        ilvl=ilvl,
        warning=warning,
        matching_bases=matching_bases or [],
        top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
        top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
    )


def inspect_base_item(db: GamedataDB, name_or_slug: str, ilvl: int = 82) -> BaseItemInspection:
    q = translate_zh_query(name_or_slug.strip())
    if not q:
        raise LookupError("Base item name or poe2db_slug cannot be empty.")

    stale_match = STALE_BASE_PREFIX_RE.match(q)
    if stale_match:
        stale_prefix = stale_match.group(1)
        stripped = stale_match.group(2).strip()
        base_row = db.query_one(
            """
            SELECT * FROM base_items
            WHERE lower(name) = lower(?)
            ORDER BY is_live_poe2 DESC, drop_level DESC
            LIMIT 1
            """,
            (stripped,),
        )
        if base_row is not None:
            ic = str(base_row["item_class"])
            slug = str(base_row["poe2db_slug"]) if base_row["poe2db_slug"] else None
        else:
            ic, slug = infer_slug_from_name(stripped)

        suggestions: list[str] = []
        if stripped.lower() == "dualstring bow":
            suggestions.append("Gemini Bow")
        if slug:
            for cand in top_live_bases_for_slug(db, slug, limit=6):
                if cand not in suggestions:
                    suggestions.append(cand)
        if base_row is not None and bool(base_row["is_live_poe2"]):
            bname = str(base_row["name"])
            if bname not in suggestions:
                suggestions.append(bname)

        sug_text = ", ".join(suggestions[:5]) if suggestions else "query live base_items"
        warn = (
            f"STALE 0.1 BASE TRAP: PoE2 removed '{stale_prefix.title()} ' prefixes from "
            f"endgame bases after Patch 0.1 ('{q}' does not exist in Patch {POE2_PATCH}). "
            f"Suggested live PoE2 {POE2_PATCH} {ic} bases: {sug_text}."
        )
        return BaseItemInspection(
            id=f"stale_0_1_prefix:{re.sub(r'[^a-z0-9]+', '_', q.lower()).strip('_')}",
            name=q,
            item_class=ic,
            poe2db_slug=slug,
            drop_level=int(base_row["drop_level"]) if base_row is not None else 1,
            is_live_poe2=False,
            found=False,
            ilvl=ilvl,
            is_stale_prefix_trap=True,
            warning=warn,
            suggested_bases=suggestions[:6],
            top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
            top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
        )

    exact_row = db.query_one(
        """
        SELECT * FROM base_items
        WHERE lower(name) = lower(?) OR lower(id) = lower(?)
        ORDER BY is_live_poe2 DESC, drop_level DESC
        LIMIT 1
        """,
        (q, q),
    )
    if exact_row is not None:
        removed_lever = db.query_one(
            "SELECT is_active_drop_in_patch FROM crafting_levers "
            "WHERE lower(name) = lower(?) AND is_active_drop_in_patch = 0",
            (q,),
        )
        warn = None
        is_live_override = bool(exact_row["is_live_poe2"]) and removed_lever is None
        if removed_lever is not None:
            warn = (
                f"REMOVED/LEGACY LEVER: '{exact_row['name']}' was removed from active "
                f"drop pools in PoE2 {POE2_PATCH} (legacy Standard copies only)."
            )
        elif not is_live_override:
            warn = (
                f"'{exact_row['name']}' exists in client files but is NOT live on "
                f"PoE2 {POE2_PATCH} trade."
            )
        res = row_to_base_inspection(db, exact_row, ilvl=ilvl, warning=warn)
        res.is_live_poe2 = is_live_override
        return res

    slug_rows = db.query_all(
        """
        SELECT * FROM base_items
        WHERE (lower(poe2db_slug) = lower(?) OR lower(item_class) = lower(?))
          AND is_live_poe2 = 1
        ORDER BY
          (name LIKE 'Runeforged %' OR name LIKE 'Runemastered %') ASC,
          drop_level DESC,
          name ASC
        LIMIT 10
        """,
        (q.replace(" ", "_"), q),
    )
    if slug_rows:
        matching = list(dict.fromkeys(str(r["name"]) for r in slug_rows))
        return row_to_base_inspection(
            db,
            slug_rows[0],
            ilvl=ilvl,
            matching_bases=matching[:8],
        )

    q_low = q.lower()
    if q_low in POE1_BASE_TRAP_MAP:
        ic, slug, poe1_note = POE1_BASE_TRAP_MAP[q_low]
        suggestions = top_live_bases_for_slug(db, slug, limit=6)
        sug_text = ", ".join(suggestions[:5])
        return BaseItemInspection(
            id=f"poe1_invalid:{re.sub(r'[^a-z0-9]+', '_', q_low).strip('_')}",
            name=q,
            item_class=ic,
            poe2db_slug=slug,
            drop_level=1,
            is_live_poe2=False,
            found=False,
            ilvl=ilvl,
            is_poe1_base_trap=True,
            warning=(
                f"POE1 BASE TRAP: '{q}' ({poe1_note}) does NOT exist in Path of Exile 2 "
                f"Patch {POE2_PATCH}. Real live PoE2 {ic} endgame bases: {sug_text}."
            ),
            suggested_bases=suggestions,
            top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
            top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
        )

    sub_row = db.query_one(
        """
        SELECT * FROM base_items
        WHERE is_live_poe2 = 1 AND lower(name) LIKE lower(?)
        ORDER BY
          (name LIKE 'Runeforged %' OR name LIKE 'Runemastered %') ASC,
          drop_level DESC,
          length(name) ASC
        LIMIT 1
        """,
        (f"%{q}%",),
    )
    if sub_row is not None:
        return row_to_base_inspection(db, sub_row, ilvl=ilvl)

    ic, slug = infer_slug_from_name(q)
    suggestions = top_live_bases_for_slug(db, slug, limit=6) if slug else []
    sug_clause = (
        f" Suggested live PoE2 {POE2_PATCH} {ic} bases: {', '.join(suggestions[:5])}."
        if suggestions
        else ""
    )
    return BaseItemInspection(
        id=f"unknown_base:{re.sub(r'[^a-z0-9]+', '_', q_low).strip('_')}",
        name=q,
        item_class=ic,
        poe2db_slug=slug,
        drop_level=1,
        is_live_poe2=False,
        found=False,
        ilvl=ilvl,
        is_poe1_base_trap=slug is not None,
        warning=(f"'{q}' is not a valid Path of Exile 2 Patch {POE2_PATCH} base item.{sug_clause}"),
        suggested_bases=suggestions,
        top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
        top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
    )


def inspect_unique(db: GamedataDB, name: str) -> UniqueInspection:
    q = translate_zh_query(name.strip())
    if not q:
        raise LookupError("Unique item name cannot be empty.")

    q_norm = q.replace("\u2019", "'")
    row = db.query_one(
        """
        SELECT * FROM uniques
        WHERE lower(name) = lower(?) OR lower(id) = lower(?)
        ORDER BY is_live_poe2 DESC
        LIMIT 1
        """,
        (q_norm, q_norm),
    )
    if row is None:
        row = db.query_one(
            """
            SELECT * FROM uniques
            WHERE lower(name) LIKE lower(?)
            ORDER BY is_live_poe2 DESC, length(name) ASC, name ASC
            LIMIT 1
            """,
            (f"%{q_norm}%",),
        )
    if row is None:
        fts_expr = sanitize_fts5_query(q_norm, operator="AND")
        if fts_expr:
            q_tokens = [
                t.lower()
                for t in extract_query_tokens(q_norm)
                if t.lower() not in FTS_STOPWORDS and len(t) >= 3
            ]
            hits = db.query_all(
                """
                SELECT doc_id, title FROM knowledge_fts
                WHERE knowledge_fts MATCH ? AND doc_type = 'unique'
                ORDER BY bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.0, 1.0) ASC
                LIMIT 5
                """,
                (f"title : ({fts_expr})",),
            )
            for hit in hits:
                title_low = str(hit["title"]).lower()
                if not q_tokens or all(tok in title_low for tok in q_tokens):
                    row = db.query_one(
                        "SELECT * FROM uniques WHERE id = ?",
                        (hit["doc_id"],),
                    )
                    if row is not None:
                        break

    if row is None:
        raise LookupError(f"No PoE2 {POE2_PATCH} unique item found matching '{name}'.")

    base_type = str(row["base_type"])
    base_row = db.query_one(
        "SELECT item_class, is_live_poe2 FROM base_items WHERE lower(name) = lower(?) LIMIT 1",
        (base_type,),
    )
    item_class = str(base_row["item_class"]) if base_row is not None else str(row["slot_category"])
    explicits, has_variants = _clean_unique_lines(json.loads(row["explicits_json"]))
    implicits = json.loads(row["implicits_json"])

    return UniqueInspection(
        id=str(row["id"]),
        name=str(row["name"]),
        base_type=base_type,
        item_class=item_class,
        slot_category=str(row["slot_category"]),
        req_level=int(row["req_level"]) if row["req_level"] is not None else None,
        implicits=implicits,
        explicits=explicits,
        is_live_poe2=bool(row["is_live_poe2"]),
        has_variants=has_variants,
    )


def row_to_augment(row: sqlite3.Row) -> AugmentSummary:
    cols = set(row.keys())
    bound = bool(row["is_socket_bound"])
    limit_id = str(row["limit_id"]) if ("limit_id" in cols and row["limit_id"]) else None
    is_ancient = (
        bool(row["is_ancient_augment"])
        if "is_ancient_augment" in cols
        else (limit_id == "AncientAugment")
    )
    socket_rules = (
        json.loads(row["socket_rules_json"])
        if ("socket_rules_json" in cols and row["socket_rules_json"])
        else {}
    )
    return AugmentSummary(
        id=str(row["id"]),
        name=str(row["name"]),
        augment_type=str(row["augment_type"]),
        required_level=int(row["required_level"]),
        limit_count=int(row["limit_count"]) if row["limit_count"] is not None else None,
        limit_id=limit_id,
        is_ancient_augment=is_ancient,
        is_socket_bound=bound,
        can_overwrite_in_socket=not bound,
        socket_rules=socket_rules,
        slot_effects=json.loads(row["slot_effects_json"]),
        shaman_bonded_effects=json.loads(row["bonded_effects_json"]),
        description=str(row["description"]),
        is_live_poe2=bool(row["is_live_poe2"]),
    )


def inspect_augment(db: GamedataDB, query: str, limit: int = 8) -> list[AugmentSummary]:
    raw_q = query.strip()
    q = translate_zh_query(raw_q)
    if not q or limit <= 0:
        return []

    q_norm = q.replace("\u2019", "'")
    q_low = q_norm.lower()

    if q_low in (
        "ancient",
        "ancient augment",
        "ancient augments",
        "ancientaugment",
        "limit: 1 ancient",
    ) or raw_q in ("远古增幅", "遠古增幅", "远古增幅器", "遠古增幅器"):
        rows = db.query_all(
            """
            SELECT * FROM augments
            WHERE is_ancient_augment = 1 AND is_live_poe2 = 1
            ORDER BY augment_type ASC, name ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_augment(r) for r in rows]

    if q_low in ("shaman", "bonded", "shaman bonded"):
        rows = db.query_all(
            """
            SELECT * FROM augments
            WHERE bonded_effects_json != '{}' AND is_live_poe2 = 1
            ORDER BY augment_type ASC, required_level DESC, name ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_augment(r) for r in rows]

    if q_low in ("socket-bound", "socket bound", "socket_bound"):
        rows = db.query_all(
            """
            SELECT * FROM augments
            WHERE is_socket_bound = 1
            ORDER BY required_level DESC, name ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_augment(r) for r in rows]

    scored_ids: dict[str, float] = {}
    name_rows = db.query_all(
        """
        SELECT id, name, augment_type FROM augments
        WHERE is_live_poe2 = 1
          AND name NOT LIKE '[DNT%'
          AND (
            lower(name) = lower(?)
            OR lower(name) LIKE lower(?)
            OR lower(augment_type) = lower(?)
          )
        ORDER BY length(name) ASC
        LIMIT ?
        """,
        (q_norm, f"%{q_norm}%", q_norm.rstrip("s"), max(limit * 2, 16)),
    )
    for r in name_rows:
        aid = str(r["id"])
        n_low = str(r["name"]).lower()
        pts = 50.0 if n_low == q_low else (25.0 if n_low.startswith(q_low) else 15.0)
        scored_ids[aid] = pts

    for op, bonus in (("AND", 12.0), ("OR", 4.0)):
        expr = sanitize_fts5_query(q_norm, operator=op)
        if not expr or (op == "OR" and len(scored_ids) >= limit):
            continue
        hits = db.query_all(
            """
            SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.0, 1.0) AS rscore
            FROM knowledge_fts
            WHERE knowledge_fts MATCH ? AND doc_type = 'augment'
            ORDER BY rscore ASC
            LIMIT ?
            """,
            (expr, max(limit * 2, 16)),
        )
        for h in hits:
            aid = str(h["doc_id"])
            pts = max(0.5, -float(h["rscore"])) + bonus
            if pts > scored_ids.get(aid, 0.0):
                scored_ids[aid] = pts

    ordered_ids = sorted(scored_ids.keys(), key=lambda k: -scored_ids[k])
    results: list[AugmentSummary] = []
    for aid in ordered_ids:
        row = db.query_one(
            "SELECT * FROM augments WHERE id = ? AND is_live_poe2 = 1 AND name NOT LIKE '[DNT%'",
            (aid,),
        )
        if row is not None:
            results.append(row_to_augment(row))
            if len(results) >= limit:
                break
    return results


def row_to_runeforge(db: GamedataDB, row: sqlite3.Row) -> RuneforgeRecipeSummary:
    inp = json.loads(row["inputs_json"])
    source_base = inp.get("source_base")
    rune_seq = [int(x) for x in (inp.get("rune_sequence_ids") or [])]
    target_mid = inp.get("target_metadata_id")

    implicits: list[str] = []
    props: dict[str, Any] = {}
    if target_mid:
        brow = db.query_one(
            "SELECT implicits_json, properties_json FROM base_items WHERE id = ?",
            (target_mid,),
        )
        if brow is not None:
            implicits = json.loads(brow["implicits_json"])
            props = json.loads(brow["properties_json"])

    return RuneforgeRecipeSummary(
        recipe_id=str(row["recipe_id"]),
        category=str(row["category"]),
        output_item=str(row["output_item"]),
        source_base=source_base,
        rune_sequence_ids=rune_seq,
        result_implicits=implicits,
        result_properties=props,
    )


def search_runeforge(db: GamedataDB, query: str, limit: int = 12) -> list[RuneforgeRecipeSummary]:
    q = translate_zh_query(query.strip())
    if not q or limit <= 0:
        return []

    q_low = q.lower()
    if q_low in ("remnant", "remnants", "kalguuran", "kalguuran remnant"):
        rows = db.query_all(
            """
            SELECT * FROM runeforge_recipes
            WHERE category = 'kalguuran_remnant_recipe'
            ORDER BY output_item ASC, recipe_id ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_runeforge(db, r) for r in rows]

    if q_low in ("verisium", "anvil", "verisium anvil", "runeforged", "runemastered"):
        like_pat = f"{q_low.title()}%" if q_low in ("runeforged", "runemastered") else "%"
        rows = db.query_all(
            """
            SELECT * FROM runeforge_recipes
            WHERE category = 'verisium_base_transform' AND output_item LIKE ?
            ORDER BY output_item ASC, recipe_id ASC
            LIMIT ?
            """,
            (like_pat, limit),
        )
        return [row_to_runeforge(db, r) for r in rows]

    cleaned_tokens = [
        t.lower()
        for t in extract_query_tokens(q)
        if t.lower() not in {"alloy", "remnant", "verisium", "anvil", "recipe", "recipes"}
        and t.lower() not in FTS_STOPWORDS
    ]
    probe_terms = cleaned_tokens or [t.lower() for t in extract_query_tokens(q)]
    if not probe_terms:
        return []

    clauses = " AND ".join(
        "(lower(output_item) LIKE ? OR lower(inputs_json) LIKE ? OR lower(category) LIKE ?)"
        for _ in probe_terms[:4]
    )
    params: list[Any] = []
    for term in probe_terms[:4]:
        pat = f"%{term}%"
        params.extend([pat, pat, pat])

    rows = db.query_all(
        f"""
        SELECT * FROM runeforge_recipes
        WHERE {clauses}
        ORDER BY
          CASE WHEN lower(output_item) = ? THEN 0
               WHEN lower(output_item) LIKE ? THEN 1
               ELSE 2 END,
          output_item ASC,
          recipe_id ASC
        LIMIT ?
        """,
        [*params, probe_terms[0], f"{probe_terms[0]}%", limit],
    )
    return [row_to_runeforge(db, r) for r in rows]


def _row_to_companion(row: sqlite3.Row) -> CompanionSummary:
    cat = str(row["monster_category"] or "")
    return CompanionSummary(
        id=str(row["id"]),
        name=str(row["name"]),
        monster_category=cat,
        is_tameable_beast=(cat.lower() == "beast"),
        spectre_spirit=int(row["spectre_spirit"]) if row["spectre_spirit"] is not None else None,
        companion_spirit_pct=(
            float(row["companion_spirit_pct"])
            if row["companion_spirit_pct"] is not None
            else None
        ),
        life_mult=float(row["life_mult"] or 1.0),
        damage_mult=float(row["damage_mult"] or 1.0),
        attack_time=float(row["attack_time"] or 1.5),
        move_speed=int(row["move_speed"] or 0),
        resists=json.loads(row["resists_json"]) if row["resists_json"] else {},
        spawn_locations=json.loads(row["spawn_locations_json"])
        if row["spawn_locations_json"]
        else [],
        monster_tags=json.loads(row["monster_tags_json"]) if row["monster_tags_json"] else [],
        skills=json.loads(row["skills_json"]) if row["skills_json"] else [],
    )


def inspect_companion(
    db: GamedataDB,
    query: str | None = None,
    *,
    tameable: bool = False,
    category: str | None = None,
    max_spirit: int | None = None,
    max_spirit_pct: float | None = None,
    limit: int = 15,
) -> CompanionSearchReport:
    """Search PoE2 0.5.5 Spectres & Tame Beast companions from verified SQLite gamedata."""
    total_row = db.query_one("SELECT COUNT(*) AS c FROM spectres")
    beasts_row = db.query_one(
        "SELECT COUNT(*) AS c FROM spectres WHERE lower(monster_category) = 'beast'"
    )
    total_catalog = int(total_row["c"]) if total_row is not None else 0
    total_beasts = int(beasts_row["c"]) if beasts_row is not None else 0

    clean_q = translate_zh_query(query.strip()) if (query and query.strip()) else None
    clean_cat = category.strip() if (category and category.strip()) else None

    if limit <= 0:
        return CompanionSearchReport(
            patch=POE2_PATCH,
            query=clean_q,
            tameable_only=tameable,
            category=clean_cat,
            total_catalog=total_catalog,
            total_tameable_beasts=total_beasts,
            matched_count=0,
            count=0,
            companions=[],
        )

    where_clauses: list[str] = []
    params: list[Any] = []
    if tameable:
        where_clauses.append("lower(monster_category) = 'beast'")
    elif clean_cat:
        where_clauses.append("lower(monster_category) = lower(?)")
        params.append(clean_cat)
    if max_spirit is not None:
        where_clauses.append("spectre_spirit IS NOT NULL AND spectre_spirit <= ?")
        params.append(int(max_spirit))
    if max_spirit_pct is not None:
        where_clauses.append("companion_spirit_pct IS NOT NULL AND companion_spirit_pct <= ?")
        params.append(float(max_spirit_pct))

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    rows = db.query_all(f"SELECT * FROM spectres {where_sql}", params)

    scored: list[tuple[float, CompanionSummary]] = []
    if clean_q:
        q_low = clean_q.lower()
        q_tokens = [
            t.lower() for t in extract_query_tokens(clean_q) if t.lower() not in FTS_STOPWORDS
        ]
        if not q_tokens:
            q_tokens = [q_low]
        for r in rows:
            name_low = str(r["name"] or "").lower()
            cat_low = str(r["monster_category"] or "").lower()
            loc_low = str(r["spawn_locations_json"] or "").lower()
            tags_low = str(r["monster_tags_json"] or "").lower()
            skills_low = str(r["skills_json"] or "").lower()
            id_low = str(r["id"] or "").lower()
            hay = f"{name_low} {cat_low} {loc_low} {tags_low} {skills_low} {id_low}"
            if not all(tok in hay for tok in q_tokens):
                continue
            pts = 0.0
            if name_low == q_low:
                pts += 100.0
            elif name_low.startswith(q_low):
                pts += 65.0
            elif q_low in name_low:
                pts += 45.0
            if all(tok in name_low for tok in q_tokens):
                pts += 30.0
            if any(tok in loc_low for tok in q_tokens):
                pts += 18.0
            if any(tok in tags_low or tok in skills_low for tok in q_tokens):
                pts += 12.0
            comp = _row_to_companion(r)
            if comp.spawn_locations:
                pts += 5.0
            pts += comp.damage_mult * 2.0 + comp.life_mult
            scored.append((pts, comp))
        scored.sort(
            key=lambda x: (
                -x[0],
                -(1 if x[1].spawn_locations else 0),
                x[1].companion_spirit_pct or 999.0,
                x[1].name,
            )
        )
    else:
        for r in rows:
            comp = _row_to_companion(r)
            # Prioritize monsters with known spawn locations, then strong damage/life & efficiency
            has_spawn = 1.0 if comp.spawn_locations else 0.0
            score = has_spawn * 100.0 + comp.damage_mult * 10.0 + comp.life_mult * 4.0
            scored.append((score, comp))
        scored.sort(
            key=lambda x: (
                -x[0],
                x[1].companion_spirit_pct or 999.0,
                x[1].spectre_spirit or 999,
                x[1].name,
            )
        )

    matched_count = len(scored)
    top_companions = [comp for _sc, comp in scored[:limit]]

    tame_row = db.query_one(
        "SELECT description FROM gems "
        "WHERE lower(name) = 'tame beast' AND description IS NOT NULL LIMIT 1"
    )
    tame_rule = (
        str(tame_row["description"])
        if tame_row is not None and tame_row["description"]
        else CompanionSearchReport.model_fields["tame_beast_rule"].default
    )

    return CompanionSearchReport(
        patch=POE2_PATCH,
        query=clean_q,
        tameable_only=tameable,
        category=clean_cat,
        total_catalog=total_catalog,
        total_tameable_beasts=total_beasts,
        matched_count=matched_count,
        count=len(top_companions),
        companions=top_companions,
        tame_beast_rule=tame_rule,
    )
