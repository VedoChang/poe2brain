# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build filtering, preset gating, SSF chase co-dependency scoring, and ranking."""

from __future__ import annotations

import difflib
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH
from poe2brain.knowledge.meta import (
    ASCENDANCY_SHORTHAND_ALIASES,
    POE1_OR_UNRELEASED_TRAP_CLASSES,
)
from poe2brain.models.ninja import (
    NinjaBuildEntry,
    NinjaBuildSearchReport,
    NinjaFacetCount,
    NinjaSnapshotInfo,
    NinjaStatSummary,
)
from poe2brain.ninja.xml_inspector import is_non_primary_skill

NinjaSearchPreset = Literal["sleeper", "zoom_mapper", "league_start", "boss_killer", "hc_tank"]
NinjaSortBy = Literal["dps", "ehp", "level", "es", "life", "sleeper", "mobility"]

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_WEAPON_SHORTHAND_MAP: dict[str, tuple[str, ...]] = {
    "quarterstaff": ("Quarterstaff", "Warstaff"),
    "warstaff": ("Quarterstaff", "Warstaff"),
    "qstaff": ("Quarterstaff", "Warstaff"),
    "mace": ("One Hand Mace", "Two Hand Mace"),
    "1hmace": ("One Hand Mace",),
    "2hmace": ("Two Hand Mace",),
    "sword": ("One Hand Sword", "Two Hand Sword"),
    "axe": ("One Hand Axe", "Two Hand Axe"),
    "hollowpalm": ("Unarmed",),
    "unarmed": ("Unarmed",),
}

_T0_TRADE_CHASE_UNIQUES: tuple[str, ...] = (
    "Temporalis",
    "Mageblood",
    "Headhunter",
    "Kalandra's Touch",
    "Astramentis",
    "The Adorned",
    "Voices",
    "Ingenuity",
)

_LEAGUE_START_EXCLUDED_UNIQUES: tuple[str, ...] = (
    "Temporalis",
    "Mageblood",
    "Headhunter",
    "Kalandra's Touch",
    "Astramentis",
)

_MOBILITY_SKILL_TAGS: dict[str, str] = {
    "Blink": "blink_teleport",
    "Lightning Warp": "blink_teleport",
    "Shattering Palm": "dash_melee",
    "Flicker Strike": "dash_melee",
    "Whirling Slash": "dash_melee",
    "Leap Slam": "dash_melee",
    "Shield Charge": "dash_melee",
    "Thunderous Leap": "dash_melee",
    "Pounce": "dash_melee",
    "Stampede": "dash_melee",
    "Herald of Ice": "herald_chain",
    "Herald of Thunder": "herald_chain",
    "Herald of Ash": "herald_chain",
    "Herald of Plague": "herald_chain",
    "Herald of Blood": "herald_chain",
    "Cast on Critical": "trigger_clear",
    "Cast on Elemental Ailment": "trigger_clear",
    "Cast on Freeze": "trigger_clear",
    "Cast on Dodge": "trigger_clear",
    "Mirage Archer": "auto_clear",
    "Mirage Deadeye": "auto_clear",
    "Wind Dancer": "evade_speed",
    "Ghost Dance": "evade_speed",
}

_FAST_MOVE_TAGS: frozenset[str] = frozenset(
    {
        "blink_teleport",
        "dash_melee",
        "qotf_speed",
        "onslaught_speed",
        "herald_chain",
        "auto_clear",
    }
)

NINJA_SEARCH_PRESETS: tuple[str, ...] = (
    "sleeper",
    "zoom_mapper",
    "league_start",
    "boss_killer",
    "hc_tank",
)


def _norm_token(value: str) -> str:
    return _NON_ALNUM_RE.sub("", value.strip().lower())


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return round(sorted_vals[lo], 2)
    frac = pos - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 2)


def _stat_summary(values: Iterable[float]) -> NinjaStatSummary:
    arr = sorted(float(v) for v in values)
    if not arr:
        return NinjaStatSummary()
    return NinjaStatSummary(
        min=round(arr[0], 2),
        median=_percentile(arr, 0.50),
        p90=_percentile(arr, 0.90),
        max=round(arr[-1], 2),
    )


def _top_facets(
    counts: Mapping[str, int],
    total_denom: int,
    *,
    limit: int = 12,
) -> list[NinjaFacetCount]:
    if not counts or total_denom <= 0:
        return []
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [
        NinjaFacetCount(
            name=name,
            count=cnt,
            share_pct=round((cnt / total_denom) * 100.0, 2),
        )
        for name, cnt in ordered
    ]


def _split_include_exclude(raw_value: str | None) -> tuple[list[str], list[str]]:
    """Split a comma-separated filter value into `(includes, excludes)` supporting `!Term`."""
    if not raw_value:
        return [], []
    includes: list[str] = []
    excludes: list[str] = []
    for part in raw_value.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        if cleaned.startswith("!"):
            term = cleaned[1:].strip()
            if term:
                excludes.append(term)
        else:
            includes.append(cleaned)
    return includes, excludes


def _derive_mobility_and_chase(rec: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    existing_mob = rec.get("mobility_tags")
    existing_chase = rec.get("t0_chase_uniques")
    if isinstance(existing_mob, list) and isinstance(existing_chase, list):
        return [str(x) for x in existing_mob], [str(x) for x in existing_chase]
    tags: set[str] = set()
    for sk in rec.get("active_skills") or ():
        tag = _MOBILITY_SKILL_TAGS.get(str(sk))
        if tag:
            tags.add(tag)
    uniques = [str(u) for u in (rec.get("unique_items") or ())]
    if "Temporalis" in uniques:
        tags.add("temporalis_zero_cd")
    if "Queen of the Forest" in uniques:
        tags.add("qotf_speed")
    if "The Fall of the Axe" in uniques:
        tags.add("onslaught_speed")
    t0_set = set(_T0_TRADE_CHASE_UNIQUES)
    chase = sorted(u for u in uniques if u in t0_set)
    return sorted(tags), chase


def _compute_sleeper_score(
    rec: Mapping[str, Any],
    *,
    ascendancy_share_pct: float | None,
    corpus_skill_count: int,
    mobility_tags: Sequence[str],
    t0_chase_uniques: Sequence[str],
) -> float:
    dew_dps = rec.get("dewatered_dps")
    real_dps = (
        float(dew_dps)
        if (dew_dps is not None and float(dew_dps) > 0.0)
        else float(rec.get("effective_dps") or 0.0)
    )
    dps_term = math.log10(max(real_dps, 1.0))
    ms_raw = rec.get("movement_speed_mod")
    ms = float(ms_raw) if (ms_raw is not None and float(ms_raw) > 0.0) else 1.0
    skill_ms_raw = rec.get("movement_speed_while_using_skill")
    skill_ms = (
        float(skill_ms_raw) if (skill_ms_raw is not None and float(skill_ms_raw) > 0.0) else 0.0
    )
    mob_bonus = (ms - 1.0) * 1.8 + min(skill_ms, 1.5) * 0.5 + min(len(mobility_tags), 3) * 0.25
    asc_share = float(ascendancy_share_pct) if ascendancy_share_pct is not None else 1.2
    rarity_bonus = (
        max(0.0, (8.0 - asc_share) / 8.0) * 1.6
        + (1.0 / math.sqrt(max(1, corpus_skill_count))) * 1.2
    )
    dew_ehp = rec.get("dewatered_ehp")
    ehp_val = (
        float(dew_ehp)
        if (dew_ehp is not None and float(dew_ehp) > 0.0)
        else float(rec.get("total_ehp") or 0.0)
    )
    ehp_penalty = 0.0 if ehp_val >= 20000.0 else -1.5
    infl = rec.get("dps_inflation_pct")
    inflation_penalty = -0.8 if (infl is not None and float(infl) >= 50.0) else 0.0
    chase_penalty = -0.35 * len(t0_chase_uniques)
    raw_score = (
        (dps_term - 4.0) * 2.5
        + mob_bonus
        + rarity_bonus
        + ehp_penalty
        + inflation_penalty
        + chase_penalty
    )
    return round(max(0.0, raw_score), 2)


def validate_not_poe1_trap(query: str | None) -> None:
    if not query:
        return
    from poe2brain.knowledge.zh_aliases import translate_zh_query

    norm = _norm_token(translate_zh_query(query))
    if norm in POE1_OR_UNRELEASED_TRAP_CLASSES:
        raise LookupError(POE1_OR_UNRELEASED_TRAP_CLASSES[norm])


def resolve_ascendancy_alias(query: str) -> str:
    from poe2brain.knowledge.zh_aliases import translate_zh_query

    translated = translate_zh_query(query.strip())
    norm = _norm_token(translated)
    return ASCENDANCY_SHORTHAND_ALIASES.get(norm, translated)


def matches_term_in_list(
    target_query: str,
    candidates: Iterable[str],
    vocab_norms: Mapping[str, str] | None = None,
) -> bool:
    if not target_query.strip():
        return True
    q_norm = _norm_token(target_query)
    if not q_norm:
        return False
    cand_norms = [_norm_token(c) for c in candidates if c]
    for cn in cand_norms:
        if q_norm == cn or q_norm in cn:
            return True
    if vocab_norms:
        close = difflib.get_close_matches(q_norm, list(vocab_norms.keys()), n=1, cutoff=0.78)
        if close and close[0] in cand_norms:
            return True
    return False


def matches_weapon(query: str, weapon_types: Iterable[str], keystones: Iterable[str]) -> bool:
    if not query.strip():
        return True
    q_norm = _norm_token(query)
    if not q_norm:
        return False
    w_list = list(weapon_types)
    mapped = _WEAPON_SHORTHAND_MAP.get(q_norm)
    if mapped is not None:
        if any(w in mapped for w in w_list):
            return True
        if "Unarmed" in mapped and any("hollowpalm" in _norm_token(k) for k in keystones):
            return True
        return False
    return any(q_norm == _norm_token(w) or q_norm in _norm_token(w) for w in w_list)


def record_to_entry(
    rec: Mapping[str, Any],
    *,
    include_pob_code: bool = False,
) -> NinjaBuildEntry:
    mob_tags, chase_uniques = _derive_mobility_and_chase(rec)
    return NinjaBuildEntry(
        account=str(rec["account"]),
        character=str(rec["character"]),
        league=str(rec.get("league") or DEFAULT_LEAGUE),
        mode=str(rec.get("mode") or "sc_trade"),
        fetched_at=str(rec["fetched_at"]) if rec.get("fetched_at") else None,
        rank_within_ascendancy=rec.get("rank_within_ascendancy"),
        class_name=str(rec.get("class_name") or "Unknown"),
        ascendancy_name=rec.get("ascendancy_name"),
        level=int(rec.get("level") or 1),
        main_skill=rec.get("main_skill"),
        active_skills=list(rec.get("active_skills") or []),
        support_gems=list(rec.get("support_gems") or []),
        unique_items=list(rec.get("unique_items") or []),
        weapon_types=list(rec.get("weapon_types") or []),
        keystones=list(rec.get("keystones") or []),
        ascendancy_notables=list(rec.get("ascendancy_notables") or []),
        anoints=list(rec.get("anoints") or []),
        total_dps=float(rec.get("total_dps") or 0.0),
        combined_dps=float(rec.get("combined_dps") or 0.0),
        full_dps=float(rec.get("full_dps") or 0.0),
        effective_dps=float(rec.get("effective_dps") or 0.0),
        total_ehp=float(rec.get("total_ehp") or 0.0),
        life=float(rec.get("life") or 0.0),
        energy_shield=float(rec.get("energy_shield") or 0.0),
        mana=float(rec.get("mana") or 0.0),
        spirit=int(rec.get("spirit") or 0),
        dewatered_dps=(
            float(rec["dewatered_dps"]) if rec.get("dewatered_dps") is not None else None
        ),
        dps_inflation_pct=(
            float(rec["dps_inflation_pct"]) if rec.get("dps_inflation_pct") is not None else None
        ),
        dewatered_ehp=(
            float(rec["dewatered_ehp"]) if rec.get("dewatered_ehp") is not None else None
        ),
        phys_max_hit=(float(rec["phys_max_hit"]) if rec.get("phys_max_hit") is not None else None),
        chaos_max_hit=(
            float(rec["chaos_max_hit"]) if rec.get("chaos_max_hit") is not None else None
        ),
        chaos_immune=bool(rec.get("chaos_immune", False)),
        movement_speed_mod=(
            float(rec["movement_speed_mod"]) if rec.get("movement_speed_mod") is not None else None
        ),
        movement_speed_while_using_skill=(
            float(rec["movement_speed_while_using_skill"])
            if rec.get("movement_speed_while_using_skill") is not None
            else None
        ),
        ascendancy_share_pct=(
            float(rec["ascendancy_share_pct"])
            if rec.get("ascendancy_share_pct") is not None
            else None
        ),
        corpus_skill_count=(
            int(rec["corpus_skill_count"]) if rec.get("corpus_skill_count") is not None else None
        ),
        mobility_tags=mob_tags,
        t0_chase_uniques=chase_uniques,
        sleeper_score=(
            float(rec["sleeper_score"]) if rec.get("sleeper_score") is not None else None
        ),
        ninja_url=str(rec.get("ninja_url") or ""),
        source=str(rec.get("source") or "build_index"),
        live_refreshed=bool(rec.get("live_refreshed", False)),
        pob_code=str(rec["pob_code"]) if (include_pob_code and rec.get("pob_code")) else None,
    )


def normalize_search_preset(preset: str | None) -> NinjaSearchPreset | None:
    if preset is None or not str(preset).strip():
        return None
    cand_p = str(preset).strip().lower().replace("-", "_")
    if cand_p not in NINJA_SEARCH_PRESETS:
        valid_p = ", ".join(NINJA_SEARCH_PRESETS)
        raise ValueError(f"Unsupported preset {preset!r} (expected one of: {valid_p}).")
    return cand_p  # type: ignore[return-value]


def resolve_preset_sort(
    preset: NinjaSearchPreset | None,
    sort_by: NinjaSortBy | None,
) -> NinjaSortBy:
    if sort_by is not None:
        return sort_by
    if preset == "sleeper":
        return "sleeper"
    if preset == "zoom_mapper":
        return "mobility"
    if preset == "hc_tank":
        return "ehp"
    return "dps"


def has_fast_mobility(movement_speed_mod: float, mobility_tags: Sequence[str]) -> bool:
    return movement_speed_mod >= 1.25 or (
        movement_speed_mod >= 1.15 and bool(set(mobility_tags) & _FAST_MOVE_TAGS)
    )


def passes_preset_gate(
    preset: NinjaSearchPreset | None,
    *,
    has_class_or_asc_filter: bool,
    asc_share: float | None,
    real_dps: float,
    real_ehp: float,
    eff_min_dps: float | None,
    eff_min_ehp: float | None,
    ms_f: float,
    mob_tags: Sequence[str],
    phys_mh: Any,
    chaos_mh: Any,
    chaos_imm: bool,
) -> bool:
    if preset is None:
        return True
    fast_move = has_fast_mobility(ms_f, mob_tags)
    if preset == "sleeper":
        if not has_class_or_asc_filter and asc_share is not None and asc_share >= 5.0:
            return False
        if eff_min_dps is None and real_dps < 400_000.0:
            return False
        if eff_min_ehp is None and real_ehp < 15_000.0:
            return False
        return fast_move
    if preset == "zoom_mapper":
        if not fast_move:
            return False
        return not (eff_min_dps is None and real_dps < 100_000.0)
    if preset == "league_start":
        return not (eff_min_dps is None and real_dps < 25_000.0)
    if preset == "boss_killer":
        if eff_min_ehp is None and real_ehp < 22_000.0:
            return False
        if phys_mh is not None and float(phys_mh) < 5_500.0:
            return False
        return not (eff_min_dps is None and real_dps < 500_000.0)
    if preset == "hc_tank":
        if eff_min_dps is None and real_dps < 100_000.0:
            return False
        if phys_mh is not None and float(phys_mh) < 6_500.0:
            return False
        return not (not chaos_imm and chaos_mh is not None and float(chaos_mh) < 6_000.0)
    return True


def detect_ssf_chase_codependencies(
    matched: Sequence[Mapping[str, Any]],
    *,
    t0_norms: Mapping[str, str],
    q_uniq_norm: str,
) -> list[str]:
    denom = len(matched)
    if denom <= 0:
        return []
    warnings: list[str] = []
    for t0_norm, t0_name in t0_norms.items():
        co_cnt = sum(
            1
            for r in matched
            if any(_norm_token(u) == t0_norm for u in (r.get("unique_items") or ()))
        )
        if co_cnt >= max(2, int(math.ceil(denom * 0.80))):
            extra_tip = ""
            if t0_name == "Temporalis" and q_uniq_norm == "choirofthestorm":
                extra_tip = (
                    " In SSF without 'Temporalis', trigger Choir of the Storm's "
                    "Lightning Bolt via high-crit fast-hitting spells (Spark / Eye of "
                    "Winter / Ball Lightning) instead of 0-cooldown Blink."
                )
            warnings.append(
                f"SSF Chase Co-Dependency Warning: {co_cnt}/{denom} "
                f"({(co_cnt / denom) * 100.0:.0f}%) matched corpus builds also equip "
                f"{t0_name!r}.{extra_tip}"
            )
    return warnings


def build_sort_key(
    rec: Mapping[str, Any],
    *,
    eff_sort: NinjaSortBy,
    norm_preset: NinjaSearchPreset | None,
    eff_ssf_first: bool,
    q_skill_norm: str,
    t0_norms: Mapping[str, str],
) -> tuple[float, ...]:
    # When filtering by skill, prefer builds whose primary main_skill matches.
    main_bonus = (
        1.0
        if (q_skill_norm and q_skill_norm in _norm_token(str(rec.get("main_skill") or "")))
        else 0.0
    )
    ssf_prefix: tuple[float, ...] = ()
    if eff_ssf_first:
        r_uniques = list(rec.get("unique_items") or ())
        t0_count = sum(1 for u in r_uniques if _norm_token(u) in t0_norms)
        ssf_prefix = (-float(t0_count), -float(len(r_uniques)))

    r_dew_dps = rec.get("dewatered_dps")
    r_real_dps = (
        float(r_dew_dps)
        if (r_dew_dps is not None and float(r_dew_dps) > 0.0)
        else float(rec.get("effective_dps") or 0.0)
    )
    r_dew_ehp = rec.get("dewatered_ehp")
    r_real_ehp = (
        float(r_dew_ehp)
        if (r_dew_ehp is not None and float(r_dew_ehp) > 0.0)
        else float(rec.get("total_ehp") or 0.0)
    )

    if eff_sort == "sleeper":
        base_k: tuple[float, ...] = (
            main_bonus,
            float(rec.get("sleeper_score") or 0.0),
            r_real_dps,
        )
    elif eff_sort == "mobility":
        ms_v = float(rec.get("movement_speed_mod") or 1.0)
        sk_ms = float(rec.get("movement_speed_while_using_skill") or 0.0)
        m_tags = rec.get("mobility_tags") or ()
        mob_rank = ms_v * (1.0 + 0.35 * min(sk_ms, 1.5)) + 0.12 * len(m_tags)
        base_k = (main_bonus, mob_rank, r_real_dps)
    elif eff_sort == "ehp":
        base_k = (
            main_bonus,
            r_real_ehp if norm_preset == "hc_tank" else float(rec.get("total_ehp") or 0.0),
            r_real_dps,
        )
    elif eff_sort == "level":
        rnk = int(rec["rank_within_ascendancy"]) if rec.get("rank_within_ascendancy") else 999
        base_k = (main_bonus, float(rec.get("level") or 0), -float(rnk))
    elif eff_sort == "es":
        base_k = (
            main_bonus,
            float(rec.get("energy_shield") or 0.0),
            float(rec.get("total_ehp") or 0.0),
        )
    elif eff_sort == "life":
        base_k = (
            main_bonus,
            float(rec.get("life") or 0.0),
            float(rec.get("total_ehp") or 0.0),
        )
    else:
        dps_metric = (
            r_real_dps
            if norm_preset in ("boss_killer", "league_start")
            else float(rec.get("effective_dps") or 0.0)
        )
        base_k = (
            main_bonus,
            dps_metric,
            float(rec.get("total_ehp") or 0.0),
        )
    return (*ssf_prefix, *base_k)


@dataclass(slots=True)
class ParsedSearchQuery:
    norm_preset: NinjaSearchPreset | None
    eff_sort: NinjaSortBy
    eff_ssf_first: bool
    cls_inc: list[str]
    cls_exc: list[str]
    asc_inc: list[str]
    asc_exc: list[str]
    sk_inc: list[str]
    sk_exc: list[str]
    sup_inc: list[str]
    sup_exc: list[str]
    uniq_inc: list[str]
    excl_terms: list[str]
    ks_inc: list[str]
    ks_exc: list[str]
    weap_inc: list[str]
    weap_exc: list[str]
    eff_max_uniques: int | None
    eff_min_dps: float | None
    eff_min_ehp: float | None
    applied_filters: dict[str, str | float]


@dataclass(slots=True)
class RankedBuildsResult:
    matched: list[dict[str, Any]]
    top_records: list[dict[str, Any]]
    top_ascendancies: list[NinjaFacetCount]
    top_skills: list[NinjaFacetCount]
    top_supports: list[NinjaFacetCount]
    top_uniques: list[NinjaFacetCount]
    top_keystones: list[NinjaFacetCount]
    top_weapons: list[NinjaFacetCount]
    dps_distribution: NinjaStatSummary
    ehp_distribution: NinjaStatSummary
    life_distribution: NinjaStatSummary
    es_distribution: NinjaStatSummary
    ssf_notes: list[str]


def parse_search_query(
    *,
    preset: NinjaSearchPreset | None = None,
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
    sort_by: NinjaSortBy | None = None,
    ssf_viable_first: bool = False,
) -> ParsedSearchQuery:
    """Validate and normalize search facets and preset defaults prior to network I/O."""
    norm_preset = normalize_search_preset(preset)

    from poe2brain.knowledge.zh_aliases import translate_zh_query

    cls_inc_raw, cls_exc_raw = _split_include_exclude(class_name)
    asc_inc_raw, asc_exc_raw = _split_include_exclude(ascendancy)
    sk_inc_raw, sk_exc_raw = _split_include_exclude(skill)
    sup_inc_raw, sup_exc_raw = _split_include_exclude(support_gem)
    uniq_inc_raw, uniq_exc_raw = _split_include_exclude(unique_item)
    ks_inc_raw, ks_exc_raw = _split_include_exclude(keystone)
    weap_inc_raw, weap_exc_raw = _split_include_exclude(weapon_type)

    sk_inc = [translate_zh_query(t) for t in sk_inc_raw]
    sk_exc = [translate_zh_query(t) for t in sk_exc_raw]
    sup_inc = [translate_zh_query(t) for t in sup_inc_raw]
    sup_exc = [translate_zh_query(t) for t in sup_exc_raw]
    uniq_inc = [translate_zh_query(t) for t in uniq_inc_raw]
    uniq_exc = [translate_zh_query(t) for t in uniq_exc_raw]
    ks_inc = [translate_zh_query(t) for t in ks_inc_raw]
    ks_exc = [translate_zh_query(t) for t in ks_exc_raw]
    weap_inc = [translate_zh_query(t) for t in weap_inc_raw]
    weap_exc = [translate_zh_query(t) for t in weap_exc_raw]

    for tok in (*cls_inc_raw, *cls_exc_raw, *asc_inc_raw, *asc_exc_raw):
        validate_not_poe1_trap(tok)

    cls_inc = [resolve_ascendancy_alias(t) for t in cls_inc_raw]
    cls_exc = [resolve_ascendancy_alias(t) for t in cls_exc_raw]
    asc_inc = [resolve_ascendancy_alias(t) for t in asc_inc_raw]
    asc_exc = [resolve_ascendancy_alias(t) for t in asc_exc_raw]

    eff_sort = resolve_preset_sort(norm_preset, sort_by)
    eff_ssf_first = ssf_viable_first or (norm_preset == "league_start")

    excl_terms = [translate_zh_query(u.strip()) for u in (exclude_uniques or ()) if u and u.strip()]
    excl_terms.extend(uniq_exc)

    uniq_inc_norms = {_norm_token(u) for u in uniq_inc}
    if norm_preset == "sleeper" and "temporalis" not in uniq_inc_norms:
        excl_terms.append("Temporalis")
    elif norm_preset == "league_start":
        for chase_u in _LEAGUE_START_EXCLUDED_UNIQUES:
            if _norm_token(chase_u) not in uniq_inc_norms:
                excl_terms.append(chase_u)
    excl_terms = list(dict.fromkeys(excl_terms))

    applied_filters: dict[str, str | float] = {}
    if norm_preset:
        applied_filters["preset"] = norm_preset
    if class_name:
        applied_filters["class_name"] = class_name.strip()
    if ascendancy:
        applied_filters["ascendancy"] = (
            asc_inc[0] if (len(asc_inc) == 1 and not asc_exc) else ascendancy.strip()
        )
    if skill:
        applied_filters["skill"] = skill.strip()
    if support_gem:
        applied_filters["support_gem"] = support_gem.strip()
    if unique_item:
        applied_filters["unique_item"] = unique_item.strip()
    if excl_terms:
        applied_filters["exclude_uniques"] = ", ".join(excl_terms)
    if max_uniques is not None:
        applied_filters["max_uniques"] = int(max_uniques)
    if keystone:
        applied_filters["keystone"] = keystone.strip()
    if weapon_type:
        applied_filters["weapon_type"] = weapon_type.strip()
    if min_dps is not None:
        applied_filters["min_dps"] = float(min_dps)
    if min_ehp is not None:
        applied_filters["min_ehp"] = float(min_ehp)

    return ParsedSearchQuery(
        norm_preset=norm_preset,
        eff_sort=eff_sort,
        eff_ssf_first=eff_ssf_first,
        cls_inc=cls_inc,
        cls_exc=cls_exc,
        asc_inc=asc_inc,
        asc_exc=asc_exc,
        sk_inc=sk_inc,
        sk_exc=sk_exc,
        sup_inc=sup_inc,
        sup_exc=sup_exc,
        uniq_inc=uniq_inc,
        excl_terms=excl_terms,
        ks_inc=ks_inc,
        ks_exc=ks_exc,
        weap_inc=weap_inc,
        weap_exc=weap_exc,
        eff_max_uniques=max_uniques,
        eff_min_dps=min_dps,
        eff_min_ehp=min_ehp,
        applied_filters=applied_filters,
    )


def filter_and_rank_builds(
    corpus: Sequence[Mapping[str, Any]],
    query: ParsedSearchQuery,
    *,
    primary_snap: NinjaSnapshotInfo,
    limit: int = 15,
) -> RankedBuildsResult:
    """Filter, preset-gate, score, rank, and aggregate builds from the loaded corpus."""
    skill_vocab: dict[str, str] = {}
    supp_vocab: dict[str, str] = {}
    uniq_vocab: dict[str, str] = {}
    ks_vocab: dict[str, str] = {}
    asc_vocab: dict[str, str] = {}
    corpus_skill_counts: dict[str, int] = defaultdict(int)
    for r in corpus:
        if r.get("ascendancy_name"):
            asc_vocab[_norm_token(r["ascendancy_name"])] = r["ascendancy_name"]
        for s in r.get("active_skills") or ():
            skill_vocab[_norm_token(s)] = s
        ms_r = r.get("main_skill")
        if ms_r:
            skill_vocab[_norm_token(ms_r)] = ms_r
            corpus_skill_counts[_norm_token(str(ms_r))] += 1
        for g in r.get("support_gems") or ():
            supp_vocab[_norm_token(g)] = g
        for u in r.get("unique_items") or ():
            uniq_vocab[_norm_token(u)] = u
        for k in r.get("keystones") or ():
            ks_vocab[_norm_token(k)] = k

    live_asc_share: dict[str, float] = {}
    for st in primary_snap.class_statistics:
        key_name = st.ascendancy_name or st.class_name
        if key_name:
            live_asc_share[_norm_token(key_name)] = round(float(st.share_pct), 2)

    matched: list[dict[str, Any]] = []
    for raw_rec in corpus:
        cls_candidates = [str(raw_rec.get("class_name") or "")]
        if raw_rec.get("ascendancy_name"):
            cls_candidates.append(str(raw_rec["ascendancy_name"]))
        if query.cls_inc and not any(
            matches_term_in_list(t, cls_candidates, asc_vocab) for t in query.cls_inc
        ):
            continue
        if query.cls_exc and any(
            matches_term_in_list(t, cls_candidates, asc_vocab) for t in query.cls_exc
        ):
            continue

        asc_val = str(raw_rec.get("ascendancy_name") or "")
        if query.asc_inc and not any(
            matches_term_in_list(t, [asc_val], asc_vocab) for t in query.asc_inc
        ):
            continue
        if query.asc_exc and any(
            matches_term_in_list(t, [asc_val], asc_vocab) for t in query.asc_exc
        ):
            continue

        sk_cands = list(raw_rec.get("active_skills") or [])
        if raw_rec.get("main_skill") and raw_rec["main_skill"] not in sk_cands:
            sk_cands.insert(0, raw_rec["main_skill"])
        if query.sk_inc and not any(
            matches_term_in_list(t, sk_cands, skill_vocab) for t in query.sk_inc
        ):
            continue
        if query.sk_exc and any(
            matches_term_in_list(t, sk_cands, skill_vocab) for t in query.sk_exc
        ):
            continue

        rec_supps = raw_rec.get("support_gems") or ()
        if query.sup_inc and not any(
            matches_term_in_list(t, rec_supps, supp_vocab) for t in query.sup_inc
        ):
            continue
        if query.sup_exc and any(
            matches_term_in_list(t, rec_supps, supp_vocab) for t in query.sup_exc
        ):
            continue

        rec_uniques = raw_rec.get("unique_items") or ()
        if query.uniq_inc and not any(
            matches_term_in_list(t, rec_uniques, uniq_vocab) for t in query.uniq_inc
        ):
            continue
        if query.excl_terms and any(
            matches_term_in_list(ex_u, rec_uniques, uniq_vocab) for ex_u in query.excl_terms
        ):
            continue
        if query.eff_max_uniques is not None and len(rec_uniques) > query.eff_max_uniques:
            continue

        ks_and_notables = list(raw_rec.get("keystones") or []) + list(
            raw_rec.get("ascendancy_notables") or []
        )
        if query.ks_inc and not any(
            matches_term_in_list(t, ks_and_notables, ks_vocab) for t in query.ks_inc
        ):
            continue
        if query.ks_exc and any(
            matches_term_in_list(t, ks_and_notables, ks_vocab) for t in query.ks_exc
        ):
            continue

        rec_weapons = raw_rec.get("weapon_types") or ()
        rec_keystones = raw_rec.get("keystones") or ()
        if query.weap_inc and not any(
            matches_weapon(t, rec_weapons, rec_keystones) for t in query.weap_inc
        ):
            continue
        if query.weap_exc and any(
            matches_weapon(t, rec_weapons, rec_keystones) for t in query.weap_exc
        ):
            continue

        dew_dps = raw_rec.get("dewatered_dps")
        real_dps = (
            float(dew_dps)
            if (dew_dps is not None and float(dew_dps) > 0.0)
            else float(raw_rec.get("effective_dps") or 0.0)
        )
        dew_ehp = raw_rec.get("dewatered_ehp")
        real_ehp = (
            float(dew_ehp)
            if (dew_ehp is not None and float(dew_ehp) > 0.0)
            else float(raw_rec.get("total_ehp") or 0.0)
        )
        if (
            query.eff_min_dps is not None
            and float(raw_rec.get("effective_dps") or 0.0) < query.eff_min_dps
        ):
            continue
        if (
            query.eff_min_ehp is not None
            and float(raw_rec.get("total_ehp") or 0.0) < query.eff_min_ehp
        ):
            continue

        mob_tags, chase_uniques = _derive_mobility_and_chase(raw_rec)
        asc_key = _norm_token(asc_val or str(raw_rec.get("class_name") or ""))
        asc_share = live_asc_share.get(asc_key)
        ms_val = raw_rec.get("movement_speed_mod")
        ms_f = float(ms_val) if (ms_val is not None and float(ms_val) > 0.0) else 1.0

        if not passes_preset_gate(
            query.norm_preset,
            has_class_or_asc_filter=bool(query.cls_inc or query.asc_inc),
            asc_share=asc_share,
            real_dps=real_dps,
            real_ehp=real_ehp,
            eff_min_dps=query.eff_min_dps,
            eff_min_ehp=query.eff_min_ehp,
            ms_f=ms_f,
            mob_tags=mob_tags,
            phys_mh=raw_rec.get("phys_max_hit"),
            chaos_mh=raw_rec.get("chaos_max_hit"),
            chaos_imm=bool(raw_rec.get("chaos_immune", False)),
        ):
            continue

        raw_main = raw_rec.get("main_skill")
        if raw_main and is_non_primary_skill(str(raw_main)):
            for alt_sk in raw_rec.get("active_skills") or ():
                if not is_non_primary_skill(str(alt_sk)):
                    raw_main = str(alt_sk)
                    break
        ms_main = raw_main
        c_skill_cnt = corpus_skill_counts.get(_norm_token(str(ms_main)), 1) if ms_main else 1
        s_score = _compute_sleeper_score(
            raw_rec,
            ascendancy_share_pct=asc_share,
            corpus_skill_count=c_skill_cnt,
            mobility_tags=mob_tags,
            t0_chase_uniques=chase_uniques,
        )

        enriched = dict(raw_rec)
        if ms_main:
            enriched["main_skill"] = ms_main
        enriched["ascendancy_share_pct"] = asc_share
        enriched["corpus_skill_count"] = c_skill_cnt
        enriched["mobility_tags"] = mob_tags
        enriched["t0_chase_uniques"] = chase_uniques
        enriched["sleeper_score"] = s_score
        matched.append(enriched)

    denom = len(matched)
    asc_counts: dict[str, int] = defaultdict(int)
    skill_counts: dict[str, int] = defaultdict(int)
    supp_counts: dict[str, int] = defaultdict(int)
    uniq_counts: dict[str, int] = defaultdict(int)
    ks_counts: dict[str, int] = defaultdict(int)
    weap_counts: dict[str, int] = defaultdict(int)

    for r in matched:
        asc_label = str(r.get("ascendancy_name") or r.get("class_name") or "Unknown")
        asc_counts[asc_label] += 1
        ms = r.get("main_skill") or (r["active_skills"][0] if r.get("active_skills") else None)
        if ms:
            skill_counts[str(ms)] += 1
        for g in set(r.get("support_gems") or ()):
            supp_counts[str(g)] += 1
        for u in set(r.get("unique_items") or ()):
            uniq_counts[str(u)] += 1
        for k in set(r.get("keystones") or ()):
            ks_counts[str(k)] += 1
        for w in set(r.get("weapon_types") or ()):
            weap_counts[str(w)] += 1

    q_skill_norm = _norm_token(query.sk_inc[0]) if len(query.sk_inc) == 1 else ""
    q_uniq_norm = _norm_token(query.uniq_inc[0]) if len(query.uniq_inc) == 1 else ""
    t0_norms = {_norm_token(u): u for u in _T0_TRADE_CHASE_UNIQUES if _norm_token(u) != q_uniq_norm}

    ssf_notes = (
        detect_ssf_chase_codependencies(matched, t0_norms=t0_norms, q_uniq_norm=q_uniq_norm)
        if primary_snap.ssf
        else []
    )

    matched.sort(
        key=lambda r: build_sort_key(
            r,
            eff_sort=query.eff_sort,
            norm_preset=query.norm_preset,
            eff_ssf_first=query.eff_ssf_first,
            q_skill_norm=q_skill_norm,
            t0_norms=t0_norms,
        ),
        reverse=True,
    )
    eff_limit = max(1, min(limit, 100))
    top_records = [dict(r) for r in matched[:eff_limit]]

    return RankedBuildsResult(
        matched=matched,
        top_records=top_records,
        top_ascendancies=_top_facets(asc_counts, denom),
        top_skills=_top_facets(skill_counts, denom),
        top_supports=_top_facets(supp_counts, denom),
        top_uniques=_top_facets(uniq_counts, denom),
        top_keystones=_top_facets(ks_counts, denom),
        top_weapons=_top_facets(weap_counts, denom),
        dps_distribution=_stat_summary(float(r.get("effective_dps") or 0.0) for r in matched),
        ehp_distribution=_stat_summary(float(r.get("total_ehp") or 0.0) for r in matched),
        life_distribution=_stat_summary(float(r.get("life") or 0.0) for r in matched),
        es_distribution=_stat_summary(float(r.get("energy_shield") or 0.0) for r in matched),
        ssf_notes=ssf_notes,
    )


def format_search_report(
    *,
    primary_snap: NinjaSnapshotInfo,
    corpus_total_builds: int,
    index_updated_at: str | None,
    index_sources: list[str],
    query: ParsedSearchQuery,
    ranked: RankedBuildsResult,
    entries: list[NinjaBuildEntry],
    notes: list[str],
) -> NinjaBuildSearchReport:
    return NinjaBuildSearchReport(
        patch=POE2_PATCH,
        league=primary_snap.league_name,
        mode=primary_snap.mode,
        index_updated_at=index_updated_at,
        index_sources=index_sources,
        snapshot=primary_snap,
        corpus_total_builds=corpus_total_builds,
        matched_builds=len(ranked.matched),
        returned_builds=len(entries),
        preset=query.norm_preset,
        sort_by=query.eff_sort,
        applied_filters=query.applied_filters,
        top_ascendancies=ranked.top_ascendancies,
        top_skills=ranked.top_skills,
        top_supports=ranked.top_supports,
        top_uniques=ranked.top_uniques,
        top_keystones=ranked.top_keystones,
        top_weapons=ranked.top_weapons,
        dps_distribution=ranked.dps_distribution,
        ehp_distribution=ranked.ehp_distribution,
        life_distribution=ranked.life_distribution,
        es_distribution=ranked.es_distribution,
        builds=entries,
        notes=notes,
    )
