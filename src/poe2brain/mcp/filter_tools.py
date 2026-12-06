# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from poe2brain.config import (
    CN_FILTER_DIR_HELP,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    GameRealm,
    get_cache_dir,
    get_game_realm,
)
from poe2brain.filters import (
    BUILTIN_THEME_PRESETS,
    STRICTNESS_POLICIES,
    FilterValidator,
    SoundPackGenerator,
    audit_theme_cvd,
    compose_theme,
    detect_poe2_filter_dir,
    extract_build_filter_context,
    extract_build_filter_context_from_xml,
    get_visual_theme,
    heal_filter_text,
    install_filter_bundle,
    list_visual_themes,
    merge_build_filter_contexts,
    render_filter_preview_html,
)
from poe2brain.filters.preview import resolve_filter_install_dir
from poe2brain.filters.soundpacks import SCALE_INTERVALS
from poe2brain.filters.themes import parse_look_intent
from poe2brain.mcp import common
from poe2brain.models.filters import (
    BuildFilterContext,
    SoundPackManifest,
    SoundPackStyle,
    SoundSynthesisParams,
    StrictnessTier,
    VisualThemeSpec,
)
from poe2brain.ninja import NinjaBuildsService, decode_pob2_code_to_xml
from poe2brain.pob.local_sync import build_input_file

_NEVERSINK_STRICTNESS_ALIASES: dict[str, StrictnessTier] = {
    "soft": StrictnessTier.SOFT,
    "0_soft": StrictnessTier.SOFT,
    "regular": StrictnessTier.REGULAR,
    "1_regular": StrictnessTier.REGULAR,
    "semi_strict": StrictnessTier.SEMI_STRICT,
    "semistrict": StrictnessTier.SEMI_STRICT,
    "2_semi_strict": StrictnessTier.SEMI_STRICT,
    "neversink": StrictnessTier.SEMI_STRICT,
    "strict": StrictnessTier.STRICT,
    "3_strict": StrictnessTier.STRICT,
    "very_strict": StrictnessTier.VERY_STRICT,
    "verystrict": StrictnessTier.VERY_STRICT,
    "4_very_strict": StrictnessTier.VERY_STRICT,
    "uber_strict": StrictnessTier.UBER_STRICT,
    "uberstrict": StrictnessTier.UBER_STRICT,
    "5_uber_strict": StrictnessTier.UBER_STRICT,
    "uber_plus_strict": StrictnessTier.UBER_STRICT,
    "6_uber_plus_strict": StrictnessTier.UBER_STRICT,
}

_SOUND_STYLE_DESCRIPTIONS: dict[SoundPackStyle, str] = {
    SoundPackStyle.CELESTIAL_CHIME: (
        "5-voice stereo-panned FM crystalline bell arpeggio with detuned shimmer."
    ),
    SoundPackStyle.RITUAL_GONG: (
        "Inharmonic bronze gong partials with sub-bass transient punch and stereo beating."
    ),
    SoundPackStyle.CYBER_SYNTH: (
        "Detuned band-limited sawtooth synthwave lead with octave sub-bass."
    ),
    SoundPackStyle.ARCADE_RETRO: (
        "25%/50% duty-cycle chiptune pulse arpeggio with triangle sub-bass."
    ),
    SoundPackStyle.ZEN_MINIMAL: (
        "Low-fatigue Rhodes-style electric piano tine ticks for marathon mapping."
    ),
    SoundPackStyle.VOICE_CALLOUT: (
        "Instant 140ms FM chime attack mixed with auto-ducked spoken tier callouts."
    ),
}


def _resolve_strictness_tier(raw: str) -> StrictnessTier:
    cleaned = raw.strip().lower()
    if cleaned.startswith("neversink:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    norm = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    if norm in _NEVERSINK_STRICTNESS_ALIASES:
        return _NEVERSINK_STRICTNESS_ALIASES[norm]
    valid = ", ".join(t.value for t in StrictnessTier)
    raise ValueError(f"Unsupported strictness {raw!r} (expected one of: {valid}).")


def _normalize_cvd_flag(cvd_safe: str | bool | None) -> str | bool | None:
    if cvd_safe is None or cvd_safe is False:
        return None
    if cvd_safe is True:
        return True
    s_val = str(cvd_safe).strip().lower()
    if s_val in ("", "false", "0", "none", "off"):
        return None
    if s_val in ("true", "1", "yes", "on", "cvd", "colorblind", "colorblind_safe"):
        return True
    if s_val in ("deuteranopia", "protanopia", "tritanopia"):
        return s_val
    raise ValueError(
        f"Unsupported cvd_safe {cvd_safe!r} "
        "(expected 'deuteranopia', 'protanopia', 'tritanopia', or true)."
    )


def _resolve_visual_theme(
    theme: str | None,
    look: str | None,
    *,
    cvd_safe: str | bool | None = None,
    default_preset: str | None = "forbidden_abyss",
) -> VisualThemeSpec | None:
    eff_cvd = _normalize_cvd_flag(cvd_safe)
    has_look = bool(look is not None and look.strip())
    if has_look or eff_cvd is not None:
        base_p: str | None = None
        if theme and theme.strip() and theme.strip().lower() != "none":
            norm_base = theme.strip().lower().replace("-", "_")
            base_p = norm_base if norm_base in BUILTIN_THEME_PRESETS else get_visual_theme(theme).id
        return compose_theme(
            look.strip() if (look and look.strip()) else None,
            base_preset=base_p,
            cvd_safe=eff_cvd,
        )
    if theme is not None and theme.strip():
        if theme.strip().lower() == "none":
            return None
        return get_visual_theme(theme)
    if default_preset is not None:
        return get_visual_theme(default_preset)
    return None


def _try_decode_pob_source_to_xml_fast(raw_source: str) -> str | None:
    """Resolve a PoB2 code, XML string, file path, or remote URL to XML without booting LuaJIT."""
    trimmed = raw_source.strip()
    if not trimmed or trimmed.startswith("{"):
        return None
    if (path := build_input_file(trimmed)) is not None:
        trimmed = path.read_text(encoding="utf-8").strip()
        if trimmed.startswith("{"):
            return None
    if trimmed.lower().startswith(("http://", "https://")):
        ninja_svc = NinjaBuildsService(meta_service=common.get_meta_service())
        try:
            imp = ninja_svc.fetch_character(trimmed, load_into_pob=False)
            return decode_pob2_code_to_xml(imp.pob_code)
        except Exception:
            return None
        finally:
            ninja_svc.close()
    try:
        return decode_pob2_code_to_xml(trimmed)
    except ValueError:
        return None


def _extract_slot_filter_context_fast(s_name: str) -> BuildFilterContext:
    """Extract BuildFilterContext for a persisted slot without booting LuaJIT when possible."""
    snap_path = common.get_pob_slot_snapshot_path(s_name)
    if snap_path.is_file():
        xml_text = snap_path.read_text(encoding="utf-8")
        if "<PlayerStat" in xml_text:
            return extract_build_filter_context_from_xml(xml_text)

    if common._BUILD_SVC is not None and (
        common._BUILD_SVC.bridge.is_running or common._BUILD_SVC.bridge.is_hibernated
    ):
        common.ensure_pob_slot_loaded(common._BUILD_SVC, slot=s_name, require_existing=True)
        return extract_build_filter_context(common._BUILD_SVC, slot=s_name)

    if snap_path.is_file():
        b_svc = common.get_build_service()
        common.ensure_pob_slot_loaded(b_svc, slot=s_name, require_existing=True)
        return extract_build_filter_context(b_svc, slot=s_name)

    raise ValueError(
        f"No PoB2 build loaded in slot {s_name!r}. "
        f"Load one first via poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {s_name}'."
    )


def _resolve_build_filter_context(
    *,
    pob: str | None,
    slot: str | None,
    slots: Sequence[str] | str | None = None,
) -> BuildFilterContext | None:
    contexts: list[BuildFilterContext] = []
    extra_slots = common._coerce_csv_or_list(slots)

    if pob is not None and pob.strip():
        target_slot = slot.strip() if (slot and slot.strip() and "," not in slot) else "main"
        fast_xml = _try_decode_pob_source_to_xml_fast(pob.strip())
        if fast_xml is not None and "<PlayerStat" in fast_xml:
            common._write_pob_slot_xml_atomic(fast_xml, slot=target_slot)
            for bucket in common._HYDRATED_SLOTS.values():
                bucket.pop(target_slot, None)
            contexts.append(extract_build_filter_context_from_xml(fast_xml))
        else:
            b_svc = common.get_build_service()
            b_svc.load_build(pob.strip(), slot=target_slot)
            common.save_pob_slot_snapshot(b_svc, target_slot)
            contexts.append(extract_build_filter_context(b_svc, slot=target_slot))
        for s_name in extra_slots:
            if s_name == target_slot:
                continue
            contexts.append(_extract_slot_filter_context_fast(s_name))
    else:
        combined_slots = list(dict.fromkeys([*common._coerce_csv_or_list(slot), *extra_slots]))
        for s_name in combined_slots:
            contexts.append(_extract_slot_filter_context_fast(s_name))

    if not contexts:
        return None
    if len(contexts) == 1:
        return contexts[0]
    return merge_build_filter_contexts(contexts)


def _maybe_synthesize_sound_pack(
    *,
    sound_style: str | None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: Mapping[str, str] | Sequence[str] | str | None = None,
    voice_language: str = "en",
    sound_dir: str | Path | None = None,
    out_path: str | Path | None = None,
    preview_html: str | Path | None = None,
    install: bool = False,
    install_dir: str | Path | None = None,
) -> SoundPackManifest | None:
    if sound_style is not None and sound_style.strip().lower() == "none":
        return None

    callout_map = common._parse_callouts_arg(custom_callouts)

    if sound_style is None or not sound_style.strip():
        if callout_map:
            style_enum = SoundPackStyle.VOICE_CALLOUT
        elif (
            warm_night_mode
            or lowpass_hz is not None
            or sound_dir is not None
            or preview_html is not None
            or install
        ):
            style_enum = SoundPackStyle.CELESTIAL_CHIME
        else:
            return None
    else:
        norm_style = sound_style.strip().lower().replace("-", "_")
        try:
            style_enum = SoundPackStyle(norm_style)
        except ValueError as exc:
            valid = ", ".join([s.value for s in SoundPackStyle] + ["none"])
            raise ValueError(
                f"Unsupported sound_style {sound_style!r} (expected one of: {valid})."
            ) from exc

    norm_scale = scale.strip().lower()
    if norm_scale not in SCALE_INTERVALS:
        valid_scales = ", ".join(SCALE_INTERVALS)
        raise ValueError(f"Unsupported scale {scale!r} (expected one of: {valid_scales}).")

    params = SoundSynthesisParams(
        musical_key=musical_key.strip().upper() or "D",
        scale=norm_scale,  # type: ignore[arg-type]
        warm_night_mode=bool(warm_night_mode),
        lowpass_hz=lowpass_hz,
        voice_language="zh" if voice_language == "zh" else "en",
        custom_callouts=callout_map,
    )

    pack_id: str | None = None
    if sound_dir is not None:
        sd = Path(sound_dir).expanduser()
        if sd.name.startswith("poe2brain_"):
            output_root = sd.parent
            pack_id = sd.name
        else:
            output_root = sd
    elif out_path is not None:
        output_root = Path(out_path).expanduser().parent
    elif install:
        output_root = (
            Path(install_dir).expanduser() if install_dir is not None else detect_poe2_filter_dir()
        )
    else:
        output_root = get_cache_dir() / "soundpacks"

    return SoundPackGenerator().generate_pack(
        output_root,
        style=style_enum,
        pack_id=pack_id,
        params=params,
        custom_callouts=callout_map or None,
        warm_night_mode=bool(warm_night_mode),
        lowpass_hz=lowpass_hz,
    )


def execute_filter_presets() -> dict[str, Any]:
    cn = get_game_realm() == GameRealm.CN
    filter_dir = None if cn else detect_poe2_filter_dir()
    themes = list_visual_themes()
    return {
        "patch": POE2_PATCH,
        "default_league": None if cn else DEFAULT_LEAGUE,
        "detected_poe2_filter_dir": str(filter_dir) if filter_dir else None,
        "detected_poe2_filter_dir_exists": bool(filter_dir and filter_dir.is_dir()),
        **({"game_realm": "cn", "install_hint": CN_FILTER_DIR_HELP} if cn else {}),
        "theme_count": len(themes),
        "visual_themes": [
            {
                "id": t.id,
                "name": t.name,
                "description": t.description,
                "min_contrast_ratio": t.min_contrast_ratio,
                "s_plus_style": {
                    "font_size": t.tiers["s_plus"].font_size,
                    "text_hex": t.tiers["s_plus"].text_color.to_hex(),
                    "border_hex": t.tiers["s_plus"].border_color.to_hex(),
                    "background_hex": t.tiers["s_plus"].background_color.to_hex(),
                    "contrast_ratio": t.tiers["s_plus"].contrast_ratio,
                },
            }
            for t in themes
        ],
        "strictness_count": len(StrictnessTier),
        "strictness_tiers": [
            {
                "id": st.value,
                "min_currency_ex": pol.min_currency_ex,
                "min_endgame_waystone_tier": pol.min_endgame_waystone_tier,
                "min_gold_stack_endgame": pol.min_gold_stack_endgame,
                "min_uncut_gem_level": pol.min_uncut_gem_level,
                "min_unid_tier_generic": pol.min_unid_tier_generic,
                "min_unid_tier_build": pol.min_unid_tier_build,
                "hide_endgame_normal_magic_gear": pol.hide_endgame_normal_magic_gear,
                "hide_endgame_untiered_rares": pol.hide_endgame_untiered_rares,
            }
            for st, pol in STRICTNESS_POLICIES.items()
        ],
        "sound_style_count": len(SoundPackStyle),
        "sound_styles": [
            {
                "id": s.value,
                "description": _SOUND_STYLE_DESCRIPTIONS[s],
            }
            for s in SoundPackStyle
        ],
        "musical_keys": ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"],
        "synth_scales": list(SCALE_INTERVALS.keys()),
    }


def _shape_filter_output_payload(
    out: dict[str, Any],
    *,
    text: str,
    text_key: str,
    resolved_out: Path | None,
    include_text: bool,
) -> dict[str, Any]:
    out["filter_bytes"] = len(text.encode("utf-8"))
    out["line_count"] = len(text.splitlines())
    if resolved_out is not None:
        out["out_path"] = str(resolved_out)
        if not include_text:
            out.pop(text_key, None)
    return out


def execute_filter_generate(
    *,
    strictness: str = "semi_strict",
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: Mapping[str, str] | Sequence[str] | str | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: Sequence[str] | str | None = None,
    out_path: str | Path | None = None,
    sound_dir: str | Path | None = None,
    preview_html: str | Path | None = None,
    install: bool = False,
    install_dir: str | Path | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    include_text: bool = False,
) -> dict[str, Any]:
    cn = get_game_realm() == GameRealm.CN
    target_dir = resolve_filter_install_dir(install_dir) if install else None
    strict_tier = _resolve_strictness_tier(strictness)
    look_intent = parse_look_intent(look)
    eff_cvd = _normalize_cvd_flag(cvd_safe if cvd_safe is not None else look_intent["cvd_safe"])
    eff_warm_night = bool(warm_night_mode or look_intent["warm_night_mode"])
    eff_sound_style = sound_style if sound_style is not None else look_intent["sound_style"]
    resolved_theme = _resolve_visual_theme(theme, look, cvd_safe=eff_cvd) or get_visual_theme(
        "forbidden_abyss"
    )
    build_ctx = _resolve_build_filter_context(pob=pob, slot=slot, slots=slots)
    sound_pack = _maybe_synthesize_sound_pack(
        sound_style=eff_sound_style,
        musical_key=musical_key,
        scale=scale,
        warm_night_mode=eff_warm_night,
        lowpass_hz=lowpass_hz,
        custom_callouts=custom_callouts,
        voice_language=look_intent.get("voice_language", "en"),
        sound_dir=sound_dir,
        out_path=out_path,
        preview_html=preview_html,
        install=install,
        install_dir=target_dir,
    )

    resolved_out = Path(out_path).expanduser() if out_path is not None else None
    eff_name = (
        filter_name
        or (resolved_out.stem if resolved_out is not None else None)
        or f"poe2brain_{strict_tier.value}"
    )

    gen = common.get_filter_generator()
    result = gen.generate(
        filter_name=eff_name,
        strictness=strict_tier,
        theme=resolved_theme,
        sound_pack=sound_pack,
        league=league,
        use_live_economy=not offline and not cn,
        build_context=build_ctx,
        output_path=resolved_out,
    )

    if cn:
        result.league = None
    if sound_pack is not None:
        result.validation = gen.validator.validate_text(
            result.filter_text,
            filter_dir=Path(sound_pack.pack_dir).parent,
        )

    if install:
        install_filter_bundle(result, target_dir=target_dir, sound_pack=sound_pack)

    if preview_html is not None:
        render_filter_preview_html(
            resolved_theme,
            result=result,
            sound_pack=sound_pack,
            output_path=Path(preview_html).expanduser(),
        )

    out = result.model_dump(mode="json")
    if cn:
        out.update(game_realm="cn", price_source="offline_reference_0.5.5_not_tencent_prices")
    out["theme"] = {
        "id": resolved_theme.id,
        "name": resolved_theme.name,
        "style_prompt": resolved_theme.style_prompt,
        "min_contrast_ratio": resolved_theme.min_contrast_ratio,
    }
    if (
        eff_cvd is not None
        or resolved_theme.id == "colorblind_safe"
        or resolved_theme.base_preset == "colorblind_safe"
    ):
        out["cvd_audit"] = audit_theme_cvd(resolved_theme).model_dump(mode="json")
    out["sound_pack"] = sound_pack.model_dump(mode="json") if sound_pack is not None else None
    return _shape_filter_output_payload(
        out,
        text=result.filter_text,
        text_key="filter_text",
        resolved_out=resolved_out,
        include_text=include_text,
    )


def execute_filter_restyle(
    *,
    source: str,
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: Mapping[str, str] | Sequence[str] | str | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: Sequence[str] | str | None = None,
    out_path: str | Path | None = None,
    sound_dir: str | Path | None = None,
    preview_html: str | Path | None = None,
    install: bool = False,
    install_dir: str | Path | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    base_only: bool = True,
    overwrite: bool = False,
    include_text: bool = False,
) -> dict[str, Any]:
    cn = get_game_realm() == GameRealm.CN
    target_dir = resolve_filter_install_dir(install_dir) if install else None
    base_only = base_only or cn
    raw_src = source.strip()
    if not raw_src:
        raise ValueError("source filter path or NeverSink strictness cannot be empty.")

    source_text: str | None = None
    source_path: Path | None = None
    inferred_strictness = StrictnessTier.SEMI_STRICT

    if "\n" in raw_src or raw_src.lstrip().startswith(("Show", "Hide", "Minimal")):
        source_text = source
    else:
        cand_path = Path(raw_src).expanduser()
        if cand_path.is_file():
            source_path = cand_path
            fname_norm = re.sub(r"[^a-z0-9]+", "_", cand_path.stem.lower())
            for alias_key, st_val in sorted(
                _NEVERSINK_STRICTNESS_ALIASES.items(),
                key=lambda kv: len(kv[0]),
                reverse=True,
            ):
                if alias_key in fname_norm:
                    inferred_strictness = st_val
                    break
        else:
            norm_src = re.sub(
                r"[^a-z0-9]+",
                "_",
                raw_src.lower().removeprefix("neversink:"),
            ).strip("_")
            if norm_src in _NEVERSINK_STRICTNESS_ALIASES:
                inferred_strictness = _NEVERSINK_STRICTNESS_ALIASES[norm_src]
            elif raw_src.endswith(".filter") or "/" in raw_src or "\\" in raw_src:
                raise FileNotFoundError(f"Source filter file not found: {raw_src}")
            else:
                inferred_strictness = _resolve_strictness_tier(raw_src)

    resolved_out = Path(out_path).expanduser() if out_path is not None else None
    eff_name = (
        filter_name
        or (resolved_out.stem if resolved_out is not None else None)
        or f"poe2brain_neversink_{inferred_strictness.value}"
    )
    if source_path is not None and not overwrite:
        src_resolved = source_path.expanduser().resolve()
        if resolved_out is not None and src_resolved == resolved_out.expanduser().resolve():
            raise ValueError(
                f"Refusing to overwrite source filter in place ({resolved_out}). "
                "Choose a separate output path or pass overwrite=True."
            )
        if install and target_dir is not None:
            inst_name = eff_name if eff_name.endswith(".filter") else f"{eff_name}.filter"
            if src_resolved == (target_dir / inst_name).resolve():
                raise ValueError(
                    f"Refusing to overwrite source filter in place ({target_dir / inst_name}). "
                    "Choose a separate --name / --install-dir or pass overwrite=True."
                )

    look_intent = parse_look_intent(look)
    eff_cvd = _normalize_cvd_flag(cvd_safe if cvd_safe is not None else look_intent["cvd_safe"])
    eff_warm_night = bool(warm_night_mode or look_intent["warm_night_mode"])
    eff_sound_style = sound_style if sound_style is not None else look_intent["sound_style"]
    resolved_theme = _resolve_visual_theme(
        theme, look, cvd_safe=eff_cvd, default_preset=None if base_only else "forbidden_abyss"
    )
    if base_only and not (
        eff_sound_style or custom_callouts or eff_warm_night or lowpass_hz is not None
    ):
        eff_sound_style = "none"
    build_ctx = _resolve_build_filter_context(pob=pob, slot=slot, slots=slots)
    sound_pack = _maybe_synthesize_sound_pack(
        sound_style=eff_sound_style,
        musical_key=musical_key,
        scale=scale,
        warm_night_mode=eff_warm_night,
        lowpass_hz=lowpass_hz,
        custom_callouts=custom_callouts,
        voice_language=look_intent.get("voice_language", "en"),
        sound_dir=sound_dir,
        out_path=out_path,
        preview_html=preview_html,
        install=install,
        install_dir=target_dir,
    )

    adapter = common.get_neversink_adapter()
    result = adapter.restyle_and_heal(
        source_filter_text=source_text,
        source_filter_path=source_path,
        strictness=inferred_strictness,
        theme=resolved_theme,
        sound_pack=sound_pack,
        base_only=base_only,
        league=league,
        use_live_economy=not offline and not cn,
        build_context=build_ctx,
        filter_name=eff_name,
        output_path=resolved_out,
        overwrite=overwrite,
    )

    if cn:
        result.league = None
    if sound_pack is not None:
        result.validation = adapter.validator.validate_text(
            result.filter_text,
            filter_dir=Path(sound_pack.pack_dir).parent,
        )

    if install:
        install_filter_bundle(result, target_dir=target_dir, sound_pack=sound_pack)

    if preview_html is not None:
        preview_theme = resolved_theme or get_visual_theme("forbidden_abyss")
        render_filter_preview_html(
            preview_theme,
            result=result,
            sound_pack=sound_pack,
            output_path=Path(preview_html).expanduser(),
        )

    out = result.model_dump(mode="json")
    if cn:
        out.update(game_realm="cn", price_source="source_filter_priorities")
    if resolved_theme is not None and (
        eff_cvd is not None
        or resolved_theme.id == "colorblind_safe"
        or resolved_theme.base_preset == "colorblind_safe"
    ):
        out["cvd_audit"] = audit_theme_cvd(resolved_theme).model_dump(mode="json")
    out["sound_pack"] = sound_pack.model_dump(mode="json") if sound_pack is not None else None
    return _shape_filter_output_payload(
        out,
        text=result.filter_text,
        text_key="filter_text",
        resolved_out=resolved_out,
        include_text=include_text,
    )


def execute_filter_heal(
    *,
    filter_file_or_text: str,
    out_path: str | Path | None = None,
    sound_dir: str | Path | None = None,
    include_text: bool = False,
) -> dict[str, Any]:
    if not filter_file_or_text or not filter_file_or_text.strip():
        raise ValueError("filter_file_or_text cannot be empty.")

    stripped = filter_file_or_text.strip()
    source_path: Path | None = None
    base_dir: Path | None = None

    if "\n" not in stripped and len(stripped) < 1024:
        cand = Path(stripped).expanduser()
        if cand.is_file():
            source_path = cand
            base_dir = cand.parent
            text = cand.read_text(encoding="utf-8")
        elif stripped.endswith(".filter") or "/" in stripped or "\\" in stripped:
            raise FileNotFoundError(f"Filter file not found: {stripped}")
        else:
            text = filter_file_or_text
    else:
        text = filter_file_or_text

    resolved_out = Path(out_path).expanduser() if out_path is not None else None
    resolved_dir = resolved_out.parent if resolved_out is not None else base_dir
    if sound_dir is not None:
        sd = Path(sound_dir).expanduser()
        if (sd / "manifest.json").is_file() and sd.name.startswith("poe2brain_"):
            resolved_dir = sd.parent
        else:
            resolved_dir = sd

    report = heal_filter_text(text, filter_dir=resolved_dir)
    if resolved_out is not None:
        resolved_out.parent.mkdir(parents=True, exist_ok=True)
        resolved_out.write_text(report.healed_text, encoding="utf-8")

    out = report.model_dump(mode="json")
    out["source_path"] = str(source_path) if source_path is not None else None
    out["out_path"] = str(resolved_out) if resolved_out is not None else None
    out["filter_dir"] = str(resolved_dir) if resolved_dir is not None else None
    return _shape_filter_output_payload(
        out,
        text=report.healed_text,
        text_key="healed_text",
        resolved_out=resolved_out,
        include_text=include_text,
    )


def execute_filter_validate(
    *,
    filter_file_or_text: str,
    sound_dir: str | Path | None = None,
) -> dict[str, Any]:
    if not filter_file_or_text or not filter_file_or_text.strip():
        raise ValueError("filter_file_or_text cannot be empty.")

    stripped = filter_file_or_text.strip()
    source_path: Path | None = None
    base_dir: Path | None = None

    if "\n" not in stripped and len(stripped) < 1024:
        cand = Path(stripped).expanduser()
        if cand.is_file():
            source_path = cand
            base_dir = cand.parent
            text = cand.read_text(encoding="utf-8")
        elif stripped.endswith(".filter") or "/" in stripped or "\\" in stripped:
            raise FileNotFoundError(f"Filter file not found: {stripped}")
        else:
            text = filter_file_or_text
    else:
        text = filter_file_or_text

    resolved_dir = base_dir
    if sound_dir is not None:
        sd = Path(sound_dir).expanduser()
        if (sd / "manifest.json").is_file() and sd.name.startswith("poe2brain_"):
            resolved_dir = sd.parent
        else:
            resolved_dir = sd

    report = FilterValidator().validate_text(text, filter_dir=resolved_dir)
    out = report.model_dump(mode="json")
    out["source_path"] = str(source_path) if source_path is not None else None
    out["filter_dir"] = str(resolved_dir) if resolved_dir is not None else None
    return out


@common._mcp_tool
def poe2_filter_presets() -> dict[str, Any]:
    """List PoE2 0.5.5 visual theme presets, strictnesses, soundpack styles, and filter folder."""
    return common._safe_tool_call(execute_filter_presets)


@common._mcp_tool
def poe2_filter_generate(
    strictness: str = "semi_strict",
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: dict[str, str] | list[str] | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: list[str] | str | None = None,
    out_path: str | None = None,
    sound_dir: str | None = None,
    preview_html: str | None = None,
    install: bool = False,
    install_dir: str | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    include_text: bool = False,
) -> dict[str, Any]:
    """Generate a native filter from scratch on request. Usually recommend poe2_filter_restyle."""
    return common._safe_tool_call(
        lambda: execute_filter_generate(
            strictness=strictness,
            theme=theme,
            look=look,
            cvd_safe=cvd_safe,
            sound_style=sound_style,
            musical_key=musical_key,
            scale=scale,
            warm_night_mode=warm_night_mode,
            lowpass_hz=lowpass_hz,
            custom_callouts=custom_callouts,
            pob=pob,
            slot=slot,
            slots=slots,
            out_path=out_path,
            sound_dir=sound_dir,
            preview_html=preview_html,
            install=install,
            install_dir=install_dir,
            filter_name=filter_name,
            league=league,
            offline=offline,
            include_text=include_text,
        )
    )


@common._mcp_tool
def poe2_filter_restyle(
    source: str,
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: dict[str, str] | list[str] | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: list[str] | str | None = None,
    out_path: str | None = None,
    sound_dir: str | None = None,
    preview_html: str | None = None,
    install: bool = False,
    install_dir: str | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    base_only: bool = True,
    overwrite: bool = False,
    include_text: bool = False,
) -> dict[str, Any]:
    """Recommended for creating filters. Branch from a local .filter or NeverSink 'semi_strict'.

    Defaults to base_only=True to keep the base's priorities, colors, and sounds (refuses in-place
    overwrite unless overwrite=True). Pass a look/theme to customize style, or base_only=False for
    international economy and PoB2 override injection.
    """
    return common._safe_tool_call(
        lambda: execute_filter_restyle(
            source=source,
            base_only=base_only,
            overwrite=overwrite,
            theme=theme,
            look=look,
            cvd_safe=cvd_safe,
            sound_style=sound_style,
            musical_key=musical_key,
            scale=scale,
            warm_night_mode=warm_night_mode,
            lowpass_hz=lowpass_hz,
            custom_callouts=custom_callouts,
            pob=pob,
            slot=slot,
            slots=slots,
            out_path=out_path,
            sound_dir=sound_dir,
            preview_html=preview_html,
            install=install,
            install_dir=install_dir,
            filter_name=filter_name,
            league=league,
            offline=offline,
            include_text=include_text,
        )
    )


@common._mcp_tool
def poe2_filter_validate(
    filter_file_or_text: str,
    sound_dir: str | None = None,
) -> dict[str, Any]:
    """Validate a PoE2 0.5.5 .filter file or text against live BaseTypes, Classes, and grammar."""
    return common._safe_tool_call(
        lambda: execute_filter_validate(
            filter_file_or_text=filter_file_or_text,
            sound_dir=sound_dir,
        )
    )


@common._mcp_tool
def poe2_filter_heal(
    filter_file_or_text: str,
    out_path: str | None = None,
    sound_dir: str | None = None,
    include_text: bool = False,
) -> dict[str, Any]:
    """Doctor & auto-heal broken PoE1 / PoE2 0.1 .filter files or text to 0 Patch 0.5.5 errors."""
    return common._safe_tool_call(
        lambda: execute_filter_heal(
            filter_file_or_text=filter_file_or_text,
            out_path=out_path,
            sound_dir=sound_dir,
            include_text=include_text,
        )
    )
