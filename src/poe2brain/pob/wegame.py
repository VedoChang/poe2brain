# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""WeGame PoE2 Helper share client and `<PathOfBuilding2>` XML converter."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import zlib
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr as xml_quoteattr

import httpx

from poe2brain.config import CN_IMPORT_HELP, USER_AGENT, get_cache_dir
from poe2brain.http import Poe2HttpClient
from poe2brain.i18n import (
    JEWEL_BASE_ZH_TO_EN,
    KEYWORD_BASE_FALLBACKS,
    SLOT_BASE_FALLBACKS,
    UNIQUE_ICON_LEAF_MAP,
    ZH_TO_EN_ALIASES,
    LocaleCatalog,
    canonical_item_modifier,
    contains_cjk,
    decode_icon_asset_path,
    get_locale_catalog,
    strip_inline_markup,
)

WEGAME_POE2_API_BASE = "https://www.wegame.com.cn/api/v1/wegame.pallas.poe2.Profile"
_WEGAME_SHARE_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?wegame\.com\.cn/helper/poe2/(?:\?[^#]*)?#/share/([A-Za-z0-9_%~.=+-]+)",
    re.IGNORECASE,
)

# Exact PoE2 0.5.5 TreeData/0_5 `jewelSlots` array (indices 0..30 -> passive tree nodeId).
JEWEL_SLOTS_0_5: tuple[int, ...] = (
    26725,
    36634,
    33989,
    41263,
    60735,
    61834,
    31683,
    28475,
    6230,
    48768,
    34483,
    7960,
    46882,
    55190,
    61419,
    2491,
    54127,
    32763,
    26196,
    33631,
    21984,
    59740,
    63132,
    36044,
    17788,
    62152,
    26178,
    23960,
    39087,
    3367,
    11184,
)

# PoB2 0.5.5 class metadata: className -> (treeClassIndex 0..7, internalId)
_POE2_CLASSES: dict[str, tuple[int, int]] = {
    "Ranger": (0, 2),
    "Huntress": (1, 8),
    "Warrior": (2, 6),
    "Mercenary": (3, 9),
    "Druid": (4, 11),
    "Witch": (5, 1),
    "Sorceress": (6, 7),
    "Monk": (7, 10),
}

# PoB2 0.5.5 ascendancy metadata: ascendancyName -> (baseClass, ascendClassId, internalId)
_POE2_ASCENDANCIES: dict[str, tuple[str, int, str]] = {
    "Deadeye": ("Ranger", 1, "Ranger1"),
    "Pathfinder": ("Ranger", 2, "Ranger3"),
    "Amazon": ("Huntress", 1, "Huntress1"),
    "Spirit Walker": ("Huntress", 2, "Huntress2"),
    "Ritualist": ("Huntress", 3, "Huntress3"),
    "Titan": ("Warrior", 1, "Warrior1"),
    "Warbringer": ("Warrior", 2, "Warrior2"),
    "Smith of Kitava": ("Warrior", 3, "Warrior3"),
    "Tactician": ("Mercenary", 1, "Mercenary1"),
    "Witchhunter": ("Mercenary", 2, "Mercenary2"),
    "Gemling Legionnaire": ("Mercenary", 3, "Mercenary3"),
    "Oracle": ("Druid", 1, "Druid1"),
    "Shaman": ("Druid", 2, "Druid2"),
    "Infernalist": ("Witch", 1, "Witch1"),
    "Blood Mage": ("Witch", 2, "Witch2"),
    "Lich": ("Witch", 3, "Witch3"),
    "Abyssal Lich": ("Witch", 4, "Witch3b"),
    "Stormweaver": ("Sorceress", 1, "Sorceress1"),
    "Chronomancer": ("Sorceress", 2, "Sorceress2"),
    "Disciple of Varashta": ("Sorceress", 3, "Sorceress3"),
    "Martial Artist": ("Monk", 1, "Monk1"),
    "Invoker": ("Monk", 2, "Monk2"),
    "Acolyte of Chayula": ("Monk", 3, "Monk3"),
}


def wegame_share_code(url_or_code: str) -> str | None:
    """Extract a validated public share token from a WeGame PoE2 Helper share URL."""
    raw = (url_or_code or "").strip()
    match = _WEGAME_SHARE_RE.match(raw)
    if not match:
        return None
    token = unquote(match.group(1).split("?", 1)[0].split("&", 1)[0]).strip()
    if re.fullmatch(r"[A-Za-z0-9_=-]{16,256}", token):
        return token
    return None


def _wegame_cache_path(share_code: str) -> Any:
    digest = hashlib.sha256(share_code.encode("utf-8")).hexdigest()[:20]
    return get_cache_dir() / "http" / f"wegame_poe2_share_{digest}.json"


def _post_wegame_json(
    http: Poe2HttpClient,
    endpoint: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    resp = http.sync_client.post(
        f"{WEGAME_POE2_API_BASE}/{endpoint}",
        json=dict(payload),
        headers={
            "Content-Type": "application/json",
            "Origin": "https://www.wegame.com.cn",
            "Referer": "https://www.wegame.com.cn/helper/poe2/",
            "User-Agent": USER_AGENT,
        },
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected WeGame {endpoint} payload.")
    res = data.get("result")
    if isinstance(res, dict) and res.get("error_code") not in (None, 0):
        msg = res.get("error_message") or res.get("error_code")
        raise ValueError(f"WeGame 角色分享链接已失效或不可读 ({endpoint}: {msg})。{CN_IMPORT_HELP}")
    return data


def fetch_wegame_bundle(
    share_code_or_url: str,
    *,
    http_client: Poe2HttpClient | None = None,
    force_refresh: bool = False,
    ttl_seconds: int = 600,
) -> dict[str, Any]:
    """Fetch public read-only WeGame PoE2 Helper character share payloads (zero cookies/auth)."""
    share_code = wegame_share_code(share_code_or_url) or (
        share_code_or_url.strip()
        if re.fullmatch(r"[A-Za-z0-9_=-]{16,256}", share_code_or_url.strip())
        else None
    )
    if not share_code:
        raise ValueError(CN_IMPORT_HELP)

    cache_file = _wegame_cache_path(share_code)
    if not force_refresh and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if time.time() - float(cached.get("fetched_at") or 0) <= ttl_seconds:
                return dict(cached["bundle"])
        except (OSError, ValueError, KeyError, TypeError):
            cache_file.unlink(missing_ok=True)

    owns_client = http_client is None
    http = http_client or Poe2HttpClient()
    try:
        base_req: dict[str, Any] = {
            "share_code": share_code,
            "area": 0,
            "from_src": "poe2_helper",
        }
        role_info = _post_wegame_json(http, "GetRoleInfo", base_req)
        role_id = (
            (role_info.get("role") or {}) if isinstance(role_info.get("role"), dict) else {}
        ).get("role_id")
        if not role_id:
            raise ValueError(f"WeGame 分享链接未返回有效角色信息。{CN_IMPORT_HELP}")

        detail_req = {**base_req, "role_id": role_id}
        talent_tree = _post_wegame_json(http, "GetTalentTree", detail_req)
        equipments = _post_wegame_json(http, "GetEquipments", detail_req)
        skills = _post_wegame_json(http, "GetSkills", detail_req)
        try:
            jewels = _post_wegame_json(http, "GetJewels", detail_req)
        except (httpx.HTTPError, ValueError):
            jewels = {}
        try:
            role_profile = _post_wegame_json(http, "GetRoleProfile", detail_req)
        except (httpx.HTTPError, ValueError):
            role_profile = {}

        bundle: dict[str, Any] = {
            "shareCode": share_code,
            "roleInfo": role_info,
            "roleProfile": role_profile,
            "talentTree": talent_tree,
            "equipments": equipments,
            "skills": skills,
            "jewels": jewels,
        }
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps({"fetched_at": time.time(), "bundle": bundle}, ensure_ascii=False),
            encoding="utf-8",
        )
        return bundle
    finally:
        if owns_client:
            http.close()


def _fallback_base_for_slot(raw_eq: Mapping[str, Any], raw_base_zh: str) -> str:
    prop_txt = " ".join(
        strip_inline_markup(str(p.get("name") or ""))
        for p in (raw_eq.get("properties") or [])
        if isinstance(p, dict)
    )
    combined = f"{raw_base_zh} {prop_txt}"
    for keywords, base_en in KEYWORD_BASE_FALLBACKS:
        if any(kw in combined for kw in keywords):
            return base_en
    inv = str(raw_eq.get("inventoryId") or "")
    return SLOT_BASE_FALLBACKS.get(inv) or raw_base_zh or "Gold Ring"


def _resolve_class_and_ascendancy(raw_class: str, catalog: LocaleCatalog) -> tuple[str, str]:
    cleaned = strip_inline_markup(raw_class).strip()
    if not cleaned:
        return "Witch", ""
    en_candidate = ZH_TO_EN_ALIASES.get(cleaned) or cleaned
    norm = re.sub(r"[\s_-]+", "", en_candidate).lower()
    for cls_name in _POE2_CLASSES:
        if re.sub(r"[\s_-]+", "", cls_name).lower() == norm:
            return cls_name, ""
    for asc_name, (base_cls, _, _) in _POE2_ASCENDANCIES.items():
        if re.sub(r"[\s_-]+", "", asc_name).lower() == norm:
            return base_cls, asc_name
    for cat, target_is_asc in (("ascendancy", True), ("class", False)):
        for en_nm, zh_nm in catalog.build_names.get(cat, {}).items():
            if zh_nm == cleaned:
                if target_is_asc and en_nm in _POE2_ASCENDANCIES:
                    return _POE2_ASCENDANCIES[en_nm][0], en_nm
                if not target_is_asc and en_nm in _POE2_CLASSES:
                    return en_nm, ""
    return "Witch", ""


def _resolve_equipment_identity(
    raw_eq: Mapping[str, Any],
    catalog: LocaleCatalog,
) -> tuple[str, str, str]:
    """Return `(rarity_upper, english_or_display_title, canonical_english_base)`."""
    raw_name_zh = strip_inline_markup(str(raw_eq.get("name") or "")).strip()
    raw_base_zh = strip_inline_markup(
        str(raw_eq.get("baseType") or raw_eq.get("typeLine") or "")
    ).strip()
    frame_type = int(raw_eq.get("frameType") or 0)
    frame_id = str(raw_eq.get("frameTypeId") or raw_eq.get("rarity") or "").lower()
    ilvl = int(raw_eq.get("ilvl") or 82)
    f_path, leaf = decode_icon_asset_path(str(raw_eq.get("icon") or ""))

    runemaster_prefix = raw_base_zh.startswith("符文师匠")
    runeforged_prefix = (
        not runemaster_prefix and raw_base_zh.startswith("符文") and raw_base_zh not in {"符文之叉"}
    )
    stripped_zh_base = (
        raw_base_zh.removeprefix("符文师匠")
        if runemaster_prefix
        else (raw_base_zh.removeprefix("符文") if runeforged_prefix else raw_base_zh)
    )

    is_unique = (
        frame_type in {3, 9, 14}
        or frame_id in {"unique", "relic", "foil"}
        or bool(f_path and "/Uniques/" in f_path)
        or raw_name_zh in catalog.zh_to_unique
    )

    def _apply_runic_variant(base_en: str) -> str:
        if runemaster_prefix and f"Runemastered {base_en}" in catalog.all_bases:
            return f"Runemastered {base_en}"
        if runeforged_prefix and f"Runeforged {base_en}" in catalog.all_bases:
            return f"Runeforged {base_en}"
        return base_en

    if is_unique:
        en_unique = (
            catalog.zh_to_unique.get(raw_name_zh)
            or ZH_TO_EN_ALIASES.get(raw_name_zh)
            or (UNIQUE_ICON_LEAF_MAP.get(leaf.lower()) if leaf else None)
        )
        if not en_unique and leaf:
            hit = catalog.uniques_by_slug.get(re.sub(r"[^a-z0-9]", "", leaf.lower()))
            if hit:
                en_unique = hit[0]
        if en_unique and en_unique in catalog.uniques_by_name:
            base_en = _apply_runic_variant(catalog.uniques_by_name[en_unique])
            return "UNIQUE", en_unique, base_en

    base_en: str | None = (
        catalog.zh_to_base.get(raw_base_zh)
        or catalog.zh_to_base.get(stripped_zh_base)
        or (
            alias_base
            if (
                alias_base := (
                    ZH_TO_EN_ALIASES.get(raw_base_zh) or ZH_TO_EN_ALIASES.get(stripped_zh_base)
                )
            )
            and (alias_base in catalog.all_bases or alias_base == "Fists of Stone")
            else None
        )
    )
    if base_en:
        base_en = _apply_runic_variant(base_en)
    elif f_path and f_path in catalog.dds_to_bases:
        candidates: list[tuple[str, int]] = catalog.dds_to_bases[f_path]
        if runemaster_prefix:
            pref = [c for c in candidates if c[0].startswith("Runemastered ")]
        elif runeforged_prefix:
            pref = [c for c in candidates if c[0].startswith("Runeforged ")]
        else:
            pref = [c for c in candidates if not c[0].startswith(("Runemastered ", "Runeforged "))]
        pool = pref or candidates
        eligible = [c for c in pool if c[1] <= max(1, ilvl)] or pool
        eligible.sort(key=lambda item: item[1], reverse=True)
        base_en = eligible[0][0]

    if not base_en:
        base_en = _fallback_base_for_slot(raw_eq, raw_base_zh)

    if is_unique:
        rarity = "UNIQUE"
    elif frame_type in {2, 13} or frame_id == "rare":
        rarity = "RARE"
    elif frame_type == 1 or frame_id == "magic":
        rarity = "MAGIC"
    else:
        rarity = "NORMAL"

    title = raw_name_zh or base_en
    return rarity, title, base_en


def _extract_mod_lines(entries: Any, *, prefix_tag: str = "") -> list[str]:
    if not isinstance(entries, list):
        return []
    out: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            raw = entry
            flags: Mapping[str, Any] = {}
        elif isinstance(entry, Mapping):
            raw = str(entry.get("description") or "")
            flags = entry.get("flags") if isinstance(entry.get("flags"), Mapping) else {}
        else:
            continue
        if not raw.strip():
            continue
        dyn_tag = prefix_tag
        if not dyn_tag:
            if flags.get("fractured"):
                dyn_tag = "{fractured}"
            elif flags.get("desecrated"):
                dyn_tag = "{desecrated}"
            elif flags.get("crafted"):
                dyn_tag = "{crafted}"
        translated = canonical_item_modifier(raw.strip())
        for sub in translated.splitlines():
            clean_sub = sub.strip()
            if clean_sub:
                out.append(
                    f"{dyn_tag}{clean_sub}"
                    if dyn_tag and not clean_sub.startswith("{")
                    else clean_sub
                )
    return out


def _is_socketed_jewel(si: Mapping[str, Any]) -> bool:
    base = strip_inline_markup(
        str(si.get("baseType") or si.get("typeLine") or si.get("name") or "")
    )
    if base in JEWEL_BASE_ZH_TO_EN or base in {"Diamond", "Emerald", "Ruby", "Sapphire"}:
        return True
    props = " ".join(
        strip_inline_markup(str(p.get("name") or ""))
        for p in (si.get("properties") or [])
        if isinstance(p, dict)
    )
    return "珠宝" in base or "Jewel" in base or "珠宝" in props or "Jewel" in props


def _is_granted_skill_socket(si: Mapping[str, Any], catalog: LocaleCatalog | None = None) -> bool:
    if si.get("explicitMods") or si.get("implicitMods"):
        return False
    base = strip_inline_markup(
        str(si.get("baseType") or si.get("typeLine") or si.get("name") or "")
    ).strip()
    if catalog is not None:
        if (
            base in catalog.zh_to_augment
            or base in catalog.augment_names
            or ZH_TO_EN_ALIASES.get(base) in catalog.augment_names
        ):
            return False
        aug_f_path, _ = decode_icon_asset_path(str(si.get("icon") or ""))
        if aug_f_path and aug_f_path in catalog.dds_to_augment:
            return False
    if re.search(
        r"Rune|Idol|Soul Core|符文|神像|雕像|魔像|灵核|灵魂核心|灵魂之核", base, re.IGNORECASE
    ):
        return False
    return not _is_socketed_jewel(si)


def _parse_wegame_granted_skills(
    raw_eq: Mapping[str, Any],
    catalog: LocaleCatalog,
) -> list[tuple[str, int | None, str]]:
    """Parse WeGame `grantedSkills` entries into `(en_skill_name, level, pob_implicit_line)`."""
    out: list[tuple[str, int | None, str]] = []
    for entry in raw_eq.get("grantedSkills") or []:
        if not isinstance(entry, Mapping):
            continue
        vals = entry.get("values")
        raw_val = (
            strip_inline_markup(str(vals[0][0])).strip()
            if isinstance(vals, list) and vals and vals[0]
            else ""
        )
        if not raw_val:
            continue
        lvl: int | None = None
        raw_skill = raw_val
        m_lvl = re.match(r"^(?:等级|Level)\s*(\d+)\s+(.+)$", raw_val, re.IGNORECASE)
        if m_lvl:
            lvl = int(m_lvl.group(1))
            raw_skill = m_lvl.group(2).strip()
        norm_zh = re.sub(r"(?<=[\u3400-\u9fff])([IVX]+)$", r" \1", raw_skill)
        en_skill = (
            catalog.gem_zh_to_en.get(norm_zh)
            or catalog.gem_zh_to_en.get(raw_skill)
            or ZH_TO_EN_ALIASES.get(norm_zh)
            or ZH_TO_EN_ALIASES.get(raw_skill)
            or (raw_skill if not contains_cjk(raw_skill) else None)
        )
        if not en_skill:
            continue
        en_skill = en_skill.removesuffix(" Support").strip()
        line = (
            f"Grants Skill: Level {lvl} {en_skill}"
            if lvl is not None
            else f"Grants Skill: {en_skill}"
        )
        out.append((en_skill, lvl, line))
    return out


def _extract_gem_level_quality_reservation(
    props: Any,
) -> tuple[int, int, int, int | None]:
    """Return `(base_level, corrupt_level, base_quality, spirit_flat)`."""
    eff_level = 20
    base_gem_level: int | None = None
    corrupt_level = 0
    support_level_bonus = 0
    eff_quality = 0
    support_quality_bonus = 0
    spirit_flat: int | None = None

    for prop in props or []:
        if not isinstance(prop, Mapping):
            continue
        pname = strip_inline_markup(str(prop.get("name") or "")).strip()
        vals = prop.get("values")
        val0 = (
            strip_inline_markup(str(vals[0][0]))
            if isinstance(vals, list) and vals and vals[0]
            else ""
        )
        if not val0:
            continue
        if pname in {"等级", "Level"}:
            m = re.search(r"\d+", val0)
            if m:
                eff_level = int(m.group(0))
        elif pname in {"品质", "Quality"}:
            m = re.search(r"\d+", val0)
            if m:
                eff_quality = int(m.group(0))
        elif (
            pname in {"保留", "额外保留", "Reservation", "Additional Reservation"}
            and ("精魂" in val0 or "Spirit" in val0)
            and "%" not in val0
        ):
            m_flat = re.search(r"\d+", val0)
            if m_flat:
                spirit_flat = int(m_flat.group(0))
        elif not pname:
            m_base = re.search(
                r"(?:技能石等级.*?(\d+)|(\d+)\s*Levels?\s*from\s*Gem)", val0, re.IGNORECASE
            )
            if m_base:
                base_gem_level = int(m_base.group(1) or m_base.group(2))
                continue
            m_cor = re.search(
                r"(?:由腐化\s*([+-]?\d+)\s*等级|([+-]?\d+)\s*Levels?\s*from\s*Corruption)",
                val0,
                re.IGNORECASE,
            )
            if m_cor:
                corrupt_level = int(m_cor.group(1) or m_cor.group(2))
                continue
            m_sup_lvl = re.search(r"由(?:辅助宝石|装备|全局词缀)增加\s*(\d+)\s*等级", val0)
            if m_sup_lvl:
                support_level_bonus += int(m_sup_lvl.group(1))
                continue
            m_sup_q = re.search(r"由(?:辅助宝石|装备)增加\s*(\d+)%\s*品质", val0)
            if m_sup_q:
                support_quality_bonus += int(m_sup_q.group(1))

    final_base_level = (
        base_gem_level
        if base_gem_level is not None
        else max(1, min(40, eff_level - corrupt_level - support_level_bonus))
    )
    final_quality = max(0, min(40, eff_quality - support_quality_bonus))
    return final_base_level, corrupt_level, final_quality, spirit_flat


def _resolve_gem_entry(
    raw_gem: Mapping[str, Any],
    catalog: LocaleCatalog,
) -> tuple[str, str, bool, str | None] | None:
    """Return `(gem_id, english_name_spec, is_support, spectre_id)`."""
    raw_label = strip_inline_markup(
        str(raw_gem.get("baseType") or raw_gem.get("typeLine") or "")
    ).strip()
    if not raw_label:
        return None
    is_sup = bool(raw_gem.get("support"))

    # Handle Companion / Spectre monster skills
    for prefix_re, is_companion in (
        (re.compile(r"^(?:伴侣|驯兽|Companion)\s*[:：]\s*(.+)$", re.IGNORECASE), True),
        (re.compile(r"^(?:幽魂|缚灵|Spectre)\s*[:：]\s*(.+)$", re.IGNORECASE), False),
    ):
        m_mon = prefix_re.match(raw_label)
        if m_mon:
            mon_raw = m_mon.group(1).strip()
            mon_en = ZH_TO_EN_ALIASES.get(mon_raw) or mon_raw
            spec_hit = catalog.spectres.get(mon_en.lower())
            gid = (
                "Metadata/Items/Gems/SkillGemSummonBeast"
                if is_companion
                else "Metadata/Items/Gems/SkillGemSummonSpectre"
            )
            label_prefix = "Companion" if is_companion else "Spectre"
            if spec_hit:
                return gid, f"{label_prefix}: {spec_hit[1]}", False, spec_hit[0]
            return gid, f"{label_prefix}: {mon_en}", False, None

    norm_zh = re.sub(r"(?<=[\u3400-\u9fff])([IVX]+)$", r" \1", raw_label)
    en_name = (
        catalog.gem_zh_to_en.get(norm_zh)
        or catalog.gem_zh_to_en.get(raw_label)
        or catalog.gem_zh_to_en.get(norm_zh.removesuffix("辅助").strip())
        or ZH_TO_EN_ALIASES.get(norm_zh)
        or (raw_label if not contains_cjk(raw_label) else None)
    )
    if not en_name:
        return None

    low = en_name.lower().removesuffix(" support").strip()
    if is_sup:
        gid = catalog.support_gems_by_en.get(low) or catalog.active_gems_by_en.get(low)
    else:
        gid = catalog.active_gems_by_en.get(low) or catalog.support_gems_by_en.get(low)
    if not gid:
        return None
    return gid, en_name.removesuffix(" Support"), is_sup, None


def _quest_config_inputs(
    raw_quest_stats: list[str],
    quests: list[dict[str, Any]],
) -> tuple[list[tuple[str, str, str]], int | None]:
    """Match WeGame `quest_stats` into PoB2 `<Config>` inputs and `configBossFaceBroken`."""

    def _stat_key_val(line: str) -> tuple[str, float]:
        clean = strip_inline_markup(line).strip()
        en = canonical_item_modifier(clean).strip()
        m_num = re.search(r"[+-]?\d+(?:\.\d+)?", en)
        val = abs(float(m_num.group(0))) if m_num else 1.0
        tpl = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", en.lower())
        tpl = re.sub(r"\s+", " ", tpl).strip()
        return tpl, val

    totals: dict[str, float] = {}
    broken_faces: int | None = None
    for q_raw in raw_quest_stats:
        key, val = _stat_key_val(str(q_raw))
        if "broken boss faces" in key:
            broken_faces = int(round(val))
        else:
            totals[key] = totals.get(key, 0.0) + val

    spirit_total = int(round(totals.get("# to spirit", 0.0) + totals.get("+# to spirit", 0.0)))
    spirit_by_total: dict[int, set[str]] = {
        30: {"King In The Mists"},
        40: {"Lythara"},
        60: {"King In The Mists", "Ignagduk"},
        70: {"King In The Mists", "Lythara"},
        100: {"King In The Mists", "Ignagduk", "Lythara"},
    }
    resolved_spirit = spirit_by_total.get(spirit_total)
    if resolved_spirit:
        totals.pop("# to spirit", None)
        totals.pop("+# to spirit", None)

    def _consume(lines: list[str]) -> bool:
        req = [_stat_key_val(ln) for ln in lines if ln.strip()]
        if not req:
            return False
        for k, v in req:
            avail = totals.get(k, 0.0)
            alt_k = k.removeprefix("+") if k.startswith("+") else f"+{k}"
            if avail + totals.get(alt_k, 0.0) + 1e-6 < v:
                return False
        for k, v in req:
            if totals.get(k, 0.0) >= v - 1e-6:
                totals[k] -= v
            else:
                alt_k = k.removeprefix("+") if k.startswith("+") else f"+{k}"
                totals[alt_k] = max(0.0, totals.get(alt_k, 0.0) - v)
        return True

    inputs: list[tuple[str, str, str]] = []
    for q in quests:
        var = q["var"]
        if q["kind"] == "permanent_stat":
            if resolved_spirit and q["info"] in resolved_spirit:
                matched = True
            else:
                matched = _consume([s.strip() for s in q["stat_text"].split(";")])
            inputs.append((var, "boolean", "true" if matched else "false"))
        elif q["kind"] == "choice":
            chosen: str | None = None
            for opt in q["options"]:
                parts = [p.strip() for p in str(opt).split(";") if p.strip()]
                if _consume(parts):
                    chosen = "\n\t".join(parts)
                    break
            if chosen:
                inputs.append((var, "string", chosen))
    return inputs, broken_faces


def wegame_bundle_to_pob2_xml(
    bundle: Mapping[str, Any],
    *,
    notes: list[str] | None = None,
) -> tuple[str, str]:
    """Convert a WeGame PoE2 Helper share bundle into canonical `<PathOfBuilding2>` XML."""
    catalog = get_locale_catalog()
    role = (
        ((bundle.get("roleInfo") or {}).get("role") or {})
        if isinstance(bundle.get("roleInfo"), Mapping)
        else {}
    )
    char_name = strip_inline_markup(str(role.get("name") or "")).strip() or "CN Character"
    level = max(1, min(100, int(role.get("level") or 90)))
    class_name, ascendancy = _resolve_class_and_ascendancy(
        str(role.get("class_name") or ""), catalog
    )

    cls_idx, cls_internal = _POE2_CLASSES.get(class_name, (5, 1))
    asc_meta = _POE2_ASCENDANCIES.get(ascendancy)
    asc_id = asc_meta[1] if asc_meta else 0
    asc_internal = asc_meta[2] if asc_meta else ""

    tt = (
        ((bundle.get("talentTree") or {}).get("talent_tree") or {})
        if isinstance(bundle.get("talentTree"), Mapping)
        else {}
    )
    raw_hashes = [int(h) for h in (tt.get("hashes") or []) if isinstance(h, (int, float))]
    specs = tt.get("specialisations") if isinstance(tt.get("specialisations"), Mapping) else {}
    ws1_nodes = [int(h) for h in (specs.get("set1") or []) if isinstance(h, (int, float))]
    ws2_nodes = [int(h) for h in (specs.get("set2") or []) if isinstance(h, (int, float))]
    all_tree_nodes = list(dict.fromkeys([*raw_hashes, *ws1_nodes, *ws2_nodes]))

    str_nodes: list[str] = []
    dex_nodes: list[str] = []
    int_nodes: list[str] = []
    custom_override_mods: list[str] = []
    for raw_nid, ov in (tt.get("skill_overrides") or {}).items():
        if not isinstance(ov, Mapping):
            continue
        nid_str = str(raw_nid).strip()
        if not nid_str.isdigit():
            continue
        ov_id = str(ov.get("id") or "").lower()
        if (ov.get("grantedStrength") or 0) > 0 or "generic_attribute_strength" in ov_id:
            str_nodes.append(nid_str)
        elif (ov.get("grantedDexterity") or 0) > 0 or "generic_attribute_dexterity" in ov_id:
            dex_nodes.append(nid_str)
        elif (ov.get("grantedIntelligence") or 0) > 0 or "generic_attribute_intelligence" in ov_id:
            int_nodes.append(nid_str)
        else:
            for st in ov.get("stats") or []:
                tr = canonical_item_modifier(str(st))
                if tr and not contains_cjk(tr):
                    custom_override_mods.append(tr)

    item_records: list[tuple[int, str]] = []
    slot_bindings: list[tuple[str, int]] = []
    tree_socket_bindings: list[tuple[int, int]] = []
    next_item_id = 1

    # 1. Equipped gear, flasks, charms, socketed augments & equipment-socketed jewels
    inv_map = {
        "Weapon": "Weapon 1",
        "Offhand": "Weapon 2",
        "Weapon2": "Weapon 1 Swap",
        "Offhand2": "Weapon 2 Swap",
        "Helm": "Helmet",
        "BodyArmour": "Body Armour",
        "Gloves": "Gloves",
        "Boots": "Boots",
        "Amulet": "Amulet",
        "Ring": "Ring 1",
        "Ring2": "Ring 2",
        "Belt": "Belt",
    }
    used_flasks: set[str] = set()
    used_charms: set[str] = set()
    ws1_spirit = 0
    ws2_spirit = 0
    shared_spirit = 0
    granted_skill_sources: dict[str, list[tuple[int, str, str, int | None]]] = {}

    raw_equips = (bundle.get("equipments") or {}).get("equipments") or []
    for raw_eq in raw_equips:
        if not isinstance(raw_eq, Mapping):
            continue
        inv_id = str(raw_eq.get("inventoryId") or "")
        if inv_id == "Chakra":
            raw_aug = strip_inline_markup(
                str(raw_eq.get("baseType") or raw_eq.get("typeLine") or raw_eq.get("name") or "")
            ).strip()
            aug_f_path, _ = decode_icon_asset_path(str(raw_eq.get("icon") or ""))
            aug_en = (
                catalog.zh_to_augment.get(raw_aug)
                or ZH_TO_EN_ALIASES.get(raw_aug)
                or (catalog.dds_to_augment.get(aug_f_path) if aug_f_path else None)
                or raw_aug
            )
            if aug_en:
                cid = next_item_id
                next_item_id += 1
                item_records.append((cid, f"Rarity: MAGIC\n{aug_en}\nImplicits: 0"))
                slot_bindings.append(("Chakra", cid))
            continue

        rarity, title, base_en = _resolve_equipment_identity(raw_eq, catalog)

        slot_name: str | None = None
        if inv_id == "Flask":
            x_idx = raw_eq.get("x")
            is_charm = "Charm" in base_en
            if isinstance(x_idx, int) and x_idx > 1:
                cand = f"Charm {x_idx - 1}"
                if cand not in used_charms:
                    used_charms.add(cand)
                    slot_name = cand
            elif isinstance(x_idx, int) and x_idx in (0, 1) and not is_charm:
                cand = f"Flask {x_idx + 1}"
                if cand not in used_flasks:
                    used_flasks.add(cand)
                    slot_name = cand
            if not slot_name:
                pool = ["Charm 1", "Charm 2", "Charm 3"] if is_charm else ["Flask 1", "Flask 2"]
                used = used_charms if is_charm else used_flasks
                slot_name = next((c for c in pool if c not in used), None)
                if slot_name:
                    used.add(slot_name)
        else:
            slot_name = inv_map.get(inv_id)
        if not slot_name:
            continue

        quality = 0
        defence_headers: list[str] = []
        spirit_prop = 0
        for prop in raw_eq.get("properties") or []:
            if not isinstance(prop, Mapping):
                continue
            pname = strip_inline_markup(str(prop.get("name") or "")).strip()
            vals = prop.get("values")
            val0 = (
                strip_inline_markup(str(vals[0][0]))
                if isinstance(vals, list) and vals and vals[0]
                else ""
            )
            if not val0:
                continue
            m_num = re.search(r"\d+", val0)
            if not m_num:
                continue
            n_val = int(m_num.group(0))
            if pname in {"品质", "Quality"}:
                quality = n_val
            elif pname in {"护甲", "护甲值", "Armour"} and n_val > 0:
                defence_headers.append(f"Armour: {n_val}")
            elif pname in {"闪避", "闪避值", "Evasion", "Evasion Rating"} and n_val > 0:
                defence_headers.append(f"Evasion: {n_val}")
            elif pname in {"能量护盾", "Energy Shield"} and n_val > 0:
                defence_headers.append(f"Energy Shield: {n_val}")
            elif pname in {"符文结界", "结界", "Runic Ward", "Ward"} and n_val > 0:
                defence_headers.append(f"Ward: {n_val}")
            elif (pname in {"精魂", "Spirit"} or prop.get("type") == 25) and n_val > 0:
                spirit_prop = n_val

        if slot_name in {"Weapon 1", "Weapon 2"}:
            ws1_spirit += spirit_prop
        elif slot_name in {"Weapon 1 Swap", "Weapon 2 Swap"}:
            ws2_spirit += spirit_prop
        else:
            shared_spirit += spirit_prop

        rune_names: list[str] = []
        eq_jewel_idx = 0
        for si in raw_eq.get("socketedItems") or []:
            if not isinstance(si, Mapping) or _is_granted_skill_socket(si, catalog):
                continue
            if _is_socketed_jewel(si):
                eq_jewel_idx += 1
                j_rar, j_title, j_base = _resolve_equipment_identity(si, catalog)
                j_imp = _extract_mod_lines(si.get("implicitMods"))
                j_exp = _extract_mod_lines(si.get("explicitMods"))
                j_lines = [
                    f"Rarity: {j_rar}",
                    j_title,
                    j_base if j_base in {"Diamond", "Emerald", "Ruby", "Sapphire"} else "Diamond",
                    f"Implicits: {len(j_imp)}",
                    *j_imp,
                    *j_exp,
                ]
                jid = next_item_id
                next_item_id += 1
                item_records.append((jid, "\n".join(j_lines)))
                slot_bindings.append((f"{slot_name} Jewel Socket {eq_jewel_idx}", jid))
            else:
                raw_aug = strip_inline_markup(
                    str(si.get("baseType") or si.get("typeLine") or si.get("name") or "")
                ).strip()
                aug_f_path, _ = decode_icon_asset_path(str(si.get("icon") or ""))
                if raw_aug or aug_f_path:
                    aug_en = (
                        catalog.zh_to_augment.get(raw_aug)
                        or ZH_TO_EN_ALIASES.get(raw_aug)
                        or (catalog.dds_to_augment.get(aug_f_path) if aug_f_path else None)
                        or raw_aug
                    )
                    if aug_en:
                        rune_names.append(aug_en)

        raw_sockets = raw_eq.get("sockets") if isinstance(raw_eq.get("sockets"), list) else []
        non_jewel_sockets = sum(
            1 for s in raw_sockets if isinstance(s, Mapping) and s.get("type") != "jewel"
        )
        sock_count = max(non_jewel_sockets, len(rune_names))

        rune_mod_lines = _extract_mod_lines(raw_eq.get("runeMods"), prefix_tag="{enchant}{rune}")
        enchant_lines = _extract_mod_lines(raw_eq.get("enchantMods"), prefix_tag="{enchant}")
        implicit_lines = _extract_mod_lines(raw_eq.get("implicitMods"))
        eq_granted_skills = _parse_wegame_granted_skills(raw_eq, catalog)
        existing_lower = {ln.lower() for ln in implicit_lines}
        for _en_sk, _lvl, grant_line in eq_granted_skills:
            if grant_line.lower() not in existing_lower:
                implicit_lines.append(grant_line)
                existing_lower.add(grant_line.lower())
        all_implicits = [*rune_mod_lines, *enchant_lines, *implicit_lines]

        explicit_lines = [
            *_extract_mod_lines(raw_eq.get("fracturedMods"), prefix_tag="{fractured}"),
            *_extract_mod_lines(raw_eq.get("explicitMods")),
            *_extract_mod_lines(raw_eq.get("craftedMods"), prefix_tag="{crafted}"),
        ]

        ilvl = int(raw_eq.get("ilvl") or 0)
        item_lines = [f"Rarity: {rarity}", title, base_en, *defence_headers]
        if ilvl > 0:
            item_lines.append(f"Item Level: {ilvl}")
        if quality > 0:
            item_lines.append(f"Quality: {quality}")
        if sock_count > 0:
            item_lines.append("Sockets: " + " ".join(["S"] * sock_count))
            for r_idx in range(sock_count):
                r_nm = rune_names[r_idx] if r_idx < len(rune_names) else "None"
                item_lines.append(f"Rune: {r_nm}")
        item_lines.append(f"Implicits: {len(all_implicits)}")
        item_lines.extend(all_implicits)
        item_lines.extend(explicit_lines)
        if raw_eq.get("doubleCorrupted"):
            item_lines.append("Twice Corrupted")
        elif raw_eq.get("corrupted"):
            item_lines.append("Corrupted")

        item_id = next_item_id
        next_item_id += 1
        item_records.append((item_id, "\n".join(item_lines)))
        slot_bindings.append((slot_name, item_id))
        item_display_name = (
            f"{title}, {base_en}"
            if rarity not in {"NORMAL", "MAGIC"} and title != base_en
            else title
        )
        for en_sk, g_lvl, _grant_line in eq_granted_skills:
            granted_skill_sources.setdefault(en_sk.lower(), []).append(
                (item_id, slot_name, item_display_name, g_lvl)
            )

    # 2. Passive tree jewels (`GetJewels`) -> exact 31 `JEWEL_SLOTS_0_5` nodeId bindings
    raw_jewel_payload = (
        (bundle.get("jewels") or {}).get("jewel_data")
        if isinstance(bundle.get("jewels"), Mapping)
        else None
    )
    if isinstance(raw_jewel_payload, str) and raw_jewel_payload.strip():
        try:
            raw_jewel_list = json.loads(raw_jewel_payload)
        except json.JSONDecodeError:
            raw_jewel_list = []
    elif isinstance(raw_jewel_payload, list):
        raw_jewel_list = raw_jewel_payload
    else:
        raw_jewel_list = []

    allocated_set = set(all_tree_nodes)
    used_tree_sockets: set[int] = set()
    for slot_entry in raw_jewel_list:
        if not isinstance(slot_entry, Mapping) or not isinstance(slot_entry.get("jewel"), Mapping):
            continue
        jw = slot_entry["jewel"]
        raw_j_title = strip_inline_markup(
            str(jw.get("display_name") or jw.get("name") or "Jewel")
        ).strip()
        raw_j_base = strip_inline_markup(str(jw.get("name") or "Jewel")).strip()
        j_rar_num = int(jw.get("rarity") or 2)
        _, leaf = decode_icon_asset_path(str(jw.get("icon") or ""))

        j_rarity = "UNIQUE" if j_rar_num in {3, 9, 14} else ("RARE" if j_rar_num == 2 else "MAGIC")
        j_title = raw_j_title
        if j_rarity == "UNIQUE":
            en_j = (
                catalog.zh_to_unique.get(raw_j_title)
                or ZH_TO_EN_ALIASES.get(raw_j_title)
                or (UNIQUE_ICON_LEAF_MAP.get(leaf.lower()) if leaf else None)
            )
            if not en_j and leaf:
                hit = catalog.uniques_by_slug.get(re.sub(r"[^a-z0-9]", "", leaf.lower()))
                if hit:
                    en_j = hit[0]
            if en_j:
                j_title = en_j
        j_base = (
            JEWEL_BASE_ZH_TO_EN.get(raw_j_base) or catalog.zh_to_base.get(raw_j_base) or "Diamond"
        )

        j_implicits: list[str] = []
        j_explicits: list[str] = []
        radius_header: str | None = None
        for md in jw.get("mod_descriptions") or []:
            if not isinstance(md, Mapping):
                continue
            md_type = int(md.get("type") or 0)
            for raw_val in md.get("values") or []:
                tr = canonical_item_modifier(str(raw_val))
                for ln in tr.splitlines():
                    clean_ln = ln.strip()
                    if not clean_ln:
                        continue
                    m_rad = re.fullmatch(
                        r"Upgrades radius to (Small|Medium|Large|Very Large)",
                        clean_ln,
                        re.IGNORECASE,
                    )
                    if m_rad:
                        radius_header = m_rad.group(1)
                    if md_type == 3:
                        j_implicits.append(
                            f"{{enchant}}{clean_ln}" if not clean_ln.startswith("{") else clean_ln
                        )
                    elif md_type == 2:
                        j_explicits.append(
                            f"{{desecrated}}{clean_ln}"
                            if not clean_ln.startswith("{")
                            else clean_ln
                        )
                    else:
                        j_explicits.append(clean_ln)

        if not radius_header:
            if j_title in {"From Nothing", "Against the Darkness"} or j_base.startswith(
                "Time-Lost "
            ):
                radius_header = "Small"
            elif j_title == "Controlled Metamorphosis":
                radius_header = "Variable"
            elif j_title in {"Heroic Tragedy", "Undying Hate"} or j_base == "Timeless Jewel":
                radius_header = "Very Large"

        j_lines = [f"Rarity: {j_rarity}", j_title, j_base]
        if int(jw.get("level") or 0) > 0:
            j_lines.append(f"Item Level: {int(jw['level'])}")
        if radius_header:
            j_lines.append(f"Radius: {radius_header}")
        j_lines.append(f"Implicits: {len(j_implicits)}")
        j_lines.extend(j_implicits)
        j_lines.extend(j_explicits)

        jid = next_item_id
        next_item_id += 1
        item_records.append((jid, "\n".join(j_lines)))

        m_sock = re.search(r"PassiveJewel_(\d+)", str(slot_entry.get("socket_id") or ""))
        sock_idx = int(m_sock.group(1)) if m_sock else -1
        target_nid: int | None = None
        if 0 <= sock_idx < len(JEWEL_SLOTS_0_5):
            cand_nid = JEWEL_SLOTS_0_5[sock_idx]
            if cand_nid not in used_tree_sockets:
                target_nid = cand_nid
                if cand_nid not in allocated_set:
                    all_tree_nodes.append(cand_nid)
                    allocated_set.add(cand_nid)
        if target_nid is not None:
            used_tree_sockets.add(target_nid)
            tree_socket_bindings.append((target_nid, jid))

    # 3. Skills & Support Gems (`GetSkills`) + `roleProfile` main skill ranking
    profile_skills = (
        ((bundle.get("roleProfile") or {}).get("skills") or [])
        if isinstance(bundle.get("roleProfile"), Mapping)
        else []
    )
    profile_rank: dict[str, int] = {}
    sorted_prof = sorted(
        [
            s
            for s in profile_skills
            if isinstance(s, Mapping) and s.get("name") and float(s.get("total_dps") or 0) > 0
        ],
        key=lambda s: float(s.get("total_dps") or 0),
        reverse=True,
    )
    for rank_i, s_entry in enumerate(sorted_prof):
        raw_p = re.sub(r"_player$", "", str(s_entry["name"]).lower())
        norm_p = re.sub(r"[^a-z0-9]", "", raw_p)
        if norm_p and norm_p not in profile_rank:
            profile_rank[norm_p] = max(15, 80 - rank_i * 15)

    spectre_ids: list[str] = []
    skill_groups_xml: list[str] = []
    seen_bare_actives: set[str] = set()
    best_group_idx = 1
    best_group_score = -10_000
    demanded_spirit = 0

    raw_skills = (bundle.get("skills") or {}).get("skills") or []
    for raw_sk in raw_skills:
        if not isinstance(raw_sk, Mapping):
            continue
        primary = _resolve_gem_entry(raw_sk, catalog)
        if not primary:
            continue
        sub_raw = [g for g in (raw_sk.get("socketedItems") or []) if isinstance(g, Mapping)]
        is_item_granted = raw_sk.get("inventoryId") is None
        matched_grant: tuple[int, str, str] | None = None
        if is_item_granted:
            primary_b_lvl, _, _, _ = _extract_gem_level_quality_reservation(
                raw_sk.get("properties")
            )
            cands = granted_skill_sources.get(primary[1].lower())
            if cands:
                pick_i = next(
                    (i for i, (_, _, _, gl) in enumerate(cands) if gl == primary_b_lvl),
                    0,
                )
                g_iid, g_slot, g_name, _ = cands.pop(pick_i)
                matched_grant = (g_iid, g_slot, g_name)
        if not sub_raw and not matched_grant and primary[0] in seen_bare_actives:
            continue
        if not sub_raw and not matched_grant:
            seen_bare_actives.add(primary[0])

        gem_xml_rows: list[str] = []
        active_names_in_group: list[str] = []
        for g_pos, g_obj in enumerate([raw_sk, *sub_raw]):
            resolved = primary if g_pos == 0 else _resolve_gem_entry(g_obj, catalog)
            if not resolved:
                continue
            gid, name_spec, is_sup, spec_id = resolved
            b_lvl, c_lvl, qual, sp_flat = _extract_gem_level_quality_reservation(
                g_obj.get("properties")
            )
            if g_pos == 0 and sp_flat and not is_item_granted:
                demanded_spirit += sp_flat
            if spec_id and spec_id not in spectre_ids:
                spectre_ids.append(spec_id)
            if not is_sup:
                active_names_in_group.append(name_spec)

            attrs = [
                f"gemId={xml_quoteattr(gid)}",
                f"nameSpec={xml_quoteattr(name_spec)}",
                f'level="{b_lvl}"',
                f'quality="{qual}"',
                'enabled="true"',
                'enableGlobal1="true"',
            ]
            if c_lvl != 0:
                attrs.append(f'corruptLevel="{c_lvl}"')
            if spec_id:
                attrs.append(f"skillMinion={xml_quoteattr(spec_id)}")
                attrs.append(f"skillMinionCalcs={xml_quoteattr(spec_id)}")
            gem_xml_rows.append(f"        <Gem {' '.join(attrs)}/>")

        if not gem_xml_rows:
            continue

        # Pick best active skill index within this socket group (e.g. Comet inside Meta trigger)
        main_active_idx = 1
        group_prof_bonus = 0
        for a_i, a_nm in enumerate(active_names_in_group, start=1):
            norm_a = re.sub(r"[^a-z0-9]", "", a_nm.lower())
            p_score = profile_rank.get(norm_a, 0)
            a_kind = catalog.gem_kind_by_en.get(a_nm.lower(), "active")
            if p_score > group_prof_bonus:
                group_prof_bonus = p_score
                main_active_idx = a_i
            elif group_prof_bonus == 0 and a_i > 1 and a_kind == "active":
                first_kind = catalog.gem_kind_by_en.get(active_names_in_group[0].lower(), "active")
                if first_kind in {"meta", "spirit"}:
                    main_active_idx = a_i

        chosen_active = (
            active_names_in_group[main_active_idx - 1] if active_names_in_group else primary[1]
        )
        chosen_kind = catalog.gem_kind_by_en.get(chosen_active.lower(), "active")
        is_utility = bool(
            re.search(
                r"\b(?:mark|curse|blink|shield|banner|conflux|remnants)\b",
                chosen_active,
                re.IGNORECASE,
            )
        )
        g_score = (
            (100 if chosen_kind == "active" else -30)
            + (-45 if is_utility else 0)
            + group_prof_bonus
            + len(gem_xml_rows) * 8
        )
        cur_group_idx = len(skill_groups_xml) + 1
        if g_score > best_group_score:
            best_group_score = g_score
            best_group_idx = cur_group_idx

        skill_attrs = [
            'enabled="true"',
            f'mainActiveSkill="{main_active_idx}"',
            f'mainActiveSkillCalcs="{main_active_idx}"',
        ]
        if matched_grant:
            g_iid, g_slot, g_name = matched_grant
            skill_attrs.append(f"source={xml_quoteattr(f'Item:{g_iid}:{g_name}')}")
            skill_attrs.append(f"slot={xml_quoteattr(g_slot)}")
            if g_slot in {"Weapon 1", "Weapon 2"}:
                skill_attrs.extend(['set1="true"', 'set2="false"'])
            elif g_slot in {"Weapon 1 Swap", "Weapon 2 Swap"}:
                skill_attrs.extend(['set1="false"', 'set2="true"'])
        skill_groups_xml.append(
            f"      <Skill {' '.join(skill_attrs)}>\n"
            + "\n".join(gem_xml_rows)
            + "\n      </Skill>"
        )

    use_second_ws = ws2_spirit > ws1_spirit and demanded_spirit > (100 + shared_spirit + ws1_spirit)

    # 4. Campaign quest rewards -> `<Config>`
    raw_quests = [str(q) for q in (tt.get("quest_stats") or []) if str(q).strip()]
    quest_inputs, broken_faces = _quest_config_inputs(raw_quests, catalog.quests)

    # Assemble canonical `<PathOfBuilding2>` XML
    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<PathOfBuilding2>",
        f'  <Build level="{level}" targetVersion="0_1" className={xml_quoteattr(class_name)} '
        f"ascendClassName={xml_quoteattr(ascendancy)} characterName={xml_quoteattr(char_name)} "
        f'mainSocketGroup="{best_group_idx}" characterLevelAutoMode="false">',
    ]
    for sid in spectre_ids:
        xml_lines.append(f"    <Spectre id={xml_quoteattr(sid)}/>")
    xml_lines.append("  </Build>")

    xml_lines.append('  <Config activeConfigSet="1">')
    xml_lines.append('    <ConfigSet id="1">')
    for q_var, q_kind, q_val in quest_inputs:
        if q_kind == "boolean":
            xml_lines.append(f'      <Input name={xml_quoteattr(q_var)} boolean="{q_val}"/>')
        else:
            xml_lines.append(
                f"      <Input name={xml_quoteattr(q_var)} string={xml_quoteattr(q_val)}/>"
            )
    if custom_override_mods:
        joined_custom = "\n".join(custom_override_mods)
        xml_lines.append(f'      <Input name="customMods" string={xml_quoteattr(joined_custom)}/>')
    if broken_faces is not None:
        xml_lines.append(
            f'      <Placeholder name="configBossFaceBroken" number="{broken_faces}"/>'
        )
    xml_lines.append("    </ConfigSet>")
    xml_lines.append("  </Config>")

    ws_bool = "true" if use_second_ws else "false"
    xml_lines.append(f'  <Items activeItemSet="1" useSecondWeaponSet="{ws_bool}">')
    for iid, raw_txt in item_records:
        xml_lines.append(f'    <Item id="{iid}">\n{xml_escape(raw_txt)}\n    </Item>')
    xml_lines.append(f'    <ItemSet id="1" useSecondWeaponSet="{ws_bool}">')
    for s_nm, iid in slot_bindings:
        xml_lines.append(f'      <Slot name={xml_quoteattr(s_nm)} itemId="{iid}"/>')
    xml_lines.append("    </ItemSet>")
    xml_lines.append("  </Items>")

    xml_lines.append('  <Skills activeSkillSet="1">')
    xml_lines.append('    <SkillSet id="1">')
    xml_lines.extend(skill_groups_xml)
    xml_lines.append("    </SkillSet>")
    xml_lines.append("  </Skills>")

    nodes_attr = ",".join(str(n) for n in all_tree_nodes)
    ws1_attr = ",".join(str(n) for n in ws1_nodes)
    ws2_attr = ",".join(str(n) for n in ws2_nodes)
    xml_lines.append('  <Tree activeSpec="1">')
    xml_lines.append(
        f'    <Spec treeVersion="0_5" classId="{cls_idx}" ascendClassId="{asc_id}" '
        f'classInternalId="{cls_internal}" ascendancyInternalId={xml_quoteattr(asc_internal)} '
        f'nodes="{nodes_attr}" weaponSet1Nodes="{ws1_attr}" weaponSet2Nodes="{ws2_attr}">'
    )
    if ws1_nodes:
        xml_lines.append(f'      <WeaponSet1 nodes="{ws1_attr}"/>')
    if ws2_nodes:
        xml_lines.append(f'      <WeaponSet2 nodes="{ws2_attr}"/>')
    if tree_socket_bindings:
        xml_lines.append("      <Sockets>")
        for nid, iid in tree_socket_bindings:
            xml_lines.append(f'        <Socket nodeId="{nid}" itemId="{iid}"/>')
        xml_lines.append("      </Sockets>")
    if str_nodes or dex_nodes or int_nodes:
        xml_lines.append("      <Overrides>")
        xml_lines.append(
            f'        <AttributeOverride strNodes="{",".join(str_nodes)}" '
            f'dexNodes="{",".join(dex_nodes)}" intNodes="{",".join(int_nodes)}"/>'
        )
        xml_lines.append("      </Overrides>")
    xml_lines.append("    </Spec>")
    xml_lines.append("  </Tree>")
    xml_lines.append("</PathOfBuilding2>")

    if notes is not None:
        notes.append(
            "已直接从 WeGame 公开角色分享读取装备、天赋、珠宝与技能。"
            "游戏公开接口不返回持续精魂技能的右键开关状态，默认全部开启；若未保留精魂为负，请关闭备用的持续增益。"
        )
    return "\n".join(xml_lines), char_name


def wegame_bundle_to_pob2_code(
    bundle: Mapping[str, Any],
    *,
    notes: list[str] | None = None,
) -> tuple[str, str]:
    xml_str, char_name = wegame_bundle_to_pob2_xml(bundle, notes=notes)
    code = base64.urlsafe_b64encode(zlib.compress(xml_str.encode("utf-8"))).decode("ascii")
    return code, char_name
