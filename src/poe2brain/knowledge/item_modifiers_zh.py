# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
from functools import cache

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH
from poe2brain.knowledge.zh_aliases import contains_cjk


@cache
def _templates() -> dict[str, str]:
    path = BUNDLED_DATA_DIR / f"item_modifiers_zh_{POE2_PATCH}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_item_modifier(line: str) -> str:
    """Translate only whole, unambiguous trade stat templates, preserving the roll and PoB tags."""
    if not contains_cjk(line):
        return line
    tags = re.match(r"(?:\{[^}\n]+\})*", line)[0]
    text = line[len(tags) :].strip()
    templates = _templates()
    if text in templates:
        return tags + templates[text]
    matches = set()
    for roll in re.finditer(r"[+-]?\d+(?:\.\d+)?", text):
        for start in {roll.start(), roll.start() + int(roll[0].startswith("+"))}:
            template = templates.get(text[:start] + "#" + text[roll.end() :])
            if template:
                value = text[start : roll.end()]
                if "+#" in template and value.startswith(("+", "-")):
                    matches.add(template.replace("+#", value))
                else:
                    matches.add(template.replace("#", value))
    return tags + matches.pop() if len(matches) == 1 else line
