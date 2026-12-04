# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urljoin

import httpx

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH
from poe2brain.models.common import Poe2Model
from poe2brain.models.trade import CurrencyQuote

if TYPE_CHECKING:
    from poe2brain.http import Poe2HttpClient

DEFAULT_ECONOMY_TTL_SECONDS: float = 900.0
MIN_TRUSTED_EXCHANGE_VOLUME_DIV: float = 0.08

POENINJA_EXCHANGE_TYPES: tuple[str, ...] = (
    "Currency",
    "Fragments",
    "Runes",
    "Idols",
    "Essences",
    "Ritual",
    "SoulCores",
    "Delirium",
    "Breach",
    "Expedition",
    "Verisium",
    "Abyss",
    "UncutGems",
    "LineageSupportGems",
)

POENINJA_STASH_ITEM_TYPES: tuple[str, ...] = (
    "UniqueWeapons",
    "UniqueArmours",
    "UniqueAccessories",
    "UniqueFlasks",
    "UniqueCharms",
    "UniqueJewels",
    "UniqueSanctumRelics",
    "UniqueTablets",
    "PrecursorTablets",
)

_NINJA_ITEM_TYPE_TO_CATEGORY: dict[str, str] = {
    "UniqueWeapons": "weapon",
    "UniqueArmours": "armour",
    "UniqueAccessories": "accessory",
    "UniqueFlasks": "flask",
    "UniqueCharms": "flask",
    "UniqueJewels": "jewel",
    "UniqueSanctumRelics": "sanctum",
    "UniqueTablets": "map",
    "PrecursorTablets": "precursortablets",
}

POE2SCOUT_UNIQUE_CATEGORIES: tuple[str, ...] = (
    "accessory",
    "armour",
    "flask",
    "jewel",
    "map",
    "weapon",
    "sanctum",
)

CRAFTING_CATEGORIES: frozenset[str] = frozenset(
    {
        "currency",
        "essences",
        "ritual",
        "abyss",
        "verisium",
        "breach",
        "ultimatum",
        "soulcores",
        "runes",
        "vaal",
        "delirium",
    }
)

# Canonical crafting items including removed/legacy levers that must never be priced at 0.
REQUIRED_CRAFTING_SLUGS: tuple[str, ...] = (
    "exalted",
    "greater-exalted-orb",
    "perfect-exalted-orb",
    "chaos",
    "greater-chaos-orb",
    "perfect-chaos-orb",
    "regal",
    "greater-regal-orb",
    "perfect-regal-orb",
    "transmute",
    "greater-orb-of-transmutation",
    "perfect-orb-of-transmutation",
    "aug",
    "greater-orb-of-augmentation",
    "perfect-orb-of-augmentation",
    "alch",
    "annul",
    "chance",
    "divine",
    "vaal",
    "fracturing-orb",
    "artificers",
    "mirror",
    "hinekoras-lock",
    "omen-of-whittling",
    "omen-of-light",
    "omen-of-abyssal-echoes",
    "omen-of-sinistral-exaltation",
    "omen-of-dextral-exaltation",
    "omen-of-greater-exaltation",
    "omen-of-sinistral-erasure",
    "omen-of-dextral-erasure",
    "omen-of-sinistral-annulment",
    "omen-of-dextral-annulment",
    "omen-of-greater-annulment",
    "omen-of-sinistral-crystallisation",
    "omen-of-dextral-crystallisation",
    "omen-of-sinistral-coronation",
    "omen-of-dextral-coronation",
    "omen-of-sanctification",
    "omen-of-corruption",
    "omen-of-chance",
    "gnawed-jawbone",
    "preserved-jawbone",
    "ancient-jawbone",
    "gnawed-rib",
    "preserved-rib",
    "ancient-rib",
    "gnawed-collarbone",
    "preserved-collarbone",
    "ancient-collarbone",
    # Removed in PoE2 0.4 / 0.5 — must be present as None if unpriced on league market
    "omen-of-homogenising-exaltation",
    "omen-of-homogenising-coronation",
    "recombinator",
)

DIRECT_SLUG_ALIASES: dict[str, str] = {
    "ex": "exalted",
    "exalt": "exalted",
    "exalted-orb": "exalted",
    "exalted_basic": "exalted",
    "exalt_basic": "exalted",
    "exalted_greater": "greater-exalted-orb",
    "exalt_greater": "greater-exalted-orb",
    "exalted_perfect": "perfect-exalted-orb",
    "exalt_perfect": "perfect-exalted-orb",
    "div": "divine",
    "divine-orb": "divine",
    "c": "chaos",
    "chaos-orb": "chaos",
    "chaos_basic": "chaos",
    "chaos_greater": "greater-chaos-orb",
    "chaos_perfect": "perfect-chaos-orb",
    "regal-orb": "regal",
    "regal_basic": "regal",
    "regal_greater": "greater-regal-orb",
    "regal_perfect": "perfect-regal-orb",
    "alch": "alch",
    "alchemy": "alch",
    "orb-of-alchemy": "alch",
    "aug": "aug",
    "augment": "aug",
    "augmentation": "aug",
    "orb-of-augmentation": "aug",
    "aug_basic": "aug",
    "aug_greater": "greater-orb-of-augmentation",
    "aug_perfect": "perfect-orb-of-augmentation",
    "transmute": "transmute",
    "transmutation": "transmute",
    "orb-of-transmutation": "transmute",
    "transmute_basic": "transmute",
    "transmute_greater": "greater-orb-of-transmutation",
    "transmute_perfect": "perfect-orb-of-transmutation",
    "annul": "annul",
    "annulment": "annul",
    "orb-of-annulment": "annul",
    "chance": "chance",
    "orb-of-chance": "chance",
    "vaal-orb": "vaal",
    "artificer": "artificers",
    "artificers-orb": "artificers",
    "fracture": "fracturing-orb",
    "fracturing": "fracturing-orb",
    "mirror-of-kalandra": "mirror",
    "gcp": "gcp",
    "gemcutters-prism": "gcp",
    "bauble": "bauble",
    "glassblowers-bauble": "bauble",
    "scrap": "scrap",
    "armourers-scrap": "scrap",
    "whetstone": "whetstone",
    "blacksmiths-whetstone": "whetstone",
    "etcher": "etcher",
    "arcanists-etcher": "etcher",
    "scroll-of-wisdom": "wisdom",
}

_NINJA_TYPE_TO_CATEGORY: dict[str, str] = {
    "Currency": "currency",
    "Fragments": "fragments",
    "Runes": "runes",
    "Idols": "idol",
    "Essences": "essences",
    "Ritual": "ritual",
    "SoulCores": "ultimatum",
    "Delirium": "delirium",
    "Breach": "breach",
    "Expedition": "expedition",
    "Verisium": "verisium",
    "Abyss": "abyss",
    "UncutGems": "uncutgems",
    "LineageSupportGems": "lineagesupportgems",
}

_TIERED_ORB_SLUG_CHAINS: tuple[tuple[str, str, str], ...] = (
    ("transmute", "greater-orb-of-transmutation", "perfect-orb-of-transmutation"),
    ("aug", "greater-orb-of-augmentation", "perfect-orb-of-augmentation"),
    ("regal", "greater-regal-orb", "perfect-regal-orb"),
    ("exalted", "greater-exalted-orb", "perfect-exalted-orb"),
    ("chaos", "greater-chaos-orb", "perfect-chaos-orb"),
)

_SHARD_PARENT_ORBS: dict[str, str] = {
    "transmutation-shard": "transmute",
    "regal-shard": "regal",
    "chance-shard": "chance",
    "artificers-shard": "artificers",
}

_APOSTROPHE_RE = re.compile(r"['’`]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _is_placeholder_item_name(name: str | None) -> bool:
    if not name:
        return True
    cleaned = name.strip()
    if not cleaned:
        return True
    upper = cleaned.upper()
    return (
        upper in ("INCOMPLETE", "UNKNOWN", "NULL")
        or upper.startswith("INCOMPLETE ")
        or cleaned.startswith("[DNT]")
    )


def normalize_market_slug(raw: str) -> str:
    cleaned = _APOSTROPHE_RE.sub("", raw.strip().lower())
    return _NON_ALNUM_RE.sub("-", cleaned).strip("-")


def _candidate_alias_slugs(query: str) -> list[str]:
    raw_lower = query.strip().lower()
    slug = normalize_market_slug(query)
    candidates: list[str] = []

    for token in (raw_lower, slug, raw_lower.replace("-", "_")):
        mapped = DIRECT_SLUG_ALIASES.get(token)
        if mapped and mapped not in candidates:
            candidates.append(mapped)

    if slug and slug not in candidates:
        candidates.append(slug)

    parts = [p for p in re.split(r"[-_\s]+", _APOSTROPHE_RE.sub("", raw_lower)) if p]
    if len(parts) >= 2:
        head = parts[0]
        if head == "omen" and parts[1] != "of":
            rest = "-".join(parts[1:])
            candidates.append(f"omen-of-{rest}")
        elif head == "essence":
            if parts[1] in ("lesser", "greater", "perfect") and len(parts) >= 3:
                tier = parts[1]
                rest = "-".join(parts[2:])
                candidates.append(f"{tier}-essence-of-{rest}")
                candidates.append(f"{tier}-essence-of-the-{rest}")
            else:
                rest = "-".join(parts[1:])
                candidates.append(f"essence-of-{rest}")
                candidates.append(f"essence-of-the-{rest}")
        elif head == "bone" and len(parts) == 3:
            part_a, part_b = parts[1], parts[2]
            if part_b in ("gnawed", "preserved", "ancient", "altered"):
                candidates.append(f"{part_b}-{part_a}")
            elif part_a in ("gnawed", "preserved", "ancient", "altered"):
                candidates.append(f"{part_a}-{part_b}")
        elif head == "alloy":
            rest = "-".join(parts[1:])
            candidates.append(f"{rest}-alloy")
        elif head in ("jeweller", "jewellers") and parts[1] in ("lesser", "greater", "perfect"):
            candidates.append(f"{parts[1]}-jewellers-orb")

    if slug.endswith("-orb") and slug[:-4] not in candidates:
        candidates.append(slug[:-4])
    if slug.startswith("orb-of-") and slug[7:] not in candidates:
        candidates.append(slug[7:])

    deduped: list[str] = []
    for c in candidates:
        if c and c not in deduped:
            deduped.append(c)
    return deduped


def is_reliquary_key_item(
    name: str,
    category: str = "",
    details_id: str | None = None,
) -> bool:
    """Identify Reliquary Key entries that share slugs with Unique items."""
    name_low = name.lower()
    return (
        category == "vaultkeys"
        or "reliquary key:" in name_low
        or bool(details_id and "reliquary-key" in details_id)
    )


def query_wants_reliquary(query_slug: str) -> bool:
    """Return True when the user explicitly queried for a Reliquary Key / Vault Key."""
    return any(tok in query_slug for tok in ("reliquary", "zarokh", "vaultkey"))


class LeagueEconomySummary(Poe2Model):
    id: str
    short_name: str | None = None
    is_current: bool = False
    base_currency: str = "exalted"
    divine_exalted: float | None = None
    chaos_exalted: float | None = None
    chaos_per_divine: float | None = None


class ReferenceRates(Poe2Model):
    league: str = DEFAULT_LEAGUE
    base_currency: str = "exalted"
    exalted: float = 1.0
    chaos_exalted: float
    divine_exalted: float
    chaos_per_divine: float
    ninja_divine_exalted: float | None = None
    ninja_chaos_per_divine: float | None = None
    rates_in_exalted: dict[str, float] = {}

    @property
    def divine_in_exalted(self) -> float:
        return self.divine_exalted

    @property
    def chaos_in_exalted(self) -> float:
        return self.chaos_exalted


class UniqueMarketQuote(CurrencyQuote):
    base_type: str | None = None
    is_chanceable: bool = False
    quantity: int | None = None


class PriceHistoryPoint(Poe2Model):
    timestamp: str | int
    price_exalted: float
    quantity: float | None = None


class MarketOpportunity(Poe2Model):
    id: str
    name: str
    category: str
    kind: str
    exalted: float
    divine: float | None = None
    volume_divine: float | None = None
    max_volume_currency: str | None = None
    change_7d_pct: float | None = None
    spread_pct: float | None = None
    scout_exalted: float | None = None
    ninja_exalted: float | None = None
    is_chanceable: bool | None = None
    base_type: str | None = None
    rationale: str


@dataclass(slots=True)
class _MergedMarketEntry:
    id: str
    name: str
    category: str
    league: str
    item_id: int | None
    base_type: str | None
    scout_exalted: float | None
    ninja_exalted: float | None
    volume_divine: float | None
    max_volume_currency: str | None
    change_7d_pct: float | None
    quote: CurrencyQuote | None


@dataclass(slots=True)
class _LeagueSnapshot:
    fetched_at: float
    rates: ReferenceRates
    entries_by_id: dict[str, _MergedMarketEntry]
    alias_to_id: dict[str, str]


def _positive_float(val: Any) -> float | None:
    if isinstance(val, (int, float)):
        fval = float(val)
        if fval > 0:
            return fval
    return None


def _normalize_category_filter(category: str | None) -> str | None:
    if category is None:
        return None
    norm = category.strip().lower()
    if not norm:
        return None
    if norm in ("omen", "omens"):
        return "ritual"
    if norm in ("essence",):
        return "essences"
    if norm in ("rune",):
        return "runes"
    if norm in ("bone", "bones", "desecrated"):
        return "abyss"
    if norm in ("soulcore", "soulcores", "soul-cores", "soul_cores"):
        return "ultimatum"
    if norm in ("uncut", "uncutgem", "uncut-gems"):
        return "uncutgems"
    if norm in ("lineage", "lineagesupport", "lineage-supports"):
        return "lineagesupportgems"
    if norm in ("tablet", "tablets", "precursortablet", "precursor-tablets"):
        return "precursortablets"
    return norm


def _matches_category(entry_cat: str, cat_filter: str | None) -> bool:
    if cat_filter is None:
        return True
    if cat_filter in ("unique", "uniques"):
        return entry_cat in POE2SCOUT_UNIQUE_CATEGORIES
    if cat_filter in ("ultimatum", "soulcores"):
        return entry_cat in ("ultimatum", "soulcores")
    return entry_cat == cat_filter


def _compute_7d_change_from_logs(logs: Any) -> float | None:
    if not isinstance(logs, Iterable):
        return None
    prices: list[tuple[str, float]] = []
    for item in logs:
        if not isinstance(item, Mapping):
            continue
        p = _positive_float(item.get("Price"))
        t = str(item.get("Time") or "")
        if p is not None:
            prices.append((t, p))
    if len(prices) < 2:
        return None
    prices.sort(key=lambda pair: pair[0])
    oldest = prices[0][1]
    newest = prices[-1][1]
    if oldest <= 0:
        return None
    return round(((newest - oldest) / oldest) * 100.0, 2)


def _build_quote(
    *,
    item_id: str,
    name: str,
    category: str,
    league: str,
    exalted_val: float,
    rates: ReferenceRates,
    volume_primary: float | None,
    change_7d_pct: float | None,
    source: str,
) -> CurrencyQuote:
    chaos = rates.rates_in_exalted.get("chaos")
    divine = rates.rates_in_exalted.get("divine")
    chaos_val = exalted_val / chaos if chaos else None
    divine_val = exalted_val / divine if divine else None
    return CurrencyQuote(
        id=item_id,
        name=name,
        category=category,
        league=league,
        exalted=exalted_val,
        chaos=chaos_val,
        divine=divine_val,
        volume_primary=volume_primary,
        change_7d_pct=change_7d_pct,
        source=source,
    )


def _extract_ninja_exalted_price(line: Mapping[str, Any], core: Mapping[str, Any]) -> float | None:
    pval = _positive_float(line.get("primaryValue"))
    if pval is None:
        return None
    primary_curr = str(core.get("primary") or "divine").lower()
    core_rates = core.get("rates") if isinstance(core.get("rates"), Mapping) else {}
    ex_per_primary = _positive_float(core_rates.get("exalted"))
    if primary_curr == "exalted":
        return pval
    if ex_per_primary is not None:
        return pval * ex_per_primary
    return None


def build_scout_url(poe2scout_base_url: str, path: str) -> str:
    rel = path if path.startswith("/") else f"/{path}"
    return f"{poe2scout_base_url}{rel}"


def build_ninja_url(poeninja_base_url: str, path: str) -> str:
    rel = path if path.startswith("/") else f"/{path}"
    low = rel.lower()
    if "/stash/current/currency" in low or low.endswith("/stash"):
        raise ValueError(
            "poe.ninja /stash/current/currency/ endpoints are PoE1-only (HTTP 404 on PoE2); "
            "use /economy/exchange/current/overview or /economy/stash/current/item/overview."
        )
    return f"{poeninja_base_url}{rel}"


def parse_scout_leagues(raw: Any) -> list[LeagueEconomySummary]:
    out: list[LeagueEconomySummary] = []
    for row in raw or []:
        div_ex = _positive_float(row.get("DivinePrice"))
        chaos_per_div = _positive_float(row.get("ChaosDivinePrice"))
        chaos_ex = (div_ex / chaos_per_div) if (div_ex and chaos_per_div) else None
        out.append(
            LeagueEconomySummary(
                id=str(row.get("Value", "")),
                short_name=row.get("ShortName"),
                is_current=bool(row.get("IsCurrent", False)),
                base_currency=str(row.get("BaseCurrencyApiId") or "exalted"),
                divine_exalted=div_ex,
                chaos_exalted=chaos_ex,
                chaos_per_divine=chaos_per_div,
            )
        )
    return out


def parse_scout_currencies_by_category(
    raw: Any,
    *,
    category: str,
    league: str,
    rates: ReferenceRates,
    snap: _LeagueSnapshot,
) -> list[CurrencyQuote]:
    items = raw.get("Items", []) if isinstance(raw, Mapping) else []
    out: list[CurrencyQuote] = []
    seen_ids: set[str] = set()
    for row in items:
        raw_text = str(row.get("Text") or "")
        if _is_placeholder_item_name(raw_text):
            continue
        api_id = str(row.get("ApiId") or normalize_market_slug(raw_text))
        if not api_id:
            continue
        merged_entry = snap.entries_by_id.get(api_id)
        if merged_entry is not None:
            if merged_entry.quote is not None and merged_entry.id not in seen_ids:
                out.append(merged_entry.quote)
                seen_ids.add(merged_entry.id)
            continue
        price_ex = 1.0 if api_id == "exalted" else _positive_float(row.get("CurrentPrice"))
        if price_ex is None:
            continue
        chg_7d = _compute_7d_change_from_logs(row.get("PriceLogs"))
        out.append(
            _build_quote(
                item_id=api_id,
                name=str(row.get("Text") or api_id),
                category=str(row.get("CategoryApiId") or category).lower(),
                league=league,
                exalted_val=price_ex,
                rates=rates,
                volume_primary=None,
                change_7d_pct=chg_7d,
                source="poe2scout",
            )
        )
        seen_ids.add(api_id)

    # poe.ninja exchange overview covers categories poe2scout does not list at all
    # (e.g. LineageSupportGems, ultimatum Soul Cores, runes); merge those entries in.
    cat_filter = _normalize_category_filter(category)
    for entry in snap.entries_by_id.values():
        if entry.id in seen_ids or entry.quote is None:
            continue
        if not _matches_category(entry.category, cat_filter):
            continue
        out.append(entry.quote)
        seen_ids.add(entry.id)
    return out


def parse_scout_uniques_by_category(
    raw: Any,
    *,
    category: str,
    league: str,
    rates: ReferenceRates,
) -> list[UniqueMarketQuote]:
    items = raw.get("Items", []) if isinstance(raw, Mapping) else []
    out: list[UniqueMarketQuote] = []
    for row in items:
        price_ex = _positive_float(row.get("CurrentPrice"))
        if price_ex is None:
            continue
        name = str(row.get("Name") or row.get("Text") or "").strip()
        base_type = str(row.get("Type") or "").strip() or None
        if _is_placeholder_item_name(name):
            continue
        slug = normalize_market_slug(name)
        chg_7d = _compute_7d_change_from_logs(row.get("PriceLogs"))
        qty = row.get("CurrentQuantity")
        out.append(
            UniqueMarketQuote(
                id=slug,
                name=name,
                category=str(row.get("CategoryApiId") or category).lower(),
                league=league,
                exalted=price_ex,
                chaos=(price_ex / rates.chaos_exalted) if rates.chaos_exalted > 0 else None,
                divine=(price_ex / rates.divine_exalted) if rates.divine_exalted > 0 else None,
                volume_primary=None,
                change_7d_pct=chg_7d,
                source="poe2scout",
                base_type=base_type,
                is_chanceable=bool(row.get("IsChanceable", False)),
                quantity=int(qty) if isinstance(qty, (int, float)) else None,
            )
        )
    return out


def parse_scout_item_history(raw: Any) -> list[PriceHistoryPoint]:
    rows = raw.get("PriceHistory", []) if isinstance(raw, Mapping) else (raw or [])
    points: list[PriceHistoryPoint] = []
    for entry in rows:
        price = _positive_float(entry.get("Price"))
        if price is None:
            continue
        qty = entry.get("Quantity")
        points.append(
            PriceHistoryPoint(
                timestamp=str(entry.get("Time", "")),
                price_exalted=price,
                quantity=float(qty) if isinstance(qty, (int, float)) else None,
            )
        )
    return points


def fetch_remote_market_snapshot(
    *,
    manifest_url: str | None,
    league: str,
    base_cache: Path,
    ttl_seconds: float,
    http_client: Poe2HttpClient,
    now_fn: Callable[[], float],
    prefer_cn: bool,
    load_snapshot_fn: Callable[..., _LeagueSnapshot] | None = None,
) -> _LeagueSnapshot | None:
    if not manifest_url:
        return None
    cache_root = base_cache / "market_bundle"
    cache_root.mkdir(parents=True, exist_ok=True)
    url_tag = hashlib.sha256(manifest_url.encode("utf-8")).hexdigest()[:12]
    manifest_cache = cache_root / f"manifest_{url_tag}.json"
    now = now_fn()

    manifest: dict[str, Any] | None = None
    if manifest_cache.is_file():
        try:
            cached_doc = json.loads(manifest_cache.read_text(encoding="utf-8"))
            fetched_ts = float(cached_doc.get("_fetched_at") or 0.0)
            if (now - fetched_ts) <= min(ttl_seconds, 900.0) and isinstance(
                cached_doc.get("manifest"), dict
            ):
                manifest = cached_doc["manifest"]
        except (OSError, ValueError):
            manifest = None

    from poe2brain.pob.bootstrap import _candidate_github_urls

    if manifest is None:
        candidates = (
            _candidate_github_urls(manifest_url, cn=prefer_cn)
            if manifest_url.startswith("https://github.com/")
            else [manifest_url]
        )
        for cand_url in candidates:
            try:
                resp = http_client.get_response(cand_url)
                if resp.status_code == 404:
                    continue
                resp.raise_for_status()
                parsed = resp.json()
                if isinstance(parsed, dict) and isinstance(parsed.get("slices"), list):
                    manifest = parsed
                    try:
                        manifest_cache.write_text(
                            json.dumps({"_fetched_at": now, "manifest": manifest}),
                            encoding="utf-8",
                        )
                    except OSError:
                        pass
                    break
            except Exception:
                continue

    if manifest is None:
        return None

    target_low = league.strip().lower()
    slice_info: Mapping[str, Any] | None = None
    for sl in manifest.get("slices") or []:
        if (
            isinstance(sl, Mapping)
            and str(sl.get("league") or "").strip().lower() == target_low
        ):
            slice_info = sl
            break
    if slice_info is None:
        return None

    expected_sha = str(slice_info.get("sha256") or "").strip().lower()
    asset_ref = str(slice_info.get("url") or slice_info.get("asset") or "").strip()
    if not asset_ref:
        return None
    asset_url = asset_ref if "://" in asset_ref else urljoin(manifest_url, asset_ref)

    url_digest = hashlib.sha256(asset_url.encode("utf-8")).hexdigest()[:16]
    slice_cache = (
        cache_root / f"slice_{expected_sha[:24]}.json.gz"
        if expected_sha
        else cache_root / f"slice_{url_digest}.json.gz"
    )
    raw_gz: bytes | None = None
    if expected_sha and slice_cache.is_file():
        try:
            cand_bytes = slice_cache.read_bytes()
            if hashlib.sha256(cand_bytes).hexdigest().lower() == expected_sha:
                raw_gz = cand_bytes
        except OSError:
            raw_gz = None

    if raw_gz is None:
        asset_candidates = (
            _candidate_github_urls(asset_url, cn=prefer_cn)
            if asset_url.startswith("https://github.com/")
            else [asset_url]
        )
        for cand_asset in asset_candidates:
            try:
                s_resp = http_client.get_response(cand_asset)
                s_resp.raise_for_status()
                body = s_resp.content
                if expected_sha and hashlib.sha256(body).hexdigest().lower() != expected_sha:
                    continue
                raw_gz = body
                try:
                    slice_cache.write_bytes(body)
                except OSError:
                    pass
                break
            except Exception:
                continue

    if raw_gz is None:
        return None

    loader = load_snapshot_fn or load_snapshot_from_dict
    try:
        text = (
            gzip.decompress(raw_gz).decode("utf-8")
            if raw_gz[:2] == b"\x1f\x8b"
            else raw_gz.decode("utf-8")
        )
        payload = json.loads(text)
        if not isinstance(payload, Mapping):
            return None
        return loader(payload, fetched_at=now)
    except Exception:
        return None


def fetch_live_source_payloads(
    *,
    league: str,
    http_client: Poe2HttpClient,
    cached_get_fn: Callable[..., Any],
    scout_url_fn: Callable[[str], str],
    get_exchange_overview_fn: Callable[..., dict[str, Any]],
    get_item_overview_fn: Callable[..., dict[str, Any]],
    ninja_exchange_types: Sequence[str],
    ninja_item_types: Sequence[str],
    force_refresh: bool = False,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    enc_league = quote(league, safe="")

    # Warm sync_client once before parallel poe.ninja fetches
    _ = http_client.sync_client

    scout_refs: list[dict[str, Any]] = []
    scout_items: list[dict[str, Any]] = []
    scout_error: Exception | None = None

    try:
        raw_refs = cached_get_fn(
            scout_url_fn(f"/poe2/Leagues/{enc_league}/ReferenceCurrencies"),
            force_refresh=force_refresh,
        )
        if isinstance(raw_refs, list):
            scout_refs = raw_refs
        raw_items = cached_get_fn(
            scout_url_fn(f"/poe2/Leagues/{enc_league}/Items"),
            force_refresh=force_refresh,
        )
        if isinstance(raw_items, list):
            scout_items = raw_items
    except (httpx.HTTPError, OSError) as exc:
        scout_error = exc

    ninja_payloads: dict[str, dict[str, Any]] = {}
    ninja_item_payloads: dict[str, dict[str, Any]] = {}
    ninja_errors: list[Exception] = []

    def _load_ninja(extype: str) -> tuple[str, dict[str, Any] | None, Exception | None]:
        try:
            payload = get_exchange_overview_fn(
                extype, league=league, force_refresh=force_refresh
            )
            return extype, payload, None
        except (httpx.HTTPError, OSError) as exc:
            return extype, None, exc

    def _load_ninja_items(itype: str) -> tuple[str, dict[str, Any] | None, Exception | None]:
        try:
            payload = get_item_overview_fn(itype, league=league, force_refresh=force_refresh)
            return itype, payload, None
        except (httpx.HTTPError, OSError) as exc:
            return itype, None, exc

    if len(ninja_exchange_types) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(ninja_exchange_types))) as pool:
            for extype, payload, err in pool.map(_load_ninja, ninja_exchange_types):
                if payload:
                    ninja_payloads[extype] = payload
                elif err is not None:
                    ninja_errors.append(err)
    elif ninja_exchange_types:
        extype, payload, err = _load_ninja(ninja_exchange_types[0])
        if payload:
            ninja_payloads[extype] = payload
        elif err is not None:
            ninja_errors.append(err)

    if ninja_item_types:
        with ThreadPoolExecutor(max_workers=min(4, len(ninja_item_types))) as pool:
            for itype, payload, err in pool.map(_load_ninja_items, ninja_item_types):
                if payload:
                    ninja_item_payloads[itype] = payload
                elif err is not None:
                    ninja_errors.append(err)

    if not scout_refs and not scout_items and not ninja_payloads and not ninja_item_payloads:
        if scout_error is not None:
            raise scout_error
        if ninja_errors:
            raise ninja_errors[0]

    return scout_refs, scout_items, ninja_payloads, ninja_item_payloads


def _pick_exalted_price(
    cid: str,
    entry: _MergedMarketEntry,
    *,
    entries_by_id: Mapping[str, _MergedMarketEntry],
    ninja_payloads: Mapping[str, Mapping[str, Any]],
) -> tuple[float | None, str]:
    """Resolve canonical Exalted-equivalent price while filtering thin/troll scout quotes."""
    if cid == "exalted":
        src = (
            "poe2scout+poe.ninja"
            if (entry.scout_exalted is not None and entry.ninja_exalted is not None)
            else ("poe.ninja" if entry.ninja_exalted is not None else "poe2scout")
        )
        return 1.0, src
    if entry.ninja_exalted is not None and entry.ninja_exalted > 0:
        src = "poe2scout+poe.ninja" if entry.scout_exalted is not None else "poe.ninja"
        return entry.ninja_exalted, src
    if entry.scout_exalted is not None and entry.scout_exalted > 0:
        if cid in _SHARD_PARENT_ORBS and "Currency" in ninja_payloads:
            parent_entry = entries_by_id.get(_SHARD_PARENT_ORBS[cid])
            parent_ex = (
                (parent_entry.ninja_exalted or parent_entry.scout_exalted)
                if parent_entry is not None
                else None
            )
            if entry.scout_exalted > max(5.0, (parent_ex or 5.0) * 0.5):
                return None, "poe2scout"
        if (
            entry.category == "runes"
            and "Runes" in ninja_payloads
            and cid.startswith("lesser-")
            and cid.endswith("-rune")
        ):
            g_entry = entries_by_id.get("greater-" + cid.removeprefix("lesser-"))
            b_entry = entries_by_id.get(cid.removeprefix("lesser-"))
            refs = [
                val
                for val in (
                    g_entry.ninja_exalted if g_entry is not None else None,
                    b_entry.ninja_exalted if b_entry is not None else None,
                )
                if val is not None and val > 0
            ]
            if entry.scout_exalted > max(25.0, min(refs, default=25.0)):
                return None, "poe2scout"
        if entry.category == "essences" and "Essences" in ninja_payloads:
            g_slug: str | None = None
            if cid.startswith("lesser-essence-of-"):
                g_slug = "greater-" + cid.removeprefix("lesser-")
            elif cid.startswith("essence-of-"):
                rest = cid.removeprefix("essence-of-")
                if rest not in (
                    "delirium",
                    "horror",
                    "hysteria",
                    "insanity",
                    "the-breach",
                    "the-abyss",
                ):
                    g_slug = f"greater-essence-of-{rest}"
            if g_slug is not None:
                g_entry = entries_by_id.get(g_slug)
                g_ex = (
                    (g_entry.ninja_exalted or g_entry.scout_exalted)
                    if g_entry is not None
                    else None
                )
                if entry.scout_exalted > max(25.0, g_ex or 25.0):
                    return None, "poe2scout"
        return entry.scout_exalted, "poe2scout"
    return None, "poe2scout"


def sanitize_crafting_quotes(
    quotes: Mapping[str, CurrencyQuote | None],
    *,
    rates: ReferenceRates | None = None,
    reference_prices: Mapping[str, float] | None = None,
    scout_fallbacks: Mapping[str, float] | None = None,
    anomalies: list[str] | None = None,
    include_required_slugs: bool = True,
) -> dict[str, CurrencyQuote | None]:
    """Canonical market-price sanitizer for PoE2 crafting currencies (`{slug: Quote | None}`).

    Invariants:
    - `exalted` is always `1.0`.
    - Unpriced (`<= 0`) or unavailable/removed crafting orbs are NEVER returned as `0`;
      they are explicitly mapped to `None`.
    - Thin-volume (`< 0.08 Div`) dust lowballs and RMT spikes are floored/capped (against
      `reference_prices` when supplied and category floors for Boss Omens, Alloys, and Perfect
      Essences), illiquid lesser/normal essences & runes are capped below their greater tier,
      and Basic <= Greater <= Perfect orb monotonicity is enforced.
    """
    bulk: dict[str, CurrencyQuote | None] = {}
    ref_lookup: dict[str, float] = {}
    if reference_prices:
        for rk, rv in reference_prices.items():
            if rv is not None and float(rv) > 0:
                ref_lookup[rk] = float(rv)
                ref_lookup[normalize_market_slug(rk)] = float(rv)

    def _record(msg: str) -> None:
        if anomalies is not None:
            anomalies.append(msg)

    def _reprice(q: CurrencyQuote, new_ex: float) -> CurrencyQuote:
        rounded = round(float(new_ex), 6)
        if rates is not None:
            return _build_quote(
                item_id=q.id,
                name=q.name,
                category=q.category,
                league=q.league,
                exalted_val=rounded,
                rates=rates,
                volume_primary=q.volume_primary,
                change_7d_pct=q.change_7d_pct,
                source=q.source,
            )
        scale = rounded / q.exalted if q.exalted > 0 else 1.0
        return q.model_copy(
            update={
                "exalted": rounded,
                "chaos": round(q.chaos * scale, 6) if q.chaos is not None else None,
                "divine": round(q.divine * scale, 6) if q.divine is not None else None,
            }
        )

    by_id: dict[str, CurrencyQuote | None] = {}
    for key, raw_q in quotes.items():
        if raw_q is not None and raw_q.exalted > 0:
            cid = normalize_market_slug(raw_q.id) or normalize_market_slug(key)
            by_id.setdefault(cid, raw_q)
        else:
            cid = normalize_market_slug(key)
            by_id.setdefault(cid, None)

    for cid, orig_val in by_id.items():
        val = orig_val
        if val is not None:
            if cid == "exalted" and val.exalted != 1.0:
                val = _reprice(val, 1.0)
            vol = val.volume_primary
            is_thin = vol is None or vol < MIN_TRUSTED_EXCHANGE_VOLUME_DIV
            ref_ex = ref_lookup.get(val.name) or ref_lookup.get(cid)
            if is_thin:
                if ref_ex is not None and val.exalted < 0.25 * ref_ex:
                    _record(
                        f"Floored illiquid lowball {val.name}: {val.exalted:.2f} Ex "
                        f"(vol={vol} Div) -> {ref_ex:.2f} Ex"
                    )
                    val = _reprice(val, ref_ex)
                elif (
                    cid
                    in (
                        "omen-of-the-liege",
                        "omen-of-the-blackblooded",
                        "omen-of-the-sovereign",
                    )
                    and val.exalted < 25.0
                ):
                    _record(
                        f"Floored illiquid boss omen {val.name}: {val.exalted:.2f} Ex "
                        f"(vol={vol} Div) -> 25.00 Ex"
                    )
                    val = _reprice(val, 25.0)
                elif cid.endswith("-alloy") and val.exalted < 25.0:
                    _record(
                        f"Floored illiquid alloy {val.name}: {val.exalted:.2f} Ex "
                        f"(vol={vol} Div) -> 25.00 Ex"
                    )
                    val = _reprice(val, 25.0)
                elif cid.startswith("perfect-essence-of-") and val.exalted < 15.0:
                    _record(
                        f"Floored illiquid perfect essence {val.name}: {val.exalted:.2f} Ex "
                        f"(vol={vol} Div) -> 15.00 Ex"
                    )
                    val = _reprice(val, 15.0)
                elif ref_ex is not None and val.exalted > 8.0 * ref_ex and ref_ex <= 10.0:
                    _record(
                        f"Capped illiquid spike {val.name}: {val.exalted:.2f} Ex "
                        f"(vol={vol} Div) -> {ref_ex:.2f} Ex"
                    )
                    val = _reprice(val, ref_ex)

            # Cap illiquid lesser/normal essences & runes that exceed their greater counterpart
            if vol is None or vol < 0.25:
                g_slug: str | None = None
                cap_mult = 0.8
                if cid.startswith("lesser-essence-of-"):
                    g_slug = "greater-" + cid.removeprefix("lesser-")
                    cap_mult = 0.5
                elif cid.startswith("essence-of-"):
                    rest = cid.removeprefix("essence-of-")
                    if rest not in (
                        "delirium",
                        "horror",
                        "hysteria",
                        "insanity",
                        "the-breach",
                        "the-abyss",
                    ):
                        g_slug = f"greater-essence-of-{rest}"
                elif cid.startswith("lesser-") and cid.endswith("-rune"):
                    g_slug = "greater-" + cid.removeprefix("lesser-")
                    cap_mult = 0.5
                if g_slug:
                    g_quote = by_id.get(g_slug)
                    if (
                        g_quote is not None
                        and g_quote.exalted > 0
                        and val.exalted > g_quote.exalted
                    ):
                        capped = max(0.5, g_quote.exalted * cap_mult)
                        _record(
                            f"Capped illiquid lower tier {val.name}: {val.exalted:.2f} Ex "
                            f"> {g_quote.name} ({g_quote.exalted:.2f} Ex) -> {capped:.2f} Ex"
                        )
                        val = _reprice(val, capped)

        bulk[cid] = val
        if val is not None:
            name_slug = normalize_market_slug(val.name)
            if name_slug and name_slug not in bulk:
                bulk[name_slug] = val

    # Bridge canonical slugs <-> full-name aliases before tier monotonicity checks
    for alias_key, target_slug in DIRECT_SLUG_ALIASES.items():
        if len(alias_key) <= 2:
            continue
        if bulk.get(target_slug) is None and bulk.get(alias_key) is not None:
            bulk[target_slug] = bulk[alias_key]
        elif bulk.get(alias_key) is None and bulk.get(target_slug) is not None:
            bulk[alias_key] = bulk[target_slug]

    # Enforce Basic <= Greater <= Perfect orb monotonicity on thin-volume inversions
    for low_s, mid_s, high_s in _TIERED_ORB_SLUG_CHAINS:
        q_low = bulk.get(low_s)
        q_mid = bulk.get(mid_s)
        q_high = bulk.get(high_s)
        if q_low is not None and q_mid is not None and q_mid.exalted < q_low.exalted:
            mid_vol = q_mid.volume_primary
            if mid_vol is None or mid_vol < 0.5:
                scout_mid = scout_fallbacks.get(mid_s) if scout_fallbacks else None
                upper_bound = q_high.exalted if q_high else q_low.exalted * 25.0
                ref_mid = ref_lookup.get(q_mid.name) or ref_lookup.get(mid_s)
                if scout_mid is not None and q_low.exalted <= scout_mid <= upper_bound:
                    fixed_mid = scout_mid
                elif ref_mid is not None and q_low.exalted <= ref_mid <= upper_bound:
                    fixed_mid = ref_mid
                else:
                    fixed_mid = q_low.exalted * 1.25
                _record(
                    f"Monotonicity fix {q_mid.name}: {q_mid.exalted:.2f} Ex < {q_low.name} "
                    f"({q_low.exalted:.2f} Ex, vol={mid_vol}) -> {fixed_mid:.2f} Ex"
                )
                q_mid = _reprice(q_mid, fixed_mid)
                bulk[mid_s] = q_mid
                bulk[normalize_market_slug(q_mid.name)] = q_mid
        if q_mid is not None and q_high is not None and q_high.exalted < q_mid.exalted:
            high_vol = q_high.volume_primary
            if high_vol is None or high_vol < 0.5:
                ref_high = ref_lookup.get(q_high.name) or ref_lookup.get(high_s)
                fixed_high = (
                    max(q_mid.exalted * 1.5, ref_high)
                    if ref_high is not None
                    else q_mid.exalted * 1.5
                )
                _record(
                    f"Monotonicity fix {q_high.name}: {q_high.exalted:.2f} Ex < {q_mid.name} "
                    f"({q_mid.exalted:.2f} Ex, vol={high_vol}) -> {fixed_high:.2f} Ex"
                )
                q_high = _reprice(q_high, fixed_high)
                bulk[high_s] = q_high
                bulk[normalize_market_slug(q_high.name)] = q_high

    if include_required_slugs:
        for required_slug in REQUIRED_CRAFTING_SLUGS:
            if required_slug not in bulk:
                q_req = by_id.get(required_slug)
                bulk[required_slug] = (
                    q_req if (q_req is not None and q_req.exalted > 0) else None
                )

    # Register clean crafting lever / full-name aliases without clobbering priced entries
    for alias_key, target_slug in DIRECT_SLUG_ALIASES.items():
        if len(alias_key) <= 2:
            continue
        if bulk.get(target_slug) is not None:
            bulk[alias_key] = bulk[target_slug]
        elif alias_key not in bulk and target_slug in bulk:
            bulk[alias_key] = None

    return bulk


def sanitize_bulk_crafting_prices(
    snap: _LeagueSnapshot,
    *,
    reference_prices: Mapping[str, float] | None = None,
    anomalies: list[str] | None = None,
) -> dict[str, CurrencyQuote | None]:
    """Return `{currency_slug: CurrencyQuote | None}` for the crafting engine."""
    raw_quotes: dict[str, CurrencyQuote | None] = {}
    scout_fallbacks: dict[str, float] = {}
    for entry in snap.entries_by_id.values():
        if entry.category not in CRAFTING_CATEGORIES:
            continue
        raw_quotes[entry.id] = (
            entry.quote if (entry.quote is not None and entry.quote.exalted > 0) else None
        )
        if entry.scout_exalted is not None and entry.scout_exalted > 0:
            scout_fallbacks[entry.id] = entry.scout_exalted

    for required_slug in REQUIRED_CRAFTING_SLUGS:
        if required_slug not in raw_quotes:
            entry = snap.entries_by_id.get(required_slug)
            raw_quotes[required_slug] = (
                entry.quote
                if (entry is not None and entry.quote is not None and entry.quote.exalted > 0)
                else None
            )

    return sanitize_crafting_quotes(
        raw_quotes,
        rates=snap.rates,
        reference_prices=reference_prices,
        scout_fallbacks=scout_fallbacks,
        anomalies=anomalies,
        include_required_slugs=True,
    )


def _build_league_snapshot(
    *,
    league: str,
    fetched_at: float,
    scout_refs: Sequence[Mapping[str, Any]],
    scout_items: Sequence[Mapping[str, Any]],
    ninja_payloads: Mapping[str, Mapping[str, Any]],
    ninja_item_payloads: Mapping[str, Mapping[str, Any]] | None = None,
) -> _LeagueSnapshot:
    ref_map: dict[str, float] = {"exalted": 1.0}
    for r in scout_refs:
        api_id = str(r.get("ApiId") or "").strip().lower()
        rel_price = _positive_float(r.get("RelativePrice"))
        if api_id and rel_price is not None:
            ref_map[api_id] = rel_price
    ref_map["exalted"] = 1.0

    ninja_div_ex: float | None = None
    ninja_chaos_per_div: float | None = None
    for payload in (*ninja_payloads.values(), *(ninja_item_payloads or {}).values()):
        core = payload.get("core")
        if isinstance(core, Mapping) and str(core.get("primary") or "").lower() == "divine":
            crates = core.get("rates")
            if isinstance(crates, Mapping):
                ninja_div_ex = _positive_float(crates.get("exalted"))
                ninja_chaos_per_div = _positive_float(crates.get("chaos"))
                if ninja_div_ex is not None:
                    break

    quoted_divine = ref_map.get("divine") or ninja_div_ex
    quoted_chaos = ref_map.get("chaos")
    if quoted_chaos is None and ninja_div_ex and ninja_chaos_per_div:
        quoted_chaos = ninja_div_ex / ninja_chaos_per_div
    divine_ex = quoted_divine or 450.0
    chaos_ex = quoted_chaos or max(1.0, divine_ex / 12.5)
    chaos_per_div = divine_ex / chaos_ex if chaos_ex > 0 else 12.5

    rates = ReferenceRates(
        league=league,
        base_currency="exalted",
        exalted=1.0,
        chaos_exalted=chaos_ex,
        divine_exalted=divine_ex,
        chaos_per_divine=chaos_per_div,
        ninja_divine_exalted=ninja_div_ex,
        ninja_chaos_per_divine=ninja_chaos_per_div,
        rates_in_exalted=dict(ref_map),
    )

    entries_by_id: dict[str, _MergedMarketEntry] = {}
    alias_to_id: dict[str, str] = {}

    def _register_alias(alias: str | None, target_id: str) -> None:
        if not alias:
            return
        norm = normalize_market_slug(alias)
        if norm and norm not in alias_to_id:
            alias_to_id[norm] = target_id
        raw_low = alias.strip().lower()
        if raw_low and raw_low not in alias_to_id:
            alias_to_id[raw_low] = target_id

    # 1. Ingest poe2scout bulk /Items snapshot (currencies + 800+ uniques)
    for row in scout_items:
        api_id_raw = row.get("ApiId")
        category = str(row.get("CategoryApiId") or "currency").strip().lower()
        name_val = str(row.get("Name") or row.get("Text") or api_id_raw or "").strip()
        text_val = str(row.get("Text") or "").strip()
        if (
            not name_val
            or _is_placeholder_item_name(name_val)
            or _is_placeholder_item_name(text_val)
        ):
            continue
        base_type = str(row.get("Type") or "").strip() or None
        scout_item_id = int(row["ItemId"]) if isinstance(row.get("ItemId"), int) else None
        raw_price = _positive_float(row.get("CurrentPrice"))
        is_reliquary_key = is_reliquary_key_item(name_val, category=category)

        if is_reliquary_key:
            cid = (
                normalize_market_slug(name_val)
                or f"vaultkey-{str(api_id_raw or scout_item_id or 'key').strip().lower()}"
            )
        elif api_id_raw:
            cid = str(api_id_raw).strip().lower()
        else:
            base_slug = normalize_market_slug(name_val)
            if not base_slug:
                continue
            existing = entries_by_id.get(base_slug)
            if existing is None:
                cid = base_slug
            elif existing.base_type == base_type:
                # Duplicate unique variant (e.g., unpriced foil vs priced standard): keep priced one
                if existing.scout_exalted is None and raw_price is not None:
                    existing.scout_exalted = raw_price
                    if scout_item_id is not None:
                        existing.item_id = scout_item_id
                continue
            else:
                cid = normalize_market_slug(f"{name_val}-{base_type or scout_item_id or 'alt'}")

        if cid == "exalted":
            raw_price = 1.0

        entries_by_id[cid] = _MergedMarketEntry(
            id=cid,
            name=name_val,
            category=category,
            league=league,
            item_id=scout_item_id,
            base_type=base_type,
            scout_exalted=raw_price,
            ninja_exalted=None,
            volume_divine=None,
            max_volume_currency=None,
            change_7d_pct=None,
            quote=None,
        )
        _register_alias(cid, cid)
        _register_alias(name_val, cid)
        _register_alias(row.get("Text"), cid)
        if base_type:
            _register_alias(f"{name_val} {base_type}", cid)
        if scout_item_id is not None:
            alias_to_id[str(scout_item_id)] = cid

    for ref_slug, ref_name, ref_val in (
        ("exalted", "Exalted Orb", 1.0),
        ("chaos", "Chaos Orb", quoted_chaos),
        ("divine", "Divine Orb", quoted_divine),
    ):
        if ref_slug not in entries_by_id:
            entries_by_id[ref_slug] = _MergedMarketEntry(
                id=ref_slug,
                name=ref_name,
                category="currency",
                league=league,
                item_id=None,
                base_type=None,
                scout_exalted=ref_val,
                ninja_exalted=None,
                volume_divine=None,
                max_volume_currency=None,
                change_7d_pct=None,
                quote=None,
            )
            _register_alias(ref_slug, ref_slug)
            _register_alias(ref_name, ref_slug)

    # 2. Enrich & merge with poe.ninja exchange overviews (volume, sparklines, VWAP rates)
    for extype, payload in ninja_payloads.items():
        core = payload.get("core") if isinstance(payload.get("core"), Mapping) else {}
        ninja_cat = _NINJA_TYPE_TO_CATEGORY.get(extype, extype.lower())

        item_meta_by_id: dict[str, Mapping[str, Any]] = {}
        for meta in payload.get("items") or []:
            if isinstance(meta, Mapping) and meta.get("id"):
                item_meta_by_id[str(meta["id"]).strip().lower()] = meta
        for meta in core.get("items") or []:
            if isinstance(meta, Mapping) and meta.get("id"):
                mid = str(meta["id"]).strip().lower()
                item_meta_by_id.setdefault(mid, meta)

        for line in payload.get("lines") or []:
            if not isinstance(line, Mapping) or not line.get("id"):
                continue
            lid = str(line["id"]).strip().lower()
            meta = item_meta_by_id.get(lid, {})
            details_id = str(meta.get("detailsId") or "").strip().lower() or None
            display_name = str(meta.get("name") or lid).strip()
            if _is_placeholder_item_name(display_name):
                continue

            ninja_ex = 1.0 if lid == "exalted" else _extract_ninja_exalted_price(line, core)
            vol_div = _positive_float(line.get("volumePrimaryValue"))
            max_vol_curr = (
                str(line.get("maxVolumeCurrency")) if line.get("maxVolumeCurrency") else None
            )
            spark = line.get("sparkline")
            chg_7d: float | None = None
            if isinstance(spark, Mapping) and isinstance(spark.get("totalChange"), (int, float)):
                chg_7d = float(spark["totalChange"])

            is_reliquary_line = is_reliquary_key_item(display_name, details_id=details_id)
            if is_reliquary_line:
                rel_slug = normalize_market_slug(display_name) or details_id or f"vaultkey-{lid}"
                if rel_slug in entries_by_id:
                    target_id = rel_slug
                elif details_id and details_id in entries_by_id:
                    target_id = details_id
                else:
                    target_id = rel_slug
            else:
                target_id = lid
                if target_id not in entries_by_id and details_id and details_id in entries_by_id:
                    target_id = details_id
                elif target_id not in entries_by_id:
                    norm_name = normalize_market_slug(display_name)
                    if norm_name in alias_to_id:
                        target_id = alias_to_id[norm_name]

            entry = entries_by_id.get(target_id)
            if entry is None:
                entry = _MergedMarketEntry(
                    id=target_id,
                    name=display_name,
                    category="vaultkeys" if is_reliquary_line else ninja_cat,
                    league=league,
                    item_id=None,
                    base_type=None,
                    scout_exalted=None,
                    ninja_exalted=ninja_ex,
                    volume_divine=vol_div,
                    max_volume_currency=max_vol_curr,
                    change_7d_pct=chg_7d,
                    quote=None,
                )
                entries_by_id[target_id] = entry
            else:
                if ninja_ex is not None:
                    entry.ninja_exalted = ninja_ex
                if vol_div is not None:
                    entry.volume_divine = vol_div
                if max_vol_curr is not None:
                    entry.max_volume_currency = max_vol_curr
                if chg_7d is not None:
                    entry.change_7d_pct = chg_7d

            if not is_reliquary_line:
                _register_alias(lid, target_id)
            _register_alias(details_id, target_id)
            _register_alias(display_name, target_id)

    # 2b. Enrich with poe.ninja documented stash item overviews (Uniques, Charms, Precursor Tablets)
    for itype, payload in (ninja_item_payloads or {}).items():
        core = payload.get("core") if isinstance(payload.get("core"), Mapping) else {}
        item_cat = _NINJA_ITEM_TYPE_TO_CATEGORY.get(itype, itype.lower())
        raw_lines = [ln for ln in (payload.get("lines") or []) if isinstance(ln, Mapping)]
        # Process uncorrupted, higher-listing rows first so clean floor variants win base slugs
        raw_lines.sort(
            key=lambda ln: (
                bool(ln.get("corrupted", False)),
                -int(ln.get("listingCount") or 0),
            )
        )
        for line in raw_lines:
            display_name = str(line.get("name") or "").strip()
            if not display_name or _is_placeholder_item_name(display_name):
                continue
            listing_cnt = int(line.get("listingCount") or 0)
            if listing_cnt < 3:
                continue
            ninja_ex = _extract_ninja_exalted_price(line, core)
            if ninja_ex is None or ninja_ex <= 0:
                continue
            base_type = str(line.get("baseType") or "").strip() or None
            variant = str(line.get("variant") or "").strip() or None
            details_id = str(line.get("detailsId") or "").strip().lower() or None
            is_corrupted = bool(line.get("corrupted", False))
            spark = line.get("sparkLine") or line.get("sparkline")
            chg_7d: float | None = None
            if isinstance(spark, Mapping) and isinstance(spark.get("totalChange"), (int, float)):
                chg_7d = float(spark["totalChange"])

            base_slug = normalize_market_slug(display_name)
            if itype == "PrecursorTablets" and variant:
                target_id = normalize_market_slug(f"{display_name}-{variant}")
            else:
                target_id = alias_to_id.get(base_slug) or base_slug
            if not target_id:
                continue

            existing = entries_by_id.get(target_id)
            disp_full = (
                f"{display_name} ({variant})"
                if (itype == "PrecursorTablets" and variant)
                else display_name
            )
            if existing is None:
                entries_by_id[target_id] = _MergedMarketEntry(
                    id=target_id,
                    name=disp_full,
                    category=item_cat,
                    league=league,
                    item_id=None,
                    base_type=base_type,
                    scout_exalted=None,
                    ninja_exalted=ninja_ex,
                    volume_divine=None,
                    max_volume_currency=None,
                    change_7d_pct=chg_7d,
                    quote=None,
                )
            else:
                if existing.change_7d_pct is None and chg_7d is not None:
                    existing.change_7d_pct = chg_7d
                # Preserve poe2scout uncorrupted unique floor when present; fill missing quotes
                if (
                    existing.scout_exalted is None
                    and existing.ninja_exalted is None
                    and not is_corrupted
                ):
                    existing.ninja_exalted = ninja_ex

            _register_alias(target_id, target_id)
            if not is_corrupted:
                _register_alias(display_name, target_id)
                if base_type:
                    _register_alias(f"{display_name} {base_type}", target_id)
            if details_id and details_id not in entries_by_id:
                _register_alias(details_id, target_id)

    # 3. Resolve self-consistent reference rates (`exalted=1`, `chaos.chaos=1`, `divine.divine=1`)
    if "divine" in entries_by_id:
        resolved_div, _ = _pick_exalted_price(
            "divine",
            entries_by_id["divine"],
            entries_by_id=entries_by_id,
            ninja_payloads=ninja_payloads,
        )
        if resolved_div is not None and resolved_div > 0:
            rates.divine_exalted = resolved_div
            rates.rates_in_exalted["divine"] = resolved_div
    if "chaos" in entries_by_id:
        resolved_chaos, _ = _pick_exalted_price(
            "chaos",
            entries_by_id["chaos"],
            entries_by_id=entries_by_id,
            ninja_payloads=ninja_payloads,
        )
        if resolved_chaos is not None and resolved_chaos > 0:
            rates.chaos_exalted = resolved_chaos
            rates.rates_in_exalted["chaos"] = resolved_chaos
    if rates.chaos_exalted > 0:
        rates.chaos_per_divine = rates.divine_exalted / rates.chaos_exalted

    # 4. Finalize normalized CurrencyQuote (`exalted = 1.0` unit) & populate rates_in_exalted
    for cid, entry in entries_by_id.items():
        chosen_ex, source = _pick_exalted_price(
            cid,
            entry,
            entries_by_id=entries_by_id,
            ninja_payloads=ninja_payloads,
        )

        if chosen_ex is not None and chosen_ex > 0:
            entry.quote = _build_quote(
                item_id=cid,
                name=entry.name,
                category=entry.category,
                league=league,
                exalted_val=chosen_ex,
                rates=rates,
                volume_primary=entry.volume_divine,
                change_7d_pct=entry.change_7d_pct,
                source=source,
            )
            if entry.category in CRAFTING_CATEGORIES or entry.category == "fragments":
                rates.rates_in_exalted[cid] = chosen_ex

    rates.rates_in_exalted["exalted"] = 1.0

    for alias_key, target_slug in DIRECT_SLUG_ALIASES.items():
        if target_slug in entries_by_id:
            alias_to_id.setdefault(alias_key, target_slug)
        if target_slug in rates.rates_in_exalted:
            rates.rates_in_exalted.setdefault(alias_key, rates.rates_in_exalted[target_slug])

    return _LeagueSnapshot(
        fetched_at=fetched_at,
        rates=rates,
        entries_by_id=entries_by_id,
        alias_to_id=alias_to_id,
    )


def export_snapshot_dict(
    snap: _LeagueSnapshot,
    *,
    patch: str = POE2_PATCH,
    updated_at: str | None = None,
) -> dict[str, Any]:
    entries_out: list[dict[str, Any]] = []
    for cid in sorted(snap.entries_by_id):
        e = snap.entries_by_id[cid]
        entries_out.append(
            {
                "id": e.id,
                "name": e.name,
                "category": e.category,
                "league": e.league,
                "item_id": e.item_id,
                "base_type": e.base_type,
                "scout_exalted": e.scout_exalted,
                "ninja_exalted": e.ninja_exalted,
                "volume_divine": e.volume_divine,
                "max_volume_currency": e.max_volume_currency,
                "change_7d_pct": e.change_7d_pct,
                "quote": e.quote.model_dump(mode="json") if e.quote is not None else None,
            }
        )
    return {
        "schema_version": 1,
        "patch": patch,
        "league": snap.rates.league,
        "updated_at": updated_at,
        "rates": snap.rates.model_dump(mode="json"),
        "entries": entries_out,
        "aliases": dict(sorted(snap.alias_to_id.items())),
    }


def load_snapshot_from_dict(
    payload: Mapping[str, Any],
    *,
    fetched_at: float,
) -> _LeagueSnapshot:
    rates = ReferenceRates.model_validate(payload["rates"])
    entries_by_id: dict[str, _MergedMarketEntry] = {}
    for row in payload.get("entries") or []:
        if not isinstance(row, Mapping) or not row.get("id"):
            continue
        q_raw = row.get("quote")
        quote_obj = CurrencyQuote.model_validate(q_raw) if isinstance(q_raw, Mapping) else None
        cid = str(row["id"])
        entries_by_id[cid] = _MergedMarketEntry(
            id=cid,
            name=str(row.get("name") or cid),
            category=str(row.get("category") or "currency"),
            league=str(row.get("league") or rates.league),
            item_id=int(row["item_id"]) if isinstance(row.get("item_id"), int) else None,
            base_type=str(row["base_type"]) if row.get("base_type") else None,
            scout_exalted=_positive_float(row.get("scout_exalted")),
            ninja_exalted=_positive_float(row.get("ninja_exalted")),
            volume_divine=_positive_float(row.get("volume_divine")),
            max_volume_currency=(
                str(row["max_volume_currency"]) if row.get("max_volume_currency") else None
            ),
            change_7d_pct=(
                float(row["change_7d_pct"])
                if isinstance(row.get("change_7d_pct"), (int, float))
                else None
            ),
            quote=quote_obj,
        )
    raw_aliases = payload.get("aliases")
    alias_to_id = (
        {str(k): str(v) for k, v in raw_aliases.items() if str(v) in entries_by_id}
        if isinstance(raw_aliases, Mapping)
        else {}
    )
    return _LeagueSnapshot(
        fetched_at=fetched_at,
        rates=rates,
        entries_by_id=entries_by_id,
        alias_to_id=alias_to_id,
    )
