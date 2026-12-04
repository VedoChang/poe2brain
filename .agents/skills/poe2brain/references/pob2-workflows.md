# Headless Path of Building 2 (`PoB2`) Workflows

All DPS, EHP, Spirit, resistance, passive node, and swap numbers come from headless `PoB2` (`poe2_pob_*`). Never estimate build stats by hand.

## Session Slots & Inputs

- **Slots**: Keep the player's current build in `main`, a frozen baseline or guide build in `ref`, and experiments in `candidate` (or use `poe2_pob_what_if`, which rolls back unless `--apply` is passed).
- **Inputs**: `poe2_pob_load` accepts `eN...` codes, `pobb.in` / `poe2db.tw` / `maxroll.gg` / `poe.ninja` URLs, WeGame share links, `.xml`, and GGG `.build` JSON. For off-ladder characters returning `404` on `poe.ninja`, use `poe2_pob_import_local` or `poe2_pob_import_character`.
- **Skill Group & Partial Plans**: Pass `skill_group` directly to `poe2_pob_audit` when the player names their main skill; ask which group they use if ambiguous. If `unresolved_equipment_slots` is non-empty, ask for a full character export before estimating gear upgrades.
- **Browser Verification Handoff**: On `BrowserVerificationRequired`, show `browser_url` as a clickable link (or re-call with `open_browser=True` / `--open-browser`), ask the player to complete the check and paste back the code/item text, and resume.

## Dewatering Audit & Reporting (`poe2_pob_audit`)

- Always audit before diagnosing DPS/EHP and report **both** `raw_stats` and `sustainable_pinnacle_stats` (`dps_inflation_pct`, `ehp_inflation_pct`) plus top `stripped_flags`.
- Surface `unmodeled_mechanics`, `skill_weapon_sets` (Set 1 vs Set 2 bindings), `spirit_reservations` (exports enable all socketed buffs by default, so negative Spirit may reflect an inactive backup buff), `unselected_quest_rewards`, and `import_warnings`.
- For Hardcore / Pinnacle survival checks, run `poe2_pob_hc_audit` (Max Hits, Bleed/Poison ES bypass, Chaos `2x` ES, Belt Charms).

## Solvers & Upgrade Loop

- **Canonical `--equip-slot` names**: `"Weapon 1"`, `"Weapon 2"`, `"Weapon 1 Swap"`, `"Weapon 2 Swap"`, `"Helmet"`, `"Body Armour"`, `"Gloves"`, `"Boots"`, `"Amulet"`, `"Ring 1"`, `"Ring 2"`, `"Belt"`, `"Flask 1"`, `"Flask 2"`, `"Charm 1..3"`.
- **Zero-Buy Fixes First**: Run `poe2_pob_fix_gaps` (quests, overwriteable runes, catalysts, cheap nodes), `poe2_pob_optimize_runes`, `poe2_pob_spirit`, and `poe2_pob_tree` (`rank-wheels` / `prune` / `weapon-set`) before spending currency.
- **Nodes, Supports & Jewels**: Use `poe2_pob_suggest_nodes` (`perPoint` / `total` / `anoint` / `megalomaniac` / `search`), `poe2_pob_supports`, `poe2_pob_calc_breakdown`, and `poe2_pob_radius_jewels` (for a specific jewel, evaluate via `poe2_pob_eval_item`).
- **Closed-Loop Gear Upgrades**: Run `poe2_pob_stat_weights` -> `poe2_find_upgrades` (uses `securable` buyouts and craft top-off normalization by default; demotes Spirit/resist bricks) or `poe2_plan_upgrades` for multi-slot budgets.
- **Progression & Day-0**: Compare builds with `poe2_pob_compare --dewater` (includes `0.5.5` Gold respec cost). For closed-book patch theorycrafting, use `poe2_inspect_ascendancy(blind=True, diff_from="0_4")` and `poe2 pob day0-probe`, separating `Power_SC`, `Adoption_SC`, `Adoption_HC`, and `Adoption_HCSSF`.
