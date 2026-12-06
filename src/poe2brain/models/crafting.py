# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.models.common import AffixSide, Poe2Model


class ModTierSpec(Poe2Model):
    mod_id: str
    family_id: str
    base_group_slug: str | None = None
    source_pool: str = "normal"
    affix_side: AffixSide = AffixSide.PREFIX
    affix_name: str | None = None
    internal_rank_asc: int
    display_tier: int
    required_level: int
    weight: int
    weight_confidence: str = "verified_community"
    boss_tag: str | None = None
    tags: list[str] = Field(default_factory=list)
    stat_text: str = ""
    trade_stat_ids: list[str] = Field(default_factory=list)

    @field_validator("internal_rank_asc", "display_tier")
    @classmethod
    def _positive_tier(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Tier ranks must be >= 1 (display_tier 1 = best tier)")
        return value


class CraftActionEval(Poe2Model):
    lever_id: str
    action_label: str
    step_cost_exalted: float | None = None
    hit_probability: float
    expected_attempts_to_hit: float | None = None
    expected_cost_to_hit_exalted: float | None = None
    eligible_pool_weight: int = 0
    target_weight: int = 0
    notes: str | None = None


class CraftPolicyStep(Poe2Model):
    step_index: int
    when_state: str
    recommended_action: str
    lever_ids: list[str] = Field(default_factory=list)
    step_cost_exalted: float = 0.0
    transition_probability: float = 1.0
    on_miss: str = "restart_base"


class TradeVsCraftComparison(Poe2Model):
    recommendation: Literal["buy", "craft", "tie", "craft_only"] = "craft_only"
    market_price_exalted: float | None = None
    expected_craft_exalted: float
    savings_exalted: float | None = None
    trade_url: str | None = None
    rationale: str = ""


class CraftPlanResult(Poe2Model):
    base_type: str
    item_level: int
    league: str = DEFAULT_LEAGUE
    target_descriptions: list[str] = Field(default_factory=list)
    base_cost_exalted: float = 0.0
    expected_cost_exalted: float
    expected_cost_divine: float | None = None
    p50_cost_exalted: float
    p80_cost_exalted: float
    p95_cost_exalted: float
    success_probability_per_base: float | None = None
    policy_steps: list[CraftPolicyStep] = Field(default_factory=list)
    candidate_actions: list[CraftActionEval] = Field(default_factory=list)
    trade_vs_craft: TradeVsCraftComparison | None = None
    warnings: list[str] = Field(default_factory=list)


class FlexTargetGroupResult(Poe2Model):
    required_count: int
    total_alternatives: int
    expression: str
    alternatives: list[str] = Field(default_factory=list)


class JackpotValuationResult(Poe2Model):
    label: str
    family_id: str
    affix_side: AffixSide
    resale_ex: float
    pricing_source: Literal["explicit", "auto_estimated"] = "explicit"
    hit_probability_per_base: float = 0.0
    expected_credit_ex: float = 0.0


class CraftProfilePlan(Poe2Model):
    profile: Literal["optimal_ev", "safe_steady", "low_click"]
    summary: str
    expected_cost_ex: float
    gross_expected_cost_ex: float
    expected_jackpot_credit_ex: float = 0.0
    expected_cost_divine: float | None = None
    p50_ex: float
    p80_ex: float
    p95_ex: float
    expected_clicks: float
    expected_restarts: float
    success_probability_per_base: float
    jackpot_probability_per_base: float = 0.0
    policy_steps: list[CraftPolicyStep] = Field(default_factory=list)
    jackpot_triggers: list[str] = Field(default_factory=list)


class CraftPlanV2Result(Poe2Model):
    solver: Literal["hypergraph_ssp_v2"] = "hypergraph_ssp_v2"
    base_type: str
    base_group_slug: str
    item_level: int
    league: str = DEFAULT_LEAGUE
    price_source: str = "fallback_reference_0.5.5"
    want_targets: list[str] = Field(default_factory=list)
    flex_groups: list[FlexTargetGroupResult] = Field(default_factory=list)
    jackpots: list[JackpotValuationResult] = Field(default_factory=list)
    target_descriptions: list[str] = Field(default_factory=list)
    base_cost_exalted: float = 0.0
    expected_cost_exalted: float
    gross_expected_cost_exalted: float
    expected_jackpot_credit_exalted: float = 0.0
    expected_cost_divine: float | None = None
    p50_cost_exalted: float
    p80_cost_exalted: float
    p95_cost_exalted: float
    expected_clicks: float
    expected_restarts: float
    success_probability_per_base: float | None = None
    jackpot_probability_per_base: float = 0.0
    recommended_profile: Literal["optimal_ev", "safe_steady", "low_click"] = "optimal_ev"
    profiles: dict[str, CraftProfilePlan] = Field(default_factory=dict)
    policy_steps: list[CraftPolicyStep] = Field(default_factory=list)
    candidate_actions: list[CraftActionEval] = Field(default_factory=list)
    trade_vs_craft: TradeVsCraftComparison | None = None
    state_count: int = 0
    action_count: int = 0
    warnings: list[str] = Field(default_factory=list)
