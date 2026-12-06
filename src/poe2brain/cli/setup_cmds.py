# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import (
    JsonOpt,
    _choose_first_realm,
    _emit_json,
    _prompt_realm,
    _run_cli,
    console,
    set_open_browser,
)
from poe2brain.config import (
    GameRealm,
    get_preferred_language,
    normalize_language_code,
    set_preferred_language,
)
from poe2brain.mcp_server import (
    _MCP_TOOL_REGISTRY,
    collect_engine_status,
    poe2_init,
    run_bootstrap_script,
    run_sync_gamedata,
)
from poe2brain.setup_tools import CORE_MCP_TOOL_NAMES

auth_app = typer.Typer(
    help="Official GGG OAuth 2.1 PKCE login for private/Day-1 PoE2 character imports.",
    no_args_is_help=True,
)
sync_app = typer.Typer(
    help="Rebuild bundled deterministic PoE2 gamedata artifacts.",
    no_args_is_help=True,
)
bootstrap_app = typer.Typer(help="Bootstrap local headless runtimes.", no_args_is_help=True)


def init_cmd(
    realm: Annotated[
        GameRealm | None, typer.Argument(help="Game realm: cn (国服) or international (国际服).")
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", help="Optional preferred language (en, zh-CN, zh-TW)."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Choose or switch the game realm shared by the CLI and MCP."""
    if realm is None:
        if not sys.stdin.isatty() or json_output:
            raise typer.BadParameter("Specify cn (国服) or international (国际服).")
        cli_pkg = sys.modules.get("poe2brain.cli")
        prompt_fn = (
            getattr(cli_pkg, "_prompt_realm", _prompt_realm)
            if cli_pkg is not None
            else _prompt_realm
        )
        realm = prompt_fn()
    norm_lang = normalize_language_code(lang) if lang is not None else None
    result = poe2_init(realm, lang=norm_lang) if norm_lang is not None else poe2_init(realm)
    if json_output:
        _emit_json(result)
    else:
        typer.echo(f"Game realm / 游戏服务器: {realm.value} (lang: {result['language']})")


def _version_flag_callback(value: bool) -> None:
    if value:
        from poe2brain import ATTRIBUTION, LICENSE_SUMMARY, __version__

        typer.echo(f"poe2brain {__version__}")
        typer.echo(ATTRIBUTION)
        typer.echo(f"License: {LICENSE_SUMMARY}")
        raise typer.Exit()


def _root_callback(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_flag_callback,
            is_eager=True,
            help="Show version, attribution, and license notice and exit.",
        ),
    ] = False,
    open_browser: Annotated[
        bool,
        typer.Option(
            "--open-browser",
            help="Open the verification URL in the system browser if Cloudflare challenges a call.",
        ),
    ] = False,
) -> None:
    """Path of Exile 2 intelligence engine for AI agents and power users."""
    set_open_browser(open_browser)
    if ctx.invoked_subcommand is None:
        _choose_first_realm()
        typer.echo(ctx.get_help())


def version_cmd(json_output: JsonOpt = False) -> None:
    """Show poe2brain version, target PoE2 patch, default league, and runtime readiness."""

    def _render(status: Any) -> None:
        from poe2brain.setup_tools import mark_update_notified

        commit_tag = f" ({status.pob2_commit[:10]})" if status.pob2_commit else ""
        if not status.pob2_runtime_ready:
            pob_label = "missing (run poe2 bootstrap pob2)"
        elif status.pob2_commit_matches_pinned is False:
            pob_label = f"outdated{commit_tag} (run poe2 update)"
        else:
            pob_label = f"ready{commit_tag}"
        db_label = "ready" if status.gamedata_db_ready else "missing (run poe2 sync gamedata)"
        console.print(
            f"[bold cyan]poe2brain[/bold cyan] v{status.version} "
            f"(PoE2 [bold]{status.patch}[/bold])"
        )
        console.print(f"  Game realm   : {status.game_realm or 'unset (poe2 init)'}")
        if status.default_league:
            console.print(f"  Intl. league : {status.default_league}")
        console.print(f"  {status.attribution}")
        console.print(f"  License      : {status.license} (see ATTRIBUTION.md)")
        console.print(f"  PoB2 runtime : {pob_label}")
        console.print(f"  Gamedata DB  : {db_label}")
        imp_label = "enabled" if status.browser_impersonation else "disabled"
        console.print(f"  CF bypass    : {imp_label} (third-party hosts)")
        console.print(f"  Cache dir    : {status.cache_dir}")
        upd = status.update
        if upd is not None:
            auto_updated_to = getattr(upd, "auto_updated_to", None)
            if upd.patch_outdated:
                live = upd.live_poe2_patch or upd.latest_poe2_patch
                if auto_updated_to:
                    console.print(
                        f"  [bold yellow]! Update     : PoE2 {live} is live — "
                        f"auto-updated to v{auto_updated_to} in background "
                        f"({upd.mcp_reload_hint})[/bold yellow]"
                    )
                else:
                    console.print(
                        f"  [bold yellow]! Update     : PoE2 {live} is live — "
                        f"run `{upd.upgrade_command}`[/bold yellow]"
                    )
            elif auto_updated_to:
                console.print(
                    f"  [green]Update       : auto-updated to v{auto_updated_to} "
                    f"in background ({upd.mcp_reload_hint})[/green]"
                )
            elif upd.update_available and upd.latest_version:
                console.print(
                    f"  [yellow]Update       : v{upd.latest_version} available — "
                    f"run `{upd.upgrade_command}`[/yellow]"
                )
                mark_update_notified(upd.latest_version)
        if status.pob2_runtime_ready and status.gamedata_db_ready:
            console.print("  Connect your AI / 接入客户端（在项目目录执行）")
            console.print("    Cherry Studio")
            console.print("      uv run poe2 setup-mcp --client cherry --profile core --copy")
            console.print("    Trae: uv run poe2 setup-mcp --client trae --profile core")
            console.print("    Windows 中文教程: https://cn.poe2brain.clifan.com/windows.html#clients")

    cli_pkg = sys.modules.get('poe2brain.cli')
    status_fn = (
        getattr(cli_pkg, 'collect_engine_status', collect_engine_status)
        if cli_pkg is not None
        else collect_engine_status
    )
    _run_cli(
        json_output,
        status_fn,
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
    )


@auth_app.command("login")
def auth_login_cmd(
    timeout: Annotated[
        float, typer.Option("--timeout", help="Seconds to wait for browser OAuth callback.")
    ] = 120.0,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Print authorize URL without opening a browser.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Authenticate with GGG's official OAuth 2.1 PKCE portal (no POESESSID)."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: (
            GggOAuthClient()
            .login(timeout=timeout, open_browser=not no_browser)
            .model_dump(mode="json")
        ),
        lambda d: console.print(
            f"[bold green]GGG OAuth authenticated[/bold green] "
            f"(client={d['client_id']}, scopes={', '.join(d.get('scopes', []))})"
        ),
    )


@auth_app.command("status")
def auth_status_cmd(json_output: JsonOpt = False) -> None:
    """Show current GGG OAuth 2.1 login status and token expiry."""
    from poe2brain.pob.oauth import GggOAuthClient

    def _render(d: dict[str, Any]) -> None:
        state = (
            "[green]authenticated[/green]"
            if d["authenticated"]
            else "[yellow]not logged in[/yellow]"
        )
        console.print(f"GGG OAuth 2.1: {state} (client_id={d['client_id']})")
        if d.get("note"):
            console.print(f"  {d['note']}")

    _run_cli(
        json_output,
        lambda: GggOAuthClient().status().model_dump(mode="json"),
        _render,
    )


@auth_app.command("start")
def auth_start_cmd(
    redirect_uri: Annotated[
        str,
        typer.Option("--redirect-uri", help="Registered OAuth redirect URI."),
    ] = "http://localhost:45781/callback",
    state_file: Annotated[
        Path | None,
        typer.Option("--state-file", help="Optional pending PKCE state file path."),
    ] = None,
    open_browser: Annotated[
        bool,
        typer.Option("--open-browser", help="Open the authorize URL in the system browser."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Start a non-blocking two-step GGG OAuth 2.1 PKCE login."""
    from poe2brain.pob.oauth import GggOAuthClient

    def _render(d: dict[str, Any]) -> None:
        console.print("[bold cyan]GGG OAuth 2.1 pending session started[/bold cyan]")
        console.print(f"  Authorize URL : {d['authorize_url']}")
        console.print(f"  State file    : {d['state_path']}")
        console.print(
            "  Next step     : poe2 auth complete \"<redirect_url_or_code>\""
        )

    _run_cli(
        json_output,
        lambda: (
            GggOAuthClient()
            .start_login(
                redirect_uri=redirect_uri,
                state_path=state_file,
                open_browser=open_browser,
            )
            .model_dump(mode="json")
        ),
        _render,
    )


@auth_app.command("complete")
def auth_complete_cmd(
    callback_url_or_code: Annotated[
        str,
        typer.Argument(help="Full redirected callback URL or authorization code."),
    ],
    state: Annotated[
        str | None,
        typer.Option("--state", help="Optional state value when passing a raw code."),
    ] = None,
    state_file: Annotated[
        Path | None,
        typer.Option("--state-file", help="Optional pending PKCE state file path."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Complete a two-step GGG OAuth 2.1 PKCE login using the callback URL or code."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: (
            GggOAuthClient()
            .complete_login(callback_url_or_code, state=state, state_path=state_file)
            .model_dump(mode="json")
        ),
        lambda d: console.print(
            f"[bold green]GGG OAuth authenticated[/bold green] "
            f"(client={d['client_id']}, scopes={', '.join(d.get('scopes', []))})"
        ),
    )


@auth_app.command("logout")
def auth_logout_cmd(json_output: JsonOpt = False) -> None:
    """Delete locally stored GGG OAuth 2.1 tokens."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: GggOAuthClient().logout(),
        lambda d: console.print(f"Logged out (removed token file: {d['had_saved_token']})."),
    )


@auth_app.command("exchange")
def auth_exchange_cmd(
    realm: Annotated[str, typer.Option("--realm", help="PoE realm (poe2 or pc).")] = "poe2",
    cursor_id: Annotated[
        str | None, typer.Option("--cursor", help="Optional hourly change cursor ID.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Fetch official GGG hourly Currency Exchange digest (requires service:cxapi scope)."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: GggOAuthClient().fetch_currency_exchange(realm=realm, cursor_id=cursor_id),
        lambda d: console.print(
            f"GGG Currency Exchange: {len(d.get('markets', []))} markets "
            f"(next_change_id={d.get('next_change_id')})"
        ),
    )


@sync_app.command("gamedata")
def sync_gamedata_cmd(
    out: Annotated[Path | None, typer.Option("--out", help="Output SQLite database path.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Compile deterministic PoE2 0.5.5 SQLite + FTS5 gamedata database."""
    _run_cli(
        json_output,
        lambda: run_sync_gamedata(out_path=out),
        lambda d: console.print(
            f"[green]Built gamedata DB:[/green] {d['db_path']} ({d['size_bytes']:,} bytes)"
        ),
    )


@bootstrap_app.command("pob2")
def bootstrap_pob2_cmd(
    force: Annotated[
        bool, typer.Option("--force", help="Force re-seed/rebuild of LuaJIT + PathOfBuilding-PoE2.")
    ] = False,
    cn: Annotated[
        bool | None,
        typer.Option(
            "--cn/--no-cn",
            help=(
                "Prefer China GitHub mirrors before falling back to github.com "
                "(auto-enabled when `poe2 init cn` is set)."
            ),
        ),
    ] = None,
    mirror: Annotated[
        str | None,
        typer.Option(
            "--mirror", help="Custom GitHub mirror prefix URL (e.g. https://ghfast.top/)."
        ),
    ] = None,
    pob2_app_dir: Annotated[
        Path | None,
        typer.Option(
            "--pob2-app-dir",
            help=(
                "Path to an existing desktop Path of Building (PoE2) install directory "
                "(saved for future reuse & import-local)."
            ),
        ),
    ] = None,
    slim: Annotated[
        bool,
        typer.Option(
            "--slim/--full-repo",
            help=(
                "Strip PoB2 .git history and GUI-only image/font assets after verifying "
                "headless LuaJIT works (default: --slim; use --full-repo to keep all)."
            ),
        ),
    ] = True,
    json_output: JsonOpt = False,
) -> None:
    """Bootstrap local headless LuaJIT + PathOfBuilding-PoE2 runtime."""

    def _compute() -> dict[str, Any]:
        if not slim:
            res = run_bootstrap_script(
                force=force, cn=cn, mirror=mirror, pob2_app_dir=pob2_app_dir
            )
            return {**res, "slim": False}
        import json as _json

        from poe2brain.pob.bootstrap import bootstrap_pob2_runtime

        paths = bootstrap_pob2_runtime(
            force=force, cn=cn, mirror=mirror, pob2_app_dir=pob2_app_dir, slim=True
        )
        freed_bytes = 0
        manifest_path = paths.root_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(manifest, dict):
                    freed_bytes = int(manifest.get("slim_bytes_freed") or 0)
            except (OSError, ValueError):
                freed_bytes = 0
        status = collect_engine_status()
        freed_mb = freed_bytes / (1024 * 1024)
        return {
            "ok": True,
            "slim": True,
            "slim_bytes_freed": freed_bytes,
            "output": (
                f"PoB2 runtime ready (slim, freed {freed_mb:.1f} MB) "
                f"at {paths.root_dir} (src={paths.src_dir})"
            ),
            "status": status.model_dump(mode="json"),
        }

    _run_cli(
        json_output,
        _compute,
        lambda d: console.print(d["output"]),
    )


def doctor_cmd(
    network: Annotated[
        bool,
        typer.Option("--network", help="Probe GitHub and China mirror (Aliyun/NJU) reachability."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Diagnose local poe2brain paths, uv, PoB2 runtime, AI clients, and mirror reachability."""
    from poe2brain.setup_tools import run_doctor

    def _render(d: dict[str, Any]) -> None:
        badge = (
            "[bold green]OK[/bold green]" if d["ok"] else "[bold yellow]ISSUES FOUND[/bold yellow]"
        )
        console.print(
            f"[bold cyan]poe2brain doctor[/bold cyan] — {badge} "
            f"(v{d['version']} · PoE2 {d['patch']})"
        )
        console.print(f"  Game realm   : {d['game_realm'] or 'unset (poe2 init)'}")
        console.print(f"  Repo dir     : {d['repo_dir']}")
        console.print(f"  uv path      : {d['uv_path'] or '[red]missing[/red]'}")
        db_ok = "[green]ready[/green]" if d["gamedata_db_ready"] else "[red]missing[/red]"
        if not d["pob2_runtime_ready"]:
            pob_ok = "[red]missing[/red]"
        elif d.get("pob2_commit_matches_pinned") is False:
            pob_ok = "[yellow]outdated[/yellow]"
        else:
            pob_ok = "[green]ready[/green]"
        console.print(f"  Gamedata DB  : {db_ok}")
        console.print(f"  PoB2 runtime : {pob_ok}")
        console.print(f"  Cache dir    : {d['cache_dir']} ({d['cache_size_mb']} MB)")
        upd = d.get("update") or {}
        auto_state = (
            "[green]enabled[/green]"
            if upd.get("auto_update_enabled")
            else f"[dim]disabled ({upd.get('install_kind', 'unknown')})[/dim]"
        )
        console.print(f"  Auto-update  : {auto_state}")
        if upd.get("auto_updated_to"):
            console.print(
                f"  Update       : [green]auto-updated to v{upd['auto_updated_to']} "
                f"in background[/green] ({upd.get('mcp_reload_hint', '')})"
            )
        elif upd.get("update_available") and upd.get("latest_version"):
            console.print(
                f"  Update       : [yellow]v{upd['latest_version']} available[/yellow] "
                f"(`{upd['upgrade_command']}`)"
            )
        detected = [k for k, v in d["clients"].items() if v["detected"]] or ["none"]
        configured = [k for k, v in d["clients"].items() if v["configured"]] or ["none"]
        console.print(f"  AI clients   : detected={detected} | configured={configured}")
        if d.get("network"):
            for k, v in d["network"].items():
                st = (
                    f"[green]OK ({v.get('status')})[/green]"
                    if v["ok"]
                    else f"[red]FAIL ({v.get('error')})[/red]"
                )
                console.print(f"  Net {k:<17}: {st}")
        for issue in d["issues"]:
            console.print(f"  [yellow]! {issue['message']}[/yellow]")
            console.print(f"    Fix: [cyan]{issue['fix']}[/cyan]")

    _run_cli(
        json_output,
        lambda: run_doctor(check_network=network),
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
    )


def setup_mcp_cmd(
    client: Annotated[
        list[str] | None,
        typer.Option(
            "--client",
            "-c",
            help="Target AI client(s): cursor, trae, claude, codex, cherry, all. Repeatable.",
        ),
    ] = None,
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            help=(
                f"MCP profile: 'full' ({len(_MCP_TOOL_REGISTRY)} tools) or 'core' "
                f"({len(CORE_MCP_TOOL_NAMES)} core tools for DeepSeek/Qwen)."
            ),
        ),
    ] = "full",
    copy: Annotated[
        bool,
        typer.Option(
            "--copy",
            help="Copy generated JSON snippet to system clipboard (great for Cherry Studio).",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview changes without modifying any config files."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Zero-JSON MCP setup wizard for Cursor, Trae, Claude Code, Codex, and Cherry Studio."""
    from poe2brain.setup_tools import setup_mcp_clients

    targets = list(client) if client else ["cursor", "cherry"]

    def _render(d: dict[str, Any]) -> None:
        console.print(
            f"[bold green]MCP setup ready[/bold green] (profile=[cyan]{d['profile']}[/cyan], "
            f"{d['tool_count']} tools, dry_run={d['dry_run']})"
        )
        for name, info in d["clients"].items():
            if name == "cherry":
                clip_note = "（已复制到剪贴板！）" if info.get("copied_to_clipboard") else ""
                console.print(f"  [bold]Cherry Studio[/bold] {clip_note}")
                for step in info["steps_zh"]:
                    console.print(f"    • {step}")
            elif isinstance(info, list):
                for item in info:
                    console.print(
                        f"  [bold]{name}[/bold] -> {item['path']} (written={item['written']})"
                    )
            else:
                console.print(
                    f"  [bold]{name}[/bold] -> {info['path']} (written={info['written']})"
                )
        if "cherry" in d["clients"] or dry_run:
            console.print("\n[dim]JSON snippet:[/dim]")
            console.print(d["json_snippet"])

    _run_cli(
        json_output,
        lambda: setup_mcp_clients(targets, profile=profile, dry_run=dry_run, copy_clipboard=copy),
        _render,
    )


def update_cmd(
    cn: Annotated[
        bool,
        typer.Option(
            "--cn", help="Use China mirrors (Aliyun PyPI + NJU Python + GitHub mirror fallback)."
        ),
    ] = False,
    mirror: Annotated[
        str | None,
        typer.Option("--mirror", help="Custom GitHub mirror prefix URL."),
    ] = None,
    force_pob2: Annotated[
        bool,
        typer.Option(
            "--force-pob2",
            help="Force refresh of the headless PoB2 runtime (recommended on 1.0 launch).",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """One-command upgrade (git pull + uv sync + bootstrap pob2) for patch updates like 1.0."""
    from poe2brain.setup_tools import run_update

    def _render(d: dict[str, Any]) -> None:
        if d["ok"]:
            console.print(
                f"[bold green]poe2brain updated[/bold green] — "
                f"v{d.get('version')} (PoE2 {d['patch']})"
            )
        else:
            console.print(f"[bold red]Update failed:[/bold red] {d.get('error')}")
        for s in d["steps"]:
            ok_step = s.get("ok") or s.get("skipped")
            console.print(f"  • {s['step']}: {'OK' if ok_step else 'FAILED'}")
            if not ok_step:
                if s.get("dirty_files"):
                    console.print(f"    dirty: {', '.join(s['dirty_files'][:5])}")
                elif s.get("stderr"):
                    console.print(f"    stderr: {str(s['stderr']).splitlines()[-1]}")
        if d["ok"] and d.get("mcp_reload_hint"):
            console.print(f"  [cyan]Next:[/cyan] {d['mcp_reload_hint']}")

    _run_cli(
        json_output,
        lambda: run_update(cn=cn, mirror=mirror, force_pob2=force_pob2),
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
    )


def uninstall_cmd(
    keep_cache: Annotated[
        bool,
        typer.Option("--keep-cache", help="Keep ~/.cache/poe2brain instead of deleting it."),
    ] = False,
    keep_mcp: Annotated[
        bool,
        typer.Option("--keep-mcp", help="Leave MCP entries in AI client configs untouched."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview what would be removed without deleting anything."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Cleanly remove poe2brain MCP entries and local cache (zero Windows registry edits)."""
    from poe2brain.setup_tools import run_uninstall

    def _render(d: dict[str, Any]) -> None:
        prefix = "[DRY RUN] " if d["dry_run"] else ""
        console.print(f"[bold cyan]{prefix}poe2brain uninstall summary[/bold cyan]")
        console.print(f"  MCP configs cleaned : {d['removed_mcp_configs'] or ['none']}")
        console.print(f"  Cache removed       : {d['cache_removed']} ({d['cache_dir']})")
        console.print(
            f"  Final step (delete repo folder): [yellow]{d['final_step_delete_repo']}[/yellow]"
        )

    _run_cli(
        json_output,
        lambda: run_uninstall(
            remove_cache=not keep_cache, remove_mcp=not keep_mcp, dry_run=dry_run
        ),
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
    )


def lang_cmd(
    locale: Annotated[
        str | None,
        typer.Argument(help="Preferred output language: en, zh-CN, or zh-TW (omit to view)."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """View or persist the default output language (en, zh-CN, zh-TW) across CLI and MCP."""
    if locale is not None:
        current = set_preferred_language(locale)
        changed = True
    else:
        current = get_preferred_language()
        changed = False
    payload = {
        "language": current,
        "changed": changed,
        "supported": ["en", "zh-CN", "zh-TW"],
    }
    if json_output:
        _emit_json(payload)
    else:
        action = "Saved language" if changed else "Current language"
        typer.echo(f"{action}: {current} (supported: en, zh-CN, zh-TW)")


def register_setup_commands(app: typer.Typer) -> None:
    app.command("init")(init_cmd)
    app.command("lang")(lang_cmd)
    app.callback()(_root_callback)
    app.command("status")(version_cmd)
    app.command("version")(version_cmd)
    app.command("doctor")(doctor_cmd)
    app.command("setup-mcp")(setup_mcp_cmd)
    app.command("update")(update_cmd)
    app.command("uninstall")(uninstall_cmd)
