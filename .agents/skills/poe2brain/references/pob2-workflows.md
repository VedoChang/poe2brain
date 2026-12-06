# Headless Path of Building 2 (`PoB2`) Workflows

All DPS, EHP, Spirit, resistance, passive node, and swap numbers come from headless `PoB2` (`poe2_pob_*`). Never estimate build stats by hand.

## Slots, History & Output Controls

- Keep the player's build in `main`, baseline/guide in `ref`, and experiments in `candidate` (or `poe2_pob_what_if`, which rolls back unless `--apply` is passed).
- Mutating commands (`what-if --apply`, `fix-gaps --apply`, `spirit --apply`, `audit --apply`, `equip`) push onto a 30-step per-slot undo/redo stack: revert or replay with `poe2 pob undo` / `poe2 pob redo` (`poe2_pob_undo` / `poe2_pob_redo`).
- Any `poe2 ... --json` command supports `--compact`, `--fields <dot.paths>`, `--max-bytes <N>`, and `--full` to keep JSON payloads tight or bypass slim defaults.
- For off-ladder characters returning `404` on `poe.ninja`, use `poe2_pob_import_local` or `poe2_pob_import_character`. `eval-item`, `what-if --equip`, and `equip` accept English or `zh-CN` clipboard text directly.
- Pass `skill_group` to `poe2_pob_audit` when the player names their main skill; ask if ambiguous. If `unresolved_equipment_slots` is non-empty, ask for a full export before estimating gear upgrades.
- On `BrowserVerificationRequired`, show `browser_url` as a clickable link (or re-call with `open_browser=True`), ask the user to complete the check and paste back the code/item text, then resume.

## Audits & Solvers

- Always audit before diagnosing DPS/EHP (`poe2 pob audit --overcap 15`) and report **both** `raw_stats` and `sustainable_pinnacle_stats` plus top `stripped_flags`, `unmodeled_mechanics`, `skill_weapon_sets`, `spirit_reservations` (exports enable all socketed buffs by default, so negative Spirit may be an inactive backup buff), `unselected_quest_rewards`, Vaal limb death-loss risks, non-Shaman Bonded runes, negative Life Regen, and `import_warnings`. Run `poe2_pob_hc_audit` for HC/Pinnacle survival.
- Run zero-buy fixes (`poe2_pob_fix_gaps` / `fix-gaps --apply`, `poe2_pob_optimize_runes` with optional `--equip-slot <Slot>`, `poe2_pob_spirit` / `spirit --apply`, `poe2_pob_tree` including `--mode steiner --targets ...` multi-target routing and dynamic Weapon Set cap) before spending currency.
- Use `poe2 pob what-if --level <1..100>` for level/config/gear counterfactuals (check `no_op` / `no_op_reasons` for invalid config keys), `poe2 pob verify --expect up|down|flat --metric dps|ehp [--fail-on-mismatch]` (`poe2_pob_verify`) for non-destructive directional assertions, `poe2 pob ablate --kind affix --equip-slot <Slot>` or `--pairs <K>` for per-affix and pairwise synergy ranking, and `poe2 pob compare --dewater --attribute` for 5-domain (`items`, `passive_tree`, `main_skill`, `support_gems`, `config`) DPS/EHP attribution.
- Closed-loop gear upgrades: `poe2_pob_stat_weights` -> `poe2_find_upgrades` (or `poe2_plan_upgrades` for multi-slot budgets).
- For closed-book Day-0 theorycrafting, use `poe2_inspect_ascendancy(blind=True, diff_from="0_4")` and `poe2 pob day0-probe`, keeping `Power_SC`, `Adoption_SC`, `Adoption_HC`, and `Adoption_HCSSF` separate.
