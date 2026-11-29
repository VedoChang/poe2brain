# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from functools import cache
from typing import Any, Literal

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH

BuildLanguage = Literal["en", "zh"]

_FIELDS = {
    "class_name": "class",
    "ascendancy_name": "ascendancy",
    **dict.fromkeys(
        (
            "main_skill",
            "source_main_skill",
            "alternate_main_skill",
            "active_skill",
            "active_skill_name",
            "active_skill_label",
            "active_skills",
            "added_skills",
            "removed_skills",
            "active_gems",
            "support_gems",
            "current_supports",
            "added_supports",
            "removed_supports",
            "lineage_conflict_skill",
            "replaces_gem",
        ),
        "skill",
    ),
    **dict.fromkeys(
        (
            "keystones",
            "notables",
            "added_keystones",
            "removed_keystones",
            "added_notables",
            "removed_notables",
            "ascendancy_notables",
            "class_notables",
            "added_ascendancy_nodes",
            "removed_ascendancy_nodes",
        ),
        "passive",
    ),
}


@cache
def build_names_zh() -> dict[str, dict[str, str]]:
    path = BUNDLED_DATA_DIR / f"build_names_zh_{POE2_PATCH}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def canonical_chinese_names() -> dict[str, str]:
    candidates: dict[str, set[str]] = {}
    for names in build_names_zh().values():
        for en, zh in names.items():
            candidates.setdefault(zh, set()).add(en)
    return {zh: next(iter(terms)) for zh, terms in candidates.items() if len(terms) == 1}


def chinese_build_report(report: dict[str, Any], *, display: bool = False) -> dict[str, Any]:
    """Supply the encountered game names to agents, or render them in terminal output."""
    glossary: dict[str, dict[str, str]] = {}
    names = build_names_zh()

    def visit(value: Any, category: str | None = None) -> Any:
        if isinstance(value, list):
            return [visit(item, category) for item in value]
        if isinstance(value, dict):
            name_category = None
            if "node_id" in value:
                name_category = "passive"
            elif "gem_id" in value:
                name_category = "skill"
            return {
                key: (
                    {index: visit(skill, "skill") for index, skill in item.items()}
                    if key == "skill_groups" and isinstance(item, dict)
                    else visit(item, name_category if key == "name" else _FIELDS.get(key))
                )
                for key, item in value.items()
            }
        if category and isinstance(value, str) and value in names[category]:
            translated = names[category][value]
            glossary.setdefault(category, {})[value] = translated
            return translated
        return value

    translated = visit(report)
    return translated if display else {**report, "names_zh": glossary}
