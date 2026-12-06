# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console

from poe2brain.config import GameRealm, get_game_realm, get_preferred_language
from poe2brain.i18n.resolver import BuildLanguage, _normalize_locale, is_zh_language
from poe2brain.output_guard import get_output_controls, serialize_json_payload

console = Console()
err_console = Console(stderr=True)

_LARGE_PAYLOAD_THRESHOLD_BYTES = 16_384

JsonOpt = Annotated[
    bool,
    typer.Option("--json", help="Emit structured JSON output."),
]

FullOpt = Annotated[
    bool,
    typer.Option("--full", help="Return full verbose payload fields instead of slim defaults."),
]

BuildLangOpt = Annotated[
    BuildLanguage | None,
    typer.Option("--lang", help="Output language (en, zh, zh-CN, zh-TW; defaults to `poe2 lang`)."),
]

_CLI_OPEN_BROWSER: bool = False


def set_open_browser(enabled: bool) -> None:
    global _CLI_OPEN_BROWSER
    _CLI_OPEN_BROWSER = enabled


def _emit_json(data: Any, *, full: bool = False) -> None:
    serialized = serialize_json_payload(data)
    typer.echo(serialized)
    effective_full = full or get_output_controls().full
    if not effective_full and len(serialized.encode("utf-8")) > _LARGE_PAYLOAD_THRESHOLD_BYTES:
        from poe2brain.pob.slim import large_payload_stderr_hint

        hint = large_payload_stderr_hint(serialized, full=False)
        if hint:
            typer.echo(hint, err=True)


_logger = logging.getLogger(__name__)


def _background_check_and_auto_update() -> None:
    from poe2brain.setup_tools import get_update_status, maybe_trigger_auto_update

    try:
        status = get_update_status()
        maybe_trigger_auto_update(status)
    except (OSError, ValueError, RuntimeError) as exc:
        _logger.debug("Background auto-update check skipped: %s", exc)


def _maybe_print_tty_update_notice() -> None:
    from poe2brain import __version__
    from poe2brain.config import POE2_PATCH
    from poe2brain.setup_tools import (
        get_update_status,
        mark_update_notified,
        parse_version_tuple,
    )

    upd = get_update_status(cached_only=True)
    auto_updated_to = getattr(upd, "auto_updated_to", None)
    has_auto_updated = bool(
        auto_updated_to
        and parse_version_tuple(auto_updated_to) > parse_version_tuple(__version__)
    )
    if upd.patch_outdated:
        live = upd.live_poe2_patch or upd.latest_poe2_patch
        if has_auto_updated:
            err_console.print(
                f"[bold yellow]PoE2 {live} is live (local data targets {POE2_PATCH}). "
                f"poe2brain auto-updated to v{auto_updated_to} in the background.[/bold yellow] "
                f"{upd.mcp_reload_hint}"
            )
        else:
            err_console.print(
                f"[bold yellow]PoE2 {live} is live (local data targets {POE2_PATCH}). "
                f"Upgrade:[/bold yellow] {upd.upgrade_command}"
            )
    elif has_auto_updated:
        err_console.print(
            f"[dim]poe2brain auto-updated to v{auto_updated_to} in the background "
            f"(running v{__version__}). {upd.mcp_reload_hint}[/dim]"
        )
    elif upd.should_notify and upd.latest_version:
        err_console.print(
            f"[dim]Update available: poe2brain v{__version__} -> v{upd.latest_version} · "
            f"{upd.upgrade_command}[/dim]"
        )
        mark_update_notified(upd.latest_version)


def _attach_cli_runtime_notices(payload: dict[str, Any]) -> dict[str, Any]:
    mcp_common = sys.modules.get("poe2brain.mcp.common")
    if mcp_common is not None:
        return mcp_common.attach_runtime_notices(payload)

    from poe2brain import __version__
    from poe2brain.config import POE2_PATCH
    from poe2brain.setup.updater import get_update_status, parse_version_tuple

    notices: list[dict[str, Any]] = []
    if get_game_realm() is None:
        notices.append(
            {
                "code": "game_realm_unset",
                "message": (
                    "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                    "国际服 (international), then call poe2_init "
                    "(or `poe2 init <cn|international>`)."
                ),
                "action": "poe2_init",
            }
        )
    upd = get_update_status(cached_only=True)
    auto_updated_to = getattr(upd, "auto_updated_to", None)
    has_auto_updated = bool(
        auto_updated_to
        and parse_version_tuple(auto_updated_to) > parse_version_tuple(__version__)
    )
    if upd.patch_outdated:
        live = upd.live_poe2_patch or upd.latest_poe2_patch
        notice: dict[str, Any] = {
            "code": "patch_outdated",
            "message": (
                f"PoE2 {live} is live (local gamedata targets {POE2_PATCH}). "
                "Warn the player before quoting mechanics or stats."
            ),
            "local_patch": POE2_PATCH,
            "live_patch": live,
            "upgrade_command": upd.upgrade_command,
            "mcp_reload_hint": upd.mcp_reload_hint,
        }
        if has_auto_updated:
            notice["auto_updated_to"] = auto_updated_to
        notices.append(notice)
    if has_auto_updated:
        notices.append(
            {
                "code": "auto_updated",
                "message": (
                    f"poe2brain auto-updated to v{auto_updated_to} in the background "
                    f"(running v{__version__}). {upd.mcp_reload_hint}"
                ),
                "current_version": __version__,
                "auto_updated_to": auto_updated_to,
                "mcp_reload_hint": upd.mcp_reload_hint,
            }
        )
    if not notices:
        return payload
    return {**payload, "_runtime_notices": notices}


def _close_loaded_pob_services() -> None:
    mcp_common = sys.modules.get("poe2brain.mcp.common")
    if mcp_common is not None:
        mcp_common.close_pob_services()


def _run_cli(
    json_output: bool,
    compute_fn: Callable[[], Any],
    render_fn: Callable[[Any], None],
    *,
    lang: BuildLanguage | None = None,
    suppress_update_notice: bool = False,
    include_runtime_notices: bool = True,
    full_output: bool = False,
) -> None:
    global _CLI_OPEN_BROWSER
    eff_lang: BuildLanguage = lang if lang is not None else get_preferred_language()
    bg_update_thread: Any = None
    if not suppress_update_notice:
        import threading

        from poe2brain.setup_tools import (
            is_update_check_disabled,
            maybe_sync_installed_setup_on_version_change,
        )

        try:
            maybe_sync_installed_setup_on_version_change()
        except (OSError, ValueError) as exc:
            _logger.debug("Version-stamped setup sync skipped: %s", exc)
        if not is_update_check_disabled():
            bg_update_thread = threading.Thread(
                target=_background_check_and_auto_update, daemon=True
            )
            bg_update_thread.start()
    try:
        try:
            if not json_output:
                _choose_first_realm()
            result = compute_fn()
            if is_zh_language(eff_lang) and isinstance(result, dict):
                from poe2brain.i18n.resolver import chinese_build_report

                result = chinese_build_report(
                    result,
                    display=not json_output,
                    locale=_normalize_locale(eff_lang),
                )
        except typer.Exit:
            raise
        except Exception as exc:
            from poe2brain.mcp_server import format_domain_error

            err_payload = format_domain_error(
                exc, lang=eff_lang, open_browser=True if _CLI_OPEN_BROWSER else None
            )
            if json_output:
                _emit_json(err_payload)
            else:
                err_console.print(
                    f"[bold red]Error ({err_payload['error_type']}):[/bold red] "
                    f"{err_payload['error']}"
                )
                if "browser_url" in err_payload:
                    suffix = " (opened in browser)" if err_payload.get("browser_opened") else ""
                    typer.echo(f"{err_payload['browser_url']}{suffix}", err=True)
                if err_payload.get("hint"):
                    err_console.print(f"[yellow]Hint:[/yellow] {err_payload['hint']}")
            raise typer.Exit(code=1) from None

        if json_output:
            out_payload = (
                result.model_dump(mode="json") if hasattr(result, "model_dump") else result
            )
            if include_runtime_notices and isinstance(out_payload, dict):
                out_payload = _attach_cli_runtime_notices(out_payload)
            _emit_json(out_payload, full=full_output)
        else:
            render_fn(result)
            if not suppress_update_notice and sys.stderr.isatty():
                if bg_update_thread is not None:
                    bg_update_thread.join(timeout=0.05)
                _maybe_print_tty_update_notice()
    finally:
        _CLI_OPEN_BROWSER = False
        _close_loaded_pob_services()


def _read_item_input(
    *,
    file_path: Path | None = None,
    text: str | None = None,
    positional: str | None = None,
    allow_empty: bool = False,
) -> str | None:
    if file_path is not None:
        if not file_path.is_file():
            raise FileNotFoundError(f"Item file not found: {file_path}")
        return file_path.read_text(encoding="utf-8")
    if text is not None and text.strip():
        return text
    if positional is not None and positional.strip():
        pos = positional.strip()
        if pos == "-":
            return sys.stdin.read()
        cand = Path(pos).expanduser()
        if "\n" not in pos and len(pos) < 512 and cand.is_file():
            return cand.read_text(encoding="utf-8")
        return positional
    if allow_empty:
        return None
    raise ValueError('Provide item text via --text "<ctrl_c>" or --file <path>.')


def _prompt_realm() -> GameRealm:
    return typer.prompt(
        "选择游戏服务器 / Choose your game realm [cn = 国服, international = 国际服]",
        type=GameRealm,
        err=True,
    )


def _choose_first_realm() -> None:
    cli_pkg = sys.modules.get("poe2brain.cli")
    cli_sys = getattr(cli_pkg, "sys", sys) if cli_pkg is not None else sys
    prompt_fn = (
        getattr(cli_pkg, "_prompt_realm", _prompt_realm) if cli_pkg is not None else _prompt_realm
    )
    if cli_sys.stdin.isatty() and cli_sys.stderr.isatty() and get_game_realm() is None:
        from poe2brain.mcp_server import poe2_init

        poe2_init(prompt_fn())


def _display_effective_dps(stats: dict[str, Any]) -> str:
    labels = {"full_dps": "FullDPS", "player": "Player skill DPS", "minion": "Minion skill DPS"}
    label = labels.get(stats.get("effective_dps_source"), "Effective DPS")
    return f"{label} {stats['effective_dps']:,.1f}"


def _display_pob_selection(stats: dict[str, Any], lang: BuildLanguage | None = None) -> str:
    eff = lang if lang is not None else get_preferred_language()
    if is_zh_language(eff):
        line = (
            f"PoB 计算使用武器组 {stats['weapon_set'] or '?'}、"
            f"技能组 {stats['calculated_skill_group'] or '?'}"
            f"（{stats['main_skill'] or '未知技能'}）"
        )
        if stats["source_skill_group"] != stats["calculated_skill_group"]:
            line += (
                f"，存档选择技能组 {stats['source_skill_group']}"
                f"（{stats['source_main_skill'] or '未知技能'}）"
            )
        if stats["item_tab_weapon_set"] != stats["weapon_set"]:
            line += f"，装备页选择武器组 {stats['item_tab_weapon_set']}"
        return line
    line = (
        f"PoB2 calculated skill group #{stats['calculated_skill_group'] or '?'} "
        f"({stats['main_skill'] or 'unknown skill'}), Weapon Set {stats['weapon_set'] or '?'}"
    )
    if stats["source_skill_group"] != stats["calculated_skill_group"]:
        line += f" | Saved group #{stats['source_skill_group']} ({stats['source_main_skill']})"
    if stats["item_tab_weapon_set"] != stats["weapon_set"]:
        line += f" | Items tab selected Weapon Set {stats['item_tab_weapon_set']}"
    return line


def _render_audited_spirit(audit: dict[str, Any]) -> None:
    active = audit["sustainable_pinnacle_stats"]
    if active["spirit_calculated"]:
        console.print(
            f"  Spirit on Weapon Set {active['weapon_set']}: "
            f"{active['spirit_reserved']}/{active['spirit_total']} reserved "
            f"({active['spirit_unreserved']:+d} free)"
        )
    swap = audit.get("weapon_swap_audit")
    if swap and swap["alternate_spirit_calculated"]:
        console.print(
            f"  Spirit on Weapon Set {swap['alternate_set']}, skill group "
            f"#{swap['alternate_skill_group']} ({swap['alternate_main_skill']}): "
            f"{swap['alternate_spirit_reserved']}/{swap['alternate_spirit_total']} reserved "
            f"({swap['alternate_spirit_unreserved']:+d} free)",
            markup=False,
        )


def _render_build_stats(
    data: dict[str, Any], title: str = "PoB2 Build Stats", lang: BuildLanguage | None = None
) -> None:
    eff = lang if lang is not None else get_preferred_language()
    if is_zh_language(eff):
        cls = " / ".join(filter(None, (data["class_name"], data["ascendancy_name"])))
        typer.echo(f"{data['level']} 级 {cls}（{data.get('slot', 'main')}）")
        typer.echo(_display_pob_selection(data, lang))
        typer.echo(f"有效每秒伤害 {data['effective_dps']:,.1f}，有效生命 {data['total_ehp']:,.1f}")
        typer.echo(
            f"生命 {data['life']:,.0f}，能量护盾 {data['energy_shield']:,.0f}，"
            f"魔力 {data['mana']:,.0f}"
        )
        if data["spirit_calculated"]:
            typer.echo(
                f"精魂保留 {data['spirit_reserved']}/{data['spirit_total']}，"
                f"剩余 {data['spirit_unreserved']}"
            )
        else:
            typer.echo("精魂尚无计算结果")
        chaos = "免疫" if data["chaos_immune"] else f"{data['chaos_resist']:.0f}%"
        typer.echo(
            f"抗性　火焰 {data['fire_resist']:.0f}%　冰霜 {data['cold_resist']:.0f}%　"
            f"闪电 {data['lightning_resist']:.0f}%　混沌 {chaos}"
        )
        if data["active_skills"]:
            typer.echo("主动技能　" + "、".join(data["active_skills"]))
        if data["keystones"]:
            typer.echo("核心天赋　" + "、".join(data["keystones"]))
        if data.get("ascendancy_notables"):
            typer.echo("升华天赋　" + "、".join(data["ascendancy_notables"]))
        if data.get("empty_slots_summary"):
            typer.echo(f"装备槽位　{data['empty_slots_summary']}")
        return
    cls_str = f"{data.get('class_name') or 'Unknown'}/{data.get('ascendancy_name') or 'None'}"
    console.print(
        f"[bold cyan]{title}[/bold cyan] [{data.get('slot', 'main')}] — "
        f"Lv{data.get('level')} {cls_str}"
    )
    console.print(_display_pob_selection(data), markup=False)
    console.print(
        f"  [bold green]{_display_effective_dps(data)}[/bold green] | "
        f"Player TotalDPS: {data['total_dps']:,.1f} | "
        f"TotalEHP: [bold]{data['total_ehp']:,.1f}[/bold]"
    )
    spirit = (
        f"{data['spirit_reserved']}/{data['spirit_total']} reserved "
        f"({data['spirit_unreserved']:+d} free)"
        if data["spirit_calculated"]
        else "unavailable"
    )
    console.print(
        f"  Pools  : Life {data['life']:,.0f} | ES {data['energy_shield']:,.0f} | "
        f"Mana {data['mana']:,.0f} | Spirit {spirit}"
    )
    chaos_lbl = "Immune (CI)" if data.get("chaos_immune") else f"{data['chaos_resist']:.0f}%"
    console.print(
        f"  Resists: Fire {data['fire_resist']:.0f}% | Cold {data['cold_resist']:.0f}% | "
        f"Light {data['lightning_resist']:.0f}% | Chaos {chaos_lbl}"
    )
    console.print(
        f"  Mitig. : Block {data['block_chance']:.1f}% | "
        f"Deflect {data['deflection_chance']:.1f}% | "
        f"Evasion {data['evasion']:,.0f} | Armour {data['armour']:,.0f}"
    )
    ms_mod = data.get("movement_speed_mod")
    ms_skill = data.get("movement_speed_while_using_skill")
    atk_spd = data.get("attack_cast_speed")
    if ms_mod or atk_spd:
        parts = []
        if ms_mod:
            parts.append(f"Move {ms_mod:.2f}x")
        if ms_skill:
            parts.append(f"WhileSkill {ms_skill:.2f}x")
        if atk_spd:
            parts.append(f"Speed {atk_spd:.2f}/s")
        console.print(f"  Tempo  : {' | '.join(parts)}")
    if data.get("empty_slots_summary"):
        console.print(f"  Slots  : {data['empty_slots_summary']}", markup=False)
