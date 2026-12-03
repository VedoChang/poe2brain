# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Live poe.ninja fetchers, timeline probing, and multi-site PoB URL resolvers."""

from __future__ import annotations

import base64
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal
from urllib.parse import ParseResult, parse_qs, quote, unquote, urlparse

import httpx

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH, POENINJA_POE2_BASE_URL
from poe2brain.http import BrowserVerificationRequired, get_cached_json
from poe2brain.models.builds import CharacterTimelinePoint, CharacterTimelineReport
from poe2brain.models.ninja import (
    NinjaCharacterImport,
    NinjaClassStatistic,
    NinjaSnapshotInfo,
    NinjaSnapshotStateReport,
)
from poe2brain.ninja.protobuf import decode_ndic_dictionary
from poe2brain.ninja.scoring import (
    _T0_TRADE_CHASE_UNIQUES,
    _derive_mobility_and_chase,
    _norm_token,
)
from poe2brain.ninja.store import compute_pob_hash, normalize_league_slug, utc_now_iso
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml, inspect_pob2_xml_or_code
from poe2brain.pob.cn import (
    cn_export_name,
    cn_export_url,
    fetch_wegame_bundle,
    read_cn_export_code,
    wegame_bundle_to_pob2_code,
    wegame_share_code,
)

POENINJA_ORIGIN: str = "https://poe.ninja"
POENINJA_BUILD_INDEX_URL: str = f"{POENINJA_POE2_BASE_URL}/data/build-index-state"
POENINJA_INDEX_STATE_URL: str = f"{POENINJA_POE2_BASE_URL}/data/index-state"
POENINJA_SNAPSHOT_VERSIONS_URL: str = f"{POENINJA_POE2_BASE_URL}/data/snapshot-versions"
POENINJA_CHAR_POB_RAW_URL: str = f"{POENINJA_ORIGIN}/poe2/pob/raw/overview/code"
POENINJA_SHARE_POB_RAW_BASE_URL: str = f"{POENINJA_ORIGIN}/poe2/pob/raw"
POENINJA_DICTIONARY_BASE_URL: str = f"{POENINJA_ORIGIN}/api/lookup/poe2/builds/dictionary"

DEFAULT_BUILD_INDEX_TTL_SECONDS: float = 1800.0
DEFAULT_SNAPSHOT_TTL_SECONDS: float = 900.0
DEFAULT_CHAR_POB_TTL_SECONDS: float = 1800.0
DEFAULT_DICTIONARY_TTL_SECONDS: float = 86400.0
DEFAULT_MIN_UNCACHED_CHAR_INTERVAL_SECONDS: float = 1.0

_NINJA_CHAR_URL_RE = re.compile(
    r"^https?://(?:www\.)?poe2?\.ninja/(?:poe2/)?builds/([^/?#]+)/character/([^/?#]+)/([^/?#]+)/?$",
    re.IGNORECASE,
)
_NINJA_PROFILE_URL_RE = re.compile(
    r"^https?://(?:www\.)?poe2?\.ninja/(?:poe2/)?profile/([^/?#]+)/(?:([^/?#]+)/)?character/([^/?#]+)/?$",
    re.IGNORECASE,
)
_NINJA_POB_SHARE_RE = re.compile(
    r"^https?://(?:www\.)?poe2?\.ninja/(?:poe2/)?pob/(?:raw/)?([A-Za-z0-9_-]+)/?$",
    re.IGNORECASE,
)
_POE2DB_POB_RE = re.compile(
    r"^https?://(?:www\.)?poe2db\.tw/(?:[a-z]{2}(?:-[a-z]{2})?/)?pob/([A-Za-z0-9_-]+)(?:/raw)?/?$",
    re.IGNORECASE,
)
_MAXROLL_POB_RE = re.compile(
    r"^https?://(?:www\.)?maxroll\.gg/poe2/(?:api/)?pob/([A-Za-z0-9_-]+)/?$",
    re.IGNORECASE,
)
_POBBIN_POB_RE = re.compile(
    r"^https?://(?:www\.)?pobb\.in/(?:u/[^/]+/)?(?:pob/)?([A-Za-z0-9_-]+)(?:/raw)?/?$",
    re.IGNORECASE,
)
_TM_LABEL_RE = re.compile(r"^(hour|day|week|month)-(\d+)$", re.IGNORECASE)

ShareSourceKind = Literal[
    "poeninja_live_pob",
    "poeninja_share_pob",
    "poe2db_pob",
    "maxroll_pob",
    "pobbin_pob",
    "poeninja_archived_corpus",
    "wegame_share",
]


def assert_not_protected_url(url: str) -> None:
    parsed = urlparse(url)
    path_low = parsed.path.lower()
    if "/api/protected/" in path_low:
        raise ValueError(
            "Refusing to call poe.ninja '/api/protected/...' endpoint (gated behind "
            "Cloudflare bot protection and marked closed/internal by poe.ninja). "
            "Use '/poe2/pob/raw/overview/code' or a PoB2 share code instead."
        )


def _league_family_specs(
    league: str,
) -> tuple[
    Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"],
    dict[Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"], tuple[str, str, str]],
]:
    """Return `(requested_mode, {mode: (display_name, league_url_slug, snapshot_name_slug)})`."""
    raw = league.strip() or DEFAULT_LEAGUE
    low = raw.lower()

    slug_norm = _norm_token(raw)
    if slug_norm in ("forbiddenrites", "scforbiddenrites"):
        raw, low = "Forbidden Rites", "forbidden rites"
    elif slug_norm in ("forbiddenriteshc", "hcforbiddenrites"):
        raw, low = "HC Forbidden Rites", "hc forbidden rites"
    elif slug_norm in ("forbiddenritesssf", "ssfforbiddenrites"):
        raw, low = "SSF Forbidden Rites", "ssf forbidden rites"
    elif slug_norm in ("forbiddenriteshcssf", "hcssfforbiddenrites"):
        raw, low = "HC SSF Forbidden Rites", "hc ssf forbidden rites"

    is_hc = low.startswith("hc ") or "hardcore" in low or low.endswith("hc")
    is_ssf = "ssf" in low

    base = raw
    for prefix in ("HC SSF ", "HCSSF ", "SSF HC ", "HC ", "Hardcore SSF ", "Hardcore ", "SSF "):
        if base.lower().startswith(prefix.lower()):
            base = base[len(prefix) :].strip()
            break
    if not base:
        base = DEFAULT_LEAGUE

    base_url = _norm_token(base)
    base_snap = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")

    family: dict[Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"], tuple[str, str, str]] = {
        "sc_trade": (base, base_url, base_snap),
        "hc_trade": (f"HC {base}", f"{base_url}hc", f"hc-{base_snap}"),
        "ssf": (f"SSF {base}", f"{base_url}ssf", f"ssf-{base_snap}"),
        "hc_ssf": (f"HC SSF {base}", f"{base_url}hcssf", f"hc-ssf-{base_snap}"),
    }
    if is_hc and is_ssf:
        req_mode: Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"] = "hc_ssf"
    elif is_hc:
        req_mode = "hc_trade"
    elif is_ssf:
        req_mode = "ssf"
    else:
        req_mode = "sc_trade"
    return req_mode, family


def _normalize_account_tag(account: str) -> str:
    """poe.ninja builds/pob endpoints require `Account-1234` hyphen format, never `#1234`."""
    cleaned = unquote(account.strip())
    if "#" in cleaned:
        cleaned = cleaned.replace("#", "-")
    return cleaned


def _time_machine_age_hours(label: str) -> float:
    cleaned = label.strip().lower()
    if cleaned == "current":
        return float("inf")
    m = _TM_LABEL_RE.match(cleaned)
    if not m:
        return 1e9
    unit = m.group(1).lower()
    val = float(m.group(2))
    if unit == "hour":
        return val
    if unit == "day":
        return val * 24.0
    if unit == "week":
        return val * 24.0 * 7.0
    if unit == "month":
        return val * 24.0 * 30.0
    return 1e9


def sort_time_machine_labels(labels: Iterable[str]) -> list[str]:
    """Return deduplicated `poe.ninja` time-machine labels sorted chronologically."""
    unique: dict[str, str] = {}
    for raw in labels:
        s = str(raw).strip()
        if s and s.lower() not in unique:
            unique[s.lower()] = s
    return sorted(unique.values(), key=lambda lbl: (_time_machine_age_hours(lbl), lbl.lower()))


def parse_character_target(
    account_or_url: str,
    character: str | None = None,
    *,
    default_league: str = DEFAULT_LEAGUE,
) -> tuple[str, str, str, str | None]:
    """Parse `(account, character, league_hint, url_timemachine)` from URL or pair."""
    raw_input = account_or_url.strip()
    if not raw_input:
        raise ValueError("account_or_url cannot be empty")
    assert_not_protected_url(raw_input)

    parsed_url = urlparse(raw_input) if "://" in raw_input else None
    clean_url_no_qs = (
        f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}"
        if parsed_url is not None
        else raw_input
    )
    url_tm: str | None = None
    if parsed_url is not None and parsed_url.query:
        qs = parse_qs(parsed_url.query)
        tm_vals = qs.get("timemachine") or qs.get("timeMachine")
        if tm_vals and tm_vals[0].strip():
            url_tm = tm_vals[0].strip()

    m_char = _NINJA_CHAR_URL_RE.match(clean_url_no_qs)
    m_prof = _NINJA_PROFILE_URL_RE.match(clean_url_no_qs) if not m_char else None
    if m_char:
        return (
            _normalize_account_tag(m_char.group(2)),
            unquote(m_char.group(3)).strip(),
            unquote(m_char.group(1)),
            url_tm,
        )
    if m_prof:
        prof_league = unquote(m_prof.group(2)).strip() if m_prof.group(2) else default_league
        return (
            _normalize_account_tag(m_prof.group(1)),
            unquote(m_prof.group(3)).strip(),
            prof_league,
            url_tm,
        )
    if "://" not in raw_input:
        if character is None and "/" in raw_input:
            acct_part, char_part = raw_input.split("/", 1)
            return (
                _normalize_account_tag(acct_part),
                unquote(char_part).strip(),
                default_league,
                None,
            )
        if not character or not character.strip():
            raise ValueError(
                "character name is required when passing an account name instead of a URL."
            )
        return (
            _normalize_account_tag(raw_input),
            unquote(character).strip(),
            default_league,
            None,
        )
    raise ValueError(
        f"Expected a poe.ninja character URL or (account, character) pair, got {raw_input!r}."
    )


def fetch_dictionary(
    svc: Any,
    dict_hash: str,
    *,
    force_refresh: bool = False,
) -> list[str]:
    """Fetch and decode a live `NDIC` v2 dictionary from `poe.ninja/api/lookup/poe2/...`."""
    clean_hash = dict_hash.strip()
    if not re.fullmatch(r"[a-fA-F0-9]{16,128}", clean_hash):
        raise ValueError(f"Invalid poe.ninja dictionary hash {dict_hash!r}")
    url = f"{svc.dictionary_base_url}/{clean_hash}"

    def _fetch_b64() -> dict[str, str]:
        resp = svc.http_client.get_response(url)
        resp.raise_for_status()
        return {"b64": base64.b64encode(resp.content).decode("ascii")}

    cached = get_cached_json(
        url,
        ttl_seconds=DEFAULT_DICTIONARY_TTL_SECONDS,
        fetcher=_fetch_b64,
        cache_dir=svc.cache_dir,
        client=svc.http_client,
        force_refresh=force_refresh,
        allow_stale_on_error=True,
        now_fn=svc._now_fn,
    )
    blob = base64.b64decode(cached["b64"])
    return decode_ndic_dictionary(blob)


def get_snapshot_state(
    svc: Any,
    league: str = DEFAULT_LEAGUE,
    *,
    force_refresh: bool = False,
) -> NinjaSnapshotStateReport:
    """Query live `build-index-state` (`30m` TTL) + `snapshot-versions` (`15m` TTL)
    across `Forbidden Rites`, `HC Forbidden Rites`, `SSF Forbidden Rites`, and
    `HC SSF Forbidden Rites`.
    """
    req_mode, family = _league_family_specs(league)
    notes: list[str] = []

    index_by_name: dict[str, Mapping[str, Any]] = {}
    index_by_url: dict[str, Mapping[str, Any]] = {}
    try:
        raw_idx = svc._cached_get_json(
            svc.build_index_url,
            ttl_seconds=DEFAULT_BUILD_INDEX_TTL_SECONDS,
            force_refresh=force_refresh,
        )
        if isinstance(raw_idx, Mapping) and isinstance(raw_idx.get("leagueBuilds"), list):
            for row in raw_idx["leagueBuilds"]:
                if isinstance(row, Mapping):
                    lname = str(row.get("leagueName") or "").strip()
                    lurl = str(row.get("leagueUrl") or "").strip()
                    if lname:
                        index_by_name[lname.lower()] = row
                    if lurl:
                        index_by_url[lurl.lower()] = row
    except httpx.HTTPError as exc:
        notes.append(f"poe.ninja build-index-state unreachable ({type(exc).__name__}).")

    modes_out: dict[str, NinjaSnapshotInfo] = {}
    for mode_key, (disp_name, default_url, default_snap) in family.items():
        row = index_by_name.get(disp_name.lower()) or index_by_url.get(default_url.lower())
        league_name = str(row.get("leagueName") or disp_name) if row else disp_name
        league_url = str(row.get("leagueUrl") or default_url) if row else default_url
        total_chars = int(row.get("total") or 0) if row else 0
        hardcore = (
            bool(row.get("hardcore"))
            if (row and row.get("hardcore") is not None)
            else mode_key in ("hc_trade", "hc_ssf")
        )
        ssf = mode_key in ("ssf", "hc_ssf")

        class_stats: list[NinjaClassStatistic] = []
        if row and isinstance(row.get("statistics"), list):
            for st in row["statistics"]:
                if not isinstance(st, Mapping):
                    continue
                raw_c = str(st.get("class") or "").strip()
                if not raw_c:
                    continue
                pct = float(st.get("percentage") or 0.0)
                trend = int(st.get("trend") or 0)
                base_c, asc_c = svc._resolve_class_and_asc(raw_c)
                class_stats.append(
                    NinjaClassStatistic(
                        class_name=base_c,
                        ascendancy_name=asc_c,
                        share_pct=round(pct, 2),
                        character_count=int(round(total_chars * (pct / 100.0))),
                        trend=trend,
                    )
                )

        version: str | None = None
        snap_name: str | None = default_snap
        ov_type = 0
        passive_tree: str | None = None
        tm_labels: list[str] = []

        try:
            sv_raw = svc._cached_get_json(
                svc.snapshot_versions_url,
                params={"league": league_url},
                ttl_seconds=DEFAULT_SNAPSHOT_TTL_SECONDS,
                force_refresh=force_refresh,
            )
            if isinstance(sv_raw, list) and sv_raw:
                sv0 = sv_raw[0]
                if isinstance(sv0, Mapping):
                    version = str(sv0["version"]) if sv0.get("version") else None
                    snap_name = (
                        str(sv0["snapshotName"]) if sv0.get("snapshotName") else default_snap
                    )
                    ov_type = int(sv0.get("overviewType") or 0)
                    passive_tree = str(sv0["passiveTree"]) if sv0.get("passiveTree") else None
                    if isinstance(sv0.get("timeMachineLabels"), list):
                        tm_labels = sort_time_machine_labels(
                            str(lbl) for lbl in sv0["timeMachineLabels"] if lbl
                        )
        except httpx.HTTPError as exc:
            notes.append(
                f"snapshot-versions ({league_url}) unreachable ({type(exc).__name__}); "
                f"using default overview slug {default_snap!r}."
            )

        modes_out[mode_key] = NinjaSnapshotInfo(
            league_name=league_name,
            league_url=league_url,
            mode=mode_key,
            hardcore=hardcore,
            ssf=ssf,
            total_characters=total_chars,
            version=version,
            snapshot_name=snap_name,
            overview_type=ov_type,
            passive_tree=passive_tree,
            time_machine_labels=tm_labels,
            class_statistics=class_stats,
        )

    primary = modes_out[req_mode]
    return NinjaSnapshotStateReport(
        patch=POE2_PATCH,
        requested_league=league,
        primary=primary,
        modes=modes_out,
        notes=notes,
    )


def refresh_live_top_records(
    svc: Any,
    top_records: list[dict[str, Any]],
    *,
    snap_report: NinjaSnapshotStateReport,
    refresh_live_top: int,
    force_refresh: bool = False,
) -> list[str]:
    """Optionally refresh top N search rows via live `/poe2/pob/raw/overview/code`."""
    if refresh_live_top <= 0 or not top_records:
        return []
    notes: list[str] = []
    primary_snap = snap_report.primary
    ov_slug = (
        primary_snap.snapshot_name
        or snap_report.modes["sc_trade"].snapshot_name
        or "forbidden-rites"
    )
    n_refresh = min(refresh_live_top, len(top_records))
    for i in range(n_refresh):
        cand = top_records[i]
        try:
            live_code = svc._cached_get_text(
                svc.char_pob_raw_url,
                params={
                    "overview": ov_slug,
                    "type": "exp",
                    "account": cand["account"],
                    "name": cand["character"],
                },
                force_refresh=force_refresh,
            )
            insp = inspect_pob2_xml_or_code(live_code)
            cand.update(
                {
                    "class_name": insp.class_name,
                    "ascendancy_name": insp.ascendancy_name,
                    "level": insp.level,
                    "main_skill": insp.main_skill or cand.get("main_skill"),
                    "active_skills": insp.active_skills,
                    "support_gems": insp.support_gems,
                    "unique_items": insp.unique_items,
                    "weapon_types": insp.weapon_types,
                    "keystones": insp.keystones,
                    "ascendancy_notables": insp.ascendancy_notables,
                    "anoints": insp.anoints,
                    "total_dps": insp.total_dps,
                    "combined_dps": insp.combined_dps,
                    "full_dps": insp.full_dps,
                    "effective_dps": insp.effective_dps,
                    "total_ehp": insp.total_ehp,
                    "life": insp.life,
                    "energy_shield": insp.energy_shield,
                    "mana": insp.mana,
                    "spirit": insp.spirit,
                    "fetched_at": utc_now_iso(),
                    "pob_hash": compute_pob_hash(live_code),
                    "pob_code": live_code,
                    "source": "poeninja_live_pob",
                    "live_refreshed": True,
                }
            )
            if svc.corpus_path is None:
                svc.build_store.upsert_build(
                    cand,
                    league_slug=normalize_league_slug(primary_snap.league_name),
                    mode=str(cand.get("mode") or primary_snap.mode),
                )
        except httpx.HTTPStatusError as exc:
            notes.append(
                f"Live refresh skipped for {cand['account']}/{cand['character']} "
                f"(HTTP {exc.response.status_code}); retained cached snapshot."
            )
        except (httpx.HTTPError, ValueError) as exc:
            notes.append(
                f"Live refresh skipped for {cand['account']}/{cand['character']} "
                f"({type(exc).__name__}); retained cached snapshot."
            )
    return notes


def try_fetch_char_pob(
    svc: Any,
    *,
    ov_slug: str,
    account: str,
    character: str,
    timemachine: str | None,
    force_refresh: bool = False,
    browser_url: str | None = None,
) -> tuple[str | None, int]:
    """Return `(pob_code_or_none, http_status_code)` with negative 404 memoization."""
    tm_key = (timemachine or "current").lower()
    neg_key = (ov_slug.lower(), account.lower(), character.lower(), tm_key)
    if not force_refresh and neg_key in svc._missing_tm_cache:
        return None, svc._missing_tm_cache[neg_key]

    params: dict[str, str] = {
        "overview": ov_slug,
        "type": "exp",
        "account": account,
        "name": character,
    }
    if timemachine:
        params["timemachine"] = timemachine

    try:
        code = svc._cached_get_text(
            svc.char_pob_raw_url,
            params=params,
            browser_url=browser_url,
            pace_on_miss=True,
            force_refresh=force_refresh,
        )
        svc._missing_tm_cache.pop(neg_key, None)
        return code, 200
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 404:
            svc._missing_tm_cache[neg_key] = 404
            return None, 404
        raise


def discover_nearest_timemachine(
    svc: Any,
    *,
    ov_slug: str,
    account: str,
    character: str,
    requested_tm: str,
    sorted_labels: Sequence[str],
    max_probes: int = 5,
    force_refresh: bool = False,
) -> tuple[str | None, str | None]:
    """Binary-search chronological snapshots after `requested_tm` to find the earliest
    available historical snapshot without hammering poe.ninja.
    """
    req_age = _time_machine_age_hours(requested_tm)
    forward_all = [
        lbl
        for lbl in sorted_labels
        if lbl.lower() != requested_tm.lower() and _time_machine_age_hours(lbl) > req_age
    ]
    if requested_tm.lower().startswith("week-"):
        week_forward = [lbl for lbl in forward_all if lbl.lower().startswith("week-")]
        candidates = week_forward if week_forward else forward_all
    else:
        candidates = forward_all

    remaining = max(1, max_probes)
    if candidates:
        last_lbl = candidates[-1]
        last_code, _ = svc._try_fetch_char_pob(
            ov_slug=ov_slug,
            account=account,
            character=character,
            timemachine=last_lbl,
            force_refresh=force_refresh,
        )
        remaining -= 1
        if last_code is not None:
            best_lbl = last_lbl
            best_code = last_code
            lo, hi = 0, len(candidates) - 2
            while lo <= hi and remaining > 0:
                mid = (lo + hi) // 2
                cand_lbl = candidates[mid]
                code, _ = svc._try_fetch_char_pob(
                    ov_slug=ov_slug,
                    account=account,
                    character=character,
                    timemachine=cand_lbl,
                    force_refresh=force_refresh,
                )
                remaining -= 1
                if code is not None:
                    best_lbl = cand_lbl
                    best_code = code
                    hi = mid - 1
                else:
                    lo = mid + 1
            return best_lbl, best_code

    earlier = [
        lbl
        for lbl in sorted_labels
        if lbl.lower() != requested_tm.lower() and _time_machine_age_hours(lbl) < req_age
    ]
    if earlier and remaining > 0:
        prev_lbl = earlier[-1]
        prev_code, _ = svc._try_fetch_char_pob(
            ov_slug=ov_slug,
            account=account,
            character=character,
            timemachine=prev_lbl,
            force_refresh=force_refresh,
        )
        if prev_code is not None:
            return prev_lbl, prev_code

    return None, None


def probe_character_timeline(
    svc: Any,
    account_or_url: str,
    character: str | None = None,
    *,
    league: str = DEFAULT_LEAGUE,
    candidate_labels: Sequence[str] | None = None,
    include_current: bool = True,
    include_pob_code: bool = False,
    max_probes: int = 7,
    force_refresh: bool = False,
) -> CharacterTimelineReport:
    """Probe a character's historical `poe.ninja` time-machine snapshots (`week-1` .. `current`)
    using polite binary-search milestone discovery (`<= max_probes` HTTP calls) so callers can
    find the exact earliest & latest snapshots without crashing on HTTP 404.
    """
    acct, char_name, league_hint, _ = svc._parse_character_target(
        account_or_url, character, default_league=league
    )
    snap_rep = svc.get_snapshot_state(league_hint, force_refresh=force_refresh)
    primary = snap_rep.primary
    ov_slug = primary.snapshot_name or re.sub(
        r"[^a-z0-9]+", "-", primary.league_name.lower()
    ).strip("-")
    all_labels = sort_time_machine_labels(primary.time_machine_labels)
    notes = list(snap_rep.notes)

    points_by_label: dict[str, CharacterTimelinePoint] = {}
    remaining = max(1, max_probes)

    def _probe(lbl: str | None) -> CharacterTimelinePoint:
        nonlocal remaining
        key = lbl or "current"
        if key in points_by_label:
            return points_by_label[key]
        remaining -= 1
        code, status = svc._try_fetch_char_pob(
            ov_slug=ov_slug,
            account=acct,
            character=char_name,
            timemachine=lbl,
            force_refresh=force_refresh,
        )
        if code is None:
            pt = CharacterTimelinePoint(label=key, available=False, http_status=status)
        else:
            insp = inspect_pob2_xml_or_code(code)
            pt = CharacterTimelinePoint(
                label=key,
                available=True,
                http_status=200,
                level=insp.level,
                class_name=insp.class_name,
                ascendancy_name=insp.ascendancy_name,
                main_skill=insp.main_skill,
                effective_dps=insp.effective_dps,
                total_ehp=insp.total_ehp,
                unique_items=insp.unique_items,
                keystones=insp.keystones,
                pob_code=code if include_pob_code else None,
            )
        points_by_label[key] = pt
        return pt

    if candidate_labels is not None:
        ordered_cands = sort_time_machine_labels(
            [lbl for lbl in candidate_labels if lbl.strip().lower() != "current"]
        )
        for lbl in ordered_cands:
            if remaining <= 0:
                break
            _probe(lbl)
        if (
            include_current or any(c.strip().lower() == "current" for c in candidate_labels)
        ) and remaining > 0:
            _probe(None)
    else:
        cur_pt = _probe(None) if (include_current and remaining > 0) else None
        milestones = [lbl for lbl in all_labels if lbl.lower().startswith("week-")] or list(
            all_labels
        )
        if milestones and remaining > 0:
            first_pt = _probe(milestones[0])
            if first_pt.available:
                if len(milestones) >= 3 and remaining > 0:
                    _probe(milestones[len(milestones) // 2])
            elif len(milestones) >= 2 and remaining > 0:
                last_pt = _probe(milestones[-1])
                if last_pt.available:
                    lo, hi = 1, len(milestones) - 2
                    while lo <= hi and remaining > 0:
                        mid = (lo + hi) // 2
                        m_pt = _probe(milestones[mid])
                        if m_pt.available:
                            hi = mid - 1
                        else:
                            lo = mid + 1
        if cur_pt is not None and not cur_pt.available:
            notes.append(
                f"Live 'current' snapshot returned HTTP 404 for {acct}/{char_name} "
                "(character may have left ladder, renamed, or gone private)."
            )

    ordered_points = sorted(
        points_by_label.values(),
        key=lambda p: (_time_machine_age_hours(p.label), p.label.lower()),
    )
    avail_points = [p for p in ordered_points if p.available]
    avail_labels = [p.label for p in avail_points]
    earliest_lbl = avail_labels[0] if avail_labels else None
    latest_lbl = avail_labels[-1] if avail_labels else None

    stepping_stone_label: str | None = None
    stepping_stone_note: str | None = None
    if len(avail_points) >= 2:
        t0_norms = {_norm_token(u) for u in _T0_TRADE_CHASE_UNIQUES}
        cur_pt = next(
            (p for p in avail_points if p.label.lower() == "current"),
            avail_points[-1],
        )
        earlier_pts = [p for p in avail_points if p is not cur_pt]
        if earlier_pts:

            def _t0_list(pt: CharacterTimelinePoint) -> list[str]:
                return [u for u in pt.unique_items if _norm_token(u) in t0_norms]

            best_step = min(
                earlier_pts,
                key=lambda p: (
                    len(_t0_list(p)),
                    len(p.unique_items),
                    -int(p.level or 0),
                ),
            )
            stepping_stone_label = best_step.label
            t0_step = _t0_list(best_step)
            t0_cur = _t0_list(cur_pt)
            if len(t0_step) < len(t0_cur):
                stepping_stone_note = (
                    f"Use {best_step.label!r} (Lv{best_step.level or '?'}) as budget stepping "
                    f"stone: {len(t0_step)} T0 chase uniques vs {len(t0_cur)} in "
                    f"{cur_pt.label!r} ({', '.join(t0_cur)})."
                )
            else:
                stepping_stone_note = (
                    f"Budget stepping stone {best_step.label!r} "
                    f"(Lv{best_step.level or '?'}, {len(best_step.unique_items)} uniques vs "
                    f"{len(cur_pt.unique_items)} in {cur_pt.label!r})."
                )

    if earliest_lbl and ordered_points and not ordered_points[0].available:
        notes.append(
            f"Character {acct}/{char_name} was not yet indexed at {ordered_points[0].label!r}; "
            f"earliest available snapshot is {earliest_lbl!r}."
        )

    return CharacterTimelineReport(
        account=acct,
        character=char_name,
        league=primary.league_name,
        overview_slug=ov_slug,
        available_time_machine_labels=all_labels,
        probed_points=ordered_points,
        earliest_available_label=earliest_lbl,
        latest_available_label=latest_lbl,
        stepping_stone_label=stepping_stone_label,
        stepping_stone_note=stepping_stone_note,
        notes=notes,
    )


def resolve_multi_site_pob_url(
    svc: Any,
    raw_input: str,
    clean_url_no_qs: str,
    *,
    parsed_url: ParseResult | None,
    force_refresh: bool = False,
    notes: list[str],
) -> tuple[ShareSourceKind, str, str, str | None, str | None] | None:
    """Resolve share URLs (`wegame`, `poe.ninja/pob`, CN export, `poe2db`, `maxroll`, `pobb.in`).

    Returns `(source_kind, resolved_url, pob_code, resolved_acct, resolved_char)` or `None`
    if `raw_input` is not a recognized share URL.
    """
    wg_code = wegame_share_code(raw_input)
    if wg_code:
        resolved_url = f"https://www.wegame.com.cn/helper/poe2/#/share/{wg_code}"
        bundle = fetch_wegame_bundle(
            wg_code,
            http_client=svc.http_client,
            force_refresh=force_refresh,
        )
        role_obj = (
            ((bundle.get("roleInfo") or {}).get("role") or {})
            if isinstance(bundle.get("roleInfo"), Mapping)
            else {}
        )
        resolved_acct = str(role_obj.get("account_name") or "") or None
        pob_code, resolved_char = wegame_bundle_to_pob2_code(bundle, notes=notes)
        return ("wegame_share", resolved_url, pob_code, resolved_acct, resolved_char)

    m_ninja_share = _NINJA_POB_SHARE_RE.match(clean_url_no_qs)
    if m_ninja_share:
        paste_id = m_ninja_share.group(1)
        resolved_url = f"{POENINJA_SHARE_POB_RAW_BASE_URL}/{paste_id}"
        pob_code = svc._cached_get_text(
            resolved_url,
            browser_url=f"{POENINJA_ORIGIN}/poe2/pob/{paste_id}",
            force_refresh=force_refresh,
        )
        return ("poeninja_share_pob", resolved_url, pob_code, None, None)

    cn_name = cn_export_name(raw_input) if parsed_url else None
    if cn_name:
        resolved_url = cn_export_url(cn_name)
        page = svc._cached_get_text(
            resolved_url,
            pace_on_miss=False,
            browser_url=resolved_url,
            force_refresh=force_refresh,
        )
        pob_code = read_cn_export_code(page, notes=notes)
        return ("poe2db_pob", resolved_url, pob_code, None, cn_name)

    m_poe2db = _POE2DB_POB_RE.match(clean_url_no_qs)
    if m_poe2db:
        paste_id = m_poe2db.group(1)
        resolved_url = f"https://poe2db.tw/pob/{paste_id}/raw"
        pob_code = svc._cached_get_text(
            resolved_url,
            pace_on_miss=False,
            browser_url=f"https://poe2db.tw/pob/{paste_id}",
            force_refresh=force_refresh,
        )
        return ("poe2db_pob", resolved_url, pob_code, None, None)

    m_maxroll = _MAXROLL_POB_RE.match(clean_url_no_qs)
    if m_maxroll:
        paste_id = m_maxroll.group(1)
        resolved_url = f"https://maxroll.gg/poe2/api/pob/{paste_id}"
        pob_code = svc._cached_get_text(
            resolved_url,
            pace_on_miss=False,
            browser_url=f"https://maxroll.gg/poe2/pob/{paste_id}",
            force_refresh=force_refresh,
        )
        return ("maxroll_pob", resolved_url, pob_code, None, None)

    m_pobbin = _POBBIN_POB_RE.match(clean_url_no_qs)
    if m_pobbin:
        paste_id = m_pobbin.group(1)
        resolved_url = f"https://pobb.in/{paste_id}/raw"
        pob_code = svc._cached_get_text(
            resolved_url,
            pace_on_miss=False,
            browser_url=f"https://pobb.in/{paste_id}",
            force_refresh=force_refresh,
        )
        return ("pobbin_pob", resolved_url, pob_code, None, None)

    return None


def fetch_character(
    svc: Any,
    account_or_url: str,
    character: str | None = None,
    *,
    league: str = DEFAULT_LEAGUE,
    timemachine: str | None = None,
    fallback_nearest_timemachine: bool = True,
    load_into_pob: bool = False,
    slot: str = "main",
    audit: bool = False,
    force_refresh: bool = False,
) -> NinjaCharacterImport:
    """Fetch a PoE2 character or shared build (`poe.ninja`, `poe2db`, `maxroll`, `pobb.in`),
    inspect its `<PathOfBuilding2>` XML, and optionally load + audit it inside `Pob2Bridge`.
    """
    raw_input = account_or_url.strip()
    if not raw_input:
        raise ValueError("account_or_url cannot be empty")
    svc._assert_not_protected_url(raw_input)

    notes: list[str] = []
    source_kind: ShareSourceKind
    resolved_url: str
    resolved_acct: str | None = None
    resolved_char: str | None = None
    resolved_league: str | None = None
    resolved_tm: str | None = timemachine.strip() if timemachine else None
    ninja_url: str | None = None
    pob_code: str | None = None

    parsed_url = urlparse(raw_input) if "://" in raw_input else None
    clean_url_no_qs = (
        f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}"
        if parsed_url is not None
        else raw_input
    )
    if parsed_url is not None and parsed_url.query and not resolved_tm:
        qs = parse_qs(parsed_url.query)
        tm_vals = qs.get("timemachine") or qs.get("timeMachine")
        if tm_vals and tm_vals[0].strip():
            resolved_tm = tm_vals[0].strip()

    wg_code = wegame_share_code(raw_input)
    m_char = _NINJA_CHAR_URL_RE.match(clean_url_no_qs)
    m_prof = _NINJA_PROFILE_URL_RE.match(clean_url_no_qs) if not m_char else None

    if not wg_code and (m_char or m_prof or "://" not in raw_input):
        resolved_acct, resolved_char, league_hint, _ = svc._parse_character_target(
            raw_input, character, default_league=league
        )
        snapshot_query = "?timemachine=" + quote(resolved_tm, safe="") if resolved_tm else ""
        try:
            snap_rep = svc.get_snapshot_state(league_hint, force_refresh=force_refresh)
        except BrowserVerificationRequired as exc:
            mode, family = _league_family_specs(league_hint)
            exc.browser_url = (
                f"{POENINJA_ORIGIN}/poe2/builds/{family[mode][1]}/character/"
                f"{quote(resolved_acct, safe='')}/{quote(resolved_char, safe='')}"
                f"{snapshot_query}"
            )
            raise
        p_snap = snap_rep.primary
        disp_league = p_snap.league_name
        league_url_slug = p_snap.league_url
        ov_slug = p_snap.snapshot_name or re.sub(
            r"[^a-z0-9]+", "-", p_snap.league_name.lower()
        ).strip("-")
        resolved_league = disp_league
        ninja_url = (
            f"{POENINJA_ORIGIN}/poe2/builds/{league_url_slug}/character/"
            f"{quote(resolved_acct, safe='')}/{quote(resolved_char, safe='')}"
        )

        def _build_char_url(tm_val: str | None) -> str:
            p: dict[str, str] = {
                "overview": ov_slug,
                "type": "exp",
                "account": resolved_acct,
                "name": resolved_char,
            }
            if tm_val:
                p["timemachine"] = tm_val
            q_str = "&".join(f"{k}={quote(v, safe='')}" for k, v in p.items())
            return f"{svc.char_pob_raw_url}?{q_str}"

        resolved_url = _build_char_url(resolved_tm)
        source_kind = "poeninja_live_pob"

        code_try, status_try = svc._try_fetch_char_pob(
            browser_url=ninja_url + snapshot_query,
            ov_slug=ov_slug,
            account=resolved_acct,
            character=resolved_char,
            timemachine=resolved_tm,
            force_refresh=force_refresh,
        )
        if code_try is not None:
            pob_code = code_try
        elif status_try == 404 and resolved_tm:
            if not fallback_nearest_timemachine:
                raise LookupError(
                    f"Character {resolved_acct}/{resolved_char} has no snapshot at "
                    f"timemachine={resolved_tm!r} on overview {ov_slug!r} (HTTP 404). "
                    "Use probe_character_timeline() or pass fallback_nearest_timemachine=True."
                )
            orig_tm = resolved_tm
            nearest_lbl, nearest_code = svc._discover_nearest_timemachine(
                ov_slug=ov_slug,
                account=resolved_acct,
                character=resolved_char,
                requested_tm=orig_tm,
                sorted_labels=p_snap.time_machine_labels,
                force_refresh=force_refresh,
            )
            if nearest_code is not None and nearest_lbl is not None:
                pob_code = nearest_code
                resolved_tm = nearest_lbl
                resolved_url = _build_char_url(nearest_lbl)
                notes.append(
                    f"Requested timemachine={orig_tm!r} returned HTTP 404 (character not yet "
                    f"on ladder); automatically resolved nearest available snapshot "
                    f"timemachine={nearest_lbl!r}."
                )
            else:
                cur_code, _ = svc._try_fetch_char_pob(
                    ov_slug=ov_slug,
                    account=resolved_acct,
                    character=resolved_char,
                    timemachine=None,
                    force_refresh=force_refresh,
                )
                if cur_code is not None:
                    pob_code = cur_code
                    resolved_tm = None
                    resolved_url = _build_char_url(None)
                    notes.append(
                        f"Requested timemachine={orig_tm!r} returned HTTP 404 and no "
                        "historical snapshots matched; served current live snapshot instead."
                    )
                else:
                    raise LookupError(
                        f"Character {resolved_acct}/{resolved_char} not found at "
                        f"timemachine={orig_tm!r} or nearby snapshots on {ov_slug!r} "
                        "(HTTP 404)."
                    )
        else:
            fallback = svc._find_corpus_fallback(resolved_acct, resolved_char)
            if fallback is not None and fallback.get("pob_code"):
                pob_code = str(fallback["pob_code"])
                source_kind = "poeninja_archived_corpus"
                notes.append(
                    f"Live poe.ninja PoB endpoint returned HTTP 404 for "
                    f"{resolved_acct}/{resolved_char} (private, renamed, or off-ladder); "
                    f"served archived {DEFAULT_LEAGUE} {POE2_PATCH} corpus snapshot."
                )
            else:
                raise LookupError(
                    f"Character {resolved_acct}/{resolved_char} not found on poe.ninja "
                    f"overview {ov_slug!r} (HTTP 404 — poe.ninja only indexes high-level "
                    "ladder characters, or the profile is private). For campaign or "
                    "off-ladder characters, import via `poe2_pob_import_local`, "
                    "`poe2_pob_import_character`, or `poe2_pob_load`, then run "
                    "`poe2_plan_upgrades` / `poe2_pob_suggest_nodes`."
                )
    else:
        resolved_share = resolve_multi_site_pob_url(
            svc,
            raw_input,
            clean_url_no_qs,
            parsed_url=parsed_url,
            force_refresh=force_refresh,
            notes=notes,
        )
        if resolved_share is None:
            raise ValueError(
                f"Unsupported PoE2 character or PoB URL {raw_input!r}. Supported: "
                "poe.ninja character URLs, (account, character) pairs, poe.ninja/poe2/pob/<id>, "
                "poe2db.tw/pob/<id>, maxroll.gg/poe2/pob/<id>, and pobb.in/<id>."
            )
        source_kind, resolved_url, pob_code, resolved_acct, resolved_char = resolved_share

    assert pob_code is not None
    xml_text = decode_pob2_code_to_xml(pob_code)
    insp = inspect_pob2_xml_or_code(xml_text)

    pob_stats = None
    dewatered_audit = None
    loaded = False
    used_slot: str | None = None

    if load_into_pob or audit:
        b_svc = svc._ensure_build_service()
        build_label = resolved_char or insp.ascendancy_name or insp.class_name
        pob_stats = b_svc.load_build(xml_text, slot=slot, name=build_label)
        loaded = True
        used_slot = slot
        if audit:
            dewatered_audit = b_svc.audit_build(slot=slot)

    if (
        svc.corpus_path is None
        and resolved_acct
        and resolved_char
        and source_kind != "poeninja_archived_corpus"
        and resolved_tm is None
    ):
        rec_league = resolved_league or league
        rec_mode, _ = _league_family_specs(rec_league)
        wt_record: dict[str, Any] = {
            "account": resolved_acct,
            "character": resolved_char,
            "league": rec_league,
            "mode": rec_mode,
            "fetched_at": utc_now_iso(),
            "audit_patch": POE2_PATCH,
            "source": source_kind,
            "live_refreshed": True,
            "class_name": insp.class_name,
            "ascendancy_name": insp.ascendancy_name,
            "level": insp.level,
            "main_skill": insp.main_skill,
            "active_skills": insp.active_skills,
            "support_gems": insp.support_gems,
            "unique_items": insp.unique_items,
            "weapon_types": insp.weapon_types,
            "keystones": insp.keystones,
            "ascendancy_notables": insp.ascendancy_notables,
            "anoints": insp.anoints,
            "total_dps": insp.total_dps,
            "combined_dps": insp.combined_dps,
            "full_dps": insp.full_dps,
            "effective_dps": insp.effective_dps,
            "total_ehp": insp.total_ehp,
            "life": insp.life,
            "energy_shield": insp.energy_shield,
            "mana": insp.mana,
            "spirit": insp.spirit,
            "ninja_url": ninja_url or resolved_url,
            "pob_hash": compute_pob_hash(pob_code),
            "pob_code": pob_code,
        }
        mob_tags, chase_uniques = _derive_mobility_and_chase(wt_record)
        wt_record["mobility_tags"] = mob_tags
        wt_record["t0_chase_uniques"] = chase_uniques
        if dewatered_audit is not None:
            sus = dewatered_audit.sustainable_pinnacle_stats
            wt_record.update(
                {
                    "dewatered_dps": round(float(sus.effective_dps), 2),
                    "dps_inflation_pct": round(float(dewatered_audit.dps_inflation_pct), 2),
                    "dewatered_ehp": round(float(sus.total_ehp), 2),
                    "phys_max_hit": round(float(sus.phys_max_hit), 1),
                    "chaos_max_hit": round(float(sus.chaos_max_hit), 1),
                    "chaos_immune": bool(sus.chaos_immune),
                    "movement_speed_mod": round(float(sus.movement_speed_mod), 4),
                    "movement_speed_while_using_skill": round(
                        float(sus.movement_speed_while_using_skill), 4
                    ),
                }
            )
        svc.build_store.upsert_build(
            wt_record,
            league_slug=normalize_league_slug(rec_league),
            mode=rec_mode,
        )

    return NinjaCharacterImport(
        source_kind=source_kind,
        requested_source=raw_input,
        resolved_url=resolved_url,
        account=resolved_acct,
        character=resolved_char,
        league=resolved_league,
        timemachine=resolved_tm,
        ninja_url=ninja_url,
        tree_version=insp.tree_version,
        class_name=insp.class_name,
        ascendancy_name=insp.ascendancy_name,
        level=insp.level,
        main_skill=insp.main_skill,
        active_skills=insp.active_skills,
        support_gems=insp.support_gems,
        unique_items=insp.unique_items,
        weapon_types=insp.weapon_types,
        keystones=insp.keystones,
        ascendancy_notables=insp.ascendancy_notables,
        class_notables=insp.class_notables,
        anoints=insp.anoints,
        equipped_items=insp.equipped_items,
        skill_groups=insp.skill_groups,
        xml_stats=insp.xml_stats,
        pob_code=pob_code,
        loaded_into_pob=loaded,
        pob_slot=used_slot,
        pob_stats=pob_stats,
        dewatered_audit=dewatered_audit,
        notes=notes,
    )
