# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 mechanics facts engine, PoE1-trap warnings, and FTS5 search helpers."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import Field

from poe2brain.config import POE2_PATCH, get_pob2_dir
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.zh_aliases import translate_zh_query
from poe2brain.models.common import Poe2Model
from poe2brain.models.knowledge import (
    MechanicFact,
    MechanicVerificationItem,
    MechanicVerificationReport,
    MechanicVerifyStatus,
)

POSSESSIVE_RE = re.compile(r"['\u2019]s\b", re.IGNORECASE)
TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
PLUS_LEVEL_RE = re.compile(r"\+\s*(\d+)")
STALE_BASE_PREFIX_RE = re.compile(r"^(expert|advanced)\s+(.+)$", re.IGNORECASE)
ROMAN_SUFFIX_RE = re.compile(r"\s+(I|II|III|IV|V)$")

POB_UNIQUE_META_PREFIXES: tuple[str, ...] = (
    "Has Alt Variant",
    "Selected Variant",
    "Selected Alt Variant",
    "Allow Duplicate Variants",
    "League:",
    "Source:",
    "LevelReq:",
    "Implicits:",
)

FTS_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "be",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "how",
        "does",
        "do",
        "what",
        "why",
        "can",
        "poe",
        "poe1",
        "poe2",
        "work",
        "works",
    }
)

SPELLING_SYNONYMS: dict[str, str] = {
    "armor": "armour",
    "armour": "armor",
    "defense": "defence",
    "defence": "defense",
    "defenses": "defences",
    "defences": "defenses",
    "homogenizing": "homogenising",
    "homogenising": "homogenizing",
    "homogenize": "homogenise",
    "homogenise": "homogenize",
    "crystallization": "crystallisation",
    "crystallisation": "crystallization",
    "catalyzing": "catalysing",
    "catalysing": "catalyzing",
    "scepter": "sceptre",
    "sceptre": "scepter",
    "scepters": "sceptres",
    "sceptres": "scepters",
    "jeweler": "jeweller",
    "jeweller": "jeweler",
    "jewelers": "jewellers",
    "jewellers": "jewelers",
    "color": "colour",
    "colour": "color",
}

TOPIC_ABBREVIATIONS: dict[str, str] = {
    "ci": "Chaos Inoculation",
    "eb": "Eldritch Battery",
    "mom": "Mind Over Matter",
    "aof": "Avatar of Fire",
    "es": "Energy Shield",
    "coc": "Cast on Critical meta energy",
    "6l": "uncut gems jewellers sockets",
    "6-link": "uncut gems jewellers sockets",
    "six-link": "uncut gems jewellers sockets",
}

MECHANIC_HINT_TERMS: frozenset[str] = frozenset(
    {
        "cap",
        "formula",
        "convert",
        "conversion",
        "extra",
        "double",
        "dipping",
        "quality",
        "block",
        "deflect",
        "deflection",
        "evasion",
        "armour",
        "armor",
        "chaos",
        "bleed",
        "bleeding",
        "poison",
        "es",
        "grim",
        "feast",
        "support",
        "lineage",
        "spirit",
        "meta",
        "energy",
        "homogenising",
        "homogenizing",
        "recombinator",
        "recombinators",
        "recombination",
        "scour",
        "scouring",
        "alteration",
        "bench",
        "tier",
        "omen",
        "omens",
        "desecrate",
        "desecration",
        "revive",
        "revives",
        "waystone",
        "tablet",
        "tablets",
        "inoculation",
        "eldritch",
        "avatar",
        "glancing",
        "ignite",
        "flammability",
        "stun",
        "cull",
        "culling",
        "leech",
        "charm",
        "charms",
        "flask",
        "flasks",
        "sanctification",
        "whittling",
        "fracture",
        "fracturing",
        "rule",
        "mechanic",
        "mechanics",
        "trap",
        "bypass",
    }
)

CATEGORY_DOC_TYPE_ALIASES: dict[str, str] = {
    "mechanic": "mechanic_fact",
    "mechanics": "mechanic_fact",
    "mechanic_fact": "mechanic_fact",
    "mechanics_facts": "mechanic_fact",
    "rule": "mechanic_fact",
    "rules": "mechanic_fact",
    "keyword": "keyword",
    "keywords": "keyword",
    "gem": "gem",
    "gems": "gem",
    "unique": "unique",
    "uniques": "unique",
    "base": "base_item",
    "bases": "base_item",
    "base_item": "base_item",
    "base_items": "base_item",
    "augment": "augment",
    "augments": "augment",
    "socketable": "augment",
    "crafting_lever": "crafting_lever",
    "crafting_levers": "crafting_lever",
    "lever": "crafting_lever",
    "levers": "crafting_lever",
    "runeforge": "runeforge_recipe",
    "runeforging": "runeforge_recipe",
    "runeforge_recipe": "runeforge_recipe",
    "runeforge_recipes": "runeforge_recipe",
    "ascendancy": "ascendancy",
    "ascendancies": "ascendancy",
    "class": "class",
    "classes": "class",
    "companion": "spectre",
    "companions": "spectre",
    "spectre": "spectre",
    "spectres": "spectre",
    "beast": "spectre",
    "beasts": "spectre",
    "tameable": "spectre",
}

POE1_BASE_TRAP_MAP: dict[str, tuple[str, str, str]] = {
    "vaal regalia": ("Body Armour", "Body_Armours_int", "PoE1 Intelligence ES Body Armour"),
    "widowsilk robe": ("Body Armour", "Body_Armours_int", "PoE1 Intelligence ES Body Armour"),
    "regalia": ("Body Armour", "Body_Armours_int", "PoE1 Intelligence ES Body Armour"),
    "astral plate": ("Body Armour", "Body_Armours_str", "PoE1 Strength Body Armour"),
    "glorious plate": ("Body Armour", "Body_Armours_str", "PoE1 Strength Body Armour"),
    "royal plate": ("Body Armour", "Body_Armours_str", "PoE1 Strength Body Armour"),
    "assassin's garb": ("Body Armour", "Body_Armours_dex", "PoE1 Dexterity Body Armour"),
    "zodiac leather": ("Body Armour", "Body_Armours_dex", "PoE1 Dexterity Body Armour"),
    "sadist garb": ("Body Armour", "Body_Armours_dex_int", "PoE1 Dex/Int Body Armour"),
    "carnal armour": ("Body Armour", "Body_Armours_dex_int", "PoE1 Dex/Int Body Armour"),
    "necrotic armour": ("Body Armour", "Body_Armours_dex_int", "PoE1 Dex/Int Body Armour"),
    "saintly chainmail": ("Body Armour", "Body_Armours_str_int", "PoE1 Str/Int Body Armour"),
    "sacred chainmail": ("Body Armour", "Body_Armours_str_int", "PoE1 Str/Int Body Armour"),
    "triumphant lamellar": ("Body Armour", "Body_Armours_str_dex", "PoE1 Str/Dex Body Armour"),
    "full dragonscale": ("Body Armour", "Body_Armours_str_dex", "PoE1 Str/Dex Body Armour"),
    "sacrificial garb": ("Body Armour", "Body_Armours_str_dex_int", "PoE1 Atziri Body Armour"),
    "hubris circlet": ("Helmet", "Helmets_int", "PoE1 Intelligence ES Helmet"),
    "lich's circlet": ("Helmet", "Helmets_int", "PoE1 Intelligence ES Helmet"),
    "bone helmet": ("Helmet", "Helmets_str_int", "PoE1 Minion Helmet"),
    "royal burgonet": ("Helmet", "Helmets_str", "PoE1 Strength Helmet"),
    "eternal burgonet": ("Helmet", "Helmets_str", "PoE1 Strength Helmet"),
    "lion pelt": ("Helmet", "Helmets_dex", "PoE1 Dexterity Helmet"),
    "deicide mask": ("Helmet", "Helmets_dex_int", "PoE1 Dex/Int Helmet"),
    "nightmare bascinet": ("Helmet", "Helmets_str_dex", "PoE1 Str/Dex Helmet"),
    "sorcerer boots": ("Boots", "Boots_int", "PoE1 Intelligence ES Boots"),
    "warlock boots": ("Boots", "Boots_int", "PoE1 Intelligence ES Boots"),
    "titan greaves": ("Boots", "Boots_str", "PoE1 Strength Boots"),
    "slink boots": ("Boots", "Boots_dex", "PoE1 Dexterity Boots"),
    "two-toned boots": ("Boots", "Boots_str_int", "PoE1 Atlas Hybrid Boots"),
    "fugitive boots": ("Boots", "Boots_dex_int", "PoE1 Atlas Boots"),
    "sorcerer gloves": ("Gloves", "Gloves_int", "PoE1 Intelligence ES Gloves"),
    "fingerless silk gloves": ("Gloves", "Gloves_int", "PoE1 Spell Damage Gloves"),
    "apothecary's gloves": ("Gloves", "Gloves_str_int", "PoE1 Atlas Gloves"),
    "spiked gloves": ("Gloves", "Gloves_str", "PoE1 Melee Damage Gloves"),
    "titan gauntlets": ("Gloves", "Gloves_str", "PoE1 Strength Gloves"),
    "gripped gloves": ("Gloves", "Gloves_dex", "PoE1 Projectile Gloves"),
    "slink gloves": ("Gloves", "Gloves_dex", "PoE1 Dexterity Gloves"),
    "titanium spirit shield": (
        "Focus",
        "Foci",
        "PoE1 Caster ES Offhand (Foci replace Spirit Shields in PoE2)",
    ),
    "harmonic spirit shield": (
        "Focus",
        "Foci",
        "PoE1 Caster ES Offhand (Foci replace Spirit Shields in PoE2)",
    ),
    "archon kite shield": ("Shield", "Shields_str_int", "PoE1 Hybrid Shield"),
    "colossal tower shield": ("Shield", "Shields_str", "PoE1 Tower Shield"),
    "stygian vise": ("Belt", "Belts", "PoE1 Abyss Socket Belt (Belts roll Charm slots in PoE2)"),
    "crystal belt": ("Belt", "Belts", "PoE1 ES Belt"),
    "leather belt": ("Belt", "Belts", "PoE1 Life Belt (see Rawhide Belt / Fine Belt in PoE2)"),
    "vanguard belt": ("Belt", "Belts", "PoE1 Armour/Evasion Belt"),
    "imbued wand": ("Wand", "Wands", "PoE1 Attack/Caster Wand (PoE2 Wands are pure caster bases)"),
    "prophecy wand": ("Wand", "Wands", "PoE1 Caster Wand"),
    "opal wand": ("Wand", "Wands", "PoE1 Caster Wand"),
    "profane wand": ("Wand", "Wands", "PoE1 Cast Speed Wand"),
    "convoking wand": (
        "Wand",
        "Wands",
        "PoE1 Minion Wand (Minion skills live on Sceptres in PoE2)",
    ),
    "tornado wand": ("Wand", "Wands", "PoE1 Wand"),
    "spine bow": ("Bow", "Bows", "PoE1 Bow"),
    "thicket bow": ("Bow", "Bows", "PoE1 Attack Speed Bow"),
    "imperial bow": ("Bow", "Bows", "PoE1 Elemental Bow"),
    "harbinger bow": ("Bow", "Bows", "PoE1 Crit Bow"),
    "opal ring": ("Ring", "Rings", "PoE1 Elemental Ring"),
    "vermilion ring": ("Ring", "Rings", "PoE1 Life Ring"),
    "cerulean ring": ("Ring", "Rings", "PoE1 Mana Ring"),
    "iolite ring": ("Ring", "Rings", "PoE1 Chaos Damage Ring"),
    "bone ring": ("Ring", "Rings", "PoE1 Minion Ring"),
    "marble amulet": ("Amulet", "Amulets", "PoE1 Life Regen Amulet"),
    "blue pearl amulet": ("Amulet", "Amulets", "PoE1 Mana Regen Amulet"),
    "onyx amulet": ("Amulet", "Amulets", "PoE1 All-Attributes Amulet (Stellar Amulet in PoE2)"),
    "turquoise amulet": ("Amulet", "Amulets", "PoE1 Dex/Int Amulet"),
    "citrine amulet": ("Amulet", "Amulets", "PoE1 Str/Dex Amulet"),
    "agate amulet": ("Amulet", "Amulets", "PoE1 Str/Int Amulet"),
    "broadhead arrow quiver": ("Quiver", "Quivers", "PoE1 Quiver"),
    "feathered arrow quiver": ("Quiver", "Quivers", "PoE1 Quiver"),
    "vile arrow quiver": ("Quiver", "Quivers", "PoE1 Quiver"),
    "gemini claw": ("Claw", "Claws", "PoE1 Claw"),
    "imperial claw": ("Claw", "Claws", "PoE1 Claw"),
    "jewelled foil": ("One Hand Sword", "One_Hand_Swords", "PoE1 Thrusting Sword"),
    "vaalin axe": ("Two Hand Axe", "Two_Hand_Axes", "PoE1 Axe"),
    "vaal axe": ("Two Hand Axe", "Two_Hand_Axes", "PoE1 Two Hand Axe"),
    "despot axe": ("Two Hand Axe", "Two_Hand_Axes", "PoE1 Two Hand Axe"),
}

BASE_NOUN_SLUG_HINTS: tuple[tuple[str, str, str], ...] = (
    ("quarterstaff", "Warstaff", "Quarterstaves"),
    ("warstaff", "Warstaff", "Quarterstaves"),
    ("crossbow", "Crossbow", "Crossbows"),
    ("greathammer", "Two Hand Mace", "Two_Hand_Maces"),
    ("greatclub", "Two Hand Mace", "Two_Hand_Maces"),
    ("maul", "Two Hand Mace", "Two_Hand_Maces"),
    ("sledge", "Two Hand Mace", "Two_Hand_Maces"),
    ("hammer", "One Hand Mace", "One_Hand_Maces"),
    ("mace", "One Hand Mace", "One_Hand_Maces"),
    ("club", "One Hand Mace", "One_Hand_Maces"),
    ("sceptre", "Sceptre", "Sceptres"),
    ("scepter", "Sceptre", "Sceptres"),
    ("talisman", "Talisman", "Talismans"),
    ("spear", "Spear", "Spears"),
    ("flail", "Flail", "Flails"),
    ("wand", "Wand", "Wands"),
    ("staff", "Staff", "Staves"),
    ("bow", "Bow", "Bows"),
    ("quiver", "Quiver", "Quivers"),
    ("focus", "Focus", "Foci"),
    ("buckler", "Buckler", "Bucklers"),
    ("targe", "Shield", "Shields_str_dex"),
    ("crest shield", "Shield", "Shields_str_int"),
    ("tower shield", "Shield", "Shields_str"),
    ("shield", "Shield", "Shields_str"),
    ("raiment", "Body Armour", "Body_Armours_int"),
    ("robe", "Body Armour", "Body_Armours_int"),
    ("regalia", "Body Armour", "Body_Armours_int"),
    ("cuirass", "Body Armour", "Body_Armours_str"),
    ("plate", "Body Armour", "Body_Armours_str"),
    ("coat", "Body Armour", "Body_Armours_dex"),
    ("jacket", "Body Armour", "Body_Armours_dex"),
    ("vest", "Body Armour", "Body_Armours_dex"),
    ("garb", "Body Armour", "Body_Armours_dex_int"),
    ("mantle", "Body Armour", "Body_Armours_str_int"),
    ("chainmail", "Body Armour", "Body_Armours_str_int"),
    ("mail", "Body Armour", "Body_Armours_str_dex"),
    ("tiara", "Helmet", "Helmets_int"),
    ("circlet", "Helmet", "Helmets_int"),
    ("crown", "Helmet", "Helmets_str_int"),
    ("mask", "Helmet", "Helmets_dex_int"),
    ("cap", "Helmet", "Helmets_dex"),
    ("helm", "Helmet", "Helmets_str"),
    ("helmet", "Helmet", "Helmets_str"),
    ("sandals", "Boots", "Boots_int"),
    ("leggings", "Boots", "Boots_str_int"),
    ("shoes", "Boots", "Boots_dex_int"),
    ("sabatons", "Boots", "Boots_str_dex"),
    ("greaves", "Boots", "Boots_str"),
    ("boots", "Boots", "Boots_dex"),
    ("cuffs", "Gloves", "Gloves_str_int"),
    ("wraps", "Gloves", "Gloves_dex_int"),
    ("bracers", "Gloves", "Gloves_dex"),
    ("gauntlets", "Gloves", "Gloves_str"),
    ("mitts", "Gloves", "Gloves_str"),
    ("gloves", "Gloves", "Gloves_int"),
    ("amulet", "Amulet", "Amulets"),
    ("ring", "Ring", "Rings"),
    ("signet", "Ring", "Rings"),
    ("belt", "Belt", "Belts"),
    ("vise", "Belt", "Belts"),
    ("jewel", "Jewel", "Ruby"),
    ("tablet", "TowerAugmentation", "Breach_Tablet"),
)

GEM_GENERIC_TAGS: frozenset[str] = frozenset(
    {
        "grants_active_skill",
        "support",
        "lineage",
        "strength",
        "dexterity",
        "intelligence",
        "buff",
        "persistent",
        "conditional",
    }
)


class KeywordEntry(Poe2Model):
    id: str
    term: str
    category: str
    definition: str


class MechanicExplanation(Poe2Model):
    topic: str
    patch: str = POE2_PATCH
    facts: list[MechanicFact] = Field(default_factory=list)
    keywords: list[KeywordEntry] = Field(default_factory=list)
    trap_warnings: list[str] = Field(default_factory=list)


def extract_query_tokens(query: str) -> list[str]:
    normalized = query.replace("\u2019", "'").replace("\u2018", "'")
    depossessed = POSSESSIVE_RE.sub("", normalized)
    raw_tokens = TOKEN_RE.findall(depossessed)
    expanded: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in TOPIC_ABBREVIATIONS and len(raw_tokens) <= 3:
            expanded.extend(TOKEN_RE.findall(TOPIC_ABBREVIATIONS[low]))
        else:
            expanded.append(tok)
    return expanded


def sanitize_fts5_query(query: str, *, operator: str = "AND") -> str:
    """Convert arbitrary natural-language text into a safe SQLite FTS5 MATCH expression."""
    op = "OR" if operator.upper() == "OR" else "AND"
    tokens = extract_query_tokens(query)
    if not tokens:
        return ""

    filtered = [t for t in tokens if t.lower() not in FTS_STOPWORDS]
    active_tokens = filtered if filtered else tokens

    clauses: list[str] = []
    seen: set[str] = set()
    for tok in active_tokens:
        low = tok.lower()
        if low in seen:
            continue
        seen.add(low)
        alt = SPELLING_SYNONYMS.get(low)
        if alt and alt != low:
            seen.add(alt)
            clauses.append(f'("{low}" OR "{alt}")')
        else:
            clauses.append(f'"{low}"')

    return f" {op} ".join(clauses)


def _clean_unique_lines(lines: list[str]) -> tuple[list[str], bool]:
    cleaned: list[str] = []
    has_variants = False
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if any(s.startswith(prefix) for prefix in POB_UNIQUE_META_PREFIXES):
            has_variants = True
            continue
        cleaned.append(s)
    return cleaned, has_variants


def _truncate_text(text: str, max_chars: int = 260) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 1].rstrip() + "…"


def resolve_category_filter(category: str | None) -> tuple[str | None, str | None]:
    if not category:
        return None, None
    norm = category.strip().lower()
    if not norm:
        return None, None
    if norm in CATEGORY_DOC_TYPE_ALIASES:
        return CATEGORY_DOC_TYPE_ALIASES[norm], None
    if norm == "defense":
        norm = "defence"
    return None, norm


def touches_mechanics(query: str, tokens: list[str]) -> bool:
    if "%" in query or "=" in query:
        return True
    return any(t.lower() in MECHANIC_HINT_TERMS for t in tokens)


def explain_mechanic(
    db: GamedataDB,
    topic: str,
    limit: int = 4,
    *,
    compact: bool = False,
) -> MechanicExplanation:
    q_raw = translate_zh_query(topic.strip())
    if not q_raw:
        return MechanicExplanation(topic=topic)

    low_raw = q_raw.lower()
    expanded_topic = TOPIC_ABBREVIATIONS.get(low_raw, q_raw)
    and_expr = sanitize_fts5_query(expanded_topic, operator="AND")
    or_expr = sanitize_fts5_query(expanded_topic, operator="OR")

    fact_scores: dict[str, float] = {}

    all_facts = db.query_all("SELECT * FROM mechanics_facts")
    tokens = [
        t.lower()
        for t in extract_query_tokens(expanded_topic)
        if t.lower() not in FTS_STOPWORDS
    ]
    if not tokens:
        tokens = [t.lower() for t in extract_query_tokens(expanded_topic)]

    expanded_tokens: list[set[str]] = []
    for tok in tokens:
        alts = {tok}
        if tok in SPELLING_SYNONYMS:
            alts.add(SPELLING_SYNONYMS[tok])
        # Simple stem prefix for plurals/verb endings (e.g. "converts" -> "convert")
        if len(tok) >= 5:
            alts.add(tok[:5])
        expanded_tokens.append(alts)

    for row in all_facts:
        slug = str(row["slug"])
        title = str(row["title"]).lower()
        tags = [str(x).lower() for x in json.loads(row["tags_json"])]
        header_hay = f"{slug} {title} {' '.join(tags)}".lower()
        body_hay = f"{row['poe2_live_rule']} {row['poe1_or_stale_trap']}".lower()
        hay = f"{header_hay} {body_hay}"
        pts = 0.0
        if slug == low_raw.replace(" ", "_"):
            pts += 70.0
        if low_raw in title or any(low_raw == tg for tg in tags):
            pts += 55.0
        header_groups = sum(1 for grp in expanded_tokens if any(a in header_hay for a in grp))
        matched_groups = sum(1 for grp in expanded_tokens if any(a in hay for a in grp))
        if expanded_tokens and header_groups == len(expanded_tokens):
            pts += 32.0 + header_groups * 6.0
        elif header_groups > 0:
            pts += header_groups * 14.0
        if expanded_tokens and matched_groups == len(expanded_tokens):
            pts += 12.0 + matched_groups * 2.0
        elif matched_groups > 0:
            pts += matched_groups * 3.0
        if pts > 0:
            fact_scores[slug] = pts

    for expr, weight in ((and_expr, 18.0), (or_expr, 6.0)):
        if not expr:
            continue
        fts_rows = db.query_all(
            """
            SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.5, 1.5) AS rscore
            FROM knowledge_fts
            WHERE knowledge_fts MATCH ? AND doc_type = 'mechanic_fact'
            ORDER BY rscore ASC
            LIMIT ?
            """,
            (expr, max(limit * 2, 10)),
        )
        for r in fts_rows:
            slug = str(r["doc_id"])
            add_pts = max(1.0, -float(r["rscore"])) + weight
            fact_scores[slug] = fact_scores.get(slug, 0.0) + add_pts

    sorted_fact_slugs = sorted(fact_scores.keys(), key=lambda s: -fact_scores[s])
    # Prune weak prose-only tail noise when a strong title/tag hit exists
    if len(sorted_fact_slugs) > 1:
        top_score = fact_scores[sorted_fact_slugs[0]]
        if top_score >= 65.0:
            cutoff = top_score * 0.50
            pruned = [s for s in sorted_fact_slugs if fact_scores[s] >= cutoff]
            sorted_fact_slugs = pruned or sorted_fact_slugs[:1]
    ranked_slugs = sorted_fact_slugs[:limit]
    fact_by_slug = {str(r["slug"]): r for r in all_facts}

    facts: list[MechanicFact] = []
    trap_warnings: list[str] = []
    for slug in ranked_slugs:
        r = fact_by_slug[slug]
        mf = MechanicFact(
            slug=slug,
            title=str(r["title"]),
            category=str(r["category"]),
            poe1_trap=str(r["poe1_or_stale_trap"]),
            poe2_live_rule=str(r["poe2_live_rule"]),
            formula_expr=r["formula_expr"],
            source_ref=str(r["source_ref"]),
            patch_verified=str(r["patch_verified"]),
        )
        facts.append(mf)
        if not compact:
            trap_warnings.append(f"[{mf.slug}] AVOID TRAP: {mf.poe1_trap}")

    if compact:
        return MechanicExplanation(
            topic=q_raw,
            facts=facts,
            keywords=[],
            trap_warnings=[],
        )

    kw_scores: dict[str, tuple[float, sqlite3.Row]] = {}
    exact_kw = db.query_all(
        "SELECT * FROM keywords WHERE lower(term) = ? OR lower(id) = ? LIMIT 4",
        (expanded_topic.lower(), expanded_topic.lower()),
    )
    for r in exact_kw:
        kw_scores[str(r["id"])] = (50.0, r)

    for expr, bonus in ((and_expr, 15.0), (or_expr, 4.0)):
        if not expr or len(kw_scores) >= limit:
            continue
        kw_fts = db.query_all(
            """
            SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.0, 1.0) AS rscore
            FROM knowledge_fts
            WHERE knowledge_fts MATCH ? AND doc_type = 'keyword'
            ORDER BY rscore ASC
            LIMIT ?
            """,
            (expr, limit),
        )
        for hit in kw_fts:
            kid = str(hit["doc_id"])
            if kid in kw_scores:
                continue
            krow = db.query_one("SELECT * FROM keywords WHERE id = ?", (kid,))
            if krow is not None:
                kw_scores[kid] = (max(0.5, -float(hit["rscore"])) + bonus, krow)

    sorted_kws = sorted(kw_scores.values(), key=lambda x: -x[0])
    if len(sorted_kws) > 1 and sorted_kws[0][0] >= 25.0:
        kw_cutoff = sorted_kws[0][0] * 0.35
        sorted_kws = [item for item in sorted_kws if item[0] >= kw_cutoff] or sorted_kws[:1]
    sorted_kws = sorted_kws[: min(limit, 4)]
    keywords = [
        KeywordEntry(
            id=str(kr["id"]),
            term=str(kr["term"]),
            category=str(kr["category"]),
            definition=_truncate_text(str(kr["definition_clean"]), 360),
        )
        for _sc, kr in sorted_kws
    ]

    return MechanicExplanation(
        topic=q_raw,
        facts=facts,
        keywords=keywords,
        trap_warnings=trap_warnings,
    )


@dataclass(frozen=True)
class _ProbeContext:
    db: GamedataDB
    pob2_dir: Path | None
    misc_lua: str
    data_lua: str
    calc_defence_lua: str
    mod_runes_lua: str
    tree_lua: str

    @property
    def pob2_available(self) -> bool:
        return bool(self.misc_lua or self.data_lua or self.calc_defence_lua)

    def kw_text(self, kw_id: str) -> str:
        row = self.db.query_one("SELECT definition_clean FROM keywords WHERE id = ?", (kw_id,))
        return str(row["definition_clean"]) if row is not None else ""

    def has_lua_kv(self, text: str, key: str, expected: str) -> bool:
        pat = rf'\["{re.escape(key)}"\]\s*=\s*{re.escape(expected)}\b'
        return bool(re.search(pat, text))

    def has_lua_assign(self, text: str, ident: str, expected: str) -> bool:
        pat = rf"\b{re.escape(ident)}\s*=\s*{re.escape(expected)}\b"
        return bool(re.search(pat, text))


_ProbeCheck = tuple[str, bool, str]
_ProbeFn = Callable[[_ProbeContext], list[_ProbeCheck]]


def _load_probe_context(db: GamedataDB, pob2_dir: Path | None = None) -> _ProbeContext:
    resolved_dir = pob2_dir if pob2_dir is not None else get_pob2_dir()
    if resolved_dir is not None and not resolved_dir.is_dir():
        resolved_dir = None

    def _read_opt(rel: str) -> str:
        if resolved_dir is None:
            return ""
        fp = resolved_dir / rel
        if not fp.is_file():
            return ""
        try:
            return fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    return _ProbeContext(
        db=db,
        pob2_dir=resolved_dir,
        misc_lua=_read_opt("src/Data/Misc.lua"),
        data_lua=_read_opt("src/Modules/Data.lua"),
        calc_defence_lua=_read_opt("src/Modules/CalcDefence.lua"),
        mod_runes_lua=_read_opt("src/Data/ModRunes.lua"),
        tree_lua=_read_opt("src/TreeData/0_5/tree.lua"),
    )


def _probe_armour_and_ele(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    if ctx.data_lua:
        ok = ctx.has_lua_assign(ctx.data_lua, "ArmourRatio", "10")
        checks.append(
            (
                "PoB2 Modules/Data.lua: ArmourRatio == 10",
                ok,
                "Expected ArmourRatio = 10 in PoB2 Modules/Data.lua",
            )
        )
    if ctx.calc_defence_lua:
        ok = "ArmourAppliesToElementalDamageTaken" in ctx.calc_defence_lua
        checks.append(
            (
                "PoB2 CalcDefence.lua: ArmourAppliesToElementalDamageTaken hook present",
                ok,
                "ArmourAppliesToElementalDamageTaken missing in CalcDefence.lua",
            )
        )
    return checks


def _probe_deflection(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    if ctx.misc_lua:
        ok = ctx.has_lua_kv(ctx.misc_lua, "BasePercentDamageDeflected", "40")
        checks.append(
            (
                "PoB2 Data/Misc.lua: BasePercentDamageDeflected == 40",
                ok,
                "Expected BasePercentDamageDeflected = 40 in Misc.lua",
            )
        )
    if ctx.data_lua:
        ok = ctx.has_lua_assign(ctx.data_lua, "DeflectionChanceCap", "95")
        checks.append(
            (
                "PoB2 Modules/Data.lua: DeflectionChanceCap == 95",
                ok,
                "Expected DeflectionChanceCap = 95 in Data.lua",
            )
        )
    if ctx.calc_defence_lua:
        ok = (
            "function calcs.deflectChance" in ctx.calc_defence_lua
            and "0.12" in ctx.calc_defence_lua
        )
        checks.append(
            (
                "PoB2 CalcDefence.lua: calcs.deflectChance uses 0.12 rating coefficient",
                ok,
                "deflectChance formula mismatch in CalcDefence.lua",
            )
        )
    return checks


def _probe_energy_shield_chaos(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    if ctx.calc_defence_lua:
        ok = (
            'damageType == "Chaos"' in ctx.calc_defence_lua
            and "ChaosNotDoubleESDamage" in ctx.calc_defence_lua
        )
        checks.append(
            (
                "PoB2 CalcDefence.lua: Chaos deals 2x damage to Energy Shield by default",
                ok,
                "Chaos 2x ES multiplier missing in CalcDefence.lua",
            )
        )
    kw = ctx.kw_text("EnergyShield").lower()
    if kw:
        ok = "energy shield" in kw
        checks.append(
            (
                "SQLite keywords[EnergyShield]: Energy Shield definition present",
                ok,
                "EnergyShield keyword missing expected definition",
            )
        )
    return checks


def _probe_passive_block(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    if ctx.misc_lua:
        ok_cap = ctx.has_lua_kv(ctx.misc_lua, "object_inherent_base_maximum_block_%_from_ot", "50")
        ok_arc = ctx.has_lua_kv(ctx.misc_lua, "base_block_angle_degrees", "210")
        checks.append(
            (
                "PoB2 Data/Misc.lua: base max passive block == 50%",
                ok_cap,
                "Expected object_inherent_base_maximum_block_%_from_ot = 50",
            )
        )
        checks.append(
            (
                "PoB2 Data/Misc.lua: base_block_angle_degrees == 210",
                ok_arc,
                "Expected base_block_angle_degrees = 210",
            )
        )
    if ctx.data_lua:
        ok_hard = ctx.has_lua_assign(ctx.data_lua, "BlockChanceCap", "90")
        checks.append(
            (
                "PoB2 Modules/Data.lua: BlockChanceCap == 90",
                ok_hard,
                "Expected BlockChanceCap = 90 in Data.lua",
            )
        )
    return checks


def _probe_evasion_spells(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    if ctx.misc_lua:
        ok = ctx.has_lua_kv(ctx.misc_lua, "can_evade_spells", "1")
        checks.append(
            (
                "PoB2 Data/Misc.lua: can_evade_spells == 1",
                ok,
                "Expected can_evade_spells = 1 in Misc.lua",
            )
        )
    if ctx.calc_defence_lua:
        ok = "function calcs.monsterHitChance" in ctx.calc_defence_lua
        checks.append(
            (
                "PoB2 CalcDefence.lua: calcs.monsterHitChance present",
                ok,
                "calcs.monsterHitChance missing in CalcDefence.lua",
            )
        )
    return checks


def _probe_base_crit(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.misc_lua:
        return []
    ok = ctx.has_lua_kv(ctx.misc_lua, "base_critical_hit_damage_bonus", "100")
    return [
        (
            "PoB2 Data/Misc.lua: base_critical_hit_damage_bonus == 100",
            ok,
            "Expected base_critical_hit_damage_bonus = 100 in Misc.lua",
        )
    ]


def _probe_culling_strike(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.misc_lua:
        return []
    expected = (
        ("CullingStrikeNormalThreshold", "35"),
        ("CullingStrikeMagicThreshold", "20"),
        ("CullingStrikeRareThreshold", "10"),
        ("CullingStrikeUniqueThreshold", "5"),
    )
    ok = all(ctx.has_lua_kv(ctx.misc_lua, k, v) for k, v in expected)
    return [
        (
            "PoB2 Data/Misc.lua: Culling Strike thresholds 35/20/10/5%",
            ok,
            "CullingStrike thresholds in Misc.lua did not match 35/20/10/5",
        )
    ]


def _probe_leech(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.misc_lua:
        return []
    ok = ctx.has_lua_kv(ctx.misc_lua, "EffectiveMaxDamageForLeech", "40000")
    return [
        (
            "PoB2 Data/Misc.lua: EffectiveMaxDamageForLeech == 40000",
            ok,
            "Expected EffectiveMaxDamageForLeech = 40000 in Misc.lua",
        )
    ]


def _probe_stun(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.misc_lua:
        return []
    ok = ctx.has_lua_kv(ctx.misc_lua, "LightStunMinimumChance", "15")
    return [
        (
            "PoB2 Data/Misc.lua: LightStunMinimumChance == 15",
            ok,
            "Expected LightStunMinimumChance = 15 in Misc.lua",
        )
    ]


def _probe_ailments(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.misc_lua:
        return []
    checks = [
        (
            "PoB2 Data/Misc.lua: BaseShockMagnitude == 20",
            ctx.has_lua_kv(ctx.misc_lua, "BaseShockMagnitude", "20"),
            "Expected BaseShockMagnitude = 20",
        ),
        (
            "PoB2 Data/Misc.lua: ChillMaxEffect == 50",
            ctx.has_lua_kv(ctx.misc_lua, "ChillMaxEffect", "50"),
            "Expected ChillMaxEffect = 50",
        ),
        (
            "PoB2 Data/Misc.lua: PlayerAilmentThresholdLifeFactor == 0.5",
            ctx.has_lua_kv(ctx.misc_lua, "PlayerAilmentThresholdLifeFactor", "0.5"),
            "Expected PlayerAilmentThresholdLifeFactor = 0.5",
        ),
    ]
    return checks


def _probe_ignite(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.misc_lua:
        return []
    return [
        (
            "PoB2 Data/Misc.lua: BaseIgniteDuration == 4 & IgniteHitDamagePercentPerMinute == 1200",
            ctx.has_lua_kv(ctx.misc_lua, "BaseIgniteDuration", "4")
            and ctx.has_lua_kv(ctx.misc_lua, "IgniteHitDamagePercentPerMinute", "1200"),
            "Ignite duration/damage constants in Misc.lua did not match 4s / 1200%/min (20%/s)",
        )
    ]


def _probe_accuracy_falloff(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    if ctx.data_lua:
        ok = ctx.has_lua_assign(ctx.data_lua, "AccuracyFalloffStart", "20") and ctx.has_lua_assign(
            ctx.data_lua, "AccuracyFalloffEnd", "90"
        )
        checks.append(
            (
                "PoB2 Modules/Data.lua: AccuracyFalloff 20..90 units",
                ok,
                "Expected AccuracyFalloffStart = 20 and AccuracyFalloffEnd = 90",
            )
        )
    if ctx.misc_lua:
        ok = ctx.has_lua_kv(ctx.misc_lua, "accuracy_rating_+%_final_at_max_distance_scaled", "-90")
        checks.append(
            (
                "PoB2 Data/Misc.lua: max distance accuracy penalty == -90%",
                ok,
                "Expected accuracy_rating_+%_final_at_max_distance_scaled = -90",
            )
        )
    return checks


def _probe_attributes(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.data_lua:
        return []
    ok = ctx.has_lua_assign(ctx.data_lua, "AccuracyPerDexBase", "6")
    return [
        (
            "PoB2 Modules/Data.lua: AccuracyPerDexBase == 6",
            ok,
            "Expected AccuracyPerDexBase = 6",
        )
    ]


def _probe_sprint_and_penalties(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.misc_lua:
        return []
    ok = ctx.has_lua_kv(ctx.misc_lua, "sprint_movement_speed_+%", "50")
    return [
        (
            "PoB2 Data/Misc.lua: sprint_movement_speed_+% == 50",
            ok,
            "Expected sprint_movement_speed_+% = 50",
        )
    ]


def _probe_gold_respec(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    if ctx.misc_lua:
        ok = "data.goldRespecPrices" in ctx.misc_lua
        checks.append(
            (
                "PoB2 Data/Misc.lua: data.goldRespecPrices table present",
                ok,
                "data.goldRespecPrices missing in Misc.lua",
            )
        )
    regret = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM base_items "
        "WHERE lower(name) = 'orb of regret' AND is_live_poe2 = 1"
    )
    ok_no_regret = (int(regret["c"]) if regret is not None else 0) == 0
    checks.append(
        (
            "SQLite base_items: zero live 'Orb of Regret' in PoE2 0.5.5",
            ok_no_regret,
            "Unexpected live Orb of Regret in base_items",
        )
    )
    return checks


def _probe_augments_and_bonded(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    std_row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM augments WHERE is_live_poe2 = 1 AND is_socket_bound = 0"
    )
    bound_row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM augments WHERE is_live_poe2 = 1 AND is_socket_bound = 1"
    )
    bonded_row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM augments WHERE is_live_poe2 = 1 AND bonded_effects_json != '{}'"
    )
    ancient_row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM augments WHERE is_live_poe2 = 1 AND is_ancient_augment = 1"
    )
    checks.append(
        (
            f"SQLite augments: {std_row['c']} overwritable, {bound_row['c']} socket-bound, "
            f"{bonded_row['c']} Shaman Bonded, {ancient_row['c']} AncientAugment (Limit 1)",
            int(std_row["c"]) > 0
            and int(bound_row["c"]) > 0
            and int(bonded_row["c"]) > 0
            and int(ancient_row["c"]) > 0,
            "Missing expected augment categories in SQLite augments table",
        )
    )
    kw = ctx.kw_text("ShamanOnlyMods").lower()
    checks.append(
        (
            "SQLite keywords[ShamanOnlyMods]: Bonded requires Wisdom of the Maji",
            "wisdom of the maji" in kw,
            "ShamanOnlyMods keyword missing Wisdom of the Maji rule",
        )
    )
    if ctx.mod_runes_lua:
        checks.append(
            (
                "PoB2 Data/ModRunes.lua: AncientAugment limitId present",
                "AncientAugment" in ctx.mod_runes_lua,
                "AncientAugment missing in PoB2 Data/ModRunes.lua",
            )
        )
    return checks


def _probe_liquid_emotions(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM base_items "
        "WHERE is_live_poe2 = 1 AND (lower(name) LIKE '%liquid %' OR lower(id) LIKE '%emotion%')"
    )
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            f"SQLite base_items: {cnt} live Liquid/Distilled Emotion items present",
            cnt >= 10,
            f"Expected >=10 live Liquid Emotion items, found {cnt}",
        )
    ]


def _probe_spirit_reservation(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks: list[_ProbeCheck] = []
    kw = ctx.kw_text("Spirit").lower()
    checks.append(
        (
            "SQLite keywords[Spirit]: Spirit reserves persistent skills",
            "spirit" in kw and "permanent" in kw,
            "Spirit keyword missing persistent skill rule",
        )
    )
    sp_gems = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM gems WHERE is_live_poe2 = 1 AND gem_kind = 'spirit'"
    )
    cnt = int(sp_gems["c"]) if sp_gems is not None else 0
    checks.append(
        (
            f"SQLite gems: {cnt} live Spirit reservation gems indexed",
            cnt >= 20,
            f"Expected >=20 live Spirit gems, found {cnt}",
        )
    )
    return checks


def _probe_lineage_supports(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c, SUM(CASE WHEN max_copies_per_char = 1 THEN 1 ELSE 0 END) AS capped "
        "FROM gems WHERE is_live_poe2 = 1 AND gem_kind = 'lineage_support'"
    )
    total = int(row["c"]) if row is not None else 0
    capped = int(row["capped"] or 0) if row is not None else 0
    kw = ctx.kw_text("LineageSupports").lower()
    return [
        (
            f"SQLite gems: {total} live Lineage Supports (all enforce max_copies_per_char=1)",
            total > 0 and total == capped,
            f"Lineage support max_copies_per_char mismatch ({capped}/{total})",
        ),
        (
            "SQLite keywords[LineageSupports]: Lineage Supports definition present",
            "lineage" in kw and "support" in kw,
            "LineageSupports keyword definition missing",
        ),
    ]


def _probe_support_gem_freedom(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM gems "
        "WHERE is_live_poe2 = 1 AND gem_kind = 'support' AND support_tier IN (1, 2, 3)"
    )
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            f"SQLite gems: {cnt} live tiered Support Gems (I/II/III) indexed",
            cnt >= 100,
            f"Expected >=100 live tiered supports, found {cnt}",
        )
    ]


def _probe_grim_feast(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT gem_kind, tags_json FROM gems "
        "WHERE lower(name) = 'grim feast' AND is_live_poe2 = 1 AND gem_kind = 'spirit' LIMIT 1"
    )
    ok = (
        row is not None
        and str(row["gem_kind"]) == "spirit"
        and "minion" in str(row["tags_json"]).lower()
    )
    return [
        (
            "SQLite gems[Grim Feast]: live Spirit Minion skill (not 0.1 ES overflow)",
            ok,
            "Grim Feast gem row did not match Spirit+Minion rework",
        )
    ]


def _probe_tablets(ctx: _ProbeContext) -> list[_ProbeCheck]:
    kw = ctx.kw_text("Tablet").lower()
    ok = "map device" in kw
    return [
        (
            "SQLite keywords[Tablet]: Tablets slot directly into the Map Device",
            ok,
            "Tablet keyword definition did not confirm Map Device slotting",
        )
    ]


def _probe_waystones(ctx: _ProbeContext) -> list[_ProbeCheck]:
    kw = ctx.kw_text("Waystone").lower()
    ok = "waystone" in kw and "atlas" in kw
    return [
        (
            "SQLite keywords[Waystone]: Waystone Atlas progression definition present",
            ok,
            "Waystone keyword definition missing",
        )
    ]


def _probe_vaal_incursion(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM base_items "
        "WHERE is_live_poe2 = 1 AND ("
        "lower(name) LIKE '%architect%' OR lower(name) LIKE '%cultivation%' "
        "OR lower(id) LIKE '%incursion%')"
    )
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            f"SQLite base_items: {cnt} live Vaal Incursion crafting currencies present",
            cnt >= 2,
            f"Expected >=2 live Vaal Incursion currencies, found {cnt}",
        )
    ]


def _probe_homogenising_removed(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM crafting_levers "
        "WHERE lower(name) LIKE '%homogenising%' AND is_active_drop_in_patch = 0"
    )
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            f"SQLite crafting_levers: {cnt} Homogenising Omens marked inactive in {POE2_PATCH}",
            cnt >= 1,
            "Expected Homogenising Omens marked is_active_drop_in_patch = 0",
        )
    ]


def _probe_no_scour_alt(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM base_items "
        "WHERE is_live_poe2 = 1 AND lower(name) IN ('orb of scouring', 'orb of alteration')"
    )
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            "SQLite base_items: zero live Orb of Scouring / Orb of Alteration",
            cnt == 0,
            f"Found {cnt} unexpected live Scour/Alt orbs in base_items",
        )
    ]


def _probe_tiered_orb_floors(ctx: _ProbeContext) -> list[_ProbeCheck]:
    rows = ctx.db.query_all(
        "SELECT name, min_mod_level_floor FROM crafting_levers "
        "WHERE min_mod_level_floor IS NOT NULL"
    )
    floors = {str(r["name"]): int(r["min_mod_level_floor"]) for r in rows}
    ok = (
        floors.get("Greater Orb of Transmutation") == 55
        and floors.get("Perfect Orb of Transmutation") == 70
        and floors.get("Greater Exalted Orb") == 35
        and floors.get("Perfect Exalted Orb") == 50
    )
    checked_keys = (
        "Greater Orb of Transmutation",
        "Perfect Orb of Transmutation",
        "Greater Exalted Orb",
        "Perfect Exalted Orb",
    )
    sample = {k: floors.get(k) for k in checked_keys}
    return [
        (
            "SQLite crafting_levers: Greater/Perfect floors match 55/70 (Transmute) & 35/50",
            ok,
            f"Unexpected currency floors: {sample}",
        )
    ]


def _probe_t1_is_best(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        """
        SELECT
          MAX(CASE WHEN display_tier = 1 THEN required_level END) AS t1_lvl,
          MIN(CASE WHEN display_tier >= 3 THEN required_level END) AS low_lvl
        FROM mod_tiers
        WHERE base_group_slug = 'Wands' AND source_pool = 'normal'
        """
    )
    ok = (
        row is not None
        and row["t1_lvl"] is not None
        and row["low_lvl"] is not None
        and int(row["t1_lvl"]) > int(row["low_lvl"])
    )
    return [
        (
            "SQLite mod_tiers: display_tier=1 corresponds to highest required_level (best tier)",
            ok,
            "display_tier=1 ordering check failed on Wands normal pool",
        )
    ]


def _probe_runeforging(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one("SELECT COUNT(*) AS c FROM runeforge_recipes")
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            f"SQLite runeforge_recipes: {cnt} Verisium Anvil & Remnant recipes indexed",
            cnt >= 800,
            f"Expected >=800 runeforge_recipes, found {cnt}",
        )
    ]


def _probe_druid_talismans(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM base_items "
        "WHERE is_live_poe2 = 1 AND lower(item_class) = 'talisman'"
    )
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            f"SQLite base_items: {cnt} live Talisman weapon bases indexed",
            cnt >= 5,
            f"Expected >=5 live Talisman weapon bases, found {cnt}",
        )
    ]


def _probe_jewellers_sockets(ctx: _ProbeContext) -> list[_ProbeCheck]:
    row = ctx.db.query_one(
        "SELECT COUNT(*) AS c FROM base_items "
        "WHERE is_live_poe2 = 1 AND lower(name) LIKE '%jeweller%orb%'"
    )
    cnt = int(row["c"]) if row is not None else 0
    return [
        (
            f"SQLite base_items: {cnt} live Jeweller's Orb tiers (Lesser/Greater/Perfect)",
            cnt >= 3,
            f"Expected >=3 live Jeweller's Orbs, found {cnt}",
        )
    ]


def _probe_keyword_contains(
    kw_id: str, required_substrings: tuple[str, ...], summary: str
) -> _ProbeFn:
    def _fn(ctx: _ProbeContext) -> list[_ProbeCheck]:
        txt = ctx.kw_text(kw_id).lower()
        ok = bool(txt) and all(sub.lower() in txt for sub in required_substrings)
        return [(f"SQLite keywords[{kw_id}]: {summary}", ok, f"keywords[{kw_id}] mismatch")]

    return _fn


def _probe_meta_gems(ctx: _ProbeContext) -> list[_ProbeCheck]:
    meta_kw = ctx.kw_text("Meta").lower()
    energy_kw = ctx.kw_text("Energy").lower()
    return [
        (
            "SQLite keywords[Meta]: Meta Gems socket and trigger other Skill Gems",
            "socketed into" in meta_kw and "trigger" in meta_kw,
            "Meta keyword missing socket/trigger definition",
        ),
        (
            "SQLite keywords[Energy]: Meta Skills generate and consume per-skill Energy",
            "meta" in energy_kw and "energy" in energy_kw,
            "Energy keyword missing Meta Skill Energy rule",
        ),
    ]


def _probe_glancing_blows(ctx: _ProbeContext) -> list[_ProbeCheck]:
    checks = _probe_keyword_contains(
        "GlancingBlows",
        ("evade", "unlucky", "deflect", "lucky"),
        "Evade Unlucky + Deflect Lucky (not Block)",
    )(ctx)
    if ctx.calc_defence_lua:
        ok = "DeflectIsLucky" in ctx.calc_defence_lua
        checks.append(
            (
                "PoB2 CalcDefence.lua: DeflectIsLucky flag implemented",
                ok,
                "DeflectIsLucky missing in CalcDefence.lua",
            )
        )
    return checks


def _probe_playable_classes(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.tree_lua:
        return []
    expected = ("Warrior", "Ranger", "Huntress", "Mercenary", "Sorceress", "Witch", "Monk", "Druid")
    ok = all(f'"{cls}"' in ctx.tree_lua for cls in expected)
    return [
        (
            "PoB2 TreeData/0_5/tree.lua: all 8 Patch 0.5.5 playable classes present",
            ok,
            "One or more 0.5.5 playable classes missing in TreeData/0_5/tree.lua",
        )
    ]


def _probe_blood_mage_sanguimancy(ctx: _ProbeContext) -> list[_ProbeCheck]:
    if not ctx.tree_lua:
        return []
    ok = "Sanguimancy" in ctx.tree_lua and "Blood Mage" in ctx.tree_lua
    return [
        (
            "PoB2 TreeData/0_5/tree.lua: Blood Mage & Sanguimancy node present",
            ok,
            "Blood Mage / Sanguimancy missing in TreeData/0_5/tree.lua",
        )
    ]


def _probe_elemental_infusions(ctx: _ProbeContext) -> list[_ProbeCheck]:
    ele_kw = ctx.kw_text("ElementalInfusion").lower()
    ver_kw = ctx.kw_text("VerisiumInfusion").lower()
    return [
        (
            "SQLite keywords[ElementalInfusion]: max 3 per type, 20s duration, consumed on use",
            "20 seconds" in ele_kw and "3" in ele_kw and "consumed" in ele_kw,
            "ElementalInfusion keyword missing 20s / max 3 / consumed rule",
        ),
        (
            "SQLite keywords[VerisiumInfusion]: wildcard Infusion (20s, non-Verisium prioritized)",
            "20 seconds" in ver_kw and "instead of any" in ver_kw,
            "VerisiumInfusion keyword missing wildcard/20s rule",
        ),
    ]


_MECHANIC_VERIFICATION_PROBES: dict[str, _ProbeFn] = {
    "accuracy_distance_penalty": _probe_accuracy_falloff,
    "armour_and_shield_movement_speed_penalties": _probe_sprint_and_penalties,
    "armour_formula_and_before_resistances": _probe_armour_and_ele,
    "attribute_inherent_bonuses": _probe_attributes,
    "base_crit_damage_bonus_100": _probe_base_crit,
    "blood_mage_free_sanguimancy_node": _probe_blood_mage_sanguimancy,
    "charms_replace_utility_flasks": _probe_keyword_contains(
        "Charm", ("charm", "automatically"), "Charms replace utility flasks"
    ),
    "classes_released_vs_1_0_upcoming": _probe_playable_classes,
    "crafting_abyssal_desecration_bones_and_well": _probe_keyword_contains(
        "Abyssalify", ("desecrat",), "Abyssal Desecration keyword present"
    ),
    "crafting_augment_sockets_overwrite_and_bonded": _probe_augments_and_bonded,
    "crafting_fracturing_orb_4_mod_rule": _probe_keyword_contains(
        "Fracture", ("locked", "cannot be removed"), "Fractured mod permanently locked"
    ),
    "crafting_homogenising_and_recombinators_removed": _probe_homogenising_removed,
    "crafting_liquid_emotions_jewel_crafting": _probe_liquid_emotions,
    "crafting_no_scour_no_alteration_no_bench": _probe_no_scour_alt,
    "crafting_sanctification_and_corruption_finishers": _probe_keyword_contains(
        "Sanctified", ("78", "122"), "Sanctification 78%-122% multiplier range"
    ),
    "crafting_tier_numbering_t1_is_best": _probe_t1_is_best,
    "crafting_tiered_basic_orbs_floors": _probe_tiered_orb_floors,
    "crafting_verisium_alloys_and_runeforging_0_5": _probe_runeforging,
    "culling_strike_rarity_thresholds": _probe_culling_strike,
    "damage_conversion_two_step": _probe_keyword_contains(
        "Conversion", ("converted", "new damage type"), "Post-conversion scaling only"
    ),
    "deflection_0_5_formula": _probe_deflection,
    "druid_shapeshifting_and_talismans_0_4": _probe_druid_talismans,
    "energy_shield_chaos_2x_and_bleed_poison_bypass": _probe_energy_shield_chaos,
    "evasion_spells_and_acrobatics": _probe_evasion_spells,
    "gold_economy_respec_gamble_async_trade": _probe_gold_respec,
    "grim_feast_minion_revival_rework": _probe_grim_feast,
    "ignite_flammability_system": _probe_ignite,
    "keystone_avatar_of_fire": _probe_keyword_contains(
        "AvatarOfFire", ("75%", "fire", "no non-fire"), "75% conversion + deal no Non-Fire"
    ),
    "keystone_chaos_inoculation": _probe_keyword_contains(
        "ChaosInoculation",
        ("maximum life is 1", "chaos", "bleeding"),
        "Max Life 1, Immune to Chaos & Bleeding",
    ),
    "keystone_eldritch_battery": _probe_keyword_contains(
        "EldritchBattery",
        ("100%", "energy shield", "mana", "doubles mana costs"),
        "100% ES->Mana & Doubles Mana Costs",
    ),
    "keystone_glancing_blows": _probe_glancing_blows,
    "keystone_mind_over_matter": _probe_keyword_contains(
        "MindOverMatter",
        ("all damage", "mana before life", "50% less mana recovery"),
        "100% Damage from Mana + 50% less Mana Recovery",
    ),
    "leech_one_second_and_40k_hit_cap": _probe_leech,
    "light_stun_vs_heavy_stun_mechanics": _probe_stun,
    "lineage_supports_endgame": _probe_lineage_supports,
    "meta_gems_energy_mechanics": _probe_meta_gems,
    "passive_block_cap_50_and_active_block": _probe_passive_block,
    "quality_multiplicative_more": _probe_keyword_contains(
        "Quality", ("quality", "20"), "Item quality definition present"
    ),
    "shock_chill_freeze_electrocute_thresholds": _probe_ailments,
    "spirit_reservation_and_weapon_sets": _probe_spirit_reservation,
    "support_gems_0_3_tiered_freedom": _probe_support_gem_freedom,
    "tablets_in_map_device_and_towers": _probe_tablets,
    "uncut_gems_and_jewellers_sockets": _probe_jewellers_sockets,
    "vaal_temple_incursion_currencies_0_4": _probe_vaal_incursion,
    "waystone_revives_portal_scaling": _probe_waystones,
}


def verify_mechanics(
    db: GamedataDB,
    topic: str | None = None,
    *,
    limit: int = 0,
    pob2_dir: Path | None = None,
) -> MechanicVerificationReport:
    """Verify Patch 0.5.5 mechanics cards against live SQLite gamedata and PoB2 Lua tables."""
    t0 = time.perf_counter()
    ctx = _load_probe_context(db, pob2_dir=pob2_dir)

    clean_topic = translate_zh_query(topic.strip()) if (topic and topic.strip()) else None
    target_rows: list[tuple[str, str, str | None]] = []

    if clean_topic:
        expl = explain_mechanic(db, clean_topic, limit=limit if limit > 0 else 8, compact=True)
        for fact in expl.facts:
            target_rows.append((fact.slug, fact.title, fact.category))
        if "infusion" in clean_topic.lower() and not any(
            slug == "elemental_infusions_0_5_5" for slug, _, _ in target_rows
        ):
            target_rows.insert(
                0,
                (
                    "elemental_infusions_0_5_5",
                    "Elemental & Verisium Infusions (Remnant Pickup, 20s Duration, Max 3)",
                    "combat",
                ),
            )
    else:
        rows = db.query_all(
            "SELECT slug, title, category FROM mechanics_facts ORDER BY slug ASC"
        )
        for r in rows:
            target_rows.append((str(r["slug"]), str(r["title"]), str(r["category"])))
        target_rows.append(
            (
                "elemental_infusions_0_5_5",
                "Elemental & Verisium Infusions (Remnant Pickup, 20s Duration, Max 3)",
                "combat",
            )
        )
        if limit > 0:
            target_rows = target_rows[:limit]

    cards: list[MechanicVerificationItem] = []
    conflicts: list[MechanicVerificationItem] = []
    verified_count = 0
    static_only_count = 0

    for slug, title, category in target_rows:
        probe_fn = (
            _probe_elemental_infusions
            if slug == "elemental_infusions_0_5_5"
            else _MECHANIC_VERIFICATION_PROBES.get(slug)
        )
        checks = probe_fn(ctx) if probe_fn is not None else []
        passed = sum(1 for _, ok, _ in checks if ok)
        failed = sum(1 for _, ok, _ in checks if not ok)
        probe_labels = [label for label, _, _ in checks]
        fail_details = [detail for _, ok, detail in checks if not ok]

        status: MechanicVerifyStatus
        if failed > 0:
            status = "conflict"
        elif passed > 0:
            status = "verified"
            verified_count += 1
        else:
            status = "static_only"
            static_only_count += 1

        item = MechanicVerificationItem(
            slug=slug,
            title=title,
            category=category,
            status=status,
            checks_passed=passed,
            checks_failed=failed,
            probes=probe_labels,
            conflict_details=fail_details,
        )
        cards.append(item)
        if status == "conflict":
            conflicts.append(item)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return MechanicVerificationReport(
        patch=POE2_PATCH,
        topic=clean_topic,
        pob2_available=ctx.pob2_available,
        checked_cards=len(cards),
        verified_count=verified_count,
        static_only_count=static_only_count,
        conflict_count=len(conflicts),
        conflicts=conflicts,
        cards=cards,
        elapsed_ms=elapsed_ms,
    )
