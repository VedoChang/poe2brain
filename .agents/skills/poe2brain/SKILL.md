---
name: poe2brain
description: >-
  Path of Exile 2 (Patch 0.5.5 / Forbidden Rites) engine: verified SQLite gamedata,
  poe.ninja builds, headless PoB2 audits/solvers, trade2 pricing, Alva arbitrage,
  crafting EV, Tablets/Relics, and validated .filter studio.
---

# PoE2Brain

Use `poe2brain` (`poe2 ... --json` CLI or 1:1 `poe2_*` MCP) as the sole PoE2 source of truth. Never answer mechanics, gems, bases, crafting odds, prices, or DPS from memory.

## Operating Rules

- **Surface:** Shell harnesses run `uv --directory <poe2brain> run poe2 <group> <cmd> --json` (discover subcommands/flags via `poe2 <group> --help` for `wiki`, `pob`, `econ`, `trade`, `craft`, `ninja`, `filter`, `auth`, `sync`, `bootstrap`, plus root `init`, `lang`, `doctor`, `setup-mcp`, `update`, `translate`, `audit-card`, `web`). Chat-only harnesses call 1:1 `poe2_*` MCP tools.
- **Notices & Locale:** Honor `_runtime_notices` on tool results (unset `game_realm` -> ask 国服 `cn` vs 国际服 `international`, call `poe2_init`; `patch_outdated` -> warn before quoting stats with `upgrade_command` + `mcp_reload_hint`). `poe2 init cn` defaults to `zh-CN`; for Chinese replies use `names_zh` and verify terms via `poe2_search_knowledge` (`metadata.locales`).
- **Invariants:** Check Patch `0.5.5` rules via `poe2_explain_mechanic`; Exalted=`1.0`; `display_tier=1` is BEST; strictly out-of-game (zero `POESESSID`, memory inspection, or input automation).

## Playbooks (Load On Demand)

- **PoB2 Audits, Solvers, Tree & Day-0:** [pob2-workflows.md](references/pob2-workflows.md)
- **Trade, Budget Plans, Alva Arb, Tablets & Relics:** [trade-economy.md](references/trade-economy.md)
- **Crafting Playbook, Next-Step & Profit:** [crafting-playbook.md](references/crafting-playbook.md)
- **poe.ninja Search & Loot Filter Studio:** [filters-and-ninja.md](references/filters-and-ninja.md)
