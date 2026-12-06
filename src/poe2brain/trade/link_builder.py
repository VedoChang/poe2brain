# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""General-purpose PoE2 Trade2 search & bulk exchange link builder."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import Field

from poe2brain.config import (
    CN_MARKET_URL,
    DEFAULT_LEAGUE,
    GGG_TRADE2_WEB_BASE_URL,
    GameRealm,
    get_game_realm,
    normalize_league_name,
)
from poe2brain.models.common import Poe2Model
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import resolve_slot_or_category
from poe2brain.trade.stat_matcher import (
    MatchedStat,
    NaturalStatCandidate,
    cap_unauth_stat_groups,
    match_mod_line,
    resolve_natural_stat,
)
from poe2brain.trade.trade2_client import (
    VALID_STATUS_OPTIONS,
    Trade2Client,
    build_trade_url,
)

GGG_TRADE2_EXCHANGE_WEB_BASE_URL: str = "https://www.pathofexile.com/trade2/exchange/poe2"

VALID_RARITY_OPTIONS: frozenset[str] = frozenset(
    {"normal", "magic", "rare", "unique", "uniquefoil", "nonunique"}
)
VALID_INDEXED_OPTIONS: frozenset[str] = frozenset(
    {"1hour", "3hours", "12hours", "1day", "3days", "1week", "2weeks", "1month", "2months"}
)
VALID_SALE_TYPE_OPTIONS: frozenset[str] = frozenset({"any", "priced_with_info", "unpriced"})
VALID_PRICE_CURRENCIES: frozenset[str] = frozenset(
    {
        "exalted_divine",
        "aug",
        "transmute",
        "exalted",
        "regal",
        "chaos",
        "vaal",
        "alch",
        "divine",
        "annul",
        "mirror",
    }
)
VALID_ULTIMATUM_HINTS: frozenset[str] = frozenset({"Victorious", "Cowardly", "Deadly"})

SORT_PRESETS: dict[str, dict[str, str]] = {
    "price_asc": {"price": "asc"},
    "price_desc": {"price": "desc"},
    "weight_desc": {"statgroup.0": "desc"},
    "dps_desc": {"dps": "desc"},
    "pdps_desc": {"pdps": "desc"},
    "edps_desc": {"edps": "desc"},
    "es_desc": {"es": "desc"},
    "ar_desc": {"ar": "desc"},
    "ev_desc": {"ev": "desc"},
    "ilvl_desc": {"ilvl": "desc"},
    "indexed_desc": {"indexed": "desc"},
}

_COMMON_EXCHANGE_SLUGS: dict[str, str] = {
    "ex": "exalted",
    "exalt": "exalted",
    "exalted": "exalted",
    "exalted orb": "exalted",
    "崇高": "exalted",
    "崇高石": "exalted",
    "div": "divine",
    "divine": "divine",
    "divine orb": "divine",
    "神圣": "divine",
    "神圣石": "divine",
    "c": "chaos",
    "chaos": "chaos",
    "chaos orb": "chaos",
    "混沌": "chaos",
    "混沌石": "chaos",
    "alch": "alch",
    "orb of alchemy": "alch",
    "alchemy": "alch",
    "regal": "regal",
    "regal orb": "regal",
    "vaal": "vaal",
    "vaal orb": "vaal",
    "瓦尔宝珠": "vaal",
    "annul": "annul",
    "orb of annulment": "annul",
    "剥离石": "annul",
    "mirror": "mirror",
    "mirror of kalandra": "mirror",
    "卡兰德的魔镜": "mirror",
    "chance": "chance",
    "orb of chance": "chance",
    "aug": "aug",
    "orb of augmentation": "aug",
    "transmute": "transmute",
    "orb of transmutation": "transmute",
    "wisdom": "wisdom",
    "scroll of wisdom": "wisdom",
    "artificer": "artificers-orb",
    "artificer's orb": "artificers-orb",
    "gcp": "gemcutters-prism",
    "gemcutter's prism": "gemcutters-prism",
    "bauble": "glassblowers-bauble",
    "glassblower's bauble": "glassblowers-bauble",
    "scrap": "armourers-scrap",
    "whetstone": "blacksmiths-whetstone",
    "etcher": "arcanists-etcher",
    "fracturing orb": "fracturing-orb",
    "breachstone": "breachstone",
    "simulacrum": "simulacrum",
}

_RARITY_ALIASES: dict[str, str] = {
    "normal": "normal",
    "white": "normal",
    "普通": "normal",
    "白装": "normal",
    "magic": "magic",
    "blue": "magic",
    "魔法": "magic",
    "蓝装": "magic",
    "rare": "rare",
    "yellow": "rare",
    "稀有": "rare",
    "黄装": "rare",
    "unique": "unique",
    "传奇": "unique",
    "暗金": "unique",
    "foil": "uniquefoil",
    "uniquefoil": "uniquefoil",
    "nonunique": "nonunique",
    "non-unique": "nonunique",
}

_PRICE_STRING_RE = re.compile(
    r"^\s*(?P<amt>\d+(?:\.\d+)?)\s*(?P<unit>mirror|annul|divine|div|d|chaos|c|exalted|ex|e|vaal|alch|regal|aug|transmute)?\s*$",
    re.I,
)
_TIER_PREFIX_RE = re.compile(
    r"^(?:t(?:ier)?\s*(?P<t1>\d+)(?:\s*[-–]\s*t?(?P<t2>\d+))?|"
    r"t(?:ier)?\s*<=\s*(?P<tle>\d+)|"
    r"<=\s*t(?P<let>\d+))\s+(?P<rest>.+)$",
    re.I,
)
_CMP_SUFFIX_RE = re.compile(
    r"^(?P<left>.+?)\s*(?P<op>>=|<=|==|=|>|<)\s*(?P<val>[+-]?\d+(?:\.\d+)?)%?\s*$"
)
_RANGE_SUFFIX_RE = re.compile(
    r"^(?P<left>.+?)\s+(?P<lo>\d+(?:\.\d+)?)\s*[-–]\s*(?P<hi>\d+(?:\.\d+)?)%?\s*$"
)
_PLUS_PREFIX_RE = re.compile(r"^\+(?P<val>\d+(?:\.\d+)?)\+?\s+(?P<rest>.+)$")
_PCT_PREFIX_RE = re.compile(r"^(?P<val>\d+(?:\.\d+)?)%\+?\s+(?P<rest>.+)$")
_WEIGHT_SUFFIX_RE = re.compile(r"^(?P<left>.+?)\s*\*\s*(?P<weight>[+-]?\d+(?:\.\d+)?)\s*$")
_DOMAIN_PREFIX_RE = re.compile(
    r"^(?P<dom>explicit|implicit|fractured|desecrated|rune|enchant|crafted|sanctum|skill|pseudo)\s*:\s*(?P<rest>.+)$",
    re.I,
)
_RANGE_ROLL_NUMS_RE = re.compile(r"\((?P<lo>\d+(?:\.\d+)?)\s*-\s*(?P<hi>\d+(?:\.\d+)?)\)")
_SINGLE_ROLL_NUM_RE = re.compile(r"(?<!\d)(?P<val>\d+(?:\.\d+)?)")

# Map official Trade2 category options to SQLite ModCatalog base_group_slug prefixes
_TRADE_CAT_TO_MOD_SLUGS: dict[str, tuple[str, ...]] = {
    "accessory.ring": ("Rings",),
    "accessory.amulet": ("Amulets",),
    "accessory.belt": ("Belts",),
    "armour.boots": ("Boots_",),
    "armour.gloves": ("Gloves_",),
    "armour.helmet": ("Helmets_",),
    "armour.chest": ("Body_Armours_",),
    "armour.shield": ("Shields_",),
    "armour.buckler": ("Bucklers",),
    "armour.focus": ("Foci",),
    "armour.quiver": ("Quivers",),
    "weapon.bow": ("Bows",),
    "weapon.crossbow": ("Crossbows",),
    "weapon.wand": ("Wands",),
    "weapon.sceptre": ("Sceptres",),
    "weapon.staff": ("Staves",),
    "weapon.warstaff": ("Quarterstaves",),
    "weapon.spear": ("Spears",),
    "weapon.flail": ("Flails",),
    "weapon.talisman": ("Talismans",),
    "weapon.claw": ("Claws",),
    "weapon.dagger": ("Daggers",),
    "weapon.onesword": ("One_Hand_Swords",),
    "weapon.twosword": ("Two_Hand_Swords",),
    "weapon.oneaxe": ("One_Hand_Axes",),
    "weapon.twoaxe": ("Two_Hand_Axes",),
    "weapon.onemace": ("One_Hand_Maces",),
    "weapon.twomace": ("Two_Hand_Maces",),
    "flask.life": ("Life_Flasks",),
    "flask.mana": ("Mana_Flasks",),
    "flask.charm": ("Charms",),
    "jewel": ("Ruby", "Emerald", "Sapphire", "Diamond", "Time-Lost_"),
    "map.waystone": ("Waystones_",),
    "map.tablet": ("_Tablet",),
    "sanctum.relic": ("_Relic",),
}


class ResolvedStatFilter(Poe2Model):
    raw: str
    label: str
    domain: str
    trade_ids: list[str] = Field(default_factory=list)
    min: float | None = None
    max: float | None = None
    weight: float | None = None
    option: int | str | None = None
    resolved_tier: str | None = None
    equipment_filter_key: str | None = None
    group_type: Literal["and", "count", "weight", "not", "property"] = "and"


class TradeStatSearchHit(Poe2Model):
    ref: str
    domain: str
    trade_ids: list[str] = Field(default_factory=list)
    score: float
    option_value: int | str | None = None
    equipment_filter_key: str | None = None
    ambiguous_local_global: bool = False


class TradePresetSummary(Poe2Model):
    name: str
    aliases: list[str] = Field(default_factory=list)
    category: str | None = None
    description: str


class TradeLinkSampleListing(Poe2Model):
    listing_id: str
    label: str
    price_amount: float
    price_currency: str
    price_exalted: float
    sale_type: str
    gold_fee: int | None = None
    item_level: int | None = None
    corrupted: bool = False
    mods: list[str] = Field(default_factory=list)


class TradeLinkResult(Poe2Model):
    mode: Literal["search", "exchange"] = "search"
    league: str = DEFAULT_LEAGUE
    realm: str = "international"
    preset: str | None = None
    trade_url: str
    prefilled_url: str
    verified: bool = False
    query_id: str | None = None
    total_matches: int | None = None
    inexact: bool = False
    category: str | None = None
    base_type: str | None = None
    unique_name: str | None = None
    status: str = "securable"
    resolved_filters: list[ResolvedStatFilter] = Field(default_factory=list)
    trade2_query: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    warnings: list[str] = Field(default_factory=list)
    sample_listings: list[TradeLinkSampleListing] = Field(default_factory=list)
    cn_market_url: str | None = None
    cn_filter_guide: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class TradeLinkPreset:
    name: str
    aliases: tuple[str, ...]
    description: str
    category: str | None = None
    rarity: str | None = "nonunique"
    stats: tuple[str, ...] = ()
    any_stats: tuple[str, ...] = ()
    min_any_match: int | None = None
    min_ilvl: int | None = None
    min_pdps: float | None = None
    min_es: int | None = None
    min_map_tier: int | None = None
    min_map_bonus: int | None = None
    min_pack_size: int | None = None
    corrupted: bool | None = None
    mirrored: bool | None = None
    sanctified: bool | None = None
    fractured: bool | None = None
    sort: str | None = None


_FLAT_ATTACK_POOL: tuple[str, ...] = (
    "flat phys",
    "flat fire",
    "flat cold",
    "flat lightning",
)

TRADE_LINK_PRESETS: dict[str, TradeLinkPreset] = {
    "triple_flat_ring": TradeLinkPreset(
        name="triple_flat_ring",
        aliases=("3_flat_ring", "3flat_ring", "tri_flat_ring", "三点伤戒指"),
        description="Ring with at least 3 flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="accessory.ring",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=3,
    ),
    "double_flat_ring": TradeLinkPreset(
        name="double_flat_ring",
        aliases=("2_flat_ring", "2flat_ring", "双点伤戒指"),
        description="Ring with at least 2 flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="accessory.ring",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=2,
    ),
    "triple_flat_gloves": TradeLinkPreset(
        name="triple_flat_gloves",
        aliases=("3_flat_gloves", "tri_flat_gloves", "三点伤手套"),
        description="Gloves with 3+ flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="armour.gloves",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=3,
    ),
    "triple_flat_quiver": TradeLinkPreset(
        name="triple_flat_quiver",
        aliases=("3_flat_quiver", "tri_flat_quiver", "三点伤箭袋"),
        description="Quiver with 3+ flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="armour.quiver",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=3,
    ),
    "tri_res_life": TradeLinkPreset(
        name="tri_res_life",
        aliases=("triple_res_life", "三抗生命"),
        description="Non-unique gear with 3+ resistances and >=80 total Life.",
        category=None,
        rarity="nonunique",
        stats=("total resistances >= 3", "total life >= 80"),
    ),
    "ms_boots": TradeLinkPreset(
        name="ms_boots",
        aliases=("movement_boots", "移速鞋"),
        description="Uncorrupted boots with >=30% Movement Speed.",
        category="armour.boots",
        rarity="nonunique",
        stats=("movement speed >= 30",),
        corrupted=False,
    ),
    "caster_amulet": TradeLinkPreset(
        name="caster_amulet",
        aliases=("spell_amulet", "法术项链"),
        description="Amulet with +3 to Level of all Spell Skills (or elemental spell skills).",
        category="accessory.amulet",
        rarity="nonunique",
        any_stats=(
            "spell skills >= 3",
            "lightning spell skills >= 3",
            "fire spell skills >= 3",
            "cold spell skills >= 3",
            "chaos spell skills >= 3",
        ),
        min_any_match=1,
    ),
    "spirit_amulet": TradeLinkPreset(
        name="spirit_amulet",
        aliases=("精魂项链",),
        description="Amulet with >=40 Spirit.",
        category="accessory.amulet",
        rarity="nonunique",
        stats=("spirit >= 40",),
    ),
    "pdps_bow": TradeLinkPreset(
        name="pdps_bow",
        aliases=("物理弓",),
        description="Non-unique Bow with >=400 Physical DPS, sorted by pDPS desc.",
        category="weapon.bow",
        rarity="nonunique",
        min_pdps=400.0,
        sort="pdps_desc",
    ),
    "es_chest": TradeLinkPreset(
        name="es_chest",
        aliases=("护盾衣",),
        description="Non-unique Body Armour with >=600 Energy Shield, sorted by ES desc.",
        category="armour.chest",
        rarity="nonunique",
        min_es=600,
        sort="es_desc",
    ),
    "craft_base": TradeLinkPreset(
        name="craft_base",
        aliases=("crafting_base", "底材"),
        description="Clean ilvl 81+ uncorrupted, unmirrored, unsanctified crafting base.",
        category=None,
        rarity="nonunique",
        min_ilvl=81,
        corrupted=False,
        mirrored=False,
        sanctified=False,
    ),
    "fractured_base": TradeLinkPreset(
        name="fractured_base",
        aliases=("破裂底材",),
        description="Uncorrupted ilvl 81+ fractured non-unique crafting base.",
        category=None,
        rarity="nonunique",
        min_ilvl=81,
        fractured=True,
        corrupted=False,
        mirrored=False,
    ),
    "waystone_juice": TradeLinkPreset(
        name="waystone_juice",
        aliases=("juiced_waystone", "高收益引路石"),
        description="Tier 15+ Waystones with >=100% Waystone Drop Chance and >=20% Pack Size.",
        category="map.waystone",
        rarity="nonunique",
        min_map_tier=15,
        min_map_bonus=100,
        min_pack_size=20,
    ),
    "tablet_juice": TradeLinkPreset(
        name="tablet_juice",
        aliases=("juiced_tablet", "高收益石板"),
        description="Precursor Tablets with >=8 uses remaining.",
        category="map.tablet",
        rarity="nonunique",
        stats=("uses remaining >= 8",),
    ),
}

_PRESET_ALIAS_MAP: dict[str, str] = {}
for _p_name, _p_spec in TRADE_LINK_PRESETS.items():
    _PRESET_ALIAS_MAP[_p_name.lower()] = _p_name
    for _al in _p_spec.aliases:
        _PRESET_ALIAS_MAP[_al.lower()] = _p_name


def list_trade_presets() -> list[TradePresetSummary]:
    """Return compact summaries of all built-in trade link presets."""
    return [
        TradePresetSummary(
            name=spec.name,
            aliases=list(spec.aliases),
            category=spec.category,
            description=spec.description,
        )
        for spec in TRADE_LINK_PRESETS.values()
    ]


def search_trade_stats(
    query: str,
    *,
    category: str | None = None,
    domain: str = "explicit",
    limit: int = 10,
    bundle: EE2Bundle | None = None,
) -> list[TradeStatSearchHit]:
    """Search official PoE2 Trade2 stat IDs (including option values and equipment filters)."""
    cands = resolve_natural_stat(
        query,
        domain=domain,
        category=category,
        limit=max(1, min(limit, 30)),
        bundle=bundle,
    )
    return [
        TradeStatSearchHit(
            ref=c.ref,
            domain=c.domain,
            trade_ids=list(c.trade_ids),
            score=c.score,
            option_value=c.option_value,
            equipment_filter_key=c.equipment_filter_key,
            ambiguous_local_global=c.ambiguous_local_global,
        )
        for c in cands
    ]


def build_prefilled_trade_url(
    league: str,
    trade2_query: Mapping[str, Any],
    *,
    web_base_url: str = GGG_TRADE2_WEB_BASE_URL,
) -> str:
    """Build a stateless Trade2 web search URL using the official `?q=<json>` parameter."""
    enc_league = quote(normalize_league_name(league), safe="")
    compact = json.dumps(trade2_query, separators=(",", ":"), ensure_ascii=True)
    return f"{web_base_url.rstrip('/')}/{enc_league}?q={quote(compact, safe='')}"


def build_exchange_trade_url(
    league: str,
    *,
    query_id: str | None = None,
    exchange_payload: Mapping[str, Any] | None = None,
    web_base_url: str = GGG_TRADE2_EXCHANGE_WEB_BASE_URL,
) -> str:
    """Build a PoE2 Trade2 bulk exchange URL (short `query_id` or stateless `?q=`)."""
    enc_league = quote(normalize_league_name(league), safe="")
    base = f"{web_base_url.rstrip('/')}/{enc_league}"
    if query_id:
        return f"{base}/{query_id}"
    if exchange_payload is not None:
        compact = json.dumps(exchange_payload, separators=(",", ":"), ensure_ascii=True)
        return f"{base}?q={quote(compact, safe='')}"
    return base


def _parse_price_bound(
    raw: float | int | str | None,
) -> tuple[float | None, str | None]:
    """Parse `'5d'`, `'200ex'`, `'50c'`, or float into `(amount, explicit_currency)`."""
    if raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not (0 < val < math.inf):
            raise ValueError("Price bound must be positive and finite.")
        return val, None
    s = str(raw).strip()
    if not s:
        return None, None
    m = _PRICE_STRING_RE.match(s)
    if not m:
        raise ValueError(f"Unrecognized price value {raw!r}; use e.g. '200', '5d', '50c', '100ex'.")
    amt = float(m.group("amt"))
    if not (0 < amt < math.inf):
        raise ValueError("Price bound must be positive and finite.")
    unit_raw = (m.group("unit") or "").lower()
    if unit_raw in ("d", "div", "divine"):
        return amt, "divine"
    if unit_raw in ("c", "chaos"):
        return amt, "chaos"
    if unit_raw in ("e", "ex", "exalted"):
        # Omit explicit currency option for Exalted so GGG compares Exalted Orb Equivalent
        # across Divine and Exalted listings unless price_currency="exalted" is passed.
        return amt, None
    if unit_raw in VALID_PRICE_CURRENCIES:
        return amt, unit_raw
    return amt, None


def _resolve_exchange_slug(name: str, bundle: EE2Bundle) -> str:
    raw = name.strip()
    if not raw:
        raise ValueError("Exchange item name cannot be empty.")
    low = raw.lower()
    if low in _COMMON_EXCHANGE_SLUGS:
        return _COMMON_EXCHANGE_SLUGS[low]
    if raw in bundle.trade_tag_by_name:
        return bundle.trade_tag_by_name[raw]
    if low in bundle.trade_tag_by_name:
        return bundle.trade_tag_by_name[low]
    # Slugify fallback (matches official GGG static IDs like 'omen-of-whittling')
    slug = re.sub(r"['’]", "", low)
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    if not slug:
        raise ValueError(f"Could not resolve Trade2 exchange slug for {name!r}.")
    return slug


def _resolve_mod_tier_floor(
    stat_ref: str,
    trade_cat: str | None,
    tier_min: int,
    tier_max: int,
) -> tuple[float | None, str | None]:
    """Compute exact Trade2 numeric minimum roll for a tier range (e.g. T1-T2) from SQLite."""
    from poe2brain.knowledge.regex.catalog import get_mod_catalog

    cat = get_mod_catalog()
    prefixes = _TRADE_CAT_TO_MOD_SLUGS.get(trade_cat or "", ())
    if prefixes:
        slugs = [
            s
            for s in cat.all_slugs
            if any(
                s == p or s.startswith(p) or (p.startswith("_") and s.endswith(p)) for p in prefixes
            )
        ]
    else:
        slugs = list(cat.all_slugs)

    ref_norm = re.sub(r"\s+", " ", stat_ref.strip().lower()).lstrip("+")

    def _template_of(stat_text: str) -> str:
        t = _RANGE_ROLL_NUMS_RE.sub("#", stat_text)
        t = _SINGLE_ROLL_NUM_RE.sub("#", t)
        return re.sub(r"\s+", " ", t.strip().lower()).lstrip("+")

    matched_mins: list[float] = []
    matched_tiers: set[int] = set()

    for slug in slugs:
        for row in cat.by_slug.get(slug, ()):
            if not (tier_min <= row.display_tier <= tier_max):
                continue
            if _template_of(row.stat_text) != ref_norm:
                continue
            range_hits = _RANGE_ROLL_NUMS_RE.findall(row.stat_text)
            if len(range_hits) == 2:
                # Adds (lo1-hi1) to (lo2-hi2) ... Damage -> Trade2 filters by average (lo1 + lo2)/2
                lo_avg = (float(range_hits[0][0]) + float(range_hits[1][0])) / 2.0
                matched_mins.append(lo_avg)
                matched_tiers.add(row.display_tier)
            elif len(range_hits) == 1:
                matched_mins.append(float(range_hits[0][0]))
                matched_tiers.add(row.display_tier)
            elif row.primary_lo is not None:
                matched_mins.append(float(row.primary_lo))
                matched_tiers.add(row.display_tier)

    if not matched_mins:
        return None, None

    floor_val = min(matched_mins)
    if floor_val.is_integer():
        floor_val = float(int(floor_val))
    else:
        floor_val = round(floor_val, 2)
    tier_lbl = (
        f"T{min(matched_tiers)}"
        if len(matched_tiers) == 1
        else f"T{min(matched_tiers)}-T{max(matched_tiers)}"
    )
    return floor_val, f"{tier_lbl} (>={floor_val:g})"


@dataclass
class _ParsedStatSpec:
    raw: str
    query: str
    domain: str | None = None
    min_val: float | None = None
    max_val: float | None = None
    weight: float | None = None
    tier_min: int | None = None
    tier_max: int | None = None


def _parse_stat_spec(item: Any, *, expect_weight: bool = False) -> _ParsedStatSpec:
    if isinstance(item, Mapping):
        q = str(item.get("stat") or item.get("id") or item.get("query") or "").strip()
        if not q:
            raise ValueError(f"Stat constraint mapping missing 'stat' or 'id': {item!r}")
        dom = str(item["domain"]).strip().lower() if item.get("domain") else None
        return _ParsedStatSpec(
            raw=q,
            query=f"{dom}:{q}" if (dom and ":" not in q and "." not in q) else q,
            domain=dom,
            min_val=float(item["min"]) if item.get("min") is not None else None,
            max_val=float(item["max"]) if item.get("max") is not None else None,
            weight=float(item["weight"]) if item.get("weight") is not None else None,
            tier_min=int(item["tier_min"]) if item.get("tier_min") is not None else None,
            tier_max=int(item["tier_max"]) if item.get("tier_max") is not None else None,
        )
    if isinstance(item, tuple):
        if expect_weight and len(item) == 2:
            return _ParsedStatSpec(
                raw=f"{item[0]}*{item[1]}", query=str(item[0]), weight=float(item[1])
            )
        if len(item) == 3:
            return _ParsedStatSpec(
                raw=str(item[0]),
                query=str(item[0]),
                min_val=float(item[1]) if item[1] is not None else None,
                max_val=float(item[2]) if item[2] is not None else None,
            )
        if len(item) == 2:
            return _ParsedStatSpec(
                raw=str(item[0]),
                query=str(item[0]),
                min_val=float(item[1]) if item[1] is not None else None,
            )
        raise ValueError(f"Unsupported stat constraint tuple: {item!r}")

    raw_s = str(item).strip()
    if not raw_s:
        raise ValueError("Stat constraint cannot be empty.")

    work = raw_s
    weight: float | None = None
    if expect_weight:
        wm = _WEIGHT_SUFFIX_RE.match(work)
        if wm:
            work = wm.group("left").strip()
            weight = float(wm.group("weight"))
        else:
            weight = 1.0

    domain: str | None = None
    dm = _DOMAIN_PREFIX_RE.match(work)
    if dm:
        domain = dm.group("dom").lower()
        work = dm.group("rest").strip()

    min_v: float | None = None
    max_v: float | None = None

    cm = _CMP_SUFFIX_RE.match(work)
    if cm:
        work = cm.group("left").strip()
        op = cm.group("op")
        val = float(cm.group("val"))
        if op in (">=", ">"):
            min_v = val if op == ">=" else (val + 1 if val.is_integer() else val)
        elif op in ("<=", "<"):
            max_v = val if op == "<=" else (val - 1 if val.is_integer() else val)
        elif op in ("=", "=="):
            min_v = val
            max_v = val
    else:
        rm = _RANGE_SUFFIX_RE.match(work)
        if rm and not re.search(r"\badds\b", rm.group("left"), re.I):
            work = rm.group("left").strip()
            min_v = float(rm.group("lo"))
            max_v = float(rm.group("hi"))

    tier_min: int | None = None
    tier_max: int | None = None
    tm = _TIER_PREFIX_RE.match(work)
    if tm:
        if tm.group("t1"):
            t1 = int(tm.group("t1"))
            t2 = int(tm.group("t2")) if tm.group("t2") else t1
            tier_min, tier_max = min(t1, t2), max(t1, t2)
        else:
            t_hi = int(tm.group("tle") or tm.group("let"))
            tier_min, tier_max = 1, t_hi
        work = tm.group("rest").strip()

    if min_v is None and max_v is None and tier_min is None:
        pm = _PLUS_PREFIX_RE.match(work)
        if pm and not re.match(r"^\+\d+\s+to\s+", work, re.I):
            min_v = float(pm.group("val"))
            work = pm.group("rest").strip()
        else:
            pcm = _PCT_PREFIX_RE.match(work)
            if pcm:
                min_v = float(pcm.group("val"))
                work = pcm.group("rest").strip()

    query_str = f"{domain}:{work}" if domain else work
    return _ParsedStatSpec(
        raw=raw_s,
        query=query_str,
        domain=domain,
        min_val=min_v,
        max_val=max_v,
        weight=weight,
        tier_min=tier_min,
        tier_max=tier_max,
    )


def _format_trade2_stat_entry(
    tid: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    weight: float | None = None,
    option_val: int | str | None = None,
) -> dict[str, Any]:
    """Emit canonical Trade2 stat filter object (`value.option` for option-based stats)."""
    base_id = tid
    resolved_opt = option_val
    if "|" in tid:
        base_id, _, opt_part = tid.partition("|")
        if resolved_opt is None and opt_part:
            resolved_opt = int(opt_part) if opt_part.isdigit() else opt_part

    val_obj: dict[str, Any] = {}
    if resolved_opt is not None:
        val_obj["option"] = resolved_opt
    if min_val is not None:
        val_obj["min"] = int(min_val) if float(min_val).is_integer() else round(float(min_val), 2)
    if max_val is not None:
        val_obj["max"] = int(max_val) if float(max_val).is_integer() else round(float(max_val), 2)
    if weight is not None:
        val_obj["weight"] = round(float(weight), 4)

    entry: dict[str, Any] = {"id": base_id}
    if val_obj:
        entry["value"] = val_obj
    return entry


def _resolve_spec_to_candidate(
    spec: _ParsedStatSpec,
    *,
    trade_cat: str | None,
    bundle: EE2Bundle,
    warnings: list[str],
) -> tuple[NaturalStatCandidate, float | None, float | None, str | None]:
    dom = spec.domain or "explicit"
    cands = resolve_natural_stat(
        spec.query,
        domain=dom,
        category=trade_cat,
        limit=3,
        bundle=bundle,
    )
    if not cands:
        raise ValueError(
            f"Unrecognized PoE2 trade stat {spec.raw!r}. "
            "Use `search_stats` (or `poe2 trade link --search-stats ...`) to find the exact stat."
        )
    best = cands[0]
    min_v = spec.min_val
    max_v = spec.max_val
    resolved_tier: str | None = None

    # Extract embedded roll from full mod lines like "+80 to maximum Life" or "Adds 20 to 35..."
    if (
        min_v is None
        and max_v is None
        and best.option_value is None
        and not best.equipment_filter_key
    ):
        bare_q = spec.query.split(":", 1)[1] if ":" in spec.query else spec.query
        matched: MatchedStat | None = match_mod_line(bare_q, domain=best.domain, bundle=bundle)
        if matched and matched.value is not None and matched.option_value is None:
            min_v = matched.value

    if spec.tier_min is not None and spec.tier_max is not None and not best.equipment_filter_key:
        tier_floor, tier_lbl = _resolve_mod_tier_floor(
            best.ref, trade_cat, spec.tier_min, spec.tier_max
        )
        if tier_floor is not None:
            if min_v is None:
                min_v = tier_floor
            resolved_tier = tier_lbl
        else:
            warnings.append(
                f"Could not resolve SQLite tier bounds for {spec.raw!r} "
                f"(category={trade_cat or 'any'}); kept stat without numeric tier floor."
            )

    return best, min_v, max_v, resolved_tier


def _set_range(
    filters_block: dict[str, Any],
    group: str,
    key: str,
    min_v: float | int | None = None,
    max_v: float | int | None = None,
) -> None:
    rng: dict[str, Any] = {}
    if min_v is not None:
        rng["min"] = min_v
    if max_v is not None:
        rng["max"] = max_v
    if rng:
        filters_block.setdefault(group, {"filters": {}})["filters"][key] = rng


def _set_option(filters_block: dict[str, Any], group: str, key: str, opt: str) -> None:
    filters_block.setdefault(group, {"filters": {}})["filters"][key] = {"option": opt}


def _set_tri_bool(filters_block: dict[str, Any], group: str, key: str, val: bool | None) -> None:
    if val is not None:
        _set_option(filters_block, group, key, "true" if val else "false")


def _infer_category_from_item(
    *,
    base_type: str | None,
    unique_name: str | None,
    bundle: EE2Bundle,
) -> str | None:
    """Infer Trade2 category from `base_type` or `unique_name` for stat/tier disambiguation."""
    if base_type:
        hits = bundle.find_item(base_type.strip(), namespace="ITEM") or bundle.find_item(
            base_type.strip()
        )
        if hits:
            cat_raw = (hits[0].get("craftable") or {}).get("category")
            if cat_raw:
                return resolve_slot_or_category(cat_raw)
    if unique_name:
        hits = bundle.find_item(unique_name.strip(), namespace="UNIQUE") or bundle.find_item(
            unique_name.strip()
        )
        if hits:
            hit0 = hits[0]
            base = (hit0.get("unique") or {}).get("base")
            if base:
                base_hits = bundle.find_item(base, namespace="ITEM")
                if base_hits:
                    cat_raw = (base_hits[0].get("craftable") or {}).get("category")
                    if cat_raw:
                        return resolve_slot_or_category(cat_raw)
            tags = {str(t).lower() for t in (hit0.get("tags") or ())}
            if "jewel" in tags:
                return "jewel"
    return None


def _build_cn_filter_guide(
    *,
    category: str | None,
    base_type: str | None,
    unique_name: str | None,
    resolved_filters: Sequence[ResolvedStatFilter],
    max_price: float | int | str | None,
    min_ilvl: int | None,
    corrupted: bool | None,
) -> list[str]:
    guide: list[str] = [f"国服市集入口: {CN_MARKET_URL}"]
    if unique_name:
        guide.append(f"传奇名称: {unique_name}")
    if base_type:
        guide.append(f"基底类型: {base_type}")
    if category:
        guide.append(f"物品分类: {category}")
    if min_ilvl is not None:
        guide.append(f"物品等级 >= {min_ilvl}")
    if corrupted is not None:
        guide.append(f"已腐化: {'是' if corrupted else '否'}")
    if max_price is not None:
        guide.append(f"价格上限: {max_price}")
    for rf in resolved_filters:
        bounds = []
        if rf.min is not None:
            bounds.append(f">={rf.min:g}")
        if rf.max is not None:
            bounds.append(f"<={rf.max:g}")
        if rf.weight is not None:
            bounds.append(f"weight={rf.weight:g}")
        if rf.option is not None:
            bounds.append(f"option={rf.option}")
        b_txt = f" ({', '.join(bounds)})" if bounds else ""
        guide.append(f"[{rf.group_type}/{rf.domain}] {rf.label}{b_txt}")
    return guide


def build_trade_link(
    *,
    # Preset & League / Mode
    preset: str | None = None,
    league: str = DEFAULT_LEAGUE,
    status: str = "securable",
    sort: str | Mapping[str, str] | None = None,
    live: bool = True,
    fetch_sample: int = 0,
    # Item identity & type filters
    category: str | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    rarity: str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    # Composable stat groups
    stats: Sequence[Any] | Mapping[str, Any] | None = None,
    any_stats: Sequence[Any] | None = None,
    min_any_match: int | None = None,
    max_any_match: int | None = None,
    count_groups: Sequence[Mapping[str, Any]] | None = None,
    weighted_stats: Mapping[str, float] | Sequence[Any] | None = None,
    min_weight: float | None = None,
    max_weight: float | None = None,
    exclude_stats: Sequence[Any] | None = None,
    # Equipment filters
    min_dps: float | None = None,
    max_dps: float | None = None,
    min_pdps: float | None = None,
    min_edps: float | None = None,
    min_aps: float | None = None,
    min_crit: float | None = None,
    max_reload_time: float | None = None,
    min_ar: int | None = None,
    min_ev: int | None = None,
    min_es: int | None = None,
    min_ward: int | None = None,
    min_block: int | None = None,
    min_spirit: int | None = None,
    min_sockets: int | None = None,
    max_sockets: int | None = None,
    min_empty_sockets: int | None = None,
    # Requirements
    max_level: int | None = None,
    max_str: int | None = None,
    max_dex: int | None = None,
    max_int: int | None = None,
    # Endgame / Waystone / Tablet filters
    min_map_tier: int | None = None,
    max_map_tier: int | None = None,
    min_revives: int | None = None,
    min_pack_size: int | None = None,
    min_map_bonus: int | None = None,
    min_map_iir: int | None = None,
    min_map_gold: int | None = None,
    min_map_exp: int | None = None,
    ultimatum_hint: str | None = None,
    # Misc / Craft-state filters
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    min_gem_sockets: int | None = None,
    min_area_level: int | None = None,
    min_stack_size: int | None = None,
    min_unidentified_tier: int | None = None,
    corrupted: bool | None = None,
    twice_corrupted: bool | None = None,
    identified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    veiled: bool | None = None,
    sanctified: bool | None = None,
    mirrored: bool | None = None,
    crafted: bool | None = None,
    mutated: bool | None = None,
    foreseeing: bool | None = None,
    # Trade filters
    min_price: float | int | str | None = None,
    max_price: float | int | str | None = None,
    price_currency: str | None = None,
    max_gold_fee: int | None = None,
    indexed: str | None = None,
    collapse_by_account: bool = False,
    sale_type: str | None = None,
    seller_account: str | None = None,
    # Bulk Currency Exchange mode
    exchange_want: str | Sequence[str] | None = None,
    exchange_have: str | Sequence[str] | None = None,
    min_stock: int | None = None,
    # Dependency injection
    bundle: EE2Bundle | None = None,
    trade2_client: Trade2Client | None = None,
) -> TradeLinkResult:
    """Build a verified PoE2 Trade2 search or bulk exchange URL for any trade scenario."""
    if bundle is None:
        bundle = get_default_bundle()

    resolved_league = normalize_league_name(league)
    realm = get_game_realm()
    is_cn = realm == GameRealm.CN
    realm_str = realm.value if realm is not None else "international"

    status_norm = status.strip().lower()
    if status_norm not in VALID_STATUS_OPTIONS:
        raise ValueError(
            f"Invalid status {status!r}; expected one of {sorted(VALID_STATUS_OPTIONS)}"
        )

    # --- Bulk Currency Exchange Mode ---
    if exchange_want is not None or exchange_have is not None:
        if not exchange_want or not exchange_have:
            raise ValueError(
                "Bulk exchange mode requires both `exchange_want` and `exchange_have`."
            )
        want_raw = [exchange_want] if isinstance(exchange_want, str) else list(exchange_want)
        have_raw = [exchange_have] if isinstance(exchange_have, str) else list(exchange_have)
        want_slugs = [_resolve_exchange_slug(x, bundle) for x in want_raw]
        have_slugs = [_resolve_exchange_slug(x, bundle) for x in have_raw]
        ex_status = "online" if status_norm == "securable" else status_norm
        ex_inner: dict[str, Any] = {
            "status": {"option": ex_status},
            "have": have_slugs,
            "want": want_slugs,
        }
        if min_stock is not None and min_stock > 0:
            ex_inner["minimum"] = int(min_stock)
        ex_web_payload = {"exchange": ex_inner}
        prefilled = build_exchange_trade_url(resolved_league, exchange_payload=ex_web_payload)
        warnings: list[str] = []
        verified = False
        qid: str | None = None
        total_matches: int | None = None
        trade_url = CN_MARKET_URL if is_cn else prefilled
        cn_guide = (
            [
                f"国服市集入口: {CN_MARKET_URL}",
                f"想买 (want): {', '.join(want_raw)} ({', '.join(want_slugs)})",
                f"支付 (have): {', '.join(have_raw)} ({', '.join(have_slugs)})",
            ]
            if is_cn
            else []
        )

        if live and not is_cn:
            owns_client = trade2_client is None
            client = trade2_client or Trade2Client()
            try:
                ex_resp = client.exchange(
                    have=have_slugs,
                    want=want_slugs,
                    league=resolved_league,
                    status_option=ex_status,
                    minimum=min_stock,
                )
                verified = True
                qid = ex_resp.id or None
                total_matches = ex_resp.total
                trade_url = build_exchange_trade_url(
                    resolved_league,
                    query_id=qid,
                    exchange_payload=ex_web_payload,
                )
                if total_matches == 0:
                    warnings.append(
                        "Live Trade2 exchange returned 0 offers for this pair; "
                        "try lowering min_stock or using Alva's Currency Exchange in-game."
                    )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 400:
                    raise ValueError(
                        f"GGG Trade2 exchange rejected query (400): {exc.response.text[:300]}"
                    ) from exc
                warnings.append(
                    f"Live exchange check failed (HTTP {exc.response.status_code}); "
                    "returned stateless prefilled URL."
                )
            except (httpx.HTTPError, OSError) as exc:
                warnings.append(
                    f"Live exchange check unavailable ({type(exc).__name__}); "
                    "returned stateless prefilled URL."
                )
            finally:
                if owns_client:
                    client.close()

        return TradeLinkResult(
            mode="exchange",
            league=resolved_league,
            realm=realm_str,
            trade_url=trade_url,
            prefilled_url=prefilled,
            verified=verified,
            query_id=qid,
            total_matches=total_matches,
            status=ex_status,
            trade2_query=ex_web_payload,
            summary=(
                f"Bulk Exchange: want {', '.join(want_slugs)} for {', '.join(have_slugs)} "
                f"({resolved_league})"
            ),
            warnings=warnings,
            cn_market_url=CN_MARKET_URL if is_cn else None,
            cn_filter_guide=cn_guide,
        )

    # --- Apply Preset (Composable with Caller Overrides) ---
    resolved_preset_name: str | None = None
    preset_stats: list[Any] = []
    preset_any_stats: list[Any] = []
    preset_min_any: int | None = None

    if preset:
        p_key = _PRESET_ALIAS_MAP.get(preset.strip().lower())
        if not p_key:
            avail = ", ".join(sorted(TRADE_LINK_PRESETS))
            raise ValueError(f"Unknown trade preset {preset!r}. Available presets: {avail}")
        p_spec = TRADE_LINK_PRESETS[p_key]
        resolved_preset_name = p_spec.name
        if category is None:
            category = p_spec.category
        if rarity is None and not unique_name:
            rarity = p_spec.rarity
        if min_ilvl is None:
            min_ilvl = p_spec.min_ilvl
        if min_pdps is None:
            min_pdps = p_spec.min_pdps
        if min_es is None:
            min_es = p_spec.min_es
        if min_map_tier is None:
            min_map_tier = p_spec.min_map_tier
        if min_map_bonus is None:
            min_map_bonus = p_spec.min_map_bonus
        if min_pack_size is None:
            min_pack_size = p_spec.min_pack_size
        if corrupted is None:
            corrupted = p_spec.corrupted
        if mirrored is None:
            mirrored = p_spec.mirrored
        if sanctified is None:
            sanctified = p_spec.sanctified
        if fractured is None:
            fractured = p_spec.fractured
        if sort is None:
            sort = p_spec.sort
        preset_stats = list(p_spec.stats)
        preset_any_stats = list(p_spec.any_stats)
        preset_min_any = p_spec.min_any_match

    warnings = []
    resolved_filters: list[ResolvedStatFilter] = []
    filters_block: dict[str, Any] = {}

    trade_cat = resolve_slot_or_category(category)
    if trade_cat:
        _set_option(filters_block, "type_filters", "category", trade_cat)
    stat_cat = trade_cat or _infer_category_from_item(
        base_type=base_type, unique_name=unique_name, bundle=bundle
    )

    # Rarity handling
    if rarity is not None:
        rar_norm = _RARITY_ALIASES.get(rarity.strip().lower(), rarity.strip().lower())
        if rar_norm not in VALID_RARITY_OPTIONS:
            raise ValueError(
                f"Invalid rarity {rarity!r}; expected one of {sorted(VALID_RARITY_OPTIONS)}"
            )
        _set_option(filters_block, "type_filters", "rarity", rar_norm)
    elif unique_name:
        _set_option(filters_block, "type_filters", "rarity", "unique")

    _set_range(filters_block, "type_filters", "ilvl", min_ilvl, max_ilvl)
    _set_range(filters_block, "type_filters", "quality", min_quality, max_quality)

    # Equipment filters
    _set_range(filters_block, "equipment_filters", "dps", min_dps, max_dps)
    _set_range(filters_block, "equipment_filters", "pdps", min_pdps, None)
    _set_range(filters_block, "equipment_filters", "edps", min_edps, None)
    _set_range(filters_block, "equipment_filters", "aps", min_aps, None)
    _set_range(filters_block, "equipment_filters", "crit", min_crit, None)
    _set_range(filters_block, "equipment_filters", "reload_time", None, max_reload_time)
    _set_range(filters_block, "equipment_filters", "ar", min_ar, None)
    _set_range(filters_block, "equipment_filters", "ev", min_ev, None)
    _set_range(filters_block, "equipment_filters", "es", min_es, None)
    _set_range(filters_block, "equipment_filters", "ward", min_ward, None)
    _set_range(filters_block, "equipment_filters", "block", min_block, None)
    _set_range(
        filters_block, "equipment_filters", "total_augment_sockets", min_sockets, max_sockets
    )
    _set_range(filters_block, "equipment_filters", "rune_sockets", min_empty_sockets, None)

    # Requirements
    _set_range(filters_block, "req_filters", "lvl", None, max_level)
    _set_range(filters_block, "req_filters", "str", None, max_str)
    _set_range(filters_block, "req_filters", "dex", None, max_dex)
    _set_range(filters_block, "req_filters", "int", None, max_int)

    # Map / Endgame filters
    _set_range(filters_block, "map_filters", "map_tier", min_map_tier, max_map_tier)
    _set_range(filters_block, "map_filters", "map_revives", min_revives, None)
    _set_range(filters_block, "map_filters", "map_packsize", min_pack_size, None)
    _set_range(filters_block, "map_filters", "map_bonus", min_map_bonus, None)
    _set_range(filters_block, "map_filters", "map_iir", min_map_iir, None)
    _set_range(filters_block, "map_filters", "map_gold", min_map_gold, None)
    _set_range(filters_block, "map_filters", "map_experience", min_map_exp, None)
    if ultimatum_hint is not None:
        hint_norm = ultimatum_hint.strip().title()
        if hint_norm not in VALID_ULTIMATUM_HINTS:
            raise ValueError(
                f"Invalid ultimatum_hint {ultimatum_hint!r}; "
                f"expected one of {sorted(VALID_ULTIMATUM_HINTS)}"
            )
        _set_option(filters_block, "map_filters", "ultimatum_hint", hint_norm)

    # Misc / Craft-state filters
    _set_range(filters_block, "misc_filters", "gem_level", min_gem_level, max_gem_level)
    _set_range(filters_block, "misc_filters", "gem_sockets", min_gem_sockets, None)
    _set_range(filters_block, "misc_filters", "area_level", min_area_level, None)
    _set_range(filters_block, "misc_filters", "stack_size", min_stack_size, None)
    _set_range(filters_block, "misc_filters", "unidentified_tier", min_unidentified_tier, None)
    _set_tri_bool(filters_block, "misc_filters", "corrupted", corrupted)
    _set_tri_bool(filters_block, "misc_filters", "twice_corrupted", twice_corrupted)
    _set_tri_bool(filters_block, "misc_filters", "identified", identified)
    _set_tri_bool(filters_block, "misc_filters", "fractured_item", fractured)
    _set_tri_bool(filters_block, "misc_filters", "desecrated", desecrated)
    _set_tri_bool(filters_block, "misc_filters", "veiled", veiled)
    _set_tri_bool(filters_block, "misc_filters", "sanctified", sanctified)
    _set_tri_bool(filters_block, "misc_filters", "mirrored", mirrored)
    _set_tri_bool(filters_block, "misc_filters", "crafted", crafted)
    _set_tri_bool(filters_block, "misc_filters", "mutated", mutated)
    _set_tri_bool(filters_block, "misc_filters", "foreseeing", foreseeing)

    # Trade filters (price, gold fee, indexed, collapse, sale_type, seller)
    min_p_amt, min_p_cur = _parse_price_bound(min_price)
    max_p_amt, max_p_cur = _parse_price_bound(max_price)
    eff_cur: str | None = None
    if price_currency is not None:
        c_low = price_currency.strip().lower()
        c_alias = {"d": "divine", "div": "divine", "c": "chaos", "e": "exalted", "ex": "exalted"}
        eff_cur = c_alias.get(c_low, c_low)
        if eff_cur not in VALID_PRICE_CURRENCIES:
            raise ValueError(
                f"Invalid price_currency {price_currency!r}; "
                f"expected one of {sorted(VALID_PRICE_CURRENCIES)}"
            )
    elif max_p_cur or min_p_cur:
        eff_cur = max_p_cur or min_p_cur
        if max_p_cur and min_p_cur and max_p_cur != min_p_cur:
            raise ValueError(
                f"Conflicting min_price currency ({min_p_cur}) and "
                f"max_price currency ({max_p_cur})."
            )
    if min_p_amt is not None or max_p_amt is not None or eff_cur is not None:
        price_obj: dict[str, Any] = {}
        if eff_cur is not None:
            price_obj["option"] = eff_cur
        if min_p_amt is not None:
            price_obj["min"] = int(min_p_amt) if min_p_amt.is_integer() else round(min_p_amt, 2)
        if max_p_amt is not None:
            price_obj["max"] = int(max_p_amt) if max_p_amt.is_integer() else round(max_p_amt, 2)
        filters_block.setdefault("trade_filters", {"filters": {}})["filters"]["price"] = price_obj

    _set_range(filters_block, "trade_filters", "fee", None, max_gold_fee)
    if indexed is not None:
        idx_norm = indexed.strip().lower()
        if idx_norm not in VALID_INDEXED_OPTIONS:
            raise ValueError(
                f"Invalid indexed {indexed!r}; expected one of {sorted(VALID_INDEXED_OPTIONS)}"
            )
        _set_option(filters_block, "trade_filters", "indexed", idx_norm)
    if collapse_by_account:
        _set_option(filters_block, "trade_filters", "collapse", "true")
    if sale_type is not None:
        st_norm = sale_type.strip().lower()
        if st_norm not in VALID_SALE_TYPE_OPTIONS:
            raise ValueError(
                f"Invalid sale_type {sale_type!r}; "
                f"expected one of {sorted(VALID_SALE_TYPE_OPTIONS)}"
            )
        _set_option(filters_block, "trade_filters", "sale_type", st_norm)
    if seller_account:
        filters_block.setdefault("trade_filters", {"filters": {}})["filters"]["account"] = {
            "input": seller_account.strip()
        }

    # --- Stat Groups Construction ---
    and_filters: list[dict[str, Any]] = []
    auto_count_groups: list[dict[str, Any]] = []
    explicit_groups: list[dict[str, Any]] = []

    # Smart Spirit routing (sceptres use equipment_filters.spirit; other slots use Spirit stat mod)
    if min_spirit is not None and min_spirit > 0:
        if stat_cat in (None, "weapon.sceptre"):
            _set_range(filters_block, "equipment_filters", "spirit", min_spirit, None)
        else:
            sp_cands = resolve_natural_stat("spirit", category=stat_cat, limit=1, bundle=bundle)
            if sp_cands and sp_cands[0].trade_ids:
                auto_count_groups.append(
                    {
                        "type": "count",
                        "value": {"min": 1},
                        "filters": [
                            _format_trade2_stat_entry(tid, min_val=min_spirit)
                            for tid in sp_cands[0].trade_ids
                        ],
                    }
                )
                resolved_filters.append(
                    ResolvedStatFilter(
                        raw=f"spirit >= {min_spirit}",
                        label=sp_cands[0].ref,
                        domain=sp_cands[0].domain,
                        trade_ids=list(sp_cands[0].trade_ids),
                        min=float(min_spirit),
                        group_type="and",
                    )
                )
            else:
                _set_range(filters_block, "equipment_filters", "spirit", min_spirit, None)

    # 1. Weighted group (placed first at index 0 so {"statgroup.0": "desc"} works natively!)
    weight_filters: list[dict[str, Any]] = []
    if weighted_stats:
        w_items: list[_ParsedStatSpec] = []
        if isinstance(weighted_stats, Mapping):
            for k, v in weighted_stats.items():
                w_items.append(_ParsedStatSpec(raw=f"{k}*{v}", query=str(k), weight=float(v)))
        else:
            for item in weighted_stats:
                w_items.append(_parse_stat_spec(item, expect_weight=True))

        seen_w_ids: set[str] = set()
        for spec in w_items:
            best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
                spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
            )
            if best.equipment_filter_key:
                warnings.append(
                    f"Equipment property {spec.raw!r} cannot be inside a weight group; skipped."
                )
                continue
            w_val = spec.weight if spec.weight is not None else 1.0
            for tid in best.trade_ids:
                if tid not in seen_w_ids and len(weight_filters) < 35:
                    seen_w_ids.add(tid)
                    weight_filters.append(
                        _format_trade2_stat_entry(
                            tid,
                            min_val=min_v,
                            max_val=max_v,
                            weight=w_val,
                            option_val=best.option_value,
                        )
                    )
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain=best.domain,
                    trade_ids=list(best.trade_ids),
                    min=min_v,
                    max=max_v,
                    weight=w_val,
                    option=best.option_value,
                    resolved_tier=resolved_tier,
                    group_type="weight",
                )
            )

    if weight_filters:
        w_grp: dict[str, Any] = {"type": "weight", "filters": weight_filters}
        w_val_bounds: dict[str, Any] = {}
        if min_weight is not None:
            w_val_bounds["min"] = min_weight
        if max_weight is not None:
            w_val_bounds["max"] = max_weight
        if w_val_bounds:
            w_grp["value"] = w_val_bounds
        explicit_groups.append(w_grp)

    # 2. AND stats (preset + user stats)
    raw_and_list: list[Any] = list(preset_stats)
    if isinstance(stats, Mapping):
        for k, v in stats.items():
            if isinstance(v, Mapping):
                raw_and_list.append({"stat": str(k), **v})
            elif isinstance(v, tuple) and len(v) == 2:
                raw_and_list.append((str(k), v[0], v[1]))
            elif isinstance(v, (int, float)):
                raw_and_list.append((str(k), float(v), None))
            else:
                raw_and_list.append(str(k))
    elif stats:
        raw_and_list.extend(stats)

    for raw_item in raw_and_list:
        spec = _parse_stat_spec(raw_item)
        best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
            spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
        )
        if best.equipment_filter_key:
            _set_range(filters_block, "equipment_filters", best.equipment_filter_key, min_v, max_v)
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain="property",
                    trade_ids=list(best.trade_ids),
                    min=min_v,
                    max=max_v,
                    equipment_filter_key=best.equipment_filter_key,
                    group_type="property",
                )
            )
            continue

        entries = [
            _format_trade2_stat_entry(
                tid,
                min_val=min_v,
                max_val=max_v,
                option_val=best.option_value,
            )
            for tid in best.trade_ids
        ]
        if len(entries) == 1:
            and_filters.append(entries[0])
        else:
            auto_count_groups.append({"type": "count", "value": {"min": 1}, "filters": entries})
        resolved_filters.append(
            ResolvedStatFilter(
                raw=spec.raw,
                label=best.ref,
                domain=best.domain,
                trade_ids=list(best.trade_ids),
                min=min_v,
                max=max_v,
                option=best.option_value,
                resolved_tier=resolved_tier,
                group_type="and",
            )
        )

    # 3. Count groups (preset any_stats + top-level any_stats + explicit count_groups)
    all_count_specs: list[dict[str, Any]] = []
    if any_stats:
        all_count_specs.append(
            {
                "min": min_any_match if min_any_match is not None else (preset_min_any or 1),
                "max": max_any_match,
                "stats": list(any_stats),
            }
        )
    elif preset_any_stats:
        all_count_specs.append(
            {
                "min": min_any_match if min_any_match is not None else (preset_min_any or 1),
                "max": max_any_match,
                "stats": list(preset_any_stats),
            }
        )
    if count_groups:
        for cg in count_groups:
            all_count_specs.append(dict(cg))

    for cg in all_count_specs:
        cg_stats = cg.get("stats") or cg.get("filters") or []
        if not cg_stats:
            continue
        cg_filters: list[dict[str, Any]] = []
        seen_cg_ids: set[str] = set()
        for raw_item in cg_stats:
            spec = _parse_stat_spec(raw_item)
            best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
                spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
            )
            if best.equipment_filter_key:
                warnings.append(
                    f"Equipment property {spec.raw!r} cannot be inside a count group; "
                    "moved to equipment_filters."
                )
                _set_range(
                    filters_block, "equipment_filters", best.equipment_filter_key, min_v, max_v
                )
                continue
            for tid in best.trade_ids:
                if tid not in seen_cg_ids:
                    seen_cg_ids.add(tid)
                    cg_filters.append(
                        _format_trade2_stat_entry(
                            tid,
                            min_val=min_v,
                            max_val=max_v,
                            option_val=best.option_value,
                        )
                    )
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain=best.domain,
                    trade_ids=list(best.trade_ids),
                    min=min_v,
                    max=max_v,
                    option=best.option_value,
                    resolved_tier=resolved_tier,
                    group_type="count",
                )
            )
        if cg_filters:
            val_obj: dict[str, Any] = {}
            cg_min = cg.get("min")
            cg_max = cg.get("max")
            if cg_min is not None:
                val_obj["min"] = int(cg_min)
            if cg_max is not None:
                val_obj["max"] = int(cg_max)
            if not val_obj:
                val_obj["min"] = 1
            explicit_groups.append({"type": "count", "value": val_obj, "filters": cg_filters})

    # 4. Exclude (`not`) group
    if exclude_stats:
        not_filters: list[dict[str, Any]] = []
        seen_not_ids: set[str] = set()
        for raw_item in exclude_stats:
            spec = _parse_stat_spec(raw_item)
            best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
                spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
            )
            if best.equipment_filter_key:
                warnings.append(
                    f"Equipment property {spec.raw!r} cannot be excluded in a NOT group; skipped."
                )
                continue
            for tid in best.trade_ids:
                if tid not in seen_not_ids:
                    seen_not_ids.add(tid)
                    not_filters.append(
                        _format_trade2_stat_entry(
                            tid,
                            min_val=min_v,
                            max_val=max_v,
                            option_val=best.option_value,
                        )
                    )
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain=best.domain,
                    trade_ids=list(best.trade_ids),
                    min=min_v,
                    max=max_v,
                    option=best.option_value,
                    resolved_tier=resolved_tier,
                    group_type="not",
                )
            )
        if not_filters:
            explicit_groups.append({"type": "not", "filters": not_filters})

    # Collapse ambiguous-ID count(min=1) groups first to respect GGG's <=3 stat-group cap
    cap_unauth_stat_groups(
        and_filters,
        auto_count_groups,
        max_non_empty_groups=3,
        reserved_groups=len(explicit_groups),
    )

    stats_list: list[dict[str, Any]] = []
    # Keep weight group at index 0 if present so sort={"statgroup.0": "desc"} works
    weight_grps = [g for g in explicit_groups if g.get("type") == "weight"]
    other_explicit_grps = [g for g in explicit_groups if g.get("type") != "weight"]
    stats_list.extend(weight_grps)
    if and_filters or (not weight_grps and not other_explicit_grps and not auto_count_groups):
        stats_list.append({"type": "and", "filters": and_filters})
    stats_list.extend(other_explicit_grps)
    stats_list.extend(auto_count_groups)

    non_empty_group_count = sum(1 for g in stats_list if g.get("filters"))
    if non_empty_group_count > 3:
        warnings.append(
            f"Query has {non_empty_group_count} non-empty stat groups; unauthenticated GGG Trade2 "
            "API caps searches at 3 stat groups (log in on pathofexile.com or merge groups)."
        )

    # Sort resolution
    if sort is None:
        resolved_sort = {"statgroup.0": "desc"} if weight_grps else {"price": "asc"}
    elif isinstance(sort, Mapping):
        resolved_sort = {str(k): str(v) for k, v in sort.items()}
    else:
        s_key = str(sort).strip().lower()
        if s_key in SORT_PRESETS:
            resolved_sort = dict(SORT_PRESETS[s_key])
        else:
            raise ValueError(
                f"Unknown sort {sort!r}; expected one of {sorted(SORT_PRESETS)} or a dict."
            )

    inner_query: dict[str, Any] = {
        "status": {"option": status_norm},
        "stats": stats_list,
    }
    if unique_name:
        inner_query["name"] = unique_name.strip()
    if base_type:
        inner_query["type"] = base_type.strip()
    if filters_block:
        inner_query["filters"] = filters_block

    payload: dict[str, Any] = {"query": inner_query, "sort": resolved_sort}
    prefilled_url = build_prefilled_trade_url(resolved_league, payload)

    verified = False
    qid = None
    total_matches = None
    inexact = False
    trade_url = CN_MARKET_URL if is_cn else prefilled_url
    sample_listings: list[TradeLinkSampleListing] = []

    if live and not is_cn:
        owns_client = trade2_client is None
        client = trade2_client or Trade2Client()
        try:
            search_resp = client.search(
                payload,
                league=resolved_league,
                status_option=status_norm,
                sort=resolved_sort,
            )
            verified = True
            qid = search_resp.id or None
            total_matches = search_resp.total
            inexact = search_resp.inexact
            if qid:
                trade_url = build_trade_url(resolved_league, qid)
            if total_matches == 0:
                warnings.append(
                    "Live Trade2 search returned 0 matches. Relax a stat floor, lower count min, "
                    "remove base_type, or switch status from 'securable' to 'available'."
                )
            elif fetch_sample > 0 and search_resp.result:
                cap = min(int(fetch_sample), 10)
                raw_rows = client.fetch(
                    search_resp.result[:cap],
                    query_id=qid,
                    max_items=cap,
                    browser_url=trade_url,
                )
                parsed_rows = client.parse_listings(raw_rows, league=resolved_league)
                for lst in parsed_rows[:cap]:
                    lbl = f"{lst.item_name or ''} {lst.base_type}".strip()
                    sample_listings.append(
                        TradeLinkSampleListing(
                            listing_id=lst.listing_id,
                            label=lbl,
                            price_amount=lst.price_amount,
                            price_currency=lst.price_currency,
                            price_exalted=lst.price_exalted,
                            sale_type=lst.sale_type.value,
                            gold_fee=lst.fee,
                            item_level=lst.item_level,
                            corrupted=lst.corrupted,
                            mods=list(lst.mod_lines[:8]),
                        )
                    )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 400:
                err_body = exc.response.text
                is_complexity_cap = (
                    '"code":2' in err_body
                    or "too complex" in err_body.lower()
                    or "logging in will increase" in err_body.lower()
                )
                if is_complexity_cap:
                    warnings.append(
                        "GGG unauthenticated Trade2 API rejected this query due to complexity "
                        "limits (e.g. weighted sum or >3 stat groups). Open the prefilled ?q= "
                        "URL while logged into pathofexile.com in your browser."
                    )
                else:
                    raise ValueError(f"GGG Trade2 rejected query (400): {err_body[:300]}") from exc
            else:
                warnings.append(
                    f"Live Trade2 search failed (HTTP {exc.response.status_code}); "
                    "returned stateless prefilled URL."
                )
        except (httpx.HTTPError, OSError) as exc:
            warnings.append(
                f"Live Trade2 search unavailable ({type(exc).__name__}); "
                "returned stateless prefilled URL."
            )
        finally:
            if owns_client:
                client.close()

    # Build human-readable summary
    parts: list[str] = []
    if unique_name:
        parts.append(unique_name)
    elif base_type:
        parts.append(base_type)
    elif trade_cat:
        parts.append(trade_cat)
    else:
        parts.append("any item")
    if resolved_preset_name:
        parts.append(f"preset={resolved_preset_name}")
    if resolved_filters:
        parts.append(f"{len(resolved_filters)} stat filter(s)")
    if max_price is not None:
        parts.append(f"<={max_price}")
    if total_matches is not None:
        cnt_s = f"{total_matches:,}+" if inexact else f"{total_matches:,}"
        parts.append(f"{cnt_s} matches")
    summary = " | ".join(parts) + f" ({resolved_league}, {status_norm})"

    cn_guide = (
        _build_cn_filter_guide(
            category=trade_cat,
            base_type=base_type,
            unique_name=unique_name,
            resolved_filters=resolved_filters,
            max_price=max_price,
            min_ilvl=min_ilvl,
            corrupted=corrupted,
        )
        if is_cn
        else []
    )

    return TradeLinkResult(
        mode="search",
        league=resolved_league,
        realm=realm_str,
        preset=resolved_preset_name,
        trade_url=trade_url,
        prefilled_url=prefilled_url,
        verified=verified,
        query_id=qid,
        total_matches=total_matches,
        inexact=inexact,
        category=trade_cat,
        base_type=base_type,
        unique_name=unique_name,
        status=status_norm,
        resolved_filters=resolved_filters,
        trade2_query=payload,
        summary=summary,
        warnings=warnings,
        sample_listings=sample_listings,
        cn_market_url=CN_MARKET_URL if is_cn else None,
        cn_filter_guide=cn_guide,
    )


__all__ = [
    "GGG_TRADE2_EXCHANGE_WEB_BASE_URL",
    "ResolvedStatFilter",
    "SORT_PRESETS",
    "TRADE_LINK_PRESETS",
    "TradeLinkPreset",
    "TradeLinkResult",
    "TradeLinkSampleListing",
    "TradePresetSummary",
    "TradeStatSearchHit",
    "build_exchange_trade_url",
    "build_prefilled_trade_url",
    "build_trade_link",
    "list_trade_presets",
    "search_trade_stats",
]
