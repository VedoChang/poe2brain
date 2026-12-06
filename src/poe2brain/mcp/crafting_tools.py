# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE, GameRealm, get_game_realm
from poe2brain.crafting import (
    CraftingMod,
    CraftingState,
    find_craft_sweetspot,
    format_craft_profit_slim,
    plan_craft_v2,
    recommend_craft_next,
)
from poe2brain.mcp import common
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity
from poe2brain.trade import parse_clipboard_item


def execute_craft_odds(
    *,
    base: str,
    ilvl: int = 82,
    lever: str | None = None,
    target: list[str] | str | None = None,
    omen: list[str] | str | None = None,
    item_text: str | None = None,
    protect_existing_targets: bool = True,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    engine = planner.engine
    omens = common._coerce_str_list(omen)
    targets = common._coerce_str_list(target)

    # Validate lever & omens upfront so RemovedLeverError surfaces immediately
    lv_entry = engine.resolve_lever(lever) if lever else None
    omen_entries = [engine.resolve_lever(om) for om in omens]
    base_entry = engine.resolve_base(base)

    prices, price_source = common.resolve_live_crafting_prices(league, offline_only=offline_prices)
    quote_league = None if get_game_realm() == GameRealm.CN else league

    if item_text:
        parsed_item = parse_clipboard_item(item_text)
        state = engine.parse_state_from_item(parsed_item)
    else:
        assumed_rarity = ItemRarity.NORMAL
        if lv_entry is not None:
            if "Transmutation" in lv_entry.name or "Alchemy" in lv_entry.name:
                assumed_rarity = ItemRarity.NORMAL
            elif (
                "Augmentation" in lv_entry.name
                or "Regal" in lv_entry.name
                or lv_entry.category == "essence"
            ):
                assumed_rarity = ItemRarity.MAGIC
            else:
                assumed_rarity = ItemRarity.RARE
        state = CraftingState(base=base_entry, ilvl=ilvl, rarity=assumed_rarity)

        # If evaluating a swap/removal/fracture lever on a synthetic blank Rare state,
        # seed neutral removable filler mod(s) so single-step odds are immediately meaningful.
        if lv_entry is not None and not state.mods:
            needs_removable = (
                "Chaos" in lv_entry.name
                or "Annulment" in lv_entry.name
                or lv_entry.category in ("perfect_or_corrupted_essence", "alloy")
            )
            if needs_removable:
                has_light = any(o.lever_id == "omen_of_light" for o in omen_entries)
                req_side = next(
                    (
                        o.omen_side_constraint
                        for o in omen_entries
                        if o.omen_side_constraint is not None
                    ),
                    AffixSide.PREFIX,
                )
                filler = CraftingMod(
                    mod_id="__synthetic_removable__",
                    mod_type="__synthetic_removable__",
                    family_id="__synthetic_removable__",
                    families=("__synthetic_removable__",),
                    affix_side=req_side,
                    display_tier=9,
                    required_level=1,
                    stat_text="Synthetic removable modifier",
                    is_desecrated=has_light,
                )
                state.mods.append(filler)
            elif "Fracturing" in lv_entry.name:
                # 4-mod Rare with 1 target + 3 fillers = optimal 25% fracture baseline
                target_id = "__target__"
                if targets:
                    sp0 = engine.resolve_target(base_entry.poe2db_slug, targets[0], ilvl)
                    if sp0.matching_entries:
                        state.mods.append(CraftingMod.from_entry(sp0.matching_entries[0]))
                        target_id = sp0.matching_entries[0].mod_id
                while len(state.mods) < 4:
                    idx = len(state.mods)
                    state.mods.append(
                        CraftingMod(
                            mod_id=f"__filler_{idx}__" if idx > 0 else target_id,
                            mod_type=f"__filler_{idx}__",
                            family_id=f"__filler_{idx}__",
                            families=(f"__filler_{idx}__",),
                            affix_side=AffixSide.PREFIX if idx < 2 else AffixSide.SUFFIX,
                            display_tier=8,
                            required_level=1,
                            stat_text=f"Filler modifier #{idx}",
                        )
                    )

    if not targets:
        if lv_entry is not None and lv_entry.forced_mods:
            forced = engine._lookup_forced_mod_entry(base_entry, lv_entry)
            if forced is not None:
                targets = [forced.mod_id]
        if not targets:
            pool_name = (
                "desecrated"
                if (
                    lv_entry is not None
                    and any(b in lv_entry.name for b in ("Jawbone", "Rib", "Collarbone"))
                )
                else "normal"
            )
            t1_mods = [
                m
                for m in engine.get_mod_tiers(base_entry.poe2db_slug, pool_name)
                if m.display_tier == 1 and m.required_level <= ilvl and m.weight > 0
            ][:6]
            if t1_mods:
                evals = []
                for m in t1_mods:
                    step_evals = planner.evaluate_step(
                        base_entry.name,
                        ilvl,
                        [m.mod_id],
                        starting_state=state,
                        lever=lever,
                        omens=omens or None,
                        currency_prices_ex=prices,
                        use_fallback_prices=True,
                        protect_existing_targets=protect_existing_targets,
                    )
                    if step_evals:
                        raw_note = step_evals[0].notes or ""
                        note_str = (
                            f"{m.stat_text} (T1, ilvl {m.required_level}); {raw_note}"
                        ).strip("; ")
                        ev = step_evals[0].model_copy(update={"notes": note_str})
                        evals.append(ev)
                primary = evals[0].model_dump(mode="json") if evals else {}
                return {
                    **primary,
                    "base_type": base_entry.name,
                    "ilvl": ilvl,
                    "league": quote_league,
                    "price_source": price_source,
                    "assumed_rarity": state.rarity.value,
                    "evaluations": [e.model_dump(mode="json") for e in evals],
                }

    if (
        lv_entry is not None
        and "Fracturing" in lv_entry.name
        and targets
        and not item_text
        and len(state.mods) >= 4
    ):
        sp0 = engine.resolve_target(base_entry.poe2db_slug, targets[0], ilvl)
        res_f = engine.evaluate_action(
            state, set(sp0.matching_mod_ids), lv_entry.name, omens or None
        )
        from poe2brain.crafting.planner import PriceBook
        from poe2brain.models.crafting import CraftActionEval

        pb = PriceBook.build(prices, use_fallback_prices=True)
        cost_f = pb.action_cost(res_f.lever, res_f.omens, use_category_fallback=True)
        exp_att = (1.0 / res_f.hit_probability) if res_f.hit_probability > 0 else None
        ev_obj = CraftActionEval(
            lever_id=res_f.lever.lever_id,
            action_label=res_f.lever.name,
            step_cost_exalted=round(cost_f, 4) if cost_f is not None else None,
            hit_probability=round(res_f.hit_probability, 6),
            expected_attempts_to_hit=round(exp_att, 3) if exp_att else None,
            expected_cost_to_hit_exalted=(
                round(cost_f * exp_att, 3) if (cost_f is not None and exp_att) else None
            ),
            eligible_pool_weight=res_f.eligible_pool_weight,
            target_weight=res_f.target_weight,
            notes=res_f.notes,
        )
        dumped = ev_obj.model_dump(mode="json")
        return {
            **dumped,
            "base_type": base_entry.name,
            "ilvl": ilvl,
            "league": quote_league,
            "price_source": price_source,
            "assumed_rarity": state.rarity.value,
            "evaluations": [dumped],
        }

    evals = planner.evaluate_step(
        base_entry.name,
        ilvl,
        targets,
        starting_state=state,
        lever=lever,
        omens=omens or None,
        currency_prices_ex=prices,
        use_fallback_prices=True,
        protect_existing_targets=protect_existing_targets,
    )
    eval_dicts = [e.model_dump(mode="json") for e in evals]
    primary = eval_dicts[0] if eval_dicts else {}
    return {
        **primary,
        "base_type": base_entry.name,
        "ilvl": ilvl,
        "league": quote_league,
        "price_source": price_source,
        "assumed_rarity": state.rarity.value,
        "protect_existing_targets": protect_existing_targets,
        "targets": targets,
        "evaluations": eval_dicts,
    }


def execute_craft_plan(
    *,
    base: str | None = None,
    ilvl: int = 82,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    v2: bool = False,
    buy_exalted: float | None = None,
    sims: int = 3000,
    base_cost_exalted: float = 0.0,
    item_text: str | None = None,
    trade_url: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    auto_target_slot: str | None = None,
    pob_slot: str = "main",
    max_targets: int = 2,
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    prices, price_source = common.resolve_live_crafting_prices(league, offline_only=offline_prices)
    flex_list = common._coerce_str_list(flex)
    jackpot_list = common._coerce_str_list(jackpot)
    use_v2 = bool(v2 or flex_list or jackpot_list)

    if auto_target_slot and not use_v2:
        from poe2brain.crafting.auto_target import derive_auto_craft_targets

        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=pob_slot, require_existing=True)
        auto_rep = derive_auto_craft_targets(
            svc,
            auto_target_slot,
            pob_slot=pob_slot,
            base_name=base,
            ilvl=ilvl,
            max_targets=max_targets,
            league=league,
            offline_prices=offline_prices,
            planner=planner,
            currency_prices_ex=prices,
            n_sims=sims,
        )
        out = auto_rep.plan.model_dump(mode="json")
        out["price_source"] = price_source
        out["auto_target"] = {
            "equip_slot": auto_rep.equip_slot,
            "inferred_base": auto_rep.inferred_base,
            "base_slug": auto_rep.base_slug,
            "derived_targets": list(auto_rep.derived_targets),
            "derived_target_details": [
                d.model_dump(mode="json") for d in auto_rep.derived_target_details
            ],
            "weight_basis": [w.model_dump(mode="json") for w in auto_rep.weight_basis],
            "notes": list(auto_rep.notes),
        }
        if get_game_realm() == GameRealm.CN:
            out["league"] = None
        return out

    if not base:
        raise ValueError("Provide --base / base (or pass --auto-target-slot / auto_target_slot).")
    targets = common._coerce_str_list(target)
    if not targets and not flex_list:
        raise ValueError(
            "Provide at least one target modifier via --target/--want or --flex "
            "(or pass --auto-target-slot / auto_target_slot)."
        )

    # Guard against passing a removed lever name as a target accidentally
    for t in targets:
        t_low = t.lower()
        if "homogenis" in t_low or "homogeniz" in t_low or "recombinat" in t_low:
            planner.engine.resolve_lever(t)

    starting_state = parse_clipboard_item(item_text) if item_text else None
    if use_v2:
        plan_v2 = plan_craft_v2(
            planner.engine,
            base=base,
            ilvl=ilvl,
            want_mods=targets,
            flex_exprs=flex_list,
            jackpot_exprs=jackpot_list,
            currency_prices_ex=prices,
            price_source=price_source,
            starting_state=starting_state,
            base_cost_ex=base_cost_exalted,
            buy_price_ex=buy_exalted,
            trade_url=trade_url,
            league=league,
            n_sims=sims,
            use_fallback_prices=True,
        )
        out = plan_v2.model_dump(mode="json")
        out["price_source"] = price_source
        if get_game_realm() == GameRealm.CN:
            out["league"] = None
        return out

    plan = planner.plan_craft(
        base=base,
        ilvl=ilvl,
        target_mods=targets,
        currency_prices_ex=prices,
        starting_state=starting_state,
        base_cost_ex=base_cost_exalted,
        buy_price_ex=buy_exalted,
        trade_url=trade_url,
        league=league,
        n_sims=sims,
        use_fallback_prices=True,
    )
    out = plan.model_dump(mode="json")
    out["price_source"] = price_source
    if get_game_realm() == GameRealm.CN:
        out["league"] = None
    return out


@common._mcp_tool
def poe2_craft_odds(
    base: str,
    ilvl: int = 82,
    lever: str | None = None,
    target: list[str] | str | None = None,
    omen: list[str] | str | None = None,
    item_text: str | None = None,
    protect_existing_targets: bool = True,
    offline_prices: bool = False,
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    """Compute exact PoE2 0.5.5 conditional mod-pool hit odds and step cost (CraftActionEval)."""
    return common._safe_tool_call(
        lambda: execute_craft_odds(
            base=base,
            ilvl=ilvl,
            lever=lever,
            target=target,
            omen=omen,
            item_text=item_text,
            protect_existing_targets=protect_existing_targets,
            offline_prices=offline_prices,
            league=league,
        )
    )


@common._mcp_tool
def poe2_craft_plan(
    base: str | None = None,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    v2: bool = False,
    ilvl: int = 82,
    buy_exalted: float | None = None,
    sims: int = 3000,
    base_cost_exalted: float = 0.0,
    item_text: str | None = None,
    offline_prices: bool = False,
    league: str = DEFAULT_LEAGUE,
    auto_target_slot: str | None = None,
    pob_slot: str = "main",
    max_targets: int = 2,
) -> dict[str, Any]:
    """Solve optimal PoE2 0.5.5 crafting policy (v1 MDP or Hypergraph SSP v2 flex/jackpot)."""
    return common._safe_tool_call(
        lambda: execute_craft_plan(
            base=base,
            ilvl=ilvl,
            target=target,
            flex=flex,
            jackpot=jackpot,
            v2=v2,
            buy_exalted=buy_exalted,
            sims=sims,
            base_cost_exalted=base_cost_exalted,
            item_text=item_text,
            offline_prices=offline_prices,
            league=league,
            auto_target_slot=auto_target_slot,
            pob_slot=pob_slot,
            max_targets=max_targets,
        )
    )


def execute_scan_craft_profit(
    *,
    budget: str = "all",
    max_budget_divine: float | None = None,
    live_trade: bool = True,
    offline_prices: bool = False,
    max_trade_queries: int = 8,
    sims: int = 3000,
    league: str = DEFAULT_LEAGUE,
    full: bool = False,
) -> dict[str, Any]:
    norm_budget = budget.strip().lower()
    if norm_budget not in ("all", "low", "mid", "high"):
        raise ValueError(
            f"Unsupported budget tier {budget!r} (expected 'all', 'low', 'mid', or 'high')."
        )
    tier_arg: Literal["low", "mid", "high"] | None = (
        None if norm_budget == "all" else norm_budget  # type: ignore[assignment]
    )
    report = common.get_craft_profit_scanner().scan(
        league=league,
        budget_tier=tier_arg,
        max_budget_divine=max_budget_divine,
        live_economy=not offline_prices,
        live_trade=(live_trade and not offline_prices),
        max_trade_queries=max_trade_queries,
        n_sims=sims,
    )
    if full:
        return {**report.model_dump(mode="json"), "_payload_mode": "full"}
    return format_craft_profit_slim(report)


@common._mcp_tool
def poe2_scan_craft_profit(
    budget: Literal["all", "low", "mid", "high"] = "all",
    max_budget_divine: float | None = None,
    live_trade: bool = True,
    offline_prices: bool = False,
    max_trade_queries: int = 8,
    sims: int = 3000,
    league: str = DEFAULT_LEAGUE,
    full: bool = False,
) -> dict[str, Any]:
    """Scan & rank profitable PoE2 0.5.5 crafts (slim default; pass full=True for playbooks)."""
    return common._safe_tool_call(
        lambda: execute_scan_craft_profit(
            budget=budget,
            max_budget_divine=max_budget_divine,
            live_trade=live_trade,
            offline_prices=offline_prices,
            max_trade_queries=max_trade_queries,
            sims=sims,
            league=league,
            full=full,
        )
    )


def execute_craft_next(
    *,
    item_text: str,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    v2: bool = False,
    buy_exalted: float | None = None,
    base_cost_exalted: float | None = None,
    protect_existing: bool = True,
    max_options: int = 8,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    targets = common._coerce_str_list(target)
    flexes = common._coerce_str_list(flex)
    jackpots = common._coerce_str_list(jackpot)
    report = recommend_craft_next(
        planner.engine,
        planner,
        item_text=item_text,
        target_mods=targets,
        flex_exprs=flexes,
        jackpot_exprs=jackpots,
        use_v2=v2,
        buy_price_ex=buy_exalted,
        base_cost_ex=base_cost_exalted,
        league=league,
        offline_prices=offline_prices,
        protect_existing=protect_existing,
        max_options=max_options,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_craft_next(
    item_text: str,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    v2: bool = False,
    buy_exalted: float | None = None,
    base_cost_exalted: float | None = None,
    protect_existing: bool = True,
    max_options: int = 8,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
) -> dict[str, Any]:
    """Recommend optimal next orb/omen and continue-vs-restart stop-loss EV (flex/jackpot)."""
    return common._safe_tool_call(
        lambda: execute_craft_next(
            item_text=item_text,
            target=target,
            flex=flex,
            jackpot=jackpot,
            v2=v2,
            buy_exalted=buy_exalted,
            base_cost_exalted=base_cost_exalted,
            protect_existing=protect_existing,
            max_options=max_options,
            league=league,
            offline_prices=offline_prices,
        )
    )


def execute_craft_sweetspot(
    *,
    base: str,
    target: list[str] | str,
    lever: str = "Exalted Orb",
    min_ilvl: int = 1,
    max_ilvl: int = 84,
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    targets = common._coerce_str_list(target)
    report = find_craft_sweetspot(
        planner.engine,
        base=base,
        target_mods=targets,
        lever_name=lever,
        min_ilvl=min_ilvl,
        max_ilvl=max_ilvl,
    )
    return report.model_dump(mode="json")


@common._mcp_tool
def poe2_craft_sweetspot(
    base: str,
    target: list[str] | str,
    lever: str = "Exalted Orb",
    min_ilvl: int = 1,
    max_ilvl: int = 84,
) -> dict[str, Any]:
    """Find the optimal item level (ilvl) unlocking target mods with minimal pool dilution."""
    return common._safe_tool_call(
        lambda: execute_craft_sweetspot(
            base=base,
            target=target,
            lever=lever,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
        )
    )


def execute_craft_omens(
    *,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = True,
    include_legacy: bool = True,
) -> dict[str, Any]:
    from poe2brain.crafting.auto_target import list_crafting_omens

    report = list_crafting_omens(
        league=league,
        offline_prices=offline_prices,
        include_legacy=include_legacy,
    )
    out = report.model_dump(mode="json")
    if get_game_realm() == GameRealm.CN:
        out["league"] = None
    return out


@common._mcp_tool
def poe2_craft_omens(
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = True,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """List every Patch 0.5.5 crafting Omen with modeled/unmodeled status, reason, and price."""
    return common._safe_tool_call(
        lambda: execute_craft_omens(
            league=league,
            offline_prices=offline_prices,
            include_legacy=include_legacy,
        )
    )
