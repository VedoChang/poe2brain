# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH
from poe2brain.filters.coop import (
    _SKILL_IMPLICIT_WEAPON_CLASSES as _SKILL_IMPLICIT_WEAPON_CLASSES,
)
from poe2brain.filters.coop import (
    ARMOUR_FILTER_CLASSES as ARMOUR_FILTER_CLASSES,
)
from poe2brain.filters.coop import (
    OFFHAND_FILTER_CLASSES as OFFHAND_FILTER_CLASSES,
)
from poe2brain.filters.coop import (
    WEAPON_FILTER_CLASSES as WEAPON_FILTER_CLASSES,
)
from poe2brain.filters.coop import (
    _build_filter_context_from_parts as _build_filter_context_from_parts,
)
from poe2brain.filters.coop import (
    _dedup_preserve_order as _dedup_preserve_order,
)
from poe2brain.filters.coop import (
    _infer_class_armour_tags as _infer_class_armour_tags,
)
from poe2brain.filters.coop import (
    _infer_class_weapon_and_offhand_defaults as _infer_class_weapon_and_offhand_defaults,
)
from poe2brain.filters.coop import (
    _query_top_bases_for_context as _query_top_bases_for_context,
)
from poe2brain.filters.coop import (
    extract_build_filter_context as extract_build_filter_context,
)
from poe2brain.filters.coop import (
    extract_build_filter_context_from_xml as extract_build_filter_context_from_xml,
)
from poe2brain.filters.coop import (
    merge_build_filter_contexts as merge_build_filter_contexts,
)
from poe2brain.filters.coop import (
    resolve_combined_build_context,
)
from poe2brain.filters.grammar import FilterGamedataIndex, get_filter_gamedata_index
from poe2brain.filters.sections import (
    CHANCING_BASES_055 as CHANCING_BASES_055,
)
from poe2brain.filters.sections import (
    CHASE_UNIQUE_BASELINE_EXALTED,
    bucket_fungible_economy_items,
    emit_currency_sections,
    emit_gem_sections,
    emit_gold_sections,
    emit_header_banner,
    emit_jewels_and_crafting_sections,
    emit_override_blocks,
    emit_safety_and_hide_sections,
    emit_unique_sections,
    emit_waystone_sections,
)
from poe2brain.filters.sections import (
    ENDGAME_JEWELLERY_BASES_055 as ENDGAME_JEWELLERY_BASES_055,
)
from poe2brain.filters.sections import (
    META_CRAFTING_BASES_055 as META_CRAFTING_BASES_055,
)
from poe2brain.filters.sections import (
    OFFLINE_BASELINE_EXALTED as OFFLINE_BASELINE_EXALTED,
)
from poe2brain.filters.sections import (
    STRICTNESS_POLICIES as STRICTNESS_POLICIES,
)
from poe2brain.filters.sections import (
    ULTIMATE_FLASKS_055 as ULTIMATE_FLASKS_055,
)
from poe2brain.filters.sections import (
    StrictnessPolicy as StrictnessPolicy,
)
from poe2brain.filters.sections import (
    _quote_list as _quote_list,
)
from poe2brain.filters.sections import (
    _render_show_block as _render_show_block,
)
from poe2brain.filters.sections import (
    _style_lines as _style_lines,
)
from poe2brain.filters.themes import BUILTIN_THEME_PRESETS, compose_theme, get_visual_theme
from poe2brain.filters.validator import FilterValidator
from poe2brain.models.filters import (
    BuildFilterContext,
    FilterCompileResult,
    SoundPackManifest,
    StrictnessTier,
    VisualThemeSpec,
)

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService
    from poe2brain.trade.economy import EconomyService


class FilterGenerator:
    """Compiles validated PoE2 0.5.5 `.filter` files from economy, PoB2, themes, and soundpacks."""

    def __init__(
        self,
        *,
        economy_service: EconomyService | None = None,
        build_service: BuildService | None = None,
        index: FilterGamedataIndex | None = None,
    ) -> None:
        self.economy_service = economy_service
        self.build_service = build_service
        self.index = index or get_filter_gamedata_index()
        self.validator = FilterValidator(self.index)

    def collect_market_prices(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        use_live_economy: bool = True,
        price_overrides_exalted: Mapping[str, float] | None = None,
    ) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
        """Returns `(stackable_prices_ex, unique_base_min_max_ex)`."""
        prices: dict[str, float] = dict(OFFLINE_BASELINE_EXALTED)

        unique_base_prices: dict[str, list[float]] = {}
        if use_live_economy and self.economy_service is not None:
            try:
                for cat in (
                    "currency",
                    "fragments",
                    "runes",
                    "essences",
                    "ritual",
                    "ultimatum",
                    "delirium",
                    "breach",
                    "expedition",
                    "verisium",
                    "abyss",
                    "uncutgems",
                    "vaultkeys",
                ):
                    for q in self.economy_service.get_currencies_by_category(cat, league=league):
                        if q.name and q.exalted is not None and q.exalted > 0:
                            prices[q.name] = float(q.exalted)
                for ucat in ("accessory", "armour", "flask", "jewel", "weapon", "sanctum"):
                    for uq in self.economy_service.get_uniques_by_category(ucat, league=league):
                        if uq.base_type and uq.exalted is not None and uq.exalted > 0:
                            unique_base_prices.setdefault(uq.base_type, []).append(
                                float(uq.exalted)
                            )
            except (httpx.HTTPError, OSError):
                pass

        if price_overrides_exalted:
            for k, v in price_overrides_exalted.items():
                prices[k] = float(v)

        for chase_base, chase_ex in CHASE_UNIQUE_BASELINE_EXALTED:
            unique_base_prices.setdefault(chase_base, []).append(chase_ex)
            if len(self.index.uniques_by_basetype.get(chase_base, ())) > 1:
                unique_base_prices[chase_base].append(1.0)

        unique_min_max = {
            bt: (min(vals), max(vals))
            for bt, vals in unique_base_prices.items()
            if vals and bt in self.index.live_poe2_basetypes
        }
        return prices, unique_min_max

    def build_poe2_override_blocks(
        self,
        theme: VisualThemeSpec,
        *,
        strictness: StrictnessTier = StrictnessTier.SEMI_STRICT,
        build_context: BuildFilterContext | None = None,
        sound_pack: SoundPackManifest | None = None,
        require_custom_sounds: bool = False,
        prices_ex: Mapping[str, float] | None = None,
        include_economy: bool = True,
    ) -> list[str]:
        """Generates Patch 0.5.5 economy + PoB2 override blocks for native or NeverSink filters."""
        return emit_override_blocks(
            self.index,
            theme,
            strictness=strictness,
            build_context=build_context,
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            prices_ex=prices_ex,
            include_economy=include_economy,
        )

    def _resolve_combined_build_context(
        self,
        *,
        build_context: BuildFilterContext | None = None,
        build_contexts: Sequence[BuildFilterContext] | None = None,
        pob_code: str | None = None,
        pob_codes: Sequence[str] | None = None,
        pob_slot: str | None = None,
        pob_slots: Sequence[str] | None = None,
    ) -> BuildFilterContext | None:
        return resolve_combined_build_context(
            self.build_service,
            self.index,
            build_context=build_context,
            build_contexts=build_contexts,
            pob_code=pob_code,
            pob_codes=pob_codes,
            pob_slot=pob_slot,
            pob_slots=pob_slots,
        )

    def generate(
        self,
        *,
        filter_name: str = "poe2brain_forbidden_rites",
        strictness: StrictnessTier | str = StrictnessTier.SEMI_STRICT,
        theme: VisualThemeSpec | str = "forbidden_abyss",
        style_prompt: str | None = None,
        theme_overrides: Mapping[str, Mapping[str, Any]] | None = None,
        sound_pack: SoundPackManifest | None = None,
        require_custom_sounds: bool = False,
        league: str = DEFAULT_LEAGUE,
        use_live_economy: bool = True,
        price_overrides_exalted: Mapping[str, float] | None = None,
        pob_code: str | None = None,
        pob_codes: Sequence[str] | None = None,
        pob_slot: str | None = None,
        pob_slots: Sequence[str] | None = None,
        build_context: BuildFilterContext | None = None,
        build_contexts: Sequence[BuildFilterContext] | None = None,
        output_path: Path | None = None,
    ) -> FilterCompileResult:
        strict_tier = StrictnessTier(strictness) if isinstance(strictness, str) else strictness
        policy = STRICTNESS_POLICIES[strict_tier]

        if isinstance(theme, VisualThemeSpec):
            resolved_theme = theme
        elif style_prompt or theme_overrides:
            base_p = theme if theme in BUILTIN_THEME_PRESETS else None
            resolved_theme = compose_theme(
                style_prompt,
                base_preset=base_p,
                overrides=theme_overrides,
            )
        else:
            resolved_theme = get_visual_theme(theme)

        resolved_build_ctx = self._resolve_combined_build_context(
            build_context=build_context,
            build_contexts=build_contexts,
            pob_code=pob_code,
            pob_codes=pob_codes,
            pob_slot=pob_slot,
            pob_slots=pob_slots,
        )

        prices_ex, unique_min_max = self.collect_market_prices(
            league=league,
            use_live_economy=use_live_economy,
            price_overrides_exalted=price_overrides_exalted,
        )

        tier_buckets, economy_count = bucket_fungible_economy_items(
            self.index,
            prices_ex,
            policy,
            league=league,
        )

        override_blocks = self.build_poe2_override_blocks(
            resolved_theme,
            strictness=strict_tier,
            build_context=resolved_build_ctx,
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            prices_ex=prices_ex,
        )

        sections: list[str] = [
            emit_header_banner(
                filter_name=filter_name,
                strict_tier=strict_tier,
                resolved_theme=resolved_theme,
                sound_pack=sound_pack,
                league=league,
                use_live_economy=use_live_economy,
            ),
            *override_blocks,
            *emit_currency_sections(
                tier_buckets,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_unique_sections(
                unique_min_max,
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_waystone_sections(
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_gem_sections(
                strict_tier,
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_jewels_and_crafting_sections(
                self.index,
                strict_tier,
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_gold_sections(
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_safety_and_hide_sections(policy, resolved_theme),
        ]

        filter_text = "\n\n".join(sections) + "\n"

        out_dir: Path | None = None
        written_path_str: str | None = None
        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(filter_text, encoding="utf-8")
            out_dir = output_path.parent
            if sound_pack is not None and not (out_dir / sound_pack.pack_id).is_dir():
                out_dir = Path(sound_pack.pack_dir).parent
            written_path_str = str(output_path)
        elif sound_pack is not None:
            out_dir = Path(sound_pack.pack_dir).parent

        report = self.validator.validate_text(filter_text, filter_dir=out_dir)
        if not report.valid:
            first_err = report.diagnostics[0]
            raise RuntimeError(
                f"Compiler invariant violated at L{first_err.line} "
                f"({first_err.code}): {first_err.message}"
            )

        return FilterCompileResult(
            filter_name=filter_name,
            patch=POE2_PATCH,
            league=league,
            strictness=strict_tier,
            theme_id=resolved_theme.id,
            sound_pack_id=sound_pack.pack_id if sound_pack else None,
            filter_text=filter_text,
            filter_path=written_path_str,
            validation=report,
            build_context=resolved_build_ctx,
            economy_tiered_items=economy_count,
            injected_override_blocks=len(override_blocks),
        )
