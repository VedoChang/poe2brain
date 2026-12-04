---
name: poe2brain
description: >-
  Path of Exile 2 (Patch 0.5.5 / Forbidden Rites) engine: verified SQLite gamedata,
  23 Ascendancies, poe.ninja builds, headless PoB2 audits/solvers, trade2 pricing,
  Alva arbitrage, crafting EV, Tablets/Relics, and validated .filter studio.
---

# PoE2Brain (`0.5.5` / `Forbidden Rites`)

Use `poe2brain` (`poe2 ... --json` CLI or `poe2_*` MCP) as the sole PoE2 source of truth. Never answer mechanics, gems, bases, prices, or DPS from memory.

## Operating Rules & Token Discipline

- **Surface:** Shell harnesses run `uv --directory <poe2brain> run poe2 ... --json` (flags: `--compact`, `--fields`, `--json-out`, `--max-bytes`, `--full`; env `POE2BRAIN_MAX_JSON_BYTES` / `POE2BRAIN_MCP_MAX_BYTES`; auto-spawns warm `poe2 pob daemon`); chat-only harnesses call `poe2_*` MCP tools.
- **First use & freshness:** Call `poe2_status` (`poe2 version --json`). If `game_realm` is unset, ask 国服 (`cn`) vs 国际服 (`international`) and call `poe2_init`. Warn immediately on `update.patch_outdated` (`upgrade_command` + `mcp_reload_hint`); note `update.update_available && update.should_notify`.
- **Trilingual (`en`/`zh-CN`/`zh-TW`) & CN:** Set default via `poe2 lang <locale>` (`POE2BRAIN_LANG`); pass `--lang`, use `names_zh` (verify terms via `poe2_search_knowledge` `metadata.locales`), and follow [CN_REALM.md](../../../docs/zh/CN_REALM.md).
- **Guardrails:** No PoE1/0.1 traps (`poe2_explain_mechanic`); Exalted=`1.0` (never default missing quotes to `0`); `display_tier=1` is BEST; zero `POESESSID`/memory/automation; validate `.filter` via `poe2_filter_validate`; default new filters to `poe2_filter_restyle(..., base_only=True)`.

## Playbook References (Load On Demand)

- **PoB2 Audits, Solvers, Tree, Day-0 & Handoff:** [pob2-workflows.md](references/pob2-workflows.md)
- **Patch 0.5.5 Mechanics & Anti-Hallucination Traps:** [mechanics-0.5.5.md](references/mechanics-0.5.5.md)
- **Trade, Triage, Budget Plans, Alva Arb, Tablets & Relics:** [trade-economy.md](references/trade-economy.md)
- **Crafting Floor Exemption, Next-Step, Sweetspot & Profit:** [crafting-playbook.md](references/crafting-playbook.md)
- **poe.ninja Search & Loot Filter Studio / Doctor:** [filters-and-ninja.md](references/filters-and-ninja.md)

## 1:1 Tool Router (55 Tools)

| MCP Tool | CLI (`poe2 ... --json`) | Use |
| :--- | :--- | :--- |
| `poe2_init` | `init <cn\|international>` | Save realm (`poe2 lang` sets locale) |
| `poe2_status` | `version` | Patch, DB, PoB2 & update health |
| `poe2_search_knowledge` | `wiki search "<q>"` | EN/ZH-CN/ZH-TW FTS5 gamedata search |
| `poe2_explain_mechanic` | `wiki mechanic "<topic>"` | PoE1 trap vs 0.5.5 rule + formula |
| `poe2_inspect_gem` | `wiki gem "<name>"` | Gem stats, Spirit/Mana, Lineage limits |
| `poe2_inspect_base` | `wiki base "<name>" --ilvl 82` | Base stats, T1 affixes, trap warnings |
| `poe2_inspect_unique` | `wiki unique "<name>"` | Unique mods & chanceable check |
| `poe2_inspect_augment` | `wiki augment "<q>"` | Runes, Cores, Idols, 16 Ancient Augs |
| `poe2_inspect_ascendancy` | `wiki ascendancy ["<name>"]` | 23 Ascendancies, `--blind`, `--diff-from` |
| `poe2_meta_ladder` | `wiki meta` | Live SC/HC/SSF ladder shares & tiers |
| `poe2_waystone_regex` | `wiki regex [--slot main]` | `<=50c` Waystone/Vendor/Relic regexes |
| `poe2_tablet_plan` | `wiki tablet [--mode plan\|inspect\|regex]` | Map Device Tablets & `<=50c` regex |
| `poe2_relic_plan` | `wiki relic [--mode plan\|pack\|inspect]` | Sekhema 2D relic packer & 75% HR cap |
| `poe2_pob_load` | `pob load <src> [--slot main]` | Load code/URL/XML/WeGame/GGG `.build` |
| `poe2_pob_export` | `pob export --format code\|xml\|ggg_json` | Export saved build slot |
| `poe2_pob_stats` | `pob stats [--slot main]` | DPS, EHP, resists, Spirit, max hits |
| `poe2_pob_audit` | `pob audit [<src>]` | Dewater config, unmodeled skills, gaps |
| `poe2_pob_compare` | `pob compare --slot-a a --slot-b b` | Progression diff & 0.5.5 Gold respec |
| `poe2_pob_hc_audit` | `pob hc-audit [<src>]` | HC Max Hits, ES bleed/chaos, Charms |
| `poe2_pob_eval_item` | `pob eval-item --equip-slot S` | Non-destructive item swap diff |
| `poe2_pob_stat_weights` | `pob weights --equip-slot S` | Marginal stat weights + trade2 filter |
| `poe2_pob_suggest_nodes` | `pob nodes --mode perPoint\|anoint\|search` | Tree upgrades, anoints, Megalomaniac |
| `poe2_pob_optimize_runes` | `pob runes [--objective balanced]` | Resist Tetris & Rune/Core optimization |
| `poe2_pob_calc_breakdown` | `pob calc-breakdown "<stat>"` | `BASE`/`INC`/`MORE` modifier provenance |
| `poe2_pob_supports` | `pob supports [--group N]` | Rank Tier I–III + Lineage supports |
| `poe2_pob_radius_jewels` | `pob radius-jewels --jewel J` | Controlled Metamorphosis / Darkness |
| `poe2_pob_what_if` | `pob what-if [...]` | Rollback-safe multi-change hypothesis |
| `poe2_pob_import_local` | `pob import-local [<name>]` | Load local PoB2 `.xml` builds |
| `poe2_pob_import_character` | `pob import-character [<src>]` | WeGame, PoE2DB CN, or GGG OAuth |
| `poe2_pob_fix_gaps` | `pob fix-gaps [--target-ele 75]` | Zero-buy quest/rune/catalyst/node fix |
| `poe2_pob_spirit` | `pob spirit [--extra-spirit 0]` | WS1/WS2 Spirit audit & 0/1 knapsack |
| `poe2_pob_tree` | `pob tree [--mode rank-wheels\|prune\|weapon-set]` | Wheel rank, safe prune, WS1/2 24pt |
| `poe2_currency_price` | `econ price "<q>"` | Live quote (`exalted`, `chaos`, `divine`) |
| `poe2_market_scan` | `econ scan` | Liquid movers & chanceable Uniques |
| `poe2_boss_ev` | `econ bosses` | Pinnacle boss ticket cost vs chase EV |
| `poe2_farming_strategy` | `econ farming` | Ranked 0.5.5 Atlas loops & build fit |
| `poe2_scan_arbitrage` | `econ arbitrage [--budget B --gold G]` | Exact-fee Alva arb & ladder |
| `poe2_parse_item` | `trade parse --file F` | Parse `Ctrl+C` item text |
| `poe2_price_check` | `trade check --file F` | Buyout price check + fixer warnings |
| `poe2_triage_dump` | `trade triage --file F` | Batch quad-tab dump triage |
| `poe2_find_upgrades` | `trade upgrades --equip-slot S` | Live trade2 upgrades + top-off PoB2 ROI |
| `poe2_plan_upgrades` | `trade plan --budget B` | Multi-slot fixed-budget upgrade combos |
| `poe2_craft_odds` | `craft odds --base B --ilvl 82` | Conditional mod-pool hit odds & rescue |
| `poe2_craft_plan` | `craft plan --base B --target T` | Optimal craft policy, MC & buy/craft |
| `poe2_scan_craft_profit` | `craft profit` | Profit-ranked 0.5.5 crafts w/ exits |
| `poe2_craft_next` | `craft next --file F --target T` | Mid-craft live next step + bailout |
| `poe2_craft_sweetspot` | `craft sweetspot --base B --target T` | Optimal base `ilvl` sweet-spot sweep |
| `poe2_ninja_snapshots` | `ninja snapshots` | League index & time-machine labels |
| `poe2_ninja_search` | `ninja search [--preset P]` | Multi-facet build search & sleeper |
| `poe2_ninja_character` | `ninja character <acct_or_url>` | Import char, timeline probe, load/audit |
| `poe2_filter_presets` | `filter presets` | Themes, strictness, soundpacks, dir |
| `poe2_filter_restyle` | `filter restyle <src> --base-only` | Default: style player/NeverSink filter |
| `poe2_filter_generate` | `filter generate` | Native filter from scratch + soundpack |
| `poe2_filter_validate` | `filter validate <file>` | Check 7 PoE2 0.5.5 `.filter` crash traps |
| `poe2_filter_heal` | `filter heal <file>` | Auto-repair legacy PoE1/0.1 `.filter` |
