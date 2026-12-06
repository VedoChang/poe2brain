# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Token-budget output shaping: dot-path projection, compact pruning, export, and spill guard."""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from poe2brain.config import get_cache_dir

ENV_MAX_JSON_BYTES = "POE2BRAIN_MAX_JSON_BYTES"
DEFAULT_SPILL_PREVIEW_ITEMS = 5


@dataclass(frozen=True, slots=True)
class OutputControls:
    compact: bool = False
    fields: tuple[str, ...] = ()
    json_out: Path | None = None
    max_bytes: int | None = None
    full: bool = False


_DEFAULT_CONTROLS = OutputControls()
_CURRENT_CONTROLS: contextvars.ContextVar[OutputControls | None] = contextvars.ContextVar(
    "poe2brain_output_controls", default=None
)


def get_output_controls() -> OutputControls:
    return _CURRENT_CONTROLS.get() or _DEFAULT_CONTROLS


def set_output_controls(controls: OutputControls) -> contextvars.Token[OutputControls | None]:
    return _CURRENT_CONTROLS.set(controls)


def reset_output_controls(token: contextvars.Token[OutputControls | None]) -> None:
    _CURRENT_CONTROLS.reset(token)


def parse_fields_spec(raw: str | Sequence[str] | None) -> tuple[str, ...]:
    if raw is None:
        return ()
    items = [raw] if isinstance(raw, str) else list(raw)
    out: list[str] = []
    seen: set[str] = set()
    for chunk in items:
        for part in str(chunk).split(","):
            clean = part.strip().strip(".")
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)
    return tuple(out)


def resolve_effective_max_bytes(controls: OutputControls) -> int | None:
    if controls.full:
        return None
    if controls.max_bytes is not None:
        return controls.max_bytes if controls.max_bytes > 0 else None
    raw_env = os.environ.get(ENV_MAX_JSON_BYTES, "").strip()
    if not raw_env:
        return None
    try:
        parsed = int(raw_env)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def _lookup_mapping_key(node: Mapping[Any, Any], key: str) -> tuple[bool, Any]:
    if key in node:
        return True, node[key]
    for raw_k, val in node.items():
        if str(raw_k) == key:
            return True, val
    return False, None


def _project_node(node: Any, paths: Sequence[tuple[str, ...]]) -> tuple[bool, Any]:
    if any(not p for p in paths):
        return True, node

    if isinstance(node, Mapping):
        grouped: dict[str, list[tuple[str, ...]]] = {}
        for head, *tail in paths:
            grouped.setdefault(head, []).append(tuple(tail))
        out: dict[str, Any] = {}
        any_hit = False
        for key, sub_paths in grouped.items():
            found, child = _lookup_mapping_key(node, key)
            if not found:
                continue
            hit, proj_child = _project_node(child, sub_paths)
            if hit:
                out[key] = proj_child
                any_hit = True
        return any_hit, out

    if isinstance(node, list):
        if not node:
            return True, []
        out_list: list[Any] = []
        any_hit = False
        for elem in node:
            hit, proj_elem = _project_node(elem, paths)
            if hit:
                any_hit = True
                out_list.append(proj_elem)
        return any_hit, out_list

    return False, None


def project_fields(data: Any, fields: Sequence[str]) -> Any:
    """Return a slim view containing only the requested dot-separated paths."""
    spec = parse_fields_spec(fields)
    if not spec:
        return data

    paths = [tuple(p for p in path.split(".") if p) for path in spec]
    paths = [p for p in paths if p]
    if not paths:
        return data

    if isinstance(data, list):
        return [project_fields(item, spec) for item in data]
    if not isinstance(data, Mapping):
        return data

    _, projected = _project_node(data, paths)
    return projected


def compact_prune(data: Any, *, _depth: int = 0) -> Any:
    """Recursively prune null/empty noise inside nested containers while keeping top-level keys."""
    if isinstance(data, Mapping):
        out: dict[str, Any] = {}
        for k, v in data.items():
            cleaned = compact_prune(v, _depth=_depth + 1)
            if _depth > 0 and cleaned in (None, "", [], {}):
                continue
            out[str(k)] = cleaned
        return out
    if isinstance(data, list):
        pruned_items = [compact_prune(item, _depth=_depth + 1) for item in data]
        return [item for item in pruned_items if item not in (None, "", {}, [])]
    return data


def _summarize_schema(data: Any) -> dict[str, str]:
    if not isinstance(data, Mapping):
        if isinstance(data, list):
            return {"_root": f"list[{len(data)}]"}
        return {"_root": type(data).__name__}
    summary: dict[str, str] = {}
    for k, v in data.items():
        if isinstance(v, list):
            summary[str(k)] = f"list[{len(v)}]"
        elif isinstance(v, Mapping):
            summary[str(k)] = f"dict({len(v)} keys)"
        elif isinstance(v, str) and len(v) > 80:
            summary[str(k)] = f"str({len(v)} chars)"
        else:
            summary[str(k)] = type(v).__name__
    return summary


def _build_preview(
    data: Any,
    *,
    max_items: int = DEFAULT_SPILL_PREVIEW_ITEMS,
    max_keys: int = 12,
    max_sub_keys: int = 8,
    max_str: int = 160,
) -> Any:
    if isinstance(data, Mapping):
        preview: dict[str, Any] = {}
        for idx, (k, v) in enumerate(data.items()):
            if idx >= max_keys:
                preview["_omitted_keys"] = len(data) - max_keys
                break
            if isinstance(v, list):
                preview[str(k)] = {
                    "count": len(v),
                    "head": [_trim_scalar(x, max_str=max_str) for x in v[:max_items]],
                }
            elif isinstance(v, Mapping):
                preview[str(k)] = {
                    str(sub_k): _trim_scalar(sub_v, max_str=max_str)
                    for sub_k, sub_v in list(v.items())[:max_sub_keys]
                }
            else:
                preview[str(k)] = _trim_scalar(v, max_str=max_str)
        return preview
    if isinstance(data, list):
        return {
            "count": len(data),
            "head": [_trim_scalar(x, max_str=max_str) for x in data[:max_items]],
        }
    return _trim_scalar(data, max_str=max_str)


def _trim_scalar(val: Any, *, max_str: int = 160, max_dict_keys: int = 6) -> Any:
    if isinstance(val, str) and len(val) > max_str:
        return val[: max(1, max_str - 3)] + "..."
    if isinstance(val, list):
        return f"<list[{len(val)}]>"
    if isinstance(val, Mapping):
        return {
            str(k): _trim_scalar(v, max_str=max_str, max_dict_keys=max_dict_keys)
            for k, v in list(val.items())[:max_dict_keys]
            if not isinstance(v, (list, Mapping))
        }
    return val


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(text)
        tmp_name = tmp.name
    Path(tmp_name).replace(path)


def _write_spill_file(serialized: str) -> Path:
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]
    spill_path = get_cache_dir() / "spill" / f"poe2-{digest}.json"
    _atomic_write_text(spill_path, serialized)
    return spill_path


def _dump_json(payload: Any, *, compact: bool) -> str:
    if compact:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _fit_truncation_envelope(
    shaped: Any,
    spill_path: Path,
    byte_len: int,
    limit: int,
    *,
    compact: bool,
) -> tuple[dict[str, Any], str]:
    schema = _summarize_schema(shaped)
    top_keys = [k for k in schema if k != "_root"][:6]
    fields_hint = f"--fields {','.join(top_keys[:3])}" if top_keys else "--fields <k1,k2>"
    long_hint = (
        f"Output exceeded {limit} bytes ({byte_len} bytes written to full_output_path). "
        f"Narrow with {fields_hint}, --compact, --json-out <file>, or bypass with --full."
    )
    short_hint = f"Spilled {byte_len}B -> full_output_path. Use {fields_hint} or --full."

    def _check(env: dict[str, Any]) -> tuple[bool, str]:
        encoded = _dump_json(env, compact=compact)
        return len(encoded.encode("utf-8")) <= limit, encoded

    envelope: dict[str, Any] = {
        "truncated": True,
        "bytes": byte_len,
        "max_bytes": limit,
        "full_output_path": str(spill_path),
        "schema_summary": schema,
        "preview": _build_preview(shaped),
        "hint": long_hint,
    }
    fits, encoded = _check(envelope)
    if fits:
        return envelope, encoded

    # Stage 1: progressively shrink preview before dropping it.
    for p_items, p_keys, p_sub, p_str in (
        (2, 6, 4, 80),
        (1, 3, 2, 48),
    ):
        envelope["preview"] = _build_preview(
            shaped,
            max_items=p_items,
            max_keys=p_keys,
            max_sub_keys=p_sub,
            max_str=p_str,
        )
        fits, encoded = _check(envelope)
        if fits:
            return envelope, encoded

    # Stage 2: drop preview.
    envelope.pop("preview", None)
    fits, encoded = _check(envelope)
    if fits:
        return envelope, encoded

    # Stage 3: shorten hint.
    envelope["hint"] = short_hint
    fits, encoded = _check(envelope)
    if fits:
        return envelope, encoded

    # Stage 4: compact schema_summary while keeping top keys.
    schema_items = list(schema.items())
    if len(schema_items) > 1:
        for cap in (8, 4, 2, 1):
            if cap >= len(schema_items):
                continue
            trimmed = dict(schema_items[:cap])
            trimmed["_more"] = f"+{len(schema_items) - cap} keys"
            envelope["schema_summary"] = trimmed
            fits, encoded = _check(envelope)
            if fits:
                return envelope, encoded

    # Stage 5: drop hint, then retry full/trimmed schema_summary, then drop schema_summary.
    envelope.pop("hint", None)
    envelope["schema_summary"] = schema
    fits, encoded = _check(envelope)
    if fits:
        return envelope, encoded

    if len(schema_items) > 1:
        for cap in (8, 4, 2, 1):
            if cap >= len(schema_items):
                continue
            trimmed = dict(schema_items[:cap])
            trimmed["_more"] = f"+{len(schema_items) - cap} keys"
            envelope["schema_summary"] = trimmed
            fits, encoded = _check(envelope)
            if fits:
                return envelope, encoded

    envelope.pop("schema_summary", None)
    _, encoded = _check(envelope)
    return envelope, encoded


def _build_truncation_envelope(
    shaped: Any,
    serialized: str,
    byte_len: int,
    limit: int,
    *,
    compact: bool = False,
) -> dict[str, Any]:
    spill_path = _write_spill_file(serialized + "\n")
    envelope, _ = _fit_truncation_envelope(
        shaped,
        spill_path,
        byte_len,
        limit,
        compact=compact,
    )
    return envelope


def _upper_bound_json_bytes(node: Any, limit: int, *, _depth: int = 0) -> int:
    """Fast conservative upper bound on UTF-8 `json.dumps(..., indent=2)` byte size."""
    if node is None or isinstance(node, bool):
        return 5
    if isinstance(node, (int, float)):
        return 32
    if isinstance(node, str):
        return 6 * len(node) + 2
    if isinstance(node, (list, tuple)):
        if not node:
            return 2
        total = 4 + 2 * _depth
        per_item_pad = 4 + 2 * (_depth + 1)
        for item in node:
            total += per_item_pad + _upper_bound_json_bytes(item, limit, _depth=_depth + 1)
            if total > limit:
                return total
        return total
    if isinstance(node, dict):
        if not node:
            return 2
        total = 4 + 2 * _depth
        per_entry_pad = 6 + 2 * (_depth + 1)
        for k, v in node.items():
            k_str = k if isinstance(k, str) else str(k)
            total += (
                per_entry_pad
                + 6 * len(k_str)
                + 2
                + _upper_bound_json_bytes(v, limit, _depth=_depth + 1)
            )
            if total > limit:
                return total
        return total
    return limit + 1


def guard_mcp_payload(data: Any, max_bytes: int) -> Any:
    """Return `data` untouched when within `max_bytes`, or a truncation envelope dict if over."""
    if max_bytes <= 0 or not isinstance(data, (dict, list)):
        return data
    if _upper_bound_json_bytes(data, max_bytes) <= max_bytes:
        return data
    serialized = json.dumps(data, ensure_ascii=False, indent=2)
    byte_len = len(serialized.encode("utf-8"))
    if byte_len <= max_bytes:
        return data
    return _build_truncation_envelope(data, serialized, byte_len, max_bytes)


def serialize_json_payload(data: Any, controls: OutputControls | None = None) -> str:
    """Apply projection, compact pruning, file export, and max-bytes spill governance."""
    ctrl = controls if controls is not None else get_output_controls()
    shaped = data
    if ctrl.fields:
        shaped = project_fields(shaped, ctrl.fields)
    if ctrl.compact:
        shaped = compact_prune(shaped)

    if ctrl.compact:
        serialized = json.dumps(shaped, ensure_ascii=False, separators=(",", ":"))
    else:
        serialized = json.dumps(shaped, ensure_ascii=False, indent=2)

    byte_len = len(serialized.encode("utf-8"))

    if ctrl.json_out is not None:
        out_path = ctrl.json_out.expanduser()
        _atomic_write_text(out_path, serialized + "\n")
        envelope: dict[str, Any] = {
            "written_to": str(out_path.resolve()),
            "bytes": byte_len,
            "schema_summary": _summarize_schema(shaped),
        }
        return (
            json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
            if ctrl.compact
            else json.dumps(envelope, ensure_ascii=False, indent=2)
        )

    limit = resolve_effective_max_bytes(ctrl)
    if limit is not None and byte_len > limit:
        spill_path = _write_spill_file(serialized + "\n")
        _, encoded = _fit_truncation_envelope(
            shaped,
            spill_path,
            byte_len,
            limit,
            compact=ctrl.compact,
        )
        if not ctrl.compact and len(encoded.encode("utf-8")) > limit:
            _, encoded = _fit_truncation_envelope(
                shaped,
                spill_path,
                byte_len,
                limit,
                compact=True,
            )
        return encoded

    return serialized
