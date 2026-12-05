# Headless Path of Building 2 (`PoB2`) Workflows

All DPS, EHP, Spirit, resistance, passive node, and swap numbers come from headless `PoB2` (`poe2_pob_*`). Never estimate build stats by hand.

## Slots & Inputs

- Keep the player's build in `main`, baseline/guide in `ref`, and experiments in `candidate` (or `poe2_pob_what_if`, which rolls back unless `--apply` is passed).
- For off-ladder characters returning `404` on `poe.ninja`, use `poe2_pob_import_local` or `poe2_pob_import_character`.
- Pass `skill_group` to `poe2_pob_audit` when the player names their main skill; ask if ambiguous. If `unresolved_equipment_slots` is non-empty, ask for a full export before estimating gear upgrades.
- On `BrowserVerificationRequired`, show `browser_url` as a clickable link (or re-call with `open_browser=True`), ask the user to complete the check and paste back the code/item text, then resume.

## Audits & Solvers

- Always audit before diagnosing DPS/EHP and report **both** `raw_stats` and `sustainable_pinnacle_stats` plus top `stripped_flags`, `unmodeled_mechanics`, `skill_weapon_sets`, `spirit_reservations` (exports enable all socketed buffs by default, so negative Spirit may be an inactive backup buff), `unselected_quest_rewards`, and `import_warnings`. Run `poe2_pob_hc_audit` for HC/Pinnacle survival.
- Run zero-buy fixes (`poe2_pob_fix_gaps`, `poe2_pob_optimize_runes`, `poe2_pob_spirit`, `poe2_pob_tree`) before spending currency.
- Closed-loop gear upgrades: `poe2_pob_stat_weights` -> `poe2_find_upgrades` (or `poe2_plan_upgrades` for multi-slot budgets). Compare builds with `poe2_pob_compare --dewater`.
- For closed-book Day-0 theorycrafting, use `poe2_inspect_ascendancy(blind=True, diff_from="0_4")` and `poe2 pob day0-probe`, keeping `Power_SC`, `Adoption_SC`, `Adoption_HC`, and `Adoption_HCSSF` separate.
