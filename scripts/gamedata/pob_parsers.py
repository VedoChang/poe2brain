# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PathOfBuilding-PoE2 Lua table parsers for Gems, Skills, Uniques, Essences, and Veiled mods."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path

from poe2brain.knowledge.meta_catalog import _SKIP_CONST_STATS
from poe2brain.knowledge.tree import extract_granted_skill_fields, parse_lua_skill_entries

GENERATED_UNIQUE_SPECS: list[tuple[str, str, str, list[str], list[str]]] = [
    (
        "Against the Darkness",
        "Time-Lost Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Radius: Small",
            "Source: Drops from Zarokh, the Temporal (Trial of the Sekhemas)",
            (
                "Small Passive Skills in Radius also grant 1 random mod "
                "(+Spirit, +Attributes, +% Extra Elemental Damage, +% Resistances)"
            ),
            "Notable Passive Skills in Radius also grant 1 random mod",
        ],
    ),
    (
        "From Nothing",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Radius: Small",
            "Source: Drops from The King in the Mists (Crux of Nothingness)",
            (
                "Passives in radius of a random Keystone can be Allocated "
                "without being connected to your tree"
            ),
            "Corrupted",
        ],
    ),
    (
        "Prism of Belief",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Source: Drops from Arbiter of Ash (The Burning Monolith)",
            "+(1-3) to Level of all [Random Active Skill] Skills",
            "Corrupted",
        ],
    ),
    (
        "Megalomaniac",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Source: Drops from Kosis, The Revelation (Simulacrum)",
            "Allocates 2 to 3 random Passive Tree Notables without connection",
            "Corrupted",
        ],
    ),
    (
        "Flesh Crucible",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Source: Drops from Atziri's Vault (Vaal Temple)",
            "Grants a random Keystone Passive Skill and a Vivisection drawback modifier",
            "Corrupted",
        ],
    ),
    (
        "Grip of Kulemak",
        "Abyssal Signet",
        "ring",
        ["Inflict Abyssal Wasting on Hit"],
        [
            "League: Rise of the Abyssal",
            "Rolls 4 Abyssal Passage unique modifiers",
        ],
    ),
    (
        "Heart of the Well",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "League: Rise of the Abyssal",
            "Rolls 4 Desecrated unique modifiers",
        ],
    ),
    (
        "Loreweave",
        "Ornate Ringmail",
        "body",
        [],
        [
            "League: Runes of Aldur",
            (
                "Rolls large-range Physical Damage, Accuracy, Mana, Rarity, "
                "Gem Quality, Cast Speed, Max Resistances override, plus 3 random mods"
            ),
        ],
    ),
]


def parse_pob_uniques(
    uniques_dir: Path,
    live_names: set[str],
    *,
    ee2_unique_icons: Mapping[str, tuple[str | None, str | None]] | None = None,
) -> list[tuple]:
    rows: list[tuple] = []
    if not uniques_dir.exists():
        return rows
    block_re = re.compile(r"\[\[(.*?)\]\]", re.S)
    variant_tag_re = re.compile(r"^\{variant:([0-9,]+)\}")
    tags_prefix_re = re.compile(r"\{tags:[^}]+\}")
    icon_map = ee2_unique_icons or {}

    seen_ids: set[str] = set()
    for lua_file in sorted(uniques_dir.rglob("*.lua")):
        if lua_file.name == "Generated.lua":
            continue
        slot_category = lua_file.stem
        content = lua_file.read_text(encoding="utf-8", errors="replace")
        for block in block_re.findall(content):
            lines = [
                ln.strip()
                for ln in block.strip().splitlines()
                if ln.strip() and not ln.strip().startswith("--")
            ]
            if len(lines) < 2:
                continue
            name = lines[0]
            base_type = lines[1]
            variants = [ln for ln in lines[2:] if ln.startswith("Variant:")]
            current_variant_idx = len(variants) if variants else None

            implicits: list[str] = []
            explicits: list[str] = []
            implicit_count = 0
            in_implicits = False
            req_level = None

            for ln in lines[2:]:
                if ln.startswith(("Variant:", "Source:", "League:")):
                    continue
                if ln.startswith("LevelReq:"):
                    try:
                        req_level = int(ln.split(":", 1)[1].strip())
                    except ValueError:
                        pass
                    continue
                if ln.startswith("Implicits:"):
                    try:
                        implicit_count = int(ln.split(":", 1)[1].strip())
                        in_implicits = implicit_count > 0
                    except ValueError:
                        implicit_count = 0
                    continue

                vm = variant_tag_re.match(ln)
                if vm and current_variant_idx is not None:
                    allowed = {int(x) for x in vm.group(1).split(",") if x.isdigit()}
                    if current_variant_idx not in allowed:
                        continue
                    ln = variant_tag_re.sub("", ln)

                ln = tags_prefix_re.sub("", ln).strip()
                ln = re.sub(r"^\{[^}]+\}", "", ln).strip()
                if not ln:
                    continue

                if in_implicits and len(implicits) < implicit_count:
                    implicits.append(ln)
                    if len(implicits) >= implicit_count:
                        in_implicits = False
                else:
                    explicits.append(ln)

            uid = f"{slot_category}:{name}:{base_type}"
            if uid in seen_ids:
                continue
            seen_ids.add(uid)
            is_live = 1 if name in live_names else 0
            dds_file, art_leaf = icon_map.get(name, (None, None))
            rows.append(
                (
                    uid,
                    name,
                    base_type,
                    slot_category,
                    req_level,
                    json.dumps(implicits, ensure_ascii=False),
                    json.dumps(explicits, ensure_ascii=False),
                    is_live,
                    dds_file,
                    art_leaf,
                )
            )

    # Also include PoB2's programmatically generated uniques from Special/Generated.lua
    gen_file = uniques_dir / "Special" / "Generated.lua"
    if gen_file.exists():
        gen_text = gen_file.read_text(encoding="utf-8", errors="replace")
        for g_name, g_base, g_slot, g_imp, g_exp in GENERATED_UNIQUE_SPECS:
            if f'"{g_name}"' not in gen_text:
                continue
            uid = f"{g_slot}:{g_name}:{g_base}"
            if uid in seen_ids:
                continue
            seen_ids.add(uid)
            is_live = 1 if (g_name in live_names or g_slot == "jewel") else 0
            dds_file, art_leaf = icon_map.get(g_name, (None, None))
            rows.append(
                (
                    uid,
                    g_name,
                    g_base,
                    g_slot,
                    None,
                    json.dumps(g_imp, ensure_ascii=False),
                    json.dumps(g_exp, ensure_ascii=False),
                    is_live,
                    dds_file,
                    art_leaf,
                )
            )
    return rows


def parse_pob_essences(essence_lua: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not essence_lua.exists():
        return out
    text = essence_lua.read_text(encoding="utf-8", errors="replace")
    entry_re = re.compile(
        r'\["(Metadata/[^"]+)"\]\s*=\s*\{\s*name\s*=\s*"([^"]+)",\s*'
        r'type\s*=\s*"([^"]+)",\s*tierLevel\s*=\s*(\d+),\s*mods\s*=\s*\{([^}]*)\}',
        re.S,
    )
    pair_re = re.compile(r'\["([^"]+)"\]\s*=\s*"([^"]+)"')
    for meta_id, name, etype, tier_lvl, mods_body in entry_re.findall(text):
        mods_map = dict(pair_re.findall(mods_body))
        out[name] = {
            "metadata_id": meta_id,
            "essence_type": etype,
            "tier_level": int(tier_lvl),
            "forced_mods": mods_map,
        }
    return out


def parse_pob_skills(skills_dir: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not skills_dir.is_dir():
        return out
    stat_pair_re = re.compile(r'\{\s*"([^"]+)"\s*,\s*([+-]?\d+(?:\.\d+)?)')
    for lua_file in sorted(skills_dir.glob("*.lua")):
        text = lua_file.read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r'\nskills\["([^"]+)"\]\s*=\s*\{', "\n" + text)
        for i in range(1, len(chunks), 2):
            skill_id = chunks[i]
            body = chunks[i + 1]
            desc_m = re.search(r'\bdescription\s*=\s*"([^"]*)"', body)
            is_lineage = bool(re.search(r"\bisLineage\s*=\s*true\b", body))
            q_block = re.search(r"\bqualityStats\s*=\s*\{(.*?)\n\t\},", body, re.S)
            aq_block = re.search(r"\baltQualityStats\s*=\s*\{(.*?)\n\t\},", body, re.S)
            cs_block = re.search(r"\bconstantStats\s*=\s*\{(.*?)\n\t\t\t\},", body, re.S)
            q_stats = (
                [f"{s}: {v} per 1% quality" for s, v in stat_pair_re.findall(q_block.group(1))]
                if q_block
                else []
            )
            aq_stats = (
                [f"{s}: {v} per 1% quality" for s, v in stat_pair_re.findall(aq_block.group(1))]
                if aq_block
                else []
            )
            c_stats = (
                [f"{s}: {v}" for s, v in stat_pair_re.findall(cs_block.group(1))]
                if cs_block
                else []
            )
            out[skill_id] = {
                "description": desc_m.group(1).strip() if desc_m else None,
                "is_lineage": is_lineage,
                "quality_stats": q_stats,
                "alt_quality_stats": aq_stats,
                "constant_stats": c_stats,
            }
    return out


def parse_pob_gems(gems_lua: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not gems_lua.exists():
        return out
    text = gems_lua.read_text(encoding="utf-8", errors="replace")
    chunks = re.split(r'\n\t\["(Metadata/[^"]+)"\]\s*=\s*\{', text)
    for i in range(1, len(chunks), 2):
        meta_id = chunks[i]
        body = chunks[i + 1]
        name_m = re.search(r'name\s*=\s*"([^"]+)"', body)
        base_name = re.search(r'baseTypeName\s*=\s*"([^"]+)"', body)
        gtype_m = re.search(r'gemType\s*=\s*"([^"]+)"', body)
        ge_m = re.search(r'grantedEffectId\s*=\s*"([^"]+)"', body)
        tier_m = re.search(r"\btier\s*=\s*(\d+)", body, re.IGNORECASE)
        tags_m = re.search(r"tags\s*=\s*\{([^}]*)\}", body)
        tag_list = re.findall(r"([a-zA-Z0-9_]+)\s*=\s*true", tags_m.group(1)) if tags_m else []
        req_str = int(m.group(1)) if (m := re.search(r"reqStr\s*=\s*(\d+)", body)) else 0
        req_dex = int(m.group(1)) if (m := re.search(r"reqDex\s*=\s*(\d+)", body)) else 0
        req_int = int(m.group(1)) if (m := re.search(r"reqInt\s*=\s*(\d+)", body)) else 0
        out[meta_id] = {
            "name": name_m.group(1) if name_m else meta_id.split("/")[-1],
            "base_type_name": base_name[1] if base_name else None,
            "gem_type": gtype_m.group(1) if gtype_m else "Unknown",
            "granted_effect_id": ge_m.group(1) if ge_m else None,
            "tier": int(tier_m.group(1)) if tier_m else None,
            "tags": tag_list,
            "req_weights": {"str": req_str, "dex": req_dex, "int": req_int},
        }
    return out


def parse_verisium_crafts(vc_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not vc_lua.exists():
        return rows
    text = vc_lua.read_text(encoding="utf-8", errors="replace")
    top_re = re.compile(r'\t\["([^"]+)"\]\s*=\s*\{(.*?)\n\t\},', re.S)
    sub_re = re.compile(r'\["baseTypeId"\]\s*=\s*"([^"]+)",\s*\["name"\]\s*=\s*"([^"]+)"', re.S)
    idx = 0
    for src_base, body in top_re.findall(text):
        for target_id, out_name in sub_re.findall(body):
            idx += 1
            payload = json.dumps(
                {"source_base": src_base, "target_metadata_id": target_id},
                ensure_ascii=False,
            )
            rows.append((f"verisium_transform_{idx}", payload, out_name, "verisium_base_transform"))
    return rows


def parse_pob_skill_mechanics(skills_dir: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not skills_dir.is_dir():
        return rows
    lvl_re = re.compile(r"\[(\d+)\]\s*=\s*\{([^\n]+)\}")
    st_re = re.compile(r"SkillType\.([A-Za-z0-9_]+)")
    set_re = re.compile(
        r"\[\d+\]\s*=\s*\{\s*label\s*=\s*\"([^\"]+)\"(.*?)(?=\n\t\t\[\d+\]\s*=\s*\{|\n\t\},)",
        re.S,
    )
    for lua_file in sorted(skills_dir.glob("*.lua")):
        text = lua_file.read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r'\nskills\["([^"]+)"\]\s*=\s*\{', text)
        for i in range(1, len(chunks), 2):
            sid = chunks[i]
            body = chunks[i + 1]
            nm_m = re.search(r'\n\tname\s*=\s*"([^"]+)"', body)
            if not nm_m:
                continue
            name = nm_m.group(1)
            cast_m = re.search(r"\n\tcastTime\s*=\s*([0-9.]+)", body)
            cast_time = float(cast_m.group(1)) if cast_m else None
            st_m = re.search(r"\n\tskillTypes\s*=\s*\{([^}]*)\}", body)
            skill_types = st_re.findall(st_m.group(1)) if st_m else []

            levels_block_m = re.search(r"\n\tlevels\s*=\s*\{(.*?)\n\t\},", body, re.S)
            lvl_rows: dict[int, str] = {}
            if levels_block_m:
                for lnum, lbody in lvl_re.findall(levels_block_m.group(1)):
                    lvl_rows[int(lnum)] = lbody
            l1 = lvl_rows.get(1, "")
            l20 = lvl_rows.get(20) or lvl_rows.get(max(lvl_rows) if lvl_rows else 1, "")

            def _num(pat: str, src: str) -> float | None:
                m = re.search(pat, src)
                return float(m.group(1)) if m else None

            crit = _num(r"critChance\s*=\s*([0-9.]+)", l20 or l1)
            cd = _num(r"cooldown\s*=\s*([0-9.]+)", l20 or l1)
            sp1 = _num(r"spiritReservationFlat\s*=\s*([0-9.]+)", l1)
            sp20 = _num(r"spiritReservationFlat\s*=\s*([0-9.]+)", l20)
            mn1 = _num(r"Mana\s*=\s*([0-9.]+)", l1)
            mn20 = _num(r"Mana\s*=\s*([0-9.]+)", l20)

            stat_sets = []
            for label, sbody in set_re.findall(body):
                be_m = re.search(r"baseEffectiveness\s*=\s*([0-9.]+)", sbody)
                stats_m = re.search(r"\n\t\t\tstats\s*=\s*\{(.*?)\n\t\t\t\},", sbody, re.S)
                stat_keys = re.findall(r'"([^"]+)"', stats_m.group(1)) if stats_m else []
                stat_sets.append(
                    {
                        "label": label,
                        "base_effectiveness": round(float(be_m.group(1)), 4) if be_m else None,
                        "stats": stat_keys[:10],
                    }
                )
            rows.append(
                (
                    sid,
                    name,
                    cast_time,
                    crit,
                    int(sp1) if sp1 is not None else None,
                    int(sp20) if sp20 is not None else None,
                    int(mn1) if mn1 is not None else None,
                    int(mn20) if mn20 is not None else None,
                    cd,
                    json.dumps(skill_types, ensure_ascii=False),
                    json.dumps(stat_sets, ensure_ascii=False),
                )
            )
    return rows


def parse_pob_spectres(spectres_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not spectres_lua.is_file():
        return rows
    text = spectres_lua.read_text(encoding="utf-8", errors="replace")
    chunks = re.split(r'\nminions\["([^"]+)"\]\s*=\s*\{', text)
    for i in range(1, len(chunks), 2):
        mid = chunks[i]
        body = chunks[i + 1]
        nm_m = re.search(r'\n\tname\s*=\s*"([^"]+)"', body)
        if not nm_m:
            continue
        name = nm_m.group(1)

        def _f(key: str, src: str = body) -> float | None:
            m = re.search(rf"\n\t{key}\s*=\s*(-?[0-9.]+)", src)
            return float(m.group(1)) if m else None

        cat_m = re.search(r'\n\tmonsterCategory\s*=\s*"([^"]+)"', body)
        tags_m = re.search(r"\n\tmonsterTags\s*=\s*\{([^}]*)\}", body)
        loc_m = re.search(r"\n\tspawnLocation\s*=\s*\{(.*?)\n\t\},", body, re.S)
        sk_m = re.search(r"\n\tskillList\s*=\s*\{(.*?)\n\t\},", body, re.S)
        sp_res = _f("spectreReservation")
        comp_res = _f("companionReservation")
        resists = {
            "fire": int(_f("fireResist") or 0),
            "cold": int(_f("coldResist") or 0),
            "lightning": int(_f("lightningResist") or 0),
            "chaos": int(_f("chaosResist") or 0),
        }
        locs = re.findall(r'"([^"]+)"', loc_m.group(1)) if loc_m else []
        mtags = re.findall(r'"([^"]+)"', tags_m.group(1)) if tags_m else []
        mskills = re.findall(r'"([^"]+)"', sk_m.group(1)) if sk_m else []
        rows.append(
            (
                mid,
                name,
                cat_m.group(1) if cat_m else "Monster",
                int(sp_res) if sp_res is not None else None,
                round(comp_res, 2) if comp_res is not None else None,
                _f("life") or 1.0,
                _f("damage") or 1.0,
                _f("attackTime") or 1.0,
                int(_f("baseMovementSpeed") or 0),
                json.dumps(resists, ensure_ascii=False),
                json.dumps(locs, ensure_ascii=False),
                json.dumps(mtags, ensure_ascii=False),
                json.dumps(mskills, ensure_ascii=False),
            )
        )
    return rows


def parse_pob_veiled_mods(veiled_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not veiled_lua.is_file():
        return rows
    text = veiled_lua.read_text(encoding="utf-8", errors="replace")
    line_re = re.compile(r'^\t\["([^"]+)"\]\s*=\s*\{(.*)\},\s*$', re.M)
    for idx, (mid, body) in enumerate(line_re.findall(text)):
        aff_m = re.search(r'affix\s*=\s*"([^"]*)"', body)
        grp_m = re.search(r'group\s*=\s*"([^"]+)"', body)
        lvl_m = re.search(r"level\s*=\s*(\d+)", body)
        wk_m = re.search(r"weightKey\s*=\s*\{([^}]*)\}", body)
        mt_m = re.search(r"modTags\s*=\s*\{([^}]*)\}", body)
        # First unnamed string literal after affix = "..." is the stat text
        after_aff = body[aff_m.end() :] if aff_m else body
        st_m = re.search(r',\s*"([^"]+)"', after_aff)
        if not st_m:
            continue
        stat_txt = st_m.group(1)
        fam = grp_m.group(1) if grp_m else mid
        wkeys = re.findall(r'"([^"]+)"', wk_m.group(1)) if wk_m else []
        mtags = re.findall(r'"([^"]+)"', mt_m.group(1)) if mt_m else []
        is_suf = "suffix" in mid.lower() or "suffix" in " ".join(wkeys).lower()
        side = "suffix" if is_suf else "prefix"
        pool_tag = next((k for k in wkeys if k != "default"), "abyssal_veiled")
        rows.append(
            (
                f"Abyssal_Unveiled:veiled:{mid}:{idx}",
                "Abyssal_Unveiled",
                "veiled",
                mid,
                fam,
                fam,
                json.dumps([fam], ensure_ascii=False),
                side,
                aff_m.group(1) if aff_m else "",
                1,
                1,
                int(lvl_m.group(1)) if lvl_m else 1,
                1000,
                "equal_unmeasured",
                pool_tag,
                None,
                0,
                0,
                "[]",
                json.dumps({k: 1000 for k in wkeys if k != "default"}, ensure_ascii=False),
                json.dumps(mtags, ensure_ascii=False),
                "[]",
                stat_txt,
            )
        )
    return rows


def parse_pob_quest_rewards(quests_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not quests_lua.is_file():
        return rows
    text = quests_lua.read_text(encoding="utf-8", errors="replace")
    for idx, block in enumerate(re.findall(r"\n\t\{(.*?)\n\t\}", text, re.S), start=1):
        act_m = re.search(r'\["Act"\]\s*=\s*(\d+)', block)
        desc_m = re.search(r'\["Description"\]\s*=\s*"([^"]+)"', block)
        area_m = re.search(r'\["Area"\]\s*=\s*"([^"]+)"', block)
        info_m = re.search(r'\["Info"\]\s*=\s*"([^"]+)"', block)
        alvl_m = re.search(r'\["AreaLevel"\]\s*=\s*(\d+)', block)
        stat_m = re.search(r'\["Stat"\]\s*=\s*"([^"]+)"', block)
        qp_m = re.search(r'\["questPoints"\]\s*=\s*(\d+)', block)
        opts_m = re.search(r'\["Options"\]\s*=\s*\{(.*?)\n\t\t\}', block, re.S)
        desc = desc_m.group(1) if desc_m else f"Act {act_m.group(1) if act_m else 0}"
        area = area_m.group(1) if area_m else ""
        info = info_m.group(1) if info_m else ""
        opts = [
            s.replace("\\n\\t", "; ").strip()
            for s in (re.findall(r'"([^"]+)"', opts_m.group(1)) if opts_m else [])
        ]
        kind = "choice" if opts else ("skill_points" if qp_m else "permanent_stat")
        stat_txt = stat_m.group(1).replace("\\n\\t", "; ") if stat_m else " / ".join(opts)
        qkey = f"quest:{idx}:{desc}:{area}:{info}"
        rows.append(
            (
                qkey,
                int(act_m.group(1)) if act_m else 0,
                desc,
                area,
                int(alvl_m.group(1)) if alvl_m else 1,
                info,
                kind,
                stat_txt,
                json.dumps(opts, ensure_ascii=False),
                int(qp_m.group(1)) if qp_m else 0,
            )
        )
    return rows


def parse_pob_augment_meta(mod_runes_lua: Path) -> dict[str, dict[str, object]]:
    """Extract authoritative `limitId` (e.g. `AncientAugment`) and socket capability flags from
    PathOfBuilding-PoE2's `Data/ModRunes.lua`."""
    meta: dict[str, dict[str, object]] = {}
    if not mod_runes_lua.is_file():
        return meta
    text = mod_runes_lua.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r'\n\t\["([^"]+)"\]\s*=\s*\{', text)
    for idx in range(1, len(blocks) - 1, 2):
        name = blocks[idx].strip()
        body = blocks[idx + 1]
        type_m = re.search(r'type\s*=\s*"([^"]+)"', body)
        limit_m = re.search(r"\blimit\s*=\s*(\d+)", body)
        limit_id_m = re.search(r'limitId\s*=\s*"([^"]+)"', body)
        rules: dict[str, bool] = {}
        for lua_key, py_key in (
            ("canSocketInUniqueItems", "can_socket_in_unique_items"),
            ("canSocketInJewellery", "can_socket_in_jewellery"),
            ("canSocketInCorruptedSanctified", "can_socket_in_corrupted_sanctified"),
            ("canSocketInChakraSlots", "can_socket_in_chakra_slots"),
        ):
            if f"{lua_key} = true" in body:
                rules[py_key] = True
            elif f"{lua_key} = false" in body:
                rules[py_key] = False
        meta[name] = {
            "type": type_m.group(1) if type_m else None,
            "limit": int(limit_m.group(1)) if limit_m else None,
            "limit_id": limit_id_m.group(1) if limit_id_m else None,
            "socket_rules": rules,
        }
    return meta


def parse_pob_granted_skills(skills_dir: Path) -> list[tuple]:
    """Parse ascendancy/item granted skills from `other.lua` and `minion.lua` via Lua parser."""
    rows: list[tuple] = []
    if not skills_dir.is_dir():
        return rows
    seen_names: set[str] = set()
    for fname in ("other.lua", "minion.lua"):
        fpath = skills_dir / fname
        if not fpath.is_file():
            continue
        parsed = parse_lua_skill_entries(fpath.read_text(encoding="utf-8", errors="ignore"))
        for skill_id, entry in parsed.items():
            rec = extract_granted_skill_fields(
                skill_id, entry, fname, skip_const_stats=_SKIP_CONST_STATS
            )
            if rec is None:
                continue
            key = rec["name"].lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            rows.append(
                (
                    rec["skill_id"],
                    rec["name"],
                    rec["source"],
                    rec["description"],
                    rec["base_effectiveness"],
                    rec["base_multiplier_l20"],
                    rec["cooldown"],
                    json.dumps(rec["constant_stats"], ensure_ascii=False),
                )
            )
    return rows
