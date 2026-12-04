# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unified version-agnostic PoE2 PassiveTree model, graph queries, and Lua parsers."""

from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from poe2brain.config import get_pob2_paths

# ---------------------------------------------------------------------------
# Pure-Python Lua Table & Skill File Parser (zero indentation-fragile regex)
# ---------------------------------------------------------------------------

_LUA_TOKEN_RE = re.compile(
    r"""
    \s*(?:
        --\[\[.*?\]\]                                  | # block comment
        --[^\n]*                                       | # line comment
        (?P<lstr>\[\[.*?\]\])                          | # long bracket string
        (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')   | # quoted string
        (?P<num>-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)) |
        (?P<ident>[A-Za-z_][A-Za-z0-9_]*)              |
        (?P<sym>~=|<=|>=|==|\.\.|[{}\[\]()=,.+\-*/:^#;<%>])
    )
    """,
    re.VERBOSE | re.DOTALL,
)

_VER_DIR_RE = re.compile(r"^\d+(?:_\d+)+$")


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


def _tokenize_lua(lua_text: str) -> list[tuple[str, str]]:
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
    return tokens


class _LuaParser:
    """Recursive-descent parser for deterministic PoB2 Lua data tables and skill entries."""

    __slots__ = ("_allow_exprs", "_idx", "_tokens", "_total")

    def __init__(self, tokens: list[tuple[str, str]], *, allow_exprs: bool = False) -> None:
        self._tokens = tokens
        self._total = len(tokens)
        self._idx = 0
        self._allow_exprs = allow_exprs

    def parse_root_table(self) -> Any:
        if self._idx < self._total and self._tokens[self._idx] == ("ident", "return"):
            self._idx += 1
        return self._parse_val()

    def parse_indexed_assignments(self, table_var: str) -> dict[str, Any]:
        """Parse top-level `<table_var>["key"] = { ... }` assignments from a PoB2 Lua file."""
        out: dict[str, Any] = {}
        while self._idx < self._total:
            kind, tok = self._tokens[self._idx]
            if (
                kind == "ident"
                and tok == table_var
                and self._idx + 4 < self._total
                and self._tokens[self._idx + 1] == ("sym", "[")
                and self._tokens[self._idx + 3] == ("sym", "]")
                and self._tokens[self._idx + 4] == ("sym", "=")
            ):
                self._idx += 2  # skip `<table_var>` and `[`
                key = self._parse_val()
                self._idx += 2  # skip `]` and `=`
                val = self._parse_val()
                if isinstance(key, str) and isinstance(val, dict):
                    out[key] = val
                continue
            self._idx += 1
        return out

    def _parse_val(self) -> Any:
        val = self._parse_primary()
        if not self._allow_exprs:
            return val
        # Handle simple binary arithmetic/concat expressions (e.g. `1 / 2`, `a .. b`)
        while self._idx < self._total:
            kind, tok = self._tokens[self._idx]
            if kind == "sym" and tok in {"+", "-", "*", "/", "^", "%"}:
                op = tok
                self._idx += 1
                rhs = self._parse_primary()
                if isinstance(val, (int, float)) and isinstance(rhs, (int, float)):
                    if op == "+":
                        val = val + rhs
                    elif op == "-":
                        val = val - rhs
                    elif op == "*":
                        val = val * rhs
                    elif op == "/" and rhs != 0:
                        val = val / rhs
                    elif op == "^":
                        val = val**rhs
                    elif op == "%" and rhs != 0:
                        val = val % rhs
                else:
                    val = f"{val}{op}{rhs}"
            elif kind == "sym" and tok == "..":
                self._idx += 1
                rhs = self._parse_primary()
                val = f"{val}{rhs}"
            else:
                break
        return val

    def _skip_lua_function_body(self) -> str:
        """Skip a Lua `function(...) ... end` closure expression cleanly via block depth."""
        depth = 1
        while self._idx < self._total and depth > 0:
            kind, tok = self._tokens[self._idx]
            self._idx += 1
            if kind == "ident":
                if tok in {"function", "if", "do"}:
                    depth += 1
                elif tok == "end":
                    depth -= 1
        return "<lua_function>"

    def _parse_primary(self) -> Any:
        if self._idx >= self._total:
            raise ValueError("Unexpected EOF while parsing Lua table")
        kind, tok = self._tokens[self._idx]
        if kind == "sym" and tok == "{":
            return self._parse_tbl()
        if self._allow_exprs and kind == "sym" and tok == "(":
            self._idx += 1
            inner = self._parse_val()
            if self._idx < self._total and self._tokens[self._idx] == ("sym", ")"):
                self._idx += 1
            return inner
        if self._allow_exprs and kind == "sym" and tok == "-":
            self._idx += 1
            rhs = self._parse_primary()
            return -rhs if isinstance(rhs, (int, float)) else f"-{rhs}"
        self._idx += 1
        if kind == "str":
            return _unescape_lua_str(tok)
        if kind == "lstr":
            body = tok[2:-2]
            return body[1:] if body.startswith("\n") else body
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
            if self._allow_exprs and tok == "function":
                return self._skip_lua_function_body()
            # Consume dotted path (e.g. `SkillType.Buff`, `ModFlag.Attack`)
            ident_val = tok
            while (
                self._idx + 1 < self._total
                and self._tokens[self._idx] == ("sym", ".")
                and self._tokens[self._idx + 1][0] == "ident"
            ):
                ident_val = f"{ident_val}.{self._tokens[self._idx + 1][1]}"
                self._idx += 2
            # In expression mode, consume calls such as `mod(...)`, `flag(...)`, `skill(...)`
            if self._allow_exprs and self._idx < self._total:
                if self._tokens[self._idx] == ("sym", "("):
                    args = self._parse_call_args()
                    return {"_call": ident_val, "args": args}
                if self._tokens[self._idx] == ("sym", "{"):
                    arg_tbl = self._parse_tbl()
                    return {"_call": ident_val, "args": [arg_tbl]}
            return ident_val
        raise ValueError(f"Unexpected Lua value token {(kind, tok)!r}")

    def _parse_call_args(self) -> list[Any]:
        self._idx += 1  # consume '('
        args: list[Any] = []
        while self._idx < self._total:
            if self._tokens[self._idx] == ("sym", ")"):
                self._idx += 1
                break
            args.append(self._parse_val())
            if self._idx < self._total and self._tokens[self._idx] == ("sym", ","):
                self._idx += 1
        return args

    def _parse_tbl(self) -> Any:
        self._idx += 1  # consume '{'
        entries: dict[Any, Any] = {}
        auto_i = 1
        while self._idx < self._total:
            kind, tok = self._tokens[self._idx]
            if kind == "sym" and tok == "}":
                self._idx += 1
                break
            if kind == "sym" and tok == "[":
                # Bracketed key `[expr] = val` (supports dotted keys like `[SkillType.Buff] = true`)
                save_idx = self._idx
                self._idx += 1
                key = self._parse_val()
                if (
                    self._idx + 1 < self._total
                    and self._tokens[self._idx] == ("sym", "]")
                    and self._tokens[self._idx + 1] == ("sym", "=")
                ):
                    self._idx += 2
                    val = self._parse_val()
                    entries[key] = val
                else:
                    self._idx = save_idx
                    val = self._parse_val()
                    entries[auto_i] = val
                    auto_i += 1
            elif (
                kind == "ident"
                and self._idx + 1 < self._total
                and self._tokens[self._idx + 1] == ("sym", "=")
            ):
                key = tok
                self._idx += 2
                val = self._parse_val()
                entries[key] = val
            else:
                val = self._parse_val()
                entries[auto_i] = val
                auto_i += 1
            if self._idx < self._total and self._tokens[self._idx] == ("sym", ","):
                self._idx += 1

        if not entries:
            return {}
        if all(isinstance(k, int) for k in entries):
            int_keys = sorted(entries.keys())
            if int_keys == list(range(1, len(int_keys) + 1)):
                return [entries[k] for k in int_keys]
            return {str(k): v for k, v in entries.items()}
        return {str(k): v for k, v in entries.items()}


def parse_lua_table(lua_text: str) -> Any:
    """Parse a deterministic PoB2 `return { ... }` Lua data table into Python dicts/lists."""
    return _LuaParser(_tokenize_lua(lua_text), allow_exprs=False).parse_root_table()


def parse_lua_skill_entries(
    lua_text: str, *, table_var: str = "skills"
) -> dict[str, dict[str, Any]]:
    """Parse PoB2 `Data/Skills/*.lua` (`skills["id"] = { ... }`) using the structured Lua parser."""
    return _LuaParser(_tokenize_lua(lua_text), allow_exprs=True).parse_indexed_assignments(
        table_var
    )


def _extract_lua_level_entry(levels: Any, level_num: int) -> Mapping[str, Any] | None:
    if isinstance(levels, Mapping):
        cand = levels.get(str(level_num)) or levels.get(level_num)
        return cand if isinstance(cand, Mapping) else None
    if isinstance(levels, list) and 1 <= level_num <= len(levels):
        cand = levels[level_num - 1]
        return cand if isinstance(cand, Mapping) else None
    return None


def _iter_lua_stat_sets(entry: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = entry.get("statSets")
    if isinstance(raw, list):
        return [s for s in raw if isinstance(s, Mapping)]
    if isinstance(raw, Mapping):
        return [s for s in raw.values() if isinstance(s, Mapping)]
    return []


def _format_const_stat_num(val: Any) -> str:
    if isinstance(val, bool):
        return "1" if val else "0"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return str(int(val)) if val.is_integer() else f"{val:g}"
    return str(val)


def extract_granted_skill_fields(
    skill_id: str,
    entry: Mapping[str, Any],
    source: str,
    *,
    skip_const_stats: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    """Extract normalized granted-skill metadata from a parsed Lua skill table (zero regex)."""
    name = str(entry.get("name") or "").strip()
    if not name or name.startswith("Command:"):
        return None
    desc = str(entry.get("description") or "").strip()

    stat_sets = _iter_lua_stat_sets(entry)
    effs: list[float] = []
    mults: list[float] = []
    cd: float | None = None
    cstats: list[str] = []

    def _check_eff(tbl: Mapping[str, Any]) -> None:
        be = tbl.get("baseEffectiveness")
        if isinstance(be, (int, float)) and not isinstance(be, bool) and float(be) > 0:
            effs.append(round(float(be), 4))

    def _check_level_20(levels: Any) -> None:
        nonlocal cd
        l20 = _extract_lua_level_entry(levels, 20)
        if l20 is None:
            return
        bm = l20.get("baseMultiplier")
        if isinstance(bm, (int, float)) and not isinstance(bm, bool):
            mults.append(round(float(bm), 4))
        if cd is None:
            l_cd = l20.get("cooldown")
            if isinstance(l_cd, (int, float)) and not isinstance(l_cd, bool):
                cd = round(float(l_cd), 4)

    def _check_const_stats(tbl: Mapping[str, Any]) -> None:
        raw_cs = tbl.get("constantStats")
        rows_cs = (
            raw_cs
            if isinstance(raw_cs, list)
            else (list(raw_cs.values()) if isinstance(raw_cs, Mapping) else [])
        )
        for item in rows_cs:
            if not isinstance(item, list) or len(item) < 2:
                continue
            st_k = str(item[0])
            st_v = item[1]
            if st_k in skip_const_stats or not isinstance(st_v, (int, float)):
                continue
            pair = f"{st_k}={_format_const_stat_num(st_v)}"
            if pair not in cstats:
                cstats.append(pair)

    _check_eff(entry)
    _check_level_20(entry.get("levels"))
    _check_const_stats(entry)
    for ss in stat_sets:
        _check_eff(ss)
        _check_level_20(ss.get("levels"))
        _check_const_stats(ss)

    if cd is None:
        top_cd = entry.get("cooldown")
        if isinstance(top_cd, (int, float)) and not isinstance(top_cd, bool):
            cd = round(float(top_cd), 4)
        else:
            l1 = _extract_lua_level_entry(entry.get("levels"), 1)
            if l1 is not None:
                l1_cd = l1.get("cooldown")
                if isinstance(l1_cd, (int, float)) and not isinstance(l1_cd, bool):
                    cd = round(float(l1_cd), 4)

    return {
        "skill_id": skill_id,
        "name": name,
        "source": source,
        "description": desc,
        "base_effectiveness": max(effs) if effs else None,
        "base_multiplier_l20": max(mults) if mults else None,
        "cooldown": cd,
        "constant_stats": cstats[:12],
    }


# ---------------------------------------------------------------------------
# Version-Agnostic TreeData/<ver> Discovery
# ---------------------------------------------------------------------------


def _version_sort_key(ver_name: str) -> tuple[int, ...]:
    nums = [int(p) for p in re.findall(r"\d+", ver_name)]
    return tuple(nums) if nums else (0,)


def discover_latest_tree_version(tree_root: Path | None = None) -> str:
    """Auto-discover newest numeric `TreeData/<ver>` dir containing tree.json or tree.lua."""
    root = (
        tree_root if tree_root is not None else (get_pob2_paths().src_dir / "TreeData")
    ).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"PoB2 TreeData directory not found at {root}")
    candidates = [
        d.name
        for d in root.iterdir()
        if d.is_dir()
        and d.name[:1].isdigit()
        and ((d / "tree.json").is_file() or (d / "tree.lua").is_file())
    ]
    if not candidates:
        raise FileNotFoundError(f"No PoB2 TreeData versions found under {root}")
    candidates.sort(key=_version_sort_key)
    return candidates[-1]


def resolve_tree_source(
    tree_path: Path | str | None = None,
    *,
    version: str | None = None,
    tree_root: Path | None = None,
) -> tuple[str, Path]:
    """Resolve `(tree_version, file_path)` for `.json` or `.lua` with zero hardcoded versions."""
    root = (
        tree_root if tree_root is not None else (get_pob2_paths().src_dir / "TreeData")
    ).expanduser()

    if tree_path is None:
        ver = version.strip().replace(".", "_") if version else discover_latest_tree_version(root)
        target = root / ver
    else:
        target = Path(tree_path).expanduser()
        if version is not None:
            ver_norm = version.strip().replace(".", "_")
            search_root = target if target.is_dir() and not _VER_DIR_RE.match(target.name) else (
                target.parent if target.is_dir() else target.parent.parent
            )
            target = search_root / ver_norm
            ver = ver_norm
        elif target.is_dir():
            ver = target.name
        elif _VER_DIR_RE.match(target.parent.name):
            ver = target.parent.name
        else:
            ver = target.stem

    if target.is_dir():
        json_file = target / "tree.json"
        lua_file = target / "tree.lua"
        if json_file.is_file():
            return ver, json_file.resolve()
        if lua_file.is_file():
            return ver, lua_file.resolve()
        raise FileNotFoundError(f"Neither tree.json nor tree.lua found in {target}")

    if not target.is_file():
        raise FileNotFoundError(f"PoB2 tree file does not exist: {target}")

    suffix = target.suffix.lower()
    if suffix == ".json":
        return ver, target.resolve()
    if suffix == ".lua":
        sibling_json = target.with_suffix(".json")
        if sibling_json.is_file() and target.name == "tree.lua":
            return ver, sibling_json.resolve()
        return ver, target.resolve()
    raise ValueError(f"Unsupported PoB2 tree file format: {target}")


# ---------------------------------------------------------------------------
# Unified PassiveTree Immutable Data Model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TreeNode:
    node_id: int
    raw_key: str
    name: str
    group: int | None
    node_type: str
    is_notable: bool
    is_keystone: bool
    is_jewel_socket: bool
    is_class_start: bool
    classes_start: tuple[str, ...]
    is_ascendancy_start: bool
    is_ascendancy: bool
    is_multiple_choice: bool
    is_multiple_choice_option: bool
    is_only_image: bool
    is_mastery: bool
    ascendancy_name: str | None
    stats: tuple[str, ...]
    flavour_text: tuple[str, ...]
    options: Mapping[str, Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class AscendancyChoiceView:
    node_id: int
    name: str
    stats: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AscendancyNodeView:
    node_id: int
    effective_id: int
    name: str
    stats: tuple[str, ...]
    flavour_text: tuple[str, ...]
    is_start: bool
    is_notable: bool
    is_multiple_choice: bool
    is_free_entry: bool
    choice_options: tuple[AscendancyChoiceView, ...]
    entry_small_choices: tuple[str, ...]
    exclusive_entry_for: str | None
    prereq_notables: tuple[str, ...]
    min_points: int | None


@dataclass(frozen=True, slots=True)
class TreeAscendancyInfo:
    name: str
    class_name: str
    class_index: int
    class_internal_id: int
    ascendancy_id: int
    internal_id: str | None
    replaces: str | None
    replaced_by: str | None
    start_node_id: int | None
    free_entry_node_ids: frozenset[int]
    nodes: Mapping[int, AscendancyNodeView]
    adjacency: Mapping[int, frozenset[int]]
    notables_by_name: Mapping[str, AscendancyNodeView]
    choice_options_by_notable: Mapping[str, tuple[AscendancyChoiceView, ...]]
    entry_choices_by_notable: Mapping[int, tuple[str, ...]]
    exclusive_entry_by_small: Mapping[int, str]


@dataclass(frozen=True, slots=True)
class TreeClassInfo:
    class_index: int
    class_id: int
    name: str
    base_str: int
    base_dex: int
    base_int: int
    start_node_id: int | None
    ascendancies: tuple[TreeAscendancyInfo, ...]


@dataclass(frozen=True, slots=True)
class LegalAscendancyPath:
    notable_names: tuple[str, ...]
    node_ids: tuple[int, ...]
    points_spent: int
    score: float = 0.0


def _build_ascendancy_info(
    *,
    aname: str,
    cname: str,
    class_index: int,
    class_internal_id: int,
    ascendancy_id: int,
    internal_id: str | None,
    replaces: str | None,
    replaced_by: str | None,
    nodes_by_asc: Mapping[str, list[TreeNode]],
    adjacency_all: Mapping[int, frozenset[int]],
    mc_options_for_parent: Mapping[int, Mapping[int, TreeNode]],
) -> TreeAscendancyInfo:
    raw_asc_nodes = list(nodes_by_asc.get(aname, ()))
    use_override_from = replaces if (not raw_asc_nodes and replaces) else None
    if use_override_from:
        raw_asc_nodes = list(nodes_by_asc.get(use_override_from, ()))

    non_opt_nodes: dict[int, TreeNode] = {
        n.node_id: n for n in raw_asc_nodes if not n.is_multiple_choice_option
    }
    asc_adj_mut: dict[int, set[int]] = {nid: set() for nid in non_opt_nodes}
    eff_name_by_nid: dict[int, str] = {}
    eff_id_by_nid: dict[int, int] = {}
    eff_stats_by_nid: dict[int, tuple[str, ...]] = {}
    asc_starts: list[int] = []

    for nid, bnode in non_opt_nodes.items():
        ov = bnode.options.get(aname) if use_override_from else None
        if not isinstance(ov, Mapping):
            ov = {}
        eff_id_by_nid[nid] = int(ov.get("id") or bnode.node_id)
        eff_name_by_nid[nid] = str(ov.get("name") or bnode.name or "").strip()
        raw_stats = ov["stats"] if "stats" in ov else bnode.stats
        eff_stats_by_nid[nid] = tuple(str(s) for s in raw_stats if str(s).strip())
        if bnode.is_ascendancy_start:
            asc_starts.append(nid)
        for nbr in adjacency_all.get(nid, ()):
            if nbr in non_opt_nodes:
                asc_adj_mut[nid].add(nbr)
                asc_adj_mut[nbr].add(nid)

    # 1. Detect 0-point free entry notables (e.g. Blood Mage's Sanguimancy)
    free_entry_nids: set[int] = set()
    bfs_dist: dict[int, int] = {}
    bfs_parent: dict[int, int | None] = {}
    bfs_q: deque[int] = deque()
    for st in sorted(asc_starts):
        bfs_dist[st] = 0
        bfs_parent[st] = None
        if len(asc_adj_mut[st]) == 1:
            sole_nb = next(iter(asc_adj_mut[st]))
            if non_opt_nodes[sole_nb].is_notable:
                free_entry_nids.add(sole_nb)
                bfs_dist[sole_nb] = 0
                bfs_parent[sole_nb] = st
                bfs_q.append(sole_nb)
                continue
        bfs_q.append(st)

    while bfs_q:
        u = bfs_q.popleft()
        for v in sorted(asc_adj_mut[u]):
            if v not in bfs_dist:
                bfs_dist[v] = bfs_dist[u] + 1
                bfs_parent[v] = u
                bfs_q.append(v)

    # 2. Detect mutually-exclusive parallel small-passive entry bridges into a Notable
    #    (e.g. Ritualist's 3-way penalty bridges into Unfurled Finger: pick 1 of 3).
    entry_choices_by_notable: dict[int, tuple[str, ...]] = {}
    exclusive_entry_by_small: dict[int, str] = {}
    for nid, bnode in non_opt_nodes.items():
        if not bnode.is_notable or nid not in bfs_dist:
            continue
        target_dist = bfs_dist[nid]
        small_preds = [
            p
            for p in sorted(asc_adj_mut[nid])
            if bfs_dist.get(p) == target_dist - 1
            and not non_opt_nodes[p].is_notable
            and not non_opt_nodes[p].is_ascendancy_start
        ]
        if len(small_preds) < 2:
            continue
        pred_stats_sigs = {
            tuple(s.strip() for s in eff_stats_by_nid[p] if s.strip()) for p in small_preds
        }
        if len(pred_stats_sigs) < 2:
            continue
        n_label = eff_name_by_nid.get(nid, "")
        labels: list[str] = []
        for p in small_preds:
            p_stats = [s.strip() for s in eff_stats_by_nid[p] if s.strip()]
            p_nm = eff_name_by_nid.get(p, "")
            labels.append(f"{p_nm} ({'; '.join(p_stats)})" if p_stats else p_nm)
            if n_label:
                exclusive_entry_by_small[p] = n_label
        entry_choices_by_notable[nid] = tuple(sorted(labels))

    # 3. Assemble resolved AscendancyNodeView objects once
    resolved_nodes: dict[int, AscendancyNodeView] = {}
    notables_by_name: dict[str, AscendancyNodeView] = {}
    choice_options_by_notable: dict[str, tuple[AscendancyChoiceView, ...]] = {}

    for nid, bnode in non_opt_nodes.items():
        eff_name = eff_name_by_nid[nid]
        eff_stats = eff_stats_by_nid[nid]
        choice_opts: tuple[AscendancyChoiceView, ...] = ()
        prereqs: tuple[str, ...] = ()

        if bnode.is_notable:
            raw_opts = sorted(
                mc_options_for_parent.get(nid, {}).values(),
                key=lambda o: o.name,
            )
            choice_opts = tuple(
                AscendancyChoiceView(node_id=o.node_id, name=o.name, stats=o.stats)
                for o in raw_opts
            )
            if not eff_stats and choice_opts:
                opt_labels = ", ".join(o.name for o in choice_opts)
                eff_stats = (f"Choose one: {opt_labels}",)

            prereq_list: list[str] = []
            cur_p = bfs_parent.get(nid)
            while cur_p is not None:
                pnode = non_opt_nodes.get(cur_p)
                if pnode is not None and pnode.is_notable:
                    pname = eff_name_by_nid.get(cur_p, "")
                    if pname:
                        prereq_list.append(pname)
                cur_p = bfs_parent.get(cur_p)
            prereq_list.reverse()
            prereqs = tuple(prereq_list)

        view = AscendancyNodeView(
            node_id=nid,
            effective_id=eff_id_by_nid[nid],
            name=eff_name,
            stats=eff_stats,
            flavour_text=bnode.flavour_text,
            is_start=bnode.is_ascendancy_start,
            is_notable=bnode.is_notable,
            is_multiple_choice=bool(bnode.is_multiple_choice or choice_opts),
            is_free_entry=nid in free_entry_nids,
            choice_options=choice_opts,
            entry_small_choices=entry_choices_by_notable.get(nid, ()),
            exclusive_entry_for=exclusive_entry_by_small.get(nid),
            prereq_notables=prereqs,
            min_points=bfs_dist.get(nid),
        )
        resolved_nodes[nid] = view
        if bnode.is_notable and eff_name:
            notables_by_name[eff_name] = view
            if choice_opts:
                choice_options_by_notable[eff_name] = choice_opts

    return TreeAscendancyInfo(
        name=aname,
        class_name=cname,
        class_index=class_index,
        class_internal_id=class_internal_id,
        ascendancy_id=ascendancy_id,
        internal_id=internal_id,
        replaces=replaces,
        replaced_by=replaced_by,
        start_node_id=asc_starts[0] if asc_starts else None,
        free_entry_node_ids=frozenset(free_entry_nids),
        nodes=resolved_nodes,
        adjacency={nid: frozenset(nbrs) for nid, nbrs in asc_adj_mut.items()},
        notables_by_name=notables_by_name,
        choice_options_by_notable=choice_options_by_notable,
        entry_choices_by_notable=entry_choices_by_notable,
        exclusive_entry_by_small=exclusive_entry_by_small,
    )


@dataclass(frozen=True, slots=True)
class PassiveTree:
    """Single canonical version-agnostic PoE2 passive tree representation."""

    tree_version: str
    source_path: Path | None
    classes: Mapping[str, TreeClassInfo]
    ascendancies: Mapping[str, TreeAscendancyInfo]
    jewel_slots: tuple[int, ...]
    nodes: Mapping[int, TreeNode]
    adjacency: Mapping[int, frozenset[int]]
    group_notables: Mapping[int, tuple[str, ...]]
    keystones_by_id: Mapping[int, str]
    notables_by_id: Mapping[int, tuple[str, str, Mapping[str, str]]]
    _class_start_by_name: Mapping[str, int]

    @classmethod
    def from_raw_dict(
        cls,
        raw: Mapping[str, Any],
        *,
        tree_version: str = "unknown",
        source_path: Path | None = None,
    ) -> PassiveTree:
        raw_nodes = raw.get("nodes")
        if isinstance(raw_nodes, (list, tuple)):
            raw_nodes = {str(idx): v for idx, v in enumerate(raw_nodes, start=1)}
        elif not isinstance(raw_nodes, Mapping):
            raw_nodes = {}

        nodes: dict[int, TreeNode] = {}
        raw_key_to_nid: dict[str, int] = {}
        adj_mut: dict[int, set[int]] = {}
        grp_notables_mut: dict[int, list[str]] = {}
        keystones_by_id: dict[int, str] = {}
        notables_by_id: dict[int, tuple[str, str, dict[str, str]]] = {}
        class_start_by_name: dict[str, int] = {}
        nodes_by_asc: dict[str, list[TreeNode]] = defaultdict(list)

        # Pass 1: parse all nodes & index keys
        parsed_raw_items: list[tuple[str, int, Mapping[str, Any]]] = []
        for raw_k, raw_v in raw_nodes.items():
            if not isinstance(raw_v, Mapping):
                continue
            raw_k_str = str(raw_k)
            skill_val = raw_v.get("skill")
            try:
                nid = int(skill_val) if skill_val is not None else int(raw_k_str)
            except (TypeError, ValueError):
                continue
            raw_key_to_nid[raw_k_str] = nid
            parsed_raw_items.append((raw_k_str, nid, raw_v))

        for raw_k_str, nid, raw_v in parsed_raw_items:
            is_notable = bool(raw_v.get("isNotable"))
            is_keystone = bool(raw_v.get("isKeystone"))
            is_socket = bool(raw_v.get("isJewelSocket"))
            classes_start = tuple(str(c) for c in (raw_v.get("classesStart") or ()) if c)
            is_class_start = bool(
                classes_start
                or raw_v.get("classStartIndex") is not None
                or raw_v.get("isClassStart")
            )
            asc_name_raw = raw_v.get("ascendancyName")
            asc_name = str(asc_name_raw).strip() if asc_name_raw else None
            is_asc_start = bool(raw_v.get("isAscendancyStart"))
            is_asc = bool(asc_name or is_asc_start)
            is_mc = bool(raw_v.get("isMultipleChoice"))
            is_mc_opt = bool(raw_v.get("isMultipleChoiceOption"))
            is_only_image = bool(raw_v.get("isOnlyImage"))
            is_mastery = bool(raw_v.get("isMastery"))
            grp_raw = raw_v.get("group")
            grp_id = int(grp_raw) if isinstance(grp_raw, int) else None

            if is_class_start:
                ntype = "ClassStart"
            elif is_asc_start:
                ntype = "AscendClassStart"
            elif is_keystone:
                ntype = "Keystone"
            elif is_notable:
                ntype = "Notable"
            elif is_socket:
                ntype = "Socket"
            elif is_mc_opt:
                ntype = "MultipleChoiceOption"
            else:
                ntype = "Normal"

            name = str(raw_v.get("name") or "").strip()
            stats_tuple = tuple(str(s) for s in (raw_v.get("stats") or ()) if str(s).strip())
            flav_tuple = tuple(str(f) for f in (raw_v.get("flavourText") or ()) if str(f).strip())
            raw_opts = raw_v.get("options")
            opts_map: dict[str, Mapping[str, Any]] = (
                {str(ok): ov for ok, ov in raw_opts.items() if isinstance(ov, Mapping)}
                if isinstance(raw_opts, Mapping)
                else {}
            )

            tnode = TreeNode(
                node_id=nid,
                raw_key=raw_k_str,
                name=name,
                group=grp_id,
                node_type=ntype,
                is_notable=is_notable,
                is_keystone=is_keystone,
                is_jewel_socket=is_socket,
                is_class_start=is_class_start,
                classes_start=classes_start,
                is_ascendancy_start=is_asc_start,
                is_ascendancy=is_asc,
                is_multiple_choice=is_mc,
                is_multiple_choice_option=is_mc_opt,
                is_only_image=is_only_image,
                is_mastery=is_mastery,
                ascendancy_name=asc_name,
                stats=stats_tuple,
                flavour_text=flav_tuple,
                options=opts_map,
            )
            nodes[nid] = tnode
            adj_mut.setdefault(nid, set())

            for cs in classes_start:
                class_start_by_name.setdefault(cs, nid)
            if asc_name:
                nodes_by_asc[asc_name].append(tnode)
            if is_notable and not is_asc and grp_id is not None and name:
                grp_notables_mut.setdefault(grp_id, []).append(name)

            if is_keystone and name:
                keystones_by_id[nid] = name
                if raw_k_str.isdigit():
                    keystones_by_id[int(raw_k_str)] = name
            elif not is_asc_start and (is_notable or is_mc_opt):
                if asc_name:
                    category = "ascendancy"
                elif opts_map:
                    category = "class"
                else:
                    category = ""
                if category:
                    variants: dict[str, str] = {}
                    for owner, variant in opts_map.items():
                        v_name = str(variant.get("name") or name).strip()
                        variants[owner] = v_name
                        if isinstance(variant.get("id"), int):
                            notables_by_id[variant["id"]] = (category, v_name, {})
                    entry = (category, name, variants)
                    notables_by_id[nid] = entry
                    if raw_k_str.isdigit():
                        notables_by_id[int(raw_k_str)] = entry

        # Pass 2: symmetrize undirected graph across `connections`, `out`, `in`
        for _raw_k_str, nid, raw_v in parsed_raw_items:
            for conn_key in ("connections", "out", "in"):
                for entry in raw_v.get(conn_key) or ():
                    raw_cid = entry["id"] if isinstance(entry, Mapping) and "id" in entry else entry
                    cid = raw_key_to_nid.get(str(raw_cid))
                    if cid is None:
                        try:
                            cid = int(raw_cid)
                        except (TypeError, ValueError):
                            continue
                    if cid == nid:
                        continue
                    adj_mut.setdefault(nid, set()).add(cid)
                    adj_mut.setdefault(cid, set()).add(nid)

        adjacency = {nid: frozenset(nbrs) for nid, nbrs in adj_mut.items()}

        # Index multiple-choice option nodes by parent node id (symmetrized)
        mc_options_for_parent: dict[int, dict[int, TreeNode]] = defaultdict(dict)
        for nid, tnode in nodes.items():
            if not tnode.is_multiple_choice_option:
                continue
            for nbr in adjacency.get(nid, ()):
                parent = nodes.get(nbr)
                if parent is not None and not parent.is_multiple_choice_option:
                    mc_options_for_parent[nbr][nid] = tnode

        # Pass 3: classes & ascendancies with `replace`/`options` overrides resolved once
        classes_out: dict[str, TreeClassInfo] = {}
        ascendancies_out: dict[str, TreeAscendancyInfo] = {}
        raw_classes = raw.get("classes") or []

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

            asc_list: list[TreeAscendancyInfo] = []
            for a_idx, a_entry in enumerate(c_entry.get("ascendancies") or (), start=1):
                if not isinstance(a_entry, Mapping):
                    continue
                aname = str(a_entry.get("name") or "").strip()
                if not aname:
                    continue
                internal_id = str(a_entry.get("internalId") or a_entry.get("id") or "") or None
                replaces = str(a_entry["replace"]) if a_entry.get("replace") else None
                replaced_by = str(a_entry["replaceBy"]) if a_entry.get("replaceBy") else None
                asc_info = _build_ascendancy_info(
                    aname=aname,
                    cname=cname,
                    class_index=idx,
                    class_internal_id=cid,
                    ascendancy_id=a_idx,
                    internal_id=internal_id,
                    replaces=replaces,
                    replaced_by=replaced_by,
                    nodes_by_asc=nodes_by_asc,
                    adjacency_all=adjacency,
                    mc_options_for_parent=mc_options_for_parent,
                )
                asc_list.append(asc_info)
                ascendancies_out[aname] = asc_info

            classes_out[cname] = TreeClassInfo(
                class_index=idx,
                class_id=cid,
                name=cname,
                base_str=b_str,
                base_dex=b_dex,
                base_int=b_int,
                start_node_id=class_start_by_name.get(cname),
                ascendancies=tuple(asc_list),
            )

        raw_jewels = raw.get("jewelSlots") or ()
        jewel_slots = tuple(
            int(j) for j in raw_jewels if isinstance(j, (int, float)) or str(j).isdigit()
        )
        if not jewel_slots:
            jewel_slots = tuple(sorted(nid for nid, n in nodes.items() if n.is_jewel_socket))

        return cls(
            tree_version=tree_version,
            source_path=source_path,
            classes=classes_out,
            ascendancies=ascendancies_out,
            jewel_slots=jewel_slots,
            nodes=nodes,
            adjacency=adjacency,
            group_notables={
                gid: tuple(dict.fromkeys(names)) for gid, names in grp_notables_mut.items()
            },
            keystones_by_id=keystones_by_id,
            notables_by_id=notables_by_id,
            _class_start_by_name=class_start_by_name,
        )

    def get_class(self, class_name: str) -> TreeClassInfo | None:
        return self.classes.get(class_name)

    def get_ascendancy(self, ascendancy_name: str) -> TreeAscendancyInfo | None:
        return self.ascendancies.get(ascendancy_name)

    def free_entry_nodes(self, ascendancy_name: str) -> frozenset[int]:
        """Return 0-pt free entry notables for `ascendancy_name` (e.g. Blood Mage Sanguimancy)."""
        asc = self.ascendancies.get(ascendancy_name)
        return asc.free_entry_node_ids if asc is not None else frozenset()

    def parallel_entry_bridges(
        self, ascendancy_name: str
    ) -> tuple[dict[int, list[str]], dict[int, str]]:
        """Return `(entry_choices_by_notable_id, exclusive_entry_notable_by_small_id)`."""
        asc = self.ascendancies.get(ascendancy_name)
        if asc is None:
            return {}, {}
        return (
            {nid: list(labels) for nid, labels in asc.entry_choices_by_notable.items()},
            dict(asc.exclusive_entry_by_small),
        )

    def all_shortest_paths(
        self, ascendancy_name: str, *, max_paths: int = 6
    ) -> dict[str, list[list[int]]]:
        """Enumerate all shortest paths from start to each notable (up to `max_paths`)."""
        asc = self.ascendancies.get(ascendancy_name)
        if asc is None or asc.start_node_id is None:
            return {}
        start_nid = asc.start_node_id
        dist: dict[int, int] = {start_nid: 0}
        parents: dict[int, list[int]] = {start_nid: []}
        q: deque[int] = deque([start_nid])
        while q:
            u = q.popleft()
            for v in sorted(asc.adjacency.get(u, ())):
                if v not in dist:
                    dist[v] = dist[u] + 1
                    parents[v] = [u]
                    q.append(v)
                elif dist[v] == dist[u] + 1:
                    parents[v].append(u)

        def _chains(nid: int) -> list[list[int]]:
            if nid == start_nid:
                return [[start_nid]]
            out: list[list[int]] = []
            for p in parents.get(nid, ()):
                for prefix in _chains(p):
                    out.append([*prefix, nid])
                    if len(out) >= max_paths:
                        return out
            return out

        result: dict[str, list[list[int]]] = {}
        for nid, view in asc.nodes.items():
            if view.is_notable and nid in dist:
                result[view.name] = _chains(nid)
        return result

    def enumerate_legal_ascendancy_paths(
        self,
        ascendancy_name: str,
        *,
        max_points: int = 8,
        exact_points: bool = False,
        notable_scores: Mapping[str, float] | None = None,
        top_k: int | None = None,
        require_maximal: bool = True,
    ) -> list[LegalAscendancyPath]:
        """Exact branch-and-bound enumeration of legal connected `<= max_points` ascendancy paths.

        Enforces:
        - Connectedness to `isAscendancyStart`
        - 0-point cost for `isAscendancyStart` and `free_entry_nodes` (e.g. Blood Mage Sanguimancy)
        - Zero wasted small passives: every paid small passive in an emitted allocation must be an
          articulation point of the allocated subgraph (automatically rejects both dangling small
          passives and redundant dual parallel bridges like two Ritualist penalty bridges).
        - Admissible branch-and-bound pruning when `notable_scores` and `top_k` are provided.
        """
        asc = self.ascendancies.get(ascendancy_name)
        if asc is None or asc.start_node_id is None or max_points < 0:
            return []

        node_ids = sorted(asc.nodes.keys())
        n = len(node_ids)
        idx_of = {nid: i for i, nid in enumerate(node_ids)}
        start_idx = idx_of[asc.start_node_id]

        adj_mask = [0] * n
        for i, nid in enumerate(node_ids):
            m = 0
            for nbr in asc.adjacency.get(nid, ()):
                if nbr in idx_of:
                    m |= 1 << idx_of[nbr]
            adj_mask[i] = m

        free_mask = 1 << start_idx
        for fnid in asc.free_entry_node_ids:
            if fnid in idx_of:
                free_mask |= 1 << idx_of[fnid]

        is_notable = [asc.nodes[nid].is_notable for nid in node_ids]
        notable_mask_all = 0
        for i in range(n):
            if is_notable[i]:
                notable_mask_all |= 1 << i

        cost = [0 if ((free_mask >> i) & 1) else 1 for i in range(n)]
        scores = [
            float(notable_scores.get(asc.nodes[nid].name, 0.0))
            if (notable_scores and is_notable[i])
            else 0.0
            for i, nid in enumerate(node_ids)
        ]

        # Precompute positive notable score entries descending for branch-and-bound upper bound
        pos_scored_notables: list[tuple[float, int]] = sorted(
            ((scores[i], i) for i in range(n) if is_notable[i] and scores[i] > 0.0),
            key=lambda x: (-x[0], x[1]),
        )

        # Verify every paid small passive is an articulation point of `mask` (zero wasted smalls!)
        def _has_no_redundant_small(mask: int) -> bool:
            paid_smalls = mask & ~(free_mask | notable_mask_all)
            if paid_smalls == 0:
                return True
            target_cnt = mask.bit_count() - 1
            rem_s = paid_smalls
            while rem_s:
                sb = rem_s & -rem_s
                rem_s ^= sb
                sub = mask ^ sb
                # BFS from start_idx inside `sub`
                seen = 1 << start_idx
                q_mask = seen
                while q_mask:
                    cur_b = q_mask & -q_mask
                    q_mask ^= cur_b
                    nbrs = adj_mask[cur_b.bit_length() - 1] & sub & ~seen
                    seen |= nbrs
                    q_mask |= nbrs
                if seen.bit_count() == target_cnt:
                    # Removing this paid small passive left `mask` connected -> redundant!
                    return False
            return True

        # Initial frontier: neighbors of start_mask (start + free entry notables)
        init_frontier = 0
        tmp = free_mask
        while tmp:
            b = tmp & -tmp
            tmp ^= b
            init_frontier |= adj_mask[b.bit_length() - 1]
        init_frontier &= ~free_mask

        init_score = 0.0
        tmp = free_mask
        while tmp:
            b = tmp & -tmp
            tmp ^= b
            init_score += scores[b.bit_length() - 1]

        # Verify whether no additional unpicked notable is reachable within remaining points
        def _is_maximal(mask: int, paid: int) -> bool:
            rem = max_points - paid
            if rem <= 0:
                return True
            unpicked_notables = notable_mask_all & ~mask
            if unpicked_notables == 0:
                return True
            reached = mask
            wave = mask
            for _ in range(rem):
                nxt = 0
                w = wave
                while w:
                    b = w & -w
                    w ^= b
                    nxt |= adj_mask[b.bit_length() - 1]
                nxt &= ~reached
                if nxt == 0:
                    return True
                if nxt & unpicked_notables:
                    return False
                reached |= nxt
                wave = nxt
            return True

        # Track valid allocations: mask -> (paid_pts, score)
        valid_masks: dict[int, tuple[int, float]] = {}
        # Threshold for branch-and-bound pruning when `notable_scores` and `top_k` are provided
        use_bnb = notable_scores is not None and top_k is not None and top_k > 0
        best_scores: list[float] = []

        def _record_valid(mask: int, paid: int, sc: float) -> None:
            if exact_points and paid != max_points:
                return
            if not _has_no_redundant_small(mask):
                return
            if require_maximal and not exact_points and not _is_maximal(mask, paid):
                return
            valid_masks[mask] = (paid, sc)
            if use_bnb and top_k is not None:
                best_scores.append(sc)
                if len(best_scores) > top_k:
                    best_scores.sort(reverse=True)
                    del best_scores[top_k:]

        def _upper_bound(included: int, excluded: int, rem_pts: int, cur_sc: float) -> float:
            if rem_pts <= 0 or not pos_scored_notables:
                return cur_sc
            # Admissible upper bound: at most `rem_pts` unpicked non-excluded notables can be added
            bound = cur_sc
            taken = 0
            blocked = included | excluded
            for sc_v, idx_v in pos_scored_notables:
                if not ((blocked >> idx_v) & 1):
                    bound += sc_v
                    taken += 1
                    if taken >= rem_pts:
                        break
            return bound

        def _dfs(included: int, excluded: int, frontier: int, paid: int, cur_sc: float) -> None:
            if use_bnb and top_k is not None and len(best_scores) >= top_k:
                min_kept = best_scores[-1]
                if _upper_bound(included, excluded, max_points - paid, cur_sc) < min_kept - 1e-12:
                    return

            _record_valid(included, paid, cur_sc)
            if paid >= max_points or frontier == 0:
                return

            f = frontier
            ex = excluded
            while f:
                v_bit = f & -f
                f ^= v_bit
                v_idx = v_bit.bit_length() - 1
                new_paid = paid + cost[v_idx]
                if new_paid <= max_points:
                    new_inc = included | v_bit
                    new_front = f | (adj_mask[v_idx] & ~(new_inc | ex))
                    _dfs(new_inc, ex, new_front, new_paid, cur_sc + scores[v_idx])
                ex |= v_bit

        _dfs(free_mask, 0, init_frontier, 0, init_score)

        selected_items = list(valid_masks.items())

        results: list[LegalAscendancyPath] = []
        for mask, (paid, sc) in selected_items:
            inc_nids = tuple(node_ids[i] for i in range(n) if (mask >> i) & 1)
            inc_notables = tuple(
                sorted(
                    asc.nodes[node_ids[i]].name
                    for i in range(n)
                    if ((mask >> i) & 1) and is_notable[i]
                )
            )
            results.append(
                LegalAscendancyPath(
                    notable_names=inc_notables,
                    node_ids=inc_nids,
                    points_spent=paid,
                    score=round(sc, 6),
                )
            )

        if notable_scores is not None:
            results.sort(
                key=lambda r: (-r.score, -len(r.notable_names), r.points_spent, r.notable_names)
            )
        else:
            results.sort(
                key=lambda r: (
                    -len(r.notable_names),
                    -r.points_spent,
                    r.notable_names,
                    r.node_ids,
                )
            )

        if top_k is not None and top_k > 0:
            return results[:top_k]
        return results

    def connected_small_nodes(self, class_name: str, count: int = 25) -> list[int]:
        """BFS `count` connected generic non-keystone/non-ascendancy tree nodes from class start."""
        start_nid = self._class_start_by_name.get(class_name)
        if start_nid is None:
            return []

        visited: list[int] = []
        seen: set[int] = {start_nid}
        q: deque[int] = deque([start_nid])
        while q and len(visited) < count:
            u = q.popleft()
            visited.append(u)
            for v in sorted(self.adjacency.get(u, ())):
                if v in seen:
                    continue
                vnd = self.nodes.get(v)
                if vnd is None:
                    continue
                if (
                    vnd.is_ascendancy
                    or vnd.is_keystone
                    or vnd.is_jewel_socket
                    or vnd.is_only_image
                    or vnd.is_mastery
                ):
                    continue
                seen.add(v)
                q.append(v)
        return visited

    def safe_removable_nodes(
        self,
        main_alloc: set[int],
        class_start_ids: set[int] | None = None,
    ) -> tuple[list[tuple[int, bool, int]], int]:
        """Return `(safe_nodes[(nid, is_leaf, degree)], articulation_count)` on `G[main_alloc]`."""
        protected = class_start_ids if class_start_ids is not None else {
            nid for nid in main_alloc if nid in self.nodes and self.nodes[nid].is_class_start
        }
        induced: dict[int, set[int]] = {
            u: {v for v in self.adjacency.get(u, ()) if v in main_alloc and v != u}
            for u in main_alloc
        }

        comp_id_by_node: dict[int, int] = {}
        components: list[set[int]] = []
        for u in sorted(main_alloc):
            if u in comp_id_by_node:
                continue
            cid = len(components)
            comp: set[int] = set()
            q: deque[int] = deque([u])
            comp_id_by_node[u] = cid
            while q:
                cur = q.popleft()
                comp.add(cur)
                for nbr in induced[cur]:
                    if nbr not in comp_id_by_node:
                        comp_id_by_node[nbr] = cid
                        q.append(nbr)
            components.append(comp)

        safe: list[tuple[int, bool, int]] = []
        articulation_count = 0

        for nid in sorted(main_alloc):
            if nid in protected:
                continue
            comp = components[comp_id_by_node[nid]]
            deg = len(induced[nid])
            if len(comp) <= 1 or deg <= 1:
                safe.append((nid, True, deg))
                continue

            start_v = next(v for v in comp if v != nid)
            visited: set[int] = {start_v}
            q = deque([start_v])
            while q:
                cur = q.popleft()
                for nbr in induced[cur]:
                    if nbr != nid and nbr not in visited:
                        visited.add(nbr)
                        q.append(nbr)

            if len(visited) == len(comp) - 1:
                safe.append((nid, False, deg))
            else:
                articulation_count += 1

        return safe, articulation_count


# ---------------------------------------------------------------------------
# Process-Wide mtime-Cached Loader
# ---------------------------------------------------------------------------

_PASSIVE_TREE_CACHE: dict[tuple[Path, int, int], PassiveTree] = {}


def load_passive_tree(
    tree_path: Path | str | None = None,
    *,
    version: str | None = None,
    tree_root: Path | None = None,
) -> PassiveTree:
    """Load and mtime-cache the canonical `PassiveTree` (auto-discovering latest version)."""
    ver, resolved = resolve_tree_source(tree_path, version=version, tree_root=tree_root)
    st = resolved.stat()
    ck = (resolved, st.st_mtime_ns, st.st_size)
    cached = _PASSIVE_TREE_CACHE.get(ck)
    if cached is not None:
        return cached

    if resolved.suffix.lower() == ".json":
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    elif resolved.suffix.lower() == ".lua":
        raw = parse_lua_table(resolved.read_text(encoding="utf-8"))
    else:
        raise ValueError(f"Unsupported PoB2 tree file format: {resolved}")

    if not isinstance(raw, Mapping):
        raise ValueError(f"Expected mapping root in PoB2 tree file: {resolved}")

    tree = PassiveTree.from_raw_dict(raw, tree_version=ver, source_path=resolved)
    _PASSIVE_TREE_CACHE[ck] = tree
    return tree


def try_load_passive_tree(
    tree_path: Path | str | None = None,
    *,
    version: str | None = None,
    tree_root: Path | None = None,
) -> PassiveTree | None:
    """Load `PassiveTree`, returning `None` if PoB2 TreeData is absent or unreadable."""
    try:
        return load_passive_tree(tree_path, version=version, tree_root=tree_root)
    except (FileNotFoundError, OSError, ValueError):
        return None


__all__ = [
    "AscendancyChoiceView",
    "AscendancyNodeView",
    "LegalAscendancyPath",
    "PassiveTree",
    "TreeAscendancyInfo",
    "TreeClassInfo",
    "TreeNode",
    "discover_latest_tree_version",
    "extract_granted_skill_fields",
    "load_passive_tree",
    "parse_lua_skill_entries",
    "parse_lua_table",
    "resolve_tree_source",
    "try_load_passive_tree",
]
