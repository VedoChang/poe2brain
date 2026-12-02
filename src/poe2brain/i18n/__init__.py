# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unified PoE2 localization catalog, entity resolver, modifier normalizer, and slang tables."""

from __future__ import annotations

from poe2brain.i18n.catalog import (
    LocaleCatalog,
    build_names_zh,
    canonical_chinese_names,
    decode_icon_asset_path,
    get_locale_catalog,
    load_locale_catalog,
)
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
    CanonicalLocale,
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
    JEWEL_BASE_ZH_TO_EN,
    KEYWORD_BASE_FALLBACKS,
    MAINLAND_UNIQUE_NAMES,
    SLOT_BASE_FALLBACKS,
    SORTED_ZH_TERMS,
    UNIQUE_ICON_LEAF_MAP,
    ZH_ITEM_CLASS_MAP,
    ZH_RARITY_MAP,
    ZH_TO_EN_ALIASES,
)

__all__ = [
    "BuildLanguage",
    "CanonicalLocale",
    "JEWEL_BASE_ZH_TO_EN",
    "KEYWORD_BASE_FALLBACKS",
    "LocaleCatalog",
    "MAINLAND_UNIQUE_NAMES",
    "SLOT_BASE_FALLBACKS",
    "SORTED_ZH_TERMS",
    "SocketedItemTextRequired",
    "UNIQUE_ICON_LEAF_MAP",
    "ZH_ITEM_CLASS_MAP",
    "ZH_RARITY_MAP",
    "ZH_TO_EN_ALIASES",
    "_CN_CLIENT_MOD_PATTERNS",
    "build_names_zh",
    "canonical_chinese_names",
    "canonical_item_modifier",
    "chinese_build_report",
    "contains_cjk",
    "decode_icon_asset_path",
    "format_audit_zh",
    "get_locale_catalog",
    "load_locale_catalog",
    "normalize_multiline_modifiers",
    "normalize_zh_item_clipboard",
    "require_text_for_socket_query",
    "resolve_entity",
    "resolve_fuzzy_zh_candidates",
    "strip_inline_markup",
    "translate_text",
    "translate_zh_query",
]
