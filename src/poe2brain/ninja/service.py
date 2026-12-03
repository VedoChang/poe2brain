# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE Ninja PoE2 Builds discovery, multi-facet search, and live PoB2 character import."""

from __future__ import annotations

import gzip
import json
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.config import (
    DEFAULT_LEAGUE,
    get_build_index_manifest_url,
    get_build_store_path,
)
from poe2brain.http import Poe2HttpClient, get_cached_json
from poe2brain.knowledge.meta import MetaService
from poe2brain.models.builds import CharacterTimelineReport
from poe2brain.models.ninja import (
    BuildIndexSyncReport,
    NinjaBuildEntry,
    NinjaBuildSearchReport,
    NinjaCharacterImport,
    NinjaSnapshotStateReport,
)
from poe2brain.ninja.fetchers import (
    _MAXROLL_POB_RE as _MAXROLL_POB_RE,
)
from poe2brain.ninja.fetchers import (
    _NINJA_CHAR_URL_RE as _NINJA_CHAR_URL_RE,
)
from poe2brain.ninja.fetchers import (
    _NINJA_POB_SHARE_RE as _NINJA_POB_SHARE_RE,
)
from poe2brain.ninja.fetchers import (
    _NINJA_PROFILE_URL_RE as _NINJA_PROFILE_URL_RE,
)
from poe2brain.ninja.fetchers import (
    _POBBIN_POB_RE as _POBBIN_POB_RE,
)
from poe2brain.ninja.fetchers import (
    _POE2DB_POB_RE as _POE2DB_POB_RE,
)
from poe2brain.ninja.fetchers import (
    _TM_LABEL_RE as _TM_LABEL_RE,
)
from poe2brain.ninja.fetchers import (
    DEFAULT_BUILD_INDEX_TTL_SECONDS as DEFAULT_BUILD_INDEX_TTL_SECONDS,
)
from poe2brain.ninja.fetchers import (
    DEFAULT_CHAR_POB_TTL_SECONDS as DEFAULT_CHAR_POB_TTL_SECONDS,
)
from poe2brain.ninja.fetchers import (
    DEFAULT_DICTIONARY_TTL_SECONDS as DEFAULT_DICTIONARY_TTL_SECONDS,
)
from poe2brain.ninja.fetchers import (
    DEFAULT_MIN_UNCACHED_CHAR_INTERVAL_SECONDS as DEFAULT_MIN_UNCACHED_CHAR_INTERVAL_SECONDS,
)
from poe2brain.ninja.fetchers import (
    DEFAULT_SNAPSHOT_TTL_SECONDS as DEFAULT_SNAPSHOT_TTL_SECONDS,
)
from poe2brain.ninja.fetchers import (
    POENINJA_BUILD_INDEX_URL as POENINJA_BUILD_INDEX_URL,
)
from poe2brain.ninja.fetchers import (
    POENINJA_CHAR_POB_RAW_URL as POENINJA_CHAR_POB_RAW_URL,
)
from poe2brain.ninja.fetchers import (
    POENINJA_DICTIONARY_BASE_URL as POENINJA_DICTIONARY_BASE_URL,
)
from poe2brain.ninja.fetchers import (
    POENINJA_INDEX_STATE_URL as POENINJA_INDEX_STATE_URL,
)
from poe2brain.ninja.fetchers import (
    POENINJA_ORIGIN as POENINJA_ORIGIN,
)
from poe2brain.ninja.fetchers import (
    POENINJA_SHARE_POB_RAW_BASE_URL as POENINJA_SHARE_POB_RAW_BASE_URL,
)
from poe2brain.ninja.fetchers import (
    POENINJA_SNAPSHOT_VERSIONS_URL as POENINJA_SNAPSHOT_VERSIONS_URL,
)
from poe2brain.ninja.fetchers import (
    _league_family_specs as _league_family_specs,
)
from poe2brain.ninja.fetchers import (
    _normalize_account_tag as _normalize_account_tag,
)
from poe2brain.ninja.fetchers import (
    _time_machine_age_hours as _time_machine_age_hours,
)
from poe2brain.ninja.fetchers import (
    assert_not_protected_url as _assert_not_protected_url,
)
from poe2brain.ninja.fetchers import (
    discover_nearest_timemachine as _discover_nearest_timemachine,
)
from poe2brain.ninja.fetchers import (
    fetch_character as _fetch_character,
)
from poe2brain.ninja.fetchers import (
    fetch_dictionary as _fetch_dictionary,
)
from poe2brain.ninja.fetchers import (
    get_snapshot_state as _get_snapshot_state,
)
from poe2brain.ninja.fetchers import (
    parse_character_target as _parse_character_target,
)
from poe2brain.ninja.fetchers import (
    probe_character_timeline as _probe_character_timeline,
)
from poe2brain.ninja.fetchers import (
    refresh_live_top_records as _refresh_live_top_records,
)
from poe2brain.ninja.fetchers import (
    sort_time_machine_labels as sort_time_machine_labels,
)
from poe2brain.ninja.fetchers import (
    try_fetch_char_pob as _try_fetch_char_pob,
)
from poe2brain.ninja.scoring import (
    _MOBILITY_SKILL_TAGS as _MOBILITY_SKILL_TAGS,
)
from poe2brain.ninja.scoring import (
    _NON_ALNUM_RE as _NON_ALNUM_RE,
)
from poe2brain.ninja.scoring import (
    _T0_TRADE_CHASE_UNIQUES as _T0_TRADE_CHASE_UNIQUES,
)
from poe2brain.ninja.scoring import (
    _WEAPON_SHORTHAND_MAP as _WEAPON_SHORTHAND_MAP,
)
from poe2brain.ninja.scoring import (
    NINJA_SEARCH_PRESETS as NINJA_SEARCH_PRESETS,
)
from poe2brain.ninja.scoring import (
    _compute_sleeper_score as _compute_sleeper_score,
)
from poe2brain.ninja.scoring import (
    _derive_mobility_and_chase as _derive_mobility_and_chase,
)
from poe2brain.ninja.scoring import (
    _norm_token as _norm_token,
)
from poe2brain.ninja.scoring import (
    _percentile as _percentile,
)
from poe2brain.ninja.scoring import (
    _split_include_exclude as _split_include_exclude,
)
from poe2brain.ninja.scoring import (
    _stat_summary as _stat_summary,
)
from poe2brain.ninja.scoring import (
    _top_facets as _top_facets,
)
from poe2brain.ninja.scoring import (
    filter_and_rank_builds as _filter_and_rank_builds,
)
from poe2brain.ninja.scoring import (
    format_search_report as _format_search_report,
)
from poe2brain.ninja.scoring import (
    matches_term_in_list as _matches_term_in_list,
)
from poe2brain.ninja.scoring import (
    matches_weapon as _matches_weapon,
)
from poe2brain.ninja.scoring import (
    parse_search_query as _parse_search_query,
)
from poe2brain.ninja.scoring import (
    record_to_entry as _record_to_entry,
)
from poe2brain.ninja.scoring import (
    resolve_ascendancy_alias as _resolve_ascendancy_alias,
)
from poe2brain.ninja.scoring import (
    validate_not_poe1_trap as _validate_not_poe1_trap,
)
from poe2brain.ninja.store import (
    DEFAULT_BUILD_INDEX_SYNC_TTL_SECONDS,
    BuildStore,
    normalize_league_slug,
)

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


class NinjaBuildsService:
    """Clean-room Path of Exile 2 `poe.ninja` Builds & PoB2 Character Intelligence Service.

    Uses live `HTTP 200` `poe.ninja` JSON/raw endpoints (`build-index-state`,
    `snapshot-versions`, `pob/raw/overview/code`, `api/lookup/poe2/builds/dictionary`, and
    public PoB share raw links) plus a runtime SQLite `BuildStore` (`builds.sqlite`)
    synced via ETag from the rolling `build-index` GitHub Release (or an explicit `corpus_path`
    for offline bundles/tests). Never calls `/api/protected/...` or bypasses Cloudflare.
    """

    def __init__(
        self,
        *,
        http_client: Poe2HttpClient | None = None,
        build_service: BuildService | None = None,
        meta_service: MetaService | None = None,
        corpus_path: Path | None = None,
        build_store_path: Path | None = None,
        index_manifest_url: str | None = None,
        auto_sync_index: bool = True,
        index_sync_ttl_seconds: float = DEFAULT_BUILD_INDEX_SYNC_TTL_SECONDS,
        cache_dir: Path | None = None,
        build_index_url: str = POENINJA_BUILD_INDEX_URL,
        snapshot_versions_url: str = POENINJA_SNAPSHOT_VERSIONS_URL,
        char_pob_raw_url: str = POENINJA_CHAR_POB_RAW_URL,
        dictionary_base_url: str = POENINJA_DICTIONARY_BASE_URL,
        min_uncached_char_interval_seconds: float = DEFAULT_MIN_UNCACHED_CHAR_INTERVAL_SECONDS,
        now_fn: Callable[[], float] = time.time,
        monotonic_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._owns_http = http_client is None
        self.http_client = http_client or Poe2HttpClient()
        self._build_service = build_service
        self._owns_build_service = False
        self._owns_meta = meta_service is None
        self.meta_service = meta_service or MetaService(
            http_client=self.http_client, cache_dir=cache_dir
        )
        self.corpus_path = corpus_path
        self.cache_dir = cache_dir
        store_path = (
            build_store_path
            if build_store_path is not None
            else get_build_store_path(cache_dir=cache_dir)
        )
        self.build_store = BuildStore(store_path)
        self.index_manifest_url = (
            index_manifest_url if index_manifest_url is not None else get_build_index_manifest_url()
        )
        self.auto_sync_index = auto_sync_index
        self.index_sync_ttl_seconds = index_sync_ttl_seconds
        self.build_index_url = build_index_url
        self.snapshot_versions_url = snapshot_versions_url
        self.char_pob_raw_url = char_pob_raw_url
        self.dictionary_base_url = dictionary_base_url.rstrip("/")
        self.min_uncached_char_interval_seconds = min_uncached_char_interval_seconds
        self._now_fn = now_fn
        self._monotonic_fn = monotonic_fn
        self._sleep_fn = sleep_fn

        self._pace_lock = threading.Lock()
        self._last_uncached_char_ts: float = 0.0
        self._missing_tm_cache: dict[tuple[str, str, str, str], int] = {}
        self._corpus_records: list[dict[str, Any]] | None = None
        self._deduped_corpus: list[dict[str, Any]] | None = None
        self._corpus_updated_at: str | None = None

    def close(self) -> None:
        if self._owns_build_service and self._build_service is not None:
            self._build_service.close()
            self._build_service = None
        if self._owns_meta:
            self.meta_service.close()
        if self._owns_http:
            self.http_client.close()

    def __enter__(self) -> NinjaBuildsService:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _ensure_build_service(self) -> BuildService:
        if self._build_service is None:
            from poe2brain.pob.bridge import get_default_pob2_bridge
            from poe2brain.pob.service import BuildService

            self._build_service = BuildService(
                bridge=get_default_pob2_bridge(),
                owns_bridge=False,
                http_client=self.http_client,
            )
            self._owns_build_service = True
        return self._build_service

    # ------------------------------------------------------------------
    # 1. Corpus & HTTP Helpers
    # ------------------------------------------------------------------

    def _ensure_corpus_loaded(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Load builds from explicit `corpus_path` (if provided) or the local `BuildStore`."""
        if self.corpus_path is None:
            rows = self.build_store.load_builds()
            return rows, rows

        if self._corpus_records is not None and self._deduped_corpus is not None:
            return self._corpus_records, self._deduped_corpus

        if not self.corpus_path.is_file():
            self._corpus_records = []
            self._deduped_corpus = []
            return self._corpus_records, self._deduped_corpus

        with gzip.open(self.corpus_path, "rt", encoding="utf-8") as handle:
            payload = json.load(handle)
        raw_list = list(payload.get("builds") or [])
        self._corpus_updated_at = str(payload.get("updated_at") or "") or None

        by_ident: dict[tuple[str, str], dict[str, Any]] = {}
        for rec in raw_list:
            ident = (
                str(rec.get("account") or "").lower(),
                str(rec.get("character") or "").lower(),
            )
            if not ident[0] or not ident[1]:
                continue
            existing = by_ident.get(ident)
            if existing is None:
                by_ident[ident] = dict(rec)
            else:
                cur_ts = str(rec.get("fetched_at") or "")
                old_ts = str(existing.get("fetched_at") or "")
                rnk = existing.get("rank_within_ascendancy") or rec.get("rank_within_ascendancy")
                if cur_ts > old_ts:
                    merged = dict(rec)
                    merged["rank_within_ascendancy"] = rnk
                    by_ident[ident] = merged
                elif existing.get("rank_within_ascendancy") is None and rnk is not None:
                    existing["rank_within_ascendancy"] = rnk

        self._corpus_records = raw_list
        self._deduped_corpus = list(by_ident.values())
        return self._corpus_records, self._deduped_corpus

    def sync_build_index(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        force_refresh: bool = False,
    ) -> BuildIndexSyncReport:
        """Synchronize the runtime SQLite `BuildStore` from the remote build-index manifest."""
        req_mode, family = _league_family_specs(league)
        base_league_name = family["sc_trade"][0]
        league_slug = normalize_league_slug(base_league_name)
        if not self.auto_sync_index and not force_refresh:
            return BuildIndexSyncReport(
                status="disabled",
                manifest_url=self.index_manifest_url,
                store_path=str(self.build_store.db_path),
                league=league_slug,
                mode=req_mode,
                index_updated_at=self.build_store.get_meta("manifest_updated_at"),
                total_store_builds=self.build_store.count_builds(),
            )
        return self.build_store.sync_from_remote(
            self.http_client,
            self.index_manifest_url,
            league_slug=league_slug,
            mode=req_mode,
            ttl_seconds=self.index_sync_ttl_seconds,
            force_refresh=force_refresh,
            now_fn=self._now_fn,
        )

    def _load_builds_for_query(
        self,
        *,
        league_name: str,
        mode: str,
        force_refresh: bool = False,
    ) -> tuple[list[dict[str, Any]], str | None, list[str]]:
        """Return `(records, index_updated_at, notes)` for `(league_name, mode)`."""
        notes: list[str] = []
        league_slug = normalize_league_slug(league_name)

        if self.corpus_path is not None:
            _, all_rows = self._ensure_corpus_loaded()
            matching_league = [
                r
                for r in all_rows
                if normalize_league_slug(str(r.get("league") or league_name)) == league_slug
            ]
            exact_mode = [r for r in matching_league if str(r.get("mode") or "sc_trade") == mode]
            if exact_mode:
                return exact_mode, self._corpus_updated_at, notes
            if matching_league:
                if mode != "sc_trade":
                    notes.append(
                        f"Live snapshot & class playrates reflect {league_name!r}; "
                        f"roster rows fell back to SC Trade entries for this league "
                        f"because no dedicated {mode} slice is loaded."
                    )
                return matching_league, self._corpus_updated_at, notes
            return [], self._corpus_updated_at, notes

        if self.auto_sync_index:
            sync_rep = self.build_store.sync_from_remote(
                self.http_client,
                self.index_manifest_url,
                league_slug=league_slug,
                mode=mode,
                ttl_seconds=self.index_sync_ttl_seconds,
                force_refresh=force_refresh,
                now_fn=self._now_fn,
            )
            notes.extend(sync_rep.notes)

        rows = self.build_store.load_builds(league_slug=league_slug, mode=mode)
        updated_at = self.build_store.get_meta(
            f"slice:{league_slug}:{mode}:updated_at"
        ) or self.build_store.get_meta("manifest_updated_at")
        if rows:
            return rows, updated_at, notes

        if mode != "sc_trade":
            sc_rows = self.build_store.load_builds(league_slug=league_slug, mode="sc_trade")
            if sc_rows:
                notes.append(
                    f"Live snapshot & class playrates reflect {league_name!r}; "
                    f"dedicated {mode} ladder slice is not yet indexed (requires GGG OAuth "
                    f"service:leagues:ladder), showing SC Trade builds for {league_slug!r}."
                )
                updated_at = (
                    self.build_store.get_meta(f"slice:{league_slug}:sc_trade:updated_at")
                    or updated_at
                )
                return sc_rows, updated_at, notes

        notes.append(
            f"No audited builds indexed yet for {league_name!r} ({mode}). "
            "Live poe.ninja class playrates are still shown above; run `poe2 ninja sync` "
            "or import builds via `poe2 ninja character` to populate the local BuildStore."
        )
        return [], updated_at, notes

    @staticmethod
    def _assert_not_protected_url(url: str) -> None:
        _assert_not_protected_url(url)

    def _pace_uncached_char_request(self) -> None:
        if self.min_uncached_char_interval_seconds <= 0:
            return
        with self._pace_lock:
            now_m = self._monotonic_fn()
            elapsed = now_m - self._last_uncached_char_ts
            if (
                self._last_uncached_char_ts > 0
                and elapsed < self.min_uncached_char_interval_seconds
            ):
                self._sleep_fn(self.min_uncached_char_interval_seconds - elapsed)
            self._last_uncached_char_ts = self._monotonic_fn()

    def _cached_get_json(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        ttl_seconds: float,
        force_refresh: bool = False,
    ) -> Any:
        self._assert_not_protected_url(url)

        def _fetch() -> Any:
            return self.http_client.get_json(url, params=params)

        return get_cached_json(
            url,
            params=params,
            ttl_seconds=ttl_seconds,
            fetcher=_fetch,
            cache_dir=self.cache_dir,
            client=self.http_client,
            force_refresh=force_refresh,
            allow_stale_on_error=True,
            now_fn=self._now_fn,
        )

    def _cached_get_text(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        ttl_seconds: float = DEFAULT_CHAR_POB_TTL_SECONDS,
        pace_on_miss: bool = True,
        browser_url: str | None = None,
        force_refresh: bool = False,
    ) -> str:
        self._assert_not_protected_url(url)

        def _fetch() -> dict[str, str]:
            if pace_on_miss:
                self._pace_uncached_char_request()
            resp = self.http_client.get_response(
                url,
                params=params,
                headers={"Accept": "text/plain, */*"},
                browser_url=browser_url,
            )
            resp.raise_for_status()
            body = resp.text.strip()
            if not body:
                raise ValueError(f"Empty PoB2 code returned from {url}")
            return {"code": body}

        envelope = get_cached_json(
            url,
            params=params,
            ttl_seconds=ttl_seconds,
            fetcher=_fetch,
            cache_dir=self.cache_dir,
            client=self.http_client,
            force_refresh=force_refresh,
            allow_stale_on_error=True,
            now_fn=self._now_fn,
        )
        if isinstance(envelope, Mapping) and isinstance(envelope.get("code"), str):
            return envelope["code"]
        raise ValueError(f"Unexpected cached text envelope for {url}")

    def fetch_dictionary(
        self,
        dict_hash: str,
        *,
        force_refresh: bool = False,
    ) -> list[str]:
        """Fetch and decode a live `NDIC` v2 dictionary from `poe.ninja/api/lookup/poe2/...`."""
        return _fetch_dictionary(self, dict_hash, force_refresh=force_refresh)

    # ------------------------------------------------------------------
    # 2. Live Snapshot & Build Index State
    # ------------------------------------------------------------------

    def _resolve_class_and_asc(self, raw_cls: str) -> tuple[str, str | None]:
        resolved = self.meta_service._resolve_character_class_and_ascendancy(raw_cls)
        if resolved is not None:
            return resolved
        return (raw_cls, None)

    def get_snapshot_state(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        force_refresh: bool = False,
    ) -> NinjaSnapshotStateReport:
        """Query live `build-index-state` (`30m` TTL) + `snapshot-versions` (`15m` TTL)
        across `Forbidden Rites`, `HC Forbidden Rites`, `SSF Forbidden Rites`, and
        `HC SSF Forbidden Rites`.
        """
        return _get_snapshot_state(self, league, force_refresh=force_refresh)

    # ------------------------------------------------------------------
    # 3. Multi-Facet Build Search & Aggregations
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_not_poe1_trap(query: str | None) -> None:
        _validate_not_poe1_trap(query)

    @staticmethod
    def _resolve_ascendancy_alias(query: str) -> str:
        return _resolve_ascendancy_alias(query)

    @staticmethod
    def _matches_term_in_list(
        target_query: str,
        candidates: Iterable[str],
        vocab_norms: Mapping[str, str] | None = None,
    ) -> bool:
        return _matches_term_in_list(target_query, candidates, vocab_norms)

    @staticmethod
    def _matches_weapon(query: str, weapon_types: Iterable[str], keystones: Iterable[str]) -> bool:
        return _matches_weapon(query, weapon_types, keystones)

    @staticmethod
    def _record_to_entry(
        rec: Mapping[str, Any],
        *,
        include_pob_code: bool = False,
    ) -> NinjaBuildEntry:
        return _record_to_entry(rec, include_pob_code=include_pob_code)

    def search_builds(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        preset: Literal["sleeper", "zoom_mapper", "league_start", "boss_killer", "hc_tank"]
        | None = None,
        class_name: str | None = None,
        ascendancy: str | None = None,
        skill: str | None = None,
        support_gem: str | None = None,
        unique_item: str | None = None,
        exclude_uniques: Sequence[str] | None = None,
        max_uniques: int | None = None,
        keystone: str | None = None,
        weapon_type: str | None = None,
        min_dps: float | None = None,
        min_ehp: float | None = None,
        sort_by: Literal["dps", "ehp", "level", "es", "life", "sleeper", "mobility"] | None = None,
        ssf_viable_first: bool = False,
        limit: int = 15,
        refresh_live_top: int = 0,
        include_pob_code: bool = False,
        force_refresh: bool = False,
    ) -> NinjaBuildSearchReport:
        """Filter and aggregate PoE2 `Forbidden Rites` `poe.ninja` builds across presets,
        class, ascendancy, skill, support gem, unique item (`!Term` negation supported),
        keystone, weapon type, and DPS/EHP floors.
        """
        query = _parse_search_query(
            preset=preset,
            class_name=class_name,
            ascendancy=ascendancy,
            skill=skill,
            support_gem=support_gem,
            unique_item=unique_item,
            exclude_uniques=exclude_uniques,
            max_uniques=max_uniques,
            keystone=keystone,
            weapon_type=weapon_type,
            min_dps=min_dps,
            min_ehp=min_ehp,
            sort_by=sort_by,
            ssf_viable_first=ssf_viable_first,
        )

        snap_report = self.get_snapshot_state(league, force_refresh=force_refresh)
        primary_snap = snap_report.primary
        notes = list(snap_report.notes)
        corpus, index_updated_at, load_notes = self._load_builds_for_query(
            league_name=primary_snap.league_name,
            mode=primary_snap.mode,
            force_refresh=force_refresh,
        )
        notes.extend(load_notes)
        index_sources = sorted({str(r.get("source") or "build_index") for r in corpus})

        ranked = _filter_and_rank_builds(
            corpus,
            query,
            primary_snap=primary_snap,
            limit=limit,
        )
        notes.extend(ranked.ssf_notes)

        refresh_notes = _refresh_live_top_records(
            self,
            ranked.top_records,
            snap_report=snap_report,
            refresh_live_top=refresh_live_top,
            force_refresh=force_refresh,
        )
        notes.extend(refresh_notes)

        entries = [
            self._record_to_entry(r, include_pob_code=include_pob_code) for r in ranked.top_records
        ]

        return _format_search_report(
            primary_snap=primary_snap,
            corpus_total_builds=len(corpus),
            index_updated_at=index_updated_at,
            index_sources=index_sources,
            query=query,
            ranked=ranked,
            entries=entries,
            notes=notes,
        )

    # ------------------------------------------------------------------
    # 4. Live Character & Multi-Site PoB2 Share URL Import -> Pob2Bridge
    # ------------------------------------------------------------------

    def _find_corpus_fallback(
        self, account: str, character: str, *, league_slug: str | None = None
    ) -> dict[str, Any] | None:
        acct_low = _normalize_account_tag(account).lower()
        char_low = character.strip().lower()
        if self.corpus_path is None:
            return self.build_store.find_character(acct_low, char_low, league_slug=league_slug)
        _, corpus = self._ensure_corpus_loaded()
        for rec in corpus:
            if (
                str(rec.get("account") or "").lower() == acct_low
                and str(rec.get("character") or "").lower() == char_low
            ):
                return rec
        return None

    def _parse_character_target(
        self,
        account_or_url: str,
        character: str | None = None,
        *,
        default_league: str = DEFAULT_LEAGUE,
    ) -> tuple[str, str, str, str | None]:
        """Parse `(account, character, league_hint, url_timemachine)` from URL or pair."""
        return _parse_character_target(account_or_url, character, default_league=default_league)

    def _try_fetch_char_pob(
        self,
        *,
        ov_slug: str,
        account: str,
        character: str,
        timemachine: str | None,
        force_refresh: bool = False,
        browser_url: str | None = None,
    ) -> tuple[str | None, int]:
        """Return `(pob_code_or_none, http_status_code)` with negative 404 memoization."""
        return _try_fetch_char_pob(
            self,
            ov_slug=ov_slug,
            account=account,
            character=character,
            timemachine=timemachine,
            force_refresh=force_refresh,
            browser_url=browser_url,
        )

    def _discover_nearest_timemachine(
        self,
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
        return _discover_nearest_timemachine(
            self,
            ov_slug=ov_slug,
            account=account,
            character=character,
            requested_tm=requested_tm,
            sorted_labels=sorted_labels,
            max_probes=max_probes,
            force_refresh=force_refresh,
        )

    def probe_character_timeline(
        self,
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
        return _probe_character_timeline(
            self,
            account_or_url,
            character,
            league=league,
            candidate_labels=candidate_labels,
            include_current=include_current,
            include_pob_code=include_pob_code,
            max_probes=max_probes,
            force_refresh=force_refresh,
        )

    def fetch_character(
        self,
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
        return _fetch_character(
            self,
            account_or_url,
            character,
            league=league,
            timemachine=timemachine,
            fallback_nearest_timemachine=fallback_nearest_timemachine,
            load_into_pob=load_into_pob,
            slot=slot,
            audit=audit,
            force_refresh=force_refresh,
        )
