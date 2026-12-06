# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""SQLite-backed full mod catalog, bilingual alias resolution, and tier/roll clause compiler."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.regex.presets import (
    ITEM_CLASS_SPECS,
    MOD_QUERY_ALIASES,
    RegexDomain,
)
from poe2brain.knowledge.regex.syntax import (
    _render_roll_endpoints,
    _sanitize_stat_text,
    compile_int_range_regex,
    is_raw_regex_spec,
    strip_raw_regex_prefix,
    wrap_regex_group,
)

_NUM_RANGE_ROLL_RE = re.compile(r"\((?P<lo>\d+(?:\.\d+)?)\s*-\s*(?P<hi>\d+(?:\.\d+)?)\)")
_SINGLE_NUM_RE = re.compile(r"(?P<sign>[+-])?(?P<num>\d+(?:\.\d+)?)(?P<pct>%)?")

# Patterns for structured mod/header expressions in must_match / any_match / exclude
_TIER_RANGE_PREFIX_RE = re.compile(
    r"^(?:t(?:ier)?\s*(?P<t1>\d+)(?:\s*[-–]\s*t?(?P<t2>\d+))?|"
    r"t(?:ier)?\s*<=\s*(?P<tle>\d+)|"
    r"<=\s*t(?P<let>\d+))\s+(?P<rest>.+)$",
    re.I,
)
_CMP_SUFFIX_RE = re.compile(
    r"^(?P<left>.+?)\s*(?P<op>>=|<=|==|=|>|<)\s*(?P<val>\d+)%?\s*$",
    re.I,
)
_RANGE_SUFFIX_RE = re.compile(
    r"^(?P<left>.+?)\s+(?P<lo>\d+)\s*[-–]\s*(?P<hi>\d+)%?\s*$",
    re.I,
)
_PLUS_PREFIX_RE = re.compile(
    r"^\+(?P<val>\d+)(?P<plus>\+)?\s*(?P<rest>(?:to\s+)?(?:level\s+of\s+)?.*skills?.*)$",
    re.I,
)
_PCT_PREFIX_RE = re.compile(
    r"^(?P<val>\d+)%\+\s+(?P<rest>.+)$",
    re.I,
)

# Header-level numeric specs that can appear inside must_match / any_match / exclude
_HEADER_KEY_ALIASES: dict[str, str] = {
    "ilvl": "ilvl",
    "item level": "ilvl",
    "物等": "ilvl",
    "物品等级": "ilvl",
    "req level": "req_level",
    "required level": "req_level",
    "requires level": "req_level",
    "character level": "req_level",
    "clvl": "req_level",
    "quality": "quality",
    "qual": "quality",
    "品质": "quality",
    "sockets": "sockets",
    "socket": "sockets",
    "插槽": "sockets",
    "孔": "sockets",
    "tier": "tier",
    "waystone tier": "tier",
    "map tier": "tier",
    "阶": "tier",
    "revives": "revives",
    "revives available": "revives",
    "复活": "revives",
    "复活次数": "revives",
    "uses": "uses",
    "uses remaining": "uses",
    "剩余次数": "uses",
    "waystone drop": "waystone_drop",
    "waystone drop chance": "waystone_drop",
    "引路石掉落": "waystone_drop",
    "pack size": "pack_size",
    "monster pack size": "pack_size",
    "怪物群规模": "pack_size",
    "群规模": "pack_size",
    "item rarity": "item_rarity",
    "monster rarity": "monster_rarity",
    "monster effectiveness": "monster_effectiveness",
    "magic monsters": "magic_monsters",
    "rare monsters": "rare_monsters",
    "delirious": "delirious",
    "delirium": "delirious",
    "迷雾": "delirious",
    "gem level": "gem_level",
    "宝石等级": "gem_level",
}

_STATE_KEYWORDS: dict[str, tuple[str, str]] = {
    "corrupted": ("corrupted", "Corrupted"),
    "已腐化": ("corrupted", "Corrupted"),
    "腐化": ("corrupted", "Corrupted"),
    "unidentified": ("unidentified", "Unidentified"),
    "未鉴定": ("unidentified", "Unidentified"),
    "fractured": ("fractured", "Fractured"),
    "破裂": ("fractured", "Fractured"),
    "desecrated": ("desecrated", "Desecrated"),
    "亵渎": ("desecrated", "Desecrated"),
    "mirrored": ("mirrored", "Mirrored"),
    "复制": ("mirrored", "Mirrored"),
    "sanctified": ("sanctified", "Sanctified"),
    "圣化": ("sanctified", "Sanctified"),
    "exceptional": ("exceptional", "Exceptional"),
    "卓越": ("exceptional", "Exceptional"),
    "delirious": ("delirious", "Delirious"),
    "迷雾": ("delirious", "Delirious"),
}

_WAYSTONE_ONLY_HEADERS: frozenset[str] = frozenset(
    {
        "pack_size",
        "item_rarity",
        "monster_rarity",
        "monster_effectiveness",
        "magic_monsters",
        "rare_monsters",
    }
)


@dataclass(frozen=True)
class ModTierRow:
    """Single row from SQLite ``mod_tiers``."""

    base_group_slug: str
    source_pool: str
    mod_id: str
    mod_type: str
    affix_side: str
    affix_name: str
    display_tier: int
    required_level: int
    stat_text: str
    rendered_lo: str
    rendered_hi: str
    primary_lo: int | None
    primary_hi: int | None


@dataclass(frozen=True)
class ParsedClauseSpec:
    """Parsed user/agent clause string ready for domain compilation."""

    raw: str
    kind: Literal["raw_regex", "header", "state", "mod_tier", "mod_value", "mod_keyword"]
    query: str = ""
    header_key: str | None = None
    min_val: int | None = None
    max_val: int | None = None
    tier_min: int | None = None
    tier_max: int | None = None


@dataclass
class ModCatalog:
    """Full in-memory index of all SQLite ``mod_tiers`` rows (zero LIMIT 2000 truncation)."""

    db_path: Path
    by_slug: dict[str, list[ModTierRow]] = field(default_factory=dict)
    all_slugs: tuple[str, ...] = ()

    def slugs_for_domain(
        self,
        domain: RegexDomain,
        explicit_slugs: Sequence[str] = (),
    ) -> list[str]:
        """Return SQLite ``base_group_slug`` scope for a domain and optional class filter."""
        if explicit_slugs:
            return [s for s in explicit_slugs if s in self.by_slug]

        if domain == "waystone":
            return [s for s in self.all_slugs if s.startswith("Waystones_")]
        if domain == "tablet":
            return [s for s in self.all_slugs if s.endswith("_Tablet")]
        if domain == "relic":
            return [s for s in self.all_slugs if s.endswith("_Relic")]
        if domain == "jewel":
            return [
                s
                for s in self.all_slugs
                if s in ("Ruby", "Emerald", "Sapphire", "Diamond") or s.startswith("Time-Lost_")
            ]
        if domain == "flask":
            return [s for s in self.all_slugs if s in ("Life_Flasks", "Mana_Flasks")]
        if domain == "charm":
            return [s for s in self.all_slugs if s == "Charms"]
        if domain in ("item", "equipment", "vendor"):
            return [
                s
                for s in self.all_slugs
                if not s.startswith(("Waystones_", "Time-Lost_"))
                and not s.endswith(("_Tablet", "_Relic"))
                and s not in ("Ruby", "Emerald", "Sapphire", "Diamond", "Abyssal_Unveiled")
            ]
        if domain == "gem":
            return []
        # auto / stash -> search across all non-unveiled normal pools
        return [s for s in self.all_slugs if s != "Abyssal_Unveiled"]

    def rows_for_slugs(
        self,
        slugs: Sequence[str],
        *,
        include_special_pools: bool = False,
    ) -> list[ModTierRow]:
        allowed = (
            {"normal", "desecrated", "corrupted", "essence"}
            if include_special_pools
            else {"normal"}
        )
        out: list[ModTierRow] = []
        for s in slugs:
            for r in self.by_slug.get(s, ()):
                if r.source_pool in allowed:
                    out.append(r)
        return out


_CATALOG_CACHE: dict[Path, ModCatalog] = {}


def _extract_primary_int_bounds(stat_text: str) -> tuple[int | None, int | None]:
    """Extract the primary numeric `(lo, hi)` bounds from a PoE2 stat template line."""
    first_line = (
        _sanitize_stat_text(stat_text).splitlines()[0] if _sanitize_stat_text(stat_text) else ""
    )
    if not first_line:
        return None, None
    m_rng = _NUM_RANGE_ROLL_RE.search(first_line)
    if m_rng:
        a = int(float(m_rng.group("lo")))
        b = int(float(m_rng.group("hi")))
        return (min(a, b), max(a, b))
    m_single = _SINGLE_NUM_RE.search(first_line)
    if m_single:
        v = int(float(m_single.group("num")))
        return (v, v)
    return None, None


def get_mod_catalog(db: GamedataDB | None = None) -> ModCatalog:
    """Load and cache ALL ``mod_tiers`` rows from SQLite (all 82 base groups, zero truncation)."""
    db_path = (db.db_path if db is not None else get_gamedata_db_path()).resolve()
    cached = _CATALOG_CACHE.get(db_path)
    if cached is not None:
        return cached

    own_db = db is None
    conn_db = GamedataDB(db_path) if own_db else db
    assert conn_db is not None
    try:
        rows = conn_db.query_all(
            """
            SELECT base_group_slug, source_pool, mod_id, mod_type, affix_side,
                   affix_name, display_tier, required_level, stat_text
            FROM mod_tiers
            WHERE stat_text != ''
              AND source_pool IN ('normal', 'desecrated', 'corrupted', 'essence')
            ORDER BY base_group_slug, mod_type, display_tier, row_id
            """
        )
    finally:
        if own_db:
            conn_db.close()

    by_slug: dict[str, list[ModTierRow]] = {}
    for row in rows:
        st = str(row["stat_text"] or "").strip()
        if not st:
            continue
        lo_s, hi_s = _render_roll_endpoints(st)
        if not lo_s:
            continue
        p_lo, p_hi = _extract_primary_int_bounds(st)
        rec = ModTierRow(
            base_group_slug=str(row["base_group_slug"]),
            source_pool=str(row["source_pool"]),
            mod_id=str(row["mod_id"] or ""),
            mod_type=str(row["mod_type"] or ""),
            affix_side=str(row["affix_side"] or ""),
            affix_name=str(row["affix_name"] or ""),
            display_tier=int(row["display_tier"] or 0),
            required_level=int(row["required_level"] or 0),
            stat_text=st,
            rendered_lo=lo_s,
            rendered_hi=hi_s,
            primary_lo=p_lo,
            primary_hi=p_hi,
        )
        by_slug.setdefault(rec.base_group_slug, []).append(rec)

    cat = ModCatalog(db_path=db_path, by_slug=by_slug, all_slugs=tuple(sorted(by_slug)))
    _CATALOG_CACHE[db_path] = cat
    return cat


def normalize_mod_query(text: str) -> str:
    """Expand EN/ZH shorthands into canonical PoE2 stat-text phrases."""
    s = text.strip()
    if not s:
        return ""
    low = re.sub(r"\s+", " ", s.lower())
    if low in MOD_QUERY_ALIASES:
        return MOD_QUERY_ALIASES[low]
    if s in MOD_QUERY_ALIASES:
        return MOD_QUERY_ALIASES[s]
    return low


def resolve_item_classes(
    item_classes: Sequence[str] | None = None,
    base_names: Sequence[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Resolve human item-class / base-name hints into `(tooltip_classes, base_group_slugs)`."""
    tooltip_classes: list[str] = []
    slugs: list[str] = []

    def _add_spec(raw: str) -> None:
        key = re.sub(r"\s+", " ", raw.strip().lower())
        if not key:
            return
        spec = ITEM_CLASS_SPECS.get(key) or ITEM_CLASS_SPECS.get(raw.strip())
        if spec is not None:
            cls_name, grp_slugs = spec
            if cls_name and cls_name not in tooltip_classes:
                tooltip_classes.append(cls_name)
            for gs in grp_slugs:
                if gs not in slugs:
                    slugs.append(gs)
            return
        # Direct SQLite slug match (e.g., "Boots_int", "Breach_Tablet", "Urn_Relic")
        if "_" in raw and raw not in slugs:
            slugs.append(raw.strip())
        elif raw.strip() not in tooltip_classes:
            tooltip_classes.append(raw.strip())

    for ic in item_classes or ():
        _add_spec(str(ic))

    # Infer base_group_slugs from base_names too (e.g., "Breach Precursor Tablet" -> Breach_Tablet)
    for bn in base_names or ():
        bl = bn.strip().lower()
        if not bl:
            continue
        if bl in ITEM_CLASS_SPECS:
            for gs in ITEM_CLASS_SPECS[bl][1]:
                if gs not in slugs:
                    slugs.append(gs)
            continue
        for tablet_kind, slug in (
            ("breach", "Breach_Tablet"),
            ("ritual", "Ritual_Tablet"),
            ("delirium", "Delirium_Tablet"),
            ("expedition", "Expedition_Tablet"),
            ("irradiated", "Irradiated_Tablet"),
            ("overseer", "Overseer_Tablet"),
            ("abyss", "Abyss_Tablet"),
            ("temple", "Temple_Tablet"),
        ):
            if tablet_kind in bl and "tablet" in bl and slug not in slugs:
                slugs.append(slug)
        for relic_kind, slug in (
            ("urn", "Urn_Relic"),
            ("seal", "Seal_Relic"),
            ("amphora", "Amphora_Relic"),
            ("tapestry", "Tapestry_Relic"),
            ("vase", "Vase_Relic"),
            ("coffer", "Coffer_Relic"),
            ("incense", "Incense_Relic"),
        ):
            if relic_kind in bl and ("relic" in bl or bl == relic_kind) and slug not in slugs:
                slugs.append(slug)
        for jewel_key, slug in (
            ("time-lost ruby", "Time-Lost_Ruby"),
            ("time-lost emerald", "Time-Lost_Emerald"),
            ("time-lost sapphire", "Time-Lost_Sapphire"),
            ("time-lost diamond", "Time-Lost_Diamond"),
            ("ruby", "Ruby"),
            ("emerald", "Emerald"),
            ("sapphire", "Sapphire"),
            ("diamond", "Diamond"),
        ):
            if jewel_key in bl and slug not in slugs:
                slugs.append(slug)
        if "amulet" in bl and "Amulets" not in slugs:
            slugs.append("Amulets")
        elif "ring" in bl and "Rings" not in slugs:
            slugs.append("Rings")
        elif "belt" in bl and "Belts" not in slugs:
            slugs.append("Belts")
        elif "wand" in bl and "Wands" not in slugs:
            slugs.append("Wands")
        elif "sceptre" in bl and "Sceptres" not in slugs:
            slugs.append("Sceptres")
        elif "bow" in bl and "crossbow" not in bl and "Bows" not in slugs:
            slugs.append("Bows")
        elif "crossbow" in bl and "Crossbows" not in slugs:
            slugs.append("Crossbows")
        elif "quarterstaff" in bl and "Quarterstaves" not in slugs:
            slugs.append("Quarterstaves")
        elif "staff" in bl and "Staves" not in slugs:
            slugs.append("Staves")
        elif "spear" in bl and "Spears" not in slugs:
            slugs.append("Spears")
        elif "focus" in bl and "Foci" not in slugs:
            slugs.append("Foci")
        elif "quiver" in bl and "Quivers" not in slugs:
            slugs.append("Quivers")
        elif "life flask" in bl and "Life_Flasks" not in slugs:
            slugs.append("Life_Flasks")
        elif "mana flask" in bl and "Mana_Flasks" not in slugs:
            slugs.append("Mana_Flasks")
        elif "charm" in bl and "Charms" not in slugs:
            slugs.append("Charms")

    return tooltip_classes, slugs


def parse_clause_spec(raw: str, *, domain: RegexDomain = "auto") -> ParsedClauseSpec:
    """Parse a natural clause string into a structured `ParsedClauseSpec`.

    Supports:
    - Raw regex: ``"re:..."`` or strings containing explicit regex syntax.
    - Item states: corrupted, unidentified, fractured, desecrated, exceptional, delirious.
    - Header thresholds: ilvl, quality, sockets, tier, revives, uses, waystone drop,
      pack size, item/monster rarity, monster effectiveness, delirious, gem level.
    - Mod tier bounds: ``"t1 movement speed"``, ``"t1-t2 maximum life"``, ``"tier <= 2 chaos res"``.
    - Mod value thresholds: ``"movement speed >= 30"``, ``"+4 spell skills"``, ``"pack size >= 6"``.
    - Plain mod/stash keyword (EN/ZH): ``"movement speed"``, ``"移速"``, ``"Stellar Amulet"``.
    """
    s = raw.strip()
    if not s:
        return ParsedClauseSpec(raw=raw, kind="mod_keyword", query="")

    # 1. Explicit raw regex passthrough (never mangle).
    if is_raw_regex_spec(s):
        return ParsedClauseSpec(raw=raw, kind="raw_regex", query=strip_raw_regex_prefix(s))

    low = re.sub(r"\s+", " ", s.lower())

    # 2. Exact state keyword (e.g. "corrupted", "exceptional", "delirious").
    if low in _STATE_KEYWORDS or s in _STATE_KEYWORDS:
        state_key, _ = _STATE_KEYWORDS.get(low) or _STATE_KEYWORDS[s]
        return ParsedClauseSpec(raw=raw, kind="state", query=state_key)

    # 3. Tier-qualified mod (e.g. "t1 movement speed", "t1-t2 chaos resistance", "tier <= 2 life").
    m_tier = _TIER_RANGE_PREFIX_RE.match(s)
    if m_tier:
        if m_tier.group("t1"):
            t1 = int(m_tier.group("t1"))
            t2 = int(m_tier.group("t2")) if m_tier.group("t2") else t1
            tmin, tmax = min(t1, t2), max(t1, t2)
        else:
            t_hi = int(m_tier.group("tle") or m_tier.group("let"))
            tmin, tmax = 1, max(1, t_hi)
        return ParsedClauseSpec(
            raw=raw,
            kind="mod_tier",
            query=normalize_mod_query(m_tier.group("rest")),
            tier_min=tmin,
            tier_max=tmax,
        )

    # 4. Prefix +N skills shorthand (e.g., "+4 spell skills", "+5+ lightning spell skills").
    m_plus = _PLUS_PREFIX_RE.match(s)
    if m_plus:
        val = int(m_plus.group("val"))
        rest = m_plus.group("rest").strip()
        norm_rest = normalize_mod_query(rest)
        if "level of" not in norm_rest:
            norm_rest = f"to level of all {norm_rest}"
        return ParsedClauseSpec(
            raw=raw,
            kind="mod_value",
            query=norm_rest,
            min_val=val,
            max_val=None,
        )

    # 5. Prefix N%+ shorthand (e.g., "30%+ movement speed").
    m_pct = _PCT_PREFIX_RE.match(s)
    if m_pct:
        val = int(m_pct.group("val"))
        return ParsedClauseSpec(
            raw=raw,
            kind="mod_value",
            query=normalize_mod_query(m_pct.group("rest")),
            min_val=val,
            max_val=None,
        )

    # 6. Comparison suffix ("<key> >= <N>", "<key> <= <N>", "<key> == <N>").
    m_cmp = _CMP_SUFFIX_RE.match(s)
    if m_cmp:
        left_raw = m_cmp.group("left").strip()
        left_low = re.sub(r"\s+", " ", left_raw.lower())
        op = m_cmp.group("op")
        val = int(m_cmp.group("val"))
        min_v: int | None = None
        max_v: int | None = None
        if op == ">=":
            min_v = val
        elif op == ">":
            min_v = val + 1
        elif op == "<=":
            max_v = val
        elif op == "<":
            max_v = max(0, val - 1)
        else:
            min_v = val
            max_v = val

        hdr = _HEADER_KEY_ALIASES.get(left_low) or _HEADER_KEY_ALIASES.get(left_raw)
        if hdr is not None and _is_header_for_domain(hdr, domain):
            return ParsedClauseSpec(
                raw=raw,
                kind="header",
                header_key=hdr,
                min_val=min_v,
                max_val=max_v,
            )
        return ParsedClauseSpec(
            raw=raw,
            kind="mod_value",
            query=normalize_mod_query(left_raw),
            min_val=min_v,
            max_val=max_v,
        )

    # 7. Range suffix ("<key> <lo>-<hi>").
    m_rng = _RANGE_SUFFIX_RE.match(s)
    if m_rng:
        left_raw = m_rng.group("left").strip()
        left_low = re.sub(r"\s+", " ", left_raw.lower())
        lo_v, hi_v = int(m_rng.group("lo")), int(m_rng.group("hi"))
        if lo_v > hi_v:
            lo_v, hi_v = hi_v, lo_v
        hdr = _HEADER_KEY_ALIASES.get(left_low) or _HEADER_KEY_ALIASES.get(left_raw)
        if hdr is not None and _is_header_for_domain(hdr, domain):
            return ParsedClauseSpec(
                raw=raw,
                kind="header",
                header_key=hdr,
                min_val=lo_v,
                max_val=hi_v,
            )
        return ParsedClauseSpec(
            raw=raw,
            kind="mod_value",
            query=normalize_mod_query(left_raw),
            min_val=lo_v,
            max_val=hi_v,
        )

    # 8. Plain mod / stash keyword (with EN/ZH alias expansion).
    norm = normalize_mod_query(s)
    if is_raw_regex_spec(norm):
        return ParsedClauseSpec(raw=raw, kind="raw_regex", query=norm)
    return ParsedClauseSpec(raw=raw, kind="mod_keyword", query=norm)


def _is_header_for_domain(header_key: str, domain: RegexDomain) -> bool:
    """Disambiguate Waystone header stats (Pack Size / Item Rarity) from Tablet/Item mods."""
    if header_key not in _WAYSTONE_ONLY_HEADERS:
        return True
    return domain in ("waystone", "auto")


def compile_header_regex(
    header_key: str,
    min_val: int | None = None,
    max_val: int | None = None,
    *,
    compact: bool = False,
    round_down_10: bool = False,
) -> str:
    """Compile an exact PoE2 tooltip header regex for numeric item properties."""
    rng = compile_int_range_regex(
        min_val, max_val, round_down_10=round_down_10, compact=compact, wrap=True
    )

    if header_key == "ilvl":
        anchor = "m level: " if compact else "item level: "
        return rf"{anchor}{rng}\b"

    if header_key == "req_level":
        anchor = "es: level " if compact else "requires: level "
        return rf"{anchor}{rng}\b"

    if header_key == "quality":
        # Matches `Quality: +20% (augmented)` and `Quality (Attack Modifiers): +20%`
        anchor = r"ty.*: \+" if compact else r"quality.*: \+"
        return rf"{anchor}{rng}%"

    if header_key == "sockets":
        need = max(1, min_val or 1)
        if need == 1:
            return r"sockets: [sg]"
        if need == 2:
            return r"sockets: [sg] [sg]"
        return rf"sockets: ([sg] ){{{need - 1}}}[sg]"

    if header_key == "tier":
        # Matches BOTH `Waystone (Tier 15)` (live 0.5.5 tooltip) AND `Waystone Tier: 15`
        if compact:
            return rf"tier:? {rng}\b"
        return rf"waystone \(?tier:? {rng}\b"

    if header_key == "revives":
        anchor = "le: " if compact else "revives available: "
        return rf"{anchor}{rng}\b"

    if header_key == "uses":
        # Real PoE2 Tablet tooltip line: `10 uses remaining` / `17 uses remaining`
        anchor = " uses" if compact else " uses remaining"
        return rf"\b{rng}{anchor}"

    if header_key == "waystone_drop":
        if compact:
            return rf"ce:..{rng}"
        return rf"waystone drop chance: \+{rng}%"

    if header_key == "pack_size":
        if compact:
            return rf"ze:..{rng}"
        return rf"pack size: \+{rng}%"

    if header_key == "item_rarity":
        if compact:
            return rf"m rarity:..{rng}"
        return rf"item rarity: \+{rng}%"

    if header_key == "monster_rarity":
        if compact:
            return rf"r rarity:..{rng}"
        return rf"monster rarity: \+{rng}%"

    if header_key == "monster_effectiveness":
        if compact:
            return rf"veness:..{rng}"
        return rf"monster effectiveness: \+{rng}%"

    if header_key == "magic_monsters":
        return rf"magic monsters: \+{rng}%"

    if header_key == "rare_monsters":
        return rf"rare monsters: \+{rng}%"

    if header_key == "delirious":
        return rf"\b{rng}% delirious"

    if header_key == "gem_level":
        # Matches BOTH active/meta gems (`^Level: 20 (Max)`) AND Uncut Gems (`(Level 20)`)
        # without colliding with `Item Level:` or `Requires: Level`.
        return rf"(^level: |\(level ){rng}\b"

    raise ValueError(f"Unsupported header key: {header_key!r}")


def match_catalog_rows(
    query: str,
    rows: Sequence[ModTierRow],
) -> list[ModTierRow]:
    """Find all SQLite `ModTierRow`s matching *query* cleanly (preferring exact stat phrases)."""
    ql = re.sub(r"\s+", " ", query.strip().lower())
    if not ql:
        return []

    tokens = [t for t in ql.split(" ") if t]
    exact_stat_hits: list[ModTierRow] = []
    token_stat_hits: list[ModTierRow] = []
    meta_hits: list[ModTierRow] = []

    for r in rows:
        st_low = _sanitize_stat_text(r.stat_text).lower()
        if ql in st_low:
            exact_stat_hits.append(r)
            continue
        if len(tokens) > 1 and all(tok in st_low for tok in tokens):
            token_stat_hits.append(r)
            continue
        meta_hay = f"{r.mod_type} {r.affix_name}".lower()
        if ql in meta_hay:
            meta_hits.append(r)

    if exact_stat_hits:
        # When a broad phrase like "maximum life" matches both pure "+X to maximum Life"
        # and hybrid "+X to maximum Life\n+Y to Armour" or "increased maximum Life", keep
        # them all unless the query already specifies "to " or "increased ".
        return exact_stat_hits
    if token_stat_hits:
        return token_stat_hits
    return meta_hits


def _build_value_constrained_stat_regex(
    matched_rows: Sequence[ModTierRow],
    min_val: int | None,
    max_val: int | None,
    *,
    compact: bool = False,
    round_down_10: bool = False,
) -> tuple[str, list[str]]:
    """Build an exact PoE2 regex for a mod template with numeric roll constraints.

    Inspects the actual SQLite stat line(s) (e.g. ``+(24-27)% to Chaos Resistance``,
    ``(30-35)% increased Movement Speed``, ``+(1-5) to Level of all Spell Skills``)
    and replaces the roll placeholder with an exact integer-range regex anchored by
    the stat's real punctuation (``+``, ``%``, ``\\b``) and unambiguous wording.
    """
    warnings: list[str] = []
    # Group templates and track aggregate min/max bounds per unique stat template.
    tmpl_bounds: dict[str, tuple[str, int | None, int | None]] = {}
    max_possible: int | None = None
    min_possible: int | None = None

    for r in matched_rows:
        first_line = _sanitize_stat_text(r.stat_text).splitlines()[0].strip()
        if not first_line:
            continue
        if r.primary_lo is not None:
            min_possible = r.primary_lo if min_possible is None else min(min_possible, r.primary_lo)
        if r.primary_hi is not None:
            max_possible = r.primary_hi if max_possible is None else max(max_possible, r.primary_hi)
        tmpl = _NUM_RANGE_ROLL_RE.sub("#", first_line)
        if "#" not in tmpl:
            tmpl = _SINGLE_NUM_RE.sub(
                lambda m: f"{m.group('sign') or ''}#{m.group('pct') or ''}",
                tmpl,
                count=1,
            )
        if "#" not in tmpl:
            continue
        tmpl_key = tmpl.lower()
        prev = tmpl_bounds.get(tmpl_key)
        if prev is None:
            tmpl_bounds[tmpl_key] = (tmpl, r.primary_lo, r.primary_hi)
        else:
            p_t, p_lo, p_hi = prev
            new_lo = (
                r.primary_lo
                if p_lo is None
                else (p_lo if r.primary_lo is None else min(p_lo, r.primary_lo))
            )
            new_hi = (
                r.primary_hi
                if p_hi is None
                else (p_hi if r.primary_hi is None else max(p_hi, r.primary_hi))
            )
            tmpl_bounds[tmpl_key] = (p_t, new_lo, new_hi)

    templates = list(tmpl_bounds.values())
    # If min_val is set, prefer templates whose natural roll range can actually reach min_val.
    if min_val is not None:
        reachable = [t for t in templates if t[2] is None or t[2] >= min_val]
        if reachable:
            templates = reachable
    if max_val is not None:
        reachable = [t for t in templates if t[1] is None or t[1] <= max_val]
        if reachable:
            templates = reachable

    if min_val is not None and max_possible is not None and min_val > max_possible:
        warnings.append(
            f"Requested threshold >={min_val} exceeds max natural SQLite roll "
            f"({max_possible}) in scope."
        )
    if max_val is not None and min_possible is not None and max_val < min_possible:
        warnings.append(
            f"Requested threshold <={max_val} is below min natural SQLite roll "
            f"({min_possible}) in scope."
        )

    rng = compile_int_range_regex(
        min_val, max_val, round_down_10=round_down_10, compact=compact, wrap=True
    )
    if not templates:
        # Fallback if mod has no numeric roll in DB
        return rng, warnings

    # Prefer the shortest, cleanest primary template(s) (e.g. `+X to maximum Life`).
    # Keep distinct meaningful templates up to 3 (e.g. flat vs % if query was ambiguous).
    templates.sort(key=lambda t: (len(t[0]), t[0]))
    patterns: list[str] = []
    seen_pats: set[str] = set()
    for tmpl, _, _ in templates[:3]:
        idx = tmpl.index("#")
        before = tmpl[:idx]
        after = tmpl[idx + 1 :]

        has_plus = before.endswith("+")
        has_minus = before.endswith("-")
        before_prefix = before[:-1] if (has_plus or has_minus) else before
        has_pct = after.startswith("%")
        after_suffix = after[1:] if has_pct else after

        # Build left anchor
        left_parts: list[str] = []
        clean_before = before_prefix.strip().lower()
        if clean_before:
            # Keep concise distinguishing prefix (last 2 words in compact mode, full in normal)
            b_words = clean_before.split()
            b_keep = " ".join(b_words[-2:]) if (compact and len(b_words) > 2) else clean_before
            left_parts.append(re.escape(b_keep).replace(r"\ ", " ") + " ")
        if has_plus:
            left_parts.append(r"\+")
        elif has_minus:
            left_parts.append("-")
        elif not clean_before:
            left_parts.append(r"\b")

        # Build right anchor
        right_parts: list[str] = []
        if has_pct:
            right_parts.append("%")
        else:
            right_parts.append(r"\b")
        clean_after = after_suffix.strip().lower()
        if clean_after:
            # Keep exact distinguishing stat suffix (shortened slightly in compact mode)
            a_words = clean_after.split()
            if compact and len(a_words) > 4:
                a_keep = " ".join(a_words[:4])
            else:
                a_keep = clean_after
            right_parts.append(" " + re.escape(a_keep).replace(r"\ ", " "))

        pat = "".join(left_parts) + rng + "".join(right_parts)
        if pat not in seen_pats:
            seen_pats.add(pat)
            patterns.append(pat)

    combined = "|".join(patterns)
    return (wrap_regex_group(combined) if len(patterns) > 1 else combined), warnings


def compile_tier_or_value_mod(
    spec: ParsedClauseSpec,
    scope_rows: Sequence[ModTierRow],
    *,
    compact: bool = False,
    round_down_10: bool = False,
) -> tuple[str, list[str], str | None, list[str]]:
    """Compile `mod_tier`/`mod_value` into `(pattern, samples, range_label, warnings)`."""
    matched = match_catalog_rows(spec.query, scope_rows)
    warnings: list[str] = []

    if not matched:
        # Clean fallback when SQLite has no matching row for this specific scope.
        rng = compile_int_range_regex(spec.min_val, spec.max_val, round_down_10=round_down_10)
        q_lit = re.escape(spec.query).replace(r"\ ", " ")
        warnings.append(
            f"No SQLite mod_tiers row matched {spec.query!r} in current scope; "
            "emitted fallback pattern."
        )
        return rf"\b{rng}%?.*{q_lit}", [], None, warnings

    if spec.kind == "mod_tier":
        assert spec.tier_min is not None and spec.tier_max is not None
        # Prefer normal-pool rows for canonical display_tier bounds.
        normal_matched = [r for r in matched if r.source_pool == "normal"] or list(matched)
        tier_rows = [
            r
            for r in normal_matched
            if spec.tier_min <= r.display_tier <= spec.tier_max and r.primary_lo is not None
        ]
        if not tier_rows:
            avail = sorted({r.display_tier for r in normal_matched if r.display_tier > 0})
            warnings.append(
                f"No T{spec.tier_min}–T{spec.tier_max} rows for {spec.query!r} "
                f"(available tiers: {avail[:8]})."
            )
            tier_rows = normal_matched

        los = [r.primary_lo for r in tier_rows if r.primary_lo is not None]
        his = [r.primary_hi for r in tier_rows if r.primary_hi is not None]
        lo_v = min(los) if los else None
        hi_v = max(his) if his else None
        pat, val_warns = _build_value_constrained_stat_regex(
            tier_rows, lo_v, hi_v, compact=compact, round_down_10=round_down_10
        )
        warnings.extend(val_warns)
        samples = list(
            dict.fromkeys(_sanitize_stat_text(r.stat_text).splitlines()[0] for r in tier_rows)
        )[:6]
        rng_lbl = (
            f"T{spec.tier_min}"
            + (f"-T{spec.tier_max}" if spec.tier_max != spec.tier_min else "")
            + (f" ({lo_v}-{hi_v})" if lo_v is not None and hi_v is not None else "")
        )
        return pat, samples, rng_lbl, warnings

    # mod_value
    pat, val_warns = _build_value_constrained_stat_regex(
        matched, spec.min_val, spec.max_val, compact=compact, round_down_10=round_down_10
    )
    warnings.extend(val_warns)
    samples = list(
        dict.fromkeys(_sanitize_stat_text(r.stat_text).splitlines()[0] for r in matched)
    )[:6]
    if spec.min_val is not None and spec.max_val is not None:
        rng_lbl = f"{spec.min_val}-{spec.max_val}"
    elif spec.min_val is not None:
        rng_lbl = f">={spec.min_val}"
    elif spec.max_val is not None:
        rng_lbl = f"<={spec.max_val}"
    else:
        rng_lbl = None
    return pat, samples, rng_lbl, warnings
