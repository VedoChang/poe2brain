# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.table import Table

from poe2brain.cli.common import BuildLangOpt, JsonOpt, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE, get_preferred_language
from poe2brain.i18n.resolver import is_zh_language
from poe2brain.mcp_server import ensure_pob_slot_loaded, get_build_service
from poe2brain.upgrade_auditor import (
    UpgradeAuditReport,
    audit_build_upgrades,
    normalize_upgrade_priority,
    parse_divine_budget,
)
from poe2brain.upgrade_card import render_upgrade_card_html
from poe2brain.web_app import create_audit_http_server


def register_web_commands(app: typer.Typer) -> None:
    @app.command("audit-card")
    def audit_card_cmd(
        source: Annotated[
            str | None,
            typer.Argument(
                help=(
                    "PoB2 eN... share code, XML/JSON path, URL, 'example:amazon' / "
                    "'example:spark', or omit to audit persisted --slot."
                )
            ),
        ] = None,
        budget: Annotated[
            str,
            typer.Option(
                "--budget",
                "-b",
                help="Total upgrade budget in Divine Orbs (e.g. '10', '10d', '25d').",
            ),
        ] = "10d",
        priority: Annotated[
            str,
            typer.Option(
                "--priority",
                "-p",
                help="Optimization priority: balanced, dps, or ehp.",
            ),
        ] = "balanced",
        league: Annotated[
            str,
            typer.Option("--league", help="PoE2 league name."),
        ] = DEFAULT_LEAGUE,
        slot: Annotated[
            str,
            typer.Option("--slot", help="Persisted PoB2 slot when SOURCE is omitted."),
        ] = "main",
        out: Annotated[
            Path | None,
            typer.Option(
                "--out",
                "-o",
                help="Write self-contained bilingual Shareable HTML Upgrade Card to this file.",
            ),
        ] = None,
        character_name: Annotated[
            str | None,
            typer.Option("--name", help="Optional character display name override on the card."),
        ] = None,
        live_trade: Annotated[
            bool,
            typer.Option(
                "--live-trade/--offline",
                help="Query live Trade2 if reachable, or run deterministic offline PoB2 sim.",
            ),
        ] = True,
        dewater: Annotated[
            bool,
            typer.Option(
                "--dewater/--no-dewater",
                help="Strip unsustainable PoB-warrior config inflation before ranking upgrades.",
            ),
        ] = True,
        open_card: Annotated[
            bool,
            typer.Option("--open", help="Open the generated HTML card in the default browser."),
        ] = False,
        lang: BuildLangOpt = None,
        json_output: JsonOpt = False,
    ) -> None:
        """Audit a PoB2 build for ranked Top 3 DPS/EHP-per-Divine upgrades & HTML share card."""
        eff_lang = lang if lang is not None else get_preferred_language()
        zh = is_zh_language(eff_lang)
        card_lang = "zh" if zh else "en"

        def _compute() -> dict[str, Any]:
            resolved_budget = parse_divine_budget(budget)
            resolved_prio = normalize_upgrade_priority(priority)
            svc = get_build_service()
            if source is None:
                ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
            report = audit_build_upgrades(
                source,
                budget_divine=resolved_budget,
                league=league,
                priority=resolved_prio,
                slot=slot,
                character_name=character_name,
                dewater=dewater,
                live_trade=live_trade,
                service=svc,
            )
            payload = report.model_dump(mode="json")
            if out is not None:
                card_html = render_upgrade_card_html(report, lang=card_lang)
                out_path = out.expanduser().resolve()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(card_html, encoding="utf-8")
                payload["card_html_path"] = str(out_path)
                if open_card:
                    webbrowser.open(out_path.as_uri())
            return payload

        def _render(data: dict[str, Any]) -> None:
            rep = UpgradeAuditReport.model_validate(data)
            asc = (rep.ascendancy_name_zh if zh else rep.ascendancy_name) or (
                rep.class_name_zh if zh else rep.class_name
            )
            sk = (rep.main_skill_zh if zh else rep.main_skill) or "-"
            audit_lbl = "预算升级体检" if zh else "Upgrade Audit"
            spend_lbl = "预计花费" if zh else "Est. Spend"
            console.print(
                f"[bold yellow]{rep.character_name}[/bold yellow] · "
                f"Lv.{rep.level} {asc} ({sk}) — "
                f"[bold cyan]{rep.budget_divine:g}D {audit_lbl}[/bold cyan] "
                f"[dim]({rep.pricing_mode})[/dim]"
            )
            console.print(
                f"  DPS: {rep.baseline_dps:,.0f} -> "
                f"[bold green]{rep.projected_dps:,.0f}[/bold green] "
                f"({rep.combined_dps_pct:+.1f}%) | "
                f"EHP: {rep.baseline_ehp:,.0f} -> "
                f"[bold green]{rep.projected_ehp:,.0f}[/bold green] "
                f"({rep.combined_ehp_pct:+.1f}%) | "
                f"{spend_lbl}: [bold]{rep.estimated_spend_divine:g}D[/bold]"
            )
            table = Table(
                title=(
                    f"Top {len(rep.top_upgrades)} 性价比升级方案"
                    if zh
                    else f"Top {len(rep.top_upgrades)} DPS/EHP-per-Divine Upgrades"
                )
            )
            table.add_column("#", style="bold yellow", justify="right")
            table.add_column("栏位" if zh else "Slot", style="cyan")
            table.add_column("推荐方案" if zh else "Upgrade", style="bold")
            table.add_column("预算" if zh else "Est. Cost", justify="right")
            table.add_column("DPS Δ", justify="right", style="green")
            table.add_column("EHP Δ", justify="right", style="green")
            for u in rep.top_upgrades:
                table.add_row(
                    str(u.rank),
                    u.slot_zh if zh else u.slot,
                    u.title_zh if zh else u.title_en,
                    f"~{u.estimated_cost_divine:g}D",
                    f"{u.dps_pct:+.1f}%",
                    f"{u.ehp_pct:+.1f}%",
                )
            console.print(table)
            if data.get("card_html_path"):
                wrote_lbl = "已生成可分享 HTML 升级卡" if zh else "Wrote Shareable HTML Card"
                console.print(f"[bold green]{wrote_lbl}:[/bold green] {data['card_html_path']}")

        _run_cli(json_output, _compute, _render, suppress_update_notice=True)

    @app.command("web")
    def web_cmd(
        host: Annotated[
            str,
            typer.Option("--host", help="Bind address for the local Upgrade Auditor web server."),
        ] = "127.0.0.1",
        port: Annotated[
            int,
            typer.Option("--port", "-p", help="TCP port to listen on (1-65535, or 0 for random)."),
        ] = 8765,
        league: Annotated[
            str,
            typer.Option("--league", help="Default PoE2 league name in the web UI."),
        ] = DEFAULT_LEAGUE,
        live_trade: Annotated[
            bool,
            typer.Option(
                "--live-trade/--offline",
                help="Default live Trade2 toggle in the web UI.",
            ),
        ] = True,
        open_browser: Annotated[
            bool,
            typer.Option("--open/--no-open", help="Open the web UI in the default browser."),
        ] = False,
        lang: BuildLangOpt = None,
    ) -> None:
        """Launch the local interactive PoE2 Build Upgrade Auditor web studio ('GET /')."""
        if not 0 <= port <= 65535:
            raise typer.BadParameter(f"--port must be between 0 and 65535 (got {port}).")

        eff_lang = lang if lang is not None else get_preferred_language()
        zh = is_zh_language(eff_lang)
        srv = create_audit_http_server(
            host=host,
            port=port,
            default_league=league,
            default_lang="zh" if zh else "en",
            default_live_trade=live_trade,
        )
        bound_host, bound_port = srv.server_address[:2]
        display_host = "127.0.0.1" if bound_host in ("0.0.0.0", "::") else str(bound_host)
        url = f"http://{display_host}:{bound_port}/" + ("?lang=zh" if zh else "")

        console.print(
            f"[bold yellow]poe2brain Upgrade Auditor Web Studio[/bold yellow] listening at "
            f"[bold cyan]{url}[/bold cyan] (Ctrl+C to stop)"
        )
        if open_browser:
            webbrowser.open(url)

        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
            srv.audit_engine.close()  # type: ignore[attr-defined]
