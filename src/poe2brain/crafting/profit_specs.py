# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.models.common import AffixSide, Poe2Model
from poe2brain.models.items import ItemRarity

BudgetTier = Literal["low", "mid", "high"]

CraftStageKind = Literal[
    "magic_opener",
    "planner",
    "essence_regal",
    "regal_step",
    "pad_mods",
    "fracture_lock",
    "crystallisation_swap",
    "desecration_unveil",
    "targeted_slam",
    "chance_unique",
    "runeforge_recipe",
]


class MarketQuerySpec(Poe2Model):
    category: str | None = None
    base_type: str | None = None
    unique_name: str | None = None
    rarity: Literal["normal", "magic", "rare", "nonunique", "unique"] = "nonunique"
    min_ilvl: int | None = None
    min_es: int | None = None
    min_spirit: int | None = None
    min_rune_sockets: int | None = None
    stat_filters: list[tuple[str, float | None, float | None]] = Field(default_factory=list)
    match_any_explicit_domain: bool = True
    economy_query: str | None = None
    fallback_price_ex: float = 5.0
    fallback_liquidity_count: int = 10


class CraftStageSpec(Poe2Model):
    kind: CraftStageKind
    description: str
    lever: str | None = None
    secondary_lever: str | None = None
    omens: list[str] = Field(default_factory=list)
    target_mod: str | dict[str, Any] | None = None
    target_mods: list[str | dict[str, Any]] = Field(default_factory=list)
    pad_side: AffixSide | None = None
    pad_count: int = 1
    accept_any_roll: bool = False
    reset_with_omen_of_light: bool = True
    fixed_probability: float | None = None
    runeforge_source_base: str | None = None
    runeforge_variant_prob: float = 1.0


class CraftRecipeSpec(Poe2Model):
    recipe_id: str
    name: str
    budget_tier: BudgetTier
    archetype: str
    base_type: str
    ilvl: int = 81
    starting_rarity: ItemRarity = ItemRarity.NORMAL
    base_market: MarketQuerySpec
    exit_market: MarketQuerySpec
    stages: list[CraftStageSpec] = Field(default_factory=list)
    target_mods: list[str | dict[str, Any]] = Field(default_factory=list)
    live_trade_priority: int = 10
    query_live_base: bool = False
    notes: str = ""


class MarketQuoteSummary(Poe2Model):
    source: Literal["live_trade2_securable", "economy_service", "reference_benchmark"]
    selected_price_ex: float
    securable_min_ex: float | None = None
    securable_p10_ex: float | None = None
    securable_median_ex: float | None = None
    overall_min_ex: float | None = None
    total_active_listings: int = 0
    securable_count_fetched: int = 0
    trade_url: str | None = None
    fixer_warnings: list[str] = Field(default_factory=list)


class RecipeExecutionStep(Poe2Model):
    step_index: int
    stage_kind: str
    action: str
    instruction: str
    step_unit_cost_ex: float
    step_hit_probability: float
    expected_stage_cost_ex: float
    on_miss: str


class CraftProfitEvaluation(Poe2Model):
    rank: int = 0
    recipe_id: str
    name: str
    budget_tier: BudgetTier
    effective_budget_tier: BudgetTier
    archetype: str
    base_type: str
    ilvl: int
    league: str = DEFAULT_LEAGUE
    divine_rate_ex: float
    unit_base_cost_ex: float
    expected_bases_used: float
    base_cost_ex: float
    expected_craft_cost_ex: float
    expected_cost_exalted: float
    expected_cost_divine: float
    p50_ex: float
    p80_ex: float
    p95_ex: float
    p80_drawdown_ex: float
    p80_overrun_ex: float
    p80_profit_ex: float
    exit_price_ex: float
    exit_price_divine: float
    expected_profit_ex: float
    profit_divine: float
    expected_roi_pct: float
    success_probability_per_base: float
    breakeven_hit_rate: float
    risk_adjusted_score_ex: float
    competition_level: Literal["low", "medium", "high"] = "medium"
    niche_score: float = 0.0
    margin_tier: Literal["high_margin", "solid", "thin", "negative"] = "solid"
    base_market_quote: MarketQuoteSummary
    exit_market_quote: MarketQuoteSummary
    planner_naive_cost_ex: float | None = None
    execution_steps: list[RecipeExecutionStep] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CraftProfitScanReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    divine_rate_ex: float
    chaos_rate_ex: float
    price_source: str
    live_trade_queries_used: int = 0
    total_recipes_evaluated: int = 0
    profitable_count: int = 0
    top_overall: list[CraftProfitEvaluation] = Field(default_factory=list)
    top_by_tier: dict[str, list[CraftProfitEvaluation]] = Field(default_factory=dict)
    evaluations: list[CraftProfitEvaluation] = Field(default_factory=list)
    price_anomalies_sanitized: list[str] = Field(default_factory=list)


def default_curated_recipes() -> list[CraftRecipeSpec]:
    """Curated Patch 0.5.5 recipes across Low (<5 Div), Mid (5-40 Div), and High (40+ Div)."""
    return [
        # 1. LOW BUDGET (<5 Div): ilvl 82 Sekhema Sandals 35% MS + Greater Essence ES
        CraftRecipeSpec(
            recipe_id="sekhema_boots_35ms_es",
            name="Sekhema Sandals (ilvl 82): 35% Movement Speed + High Energy Shield",
            budget_tier="low",
            archetype="Tiered Basic Floor Culling + Deterministic Greater Essence",
            base_type="Sekhema Sandals",
            ilvl=82,
            live_trade_priority=1,
            base_market=MarketQuerySpec(
                category="armour.boots",
                base_type="Sekhema Sandals",
                rarity="normal",
                min_ilvl=82,
                fallback_price_ex=25.0,
            ),
            exit_market=MarketQuerySpec(
                category="armour.boots",
                min_es=220,
                stat_filters=[("Movement Speed", 35, None)],
                fallback_price_ex=1800.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Roll 35% Movement Speed (T1, ilvl 82) via floor=70 orbs",
                    lever="Perfect Orb of Transmutation",
                    secondary_lever="Perfect Orb of Augmentation",
                    target_mod="MovementVelocity6",
                ),
                CraftStageSpec(
                    kind="essence_regal",
                    description="Guarantee (68-79)% increased Energy Shield (Magic -> Rare)",
                    lever="Greater Essence of Enhancement",
                ),
                CraftStageSpec(
                    kind="targeted_slam",
                    description="Slam open prefix for flat/hybrid ES (floor=35)",
                    lever="Greater Exalted Orb",
                    omens=["Omen of Sinistral Exaltation"],
                    accept_any_roll=True,
                ),
                CraftStageSpec(
                    kind="targeted_slam",
                    description="Fill high-tier resistance/attribute suffix (floor=35)",
                    lever="Greater Exalted Orb",
                    accept_any_roll=True,
                ),
            ],
            notes=(
                "Perfect Transmutation/Augmentation (floor=70) culls sub-70 tiers while keeping "
                "the highest eligible tier of low-cap Boots_int prefix families (GGG floor "
                "exemption), yielding a 1/6 (16.7%) 35% MS hit rate per prefix roll."
            ),
        ),
        # 2. LOW/MID BUDGET: 2-Socket ES Boots Deterministic 30% MS + 60% Augment Effect
        CraftRecipeSpec(
            recipe_id="boots_30ms_60augment_2s",
            name="2-Socket Sekhema Sandals: 30% MS + 60% Socketed Augment Effect",
            budget_tier="low",
            archetype="Dual Corrupted Essence + Sinistral/Dextral Crystallisation",
            base_type="Sekhema Sandals",
            ilvl=80,
            live_trade_priority=2,
            base_market=MarketQuerySpec(
                category="armour.boots",
                rarity="rare",
                min_ilvl=78,
                min_es=180,
                min_rune_sockets=2,
                fallback_price_ex=180.0,
            ),
            exit_market=MarketQuerySpec(
                category="armour.boots",
                min_es=160,
                min_rune_sockets=2,
                stat_filters=[
                    ("Movement Speed", 30, None),
                    ("effect of Socketed Augment Items", 55, None),
                ],
                fallback_price_ex=3600.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Open 2-Socket Sekhema Sandals to Magic with a disposable Prefix",
                    lever="Orb of Transmutation",
                    accept_any_roll=True,
                ),
                CraftStageSpec(
                    kind="essence_regal",
                    description="Guarantee +(31-35)% Lightning Resistance Suffix (Magic -> Rare)",
                    lever="Greater Essence of Grounding",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Ensure 2 disposable Prefixes while Resistance Suffix stays safe",
                    pad_side=AffixSide.PREFIX,
                    pad_count=2,
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #1 & force 60% Socketed Augment Effect Suffix",
                    lever="Essence of Horror",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #2 & force 30% Movement Speed Prefix",
                    lever="Essence of Hysteria",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="targeted_slam",
                    description="Slam open Prefix for Local % / Flat Energy Shield",
                    lever="Greater Exalted Orb",
                    omens=["Omen of Sinistral Exaltation"],
                    accept_any_roll=True,
                ),
            ],
            notes=(
                "100% deterministic 30% Movement Speed + 60% Socketed Augment Effect + "
                "+(31-35)% Lightning Res on 2-Rune-Socket ES Boots via Sinistral Crystallisation."
            ),
        ),
        # 3. LOW BUDGET (<5 Div): Deterministic +6 All Spell Skills + Cast Speed + Mana Staff
        CraftRecipeSpec(
            recipe_id="staff_plus6_spell_archmage",
            name="Paralysing Staff (ilvl 81): +6 All Spell Skills + (38-43)% Cast Speed + Mana",
            budget_tier="low",
            archetype="Cross-Side Sinistral Crystallisation + Perfect Essence + Celestial Alloy",
            base_type="Paralysing Staff",
            ilvl=81,
            live_trade_priority=3,
            base_market=MarketQuerySpec(
                category="weapon.staff",
                rarity="normal",
                min_ilvl=81,
                fallback_price_ex=15.0,
            ),
            exit_market=MarketQuerySpec(
                category="weapon.staff",
                stat_filters=[
                    ("Level of all Spell Skills", 5, None),
                    ("Cast Speed", 35, None),
                    ("maximum Mana", 135, None),
                    ("Spell Damage per 100 maximum Mana", 4, None),
                ],
                fallback_price_ex=4500.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Open Magic base with any Prefix so Greater Essence lands cleanly",
                    lever="Orb of Transmutation",
                    accept_any_roll=True,
                ),
                CraftStageSpec(
                    kind="essence_regal",
                    description="Guarantee (38-43)% increased Cast Speed Suffix (Magic -> Rare)",
                    lever="Greater Essence of Alacrity",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Ensure 2 disposable Prefixes exist for cross-side Sinistral swaps",
                    pad_side=AffixSide.PREFIX,
                    pad_count=2,
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove 1 disposable Prefix & force +5 All Spell Skills Suffix",
                    lever="Perfect Essence of Sorcery",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description=(
                        "Remove remaining disposable Prefix & force +1 All Spell Skills + "
                        "(142-188) Mana Prefix"
                    ),
                    lever="Celestial Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description="Unveil Kurgal (4-5)% Spell Damage per 100 Max Mana Prefix (100%)",
                    lever="Preserved Jawbone",
                    omens=["Omen of the Blackblooded", "Omen of Sinistral Necromancy"],
                    target_mod={
                        "query": "Spell Damage per 100 maximum Mana",
                        "source_pool": "desecrated",
                    },
                ),
            ],
            notes=(
                "Cross-side Omen of Sinistral Crystallisation removes disposable Prefixes while "
                "Perfect Essence of Sorcery (+5 Spell) & Celestial Alloy (+1 Spell + Mana) land "
                "with 100% determinism and 0% risk to Cast Speed!"
            ),
        ),
        # 4. MID BUDGET (5-40 Div): Galvanic Wand +6 Lightning Spell + Cast Speed + Mana + Ele Dmg
        CraftRecipeSpec(
            recipe_id="wand_plus6_lightning_archmage",
            name=(
                "Galvanic Wand (ilvl 81): +5 Lightning & +1 All Spell (+6) + "
                "Cast Speed + Mana + Ele Dmg"
            ),
            budget_tier="mid",
            archetype="Tag-Culled Base + Cross-Side Sinistral Alloys + Amanamu Desecration",
            base_type="Galvanic Wand",
            ilvl=81,
            live_trade_priority=4,
            base_market=MarketQuerySpec(
                category="weapon.wand",
                base_type="Galvanic Wand",
                rarity="normal",
                min_ilvl=81,
                fallback_price_ex=10.0,
            ),
            exit_market=MarketQuerySpec(
                category="weapon.wand",
                stat_filters=[
                    ("Level of all Lightning Spell Skills", 5, None),
                    ("Level of all Spell Skills", 1, None),
                    ("Cast Speed", 25, None),
                    ("Elemental Damage", 70, None),
                ],
                fallback_price_ex=9800.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description=(
                        "Roll +5 Lightning Spell Skills on tag-culled Galvanic Wand "
                        "(abandon missed bases)"
                    ),
                    lever="Perfect Orb of Transmutation",
                    secondary_lever="Greater Orb of Augmentation",
                    target_mod="GlobalLightningSpellGemsLevelWeapon5",
                ),
                CraftStageSpec(
                    kind="regal_step",
                    description="Upgrade Magic -> Rare forcing a disposable Prefix",
                    lever="Regal Orb",
                    omens=["Omen of Sinistral Coronation"],
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Ensure 2 disposable Prefixes (protecting +5 Lightning Suffix)",
                    pad_side=AffixSide.PREFIX,
                    pad_count=2,
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description=(
                        "Remove Prefix #1 & force (26-31)% Cast Speed + (7-11)% Extra Cold Suffix"
                    ),
                    lever="Transcendent Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description=(
                        "Remove Prefix #2 & force +1 All Spell Skills + (142-188) Mana Prefix"
                    ),
                    lever="Celestial Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description="Unveil Amanamu (74-89)% Elemental Damage Prefix (100% 3-of-3)",
                    lever="Preserved Jawbone",
                    omens=["Omen of the Liege", "Omen of Sinistral Necromancy"],
                    target_mod={"query": "Elemental Damage", "source_pool": "desecrated"},
                ),
            ],
            notes=(
                "Galvanic Wand's native no_fire/cold/chaos/phys_spell_mods tags shrink the "
                "Perfect Transmutation pool from 10,050 to 8,050 (+25% hit rate), followed by 3 "
                "100%-deterministic Alloy & Boss-Bone steps without needing a Fracturing Orb."
            ),
        ),
        # 5. MID BUDGET (5-40 Div): ilvl 75 Solar Amulet +3 Spell Skills + Global Defences
        CraftRecipeSpec(
            recipe_id="amulet_plus3_spell_defences",
            name=(
                "Solar Amulet (ilvl 75): +3 All Spell Skills + (20-30)% Global Defences + Body ES%"
            ),
            budget_tier="mid",
            archetype="ilvl-75 Pool Cap + Perfect Essence of Enhancement + Kurgal Desecration",
            base_type="Solar Amulet",
            ilvl=75,
            live_trade_priority=5,
            base_market=MarketQuerySpec(
                category="accessory.amulet",
                base_type="Solar Amulet",
                rarity="normal",
                min_ilvl=75,
                fallback_price_ex=12.0,
            ),
            exit_market=MarketQuerySpec(
                category="accessory.amulet",
                stat_filters=[
                    ("Level of all Spell Skills", 3, None),
                    ("Global Armour, Evasion and Energy Shield", 20, None),
                    ("Energy Shield from Equipped Body Armour", 35, None),
                ],
                fallback_price_ex=9500.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description=(
                        "Roll +3 All Spell Skills on ilvl 75 Solar Amulet "
                        "(blocks ilvl 80-82 dilution)"
                    ),
                    lever="Perfect Orb of Transmutation",
                    secondary_lever="Greater Orb of Augmentation",
                    target_mod="GlobalSpellGemsLevel3",
                ),
                CraftStageSpec(
                    kind="regal_step",
                    description="Upgrade Magic -> Rare adding 1 disposable Prefix",
                    lever="Regal Orb",
                    omens=["Omen of Sinistral Coronation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description=(
                        "Replace disposable Prefix with (20-30)% Global Defences "
                        "(0% risk to +3 Spell)"
                    ),
                    lever="Perfect Essence of Enhancement",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description=(
                        "Unveil Kurgal (35-50)% Energy Shield from Equipped Body Armour (100%)"
                    ),
                    lever="Preserved Collarbone",
                    omens=["Omen of the Blackblooded", "Omen of Sinistral Necromancy"],
                    target_mod={
                        "query": "Energy Shield from Equipped Body Armour",
                        "source_pool": "desecrated",
                    },
                ),
                CraftStageSpec(
                    kind="targeted_slam",
                    description="Slam high-tier Suffix (Resists/Attr/Crit) via Greater Exalted Orb",
                    lever="Greater Exalted Orb",
                    accept_any_roll=True,
                ),
            ],
            notes=(
                "Capping Solar Amulet at ilvl 75 unlocks +3 Spell Skills (req_lvl=75) while "
                "blocking 8,850 weight of ilvl 80-82 mana/resist/attribute tiers!"
            ),
        ),
        # 6. MID BUDGET (5-40 Div): ilvl 75 Stellar Amulet +3 Projectile Skills + Global Defences
        CraftRecipeSpec(
            recipe_id="amulet_plus3_proj_defences",
            name=(
                "Stellar Amulet (ilvl 75): +3 Projectile Skills + "
                "(20-30)% Global Defences + Body ES%"
            ),
            budget_tier="mid",
            archetype="ilvl-75 Pool Cap + Perfect Essence of Enhancement + Kurgal Desecration",
            base_type="Stellar Amulet",
            ilvl=75,
            live_trade_priority=6,
            base_market=MarketQuerySpec(
                category="accessory.amulet",
                base_type="Stellar Amulet",
                rarity="normal",
                min_ilvl=75,
                fallback_price_ex=15.0,
            ),
            exit_market=MarketQuerySpec(
                category="accessory.amulet",
                stat_filters=[
                    ("Level of all Projectile Skills", 3, None),
                    ("Global Armour, Evasion and Energy Shield", 20, None),
                    ("Energy Shield from Equipped Body Armour", 35, None),
                ],
                fallback_price_ex=9000.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Roll +3 All Projectile Skills on ilvl 75 Stellar Amulet",
                    lever="Perfect Orb of Transmutation",
                    secondary_lever="Greater Orb of Augmentation",
                    target_mod="GlobalProjectileSkillGemLevel3",
                ),
                CraftStageSpec(
                    kind="regal_step",
                    description="Upgrade Magic -> Rare adding 1 disposable Prefix",
                    lever="Regal Orb",
                    omens=["Omen of Sinistral Coronation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Force (20-30)% Global Defences Prefix (Sinistral Crystallisation)",
                    lever="Perfect Essence of Enhancement",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description="Unveil Kurgal (35-50)% ES from Body Armour Prefix (100%)",
                    lever="Preserved Collarbone",
                    omens=["Omen of the Blackblooded", "Omen of Sinistral Necromancy"],
                    target_mod={
                        "query": "Energy Shield from Equipped Body Armour",
                        "source_pool": "desecrated",
                    },
                ),
            ],
            notes=(
                "Targets Bow/Crossbow/Spear ES/Hybrid builds needing attributes (+5-7 All Attr "
                "implicit) and +3 Projectile levels."
            ),
        ),
        # 7. MID BUDGET (5-40 Div): Feathered Raiment (ilvl 80) High-ES + Spirit + MoM Desecration
        CraftRecipeSpec(
            recipe_id="robe_high_es_spirit",
            name="Feathered Raiment (ilvl 80): +(45-61) Spirit + High Energy Shield + Kurgal MoM",
            budget_tier="mid",
            archetype="Spirit Prefix Opener + Greater Essence ES% + Kurgal MoM Desecration",
            base_type="Feathered Raiment",
            ilvl=80,
            live_trade_priority=7,
            base_market=MarketQuerySpec(
                category="armour.chest",
                base_type="Feathered Raiment",
                rarity="normal",
                min_ilvl=80,
                fallback_price_ex=20.0,
            ),
            exit_market=MarketQuerySpec(
                category="armour.chest",
                min_es=550,
                stat_filters=[("to Spirit", 45, None)],
                fallback_price_ex=6800.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Roll T1/T2 Spirit (+47-61 Spirit) via Perfect Transmute/Augment",
                    lever="Perfect Orb of Transmutation",
                    secondary_lever="Greater Orb of Augmentation",
                    target_mod="T2 to Spirit",
                ),
                CraftStageSpec(
                    kind="essence_regal",
                    description="Guarantee (68-79)% Local Energy Shield Prefix (Magic -> Rare)",
                    lever="Greater Essence of Enhancement",
                ),
                CraftStageSpec(
                    kind="targeted_slam",
                    description="Slam 3rd Prefix for Flat/Hybrid ES (Perfect Exalt + Sinistral)",
                    lever="Perfect Exalted Orb",
                    omens=["Omen of Sinistral Exaltation"],
                    target_mod="T3 maximum Energy Shield",
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description="Unveil Kurgal (10-20)% Damage taken from Mana before Life Suffix",
                    lever="Preserved Rib",
                    omens=["Omen of the Blackblooded", "Omen of Dextral Necromancy"],
                    target_mod={
                        "query": "Damage is taken from Mana before Life",
                        "source_pool": "desecrated",
                    },
                ),
            ],
            notes=(
                "Stacks Feathered Raiment's (5-10)% MoM implicit with Kurgal's (10-20)% MoM "
                "Desecrated suffix, +(47-61) Spirit, and dual/triple Energy Shield prefixes."
            ),
        ),
        # 8. HIGH BUDGET (40-200+ Div): Fractured Gemini Bow (+Additional Arrow) + +2 Attack
        CraftRecipeSpec(
            recipe_id="fractured_gemini_bow_extra_arrow",
            name=(
                "Gemini Bow (ilvl 82): Fractured Additional Arrow + +2 Attack Skills + Quiver Bonus"
            ),
            budget_tier="high",
            archetype="4-Mod 25% Fracture Lock + Perfect Essences + Kurgal Quiver Desecration",
            base_type="Gemini Bow",
            ilvl=82,
            live_trade_priority=8,
            base_market=MarketQuerySpec(
                category="weapon.bow",
                base_type="Gemini Bow",
                rarity="normal",
                min_ilvl=82,
                fallback_price_ex=45.0,
            ),
            exit_market=MarketQuerySpec(
                category="weapon.bow",
                base_type="Gemini Bow",
                stat_filters=[
                    ("Surpassing chance to fire an additional Arrow", 150, None),
                    ("Level of all Attack Skills", 2, None),
                    ("bonuses gained from Equipped Quiver", 28, None),
                ],
                fallback_price_ex=42000.0,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Roll T1 Surpassing Additional Arrow (175-200%) on Gemini Bow",
                    lever="Perfect Orb of Transmutation",
                    secondary_lever="Greater Orb of Augmentation",
                    target_mod="AdditionalArrowChance4",
                ),
                CraftStageSpec(
                    kind="regal_step",
                    description="Upgrade Magic -> Rare",
                    lever="Regal Orb",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Slam cheap Exalted Orb(s) to reach exact 4-mod Fracture threshold",
                    pad_count=1,
                ),
                CraftStageSpec(
                    kind="fracture_lock",
                    description="Lock Additional Arrow Suffix with Fracturing Orb (1/4 = 25.0%)",
                    target_mod="AdditionalArrowChance4",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Ensure 2 disposable Prefixes exist for cross-side Sinistral swaps",
                    pad_side=AffixSide.PREFIX,
                    pad_count=2,
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove disposable Prefix & force +2 Attack Skills Suffix",
                    lever="Perfect Essence of Battle",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove disposable Prefix & force Gain (15-20)% Extra Lightning",
                    lever="Perfect Essence of Electricity",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description="Unveil Kurgal (30-40)% bonuses from Equipped Quiver (100%)",
                    lever="Preserved Jawbone",
                    omens=["Omen of the Blackblooded", "Omen of Sinistral Necromancy"],
                    target_mod={
                        "query": "bonuses gained from Equipped Quiver",
                        "source_pool": "desecrated",
                    },
                ),
            ],
            notes=(
                "Always fracture at 4 mods (25.0%), never 5-6! Once Additional Arrow is fractured, "
                "Perfect Essence of Battle + Perfect Essence of Electricity + Kurgal Quiver Bonus "
                "all land deterministically."
            ),
        ),
        # 9. LOW BUDGET (<5 Div): Prismatic Ring +20% Quality Cap + Chaos Res + Attack Speed
        CraftRecipeSpec(
            recipe_id="ring_breach_quality_mana_chaos",
            name="Prismatic Ring (ilvl 80): +20% Max Quality + Chaos Res + Attack Speed + Spell ES",
            budget_tier="low",
            archetype="Zero-RNG Triple Essence/Alloy + Kurgal Desecration Ring",
            base_type="Prismatic Ring",
            ilvl=80,
            live_trade_priority=11,
            base_market=MarketQuerySpec(
                category="accessory.ring",
                base_type="Prismatic Ring",
                rarity="normal",
                min_ilvl=80,
                fallback_price_ex=5.0,
            ),
            exit_market=MarketQuerySpec(
                category="accessory.ring",
                stat_filters=[
                    ("Maximum Quality", 18, None),
                    ("Chaos Resistance", 15, None),
                ],
                fallback_price_ex=1350.0,
                fallback_liquidity_count=18,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Open Normal Prismatic Ring to Magic",
                    lever="Orb of Transmutation",
                    accept_any_roll=True,
                ),
                CraftStageSpec(
                    kind="essence_regal",
                    description="Guarantee +(16-19)% Chaos Resistance Suffix (Magic -> Rare)",
                    lever="Greater Essence of Ruin",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Pad Prefixes to 2 disposable Prefixes so Suffix stays 100% safe",
                    pad_side=AffixSide.PREFIX,
                    pad_count=2,
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #1 & force (7-9)% Attack Speed Suffix (Swift Alloy)",
                    lever="Swift Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #2 & force +20% Max Quality (Essence of the Breach)",
                    lever="Essence of the Breach",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description="Unveil Kurgal (15-25)% Spell Damage on Full ES Prefix (100%)",
                    lever="Preserved Collarbone",
                    omens=["Omen of the Blackblooded", "Omen of Sinistral Necromancy"],
                    target_mod={
                        "query": "Spell Damage while on Full Energy Shield",
                        "source_pool": "desecrated",
                    },
                ),
            ],
            notes=(
                "100% deterministic 4-affix craft using cross-side Sinistral Crystallisation "
                "plus Kurgal 2-pool Prefix Desecration with 0% collateral risk."
            ),
        ),
        # 10. LOW BUDGET: Tasalian Focus +2 All Spell Skills + Transcendent Alloy Cast Speed
        CraftRecipeSpec(
            recipe_id="focus_plus2_spell_transcendent_es",
            name=(
                "Tasalian Focus (ilvl 80): +2 All Spell Skills + "
                "(26-31)% Cast Speed + Extra Cold + ES%"
            ),
            budget_tier="low",
            archetype="Basic-Floor Skill Level Opener + Sovereign & Transcendent Alloys",
            base_type="Tasalian Focus",
            ilvl=80,
            live_trade_priority=12,
            base_market=MarketQuerySpec(
                category="armour.focus",
                base_type="Tasalian Focus",
                rarity="normal",
                min_ilvl=80,
                fallback_price_ex=10.0,
            ),
            exit_market=MarketQuerySpec(
                category="armour.focus",
                min_es=240,
                stat_filters=[
                    ("Level of all Spell Skills", 2, None),
                    ("Cast Speed", 25, None),
                ],
                fallback_price_ex=1950.0,
                fallback_liquidity_count=22,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Roll +2 All Spell Skills (req_lvl=41 — use basic floor=1 orbs!)",
                    lever="Orb of Transmutation",
                    secondary_lever="Orb of Augmentation",
                    target_mod="GlobalSpellGemsLevel2",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Upgrade Magic -> Rare & pad 2 disposable Prefixes",
                    pad_side=AffixSide.PREFIX,
                    pad_count=2,
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #1 & force (26-31)% Cast Speed + Extra Cold Suffix",
                    lever="Transcendent Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #2 & force (24-30)% Runic Ward Prefix",
                    lever="Sovereign Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
            ],
            notes=(
                "Anti-trap: +2 All Spell Skills on Focus is req_lvl=41, so Greater/Perfect "
                "Transmutation (floor 55/70) has 0.0% hit probability! Basic orbs hit cleanly."
            ),
        ),
        # 11. HIGH BUDGET: Fractured Galvanic Wand 6-Mod Mirror-Tier
        CraftRecipeSpec(
            recipe_id="fractured_wand_plus6_mirror_tier",
            name=(
                "Galvanic Wand (ilvl 81): Fractured +5 Lightning + +1 All Spell + "
                "Cast Speed + Augment Effect"
            ),
            budget_tier="high",
            archetype="4-Mod Fracture Lock + Triple Alloy (Transcendent/Sovereign/Celestial)",
            base_type="Galvanic Wand",
            ilvl=81,
            live_trade_priority=13,
            base_market=MarketQuerySpec(
                category="weapon.wand",
                base_type="Galvanic Wand",
                rarity="normal",
                min_ilvl=81,
                fallback_price_ex=10.0,
            ),
            exit_market=MarketQuerySpec(
                category="weapon.wand",
                stat_filters=[
                    ("Level of all Lightning Spell Skills", 5, None),
                    ("Level of all Spell Skills", 1, None),
                    ("effect of Socketed Augment Items", 20, None),
                ],
                fallback_price_ex=38000.0,
                fallback_liquidity_count=8,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description="Roll +5 Lightning Spell Skills on ilvl 81 Galvanic Wand",
                    lever="Perfect Orb of Transmutation",
                    secondary_lever="Greater Orb of Augmentation",
                    target_mod="GlobalLightningSpellGemsLevelWeapon5",
                ),
                CraftStageSpec(
                    kind="regal_step",
                    description="Upgrade Magic -> Rare",
                    lever="Regal Orb",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Slam Exalted Orb(s) to hit exact 1/4 Fracture threshold",
                    pad_count=1,
                ),
                CraftStageSpec(
                    kind="fracture_lock",
                    description="Lock +5 Lightning Spell Skills with Fracturing Orb (25.0%)",
                    target_mod="GlobalLightningSpellGemsLevelWeapon5",
                ),
                CraftStageSpec(
                    kind="pad_mods",
                    description="Ensure 3 disposable Prefixes for triple deterministic Alloys",
                    pad_side=AffixSide.PREFIX,
                    pad_count=3,
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #1 & force (26-31)% Cast Speed + Extra Cold Suffix",
                    lever="Transcendent Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #2 & force (20-30)% Socketed Augment Effect Suffix",
                    lever="Sovereign Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="crystallisation_swap",
                    description="Remove Prefix #3 & force +1 All Spell Skills + (142-188) Mana",
                    lever="Celestial Alloy",
                    omens=["Omen of Sinistral Crystallisation"],
                ),
                CraftStageSpec(
                    kind="desecration_unveil",
                    description="Unveil Amanamu (74-89)% Elemental Damage Prefix (100%)",
                    lever="Preserved Jawbone",
                    omens=["Omen of the Liege", "Omen of Sinistral Necromancy"],
                    target_mod={"query": "Elemental Damage", "source_pool": "desecrated"},
                ),
            ],
            notes=(
                "Fracturing +5 Lightning unlocks all 3 Suffixes (+5 Lt, Transcendent Cast Speed, "
                "Sovereign 30% Augment Effect) plus +1 All Spell & Amanamu Ele Dmg."
            ),
        ),
        # 12. LOW BUDGET: Verisium Anvil Runic Fork -> Runemastered (+2 Spell Projectiles Implicit)
        CraftRecipeSpec(
            recipe_id="verisium_runic_fork_proj_transform",
            name="Verisium Anvil: Runic Fork -> Runemastered Runic Fork (+2 Spell Projectiles)",
            budget_tier="low",
            archetype="Patch 0.5 Verisium Anvil 1-in-3 Base Implicit Transform",
            base_type="Runic Fork",
            ilvl=81,
            live_trade_priority=14,
            base_market=MarketQuerySpec(
                category="weapon.wand",
                base_type="Runic Fork",
                rarity="normal",
                min_ilvl=81,
                fallback_price_ex=15.0,
            ),
            exit_market=MarketQuerySpec(
                category="weapon.wand",
                base_type="Runemastered Runic Fork",
                fallback_price_ex=320.0,
                fallback_liquidity_count=12,
            ),
            stages=[
                CraftStageSpec(
                    kind="runeforge_recipe",
                    description="Transform Runic Fork + Liquid Verisium at Verisium Anvil (1/3)",
                    lever="Liquid Verisium",
                    runeforge_source_base="Runic Fork",
                    runeforge_variant_prob=1.0 / 3.0,
                )
            ],
            notes=(
                "Verisium Anvil rolls uniformly across 3 Runemastered Runic Fork implicits; "
                "1/3 hits (30-50)% chance for Spell Skills to fire 2 additional Projectiles."
            ),
        ),
        # 13. LOW/MID BUDGET: 0.5.5 Expedition Tablet Rolling (Verisium / Logbooks / Rarity)
        CraftRecipeSpec(
            recipe_id="expedition_tablet_verisium_roll",
            name="Expedition Tablet Rolling (Logbooks / Verisium / Rare Monsters)",
            budget_tier="low",
            archetype="0.5.5 Map Device Tablet Flipping & Juicing",
            base_type="Expedition Tablet",
            ilvl=82,
            live_trade_priority=6,
            base_market=MarketQuerySpec(
                category="map.tablet",
                base_type="Expedition Tablet",
                rarity="normal",
                fallback_price_ex=8.0,
                fallback_liquidity_count=200,
            ),
            exit_market=MarketQuerySpec(
                category="map.tablet",
                base_type="Expedition Tablet",
                rarity="magic",
                stat_filters=[
                    ("increased quantity of expedition logbooks", 15.0, None),
                ],
                fallback_price_ex=180.0,
                fallback_liquidity_count=60,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description=(
                        "Transmute + Augment clean Expedition Tablet for Logbooks / Rarity"
                    ),
                    lever="Orb of Transmutation",
                    secondary_lever="Orb of Augmentation",
                    target_mod="Logbooks",
                ),
            ],
            notes=(
                "High-velocity 0.5.5 hideout flip popularized on YouTube/Reddit: mass-roll "
                "Expedition Tablets for Logbook Quantity, Verisium, or Rare Monsters and slot "
                "directly into the Map Device (or sell bulk)."
            ),
        ),
        # 14. MID BUDGET: 5-Mod Energy Shield / Caster Sapphire Jewel Craft
        CraftRecipeSpec(
            recipe_id="sapphire_es_caster_jewel",
            name="ES + Spell / Crit Sapphire Jewel (Mid-Budget Jewel Flip)",
            budget_tier="mid",
            archetype="CI / Stormweaver / Blood Mage Jewel Slot",
            base_type="Sapphire",
            ilvl=82,
            live_trade_priority=7,
            base_market=MarketQuerySpec(
                category="jewel",
                base_type="Sapphire",
                rarity="normal",
                fallback_price_ex=10.0,
                fallback_liquidity_count=150,
            ),
            exit_market=MarketQuerySpec(
                category="jewel",
                base_type="Sapphire",
                rarity="rare",
                stat_filters=[
                    ("increased maximum energy shield", 12.0, None),
                    ("increased spell damage", 10.0, None),
                ],
                fallback_price_ex=450.0,
                fallback_liquidity_count=45,
            ),
            stages=[
                CraftStageSpec(
                    kind="magic_opener",
                    description=(
                        "Transmute + Augment Sapphire targeting +% Maximum Energy Shield "
                        "(Jewel mods require ilvl 1, so use base Transmute/Augment)"
                    ),
                    lever="Orb of Transmutation",
                    secondary_lever="Orb of Augmentation",
                    target_mod="Energy Shield",
                ),
                CraftStageSpec(
                    kind="regal_step",
                    description="Regal Orb to Rare Sapphire",
                    lever="Regal Orb",
                ),
                CraftStageSpec(
                    kind="targeted_slam",
                    description="Exalted Orb slam for Spell Damage / Crit / Mana Recovery",
                    lever="Exalted Orb",
                    target_mod="Spell Damage",
                ),
            ],
            notes=(
                "Sapphire jewels have a compact ES + Spell/Crit pool; hitting T1 ES + Spell Damage "
                "or Crit sells rapidly to CI Stormweaver, Chronomancer, and Blood Mage builds."
            ),
        ),
        # 15. HIGH BUDGET TRAP CHECK: Chancing Heavy Belt -> Headhunter (Proves Negative EV)
        CraftRecipeSpec(
            recipe_id="headhunter_chance_negative_ev_check",
            name="Chance Check: Heavy Belt + Orb of Chance -> Headhunter (Negative-EV Benchmark)",
            budget_tier="high",
            archetype="Chanceable T0 Unique Benchmark (Anti-Trap Verification)",
            base_type="Heavy Belt",
            ilvl=50,
            live_trade_priority=15,
            base_market=MarketQuerySpec(
                category="accessory.belt",
                base_type="Heavy Belt",
                rarity="normal",
                fallback_price_ex=2.0,
            ),
            exit_market=MarketQuerySpec(
                category="accessory.belt",
                unique_name="Headhunter",
                base_type="Heavy Belt",
                rarity="unique",
                economy_query="Headhunter",
                fallback_price_ex=3895.0,
                fallback_liquidity_count=1500,
            ),
            stages=[
                CraftStageSpec(
                    kind="chance_unique",
                    description="Apply Orb of Chance to Normal Heavy Belt (T0 ~1/2000 odds)",
                    lever="Orb of Chance",
                    fixed_probability=0.0005,
                )
            ],
            notes=(
                "Included to prove mathematically why chancing T0 Headhunter (~110 Div expected "
                "cost vs ~8.7 Div market buy) is a -92% ROI trap in Forbidden Rites."
            ),
        ),
    ]
