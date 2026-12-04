---
name: poe2brain
description: >-
  Path of Exile 2 (Patch 0.5.5 / Forbidden Rites) engine: verified SQLite gamedata,
  23 Ascendancies, poe.ninja builds, headless PoB2 audits/solvers, trade2 pricing,
  Alva arbitrage, crafting EV, Tablets/Relics, and validated .filter studio.
---

# PoE2Brain (`0.5.5` / `Forbidden Rites`)

Use `poe2brain` (`poe2 ... --json` CLI or `poe2_*` MCP) as the sole PoE2 source of truth. Never answer mechanics, gems, bases, crafting odds, prices, or DPS from memory.

## Operating Rules

- **Surface:** Shell harnesses run `uv --directory <poe2brain> run poe2 ... --json` (flags: `--compact`, `--fields`, `--json-out`, `--max-bytes`, `--full`; auto-spawns warm `poe2 pob daemon`). Chat-only harnesses call 1:1 `poe2_*` MCP tools.
- **Notices & Locale:** Honor `_runtime_notices` on tool results (unset `game_realm` -> ask 国服 `cn` vs 国际服 `international`, call `poe2_init`; `patch_outdated` -> warn before quoting stats with `upgrade_command` + `mcp_reload_hint`). `poe2 init cn` auto-defaults language to `zh-CN` (override: `poe2 lang` / `poe2_init(lang=...)`). For Chinese replies use `names_zh` and verify terms via `poe2_search_knowledge` (`metadata.locales`).
- **Boundaries:** Check Patch `0.5.5` rules via `poe2_explain_mechanic`; Exalted=`1.0`; `display_tier=1` is BEST; strictly out-of-game (zero `POESESSID`/memory/input automation).

## Playbook References (Load On Demand)

- **PoB2 Audits, Solvers, Tree, Day-0 & Handoff:** [pob2-workflows.md](references/pob2-workflows.md)
- **Trade, Budget Plans, Alva Arb, Tablets & Relics:** [trade-economy.md](references/trade-economy.md)
- **Crafting Playbook, Next-Step, Sweetspot & Profit:** [crafting-playbook.md](references/crafting-playbook.md)
- **poe.ninja Search & Loot Filter Studio / Doctor:** [filters-and-ninja.md](references/filters-and-ninja.md)

## CLI Domain Map (1:1 with `poe2_*` MCP)

| Group | Subcommands (`poe2 <group> <cmd> --json`) | Scope |
| :--- | :--- | :--- |
| **Root** | `init`, `lang`, `version`/`status`, `doctor`, `setup-mcp`, `update`, `uninstall`, `translate`, `audit-card`, `web` | Realm/locale, health, update, i18n, auditor |
| **`wiki`** | `search`, `mechanic`, `gem`, `base`, `unique`, `augment`, `runeforge`, `ascendancy`, `meta`, `regex`, `tablet`, `relic` | SQLite 0.5.5 data, 23 Ascendancies, `<=50c` regex |
| **`pob`** | `load`, `export`, `stats`, `audit`, `ablate`, `compare`, `hc-audit`, `eval-item`, `weights`, `nodes`, `runes`, `calc-breakdown`, `supports`, `radius-jewels`, `what-if`, `import-local`, `import-character`, `fix-gaps`, `spirit`, `tree`, `slots`, `equip`, `daemon`, `day0-probe` | Headless PoB2 audits, ablations, solvers & tree |
| **`econ`** | `price`, `rates`, `scan`, `bosses`, `farming`, `arbitrage` | Live rates, boss EV, Atlas loops, Alva arb |
| **`trade`** | `parse`, `check`, `triage`, `upgrades`, `plan` | `Ctrl+C` parse, buyout check, triage, ROI |
| **`craft`** | `odds`, `plan`, `omens`, `profit`, `next`, `sweetspot` | Bellman MDP (`--auto-target-slot`), omens, `ilvl` |
| **`ninja`** | `snapshots`, `search`, `character`, `sync` | `poe.ninja` search, timeline & BuildStore |
| **`filter`** | `presets`, `restyle`, `generate`, `validate`, `heal` | Safe base-only restyle, themes, audio, heal |
| **`auth`/`sync`/`bootstrap`** | `auth login\|status\|start\|complete\|logout\|exchange`, `sync gamedata`, `bootstrap pob2` | GGG OAuth, SQLite rebuild, PoB2 setup |
