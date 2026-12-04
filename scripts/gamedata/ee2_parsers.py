# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""RePoE2, Exiled Exchange 2, modsview, mechanics, and localization parsers & row builders."""

from __future__ import annotations

import base64
import binascii
import gzip
import json
import re
import urllib.request
from pathlib import Path
from typing import Any

from poe2brain.config import USER_AGENT

REPOE_BASE_URL = "https://repoe-fork.github.io/poe2"
EE2_RAW_BASE_URL = (
    "https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/master/renderer/public/data"
)

REPOE_FILES = (
    "base_items.min.json",
    "mods.min.json",
    "keywords.min.json",
    "augments.min.json",
    "skill_gems.min.json",
)

MARKUP_LINK_RE = re.compile(r"\[([^\]|]+)\|([^\]]+)\]")
MARKUP_SINGLE_RE = re.compile(r"\[([A-Za-z0-9_'\s-]+)\]")
HTML_TAG_RE = re.compile(r"<[^>]+>")

ORB_FLOORS: dict[str, tuple[str, str, int | None]] = {
    "Orb of Transmutation": ("orb", "normal->magic", 1),
    "Greater Orb of Transmutation": ("orb", "normal->magic", 55),
    "Perfect Orb of Transmutation": ("orb", "normal->magic", 70),
    "Orb of Augmentation": ("orb", "magic->magic", 1),
    "Greater Orb of Augmentation": ("orb", "magic->magic", 55),
    "Perfect Orb of Augmentation": ("orb", "magic->magic", 70),
    "Regal Orb": ("orb", "magic->rare", 1),
    "Greater Regal Orb": ("orb", "magic->rare", 35),
    "Perfect Regal Orb": ("orb", "magic->rare", 50),
    "Exalted Orb": ("orb", "rare->rare", 1),
    "Greater Exalted Orb": ("orb", "rare->rare", 35),
    "Perfect Exalted Orb": ("orb", "rare->rare", 50),
    "Chaos Orb": ("orb", "rare->rare", 1),
    "Greater Chaos Orb": ("orb", "rare->rare", 35),
    "Perfect Chaos Orb": ("orb", "rare->rare", 50),
    "Orb of Alchemy": ("orb", "normal->rare", 1),
    "Orb of Annulment": ("orb", "magic|rare->same", None),
    "Fracturing Orb": ("orb", "rare(>=4mods)->fractured_rare", None),
    "Divine Orb": ("finisher", "magic|rare|unique->reroll_values", None),
    "Vaal Orb": ("finisher", "any->corrupted", None),
    "Orb of Chance": ("finisher", "normal->unique_or_destroy", None),
    "Artificer's Orb": ("socket_currency", "equipment->add_augment_socket", None),
    "Lesser Jeweller's Orb": ("gem_currency", "skill_gem->3_sockets", None),
    "Greater Jeweller's Orb": ("gem_currency", "skill_gem->4_sockets", None),
    "Perfect Jeweller's Orb": ("gem_currency", "skill_gem->5_sockets", None),
    "Architect's Orb": ("finisher", "corrupted->twice_corrupted_or_destroy", None),
    "Vaal Cultivation Orb": ("finisher", "unique->corrupted_mutated_unique", None),
    "Hinekora's Lock": ("meta_currency", "any->foresee_next_currency", None),
    "Mirror of Kalandra": ("finisher", "non_unique->mirrored_copy", None),
}


def _download_if_missing(url: str, dest: Path) -> Path:
    if dest.is_file() and dest.stat().st_size > 100:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        dest.write_bytes(resp.read())
    return dest


def ensure_upstream_cache(cache_root: Path) -> tuple[Path, Path]:
    repoe_dir = cache_root / "repoe"
    ee2_dir = cache_root / "ee2"
    tmp_repoe = Path("/tmp/poe2brain-craft/raw/repoe")
    tmp_ee2 = Path("/tmp/poe2brain-trade/Exiled-Exchange-2/renderer/public/data")

    for fname in REPOE_FILES:
        target = repoe_dir / fname
        if not target.is_file() and (tmp_repoe / fname).is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((tmp_repoe / fname).read_bytes())
        _download_if_missing(f"{REPOE_BASE_URL}/{fname}", target)

    for rel in ("en/items.ndjson", "remnants.json"):
        target = ee2_dir / rel
        if not target.is_file() and (tmp_ee2 / rel).is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((tmp_ee2 / rel).read_bytes())
        _download_if_missing(f"{EE2_RAW_BASE_URL}/{rel}", target)

    return repoe_dir, ee2_dir


def clean_ggg_markup(text: str) -> str:
    if not text:
        return ""
    s = MARKUP_LINK_RE.sub(r"\2", text)
    s = MARKUP_SINGLE_RE.sub(r"\1", s)
    s = HTML_TAG_RE.sub("", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[ \t]+", " ", s).strip()


def infer_keyword_category(key: str, term: str, defn: str) -> str:
    hay = f"{key} {term} {defn}".lower()
    if any(
        w in hay
        for w in (
            "omen",
            "essence",
            "desecrat",
            "fractur",
            "sanctif",
            "corrupt",
            "socket",
            "augment",
            "quality",
            "alloy",
            "catalyst",
        )
    ):
        return "crafting"
    if any(
        w in hay
        for w in (
            "waystone",
            "atlas",
            "tablet",
            "precursor",
            "ritual",
            "breach",
            "delirium",
            "expedition",
            "abyss",
        )
    ):
        return "atlas"
    if any(
        w in hay
        for w in (
            "ignite",
            "flammab",
            "shock",
            "chill",
            "freeze",
            "electrocute",
            "bleed",
            "poison",
            "stun",
            "ailment",
            "pin",
        )
    ):
        return "ailment"
    if any(
        w in hay
        for w in (
            "armour",
            "evasion",
            "deflect",
            "block",
            "energy shield",
            "ward",
            "resist",
            "charm",
            "flask",
            "leech",
        )
    ):
        return "defence"
    if any(
        w in hay
        for w in ("support", "spirit", "meta", "gem", "skill", "minion", "totem", "weapon set")
    ):
        return "gems"
    return "combat"


def map_base_to_poe2db_slug(item_class: str, name: str, tags: list[str]) -> str | None:
    tset = set(tags)
    armour_tag = None
    for candidate in ("str_dex_int", "str_dex", "str_int", "dex_int", "str", "dex", "int"):
        if f"{candidate}_armour" in tset:
            armour_tag = candidate
            break

    ic_map = {
        "Claw": "Claws",
        "Dagger": "Daggers",
        "Wand": "Wands",
        "One Hand Sword": "One_Hand_Swords",
        "One Hand Axe": "One_Hand_Axes",
        "One Hand Mace": "One_Hand_Maces",
        "Sceptre": "Sceptres",
        "Spear": "Spears",
        "Flail": "Flails",
        "Bow": "Bows",
        "Staff": "Staves",
        "Warstaff": "Quarterstaves",
        "Quarterstaff": "Quarterstaves",
        "Two Hand Sword": "Two_Hand_Swords",
        "Two Hand Axe": "Two_Hand_Axes",
        "Two Hand Mace": "Two_Hand_Maces",
        "Crossbow": "Crossbows",
        "TrapTool": "Traps",
        "Talisman": "Talismans",
        "Amulet": "Amulets",
        "Ring": "Rings",
        "Belt": "Belts",
        "Quiver": "Quivers",
        "Buckler": "Bucklers",
        "Focus": "Foci",
        "LifeFlask": "Life_Flasks",
        "ManaFlask": "Mana_Flasks",
        "UtilityFlask": "Charms",
    }
    if item_class in ic_map:
        return ic_map[item_class]

    if item_class == "Gloves" and armour_tag:
        return f"Gloves_{armour_tag}"
    if item_class == "Boots" and armour_tag:
        return f"Boots_{armour_tag}"
    if item_class == "Body Armour" and armour_tag:
        return f"Body_Armours_{armour_tag}"
    if item_class == "Helmet" and armour_tag:
        return f"Helmets_{armour_tag}"
    if item_class == "Shield":
        if "buckler" in tset or "dex_armour" in tset:
            return "Bucklers"
        if armour_tag in ("str", "str_dex", "str_int"):
            return f"Shields_{armour_tag}"
        return "Shields_str"

    if item_class == "Jewel":
        jewel_names = (
            "Time-Lost Ruby",
            "Time-Lost Emerald",
            "Time-Lost Sapphire",
            "Time-Lost Diamond",
            "Ruby",
            "Emerald",
            "Sapphire",
            "Diamond",
        )
        for jname in jewel_names:
            if jname.lower() in name.lower():
                return jname.replace(" ", "_")

    if "Tablet" in name:
        for tab in (
            "Breach",
            "Expedition",
            "Delirium",
            "Ritual",
            "Irradiated",
            "Overseer",
            "Abyss",
            "Temple",
        ):
            if tab.lower() in name.lower():
                return f"{tab}_Tablet"

    if "Waystone" in name:
        m = re.search(r"Tier\s+(\d+)", name)
        if m:
            tier_num = int(m.group(1))
            if tier_num <= 5:
                return "Waystones_low_tier"
            return "Waystones_mid_tier" if tier_num <= 10 else "Waystones_top_tier"
        return "Waystones_top_tier"

    if "Relic" in name:
        for rtype in ("Urn", "Amphora", "Vase", "Seal", "Coffer", "Tapestry", "Incense"):
            if rtype.lower() in name.lower():
                return f"{rtype}_Relic"

    return None


def gen_type_id_to_side(gen_type_id: int, repo_gen_type: str | None, pool_name: str) -> str:
    if pool_name == "corrupted":
        return "corrupted"
    if pool_name == "corruption_upgrade":
        return repo_gen_type if repo_gen_type in ("prefix", "suffix") else "corrupted"
    if gen_type_id == 1 or repo_gen_type == "prefix":
        return "prefix"
    if gen_type_id == 2 or repo_gen_type == "suffix":
        return "suffix"
    if gen_type_id == 3:
        return "implicit"
    if gen_type_id == 5:
        return "corrupted"
    return repo_gen_type or pool_name


def extract_icon_dds_and_leaf(icon_url: str | None) -> tuple[str | None, str | None]:
    """Decode `(dds_file, art_leaf)` from a GGG/EE2 `/gen/image/` URL (ignoring %NOT_FOUND%)."""
    if not icon_url or "%NOT_FOUND%" in icon_url:
        return None, None
    leaf = icon_url.rsplit("/", 1)[-1].removesuffix(".png").strip() or None
    m = re.search(r"/gen/image/([^/]+)/", icon_url)
    if not m:
        return None, leaf
    try:
        raw_b64 = m.group(1)
        raw_b64 += "=" * (-len(raw_b64) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(raw_b64))
        if isinstance(decoded, list) and len(decoded) >= 3 and isinstance(decoded[2], dict):
            f_path = str(decoded[2].get("f") or "").strip() or None
            if f_path:
                f_path = f_path.removeprefix("Art/").removesuffix(".dds")
            return f_path, leaf
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None, leaf
    return None, leaf


def normalize_repoe_dds(dds_path: str | None) -> tuple[str | None, str | None]:
    """Normalize RePoE `visual_identity.dds_file` (`Art/.../Foo.dds`) into `(dds, leaf)`."""
    if not dds_path:
        return None, None
    norm = str(dds_path).strip().removeprefix("Art/").removesuffix(".dds").strip()
    if not norm:
        return None, None
    leaf = norm.rsplit("/", 1)[-1].strip() or None
    return norm, leaf


def load_ee2_live_index(ee2_data_dir: Path) -> tuple[set[str], dict[str, dict[str, Any]]]:
    ee2_items_path = ee2_data_dir / "en" / "items.ndjson"
    live_names: set[str] = set()
    ee2_by_name: dict[str, dict[str, Any]] = {}
    for line in ee2_items_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        for key in ("name", "refName"):
            val = (obj.get(key) or "").strip()
            if val:
                live_names.add(val)
                ee2_by_name[val] = obj
    return live_names, ee2_by_name


def extract_ee2_icon_maps(
    ee2_data_dir: Path,
) -> dict[str, dict[str, tuple[str | None, str | None]]]:
    """Build namespace-scoped `{namespace: {name: (dds_file, art_leaf)}}` from EE2 items.ndjson."""
    ee2_items_path = ee2_data_dir / "en" / "items.ndjson"
    out: dict[str, dict[str, tuple[str | None, str | None]]] = {}
    if not ee2_items_path.is_file():
        return out
    for line in ee2_items_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        ns = str(obj.get("namespace") or "").upper()
        if not ns:
            continue
        dds_file, art_leaf = extract_icon_dds_and_leaf(obj.get("icon"))
        if not dds_file and not art_leaf:
            continue
        ns_map = out.setdefault(ns, {})
        for key in ("name", "refName"):
            val = (obj.get(key) or "").strip()
            if val and val not in ns_map:
                ns_map[val] = (dds_file, art_leaf)
    return out


def build_keyword_rows(
    keywords_raw: dict[str, Any],
    blacklist_names: set[str],
    blacklist_compact: set[str],
    removed_set: set[str],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    kw_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    for kid, val in sorted(keywords_raw.items()):
        term = (val.get("term") or kid).strip()
        raw_def = (val.get("definition") or "").strip()
        if not raw_def:
            continue
        kid_compact = re.sub(r"[^a-z0-9]+", "", kid.lower())
        if term in blacklist_names or term in removed_set or kid_compact in blacklist_compact:
            continue
        clean_def = clean_ggg_markup(raw_def)
        cat = infer_keyword_category(kid, term, clean_def)
        kw_rows.append((kid, term, clean_def, raw_def, cat))
        fts_rows.append(("keyword", kid, term, cat, f"{term} ({kid}): {clean_def}"))
    return kw_rows, fts_rows


def build_mechanics_fact_rows(
    mechanics_facts: list[dict[str, Any]],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    mf_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    for f in mechanics_facts:
        mf_rows.append(
            (
                f["slug"],
                f["title"],
                f["category"],
                json.dumps(f["tags"], ensure_ascii=False),
                f["poe1_or_stale_trap"],
                f["poe2_live_rule"],
                f.get("formula_expr"),
                f["source_ref"],
                f["patch_verified"],
            )
        )
        fts_body = (
            f"{f['title']} | Tags: {', '.join(f['tags'])} | "
            f"PoE2 0.5.5 Live Rule: {f['poe2_live_rule']} | "
            f"Formula: {f.get('formula_expr') or ''} | "
            f"Trap to Avoid: {f['poe1_or_stale_trap']}"
        )
        fts_rows.append(("mechanic_fact", f["slug"], f["title"], f["category"], fts_body))
    return mf_rows, fts_rows


def build_gem_rows(
    pob_gems: dict[str, dict[str, Any]],
    pob_skills: dict[str, dict[str, Any]],
    skill_gems_raw: dict[str, Any],
    live_names: set[str],
    ee2_by_name: dict[str, dict[str, Any]],
    *,
    base_items_raw: dict[str, Any] | None = None,
    ee2_gem_icons: dict[str, tuple[str | None, str | None]] | None = None,
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    all_gem_ids = sorted(set(pob_gems.keys()) | set(skill_gems_raw.keys()))
    gem_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    seen_gem_names: set[str] = set()
    bi_map = base_items_raw or {}
    gem_icons = ee2_gem_icons or {}
    for gid in all_gem_ids:
        pg = pob_gems.get(gid) or {}
        rg = skill_gems_raw.get(gid) or {}
        bitem = rg.get("base_item") or {}
        if bitem.get("release_state") == "unreleased":
            continue
        name = (pg.get("name") or bitem.get("display_name") or "").strip()
        if not name or name.startswith("[DNT]") or "Playtest" in name:
            continue
        is_live = 1 if (name in live_names or gid in pob_gems) else 0
        if not is_live:
            continue

        tags = pg.get("tags") or []
        pob_gtype = (pg.get("gem_type") or rg.get("gem_type") or "active").lower()
        tier = pg.get("tier")
        ge_id = pg.get("granted_effect_id") or rg.get("granted_effect_id")
        ps = pob_skills.get(str(ge_id)) if ge_id else None
        ee2_entry = ee2_by_name.get(name) or {}

        is_support = "support" in pob_gtype or "SupportGem" in gid
        is_lineage = bool(ps and ps.get("is_lineage"))
        if is_support and not is_lineage:
            if "'" in name or (
                ee2_entry.get("craftable") is None
                and "Support" not in name
                and (tier is None or tier == 0)
            ):
                is_lineage = True
        if is_support and re.search(r"\b(I|II|III|IV|V)$", name):
            roman = name.split()[-1]
            tier = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5}.get(roman, tier)
            is_lineage = False
        if tier == 0:
            tier = None

        if is_lineage:
            gem_kind = "lineage_support"
            max_copies = 1
        elif is_support:
            gem_kind = "support"
            max_copies = None
        elif "meta" in tags or name.startswith("Cast on ") or "Invocation" in name:
            gem_kind = "meta"
            max_copies = None
        elif "persistent" in tags or "aura" in tags or "herald" in tags:
            gem_kind = "spirit"
            max_copies = None
        else:
            gem_kind = "active"
            max_copies = None

        rec_supports = rg.get("recommended_supports") or []
        gem_desc = (
            (ps.get("description") if ps else None)
            or clean_ggg_markup((bitem.get("properties") or {}).get("description") or "")
            or None
        )
        q_stats = list((ps or {}).get("quality_stats") or [])
        if ps and not q_stats and is_support and ps.get("constant_stats"):
            q_stats = list(ps["constant_stats"])
        aq_stats = list((ps or {}).get("alt_quality_stats") or [])

        raw_dds = (
            ((bi_map.get(gid) or {}).get("visual_identity") or {}).get("dds_file")
            or ((bitem.get("visual_identity") or {}).get("dds_file"))
        )
        dds_file, art_leaf = normalize_repoe_dds(raw_dds)
        if not dds_file and not art_leaf:
            dds_file, art_leaf = gem_icons.get(name, (None, None))
        if not dds_file and not art_leaf and ee2_entry.get("icon"):
            dds_file, art_leaf = extract_icon_dds_and_leaf(ee2_entry.get("icon"))

        gem_rows.append(
            (
                gid,
                name,
                gem_kind,
                rg.get("color"),
                tier,
                max_copies,
                json.dumps(tags, ensure_ascii=False),
                json.dumps(pg.get("req_weights") or {}, ensure_ascii=False),
                json.dumps(rec_supports, ensure_ascii=False),
                gem_desc,
                json.dumps(q_stats, ensure_ascii=False),
                json.dumps(aq_stats, ensure_ascii=False),
                is_live,
                dds_file,
                art_leaf,
            )
        )
        if name not in seen_gem_names:
            seen_gem_names.add(name)
            extra_fts = " ".join(x for x in (gem_desc or "", " ".join(aq_stats)) if x)
            fts_summary = (
                f"{name} ({gem_kind}, tier={tier}, "
                f"max_copies={max_copies or 'unlimited'}): tags={' '.join(tags)} {extra_fts}"
            ).strip()
            fts_rows.append(("gem", gid, name, gem_kind, fts_summary))
    return gem_rows, fts_rows


def build_base_item_rows(
    base_items_raw: dict[str, Any],
    mods_raw: dict[str, Any],
    live_names: set[str],
    blacklist_names: set[str],
    removed_set: set[str],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    base_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    for bid, bval in sorted(base_items_raw.items()):
        if bval.get("release_state") == "unreleased":
            continue
        name = (bval.get("name") or "").strip()
        if not name or name.startswith("[DNT]") or name in blacklist_names:
            continue
        iclass = bval.get("item_class") or "Unknown"
        tags = bval.get("tags") or []
        is_live = 0 if name in removed_set else (1 if name in live_names else 0)
        if not is_live and iclass in (
            "StackableCurrency",
            "Incubator",
            "MapFragment",
            "DelveStackableSocketableCurrency",
        ):
            continue

        slug = map_base_to_poe2db_slug(iclass, name, tags)
        if iclass in ("LifeFlask", "ManaFlask", "UtilityFlask"):
            max_p, max_s = 1, 1
        elif iclass == "Jewel" or "Tablet" in name:
            max_p, max_s = 2, 2
        else:
            max_p, max_s = 3, 3

        implicits_ids = bval.get("implicits") or []
        implicit_texts = [
            clean_ggg_markup((mods_raw.get(mid) or {}).get("text") or mid) for mid in implicits_ids
        ]
        props = dict(bval.get("properties") or {})
        dds_file = (bval.get("visual_identity") or {}).get("dds_file")
        if dds_file:
            props["dds_file"] = dds_file

        base_rows.append(
            (
                bid,
                name,
                iclass,
                slug,
                int(bval.get("drop_level") or 1),
                max_p,
                max_s,
                json.dumps(tags, ensure_ascii=False),
                json.dumps(implicit_texts, ensure_ascii=False),
                json.dumps(props, ensure_ascii=False),
                is_live,
            )
        )
        if is_live and iclass not in ("StackableCurrency", "Omen", "SoulCore"):
            fts_rows.append(
                (
                    "base_item",
                    bid,
                    name,
                    iclass,
                    f"{name} ({iclass}, poe2db={slug}, drop_lvl={bval.get('drop_level')}): "
                    f"implicits={'; '.join(implicit_texts)} tags={' '.join(tags)}",
                )
            )
    return base_rows, fts_rows


def build_augment_rows(
    augments_raw: dict[str, Any],
    base_items_raw: dict[str, Any],
    live_names: set[str],
    pob_augment_meta: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    aug_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    pob_meta = pob_augment_meta or {}
    for aid, aval in sorted(augments_raw.items()):
        binfo = base_items_raw.get(aid) or {}
        name = (binfo.get("name") or aval.get("name") or aid.split("/")[-1]).strip()
        if not name or name.startswith("[DNT]"):
            continue
        desc = clean_ggg_markup((binfo.get("properties") or {}).get("description") or "")
        desc_lc = desc.lower()
        is_socket_bound = (
            1
            if (
                "cannot be retrieved or replaced" in desc_lc
                or "cannot be removed, replaced" in desc_lc
            )
            else 0
        )
        pmeta = pob_meta.get(name) or {}
        limit_val = (
            int(aval["limit"]) if str(aval.get("limit") or "").isdigit() else pmeta.get("limit")
        )
        limit_id = str(pmeta["limit_id"]) if pmeta.get("limit_id") else None
        is_ancient_augment = 1 if limit_id == "AncientAugment" else 0
        socket_rules = (
            pmeta.get("socket_rules") if isinstance(pmeta.get("socket_rules"), dict) else {}
        )
        req_lvl = int(aval.get("required_level") or binfo.get("drop_level") or 1)
        aug_type = clean_ggg_markup(
            str(aval.get("type_name") or aval.get("type_id") or pmeta.get("type") or "Augment")
        )

        slot_effects: dict[str, list[str]] = {}
        bonded_effects: dict[str, list[str]] = {}
        for slot_key, sdata in (aval.get("categories") or {}).items():
            st = [clean_ggg_markup(x) for x in (sdata.get("stat_text") or [])]
            if st:
                slot_effects[slot_key] = st
            bt = [clean_ggg_markup(x) for x in (sdata.get("bonded_stat_text") or [])]
            if bt:
                bonded_effects[slot_key] = bt

        is_live = 1 if name in live_names else 0
        dds_file, art_leaf = normalize_repoe_dds(
            (binfo.get("visual_identity") or {}).get("dds_file")
        )
        aug_rows.append(
            (
                aid,
                name,
                aug_type,
                req_lvl,
                limit_val,
                limit_id,
                is_ancient_augment,
                is_socket_bound,
                json.dumps(socket_rules, ensure_ascii=False),
                json.dumps(slot_effects, ensure_ascii=False),
                json.dumps(bonded_effects, ensure_ascii=False),
                desc,
                is_live,
                dds_file,
                art_leaf,
            )
        )
        eff_summary = " | ".join(f"{k}: {', '.join(v)}" for k, v in slot_effects.items())
        bonded_summary = " | ".join(
            f"Bonded {k}: {', '.join(v)}" for k, v in bonded_effects.items()
        )
        limit_label = (
            "Ancient Augment (limitId=AncientAugment, Limit: 1 Ancient across all gear)"
            if is_ancient_augment
            else (f"limitId={limit_id}" if limit_id else f"limit={limit_val}" if limit_val else "")
        )
        fts_rows.append(
            (
                "augment",
                aid,
                name,
                aug_type,
                f"{name} ({aug_type}, req_lvl={req_lvl}"
                f"{(', ' + limit_label) if limit_label else ''}): {eff_summary} {bonded_summary}",
            )
        )
    return aug_rows, fts_rows


def build_mod_tier_rows(
    modsview: dict[str, Any],
    mods_raw: dict[str, Any],
    overrides: dict[str, Any],
) -> tuple[list[tuple], dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    defaults = overrides["defaults"]
    mod_overrides = overrides.get("mod_weight_overrides") or {}
    mod_tier_rows: list[tuple] = []
    essence_forced_by_currency: dict[str, dict[str, str]] = {}
    alloy_forced_by_currency: dict[str, dict[str, str]] = {}

    for slug, cdata in modsview["classes"].items():
        has_measured = bool(cdata.get("has_measured_normal_weights"))
        pools = cdata.get("pools") or {}

        for pool_name, rows in pools.items():
            if pool_name in ("socketable", "bonded"):
                continue

            grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for idx, r in enumerate(rows):
                mid = r.get("mod_id") or f"{slug}_{pool_name}_{idx}"
                rmod = mods_raw.get(mid) or {}
                side = gen_type_id_to_side(
                    int(r.get("gen_type_id") or 0), rmod.get("generation_type"), pool_name
                )
                raw_fams = r.get("families") or rmod.get("groups") or [rmod.get("type") or mid]
                fam_list = (
                    [str(x) for x in raw_fams if x]
                    if isinstance(raw_fams, list)
                    else [str(raw_fams)]
                )
                primary_family = fam_list[0] if fam_list else mid
                mod_type = str(rmod.get("type") or primary_family or mid)
                ladder_key = (
                    f"{mod_type}:{r.get('name')}"
                    if pool_name in ("essence", "perfect_essence", "liquid")
                    else mod_type
                )
                r_enriched = {
                    **r,
                    "_mid": mid,
                    "_rmod": rmod,
                    "_side": side,
                    "_mod_type": mod_type,
                    "_family": primary_family,
                    "_families": fam_list,
                }
                grouped.setdefault((side, ladder_key), []).append(r_enriched)

            for (side, _ladder_key), fam_rows in grouped.items():
                fam_rows.sort(
                    key=lambda x: (
                        int(x.get("level") or x["_rmod"].get("required_level") or 0),
                        x["_mid"],
                    )
                )
                total_tiers = len(fam_rows)
                for zero_idx, r in enumerate(fam_rows):
                    mid = r["_mid"]
                    rmod = r["_rmod"]
                    mod_type = r["_mod_type"]
                    fam = r["_family"]
                    fam_list = r["_families"]
                    internal_rank_asc = zero_idx + 1
                    display_tier = total_tiers - zero_idx
                    req_lvl = int(r.get("level") or rmod.get("required_level") or 1)
                    dc = r.get("drop_chance")

                    override_entry = mod_overrides.get(f"{slug}:{mid}") or mod_overrides.get(
                        f"*:{mid}"
                    )
                    if override_entry:
                        weight = int(override_entry["weight"])
                        confidence = override_entry.get("confidence", "manual_override")
                    elif pool_name in ("essence", "perfect_essence", "liquid"):
                        weight = 0
                        confidence = "deterministic"
                    elif pool_name == "desecrated":
                        weight = int(defaults["desecrated_unomen_weight"])
                        confidence = "empirical_desecrated"
                    elif pool_name in ("corrupted", "corruption_upgrade", "destruction"):
                        weight = (
                            int(dc)
                            if (dc and dc > 1)
                            else int(defaults["corrupted_implicit_weight"])
                        )
                        confidence = "equal_unmeasured"
                    elif pool_name == "normal":
                        if has_measured:
                            weight = max(0, int(dc or 0))
                            confidence = "verified_community"
                        else:
                            weight = int(defaults["unmeasured_normal_pool_weight"])
                            confidence = "equal_unmeasured"
                    else:
                        weight = max(0, int(dc or 0))
                        confidence = "unknown"

                    cname = (
                        r.get("name")
                        if pool_name in ("essence", "perfect_essence", "liquid")
                        else None
                    )
                    affix_name = rmod.get("name") or ("" if cname else (r.get("name") or ""))
                    is_alloy = 1 if r.get("is_alloy") else 0
                    removes_mod = (
                        1
                        if (r.get("removes_mod") or pool_name in ("perfect_essence", "liquid"))
                        else 0
                    )

                    if cname and pool_name in ("essence", "perfect_essence"):
                        if is_alloy:
                            alloy_forced_by_currency.setdefault(cname, {})[slug] = mid
                        else:
                            essence_forced_by_currency.setdefault(cname, {})[slug] = mid

                    adds_tags = rmod.get("adds_tags") or []
                    spawn_weights = rmod.get("spawn_weights") or []
                    mod_tags = rmod.get("implicit_tags") or r.get("tags") or []
                    stats_list = rmod.get("stats") or []
                    stat_text = r.get("stat_text") or clean_ggg_markup(rmod.get("text") or "")

                    row_id = f"{slug}:{pool_name}:{mid}:{zero_idx}"
                    mod_tier_rows.append(
                        (
                            row_id,
                            slug,
                            pool_name,
                            mid,
                            mod_type,
                            fam,
                            json.dumps(fam_list, ensure_ascii=False),
                            side,
                            affix_name,
                            internal_rank_asc,
                            display_tier,
                            req_lvl,
                            weight,
                            confidence,
                            r.get("boss_tag"),
                            cname,
                            is_alloy,
                            removes_mod,
                            json.dumps(adds_tags, ensure_ascii=False),
                            json.dumps(spawn_weights, ensure_ascii=False),
                            json.dumps(mod_tags, ensure_ascii=False),
                            json.dumps(stats_list, ensure_ascii=False),
                            stat_text,
                        )
                    )

    return mod_tier_rows, essence_forced_by_currency, alloy_forced_by_currency


def build_crafting_lever_rows(
    base_items_raw: dict[str, Any],
    live_names: set[str],
    blacklist_names: set[str],
    removed_set: set[str],
    essence_forced_by_currency: dict[str, dict[str, str]],
    alloy_forced_by_currency: dict[str, dict[str, str]],
    pob_essences: dict[str, dict[str, Any]],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    lever_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    seen_lever_names: set[str] = set()

    for bid, bval in sorted(base_items_raw.items()):
        if bval.get("release_state") == "unreleased":
            continue
        name = (bval.get("name") or "").strip()
        if (
            not name
            or name in blacklist_names
            or name in seen_lever_names
            or name.startswith("[DNT]")
        ):
            continue
        iclass = bval.get("item_class") or ""
        if iclass not in ("StackableCurrency", "Omen"):
            continue
        is_live_trade = name in live_names
        if not is_live_trade and name not in removed_set:
            continue

        desc = clean_ggg_markup((bval.get("properties") or {}).get("description") or "")
        is_active = 0 if name in removed_set else 1
        max_ilvl = None
        min_floor = None
        side_con = None
        boss_con = None
        target_classes: list[str] = []
        forced_mods: dict[str, str] = {}
        applies_to = "rare"
        cat = "currency"

        if name in ORB_FLOORS:
            cat, applies_to, min_floor = ORB_FLOORS[name]
        elif iclass == "Omen" or name.startswith("Omen of"):
            cat = "omen"
            applies_to = "active_inventory_modifier"
            if "Sinistral" in name:
                side_con = "prefix"
            elif "Dextral" in name:
                side_con = "suffix"
            if "Blackblooded" in name:
                boss_con = "kurgal"
            elif "Liege" in name:
                boss_con = "amanamu"
            elif "Sovereign" in name:
                boss_con = "ulaman"
        elif "Jawbone" in name or "Rib" in name or "Collarbone" in name:
            cat = "bone"
            applies_to = "rare->desecrated_rare"
            if "Jawbone" in name:
                target_classes = ["Weapon", "Quiver"]
            elif "Rib" in name:
                target_classes = [
                    "Body Armour",
                    "Helmet",
                    "Gloves",
                    "Boots",
                    "Shield",
                    "Buckler",
                    "Focus",
                ]
            elif "Collarbone" in name:
                target_classes = ["Amulet", "Ring", "Belt"]
            if name.startswith("Gnawed"):
                max_ilvl = 64
                min_floor = 1
            elif name.startswith(("Preserved", "Altered")):
                min_floor = 1
            elif name.startswith("Ancient"):
                min_floor = 40
        elif "Alloy" in name:
            cat = "alloy"
            applies_to = "rare->remove_1_add_1_forced"
            forced_mods = alloy_forced_by_currency.get(name) or {}
        elif "Essence" in name:
            forced_mods = (
                essence_forced_by_currency.get(name)
                or (pob_essences.get(name) or {}).get("forced_mods")
                or {}
            )
            corrupted_ess = (
                "Delirium",
                "Horror",
                "Hysteria",
                "Insanity",
                "the Breach",
                "the Abyss",
            )
            if name.startswith("Perfect Essence") or any(x in name for x in corrupted_ess):
                cat = "perfect_or_corrupted_essence"
                applies_to = "rare->remove_1_add_1_forced"
            else:
                cat = "essence"
                applies_to = "magic->rare_add_1_forced"
        elif "Catalyst" in name:
            cat = "catalyst"
            applies_to = "jewel" if name.startswith("Refined ") else "ring|amulet"
        elif "Liquid " in name:
            cat = "liquid_emotion"
            applies_to = (
                "rare_timelost_jewel|amulet"
                if name.startswith("Ancient ")
                else "rare_basic_jewel|amulet|waystone"
            )
        elif "Infuser" in name or "Orb of Sacrifice" in name:
            cat = "incursion_finisher"
            applies_to = "equipment|tablet|jewel"
        elif any(w in name for w in ("Whetstone", "Scrap", "Etcher", "Bauble", "Prism")):
            cat = "quality_currency"
            applies_to = "normal|magic|rare|unique"
        elif any(x in name for x in ("Shard", "Splinter", "Fragment", "Key", "Simulacrum")):
            continue

        lever_id = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        seen_lever_names.add(name)
        lever_rows.append(
            (
                lever_id,
                name,
                bid,
                cat,
                is_active,
                applies_to,
                json.dumps(target_classes, ensure_ascii=False),
                max_ilvl,
                min_floor,
                side_con,
                boss_con,
                json.dumps(forced_mods, ensure_ascii=False),
                desc,
            )
        )
        status_str = "ACTIVE in 0.5.5" if is_active else "REMOVED/LEGACY in 0.5.5"
        fts_rows.append(
            (
                "crafting_lever",
                lever_id,
                name,
                cat,
                f"{name} [{status_str}] ({cat}, applies={applies_to}, "
                f"floor={min_floor}, max_ilvl={max_ilvl}): {desc}",
            )
        )

    if "Omen of Recombination" not in seen_lever_names:
        lever_rows.append(
            (
                "omen_of_recombination",
                "Omen of Recombination",
                None,
                "omen",
                0,
                "legacy_recombinator",
                "[]",
                None,
                None,
                None,
                None,
                "{}",
                "Legacy Recombinator omen; Recombinators were phased out in Patch 0.5.",
            )
        )

    return lever_rows, fts_rows


def build_remnant_recipe_rows(remnants_path: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not remnants_path.exists():
        return rows
    rem_data = json.loads(remnants_path.read_text(encoding="utf-8"))
    recipes_map = rem_data.get("recipes") or {}
    rewards_raw = rem_data.get("rewards")
    rewards_list = rewards_raw if isinstance(rewards_raw, list) else []
    for rkey, seq in sorted(recipes_map.items()):
        parts = rkey.split("|")
        glyph_name = parts[0]
        min_cnt = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        total_slots = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
        items_meta = [
            {
                "idx": idx,
                "id": rewards_list[idx].get("id"),
                "reward": rewards_list[idx].get("refReward"),
                "count": rewards_list[idx].get("count", 1),
                "cat": rewards_list[idx].get("cat"),
                "gem_level": rewards_list[idx].get("gemLevel", 0),
            }
            for idx in (seq or [])
            if isinstance(idx, int) and 0 <= idx < len(rewards_list)
        ]
        slot_prefix = f"{total_slots}Slot" if total_slots is not None else ""
        top_meta = [
            m for m in items_meta if slot_prefix and str(m.get("id") or "").startswith(slot_prefix)
        ] or items_meta[:1]
        reward_labels: list[str] = []
        for m in top_meta:
            rname = str(m.get("reward") or "").strip()
            if not rname:
                continue
            cnt = int(m.get("count") or 1)
            glvl = int(m.get("gem_level") or 0)
            lbl = f"{cnt}x {rname}" if cnt > 1 else rname
            if glvl > 0:
                lbl = f"{lbl} (Lv.{glvl})"
            if lbl not in reward_labels:
                reward_labels.append(lbl)
        output_reward = " / ".join(reward_labels) if reward_labels else glyph_name
        payload = json.dumps(
            {
                "runeshape": glyph_name,
                "min_glyph_count": min_cnt,
                "total_slots": total_slots,
                "rune_sequence_ids": seq,
                "items_meta": items_meta,
            },
            ensure_ascii=False,
        )
        rows.append((f"remnant:{rkey}", payload, output_reward, "kalguuran_remnant_recipe"))
    return rows


def load_zh_localization_rows(
    zh_loc_path: Path,
) -> tuple[
    list[tuple[str, str, str]],
    list[tuple[str, str, str, str]],
    dict[str, set[str]],
    list[tuple[str, str]],
]:
    zh_name_rows: list[tuple[str, str, str]] = []
    entity_alias_rows: list[tuple[str, str, str, str]] = []
    zh_by_en_lower: dict[str, set[str]] = {}
    zh_mod_rows: list[tuple[str, str]] = []
    if not zh_loc_path.is_file():
        return zh_name_rows, entity_alias_rows, zh_by_en_lower, zh_mod_rows
    with gzip.open(zh_loc_path, "rt", encoding="utf-8") as gz:
        zh_loc = json.loads(gz.read())
    for cat, mapping in sorted((zh_loc.get("build_names") or {}).items()):
        for en_nm, zh_nm in sorted(mapping.items()):
            zh_name_rows.append((str(cat), str(en_nm), str(zh_nm)))
            zh_by_en_lower.setdefault(str(en_nm).lower(), set()).add(str(zh_nm))
    for row in zh_loc.get("entity_aliases") or []:
        if len(row) == 4:
            c_s, e_s, l_s, z_s = str(row[0]), str(row[1]), str(row[2]), str(row[3])
            entity_alias_rows.append((c_s, e_s, l_s, z_s))
            zh_by_en_lower.setdefault(e_s.lower(), set()).add(z_s)
    if not entity_alias_rows:
        entity_alias_rows = [(c, e, "zh-CN", z) for c, e, z in zh_name_rows]
    for zh_tpl, en_tpl in sorted((zh_loc.get("item_modifiers") or {}).items()):
        zh_mod_rows.append((str(zh_tpl), str(en_tpl)))
    return zh_name_rows, entity_alias_rows, zh_by_en_lower, zh_mod_rows


def build_reference_price_rows(overrides: dict[str, Any]) -> list[tuple[str, str, float]]:
    return [
        (str(k), "item", float(v))
        for k, v in sorted((overrides.get("reference_crafting_prices_ex") or {}).items())
        if float(v) > 0
    ] + [
        (str(k), "category", float(v))
        for k, v in sorted((overrides.get("reference_category_floors_ex") or {}).items())
        if float(v) > 0
    ]
