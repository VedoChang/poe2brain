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


def _project_path(node: Any, parts: Sequence[str]) -> tuple[bool, Any]:
    if not parts:
        return True, node
    head, *tail = parts
    if isinstance(node, Mapping):
        if head not in node:
            return False, None
        return _project_path(node[head], tail)
    if isinstance(node, list):
        projected: list[Any] = []
        any_hit = False
        for item in node:
            hit, val = _project_path(item, parts)
            if hit:
                any_hit = True
                projected.append(val)
        return any_hit, projected
    return False, None


def _insert_projected(target: Any, parts: Sequence[str], value: Any) -> Any:
    if not parts:
        return value
    head, *tail = parts
    if isinstance(value, list) and tail and isinstance(target, list):
        # Align projected list-of-dicts element-by-element.
        while len(target) < len(value):
            target.append({})
        for idx, item_val in enumerate(value):
            target[idx] = _insert_projected(target[idx], parts, item_val)
        return target
    if not isinstance(target, dict):
        target = {}
    if not tail:
        target[head] = value
        return target
    if isinstance(value, list) and all(isinstance(v, (dict, list)) or v is None for v in value):
        existing_list = target.get(head)
        if not isinstance(existing_list, list):
            existing_list = [{} for _ in range(len(value))]
            target[head] = existing_list
        while len(existing_list) < len(value):
            existing_list.append({})
        for idx, item_val in enumerate(value):
            existing_list[idx] = _insert_projected(existing_list[idx], tail, item_val)
        return target
    existing = target.get(head)
    target[head] = _insert_projected(existing if isinstance(existing, dict) else {}, tail, value)
    return target


def project_fields(data: Any, fields: Sequence[str]) -> Any:
    """Return a slim view containing only the requested dot-separated paths."""
    spec = parse_fields_spec(fields)
    if not spec:
        return data

    if isinstance(data, list):
        return [project_fields(item, spec) for item in data]
    if not isinstance(data, Mapping):
        return data

    result: dict[str, Any] = {}
    for path in spec:
        parts = [p for p in path.split(".") if p]
        if not parts:
            continue
        if len(parts) == 1:
            key = parts[0]
            if key in data:
                result[key] = data[key]
            continue
        head = parts[0]
        if head not in data:
            continue
        root_val = data[head]
        if isinstance(root_val, list):
            existing_list = result.get(head)
            if not isinstance(existing_list, list):
                existing_list = [{} for _ in range(len(root_val))]
                result[head] = existing_list
            for idx, elem in enumerate(root_val):
                hit, val = _project_path(elem, parts[1:])
                if hit:
                    existing_list[idx] = _insert_projected(existing_list[idx], parts[1:], val)
        else:
            hit, val = _project_path(root_val, parts[1:])
            if hit:
                result = _insert_projected(result, parts, val)
    return result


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


def _build_preview(data: Any, *, max_items: int = DEFAULT_SPILL_PREVIEW_ITEMS) -> Any:
    if isinstance(data, Mapping):
        preview: dict[str, Any] = {}
        for idx, (k, v) in enumerate(data.items()):
            if idx >= 12:
                preview["_omitted_keys"] = len(data) - 12
                break
            if isinstance(v, list):
                preview[str(k)] = {
                    "count": len(v),
                    "head": [_trim_scalar(x) for x in v[:max_items]],
                }
            elif isinstance(v, Mapping):
                preview[str(k)] = {
                    sub_k: _trim_scalar(sub_v) for sub_k, sub_v in list(v.items())[:8]
                }
            else:
                preview[str(k)] = _trim_scalar(v)
        return preview
    if isinstance(data, list):
        return {
            "count": len(data),
            "head": [_trim_scalar(x) for x in data[:max_items]],
        }
    return _trim_scalar(data)


def _trim_scalar(val: Any) -> Any:
    if isinstance(val, str) and len(val) > 160:
        return val[:157] + "..."
    if isinstance(val, list):
        return f"<list[{len(val)}]>"
    if isinstance(val, Mapping):
        keys = [str(k) for k in list(val.keys())[:6]]
        return {k: _trim_scalar(val[k]) for k in keys if not isinstance(val[k], (list, Mapping))}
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
        schema = _summarize_schema(shaped)
        top_keys = [k for k in schema if k != "_root"][:6]
        fields_hint = f"--fields {','.join(top_keys[:3])}" if top_keys else "--fields <k1,k2>"
        trunc_envelope: dict[str, Any] = {
            "truncated": True,
            "bytes": byte_len,
            "max_bytes": limit,
            "full_output_path": str(spill_path),
            "schema_summary": schema,
            "preview": _build_preview(shaped),
            "hint": (
                f"Output exceeded {limit} bytes ({byte_len} bytes written to full_output_path). "
                f"Narrow with {fields_hint}, --compact, --json-out <file>, or bypass with --full."
            ),
        }
        return (
            json.dumps(trunc_envelope, ensure_ascii=False, separators=(",", ":"))
            if ctrl.compact
            else json.dumps(trunc_envelope, ensure_ascii=False, indent=2)
        )

    return serialized
