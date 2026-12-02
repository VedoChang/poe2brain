# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Backward-compatible facade for CN character import (`wegame` & `poe2db_export`)."""

from __future__ import annotations

from poe2brain.i18n.catalog import decode_icon_asset_path as _decode_icon_asset_path
from poe2brain.i18n.slang import (
    JEWEL_BASE_ZH_TO_EN as _JEWEL_BASE_ZH_TO_EN,
)
from poe2brain.i18n.slang import (
    MAINLAND_UNIQUE_NAMES as _MAINLAND_UNIQUE_NAMES,
)
from poe2brain.i18n.slang import (
    UNIQUE_ICON_LEAF_MAP as _UNIQUE_ICON_LEAF_MAP,
)
from poe2brain.pob.poe2db_export import (
    _reconcile_equipment,
    cn_export_name,
    cn_export_url,
    normalize_export_item_modifiers,
    read_cn_export_code,
    unverified_item_resistances,
)
from poe2brain.pob.wegame import (
    JEWEL_SLOTS_0_5,
    WEGAME_POE2_API_BASE,
    fetch_wegame_bundle,
    wegame_bundle_to_pob2_code,
    wegame_bundle_to_pob2_xml,
    wegame_share_code,
)

__all__ = [
    "JEWEL_SLOTS_0_5",
    "WEGAME_POE2_API_BASE",
    "_JEWEL_BASE_ZH_TO_EN",
    "_MAINLAND_UNIQUE_NAMES",
    "_UNIQUE_ICON_LEAF_MAP",
    "_decode_icon_asset_path",
    "_reconcile_equipment",
    "cn_export_name",
    "cn_export_url",
    "fetch_wegame_bundle",
    "normalize_export_item_modifiers",
    "read_cn_export_code",
    "unverified_item_resistances",
    "wegame_bundle_to_pob2_code",
    "wegame_bundle_to_pob2_xml",
    "wegame_share_code",
]
