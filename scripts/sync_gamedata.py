#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Deterministic PoE2 0.5.5 gamedata compiler -> SQLite + FTS5 (`data/poe2_0.5.5.sqlite`).

Joins MIT upstream datasets + bundled community spawn weights & mechanics rules:
1. RePoE2 (`repoe-fork/poe2` MIT): base_items, mods, augments, keywords, skill_gems
2. Exiled Exchange 2 (`Kvan7/Exiled-Exchange-2` MIT): items.ndjson whitelist & remnants.json
3. PathOfBuilding-PoE2 (`PathOfBuildingCommunity/PathOfBuilding-PoE2` MIT): Gems, Essence, Uniques
4. Bundled `data/modsview_weights.json.gz` + `data/weights_overrides.json`
5. Bundled `data/mechanics_facts.json`
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from poe2brain.config import (
    BUNDLED_DATA_DIR,
    POE2_PATCH,
    get_cache_dir,
    get_pob2_paths,
    get_target_gamedata_db_path,
)

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from gamedata.ee2_parsers import (  # noqa: E402
    EE2_RAW_BASE_URL as EE2_RAW_BASE_URL,
)
from gamedata.ee2_parsers import (  # noqa: E402
    HTML_TAG_RE as HTML_TAG_RE,
)
from gamedata.ee2_parsers import (  # noqa: E402
    MARKUP_LINK_RE as MARKUP_LINK_RE,
)
from gamedata.ee2_parsers import (  # noqa: E402
    MARKUP_SINGLE_RE as MARKUP_SINGLE_RE,
)
from gamedata.ee2_parsers import (  # noqa: E402
    REPOE_BASE_URL as REPOE_BASE_URL,
)
from gamedata.ee2_parsers import (  # noqa: E402
    REPOE_FILES as REPOE_FILES,
)
from gamedata.ee2_parsers import (  # noqa: E402
    _download_if_missing as _download_if_missing,
)
from gamedata.ee2_parsers import (  # noqa: E402
    build_augment_rows,
    build_base_item_rows,
    build_crafting_lever_rows,
    build_gem_rows,
    build_keyword_rows,
    build_mechanics_fact_rows,
    build_mod_tier_rows,
    build_reference_price_rows,
    build_remnant_recipe_rows,
    extract_ee2_icon_maps,
    load_ee2_live_index,
    load_zh_localization_rows,
)
from gamedata.ee2_parsers import (  # noqa: E402
    clean_ggg_markup as clean_ggg_markup,
)
from gamedata.ee2_parsers import (  # noqa: E402
    ensure_upstream_cache as ensure_upstream_cache,
)
from gamedata.ee2_parsers import (  # noqa: E402
    gen_type_id_to_side as gen_type_id_to_side,
)
from gamedata.ee2_parsers import (  # noqa: E402
    infer_keyword_category as infer_keyword_category,
)
from gamedata.ee2_parsers import (  # noqa: E402
    map_base_to_poe2db_slug as map_base_to_poe2db_slug,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_augment_meta as parse_pob_augment_meta,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_essences as parse_pob_essences,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_gems as parse_pob_gems,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_granted_skills as parse_pob_granted_skills,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_quest_rewards as parse_pob_quest_rewards,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_skill_mechanics as parse_pob_skill_mechanics,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_skills as parse_pob_skills,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_spectres as parse_pob_spectres,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_uniques as parse_pob_uniques,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_veiled_mods as parse_pob_veiled_mods,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_verisium_crafts as parse_verisium_crafts,
)
from gamedata.schema import init_schema  # noqa: E402


def build_database(
    repoe_dir: Path,
    ee2_data_dir: Path,
    pob_data_dir: Path,
    bundled_dir: Path,
    out_sqlite: Path,
) -> dict[str, str]:
    base_items_raw = json.loads((repoe_dir / "base_items.min.json").read_text(encoding="utf-8"))
    mods_raw = json.loads((repoe_dir / "mods.min.json").read_text(encoding="utf-8"))
    keywords_raw = json.loads((repoe_dir / "keywords.min.json").read_text(encoding="utf-8"))
    augments_raw = json.loads((repoe_dir / "augments.min.json").read_text(encoding="utf-8"))
    skill_gems_raw = json.loads((repoe_dir / "skill_gems.min.json").read_text(encoding="utf-8"))

    with gzip.open(bundled_dir / "modsview_weights.json.gz", "rt", encoding="utf-8") as gz:
        modsview = json.loads(gz.read())
    overrides = json.loads((bundled_dir / "weights_overrides.json").read_text(encoding="utf-8"))
    mechanics_facts = json.loads((bundled_dir / "mechanics_facts.json").read_text(encoding="utf-8"))

    live_names, ee2_by_name = load_ee2_live_index(ee2_data_dir)
    ee2_icons = extract_ee2_icon_maps(ee2_data_dir)

    out_sqlite.parent.mkdir(parents=True, exist_ok=True)
    if out_sqlite.exists():
        out_sqlite.unlink()

    conn = sqlite3.connect(out_sqlite)
    cur = init_schema(conn)

    fts_rows: list[tuple[str, str, str, str, str]] = []
    blacklist_names = set(overrides.get("dormant_poe1_currencies_blacklist") or [])
    blacklist_compact = {re.sub(r"[^a-z0-9]+", "", n.lower()) for n in blacklist_names}
    removed_set = set(overrides.get("removed_levers_in_patch") or [])

    kw_rows, kw_fts = build_keyword_rows(
        keywords_raw, blacklist_names, blacklist_compact, removed_set
    )
    fts_rows.extend(kw_fts)
    cur.executemany("INSERT INTO keywords VALUES (?, ?, ?, ?, ?)", kw_rows)

    mf_rows, mf_fts = build_mechanics_fact_rows(mechanics_facts)
    fts_rows.extend(mf_fts)
    cur.executemany("INSERT INTO mechanics_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", mf_rows)

    pob_gems = parse_pob_gems(pob_data_dir / "Gems.lua")
    pob_skills = parse_pob_skills(pob_data_dir / "Skills")
    gem_rows, gem_fts = build_gem_rows(
        pob_gems,
        pob_skills,
        skill_gems_raw,
        live_names,
        ee2_by_name,
        base_items_raw=base_items_raw,
        ee2_gem_icons=ee2_icons.get("GEM"),
    )
    fts_rows.extend(gem_fts)
    cur.executemany(
        "INSERT INTO gems VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", gem_rows
    )

    unique_rows = parse_pob_uniques(
        pob_data_dir / "Uniques",
        live_names,
        ee2_unique_icons=ee2_icons.get("UNIQUE"),
    )
    cur.executemany("INSERT INTO uniques VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", unique_rows)
    for uid, uname, btype, scat, _rl, imps, exps, _is_live, _dds, _leaf in unique_rows:
        exp_text = "; ".join(json.loads(exps))
        imp_text = "; ".join(json.loads(imps))
        fts_rows.append(
            ("unique", uid, uname, scat, f"{uname} ({btype}, {scat}): {imp_text} | {exp_text}")
        )

    base_rows, base_fts = build_base_item_rows(
        base_items_raw, mods_raw, live_names, blacklist_names, removed_set
    )
    fts_rows.extend(base_fts)
    cur.executemany("INSERT INTO base_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", base_rows)

    pob_aug_meta = parse_pob_augment_meta(pob_data_dir / "ModRunes.lua")
    aug_rows, aug_fts = build_augment_rows(
        augments_raw, base_items_raw, live_names, pob_augment_meta=pob_aug_meta
    )
    fts_rows.extend(aug_fts)
    cur.executemany(
        "INSERT INTO augments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", aug_rows
    )

    mod_tier_rows, essence_forced_by_currency, alloy_forced_by_currency = build_mod_tier_rows(
        modsview, mods_raw, overrides
    )
    for v_row in parse_pob_veiled_mods(pob_data_dir / "ModVeiled.lua"):
        mod_tier_rows.append(v_row)
        fts_rows.append(
            (
                "mod_tier",
                v_row[0],
                f"{v_row[22]} (Abyssal_Unveiled)",
                "crafting",
                f"Unveiled PoE2 modifier ({v_row[14]}, {v_row[7]}): {v_row[22]}",
            )
        )
    cur.executemany(
        "INSERT OR REPLACE INTO mod_tiers VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        mod_tier_rows,
    )

    pob_essences = parse_pob_essences(pob_data_dir / "Essence.lua")
    lever_rows, lever_fts = build_crafting_lever_rows(
        base_items_raw,
        live_names,
        blacklist_names,
        removed_set,
        essence_forced_by_currency,
        alloy_forced_by_currency,
        pob_essences,
    )
    fts_rows.extend(lever_fts)
    cur.executemany(
        "INSERT INTO crafting_levers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", lever_rows
    )

    rf_rows = parse_verisium_crafts(pob_data_dir / "VerisiumCrafts.lua")
    rf_rows.extend(build_remnant_recipe_rows(ee2_data_dir / "remnants.json"))
    cur.executemany("INSERT OR REPLACE INTO runeforge_recipes VALUES (?, ?, ?, ?)", rf_rows)

    zh_seed = _resolve_zh_localization_seed(bundled_dir)
    zh_name_rows, entity_alias_rows, zh_by_en_lower, zh_mod_rows = load_zh_localization_rows(
        zh_seed
    )
    cur.executemany("INSERT OR REPLACE INTO zh_build_names VALUES (?, ?, ?)", zh_name_rows)
    cur.executemany("INSERT OR REPLACE INTO entity_names VALUES (?, ?, ?, ?)", entity_alias_rows)
    cur.executemany("INSERT OR REPLACE INTO zh_item_modifiers VALUES (?, ?)", zh_mod_rows)

    skill_mech_rows = parse_pob_skill_mechanics(pob_data_dir / "Skills")
    cur.executemany(
        "INSERT OR REPLACE INTO skill_mechanics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        skill_mech_rows,
    )

    granted_skill_rows = parse_pob_granted_skills(pob_data_dir / "Skills")
    cur.executemany(
        "INSERT OR REPLACE INTO granted_skills VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        granted_skill_rows,
    )

    spectre_rows = parse_pob_spectres(pob_data_dir / "Spectres.lua")
    cur.executemany(
        "INSERT OR REPLACE INTO spectres VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        spectre_rows,
    )
    for sp_row in spectre_rows:
        sp_id, sp_name, sp_cat, sp_spirit, comp_pct = sp_row[:5]
        locs = ", ".join(json.loads(sp_row[10]))
        fts_rows.append(
            (
                "spectre",
                sp_id,
                sp_name,
                sp_cat,
                f"{sp_name} ({sp_cat}): Spectre Spirit={sp_spirit}, Companion={comp_pct}%, "
                f"spawns={locs}",
            )
        )

    quest_rows = parse_pob_quest_rewards(pob_data_dir / "QuestRewards.lua")
    cur.executemany(
        "INSERT OR REPLACE INTO quest_rewards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        quest_rows,
    )
    for q_row in quest_rows:
        qk, _act_i, act_lbl, area, alvl, qsrc, rkind, st_txt, _opts_j, _qp = q_row
        fts_rows.append(
            (
                "quest_reward",
                qk,
                f"{act_lbl}: {area} ({qsrc})",
                "campaign",
                f"Permanent campaign quest reward ({rkind}, area lv {alvl}): {st_txt}",
            )
        )

    ref_price_rows = build_reference_price_rows(overrides)
    cur.executemany(
        "INSERT OR REPLACE INTO reference_crafting_prices VALUES (?, ?, ?)", ref_price_rows
    )

    cur.executemany("INSERT INTO knowledge_fts VALUES (?, ?, ?, ?, ?)", fts_rows)
    cjk_fts_rows = [
        (
            dt,
            did,
            title,
            " ".join(sorted(zh_by_en_lower.get(title.lower(), ()))),
            cat,
        )
        for dt, did, title, cat, _body in fts_rows
        if dt != "mod_tier"
    ]
    cur.executemany("INSERT INTO knowledge_cjk_fts VALUES (?, ?, ?, ?, ?)", cjk_fts_rows)

    counts = {
        "patch": POE2_PATCH,
        "client_version": "4.5.4.3",
        "generated_at": datetime.now(UTC).isoformat(),
        "keywords_count": str(len(kw_rows)),
        "mechanics_facts_count": str(len(mf_rows)),
        "gems_count": str(len(gem_rows)),
        "uniques_count": str(len(unique_rows)),
        "base_items_count": str(len(base_rows)),
        "augments_count": str(len(augments_raw) if not aug_rows else len(aug_rows)),
        "mod_tiers_count": str(len(mod_tier_rows)),
        "crafting_levers_count": str(len(lever_rows)),
        "runeforge_recipes_count": str(len(rf_rows)),
        "skill_mechanics_count": str(len(skill_mech_rows)),
        "granted_skills_count": str(len(granted_skill_rows)),
        "spectres_count": str(len(spectre_rows)),
        "quest_rewards_count": str(len(quest_rows)),
        "zh_build_names_count": str(len(zh_name_rows)),
        "entity_names_count": str(len(entity_alias_rows)),
        "zh_item_modifiers_count": str(len(zh_mod_rows)),
        "reference_crafting_prices_count": str(len(ref_price_rows)),
        "fts_docs_count": str(len(fts_rows)),
    }
    cur.executemany("INSERT INTO meta VALUES (?, ?)", list(counts.items()))

    conn.commit()
    cur.execute("VACUUM")
    conn.close()
    return counts


_ZH_SEED_VERSION_RE = re.compile(r"^zh_localization_(\d+(?:\.\d+)*)\.json\.gz$")


def _zh_seed_sort_key(path: Path) -> tuple[int, tuple[int, ...], str]:
    match = _ZH_SEED_VERSION_RE.match(path.name)
    if match is None:
        return (0, (), path.name)
    return (1, tuple(int(part) for part in match.group(1).split(".")), path.name)


def _resolve_zh_localization_seed(bundled_dir: Path, patch: str = POE2_PATCH) -> Path:
    exact = bundled_dir / f"zh_localization_{patch}.json.gz"
    if exact.is_file():
        return exact
    unversioned = bundled_dir / "zh_localization.json.gz"
    if unversioned.is_file():
        return unversioned
    candidates = sorted(
        (p for p in bundled_dir.glob("zh_localization_*.json.gz") if p.is_file()),
        key=_zh_seed_sort_key,
        reverse=True,
    )
    if candidates:
        print(
            f"[sync_gamedata] WARNING: {exact.name} not found; falling back to "
            f"{candidates[0].name}. Run scripts/sync_build_names_zh.py for patch {patch}.",
            file=sys.stderr,
        )
        return candidates[0]
    return exact


def _prune_stale_gamedata_dbs(out_path: Path) -> list[Path]:
    """Remove older sibling `poe2_*.sqlite` DBs when writing a new patch DB into data/."""
    removed: list[Path] = []
    if not re.match(r"^poe2_\d+(?:\.\d+)*\.sqlite$", out_path.name):
        return removed
    for sib in sorted(out_path.parent.glob("poe2_*.sqlite")):
        if sib.resolve() == out_path.resolve() or not sib.is_file():
            continue
        if re.match(r"^poe2_\d+(?:\.\d+)*\.sqlite$", sib.name):
            sib.unlink()
            removed.append(sib)
    return removed


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Build PoE2 {POE2_PATCH} SQLite + FTS5 database")
    parser.add_argument("--bundled-dir", type=Path, default=BUNDLED_DATA_DIR)
    parser.add_argument("--cache-dir", type=Path, default=get_cache_dir() / "gamedata_upstream")
    parser.add_argument("--pob-data-dir", type=Path, default=get_pob2_paths().src_dir / "Data")
    parser.add_argument("--out", type=Path, default=get_target_gamedata_db_path())
    args = parser.parse_args()

    repoe_dir, ee2_data_dir = ensure_upstream_cache(args.cache_dir)
    counts = build_database(repoe_dir, ee2_data_dir, args.pob_data_dir, args.bundled_dir, args.out)
    pruned = _prune_stale_gamedata_dbs(args.out)
    if pruned:
        print(f"Pruned stale gamedata DBs: {', '.join(p.name for p in pruned)}")
    print(f"Built {args.out} ({args.out.stat().st_size:,} bytes)")
    for k, v in counts.items():
        print(f"  {k:26s}: {v}")


if __name__ == "__main__":
    main()
