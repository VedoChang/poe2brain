# PoE2 Crafting Playbook

Compute hit odds, EV, mid-craft steps, `ilvl` sweetspots, and profit via `poe2_craft_*` / `poe2_scan_craft_profit`. Never eyeball mod weights or apply PoE1 recipes.

## Decision Flow

1. **Trade & Base first:** Anchor `buy_price_ex` to `securable` listings (`recommended_market_value_exalted` / `securable_median_exalted`), check pre-Fractured 1-mod Rare or 2-T1 Magic bases before self-fracturing, and run `poe2_craft_sweetspot` to avoid high-`ilvl` pool dilution.
2. **Hypergraph SSP v2 & Tier warnings:** Use `poe2 craft plan-v2` (or `poe2 craft plan` with `--flex "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"` and/or `--jackpot "T1 Chaos Resistance:150"`) to compare `optimal_ev`, `safe_steady`, and `low_click` profiles with exact net EV and jackpot credits. When tier is unspecified, honor Essence-tier warnings from `craft_plan` / `craft_next` (deterministic T2–T4 often saves 90%+ vs chasing T1).
3. **Magic -> Rare -> Fracture:** Transition via `Greater Essence` (targeted 3rd mod) or tiered Regal; fracture at **4 mods (25%)**, never 5–6.
4. **Collateral safety & Stop-loss:** Feed live item text into `poe2_craft_next` (supports `--flex`, `--jackpot`, `--v2`) to compare `continue_ev_ex` vs `restart_ev_ex` / `sell_jackpot_ev_ex` and prefer `0%`-collateral steps (`Sinistral`/`Dextral Crystallisation`, `Omen of Whittling` after checking `required_level` ties, `Omen of Light` for 6th-mod Abyssal Desecration loops).
5. **Terminal finishers LAST:** Apply `20%` Quality, Catalysts, and overwriteable Runes/Soul Cores/Idols before any irreversible lock (`Omen of Sanctification` + Divine, or `Omen of Corruption` + Vaal).
6. **Profit scanning:** `poe2 craft profit --json` returns a slim summary by default (pass `--full` for per-step playbooks/quotes). Cross-side `Crystallisation` + Abyssal Bone (`Omen of Light`) usually beats blind slamming; verify `securable` exit depth and listing count before recommending a flip.
