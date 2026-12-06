# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Core PoE2 stash/vendor search-bar regex primitives, integer-range compiler, and evaluator."""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import Field

from poe2brain.models.common import Poe2Model

# PoE2 Patch 0.5 raised the in-game stash/vendor search textbox limit from 50 -> 250 chars.
POE2_STASH_REGEX_MAX_CHARS: int = 250
POE2_COMPACT_REGEX_MAX_CHARS: int = 50

# Boilerplate lines appearing on PoE2 item tooltips that minimal tokens must never match
# accidentally (preventing false positives against normal item headers/help lines).
_STANDARD_TOOLTIP_BOILERPLATE: tuple[str, ...] = (
    "Item Class: Waystones",
    "Item Class: Tablet",
    "Item Class: Relics",
    "Item Class: Boots",
    "Item Class: Rings",
    "Item Class: Amulets",
    "Item Class: Jewels",
    "Rarity: Normal",
    "Rarity: Magic",
    "Rarity: Rare",
    "Rarity: Unique",
    "Waystone (Tier 15)",
    "Waystone Tier: 15",
    "Revives Available: 2",
    "Pack Size: +20%",
    "Magic Monsters: +30%",
    "Rare Monsters: +40%",
    "Waystone Drop Chance: +120%",
    "Item Rarity: +35%",
    "Monster Rarity: +25%",
    "Monster Effectiveness: +40%",
    "Item Level: 82",
    "Quality: +20%",
    "Sockets: S S",
    "10 uses remaining",
    "Corrupted",
    "Unidentified",
    "Can be used in a Map Device, allowing you to enter a Map. Waystones can only be used once.",
    "Can be used in a personal Map Device to add modifiers to a Map.",
    "Place this item on the Relic Altar at the start of the Trial of the Sekhemas",
)

_ROLL_RANGE_RE = re.compile(r"\((\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\)")
_ALPHA_SPACE_SPAN_RE = re.compile(r"[a-z][a-z\s'\-]{1,}")
_MULTISPACE_RE = re.compile(r"\s+")
_LOOKAROUND_RE = re.compile(r"\(\?(?:=|!|<=|<!)")
_ALT_MOD_HEADER_RE = re.compile(
    r"^\{\s*(?:Prefix|Suffix|Implicit|Fractured|Desecrated|Crafted|Unique|Enhancement|Corruption)\b.*\}$",
    re.I,
)
_ALT_INLINE_ROLL_RE = re.compile(r"(\d+(?:\.\d+)?)\(\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?\)")

# Explicit regex-feature heuristic so raw regex strings aren't mangled into literal substrings.
_RAW_REGEX_FEATURE_RE = re.compile(
    r"(?:^re:)|(?:^\^)|(?:\$$)|(?:\\(?:d|s|w|b|\+|\(|\)|\[|\]|\.|%))|"
    r"(?:\[[^\]]+\])|(?:\.\*|\.\+|\.\?)|(?:\([^)]*\|[^)]*\))|(?:\|)"
)


class CompiledStashRegex(Poe2Model):
    """A compiled PoE2 stash/vendor search regex with verification stats."""

    purpose: str
    regex: str
    char_length: int
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS
    within_client_limit: bool
    negated: bool = False
    tokens: list[str] = Field(default_factory=list)
    covered_targets: list[str] = Field(default_factory=list)
    omitted_targets: list[str] = Field(default_factory=list)
    false_negatives: int = 0
    false_positives: int = 0
    usage_note: str = ""


class ParsedSearchClause(Poe2Model):
    """A single AND-combined term parsed from a PoE2 stash/vendor search string."""

    raw: str
    pattern: str
    negated: bool = False


class SearchEvaluationResult(Poe2Model):
    """Exact simulation of PoE2's in-game stash/vendor search bar against an item tooltip."""

    matched: bool
    clauses_passed: list[str] = Field(default_factory=list)
    clauses_failed: list[str] = Field(default_factory=list)
    error: str | None = None


def _sanitize_stat_text(text: str) -> str:
    """Drop internal engine-only stat rows while keeping human-visible PoE2 tooltip lines."""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if "[" in line and "]" in line and re.search(r"\[[+-]?\d+(?:\s*-\s*[+-]?\d+)?\]", line):
            continue
        out.append(line)
    return "\n".join(out)


def _render_roll_endpoints(stat_text: str) -> tuple[str, str]:
    """Render `(min-max)` templates into representative low and high tooltip strings."""
    cleaned = _sanitize_stat_text(stat_text)
    if not cleaned:
        return "", ""
    lo_s = _ROLL_RANGE_RE.sub(lambda m: m.group(1), cleaned)
    hi_s = _ROLL_RANGE_RE.sub(lambda m: m.group(2), cleaned)
    return lo_s, hi_s


def is_raw_regex_spec(text: str) -> bool:
    """Return True if *text* explicitly carries regex syntax or a ``re:`` prefix."""
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.lower().startswith("re:"):
        return True
    return _RAW_REGEX_FEATURE_RE.search(stripped) is not None


def strip_raw_regex_prefix(text: str) -> str:
    """Strip optional leading ``re:`` prefix from a raw regex specification."""
    stripped = text.strip()
    if stripped.lower().startswith("re:"):
        return stripped[3:].strip()
    return stripped


def wrap_regex_group(pattern: str) -> str:
    """Wrap *pattern* in ``(...)`` only when top-level alternation ``|`` is present."""
    depth = 0
    in_class = False
    escaped = False
    has_top_alt = False
    for ch in pattern:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if in_class:
            if ch == "]":
                in_class = False
            continue
        if ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "|" and depth == 0:
            has_top_alt = True
            break
    if not has_top_alt:
        return pattern
    return f"({pattern})"


def _digit_class(lo: int, hi: int) -> str:
    if lo == hi:
        return str(lo)
    if lo == 0 and hi == 9:
        return r"\d"
    if hi == lo + 1:
        return f"[{lo}{hi}]"
    return f"[{lo}-{hi}]"


def _same_len_range_branches(lo: int, hi: int) -> list[str]:
    """Exact decimal range branches for two non-negative ints of identical digit width."""
    s_lo = str(lo)
    n = len(s_lo)
    if lo == hi:
        return [s_lo]
    if lo == 0 and hi == 9:
        return [r"\d"]
    if n == 1:
        return [_digit_class(lo, hi)]

    # Split [lo, hi] recursively by decimal place prefixes into exact non-overlapping blocks.
    branches: list[str] = []

    def _emit_prefix(prefix: str, free_digits: int) -> None:
        if free_digits == 0:
            branches.append(prefix)
        elif free_digits == 1:
            branches.append(f"{prefix}\\d")
        else:
            branches.append(f"{prefix}\\d{{{free_digits}}}")

    def _recurse(a: int, b: int, width: int, prefix: str) -> None:
        if a > b:
            return
        if width == 1:
            branches.append(f"{prefix}{_digit_class(a, b)}")
            return
        step = 10 ** (width - 1)
        if a == 0 and b == (10**width) - 1:
            _emit_prefix(prefix, width)
            return
        da, ra = divmod(a, step)
        db, rb = divmod(b, step)
        if da == db:
            _recurse(ra, rb, width - 1, f"{prefix}{da}")
            return
        # Left partial block
        mid_lo = da
        if ra > 0:
            _recurse(ra, step - 1, width - 1, f"{prefix}{da}")
            mid_lo = da + 1
        # Right partial block (defer so branches remain sorted ascending)
        mid_hi = db
        has_right = rb < step - 1
        if has_right:
            mid_hi = db - 1
        # Middle full blocks
        if mid_lo <= mid_hi:
            dcls = _digit_class(mid_lo, mid_hi)
            _emit_prefix(f"{prefix}{dcls}", width - 1)
        if has_right:
            _recurse(0, rb, width - 1, f"{prefix}{db}")

    _recurse(lo, hi, n, "")
    return branches


def _compile_bounded_int_range(lo: int, hi: int) -> str:
    """Compile exact non-negative integer range ``[lo, hi]`` into compact PoE2 regex."""
    lo = max(0, lo)
    hi = max(lo, hi)
    if lo == hi:
        return str(lo)

    branches: list[str] = []
    cur = lo
    while cur <= hi:
        w = len(str(cur))
        max_for_w = (10**w) - 1
        end = min(hi, max_for_w)
        branches.extend(_same_len_range_branches(cur, end))
        cur = end + 1

    # Merge adjacent identical-suffix trailing full-width ranges where helpful.
    return "|".join(branches)


def _compile_min_only_int(min_val: int, *, compact: bool = False) -> str:
    """Compile exact non-negative integer lower bound ``>= min_val`` into compact PoE2 regex."""
    if min_val <= 0:
        return r"\d+"
    if min_val == 1:
        return r"[1-9]\d*"
    # Exact powers of 10: >= 10 -> [1-9]\d+, >= 100 -> [1-9]\d{2,}, etc.
    s_min = str(min_val)
    if s_min[0] == "1" and set(s_min[1:]) == {"0"}:
        zeros = len(s_min) - 1
        return r"[1-9]\d+" if zeros == 1 else rf"[1-9]\d{{{zeros},}}"

    # Factor trailing 0 when min_val >= 20 and divisible by 10 (e.g. >= 120).
    if min_val >= 20 and min_val % 10 == 0:
        q = min_val // 10
        if compact and q < 100:
            # Compact 2..4 digit form for tight <=50-char limits (e.g. 20..199 or 120..9999)
            w_q = len(str(q))
            same_q = _same_len_range_branches(q, (10**w_q) - 1)
            next_b = r"1\d" if w_q == 1 else rf"\d{{{w_q + 1}}}"
            return f"({'|'.join([*same_q, next_b])})\\d"
        inner_q = _compile_min_only_int(q, compact=False)
        return f"{wrap_regex_group(inner_q)}\\d"

    w = len(s_min)
    max_same = (10**w) - 1
    branches = _same_len_range_branches(min_val, max_same)
    next_w = w + 1
    if next_w == 2:
        branches.append(r"[1-9]\d+")
    else:
        branches.append(rf"[1-9]\d{{{w},}}")
    return "|".join(branches)


def compile_int_range_regex(
    min_val: int | None = None,
    max_val: int | None = None,
    *,
    round_down_10: bool = False,
    compact: bool = False,
    wrap: bool = True,
) -> str:
    """Compile a mathematically exact PoE2 regex matching non-negative integers in bounds.

    Examples:
      - ``compile_int_range_regex(10)`` -> ``"[1-9]\\d+"``
      - ``compile_int_range_regex(30)`` -> ``"([3-9]|[1-9]\\d+)\\d"``
      - ``compile_int_range_regex(14, 16)`` -> ``"1[4-6]"``
      - ``compile_int_range_regex(120)`` -> ``"(1[2-9]|[2-9]\\d|[1-9]\\d{2,})\\d"``
      - ``compile_int_range_regex(None, 2)`` -> ``"[0-2]"``
    """
    if min_val is None and max_val is None:
        return r"\d+"
    if min_val is not None and max_val is not None and min_val > max_val:
        raise ValueError(f"min_val ({min_val}) cannot exceed max_val ({max_val}).")

    lo = None if min_val is None else max(0, int(min_val))
    hi = None if max_val is None else max(0, int(max_val))

    if round_down_10 and lo is not None and lo >= 10 and (hi is None or lo < hi):
        lo = (lo // 10) * 10

    if lo is not None and hi is not None:
        raw = _compile_bounded_int_range(lo, hi)
    elif lo is not None:
        raw = _compile_min_only_int(lo, compact=compact)
    else:
        assert hi is not None
        raw = _compile_bounded_int_range(0, hi)

    return wrap_regex_group(raw) if wrap else raw


def format_poe2_clause(pattern: str, *, negated: bool = False) -> str:
    """Format a single regex pattern into valid PoE2 search-bar syntax."""
    clean = pattern.strip()
    if not clean:
        return ""
    needs_quotes = bool(re.search(r"[\s|()\[\]{}+*?^$\\:]", clean))
    prefix = "!" if negated else ""
    if needs_quotes:
        escaped = clean.replace('"', "")
        return f'{prefix}"{escaped}"'
    return f"{prefix}{clean}"


def tokenize_poe2_search(expr: str) -> list[ParsedSearchClause]:
    """Parse a PoE2 stash/vendor search expression into its AND-joined clauses.

    Follows exact PoE2 client rules:
    - Whitespace outside double quotes separates AND terms.
    - ``"..."`` denotes a case-insensitive regex term.
    - Leading ``!`` before ``"..."`` or an unquoted token negates that term.
    """
    s = expr.strip()
    if not s:
        return []

    clauses: list[ParsedSearchClause] = []
    i = 0
    n = len(s)
    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        start = i
        negated = False
        if s[i] == "!":
            negated = True
            i += 1
            if i >= n:
                raise ValueError("Dangling '!' at end of PoE2 search regex.")
        if s[i] == '"':
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                if s[i] == '"':
                    i += 1
                    closed = True
                    break
                buf.append(s[i])
                i += 1
            if not closed:
                raise ValueError("Unbalanced double quote in PoE2 search regex.")
            pat = "".join(buf)
            clauses.append(ParsedSearchClause(raw=s[start:i], pattern=pat, negated=negated))
        else:
            word_start = i
            while i < n and not s[i].isspace():
                if s[i] == '"':
                    raise ValueError(f"Unexpected quote inside unquoted token near index {i}.")
                i += 1
            pat = s[word_start:i]
            clauses.append(ParsedSearchClause(raw=s[start:i], pattern=pat, negated=negated))
    return clauses


def validate_poe2_regex_syntax(
    expr: str,
    *,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
) -> list[str]:
    """Return a list of PoE2 client syntax/limit errors (empty list == valid)."""
    errors: list[str] = []
    if len(expr) > max_chars:
        errors.append(f"Regex length {len(expr)} exceeds max_chars={max_chars}.")
    if _LOOKAROUND_RE.search(expr):
        errors.append(
            "PoE2 client regex does not support lookahead/lookbehind assertions ((?=...)/(?!...))."
        )
    try:
        clauses = tokenize_poe2_search(expr)
    except ValueError as exc:
        errors.append(str(exc))
        return errors

    for cl in clauses:
        if not cl.pattern:
            errors.append(f"Empty search clause: {cl.raw!r}")
            continue
        if not cl.negated and cl.raw.startswith('"!'):
            errors.append(
                f"Negation '!' must sit OUTSIDE quotes in PoE2 (use !\"...\", not {cl.raw!r})."
            )
        try:
            re.compile(cl.pattern, re.IGNORECASE | re.MULTILINE)
        except re.error as exc:
            errors.append(f"Invalid regex in clause {cl.raw!r}: {exc}")
    return errors


def _normalize_tooltip_for_search(item_text: str) -> str:
    """Normalize Ctrl+Alt+C advanced tooltip text into what PoE2's search bar sees in-game."""
    if not re.search(
        r"\{\s*(?:Prefix|Suffix|Implicit|Fractured|Desecrated|Crafted|Unique)", item_text, re.I
    ):
        return item_text
    lines: list[str] = []
    for raw in item_text.splitlines():
        s = raw.strip()
        if _ALT_MOD_HEADER_RE.match(s):
            continue
        s = _ALT_INLINE_ROLL_RE.sub(r"\1", s)
        s = s.replace(" — Unscalable Value", "").replace(" - Unscalable Value", "")
        lines.append(s)
    return "\n".join(lines)


def evaluate_poe2_search_regex(
    expr: str,
    item_text: str,
    *,
    normalize_alt_tooltip: bool = True,
) -> SearchEvaluationResult:
    """Evaluate a PoE2 stash/vendor search expression against an item tooltip.

    Simulates exact PoE2 search-bar semantics:
    - Every space-separated clause is ANDed.
    - ``"..."`` matches case-insensitively with ``re.MULTILINE`` (line-boundary ``^``/``$``).
    - ``!"..."`` or ``!word`` passes only when the pattern does NOT match anywhere in the item.
    """
    errors = validate_poe2_regex_syntax(expr, max_chars=max(len(expr), POE2_STASH_REGEX_MAX_CHARS))
    if errors:
        return SearchEvaluationResult(matched=False, error="; ".join(errors))

    clauses = tokenize_poe2_search(expr)
    if not clauses:
        return SearchEvaluationResult(matched=True)

    haystack = _normalize_tooltip_for_search(item_text) if normalize_alt_tooltip else item_text
    passed: list[str] = []
    failed: list[str] = []
    for cl in clauses:
        hit = re.search(cl.pattern, haystack, re.IGNORECASE | re.MULTILINE) is not None
        ok = (not hit) if cl.negated else hit
        if ok:
            passed.append(cl.raw)
        else:
            failed.append(cl.raw)
    return SearchEvaluationResult(
        matched=len(failed) == 0,
        clauses_passed=passed,
        clauses_failed=failed,
    )


def _extract_candidate_substrings(
    samples: Sequence[str],
    *,
    min_len: int = 4,
    max_len: int = 24,
    word_anchored_only: bool = False,
) -> set[str]:
    """Extract clean lowercase literal substrings present in every sample of a target group."""
    per_sample: list[set[str]] = []
    for s in samples:
        low = _MULTISPACE_RE.sub(" ", s.lower())
        subs: set[str] = set()
        for m in _ALPHA_SPACE_SPAN_RE.finditer(low):
            span = m.group(0).strip()
            slen = len(span)
            for i in range(slen):
                if span[i] == " ":
                    continue
                if word_anchored_only and i > 0 and span[i - 1] != " ":
                    continue
                end_lim = min(slen, i + max_len)
                for j in range(i + min_len, end_lim + 1):
                    cand = span[i:j]
                    if cand[-1] == " ":
                        continue
                    if word_anchored_only and j < slen and span[j] != " ":
                        continue
                    subs.add(cand)
        per_sample.append(subs)
    if not per_sample:
        return set()
    common = set(per_sample[0])
    for subs in per_sample[1:]:
        common &= subs
    return common


def _minimal_fallback_token(sample: str) -> str:
    low = _MULTISPACE_RE.sub(" ", sample.lower()).strip()
    m = _ALPHA_SPACE_SPAN_RE.search(low)
    if m:
        return m.group(0).strip()[:20]
    return re.escape(low[:20])


def _is_clean_word_anchor(tok: str) -> bool:
    return " " not in tok or (tok[0].isalpha() and tok[-1].isalpha())


def compile_minimal_stash_regex(
    purpose: str,
    target_groups: Sequence[tuple[str, Sequence[str]]],
    negative_texts: Sequence[str],
    *,
    negate: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    usage_note: str = "",
    raw_regex_groups: Sequence[tuple[str, str]] = (),
    prefer_readable: bool = False,
    preferred_phrases: Sequence[str] = (),
) -> CompiledStashRegex:
    """Compile a minimal, zero-false-negative PoE2 stash regex via greedy set cover.

    ``target_groups`` is a list of ``(target_id, sample_tooltip_strings)`` for literal
    tooltip targets (e.g. SQLite mod families). ``raw_regex_groups`` is a list of
    ``(target_id, raw_regex_pattern)`` whose regex syntax is preserved verbatim without
    stripping metacharacters.

    When ``prefer_readable=True``, prioritizes whole-word/multi-word phrases over short
    mid-word fragments (ideal under PoE2's 250-char search limit); set ``False`` for
    maximum compression (e.g. <=50-char compact mode).
    """
    wrapper_overhead = 3 if negate else 2  # `!"..."` vs `"..."`
    inner_budget = max(1, max_chars - wrapper_overhead)

    neg_low = [_MULTISPACE_RE.sub(" ", t.lower()) for t in negative_texts if t.strip()]
    target_ids = [gid for gid, _ in target_groups]
    sample_lists = [list(samps) for _, samps in target_groups]
    n_targets = len(target_ids)

    raw_tokens: list[tuple[str, str]] = [
        (gid, pat.strip()) for gid, pat in raw_regex_groups if pat.strip()
    ]

    if n_targets == 0 and not raw_tokens:
        return CompiledStashRegex(
            purpose=purpose,
            regex="",
            char_length=0,
            max_chars=max_chars,
            within_client_limit=True,
            negated=negate,
            tokens=[],
            covered_targets=[],
            omitted_targets=[],
            false_negatives=0,
            false_positives=0,
            usage_note=usage_note,
        )

    # 1. Collect safe literal candidate tokens (0 false positives against negative pool).
    min_sub_len = 5 if prefer_readable else 4
    max_sub_len = 28 if prefer_readable else 18
    token_covers: dict[str, set[int]] = {}
    per_target_cands: list[set[str]] = []
    for idx, samps in enumerate(sample_lists):
        cands = (
            _extract_candidate_substrings(
                samps, min_len=min_sub_len, max_len=max_sub_len, word_anchored_only=True
            )
            if prefer_readable
            else set()
        )
        if not cands:
            cands = _extract_candidate_substrings(
                samps, min_len=4, max_len=max_sub_len, word_anchored_only=False
            )
        if not cands:
            cands = _extract_candidate_substrings(
                samps, min_len=3, max_len=max_sub_len, word_anchored_only=False
            )
        per_target_cands.append(cands)
        for tok in cands:
            token_covers.setdefault(tok, set()).add(idx)

    # Verify cross-group coverage on all sample lists.
    safe_tokens: dict[str, set[int]] = {}
    low_samples = [[_MULTISPACE_RE.sub(" ", s.lower()) for s in samps] for samps in sample_lists]
    for tok, seed_idxs in token_covers.items():
        if any(tok in neg for neg in neg_low):
            continue
        covered = set(seed_idxs)
        for idx in range(n_targets):
            if idx not in covered and all(tok in s for s in low_samples[idx]):
                covered.add(idx)
        safe_tokens[tok] = covered

    # If prefer_readable missed a target with whole-word spans, retry unconstrained spans.
    for idx, samps in enumerate(sample_lists):
        if any(idx in cov for cov in safe_tokens.values()):
            continue
        extra_cands = _extract_candidate_substrings(
            samps, min_len=4, max_len=max_sub_len, word_anchored_only=False
        )
        for tok in extra_cands:
            if any(tok in neg for neg in neg_low):
                continue
            cov = {i for i in range(n_targets) if all(tok in s for s in low_samples[i])}
            if idx in cov:
                safe_tokens[tok] = cov

    # Ensure every target group has at least one candidate token.
    for idx, samps in enumerate(sample_lists):
        if any(idx in cov for cov in safe_tokens.values()):
            continue
        best_tok: str | None = None
        best_fp = 10**9
        pool_cands = per_target_cands[idx] or _extract_candidate_substrings(
            samps, min_len=4, max_len=24
        )
        for cand in sorted(pool_cands, key=lambda x: (len(x), x)):
            fp = sum(1 for neg in neg_low if cand in neg)
            if fp < best_fp or (
                fp == best_fp and best_tok is not None and len(cand) < len(best_tok)
            ):
                best_fp = fp
                best_tok = cand
                if fp == 0:
                    break
        if best_tok is None:
            best_tok = _minimal_fallback_token(samps[0]) if samps else target_ids[idx].lower()[:12]
        safe_tokens.setdefault(best_tok, set()).add(idx)

    # Register clean caller-provided preferred phrases (e.g. "cast speed", "life regeneration")
    # when readable mode is active so multi-word terms aren't shrunk to "speed"/"second".
    preferred_set: set[str] = set()
    if prefer_readable and preferred_phrases:
        for ph in preferred_phrases:
            norm_ph = _MULTISPACE_RE.sub(" ", ph.strip().lower())
            if len(norm_ph) < 4:
                continue
            if any(norm_ph in neg for neg in neg_low):
                continue
            cov = {i for i in range(n_targets) if all(norm_ph in s for s in low_samples[i])}
            if cov:
                safe_tokens[norm_ph] = cov
                preferred_set.add(norm_ph)

    # 2. Greedy weighted set cover minimizing chars per newly covered literal target.
    uncovered = set(range(n_targets))
    chosen: list[str] = []
    chosen_cov: list[set[int]] = []

    while uncovered:
        best_tok = ""
        best_cov: set[int] = set()
        best_key: tuple[int, float, int, int, int, str] = (2, 1e9, 10**9, 10**9, 1, "")
        for tok, cov in safe_tokens.items():
            gain = cov & uncovered
            if not gain:
                continue
            cost = len(tok) + (1 if chosen else 0)
            ratio = cost / len(gain)
            pref_rank = 0 if tok in preferred_set else 1
            space_pen = 1 if (not prefer_readable and " " in tok) else 0
            anchor_pen = 0 if _is_clean_word_anchor(tok) else 1
            key = (pref_rank, ratio, cost, space_pen, anchor_pen, tok)
            if key < best_key:
                best_key = key
                best_tok = tok
                best_cov = gain
        if not best_tok:
            break
        chosen.append(best_tok)
        chosen_cov.append(best_cov)
        uncovered -= best_cov

    # Prune redundant tokens.
    pruned: list[str] = []
    for i, tok in enumerate(chosen):
        other_cov: set[int] = set()
        for j, cov in enumerate(chosen_cov):
            if j != i:
                other_cov |= cov
        if chosen_cov[i].issubset(other_cov):
            continue
        pruned.append(tok)

    # 3. Combine literal tokens (escaped for safety) + raw regex tokens, packed within inner_budget.
    def _escape_literal(t: str) -> str:
        return re.escape(t).replace(r"\ ", " ").replace(r"\-", "-")

    literal_entries: list[tuple[str, set[int], bool]] = []
    for tok in pruned:
        cov = safe_tokens.get(tok, set())
        literal_entries.append((_escape_literal(tok), cov, False))

    literal_entries.sort(
        key=lambda item: (min(item[1]) if item[1] else 9999, len(item[0]), item[0])
    )

    raw_entries: list[tuple[str, set[int], bool]] = [(pat, set(), True) for _, pat in raw_tokens]
    all_entries = [*raw_entries, *literal_entries]

    packed_tokens: list[str] = []
    packed_literal_tokens: list[str] = []
    covered_idx_set: set[int] = set()
    covered_raw_ids: list[str] = []
    omitted_raw_ids: list[str] = []
    raw_id_iter = iter([gid for gid, _ in raw_tokens])

    cur_len = 0
    for tok_str, cov, is_raw in all_entries:
        raw_gid = next(raw_id_iter) if is_raw else None
        add_len = len(tok_str) + (1 if packed_tokens else 0)
        if cur_len + add_len <= inner_budget:
            packed_tokens.append(tok_str)
            cur_len += add_len
            if is_raw and raw_gid is not None:
                covered_raw_ids.append(raw_gid)
            else:
                packed_literal_tokens.append(tok_str)
                covered_idx_set |= cov
        elif is_raw and raw_gid is not None:
            omitted_raw_ids.append(raw_gid)

    inner = "|".join(packed_tokens)
    if not inner:
        final_regex = ""
    elif negate:
        final_regex = f'!"{inner}"'
    else:
        final_regex = f'"{inner}"'

    # 4. Exact verification of false negatives / false positives on literal target & negative pools.
    fn_count = 0
    fp_count = 0
    if packed_literal_tokens:
        lit_compiled = re.compile("|".join(packed_literal_tokens), re.IGNORECASE | re.MULTILINE)
        for idx in covered_idx_set:
            for smp in sample_lists[idx]:
                if lit_compiled.search(smp) is None:
                    fn_count += 1
        for neg in negative_texts:
            if neg.strip() and lit_compiled.search(neg) is not None:
                fp_count += 1

    covered_targets = [
        *covered_raw_ids,
        *[target_ids[i] for i in range(n_targets) if i in covered_idx_set],
    ]
    omitted_targets = [
        *omitted_raw_ids,
        *[target_ids[i] for i in range(n_targets) if i not in covered_idx_set],
    ]

    return CompiledStashRegex(
        purpose=purpose,
        regex=final_regex,
        char_length=len(final_regex),
        max_chars=max_chars,
        within_client_limit=len(final_regex) <= max_chars,
        negated=negate,
        tokens=packed_tokens,
        covered_targets=covered_targets,
        omitted_targets=omitted_targets,
        false_negatives=fn_count,
        false_positives=fp_count,
        usage_note=usage_note,
    )
