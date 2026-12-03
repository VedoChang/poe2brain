# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from poe2brain.config import POE2_PATCH
from poe2brain.filters.coop import (
    ARMOUR_FILTER_CLASSES,
    OFFHAND_FILTER_CLASSES,
    WEAPON_FILTER_CLASSES,
    _query_top_bases_for_context,
)
from poe2brain.filters.grammar import FilterGamedataIndex
from poe2brain.models.filters import (
    BuildFilterContext,
    SoundPackManifest,
    StrictnessTier,
    TierVisualStyle,
    VisualThemeSpec,
)


@dataclass(frozen=True, slots=True)
class StrictnessPolicy:
    min_currency_ex: float
    min_endgame_waystone_tier: int
    min_gold_stack_endgame: int
    min_uncut_gem_level: int
    min_unid_tier_generic: int
    min_unid_tier_build: int
    hide_endgame_normal_magic_gear: bool
    hide_endgame_untiered_rares: bool
    hide_campaign_clutter: bool
    show_routine_salvage: bool = True
    hide_endgame_trash_flasks_jewellery: bool = False
    generic_unique_tier: str = "b"


STRICTNESS_POLICIES: dict[StrictnessTier, StrictnessPolicy] = {
    StrictnessTier.SOFT: StrictnessPolicy(
        min_currency_ex=0.0,
        min_endgame_waystone_tier=1,
        min_gold_stack_endgame=1,
        min_uncut_gem_level=1,
        min_unid_tier_generic=2,
        min_unid_tier_build=2,
        hide_endgame_normal_magic_gear=False,
        hide_endgame_untiered_rares=False,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=False,
        generic_unique_tier="a",
    ),
    StrictnessTier.REGULAR: StrictnessPolicy(
        min_currency_ex=0.15,
        min_endgame_waystone_tier=1,
        min_gold_stack_endgame=50,
        min_uncut_gem_level=5,
        min_unid_tier_generic=2,
        min_unid_tier_build=2,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=False,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=False,
        generic_unique_tier="a",
    ),
    StrictnessTier.SEMI_STRICT: StrictnessPolicy(
        min_currency_ex=0.45,
        min_endgame_waystone_tier=5,
        min_gold_stack_endgame=150,
        min_uncut_gem_level=12,
        min_unid_tier_generic=3,
        min_unid_tier_build=2,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=False,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=False,
        generic_unique_tier="b",
    ),
    StrictnessTier.STRICT: StrictnessPolicy(
        min_currency_ex=1.25,
        min_endgame_waystone_tier=10,
        min_gold_stack_endgame=400,
        min_uncut_gem_level=16,
        min_unid_tier_generic=3,
        min_unid_tier_build=3,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=True,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=True,
        generic_unique_tier="b",
    ),
    StrictnessTier.VERY_STRICT: StrictnessPolicy(
        min_currency_ex=3.5,
        min_endgame_waystone_tier=13,
        min_gold_stack_endgame=800,
        min_uncut_gem_level=18,
        min_unid_tier_generic=4,
        min_unid_tier_build=3,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=True,
        hide_campaign_clutter=True,
        show_routine_salvage=False,
        hide_endgame_trash_flasks_jewellery=True,
        generic_unique_tier="d",
    ),
    StrictnessTier.UBER_STRICT: StrictnessPolicy(
        min_currency_ex=10.0,
        min_endgame_waystone_tier=15,
        min_gold_stack_endgame=1500,
        min_uncut_gem_level=19,
        min_unid_tier_generic=5,
        min_unid_tier_build=4,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=True,
        hide_campaign_clutter=True,
        show_routine_salvage=False,
        hide_endgame_trash_flasks_jewellery=True,
        generic_unique_tier="d",
    ),
}

# Offline Patch 0.5.5 Exalted-equivalent baseline when live EconomyService is not queried
OFFLINE_BASELINE_EXALTED: dict[str, float] = {
    "Mirror of Kalandra": 250_000.0,
    "Hinekora's Lock": 35_000.0,
    "Zarokh's Reliquary Key: Temporalis": 95_000.0,
    "Zarokh's Reliquary Key: Against the Darkness": 1_800.0,
    "Divine Orb": 420.0,
    "Fracturing Orb": 650.0,
    "Perfect Jeweller's Orb": 520.0,
    "Perfect Exalted Orb": 480.0,
    "Perfect Chaos Orb": 320.0,
    "Vaal Cultivation Orb": 310.0,
    "Omen of Whittling": 900.0,
    "Omen of Light": 780.0,
    "Omen of Sinistral Erasure": 620.0,
    "Omen of Dextral Erasure": 620.0,
    "Omen of Sinistral Annulment": 540.0,
    "Omen of Dextral Annulment": 540.0,
    "Omen of Corruption": 140.0,
    "Omen of Sanctification": 160.0,
    "Omen of Sinistral Crystallisation": 85.0,
    "Omen of Dextral Crystallisation": 85.0,
    "Azmeri Reliquary Key": 220.0,
    "Origin Core": 180.0,
    "Origin Cradle": 120.0,
    "Ancient Jawbone": 95.0,
    "Ancient Rib": 95.0,
    "Ancient Collarbone": 95.0,
    "Greater Jeweller's Orb": 45.0,
    "Greater Exalted Orb": 32.0,
    "Greater Chaos Orb": 24.0,
    "Primary Calamity Fragment": 55.0,
    "Secondary Calamity Fragment": 48.0,
    "Tertiary Calamity Fragment": 48.0,
    "Ancient Crisis Fragment": 65.0,
    "Weathered Crisis Fragment": 42.0,
    "Faded Crisis Fragment": 42.0,
    "Orb of Annulment": 28.0,
    "Orb of Chance": 14.0,
    "Chaos Orb": 6.5,
    "Gemcutter's Prism": 8.0,
    "Glassblower's Bauble": 4.5,
    "Exalted Orb": 1.0,
    "Vaal Orb": 1.8,
    "Orb of Alchemy": 1.2,
    "Regal Orb": 0.65,
    "Artificer's Orb": 0.8,
    "Lesser Jeweller's Orb": 0.6,
    "Armourer's Scrap": 0.35,
    "Blacksmith's Whetstone": 0.35,
    "Arcanist's Etcher": 0.45,
    "Orb of Augmentation": 0.08,
    "Orb of Transmutation": 0.05,
    "Scroll of Wisdom": 0.02,
}

CHANCING_BASES_055: tuple[str, ...] = (
    "Stellar Amulet",
    "Heavy Belt",
    "Sapphire Ring",
    "Gold Ring",
    "Emerald Ring",
    "Solar Amulet",
)

ENDGAME_JEWELLERY_BASES_055: tuple[str, ...] = (
    "Breach Ring",
    "Amethyst Ring",
    "Prismatic Ring",
    "Stellar Amulet",
    "Solar Amulet",
    "Heavy Belt",
    "Utility Belt",
)

META_CRAFTING_BASES_055: tuple[str, ...] = (
    "Gemini Bow",
    "Warmonger Bow",
    "Attuned Wand",
    "Siphoning Wand",
    "Galvanic Wand",
    "Slicing Quarterstaff",
    "Crackling Quarterstaff",
    "Omen Sceptre",
    "Rattling Sceptre",
)

ULTIMATE_FLASKS_055: tuple[str, ...] = (
    "Ultimate Life Flask",
    "Ultimate Mana Flask",
)

CHASE_UNIQUE_BASELINE_EXALTED: tuple[tuple[str, float], ...] = (
    ("Silk Robe", 650_000.0),
    ("Stellar Amulet", 45_000.0),
    ("Heavy Belt", 32_000.0),
    ("Emerald", 2_000.0),
    ("Sapphire", 1_500.0),
    ("Ruby", 1_500.0),
    ("Time-Lost Diamond", 25_000.0),
    ("Diamond", 8_000.0),
    ("Furtive Wraps", 4_500.0),
    ("Utility Belt", 18_000.0),
    ("Armoured Cap", 1_800.0),
)

HIGHLIGHT_055_CANDIDATES: tuple[str, ...] = (
    "Zarokh's Reliquary Key: Temporalis",
    "Zarokh's Reliquary Key: Against the Darkness",
    "Azmeri Reliquary Key",
    "Origin Core",
    "Origin Cradle",
    "Primary Calamity Fragment",
    "Secondary Calamity Fragment",
    "Tertiary Calamity Fragment",
    "Ancient Crisis Fragment",
    "Weathered Crisis Fragment",
    "Faded Crisis Fragment",
    "Preserved Vertebrae",
)

FUNGIBLE_FILTER_CLASSES: frozenset[str] = frozenset(
    {
        "Stackable Currency",
        "Omen",
        "Augment",
        "Tablet",
        "Pinnacle Keys",
        "Vault Keys",
        "Breachstones",
        "Map Fragments",
        "Trial Coins",
        "Inscribed Ultimatum",
        "Wombgifts",
    }
)

SSF_CORE_CURRENCIES: frozenset[str] = frozenset(
    {
        "Exalted Orb",
        "Regal Orb",
        "Orb of Alchemy",
        "Vaal Orb",
        "Artificer's Orb",
        "Lesser Jeweller's Orb",
    }
)


def _quote_list(items: Sequence[str]) -> str:
    return " ".join(f'"{x}"' for x in sorted(dict.fromkeys(items)))


def _style_lines(
    style: TierVisualStyle,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    lines = [
        f"\tSetFontSize {style.font_size}",
        f"\tSetTextColor {style.text_color.to_filter_tokens()}",
        f"\tSetBorderColor {style.border_color.to_filter_tokens()}",
        f"\tSetBackgroundColor {style.background_color.to_filter_tokens()}",
    ]
    clip = sound_pack.clips.get(style.tier.value) if sound_pack else None
    if style.builtin_sound_id is not None and not (clip and require_custom_sounds):
        lines.append(f"\tPlayAlertSound {style.builtin_sound_id} {style.sound_volume}")
    if clip is not None:
        kw = "CustomAlertSound" if require_custom_sounds else "CustomAlertSoundOptional"
        lines.append(f'\t{kw} "{clip.relative_filter_path}" {style.sound_volume}')
    if style.beam is not None:
        lines.append(f"\t{style.beam.to_filter_line()}")
    if style.minimap_icon is not None:
        lines.append(f"\t{style.minimap_icon.to_filter_line()}")
    return lines


def _render_show_block(
    meta_type: str,
    meta_tier: str,
    conditions: Sequence[str],
    style: TierVisualStyle,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
    section_comment: str | None = None,
) -> str:
    out: list[str] = []
    if section_comment:
        out.append(f"# {section_comment}")
    out.append(f"Show # $type->{meta_type} $tier->{meta_tier}")
    for cond in conditions:
        out.append(f"\t{cond}")
    out.extend(
        _style_lines(style, sound_pack=sound_pack, require_custom_sounds=require_custom_sounds)
    )
    return "\n".join(out)


def emit_header_banner(
    *,
    filter_name: str,
    strict_tier: StrictnessTier,
    resolved_theme: VisualThemeSpec,
    sound_pack: SoundPackManifest | None,
    league: str,
    use_live_economy: bool,
) -> str:
    price_source = league if use_live_economy else f"offline {POE2_PATCH} reference prices"
    banner_bar = "#" + "=" * 95
    return "\n".join(
        [
            banner_bar,
            f"# poe2brain Loot Filter — PoE2 Patch {POE2_PATCH} ({price_source})",
            f"# FILTER:     {filter_name}",
            f"# STRICTNESS: {strict_tier.value}",
            f"# THEME:      {resolved_theme.id} ({resolved_theme.name})",
            f"# SOUNDPACK:  {sound_pack.pack_id if sound_pack else 'builtin_poe2'}",
            banner_bar,
        ]
    )


def emit_override_blocks(
    index: FilterGamedataIndex,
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
    blocks: list[str] = []
    price_map = prices_ex or OFFLINE_BASELINE_EXALTED
    policy = STRICTNESS_POLICIES[strictness]

    key_tiers: dict[str, list[str]] = {"s_plus": [], "s": [], "a": [], "b": []}
    for nm in HIGHLIGHT_055_CANDIDATES if include_economy else ():
        if nm not in index.basetype_to_classes or nm in index.dormant_or_removed_basetypes:
            continue
        val = float(price_map.get(nm, 35.0))
        if val >= 400.0:
            key_tiers["s_plus"].append(nm)
        elif val >= 90.0:
            key_tiers["s"].append(nm)
        elif val >= 20.0:
            key_tiers["a"].append(nm)
        elif val >= policy.min_currency_ex:
            key_tiers["b"].append(nm)

    for tk in ("s_plus", "s", "a", "b"):
        if key_tiers[tk]:
            blocks.append(
                _render_show_block(
                    "poe2brain_055_drops",
                    tk,
                    [f"BaseType == {_quote_list(key_tiers[tk])}"],
                    theme.tiers[tk],
                    sound_pack=sound_pack,
                    require_custom_sounds=require_custom_sounds,
                    section_comment=f"Patch {POE2_PATCH} Economy Priority ({tk.upper()})",
                )
            )

    if build_context is not None:
        top_weapons, top_armours = _query_top_bases_for_context(build_context, index)
        b_style = theme.tiers["build_upgrade"]
        w_classes = [
            c
            for c in (build_context.weapon_filter_classes + build_context.offhand_filter_classes)
            if c in index.valid_filter_classes
        ]

        if top_weapons:
            blocks.append(
                _render_show_block(
                    "build_upgrade",
                    "pob_top_weapons_ilvl81",
                    [
                        "Rarity Normal Magic Rare",
                        f"BaseType == {_quote_list(top_weapons)}",
                        "ItemLevel >= 81",
                    ],
                    b_style,
                    sound_pack=sound_pack,
                    require_custom_sounds=require_custom_sounds,
                    section_comment=(
                        "PoB2 Build Priority ("
                        f"{build_context.ascendancy_name or build_context.class_name or 'Slot'}"
                        f" — {build_context.main_skill or 'Main Skill'})"
                    ),
                )
            )
        if top_armours:
            blocks.append(
                _render_show_block(
                    "build_upgrade",
                    "pob_top_armours_ilvl82",
                    [
                        "Rarity Normal Magic Rare",
                        f"BaseType == {_quote_list(top_armours)}",
                        "ItemLevel >= 82",
                    ],
                    b_style,
                    sound_pack=sound_pack,
                    require_custom_sounds=require_custom_sounds,
                )
            )
        if w_classes:
            blocks.append(
                _render_show_block(
                    "build_upgrade",
                    "pob_unid_tiered_weapons",
                    [
                        f"Class == {_quote_list(w_classes)}",
                        "Rarity Rare",
                        f"UnidentifiedItemTier >= {policy.min_unid_tier_build}",
                    ],
                    b_style,
                    sound_pack=sound_pack,
                    require_custom_sounds=require_custom_sounds,
                )
            )
        if build_context.uncapped_resists:
            res_charm_map = {
                "fire": "Ruby Charm",
                "cold": "Sapphire Charm",
                "lightning": "Topaz Charm",
                "chaos": "Amethyst Charm",
            }
            needed_charms = [
                res_charm_map[r]
                for r in build_context.uncapped_resists
                if r in res_charm_map and res_charm_map[r] in index.basetype_to_classes
            ]
            if needed_charms:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "pob_uncapped_resist_charms",
                        [
                            'Class == "Charms"',
                            f"BaseType == {_quote_list(needed_charms)}",
                            "ItemLevel >= 65",
                        ],
                        theme.tiers["b"],
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                    )
                )

        asc_hay = (
            f"{build_context.ascendancy_name or ''} {' '.join(build_context.party_members)}"
        ).lower()
        if any(k in asc_hay for k in ("spirit walker", "shaman")):
            azmeri_idols = sorted(
                bt
                for bt in index.live_poe2_basetypes
                if "Idol" in bt
                and "Augment" in index.basetype_to_classes.get(bt, frozenset())
                and bt not in index.dormant_or_removed_basetypes
            )
            if azmeri_idols:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "pob_azmeri_idols",
                        [
                            'Class == "Augment"',
                            f"BaseType == {_quote_list(azmeri_idols)}",
                        ],
                        b_style,
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                        section_comment="Azmeri Companion & Bonded Idol Priority",
                    )
                )

    return blocks


def bucket_fungible_economy_items(
    index: FilterGamedataIndex,
    prices_ex: Mapping[str, float],
    policy: StrictnessPolicy,
    *,
    league: str,
) -> tuple[dict[str, list[str]], int]:
    tier_buckets: dict[str, list[str]] = {
        "s_plus": [],
        "s": [],
        "a": [],
        "b": [],
        "c": [],
        "d": [],
        "hide": [],
    }
    economy_count = 0
    is_ssf_league = "ssf" in league.lower()

    for bt_name in sorted(index.live_poe2_basetypes):
        if bt_name in index.dormant_or_removed_basetypes or bt_name == "Gold":
            continue
        fcs = index.basetype_to_classes.get(bt_name, frozenset())
        if not (fcs & FUNGIBLE_FILTER_CLASSES):
            continue
        ex_val = prices_ex.get(bt_name)
        if ex_val is not None:
            economy_count += 1
        else:
            if "Vault Keys" in fcs or "Pinnacle Keys" in fcs:
                ex_val = 65.0
            elif "Omen" in fcs or "Tablet" in fcs or "Breachstones" in fcs:
                ex_val = 8.0
            elif "Augment" in fcs:
                ex_val = 2.5 if "Soul Core" in bt_name or "Greater" in bt_name else 0.8
            else:
                ex_val = 0.5

        if ex_val >= 350.0:
            tier_buckets["s_plus"].append(bt_name)
        elif ex_val >= 60.0:
            tier_buckets["s"].append(bt_name)
        elif ex_val >= 12.0:
            tier_buckets["a"].append(bt_name)
        elif ex_val >= 2.0:
            tier_buckets["b"].append(bt_name)
        elif ex_val >= max(0.35, policy.min_currency_ex) or (
            is_ssf_league and bt_name in SSF_CORE_CURRENCIES
        ):
            tier_buckets["c"].append(bt_name)
        elif ex_val >= policy.min_currency_ex:
            tier_buckets["d"].append(bt_name)
        else:
            tier_buckets["hide"].append(bt_name)

    return tier_buckets, economy_count


def emit_currency_sections(
    tier_buckets: Mapping[str, Sequence[str]],
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = []
    for tk in ("s_plus", "s", "a", "b", "c", "d"):
        items = tier_buckets[tk]
        if not items:
            continue
        sections.append(
            _render_show_block(
                "currency",
                tk,
                [f"BaseType == {_quote_list(items)}"],
                theme.tiers[tk],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment=f"Economy Fungibles — Tier {tk.upper()} ({len(items)} bases)",
            )
        )

    if tier_buckets["hide"]:
        sections.append(
            "\n".join(
                [
                    "# Hide below-threshold low-value currency in Endgame (shown in Campaign)",
                    "Hide # $type->currency $tier->exhide",
                    "\tAreaLevel >= 65",
                    f"\tBaseType == {_quote_list(tier_buckets['hide'])}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    return sections


def emit_unique_sections(
    unique_min_max: Mapping[str, tuple[float, float]],
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = []
    pure_chase_uniques = [
        bt for bt, (mn, mx) in unique_min_max.items() if mx >= 200.0 and mn >= 50.0
    ]
    multibase_jackpots = [
        bt for bt, (mn, mx) in unique_min_max.items() if mx >= 200.0 and mn < 50.0
    ]

    sections.append(
        _render_show_block(
            "uniques",
            "vaal_or_twice_corrupted",
            ["Rarity Unique", "TwiceCorrupted True"],
            theme.tiers["s_plus"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Uniques — Twice-Corrupted & Chase Tiering",
        )
    )
    if pure_chase_uniques:
        sections.append(
            _render_show_block(
                "uniques",
                "s_plus",
                ["Rarity Unique", f"BaseType == {_quote_list(pure_chase_uniques)}"],
                theme.tiers["s_plus"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    if multibase_jackpots:
        sections.append(
            _render_show_block(
                "uniques",
                "multispecialhigh",
                ["Rarity Unique", f"BaseType == {_quote_list(multibase_jackpots)}"],
                theme.tiers["s"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment="Multi-Base Boss/Chase Unique Check (never hide shared base!)",
            )
        )
    sections.append(
        _render_show_block(
            "uniques",
            "any_unique",
            ["Rarity Unique"],
            theme.tiers[policy.generic_unique_tier],
            sound_pack=sound_pack if policy.generic_unique_tier != "d" else None,
            require_custom_sounds=require_custom_sounds,
        )
    )
    return sections


def emit_waystone_sections(
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "waystones",
            "waystone_t15_t16",
            ['Class == "Waystones"', "WaystoneTier >= 15"],
            theme.tiers["waystone_high"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Atlas Waystones (T15+ Pinnacle Sustain & Progression)",
        )
    ]
    if policy.min_endgame_waystone_tier < 15:
        sections.append(
            _render_show_block(
                "waystones",
                "waystone_prog",
                [
                    'Class == "Waystones"',
                    f"WaystoneTier >= {policy.min_endgame_waystone_tier}",
                    "WaystoneTier <= 14",
                ],
                theme.tiers["waystone_prog"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    if policy.min_endgame_waystone_tier > 1:
        sections.append(
            "\n".join(
                [
                    "Hide # $type->waystones $tier->exhide",
                    '\tClass == "Waystones"',
                    "\tAreaLevel >= 78",
                    f"\tWaystoneTier < {policy.min_endgame_waystone_tier}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    return sections


def emit_gem_sections(
    strict_tier: StrictnessTier,
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "gems",
            "level_20_gems",
            [
                'Class == "Uncut Skill Gems" "Uncut Spirit Gems" "Skill Gems" "Support Gems"',
                "GemLevel >= 20",
            ],
            theme.tiers["s"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Uncut Skill/Spirit Gems (Lv20 S-Tier, Lv19 A-Tier) & Support Gems",
        ),
        _render_show_block(
            "gems",
            "level_19_uncut",
            [
                'Class == "Uncut Skill Gems" "Uncut Spirit Gems"',
                "ItemLevel == 19",
            ],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        ),
    ]
    if policy.min_uncut_gem_level < 19:
        sections.append(
            _render_show_block(
                "gems",
                "uncut_progression",
                [
                    'Class == "Uncut Skill Gems" "Uncut Spirit Gems"',
                    f"ItemLevel >= {policy.min_uncut_gem_level}",
                    "ItemLevel <= 18",
                ],
                theme.tiers["b"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    if strict_tier in (StrictnessTier.VERY_STRICT, StrictnessTier.UBER_STRICT):
        sections.append(
            _render_show_block(
                "gems",
                "uncut_support_top",
                ['Class == "Uncut Support Gems"', "ItemLevel >= 4"],
                theme.tiers["c"],
            )
        )
        sections.append(
            "\n".join(
                [
                    "Hide # $type->gems $tier->uncut_support_low",
                    '\tClass == "Uncut Support Gems"',
                    "\tAreaLevel >= 72",
                    "\tItemLevel < 4",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    else:
        sections.append(
            _render_show_block(
                "gems",
                "uncut_support",
                ['Class == "Uncut Support Gems"'],
                theme.tiers["c"],
            )
        )
    if policy.min_uncut_gem_level > 1:
        sections.append(
            "\n".join(
                [
                    "Hide # $type->gems $tier->uncut_low",
                    '\tClass == "Uncut Skill Gems" "Uncut Spirit Gems"',
                    "\tAreaLevel >= 70",
                    f"\tItemLevel < {policy.min_uncut_gem_level}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    return sections


def emit_jewels_and_crafting_sections(
    index: FilterGamedataIndex,
    strict_tier: StrictnessTier,
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "jewels_relics",
            "endgame",
            ['Class == "Jewels" "Relics" "Expedition Logbook"'],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Jewels, Sanctum Relics & Logbooks",
        )
    ]

    live_chancing = [b for b in CHANCING_BASES_055 if b in index.live_poe2_basetypes]
    if live_chancing and strict_tier != StrictnessTier.UBER_STRICT:
        sections.append(
            _render_show_block(
                "chancing",
                "chance_bases",
                ["Rarity Normal", f"BaseType == {_quote_list(live_chancing)}"],
                theme.tiers["chancing"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment="Orb of Chance Jackpot White Bases",
            )
        )

    sections.append(
        _render_show_block(
            "exceptional_gear",
            "over_quality_21",
            ["Quality >= 21", "Rarity Normal Magic Rare"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment=(
                "Exceptional Over-Quality (21%+), Over-Socket (3+), Fractured & Tiered Gear"
            ),
        )
    )
    sections.append(
        _render_show_block(
            "exceptional_gear",
            "over_sockets_3",
            ["Sockets >= 3", "Rarity Normal Magic Rare"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )
    )
    sections.append(
        _render_show_block(
            "exceptional_gear",
            "fractured",
            ["FracturedItem True"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )
    )
    sections.append(
        _render_show_block(
            "exceptional_gear",
            "unid_tier_high",
            ["Rarity Rare", f"UnidentifiedItemTier >= {max(4, policy.min_unid_tier_generic)}"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )
    )
    if policy.min_unid_tier_generic < 4:
        sections.append(
            _render_show_block(
                "exceptional_gear",
                "unid_tier_mid",
                [
                    "Rarity Rare",
                    f"UnidentifiedItemTier >= {policy.min_unid_tier_generic}",
                    "UnidentifiedItemTier <= 3",
                ],
                theme.tiers["b"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )

    live_jewellery = [b for b in ENDGAME_JEWELLERY_BASES_055 if b in index.live_poe2_basetypes]
    if live_jewellery:
        jewel_ilvl = 82 if strict_tier == StrictnessTier.UBER_STRICT else 81
        sections.append(
            _render_show_block(
                "crafting_bases",
                "jewellery_ilvl81",
                [
                    "Rarity Normal Magic Rare",
                    f"BaseType == {_quote_list(live_jewellery)}",
                    f"ItemLevel >= {jewel_ilvl}",
                ],
                theme.tiers["b"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment=(
                    f"High-ilvl Endgame Jewellery & Meta Crafting Bases (ilvl {jewel_ilvl}+)"
                ),
            )
        )

    live_meta_weapons = [b for b in META_CRAFTING_BASES_055 if b in index.live_poe2_basetypes]
    if live_meta_weapons and strict_tier != StrictnessTier.UBER_STRICT:
        sections.append(
            _render_show_block(
                "crafting_bases",
                "meta_weapons_ilvl82",
                [
                    "Rarity Normal Magic Rare",
                    f"BaseType == {_quote_list(live_meta_weapons)}",
                    "ItemLevel >= 82",
                ],
                theme.tiers["b"],
            )
        )

    live_ult_flasks = [b for b in ULTIMATE_FLASKS_055 if b in index.live_poe2_basetypes]
    if live_ult_flasks and policy.show_routine_salvage:
        sections.append(
            _render_show_block(
                "flasks",
                "ultimate_quality",
                [
                    f"BaseType == {_quote_list(live_ult_flasks)}",
                    "Quality >= 15",
                ],
                theme.tiers["c"],
                section_comment="Quality Ultimate Flasks & Routine Salvage (Strict and below)",
            )
        )
    if policy.show_routine_salvage:
        sections.append(
            _render_show_block(
                "salvage",
                "multi_sockets",
                ["Sockets >= 2", "Rarity Normal Magic Rare"],
                theme.tiers["c"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
        sections.append(
            _render_show_block(
                "salvage",
                "high_quality",
                ["Quality >= 15", "Rarity Normal Magic Rare"],
                theme.tiers["c"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    return sections


def emit_gold_sections(
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "gold",
            "gold_high",
            ['BaseType == "Gold"', "StackSize >= 1500"],
            theme.tiers["gold_high"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Gold Piles",
        )
    ]
    if policy.min_gold_stack_endgame > 1:
        if policy.min_gold_stack_endgame < 1500:
            sections.append(
                _render_show_block(
                    "gold",
                    "gold_mid",
                    [
                        'BaseType == "Gold"',
                        f"StackSize >= {policy.min_gold_stack_endgame}",
                        "StackSize < 1500",
                    ],
                    theme.tiers["gold_low"],
                )
            )
        sections.append(
            "\n".join(
                [
                    "Hide # $type->gold $tier->dust",
                    '\tBaseType == "Gold"',
                    "\tAreaLevel >= 68",
                    f"\tStackSize < {policy.min_gold_stack_endgame}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    else:
        sections.append(
            _render_show_block(
                "gold",
                "gold_low",
                ['BaseType == "Gold"', "StackSize < 1500"],
                theme.tiers["gold_low"],
            )
        )
    return sections


def emit_safety_and_hide_sections(
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "quest",
            "safety",
            ['Class == "Quest Items" "Instance Local Items"'],
            theme.tiers["a"],
            section_comment="Quest & Instance Items (Never Hide)",
        )
    ]

    gear_classes = sorted(
        WEAPON_FILTER_CLASSES | OFFHAND_FILTER_CLASSES | set(ARMOUR_FILTER_CLASSES)
    )
    if policy.hide_endgame_untiered_rares:
        sections.append(
            "\n".join(
                [
                    "# Endgame Clutter Filter — Hide Untiered Rares & Normal/Magic Bases",
                    "Hide # $type->hidelayer $tier->raresendgame",
                    "\tAreaLevel >= 68",
                    "\tRarity Rare",
                    f"\tClass == {_quote_list(gear_classes)}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    if policy.hide_endgame_normal_magic_gear:
        sections.append(
            "\n".join(
                [
                    "Hide # $type->hidelayer $tier->normalmagicendgame",
                    "\tAreaLevel >= 65",
                    "\tRarity Normal Magic",
                    f"\tClass == {_quote_list(gear_classes)}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    if policy.hide_endgame_trash_flasks_jewellery:
        sections.append(
            "\n".join(
                [
                    "# Hide non-priority endgame Flasks, Charms & low Normal/Magic Jewellery",
                    "Hide # $type->hidelayer $tier->flasks_charms_endgame",
                    "\tAreaLevel >= 68",
                    '\tClass == "Life Flasks" "Mana Flasks" "Charms"',
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
        sections.append(
            "\n".join(
                [
                    "Hide # $type->hidelayer $tier->jewellery_normal_magic_endgame",
                    "\tAreaLevel >= 68",
                    "\tRarity Normal Magic",
                    '\tClass == "Rings" "Amulets" "Belts"',
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )

    sections.append(
        _render_show_block(
            "safety_fallback",
            "anyremaining",
            [],
            theme.tiers["d"],
            section_comment="Campaign & Unknown New-Item Safety Fallback",
        )
    )
    return sections
