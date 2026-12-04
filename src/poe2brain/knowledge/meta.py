# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import difflib
import json
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import Field

from poe2brain.config import (
    DEFAULT_LEAGUE,
    POE2_PATCH,
    POENINJA_POE2_BASE_URL,
    get_pob2_paths,
)
from poe2brain.http import Poe2HttpClient, get_cached_json
from poe2brain.knowledge.meta_catalog import (
    _ASCENDANCY_PROFILES as _ASCENDANCY_PROFILES,
)
from poe2brain.knowledge.meta_catalog import (
    _DEMAND_ARCHETYPE_HINTS as _DEMAND_ARCHETYPE_HINTS,
)
from poe2brain.knowledge.meta_catalog import (
    _GRANTS_SKILL_RE as _GRANTS_SKILL_RE,
)
from poe2brain.knowledge.meta_catalog import (
    _NON_ALNUM_RE as _NON_ALNUM_RE,
)
from poe2brain.knowledge.meta_catalog import (
    _SKIP_CONST_STATS as _SKIP_CONST_STATS,
)
from poe2brain.knowledge.meta_catalog import (
    ASCENDANCY_SHORTHAND_ALIASES as ASCENDANCY_SHORTHAND_ALIASES,
)
from poe2brain.knowledge.meta_catalog import (
    POE1_OR_UNRELEASED_TRAP_CLASSES as POE1_OR_UNRELEASED_TRAP_CLASSES,
)
from poe2brain.knowledge.meta_catalog import (
    _extract_granted_skills as _extract_granted_skills,
)
from poe2brain.knowledge.meta_catalog import (
    _infer_demand_archetypes as _infer_demand_archetypes,
)
from poe2brain.knowledge.meta_catalog import (
    _norm_key as _norm_key,
)
from poe2brain.models.common import Poe2Model
from poe2brain.trade.economy import (
    POE2SCOUT_UNIQUE_CATEGORIES,
    EconomyService,
)

DEFAULT_META_TTL_SECONDS: float = 1800.0  # 30 minutes
GGG_LADDER_BASE_URL: str = "https://www.pathofexile.com/api/ladders"
GGG_OAUTH_API_BASE_URL: str = "https://api.pathofexile.com"
POENINJA_BUILD_INDEX_URL: str = f"{POENINJA_POE2_BASE_URL}/data/build-index-state"


# ---------------------------------------------------------------------------
# Pure-Python Lua Table Literal Parser (for standalone `tree.lua` support)
# ---------------------------------------------------------------------------

_LUA_TOKEN_RE = re.compile(
    r"""
    \s*(?:
        --[^\n]*                              | # line comment
        (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*') |
        (?P<num>-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)) |
        (?P<ident>[A-Za-z_][A-Za-z0-9_]*)     |
        (?P<sym>[{}\[\]=,])
    )
    """,
    re.VERBOSE,
)


def parse_lua_table(lua_text: str) -> Any:
    """Parse a deterministic PoB2 `return { ... }` Lua data table into Python dicts/lists."""
    tokens: list[tuple[str, str]] = []
    pos = 0
    n = len(lua_text)
    while pos < n:
        m = _LUA_TOKEN_RE.match(lua_text, pos)
        if not m:
            if lua_text[pos:].strip() == "":
                break
            snippet = lua_text[pos : pos + 40]
            raise ValueError(f"Unexpected Lua token at offset {pos}: {snippet!r}")
        pos = m.end()
        if m.lastgroup:
            tokens.append((m.lastgroup, m.group(m.lastgroup)))

    idx = 0
    total = len(tokens)
    if idx < total and tokens[idx] == ("ident", "return"):
        idx += 1

    def _unescape_lua_str(raw: str) -> str:
        inner = raw[1:-1]
        if "\\" not in inner:
            return inner
        return (
            inner.replace('\\"', '"')
            .replace("\\'", "'")
            .replace("\\n", "\n")
            .replace("\\r", "\r")
            .replace("\\t", "\t")
            .replace("\\\\", "\\")
        )

    def _parse_val() -> Any:
        nonlocal idx
        if idx >= total:
            raise ValueError("Unexpected EOF while parsing Lua table")
        kind, tok = tokens[idx]
        if kind == "sym" and tok == "{":
            return _parse_tbl()
        idx += 1
        if kind == "str":
            return _unescape_lua_str(tok)
        if kind == "num":
            if tok.startswith(("0x", "-0x")):
                return int(tok, 16)
            return float(tok) if ("." in tok or "e" in tok or "E" in tok) else int(tok)
        if kind == "ident":
            if tok == "true":
                return True
            if tok == "false":
                return False
            if tok == "nil":
                return None
            return tok
        raise ValueError(f"Unexpected Lua value token {(kind, tok)!r}")

    def _parse_tbl() -> Any:
        nonlocal idx
        idx += 1  # consume '{'
        entries: dict[Any, Any] = {}
        auto_i = 1
        while idx < total:
            kind, tok = tokens[idx]
            if kind == "sym" and tok == "}":
                idx += 1
                break
            if (
                kind == "sym"
                and tok == "["
                and idx + 3 < total
                and tokens[idx + 2] == ("sym", "]")
                and tokens[idx + 3] == ("sym", "=")
            ):
                idx += 1  # '['
                key = _parse_val()
                idx += 2  # ']' '='
                val = _parse_val()
                entries[key] = val
            elif kind == "ident" and idx + 1 < total and tokens[idx + 1] == ("sym", "="):
                key = tok
                idx += 2
                val = _parse_val()
                entries[key] = val
            else:
                val = _parse_val()
                entries[auto_i] = val
                auto_i += 1
            if idx < total and tokens[idx] == ("sym", ","):
                idx += 1

        if not entries:
            return {}
        if all(isinstance(k, int) for k in entries):
            int_keys = sorted(entries.keys())
            if int_keys == list(range(1, len(int_keys) + 1)):
                return [entries[k] for k in int_keys]
            return {str(k): v for k, v in entries.items()}
        return {str(k): v for k, v in entries.items()}

    return _parse_val()


# ---------------------------------------------------------------------------
# Pydantic v2 Schemas
# ---------------------------------------------------------------------------


class AscendancyChoiceOption(Poe2Model):
    node_id: int
    name: str
    stats: list[str] = Field(default_factory=list)
    granted_skills: list[str] = Field(default_factory=list)


class AscendancyNotable(Poe2Model):
    node_id: int
    name: str
    stats: list[str] = Field(default_factory=list)
    granted_skills: list[str] = Field(default_factory=list)
    is_multiple_choice: bool = False
    is_free_entry: bool = False
    choice_options: list[AscendancyChoiceOption] = Field(default_factory=list)
    entry_small_choices: list[str] = Field(default_factory=list)
    prereq_notables: list[str] = Field(default_factory=list)
    min_points: int | None = None
    flavour_text: list[str] = Field(default_factory=list)


class ModifiedNotableDiff(Poe2Model):
    name: str
    prev_stats: list[str] = Field(default_factory=list)
    curr_stats: list[str] = Field(default_factory=list)


class AscendancyPatchDiff(Poe2Model):
    prev_tree: str
    is_new_in_patch: bool = False
    added_notables: list[str] = Field(default_factory=list)
    removed_notables: list[str] = Field(default_factory=list)
    modified_notables: list[ModifiedNotableDiff] = Field(default_factory=list)
    unchanged_count: int = 0


class GrantedSkillDetail(Poe2Model):
    name: str
    skill_id: str
    source: str
    description: str = ""
    base_effectiveness: float | None = None
    base_multiplier_l20: float | None = None
    cooldown: float | None = None
    constant_stats: list[str] = Field(default_factory=list)


class AscendancySmallPassive(Poe2Model):
    node_id: int
    name: str
    stats: list[str] = Field(default_factory=list)
    exclusive_entry_for: str | None = None


class AscendancySummary(Poe2Model):
    name: str
    class_name: str
    class_id: int
    internal_id: str | None = None
    replaces_ascendancy: str | None = None
    replaced_by_ascendancy: str | None = None
    notable_count: int = 0
    small_passive_count: int = 0
    choice_option_count: int = 0
    notable_names: list[str] = Field(default_factory=list)
    granted_skills: list[str] = Field(default_factory=list)
    archetype_summary: str = ""


class AscendancyDetail(AscendancySummary):
    base_str: int = 7
    base_dex: int = 7
    base_int: int = 7
    meta_archetypes: list[str] = Field(default_factory=list)
    notables: list[AscendancyNotable] = Field(default_factory=list)
    small_passives: list[AscendancySmallPassive] = Field(default_factory=list)
    granted_skill_details: list[GrantedSkillDetail] = Field(default_factory=list)
    patch_diff: AscendancyPatchDiff | None = None


class ClassSummary(Poe2Model):
    class_id: int
    name: str
    base_str: int = 7
    base_dex: int = 7
    base_int: int = 7
    ascendancy_count: int = 0
    ascendancies: list[AscendancySummary] = Field(default_factory=list)


class AscendancyInspection(Poe2Model):
    query: str
    patch: str = POE2_PATCH
    matched_kind: Literal["ascendancy", "class"]
    class_name: str
    primary: AscendancyDetail | None = None
    ascendancies: list[AscendancyDetail] = Field(default_factory=list)


class LadderLeaderEntry(Poe2Model):
    rank: int
    character_name: str
    account_name: str | None = None
    class_name: str
    ascendancy_name: str | None = None
    level: int
    experience: int | None = None
    dead: bool = False
    delve_depth: int | None = None


class AscendancyShareEntry(Poe2Model):
    ascendancy_name: str
    class_name: str
    share_pct: float
    character_count: int
    trend: int = 0


class ClassShareEntry(Poe2Model):
    class_name: str
    share_pct: float
    character_count: int
    ascendancies: list[str] = Field(default_factory=list)


class LadderModeSnapshot(Poe2Model):
    league_name: str
    mode: Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"]
    hardcore: bool = False
    ssf: bool = False
    source: str
    total_characters: int = 0
    sampled_characters: int = 0
    level_100_count: int | None = None
    dead_count: int | None = None
    min_level: int | None = None
    max_level: int | None = None
    unlisted_share_pct: float = 0.0
    ascendancy_shares: list[AscendancyShareEntry] = Field(default_factory=list)
    class_shares: list[ClassShareEntry] = Field(default_factory=list)
    xp_leaders: list[LadderLeaderEntry] = Field(default_factory=list)
    delve_leaders: list[LadderLeaderEntry] = Field(default_factory=list)


class MetaDemandSignal(Poe2Model):
    id: str
    name: str
    category: str
    item_type: str | None = None
    exalted: float
    divine: float
    liquidity: float
    liquidity_unit: str
    change_7d_pct: float | None = None
    archetype_tags: list[str] = Field(default_factory=list)
    rationale: str


class AscendancyTierEntry(Poe2Model):
    rank: int
    ascendancy_name: str
    class_name: str
    tier: Literal["S", "A", "B", "C"]
    composite_score: float
    sc_share_pct: float = 0.0
    hc_share_pct: float = 0.0
    ssf_share_pct: float = 0.0
    hcssf_share_pct: float = 0.0
    bossing_tier: Literal["S", "A", "B", "C"] = "B"
    mapping_tier: Literal["S", "A", "B", "C"] = "B"
    hc_viability_tier: Literal["S", "A", "B", "C"] = "B"
    ssf_viability_tier: Literal["S", "A", "B", "C"] = "B"
    signature_notables: list[str] = Field(default_factory=list)
    meta_archetypes: list[str] = Field(default_factory=list)


class LadderMetaReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    patch: str = POE2_PATCH
    top_n: int = 200
    ttl_seconds: float = DEFAULT_META_TTL_SECONDS
    divine_exalted: float | None = None
    primary_mode: LadderModeSnapshot
    mode_breakdown: dict[str, LadderModeSnapshot] = Field(default_factory=dict)
    chase_demand_signals: list[MetaDemandSignal] = Field(default_factory=list)
    ascendancy_rankings: list[AscendancyTierEntry] = Field(default_factory=list)
    source_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# MetaService Implementation
# ---------------------------------------------------------------------------


def _score_to_tier(
    score: float, *, s_cut: float, a_cut: float, b_cut: float
) -> Literal["S", "A", "B", "C"]:
    if score >= s_cut:
        return "S"
    if score >= a_cut:
        return "A"
    if score >= b_cut:
        return "B"
    return "C"


def _league_family_names(
    league: str,
) -> dict[Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"], str]:
    clean = league.strip()
    upper = clean.upper()
    if upper.startswith("HC SSF "):
        base = clean[7:].strip()
    elif upper.startswith("HCSSF "):
        base = clean[6:].strip()
    elif upper.startswith("HC "):
        base = clean[3:].strip()
    elif upper.startswith("SSF "):
        base = clean[4:].strip()
    elif clean in ("Standard", "Hardcore", "Solo Self-Found", "Hardcore SSF"):
        return {
            "sc_trade": "Standard",
            "hc_trade": "Hardcore",
            "ssf": "Solo Self-Found",
            "hc_ssf": "Hardcore SSF",
        }
    else:
        base = clean

    return {
        "sc_trade": base,
        "hc_trade": f"HC {base}",
        "ssf": f"SSF {base}",
        "hc_ssf": f"HC SSF {base}",
    }


def _mode_for_league_name(
    league: str,
    family: Mapping[Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"], str],
) -> Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"]:
    low = league.strip().lower()
    for mode, name in family.items():
        if name.lower() == low:
            return mode
    if low.startswith(("hc ssf ", "hcssf ")):
        return "hc_ssf"
    if low.startswith("hc ") or low == "hardcore":
        return "hc_trade"
    if low.startswith("ssf "):
        return "ssf"
    return "sc_trade"


class MetaService:
    """PoE2 Patch 0.5.5 Class/Ascendancy Inspector & Live Ladder/Economy Meta Service."""

    def __init__(
        self,
        *,
        tree_path: Path | str | None = None,
        http_client: Poe2HttpClient | None = None,
        economy_service: EconomyService | None = None,
        cache_dir: Path | None = None,
        ttl_seconds: float = DEFAULT_META_TTL_SECONDS,
        ggg_oauth_token: str | None = None,
        ggg_ladder_base_url: str = GGG_LADDER_BASE_URL,
        poeninja_build_index_url: str = POENINJA_BUILD_INDEX_URL,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self._tree_path = Path(tree_path).expanduser() if tree_path is not None else None
        self._owns_http = http_client is None
        self.http_client = http_client or Poe2HttpClient()
        self._owns_econ = economy_service is None
        self.economy_service = economy_service or EconomyService(
            http_client=self.http_client,
            cache_dir=cache_dir,
            now_fn=now_fn,
        )
        self.cache_dir = cache_dir
        self.ttl_seconds = ttl_seconds
        self.ggg_oauth_token = ggg_oauth_token
        self.ggg_ladder_base_url = ggg_ladder_base_url.rstrip("/")
        self.poeninja_build_index_url = poeninja_build_index_url
        self._now_fn = now_fn

        self._loaded_tree: bool = False
        self._classes_by_name: dict[str, ClassSummary] = {}
        self._asc_details_by_name: dict[str, AscendancyDetail] = {}
        self._asc_to_class: dict[str, str] = {}
        self._norm_to_asc: dict[str, str] = {}
        self._norm_to_class: dict[str, str] = {}

    def close(self) -> None:
        if self._owns_econ:
            self.economy_service.close()
        if self._owns_http:
            self.http_client.close()

    def __enter__(self) -> MetaService:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # 1. TreeData/0_5 Class & Ascendancy Parsing
    # ------------------------------------------------------------------

    def _resolve_tree_data_dict(self) -> dict[str, Any]:
        target = self._tree_path
        if target is None:
            target = get_pob2_paths().src_dir / "TreeData" / "0_5"

        if target.is_dir():
            json_file = target / "tree.json"
            lua_file = target / "tree.lua"
            if json_file.is_file():
                return dict(json.loads(json_file.read_text(encoding="utf-8")))
            if lua_file.is_file():
                return dict(parse_lua_table(lua_file.read_text(encoding="utf-8")))
            raise FileNotFoundError(f"Neither tree.json nor tree.lua found in {target}")

        if not target.is_file():
            raise FileNotFoundError(f"PoB2 tree file does not exist: {target}")

        if target.suffix.lower() == ".json":
            return dict(json.loads(target.read_text(encoding="utf-8")))

        if target.suffix.lower() == ".lua":
            sibling_json = target.with_suffix(".json")
            if sibling_json.is_file() and target.name == "tree.lua":
                return dict(json.loads(sibling_json.read_text(encoding="utf-8")))
            return dict(parse_lua_table(target.read_text(encoding="utf-8")))

        raise ValueError(f"Unsupported PoB2 tree file format: {target}")

    def _ensure_tree_loaded(self) -> None:
        if self._loaded_tree:
            return

        raw_tree = self._resolve_tree_data_dict()
        raw_classes = raw_tree.get("classes") or []
        raw_nodes_obj = raw_tree.get("nodes") or {}
        nodes_by_id: dict[str, dict[str, Any]] = {
            str(k): v for k, v in raw_nodes_obj.items() if isinstance(v, dict)
        }

        # Pre-index multiple-choice option nodes by both forward and reverse connections
        mc_options_for_parent: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
        for nid, node in nodes_by_id.items():
            if not node.get("isMultipleChoiceOption"):
                continue
            opt_skill = int(node.get("skill") or nid)
            for conn in node.get("connections") or []:
                parent_id = str(conn.get("id") if isinstance(conn, Mapping) else conn)
                mc_options_for_parent[parent_id][opt_skill] = node

        for nid, node in nodes_by_id.items():
            if node.get("isMultipleChoiceOption") or not node.get("ascendancyName"):
                continue
            for conn in node.get("connections") or []:
                cid = str(conn.get("id") if isinstance(conn, Mapping) else conn)
                cand = nodes_by_id.get(cid)
                if cand is not None and cand.get("isMultipleChoiceOption"):
                    opt_skill = int(cand.get("skill") or cid)
                    mc_options_for_parent[nid][opt_skill] = cand

        nodes_by_asc: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        for nid, node in nodes_by_id.items():
            asc_name = node.get("ascendancyName")
            if isinstance(asc_name, str) and asc_name:
                nodes_by_asc[asc_name].append((nid, node))

        classes_out: dict[str, ClassSummary] = {}
        details_out: dict[str, AscendancyDetail] = {}
        asc_to_class: dict[str, str] = {}

        for idx, c_entry in enumerate(raw_classes):
            if not isinstance(c_entry, Mapping):
                continue
            cname = str(c_entry.get("name") or "").strip()
            if not cname:
                continue
            cid = int(c_entry.get("integerId", idx))
            b_str = int(c_entry.get("base_str", 7))
            b_dex = int(c_entry.get("base_dex", 7))
            b_int = int(c_entry.get("base_int", 7))

            asc_summaries: list[AscendancySummary] = []
            for a_entry in c_entry.get("ascendancies") or []:
                if not isinstance(a_entry, Mapping):
                    continue
                aname = str(a_entry.get("name") or "").strip()
                if not aname:
                    continue
                internal_id = str(a_entry.get("internalId") or a_entry.get("id") or "") or None
                replaces = str(a_entry["replace"]) if a_entry.get("replace") else None
                replaced_by = str(a_entry["replaceBy"]) if a_entry.get("replaceBy") else None

                # Resolve nodes directly or via `replace` (e.g. Abyssal Lich on Lich nodes)
                raw_asc_nodes = list(nodes_by_asc.get(aname, ()))
                use_override_from = replaces if (not raw_asc_nodes and replaces) else None
                if use_override_from:
                    raw_asc_nodes = list(nodes_by_asc.get(use_override_from, ()))

                # Build undirected ascendancy sub-graph for BFS prereq_notables & min_points
                asc_node_map: dict[str, dict[str, Any]] = {
                    nid: bnode
                    for nid, bnode in raw_asc_nodes
                    if not bnode.get("isMultipleChoiceOption")
                }
                eff_name_by_nid: dict[str, str] = {}
                asc_adj: dict[str, set[str]] = {nid: set() for nid in asc_node_map}
                asc_starts: list[str] = []
                for nid, bnode in asc_node_map.items():
                    ov_map = (
                        bnode.get("options") if isinstance(bnode.get("options"), Mapping) else {}
                    )
                    ov_i = (
                        ov_map.get(aname)
                        if (use_override_from and isinstance(ov_map, Mapping))
                        else None
                    )
                    eff_name_by_nid[nid] = str(
                        (ov_i.get("name") if isinstance(ov_i, Mapping) else None)
                        or bnode.get("name")
                        or ""
                    ).strip()
                    if bnode.get("isAscendancyStart"):
                        asc_starts.append(nid)
                    for conn in bnode.get("connections") or []:
                        cid_str = str(conn.get("id") if isinstance(conn, Mapping) else conn)
                        if cid_str in asc_node_map:
                            asc_adj[nid].add(cid_str)
                            asc_adj[cid_str].add(nid)

                # Detect 0-point free entry notables (e.g. Blood Mage's Sanguimancy:
                # the sole direct neighbor of isAscendancyStart is a Notable).
                free_entry_nids: set[str] = set()
                bfs_dist: dict[str, int] = {}
                bfs_parent: dict[str, str | None] = {}
                bfs_q: deque[str] = deque()
                for st in asc_starts:
                    bfs_dist[st] = 0
                    bfs_parent[st] = None
                    if len(asc_adj[st]) == 1:
                        sole_nb = next(iter(asc_adj[st]))
                        if asc_node_map[sole_nb].get("isNotable"):
                            free_entry_nids.add(sole_nb)
                            bfs_dist[sole_nb] = 0
                            bfs_parent[sole_nb] = st
                            bfs_q.append(sole_nb)
                            continue
                    bfs_q.append(st)
                while bfs_q:
                    u = bfs_q.popleft()
                    for v in asc_adj[u]:
                        if v not in bfs_dist:
                            bfs_dist[v] = bfs_dist[u] + 1
                            bfs_parent[v] = u
                            bfs_q.append(v)

                # Detect mutually-exclusive parallel small-passive entry bridges into a Notable
                # (e.g. Ritualist's 3-way penalty bridges into Unfurled Finger: pick 1 of 3).
                entry_choices_by_notable: dict[str, list[str]] = {}
                exclusive_entry_by_small: dict[str, str] = {}
                for nid, bnode in asc_node_map.items():
                    if not bnode.get("isNotable") or nid not in bfs_dist:
                        continue
                    target_dist = bfs_dist[nid]
                    small_preds = [
                        p
                        for p in sorted(asc_adj[nid])
                        if bfs_dist.get(p) == target_dist - 1
                        and not asc_node_map[p].get("isNotable")
                        and not asc_node_map[p].get("isAscendancyStart")
                    ]
                    if len(small_preds) < 2:
                        continue
                    pred_stats_sigs = {
                        tuple(
                            str(s).strip()
                            for s in (asc_node_map[p].get("stats") or [])
                            if str(s).strip()
                        )
                        for p in small_preds
                    }
                    if len(pred_stats_sigs) < 2:
                        continue
                    n_label = eff_name_by_nid.get(nid, "")
                    labels: list[str] = []
                    for p in small_preds:
                        p_stats = [
                            str(s).strip()
                            for s in (asc_node_map[p].get("stats") or [])
                            if str(s).strip()
                        ]
                        p_nm = eff_name_by_nid.get(p, "")
                        labels.append(
                            f"{p_nm} ({'; '.join(p_stats)})" if p_stats else p_nm
                        )
                        if n_label:
                            exclusive_entry_by_small[p] = n_label
                    entry_choices_by_notable[nid] = sorted(labels)

                notables: list[AscendancyNotable] = []
                smalls: list[AscendancySmallPassive] = []
                total_choice_opts = 0
                all_granted_skills: list[str] = []

                for nid, base_node in raw_asc_nodes:
                    if base_node.get("isAscendancyStart") or base_node.get(
                        "isMultipleChoiceOption"
                    ):
                        continue

                    override_map = (
                        base_node.get("options")
                        if isinstance(base_node.get("options"), Mapping)
                        else {}
                    )
                    ov = (
                        override_map.get(aname)
                        if (use_override_from and isinstance(override_map, Mapping))
                        else None
                    )
                    if not isinstance(ov, Mapping):
                        ov = {}

                    eff_id = int(ov.get("id") or base_node.get("skill") or nid)
                    eff_name = str(ov.get("name") or base_node.get("name") or "").strip()
                    raw_stats = ov["stats"] if "stats" in ov else (base_node.get("stats") or [])
                    eff_stats = [str(s) for s in raw_stats if str(s).strip()]

                    if base_node.get("isNotable"):
                        raw_opts = sorted(
                            mc_options_for_parent.get(nid, {}).values(),
                            key=lambda o: str(o.get("name") or ""),
                        )
                        choice_opts: list[AscendancyChoiceOption] = []
                        for opt in raw_opts:
                            opt_stats = [str(s) for s in (opt.get("stats") or []) if str(s).strip()]
                            opt_skills = _extract_granted_skills(opt_stats)
                            for sk in opt_skills:
                                if sk not in all_granted_skills:
                                    all_granted_skills.append(sk)
                            choice_opts.append(
                                AscendancyChoiceOption(
                                    node_id=int(opt.get("skill") or 0),
                                    name=str(opt.get("name") or ""),
                                    stats=opt_stats,
                                    granted_skills=opt_skills,
                                )
                            )
                        total_choice_opts += len(choice_opts)

                        if not eff_stats and choice_opts:
                            opt_labels = ", ".join(o.name for o in choice_opts)
                            eff_stats = [f"Choose one: {opt_labels}"]

                        g_skills = _extract_granted_skills(eff_stats)
                        for sk in g_skills:
                            if sk not in all_granted_skills:
                                all_granted_skills.append(sk)

                        flav = [
                            str(f) for f in (base_node.get("flavourText") or []) if str(f).strip()
                        ]
                        prereqs: list[str] = []
                        cur_p = bfs_parent.get(nid)
                        while cur_p is not None:
                            pnode = asc_node_map.get(cur_p)
                            if pnode is not None and pnode.get("isNotable"):
                                pname = eff_name_by_nid.get(cur_p, "")
                                if pname:
                                    prereqs.append(pname)
                            cur_p = bfs_parent.get(cur_p)
                        prereqs.reverse()

                        notables.append(
                            AscendancyNotable(
                                node_id=eff_id,
                                name=eff_name,
                                stats=eff_stats,
                                granted_skills=g_skills,
                                is_multiple_choice=bool(
                                    base_node.get("isMultipleChoice") or choice_opts
                                ),
                                is_free_entry=nid in free_entry_nids,
                                choice_options=choice_opts,
                                entry_small_choices=entry_choices_by_notable.get(nid, []),
                                prereq_notables=prereqs,
                                min_points=bfs_dist.get(nid),
                                flavour_text=flav,
                            )
                        )
                    else:
                        smalls.append(
                            AscendancySmallPassive(
                                node_id=eff_id,
                                name=eff_name,
                                stats=eff_stats,
                                exclusive_entry_for=exclusive_entry_by_small.get(nid),
                            )
                        )

                notables.sort(key=lambda n: n.name)
                smalls.sort(key=lambda s: (s.name, s.node_id))

                profile = _ASCENDANCY_PROFILES.get(aname, {})
                detail = AscendancyDetail(
                    name=aname,
                    class_name=cname,
                    class_id=cid,
                    internal_id=internal_id,
                    replaces_ascendancy=replaces,
                    replaced_by_ascendancy=replaced_by,
                    notable_count=len(notables),
                    small_passive_count=len(smalls),
                    choice_option_count=total_choice_opts,
                    notable_names=[n.name for n in notables],
                    granted_skills=all_granted_skills,
                    archetype_summary=str(profile.get("summary") or ""),
                    base_str=b_str,
                    base_dex=b_dex,
                    base_int=b_int,
                    meta_archetypes=list(profile.get("archetypes") or []),
                    notables=notables,
                    small_passives=smalls,
                )
                details_out[aname] = detail
                asc_to_class[aname] = cname
                asc_summaries.append(AscendancySummary.model_validate(detail.model_dump()))

            classes_out[cname] = ClassSummary(
                class_id=cid,
                name=cname,
                base_str=b_str,
                base_dex=b_dex,
                base_int=b_int,
                ascendancy_count=len(asc_summaries),
                ascendancies=asc_summaries,
            )

        self._classes_by_name = classes_out
        self._asc_details_by_name = details_out
        self._asc_to_class = asc_to_class
        self._norm_to_asc = {_norm_key(k): k for k in details_out}
        for alias, target_asc in ASCENDANCY_SHORTHAND_ALIASES.items():
            if target_asc in details_out:
                self._norm_to_asc[_norm_key(alias)] = target_asc
        self._norm_to_class = {_norm_key(k): k for k in classes_out}
        self._loaded_tree = True

    _SKIP_CONST_STATS: frozenset[str] = _SKIP_CONST_STATS

    def _load_granted_skill_index(self) -> dict[str, GrantedSkillDetail]:
        cached = getattr(self, "_granted_skill_index", None)
        if cached is not None:
            return cached
        skills_dir = get_pob2_paths().src_dir / "Data" / "Skills"
        out: dict[str, GrantedSkillDetail] = {}
        if not skills_dir.is_dir():
            self._granted_skill_index = out
            return out

        for fname in ("other.lua", "minion.lua"):
            fpath = skills_dir / fname
            if not fpath.is_file():
                continue
            txt = fpath.read_text(encoding="utf-8", errors="ignore")
            starts = list(re.finditer(r'skills\["([^"]+)"\]\s*=\s*\{', txt))
            for i, m in enumerate(starts):
                sk_id = m.group(1)
                end = starts[i + 1].start() if i + 1 < len(starts) else len(txt)
                blk = txt[m.start() : end]
                nm = re.search(r'\bname\s*=\s*"([^"]+)"', blk)
                if not nm:
                    continue
                name = nm.group(1).strip()
                if not name or name.startswith("Command:"):
                    continue
                key = name.lower()
                if key in out:
                    continue
                dm = re.search(r'\bdescription\s*=\s*"([^"]+)"', blk)
                desc = dm.group(1).strip() if dm else ""
                effs = [
                    round(float(x), 4)
                    for x in re.findall(r"baseEffectiveness\s*=\s*([0-9.]+)", blk)
                    if float(x) > 0
                ]
                l20_blocks = re.findall(r"\[20\]\s*=\s*\{([^\n]+)\}", blk)
                mults = [
                    round(float(mm.group(1)), 4)
                    for l20 in l20_blocks
                    for mm in [re.search(r"baseMultiplier\s*=\s*([0-9.]+)", l20)]
                    if mm
                ]
                cd: float | None = None
                for l20 in l20_blocks:
                    cm = re.search(r"cooldown\s*=\s*([0-9.]+)", l20)
                    if cm:
                        cd = round(float(cm.group(1)), 4)
                        break
                if cd is None:
                    cm = re.search(r"cooldown\s*=\s*([0-9.]+)", blk[:1200])
                    if cm:
                        cd = round(float(cm.group(1)), 4)
                cstats: list[str] = []
                for cs_blk in re.findall(r"constantStats\s*=\s*\{(.*?)\n\t\t\},", blk, re.S):
                    for st_k, st_v in re.findall(r'\{\s*"([^"]+)"\s*,\s*([-0-9.]+)\s*\}', cs_blk):
                        if st_k in self._SKIP_CONST_STATS:
                            continue
                        pair = f"{st_k}={st_v}"
                        if pair not in cstats:
                            cstats.append(pair)
                out[key] = GrantedSkillDetail(
                    name=name,
                    skill_id=sk_id,
                    source=fname,
                    description=desc,
                    base_effectiveness=max(effs) if effs else None,
                    base_multiplier_l20=max(mults) if mults else None,
                    cooldown=cd,
                    constant_stats=cstats[:12],
                )
        self._granted_skill_index = out
        return out

    def _hydrate_granted_skills(self, detail: AscendancyDetail) -> AscendancyDetail:
        idx = self._load_granted_skill_index()
        if not idx:
            return detail
        cand_names: list[str] = list(detail.granted_skills)
        for n in detail.notables:
            if n.name not in cand_names and n.name.lower() in idx:
                cand_names.append(n.name)
            for opt in n.choice_options:
                if opt.name not in cand_names and opt.name.lower() in idx:
                    cand_names.append(opt.name)
        hydrated: list[GrantedSkillDetail] = []
        seen: set[str] = set()
        for cname in cand_names:
            hit = idx.get(cname.lower())
            if hit is not None and hit.name.lower() not in seen:
                seen.add(hit.name.lower())
                hydrated.append(hit)
        return detail.model_copy(update={"granted_skill_details": hydrated})

    @staticmethod
    def _strip_blind_summary(summary: AscendancySummary) -> AscendancySummary:
        return summary.model_copy(update={"archetype_summary": ""})

    @staticmethod
    def _strip_blind_detail(detail: AscendancyDetail) -> AscendancyDetail:
        return detail.model_copy(update={"archetype_summary": "", "meta_archetypes": []})

    def _resolve_prev_tree_path(self, diff_from: str) -> Path:
        raw = diff_from.strip()
        cand = Path(raw)
        if cand.exists():
            return cand
        ver = raw.replace(".", "_")
        roots: list[Path] = []
        if self._tree_path is not None:
            tp = self._tree_path
            roots.append(tp.parent if tp.is_dir() else tp.parent.parent)
        roots.append(get_pob2_paths().src_dir / "TreeData")
        for r in roots:
            sub = r / ver
            if (sub / "tree.lua").is_file():
                return sub / "tree.lua"
            if (sub / "tree.json").is_file():
                return sub / "tree.json"
        raise FileNotFoundError(
            f"Previous TreeData version {diff_from!r} not found under {[str(r) for r in roots]}."
        )

    def _attach_patch_diff(
        self,
        details: list[AscendancyDetail],
        diff_from: str,
    ) -> list[AscendancyDetail]:
        prev_path = self._resolve_prev_tree_path(diff_from)
        with MetaService(tree_path=prev_path) as prev_svc:
            prev_svc._ensure_tree_loaded()
            prev_details = prev_svc._asc_details_by_name

        out: list[AscendancyDetail] = []
        for det in details:
            prev = prev_details.get(det.name)
            if prev is None or not prev.notables:
                pdiff = AscendancyPatchDiff(
                    prev_tree=diff_from,
                    is_new_in_patch=True,
                    added_notables=[n.name for n in det.notables],
                )
            else:
                curr_map = {n.name: list(n.stats) for n in det.notables}
                prev_map = {n.name: list(n.stats) for n in prev.notables}
                added = sorted(set(curr_map) - set(prev_map))
                removed = sorted(set(prev_map) - set(curr_map))
                modified: list[ModifiedNotableDiff] = []
                unchanged = 0
                for nname in sorted(set(curr_map) & set(prev_map)):
                    if curr_map[nname] != prev_map[nname]:
                        modified.append(
                            ModifiedNotableDiff(
                                name=nname,
                                prev_stats=prev_map[nname],
                                curr_stats=curr_map[nname],
                            )
                        )
                    else:
                        unchanged += 1
                pdiff = AscendancyPatchDiff(
                    prev_tree=diff_from,
                    is_new_in_patch=False,
                    added_notables=added,
                    removed_notables=removed,
                    modified_notables=modified,
                    unchanged_count=unchanged,
                )
            out.append(det.model_copy(update={"patch_diff": pdiff}))
        return out

    def list_classes(self, *, blind: bool = False) -> list[ClassSummary]:
        """List all 8 playable PoE2 Patch 0.5.5 classes and their 23 Ascendancies."""
        self._ensure_tree_loaded()
        classes = list(self._classes_by_name.values())
        if not blind:
            return classes
        return [
            c.model_copy(
                update={"ascendancies": [self._strip_blind_summary(a) for a in c.ascendancies]}
            )
            for c in classes
        ]

    def list_ascendancies(
        self,
        class_name: str | None = None,
        *,
        blind: bool = False,
    ) -> list[AscendancySummary]:
        """List all 23 PoE2 Patch 0.5.5 Ascendancies (or filter by base class name)."""
        from poe2brain.knowledge.zh_aliases import translate_zh_query

        self._ensure_tree_loaded()
        if class_name:
            q_cls = translate_zh_query(class_name.strip())
            norm = _norm_key(q_cls)
            if not norm:
                raise LookupError(
                    f"Unknown PoE2 class {class_name!r}; valid classes: "
                    f"{', '.join(self._classes_by_name)}"
                )
            if norm in POE1_OR_UNRELEASED_TRAP_CLASSES:
                raise LookupError(POE1_OR_UNRELEASED_TRAP_CLASSES[norm])
            resolved_cls = self._norm_to_class.get(norm)
            if resolved_cls is None:
                raise LookupError(
                    f"Unknown PoE2 class {class_name!r}; valid classes: "
                    f"{', '.join(self._classes_by_name)}"
                )
            ascs = list(self._classes_by_name[resolved_cls].ascendancies)
            return [self._strip_blind_summary(a) for a in ascs] if blind else ascs

        out: list[AscendancySummary] = []
        for cls_summary in self._classes_by_name.values():
            out.extend(cls_summary.ascendancies)
        return [self._strip_blind_summary(a) for a in out] if blind else out

    def inspect_ascendancy(
        self,
        name_or_class: str,
        *,
        blind: bool = False,
        diff_from: str | None = None,
    ) -> AscendancyInspection:
        """Inspect a PoE2 Ascendancy (or all Ascendancies of a base Class) with full notables."""
        from poe2brain.knowledge.zh_aliases import translate_zh_query

        self._ensure_tree_loaded()
        q_clean = translate_zh_query(name_or_class.strip())
        if not q_clean:
            raise ValueError("Ascendancy or class query cannot be empty.")

        norm = _norm_key(q_clean)
        if not norm:
            raise LookupError(
                f"No PoE2 {POE2_PATCH} Ascendancy or Class matching {name_or_class!r}. "
                f"Valid classes: {', '.join(self._classes_by_name)}."
            )
        if norm in POE1_OR_UNRELEASED_TRAP_CLASSES:
            raise LookupError(POE1_OR_UNRELEASED_TRAP_CLASSES[norm])

        def _finalize(
            matched_kind: Literal["ascendancy", "class"],
            cls_name: str,
            raw_details: list[AscendancyDetail],
        ) -> AscendancyInspection:
            details = [
                self._hydrate_granted_skills(
                    self._strip_blind_detail(d) if blind else d
                )
                for d in raw_details
            ]
            if diff_from:
                details = self._attach_patch_diff(details, diff_from)
            return AscendancyInspection(
                query=q_clean,
                matched_kind=matched_kind,
                class_name=cls_name,
                primary=details[0] if matched_kind == "ascendancy" and details else None,
                ascendancies=details,
            )

        # 1. Exact or alias match on Ascendancy
        asc_match = self._norm_to_asc.get(norm)
        if asc_match is not None:
            detail = self._asc_details_by_name[asc_match]
            return _finalize("ascendancy", detail.class_name, [detail])

        # 2. Exact match on Base Class
        cls_match = self._norm_to_class.get(norm)
        if cls_match is not None:
            cls_summary = self._classes_by_name[cls_match]
            details = [self._asc_details_by_name[a.name] for a in cls_summary.ascendancies]
            return _finalize("class", cls_match, details)

        # 3. Substring or fuzzy match across Ascendancies and Classes
        for k_norm, target_asc in self._norm_to_asc.items():
            if norm in k_norm or k_norm in norm:
                detail = self._asc_details_by_name[target_asc]
                return _finalize("ascendancy", detail.class_name, [detail])

        candidates = list(self._norm_to_asc.keys()) + list(self._norm_to_class.keys())
        close = difflib.get_close_matches(norm, candidates, n=1, cutoff=0.72)
        if close:
            hit = close[0]
            if hit in self._norm_to_asc:
                detail = self._asc_details_by_name[self._norm_to_asc[hit]]
                return _finalize("ascendancy", detail.class_name, [detail])
            cls_name = self._norm_to_class[hit]
            details = [
                self._asc_details_by_name[a.name]
                for a in self._classes_by_name[cls_name].ascendancies
            ]
            return _finalize("class", cls_name, details)

        raise LookupError(
            f"No PoE2 {POE2_PATCH} Ascendancy or Class matching {q_clean!r}. "
            f"Valid classes: {', '.join(self._classes_by_name)}."
        )

    # ------------------------------------------------------------------
    # 2. Live Ladder & Economy Meta Telemetry
    # ------------------------------------------------------------------

    def _cached_get_json(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        force_refresh: bool = False,
    ) -> Any:
        def _fetch() -> Any:
            return self.http_client.get_json(url, params=params, headers=headers)

        return get_cached_json(
            url,
            params=params,
            ttl_seconds=self.ttl_seconds,
            fetcher=_fetch,
            cache_dir=self.cache_dir,
            client=self.http_client,
            force_refresh=force_refresh,
            allow_stale_on_error=True,
            now_fn=self._now_fn,
        )

    def _resolve_character_class_and_ascendancy(
        self, raw_class: str
    ) -> tuple[str, str | None] | None:
        """Map ladder `class` string to `(base_class, ascendancy | None)`, rejecting PoE1."""
        self._ensure_tree_loaded()
        norm = _norm_key(raw_class)
        if not norm or norm in POE1_OR_UNRELEASED_TRAP_CLASSES:
            return None
        if norm in self._norm_to_asc:
            asc = self._norm_to_asc[norm]
            return self._asc_to_class[asc], asc
        if norm in self._norm_to_class:
            return self._norm_to_class[norm], None
        return None

    def _try_fetch_ggg_ladder_snapshot(
        self,
        league_name: str,
        mode: Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"],
        *,
        top_n: int,
        force_refresh: bool,
        notes: list[str],
    ) -> LadderModeSnapshot | None:
        enc_league = quote(league_name, safe="")
        limit = max(1, min(top_n, 200))

        if self.ggg_oauth_token:
            url = f"{GGG_OAUTH_API_BASE_URL}/league/{enc_league}/ladder"
            params: dict[str, Any] = {"realm": "poe2", "limit": limit}
            headers: dict[str, str] | None = {"Authorization": f"Bearer {self.ggg_oauth_token}"}
            source_label = "ggg_oauth_ladder"
        else:
            url = f"{self.ggg_ladder_base_url}/{enc_league}"
            params = {"realm": "poe2", "limit": limit}
            headers = None
            source_label = "ggg_public_ladder"

        def _fetch_ggg() -> Any:
            try:
                return self.http_client.get_json(url, params=params, headers=headers)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401, 403, 404):
                    return {"_unauthenticated_status": exc.response.status_code}
                raise

        try:
            raw = get_cached_json(
                url,
                params=params,
                ttl_seconds=self.ttl_seconds,
                fetcher=_fetch_ggg,
                cache_dir=self.cache_dir,
                client=self.http_client,
                force_refresh=force_refresh,
                allow_stale_on_error=True,
                now_fn=self._now_fn,
            )
        except httpx.HTTPError as exc:
            notes.append(f"GGG ladder API ({league_name}) unreachable ({type(exc).__name__}).")
            return None

        if isinstance(raw, Mapping) and raw.get("_unauthenticated_status") in (401, 403, 404):
            code = int(raw["_unauthenticated_status"])
            msg = (
                f"GGG ladder API ({league_name}) returned HTTP {code} without OAuth 2.1 "
                "`service:leagues:ladder` token; using live poe.ninja build-index-state."
            )
            if msg not in notes:
                notes.append(msg)
            return None

        if not isinstance(raw, Mapping) or not isinstance(raw.get("entries"), list):
            return None

        entries = [e for e in raw["entries"] if isinstance(e, Mapping)][:top_n]
        if not entries:
            return None

        parsed_rows: list[LadderLeaderEntry] = []
        poe1_contaminated = 0
        asc_counts: dict[str, int] = defaultdict(int)
        cls_counts: dict[str, int] = defaultdict(int)
        lv100 = 0
        dead_cnt = 0
        levels: list[int] = []

        for idx, entry in enumerate(entries, start=1):
            char = entry.get("character") if isinstance(entry.get("character"), Mapping) else {}
            acct = entry.get("account") if isinstance(entry.get("account"), Mapping) else {}
            raw_cls = str(char.get("class") or "").strip()
            resolved = self._resolve_character_class_and_ascendancy(raw_cls)
            if resolved is None:
                poe1_contaminated += 1
                continue

            base_cls, asc_name = resolved
            lvl = int(char.get("level") or 1)
            exp_val = char.get("experience")
            exp_int = int(exp_val) if isinstance(exp_val, (int, float)) else None
            is_dead = bool(entry.get("dead", False))
            depth_obj = char.get("depth") if isinstance(char.get("depth"), Mapping) else {}
            depth_val = depth_obj.get("solo") or depth_obj.get("default")
            depth_int = int(depth_val) if isinstance(depth_val, (int, float)) else None

            levels.append(lvl)
            if lvl >= 100:
                lv100 += 1
            if is_dead:
                dead_cnt += 1
            cls_counts[base_cls] += 1
            if asc_name:
                asc_counts[asc_name] += 1

            parsed_rows.append(
                LadderLeaderEntry(
                    rank=int(entry.get("rank") or idx),
                    character_name=str(char.get("name") or f"Rank_{idx}"),
                    account_name=str(acct.get("name")) if acct.get("name") else None,
                    class_name=base_cls,
                    ascendancy_name=asc_name,
                    level=lvl,
                    experience=exp_int,
                    dead=is_dead,
                    delve_depth=depth_int,
                )
            )

        if not parsed_rows or poe1_contaminated > len(parsed_rows):
            notes.append(
                f"Rejected legacy PoE1 ladder response on {league_name!r} "
                f"({poe1_contaminated} non-PoE2 entries; legacy /api/ladders ignores realm=poe2)."
            )
            return None

        sampled = len(parsed_rows)
        total_chars = int(raw.get("total") or sampled)

        asc_shares = [
            AscendancyShareEntry(
                ascendancy_name=asc,
                class_name=self._asc_to_class[asc],
                share_pct=round((cnt / sampled) * 100.0, 2),
                character_count=cnt,
                trend=0,
            )
            for asc, cnt in sorted(asc_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        cls_shares = [
            ClassShareEntry(
                class_name=cls_nm,
                share_pct=round((cnt / sampled) * 100.0, 2),
                character_count=cnt,
                ascendancies=[a.ascendancy_name for a in asc_shares if a.class_name == cls_nm],
            )
            for cls_nm, cnt in sorted(cls_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        xp_leaders = sorted(
            parsed_rows,
            key=lambda r: (r.rank, -(r.experience or 0), -r.level),
        )[:10]
        delve_leaders = sorted(
            [r for r in parsed_rows if r.delve_depth is not None and r.delve_depth > 0],
            key=lambda r: -(r.delve_depth or 0),
        )[:10]

        return LadderModeSnapshot(
            league_name=league_name,
            mode=mode,
            hardcore=mode in ("hc_trade", "hc_ssf"),
            ssf=mode in ("ssf", "hc_ssf"),
            source=source_label,
            total_characters=total_chars,
            sampled_characters=sampled,
            level_100_count=lv100,
            dead_count=dead_cnt,
            min_level=min(levels) if levels else None,
            max_level=max(levels) if levels else None,
            ascendancy_shares=asc_shares,
            class_shares=cls_shares,
            xp_leaders=xp_leaders,
            delve_leaders=delve_leaders,
        )

    def _fetch_poeninja_mode_snapshots(
        self,
        family: Mapping[Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"], str],
        *,
        force_refresh: bool,
        notes: list[str],
    ) -> dict[Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"], LadderModeSnapshot]:
        self._ensure_tree_loaded()
        try:
            raw = self._cached_get_json(
                self.poeninja_build_index_url,
                force_refresh=force_refresh,
            )
        except httpx.HTTPError as exc:
            notes.append(f"poe.ninja build-index-state unreachable ({type(exc).__name__}).")
            return {}

        league_builds = raw.get("leagueBuilds") if isinstance(raw, Mapping) else None
        if not isinstance(league_builds, list):
            return {}

        by_lower_name: dict[str, Mapping[str, Any]] = {}
        for row in league_builds:
            if isinstance(row, Mapping) and row.get("leagueName"):
                by_lower_name[str(row["leagueName"]).strip().lower()] = row

        snapshots: dict[Literal["sc_trade", "hc_trade", "ssf", "hc_ssf"], LadderModeSnapshot] = {}
        for mode, target_name in family.items():
            row = by_lower_name.get(target_name.lower())
            if row is None:
                continue
            total = int(row.get("total") or 0)
            stats_list = row.get("statistics") if isinstance(row.get("statistics"), list) else []

            asc_shares: list[AscendancyShareEntry] = []
            cls_pct_totals: dict[str, float] = defaultdict(float)
            cls_char_totals: dict[str, int] = defaultdict(int)
            cls_asc_names: dict[str, list[str]] = defaultdict(list)

            for st in stats_list:
                if not isinstance(st, Mapping):
                    continue
                raw_cls = str(st.get("class") or "").strip()
                pct = float(st.get("percentage") or 0.0)
                trend = int(st.get("trend") or 0)
                est_count = int(round(total * (pct / 100.0)))
                resolved = self._resolve_character_class_and_ascendancy(raw_cls)
                if resolved is None:
                    continue
                base_cls, asc_name = resolved
                label_asc = asc_name or base_cls
                asc_shares.append(
                    AscendancyShareEntry(
                        ascendancy_name=label_asc,
                        class_name=base_cls,
                        share_pct=round(pct, 2),
                        character_count=est_count,
                        trend=trend,
                    )
                )
                cls_pct_totals[base_cls] += pct
                cls_char_totals[base_cls] += est_count
                if label_asc not in cls_asc_names[base_cls]:
                    cls_asc_names[base_cls].append(label_asc)

            asc_shares.sort(key=lambda x: (-x.share_pct, x.ascendancy_name))
            cls_shares = [
                ClassShareEntry(
                    class_name=cls_nm,
                    share_pct=round(pct_sum, 2),
                    character_count=cls_char_totals[cls_nm],
                    ascendancies=cls_asc_names[cls_nm],
                )
                for cls_nm, pct_sum in sorted(
                    cls_pct_totals.items(), key=lambda kv: (-kv[1], kv[0])
                )
            ]

            snapshots[mode] = LadderModeSnapshot(
                league_name=str(row.get("leagueName") or target_name),
                mode=mode,
                hardcore=bool(row.get("hardcore", mode in ("hc_trade", "hc_ssf"))),
                ssf=mode in ("ssf", "hc_ssf"),
                source="poeninja_build_index",
                total_characters=total,
                sampled_characters=total,
                unlisted_share_pct=round(max(0.0, 100.0 - sum(a.share_pct for a in asc_shares)), 2),
                ascendancy_shares=asc_shares,
                class_shares=cls_shares,
            )

        return snapshots

    def _collect_chase_demand_signals(
        self,
        league: str,
        *,
        divine_exalted: float,
        force_refresh: bool = False,
        limit: int = 20,
    ) -> list[MetaDemandSignal]:
        signals: list[MetaDemandSignal] = []

        # 1. Chase Uniques across poe2scout categories (filtered for depth >= 5 listings)
        for ucat in POE2SCOUT_UNIQUE_CATEGORIES:
            if ucat == "map":
                continue
            try:
                uniques = self.economy_service.get_uniques_by_category(
                    ucat,
                    league=league,
                    page=1,
                    per_page=100,
                    force_refresh=force_refresh,
                )
            except httpx.HTTPError:
                continue

            for uq in uniques:
                if uq.name.strip().upper() == "INCOMPLETE":
                    continue
                qty = int(uq.quantity or 0)
                div_val = (
                    uq.divine
                    if (uq.divine is not None and uq.divine > 0)
                    else (uq.exalted / divine_exalted if divine_exalted > 0 else 0.0)
                )
                if qty < 5 or div_val < 3.0:
                    continue
                tags = _infer_demand_archetypes(uq.id, uq.name)
                signals.append(
                    MetaDemandSignal(
                        id=uq.id,
                        name=uq.name,
                        category=f"unique_{ucat}",
                        item_type=uq.base_type,
                        exalted=round(uq.exalted, 2),
                        divine=round(div_val, 2),
                        liquidity=float(qty),
                        liquidity_unit="active_listings",
                        change_7d_pct=uq.change_7d_pct,
                        archetype_tags=tags,
                        rationale=(
                            f"{div_val:.1f} Divine chase {ucat} ({qty} active listings) "
                            f"anchoring {', '.join(tags[:2])}."
                        ),
                    )
                )

        # 2. Endgame Lineage Support Gems, Soul Cores & Runes via EconomyService
        for cat_name in ("lineagesupportgems", "ultimatum", "runes"):
            try:
                cand_quotes = self.economy_service.get_currencies_by_category(
                    cat_name, league=league, force_refresh=force_refresh
                )
            except (httpx.HTTPError, OSError):
                cand_quotes = []
            for q in cand_quotes:
                vol = float(q.volume_primary or 0.0)
                div_val = (
                    q.divine
                    if (q.divine is not None and q.divine > 0)
                    else (q.exalted / divine_exalted if divine_exalted > 0 else 0.0)
                )
                if vol < 25.0 or div_val < 15.0:
                    continue
                tags = _infer_demand_archetypes(q.id, q.name)
                signals.append(
                    MetaDemandSignal(
                        id=q.id,
                        name=q.name,
                        category=q.category,
                        item_type="Lineage Support Gem"
                        if cat_name == "lineagesupportgems"
                        else "Socketable Augment",
                        exalted=round(q.exalted, 2),
                        divine=round(div_val, 2),
                        liquidity=round(vol, 1),
                        liquidity_unit="divine_volume",
                        change_7d_pct=q.change_7d_pct,
                        archetype_tags=tags,
                        rationale=(
                            f"{div_val:.1f} Divine ({vol:.0f} Div exchange volume) "
                            f"driving {', '.join(tags[:2])}."
                        ),
                    )
                )

        signals.sort(
            key=lambda s: min(s.divine, 600.0) * (1.0 + min(s.liquidity, 2000.0) / 1000.0),
            reverse=True,
        )
        return signals[: max(1, limit)]

    def _compute_ascendancy_rankings(
        self,
        mode_map: Mapping[str, LadderModeSnapshot],
    ) -> list[AscendancyTierEntry]:
        self._ensure_tree_loaded()

        def _share_lookup(mode_key: str) -> dict[str, float]:
            snap = mode_map.get(mode_key)
            if snap is None:
                return {}
            return {e.ascendancy_name: e.share_pct for e in snap.ascendancy_shares}

        sc_map = _share_lookup("sc_trade")
        hc_map = _share_lookup("hc_trade")
        ssf_map = _share_lookup("ssf")
        hcssf_map = _share_lookup("hc_ssf")

        scored_entries: list[tuple[float, str, dict[str, Any]]] = []
        for asc_name, detail in self._asc_details_by_name.items():
            sc_pct = sc_map.get(asc_name, 0.0)
            hc_pct = hc_map.get(asc_name, 0.0)
            ssf_pct = ssf_map.get(asc_name, 0.0)
            hcssf_pct = hcssf_map.get(asc_name, 0.0)

            prof = _ASCENDANCY_PROFILES.get(asc_name, {})
            boss_base = float(prof.get("boss_bonus", 7.8))
            map_base = float(prof.get("map_bonus", 7.8))

            # Log-damped ladder share components + mechanical breadth across SC, HC, and SSF
            sc_pts = min(38.0, sc_pct * 2.1 if sc_pct <= 12.0 else 25.2 + (sc_pct - 12.0) * 0.64)
            hc_pts = min(24.0, hc_pct * 1.45)
            ssf_pts = min(18.0, (ssf_pct * 0.95) + (hcssf_pct * 0.45))
            mech_pts = (boss_base + map_base) * 1.05
            composite = round(sc_pts + hc_pts + ssf_pts + mech_pts, 2)

            hc_score = hc_pct * 1.5 + hcssf_pct * 0.8 + (boss_base - 7.5) * 3.0
            ssf_score = ssf_pct * 1.6 + hcssf_pct * 0.7 + (map_base - 7.5) * 2.5
            boss_score = boss_base * 10.0 + min(12.0, sc_pct * 0.5 + hc_pct * 0.4)
            map_score = map_base * 10.0 + min(12.0, sc_pct * 0.6 + ssf_pct * 0.3)

            scored_entries.append(
                (
                    composite,
                    asc_name,
                    {
                        "detail": detail,
                        "sc_pct": sc_pct,
                        "hc_pct": hc_pct,
                        "ssf_pct": ssf_pct,
                        "hcssf_pct": hcssf_pct,
                        "boss_tier": _score_to_tier(boss_score, s_cut=99.0, a_cut=90.0, b_cut=83.0),
                        "map_tier": _score_to_tier(map_score, s_cut=99.0, a_cut=90.0, b_cut=83.0),
                        "hc_tier": _score_to_tier(hc_score, s_cut=20.0, a_cut=8.0, b_cut=3.2),
                        "ssf_tier": _score_to_tier(ssf_score, s_cut=18.0, a_cut=7.5, b_cut=3.0),
                        "archetypes": list(prof.get("archetypes") or []),
                    },
                )
            )

        scored_entries.sort(key=lambda row: (-row[0], row[1]))
        rankings: list[AscendancyTierEntry] = []
        for rank_idx, (comp_score, asc_name, meta) in enumerate(scored_entries, start=1):
            detail = meta["detail"]
            overall_tier = _score_to_tier(comp_score, s_cut=48.0, a_cut=26.0, b_cut=18.5)
            rankings.append(
                AscendancyTierEntry(
                    rank=rank_idx,
                    ascendancy_name=asc_name,
                    class_name=detail.class_name,
                    tier=overall_tier,
                    composite_score=comp_score,
                    sc_share_pct=round(meta["sc_pct"], 2),
                    hc_share_pct=round(meta["hc_pct"], 2),
                    ssf_share_pct=round(meta["ssf_pct"], 2),
                    hcssf_share_pct=round(meta["hcssf_pct"], 2),
                    bossing_tier=meta["boss_tier"],
                    mapping_tier=meta["map_tier"],
                    hc_viability_tier=meta["hc_tier"],
                    ssf_viability_tier=meta["ssf_tier"],
                    signature_notables=detail.notable_names[:4],
                    meta_archetypes=meta["archetypes"],
                )
            )
        return rankings

    def rank_ascendancies(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        force_refresh: bool = False,
    ) -> list[AscendancyTierEntry]:
        report = self.get_ladder_meta(
            league=league,
            top_n=200,
            include_economy_signals=False,
            force_refresh=force_refresh,
        )
        return report.ascendancy_rankings

    def _try_load_remote_ladder_bundle(
        self, base_league: str
    ) -> dict[str, LadderModeSnapshot] | None:
        if self.http_client._sync_transport is not None:
            return None
        import gzip

        from poe2brain.config import GameRealm, get_build_index_manifest_url, get_game_realm
        from poe2brain.ninja.store import normalize_league_slug
        from poe2brain.pob.bootstrap import _candidate_github_urls

        slug = normalize_league_slug(base_league)
        manifest_url = get_build_index_manifest_url()
        asset_url = manifest_url.rsplit("/", 1)[0] + f"/ladder_{slug}.json.gz"
        prefer_cn = get_game_realm() == GameRealm.CN
        candidates = (
            _candidate_github_urls(asset_url, cn=prefer_cn)
            if asset_url.startswith("https://github.com/")
            else [asset_url]
        )
        for cand_url in candidates:
            try:
                resp = self.http_client.get_response(cand_url)
                if resp.status_code == 404:
                    return None
                resp.raise_for_status()
                raw = (
                    gzip.decompress(resp.content)
                    if resp.content[:2] == b"\x1f\x8b"
                    else resp.content
                )
                payload = json.loads(raw.decode("utf-8"))
                modes_raw = payload.get("modes") if isinstance(payload, Mapping) else None
                if not isinstance(modes_raw, Mapping) or not modes_raw:
                    return None
                return {
                    str(k): LadderModeSnapshot.model_validate(v)
                    for k, v in modes_raw.items()
                    if isinstance(v, Mapping)
                }
            except Exception:
                continue
        return None

    def get_ladder_meta(
        self,
        league: str = DEFAULT_LEAGUE,
        top_n: int = 200,
        *,
        include_economy_signals: bool = True,
        force_refresh: bool = False,
    ) -> LadderMetaReport:
        """Aggregate live PoE2 SC/HC/SSF ladder share %, leaderboards, and chase demand signals."""
        self._ensure_tree_loaded()
        family = _league_family_names(league)
        requested_mode = _mode_for_league_name(league, family)
        notes: list[str] = []

        remote_modes = (
            self._try_load_remote_ladder_bundle(family["sc_trade"])
            if not force_refresh and not self.ggg_oauth_token
            else None
        )

        # 1. Fetch multi-mode playrates across SC, HC, SSF, and HCSSF
        ninja_modes = (
            dict(remote_modes)
            if remote_modes
            else self._fetch_poeninja_mode_snapshots(
                family,
                force_refresh=force_refresh,
                notes=notes,
            )
        )

        # 2. Probe official GGG ladder endpoint for requested league when not already bundled
        ggg_primary = (
            None
            if remote_modes and requested_mode in remote_modes
            else self._try_fetch_ggg_ladder_snapshot(
                family[requested_mode],
                requested_mode,
                top_n=top_n,
                force_refresh=force_refresh,
                notes=notes,
            )
        )

        mode_breakdown: dict[str, LadderModeSnapshot] = dict(ninja_modes)
        if ggg_primary is not None:
            existing_ninja = mode_breakdown.get(requested_mode)
            if existing_ninja is not None and not ggg_primary.ascendancy_shares:
                ggg_primary = ggg_primary.model_copy(
                    update={
                        "ascendancy_shares": existing_ninja.ascendancy_shares,
                        "class_shares": existing_ninja.class_shares,
                    }
                )
            mode_breakdown[requested_mode] = ggg_primary

        primary_snapshot = mode_breakdown.get(requested_mode)
        if primary_snapshot is None:
            primary_snapshot = LadderModeSnapshot(
                league_name=league,
                mode=requested_mode,
                hardcore=requested_mode in ("hc_trade", "hc_ssf"),
                ssf=requested_mode in ("ssf", "hc_ssf"),
                source="offline_empty",
            )
            mode_breakdown[requested_mode] = primary_snapshot

        # 3. Enrich with live EconomyService reference rates & chase unique / lineage gem demand
        div_ex: float | None = None
        demand_signals: list[MetaDemandSignal] = []
        econ_league = (
            family["hc_trade"] if requested_mode in ("hc_trade", "hc_ssf") else family["sc_trade"]
        )
        if include_economy_signals:
            try:
                rates = self.economy_service.get_reference_rates(
                    econ_league, force_refresh=force_refresh
                )
                div_ex = round(rates.divine_exalted, 2)
                demand_signals = self._collect_chase_demand_signals(
                    econ_league,
                    divine_exalted=rates.divine_exalted,
                    force_refresh=force_refresh,
                )
            except (httpx.HTTPError, OSError) as exc:
                notes.append(f"Economy demand enrichment skipped ({type(exc).__name__}).")

        rankings = self._compute_ascendancy_rankings(mode_breakdown)

        return LadderMetaReport(
            league=league,
            patch=POE2_PATCH,
            top_n=top_n,
            ttl_seconds=self.ttl_seconds,
            divine_exalted=div_ex,
            primary_mode=primary_snapshot,
            mode_breakdown=mode_breakdown,
            chase_demand_signals=demand_signals,
            ascendancy_rankings=rankings,
            source_notes=notes,
        )
