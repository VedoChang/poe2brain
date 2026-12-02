# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Backward-compatible facade re-exporting `poe2brain.i18n` localization APIs."""

from __future__ import annotations

from poe2brain.i18n.catalog import build_names_zh, canonical_chinese_names
from poe2brain.i18n.modifiers import (
    _CN_CLIENT_MOD_PATTERNS,
    canonical_item_modifier,
    contains_cjk,
    normalize_multiline_modifiers,
    normalize_zh_item_clipboard,
    strip_inline_markup,
)
from poe2brain.i18n.resolver import (
    BuildLanguage,
    SocketedItemTextRequired,
    chinese_build_report,
    format_audit_zh,
    require_text_for_socket_query,
    resolve_entity,
    resolve_fuzzy_zh_candidates,
    translate_text,
    translate_zh_query,
)
from poe2brain.i18n.slang import (
    SORTED_ZH_TERMS as _SORTED_ZH_TERMS,
)
from poe2brain.i18n.slang import (
    ZH_ITEM_CLASS_MAP as _ZH_ITEM_CLASS_MAP,
)
from poe2brain.i18n.slang import (
    ZH_RARITY_MAP as _ZH_RARITY_MAP,
)
from poe2brain.i18n.slang import (
    ZH_TO_EN_ALIASES,
)

normalize_query = translate_zh_query
localize_build_report = chinese_build_report

__all__ = [
    "BuildLanguage",
    "SocketedItemTextRequired",
    "ZH_TO_EN_ALIASES",
    "_CN_CLIENT_MOD_PATTERNS",
    "_SORTED_ZH_TERMS",
    "_ZH_ITEM_CLASS_MAP",
    "_ZH_RARITY_MAP",
    "build_names_zh",
    "canonical_chinese_names",
    "canonical_item_modifier",
    "chinese_build_report",
    "contains_cjk",
    "format_audit_zh",
    "localize_build_report",
    "normalize_multiline_modifiers",
    "normalize_query",
    "normalize_zh_item_clipboard",
    "require_text_for_socket_query",
    "resolve_entity",
    "resolve_fuzzy_zh_candidates",
    "strip_inline_markup",
    "translate_text",
    "translate_zh_query",
]
