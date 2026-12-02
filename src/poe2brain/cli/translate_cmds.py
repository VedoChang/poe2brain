# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _run_cli, console


def register_translate_command(app: typer.Typer) -> None:
    @app.command("translate")
    def translate_cmd(
        text: Annotated[
            str | None,
            typer.Argument(help="PoE2 term, modifier, or prose to translate."),
        ] = None,
        file: Annotated[
            Path | None,
            typer.Option("--file", "-f", help="Path to a text, Markdown, or .srt file."),
        ] = None,
        output: Annotated[
            Path | None,
            typer.Option("--output", "-o", help="Optional output file path for translated text."),
        ] = None,
        source_locale: Annotated[
            str,
            typer.Option("--from", help="Source locale: en, zh-CN, or zh-TW."),
        ] = "zh-CN",
        target_locales: Annotated[
            str,
            typer.Option(
                "--to",
                help="Target locale(s), comma-separated (e.g. 'en', 'zh-TW', 'en,zh-TW').",
            ),
        ] = "en",
        category: Annotated[
            str | None,
            typer.Option(
                "--category",
                "-c",
                help="Optional entity category hint (unique, skill, base_item, augment, passive).",
            ),
        ] = None,
        prose: Annotated[
            bool,
            typer.Option(
                "--prose",
                help="Force glossary-locked prose/SRT translation instead of entity lookup.",
            ),
        ] = False,
        json_output: JsonOpt = False,
    ) -> None:
        """Translate PoE2 entities, modifiers, prose, or .srt captions across en / zh-CN / zh-TW."""
        from poe2brain.i18n import resolve_entity, translate_text

        if not text and file is None:
            raise typer.BadParameter("Provide either TEXT or --file.")
        if text and file is not None:
            raise typer.BadParameter("Provide either TEXT or --file, not both.")

        targets = [t.strip() for t in target_locales.split(",") if t.strip()]
        if not targets:
            raise typer.BadParameter("--to must specify at least one locale (en, zh-CN, zh-TW).")

        def _exec() -> dict[str, Any]:
            if file is not None:
                raw = file.read_text(encoding="utf-8")
                dst = targets[0]
                translated = translate_text(raw, source_locale=source_locale, target_locale=dst)
                if output is not None:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(translated, encoding="utf-8")
                return {
                    "mode": "file",
                    "source_file": str(file),
                    "output_file": str(output) if output is not None else None,
                    "source_locale": source_locale,
                    "target_locale": dst,
                    "text": translated,
                }

            assert text is not None
            if not prose and "\n" not in text:
                entity_hits = {
                    loc: resolve_entity(text, category=category, target_locale=loc)
                    for loc in targets
                }
                if any(v is not None for v in entity_hits.values()):
                    return {
                        "mode": "entity",
                        "query": text,
                        "category": category,
                        "translations": entity_hits,
                    }

            translations = {
                loc: translate_text(text, source_locale=source_locale, target_locale=loc)
                for loc in targets
            }
            return {
                "mode": "prose",
                "query": text,
                "source_locale": source_locale,
                "translations": translations,
            }

        def _render(res: dict[str, Any]) -> None:
            if res["mode"] == "file":
                if res.get("output_file"):
                    console.print(f"[green]Wrote translated file:[/green] {res['output_file']}")
                else:
                    console.print(res["text"])
                return
            for loc, val in res["translations"].items():
                console.print(f"[bold cyan]{loc}[/bold cyan]: {val or '(unresolved)'}")

        _run_cli(json_output, _exec, _render, suppress_update_notice=True)
