# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 mechanics facts engine, PoE1-trap warnings, and FTS5 search helpers."""

from __future__ import annotations

import json
import re
import sqlite3

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.zh_aliases import translate_zh_query
from poe2brain.models.common import Poe2Model
from poe2brain.models.knowledge import MechanicFact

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

    # Exact slug/category/tag substring checks across all 49 mechanics_facts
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

    # Related official GGG KeywordPopups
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
