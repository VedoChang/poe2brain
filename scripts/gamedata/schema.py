# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""SQLite + FTS5 schema definition for `data/poe2_0.5.5.sqlite`."""

from __future__ import annotations

import sqlite3

SCHEMA_DDL = """
PRAGMA journal_mode = OFF;
PRAGMA synchronous = OFF;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE keywords (
    id TEXT PRIMARY KEY,
    term TEXT NOT NULL,
    definition_clean TEXT NOT NULL,
    definition_raw TEXT NOT NULL,
    category TEXT NOT NULL
);

CREATE TABLE mechanics_facts (
    slug TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    poe1_or_stale_trap TEXT NOT NULL,
    poe2_live_rule TEXT NOT NULL,
    formula_expr TEXT,
    source_ref TEXT NOT NULL,
    patch_verified TEXT NOT NULL
);

CREATE TABLE gems (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    gem_kind TEXT NOT NULL,
    color TEXT,
    support_tier INTEGER,
    max_copies_per_char INTEGER,
    tags_json TEXT NOT NULL,
    req_weights_json TEXT NOT NULL,
    recommended_supports_json TEXT NOT NULL,
    description TEXT,
    quality_stats_json TEXT NOT NULL,
    alt_quality_stats_json TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL,
    dds_file TEXT,
    art_leaf TEXT
);
CREATE INDEX idx_gems_dds ON gems(lower(dds_file));

CREATE TABLE uniques (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_type TEXT NOT NULL,
    slot_category TEXT NOT NULL,
    req_level INTEGER,
    implicits_json TEXT NOT NULL,
    explicits_json TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL,
    dds_file TEXT,
    art_leaf TEXT
);
CREATE INDEX idx_uniques_dds ON uniques(lower(dds_file));
CREATE INDEX idx_uniques_leaf ON uniques(lower(art_leaf));

CREATE TABLE base_items (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    item_class TEXT NOT NULL,
    poe2db_slug TEXT,
    drop_level INTEGER NOT NULL,
    max_prefixes INTEGER NOT NULL,
    max_suffixes INTEGER NOT NULL,
    tags_json TEXT NOT NULL,
    implicits_json TEXT NOT NULL,
    properties_json TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL
);

CREATE TABLE augments (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    augment_type TEXT NOT NULL,
    required_level INTEGER NOT NULL,
    limit_count INTEGER,
    limit_id TEXT,
    is_ancient_augment INTEGER NOT NULL DEFAULT 0,
    is_socket_bound INTEGER NOT NULL,
    socket_rules_json TEXT NOT NULL DEFAULT '{}',
    slot_effects_json TEXT NOT NULL,
    bonded_effects_json TEXT NOT NULL,
    description TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL,
    dds_file TEXT,
    art_leaf TEXT
);
CREATE INDEX idx_augments_dds ON augments(lower(dds_file));

CREATE TABLE mod_tiers (
    row_id TEXT PRIMARY KEY,
    base_group_slug TEXT NOT NULL,
    source_pool TEXT NOT NULL,
    mod_id TEXT NOT NULL,
    mod_type TEXT NOT NULL,
    family_id TEXT NOT NULL,
    families_json TEXT NOT NULL,
    affix_side TEXT NOT NULL,
    affix_name TEXT NOT NULL,
    internal_rank_asc INTEGER NOT NULL,
    display_tier INTEGER NOT NULL,
    required_level INTEGER NOT NULL,
    weight INTEGER NOT NULL,
    weight_confidence TEXT NOT NULL,
    boss_tag TEXT,
    currency_name TEXT,
    is_alloy INTEGER NOT NULL DEFAULT 0,
    removes_mod INTEGER NOT NULL DEFAULT 0,
    adds_tags_json TEXT NOT NULL,
    spawn_weights_json TEXT NOT NULL,
    mod_tags_json TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    stat_text TEXT NOT NULL
);
CREATE INDEX idx_mod_tiers_slug_pool_side
    ON mod_tiers(base_group_slug, source_pool, affix_side);
CREATE INDEX idx_mod_tiers_mod_id ON mod_tiers(mod_id);
CREATE INDEX idx_mod_tiers_type ON mod_tiers(base_group_slug, mod_type);
CREATE INDEX idx_mod_tiers_family ON mod_tiers(base_group_slug, family_id);

CREATE TABLE crafting_levers (
    lever_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    metadata_id TEXT,
    category TEXT NOT NULL,
    is_active_drop_in_patch INTEGER NOT NULL,
    applies_to_rarities TEXT NOT NULL,
    target_classes_json TEXT NOT NULL,
    max_item_level INTEGER,
    min_mod_level_floor INTEGER,
    omen_side_constraint TEXT,
    omen_boss_constraint TEXT,
    forced_mods_json TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE runeforge_recipes (
    recipe_id TEXT PRIMARY KEY,
    inputs_json TEXT NOT NULL,
    output_item TEXT NOT NULL,
    category TEXT NOT NULL
);

CREATE TABLE zh_build_names (
    category TEXT NOT NULL,
    en_name TEXT NOT NULL,
    zh_name TEXT NOT NULL,
    PRIMARY KEY (category, en_name)
);

CREATE TABLE entity_names (
    category TEXT NOT NULL,
    en_name TEXT NOT NULL,
    locale TEXT NOT NULL,
    zh_name TEXT NOT NULL,
    PRIMARY KEY (category, en_name, locale, zh_name)
);
CREATE INDEX idx_entity_names_zh ON entity_names(zh_name);
CREATE INDEX idx_entity_names_en ON entity_names(lower(en_name));

CREATE TABLE zh_item_modifiers (
    zh_template TEXT PRIMARY KEY,
    en_template TEXT NOT NULL
);

CREATE TABLE reference_crafting_prices (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    exalted REAL NOT NULL
);

CREATE TABLE skill_mechanics (
    skill_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    cast_time REAL,
    crit_chance REAL,
    spirit_res_l1 INTEGER,
    spirit_res_l20 INTEGER,
    mana_cost_l1 INTEGER,
    mana_cost_l20 INTEGER,
    cooldown REAL,
    skill_types_json TEXT NOT NULL,
    stat_sets_json TEXT NOT NULL
);
CREATE INDEX idx_skill_mechanics_name ON skill_mechanics(lower(name));

CREATE TABLE granted_skills (
    skill_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    description TEXT NOT NULL,
    base_effectiveness REAL,
    base_multiplier_l20 REAL,
    cooldown REAL,
    constant_stats_json TEXT NOT NULL
);
CREATE INDEX idx_granted_skills_name ON granted_skills(lower(name));

CREATE TABLE spectres (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    monster_category TEXT NOT NULL,
    spectre_spirit INTEGER,
    companion_spirit_pct REAL,
    life_mult REAL NOT NULL,
    damage_mult REAL NOT NULL,
    attack_time REAL NOT NULL,
    move_speed INTEGER NOT NULL,
    resists_json TEXT NOT NULL,
    spawn_locations_json TEXT NOT NULL,
    monster_tags_json TEXT NOT NULL,
    skills_json TEXT NOT NULL
);

CREATE TABLE quest_rewards (
    quest_key TEXT PRIMARY KEY,
    act INTEGER NOT NULL,
    act_label TEXT NOT NULL,
    area TEXT NOT NULL,
    area_level INTEGER NOT NULL,
    source TEXT NOT NULL,
    reward_kind TEXT NOT NULL,
    stat_text TEXT NOT NULL,
    options_json TEXT NOT NULL,
    quest_points INTEGER NOT NULL
);

CREATE VIRTUAL TABLE knowledge_fts USING fts5(
    doc_type,
    doc_id,
    title,
    category,
    body,
    tokenize = 'porter unicode61'
);

CREATE VIRTUAL TABLE knowledge_cjk_fts USING fts5(
    doc_type,
    doc_id,
    title,
    zh_names,
    category,
    tokenize = 'trigram'
);
"""


def init_schema(conn: sqlite3.Connection) -> sqlite3.Cursor:
    """Create all gamedata tables, indexes, and FTS5 virtual tables on `conn`."""
    cur = conn.cursor()
    cur.executescript(SCHEMA_DDL)
    return cur
