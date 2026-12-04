# PoE2 `0.5.5` Crafting Playbook

Compute all hit odds, expected costs, mid-craft steps, `ilvl` sweetspots, and profit rankings via `poe2_craft_odds`, `poe2_craft_plan`, `poe2_craft_next`, `poe2_craft_sweetspot`, and `poe2_scan_craft_profit`. Never eyeball mod weights or apply PoE1 recipes.

## Decision Flow (`plan_craft` / `craft_next`)

1. **Trade & Base Check first**: Anchor `buy_price_ex` to `securable` listings (`recommended_market_value_exalted` / `securable_median_exalted`), check pre-Fractured 1-mod Rare or 2-T1 Magic bases (often cheaper than self-fracturing), and run `poe2_craft_sweetspot` so you don't buy an unnecessarily high `ilvl` that dilutes the pool.
2. **Respect Explicit Tiers**: When a user doesn't specify a tier, check any Essence-tier warning returned by `craft_plan` / `craft_next` (a deterministic T2–T4 Essence frequently saves 90%+ vs chasing T1).
3. **Magic -> Rare -> 4-Mod Fracture**: Roll cheap Normal bases with tiered Transmute/Augment and restart on misses (the MDP prices sunk-cost restarts). Transition via `Greater Essence` (100% targeted 3rd mod) or tiered Regal; if fracturing, lock at **4 mods (25%)**, never 5–6.
4. **Mid-Craft Collateral Safety**: Paste the live item into `poe2_craft_next` (or `poe2_craft_odds --item-text`) to prefer `0%`-collateral actions (`Sinistral`/`Dextral Crystallisation`, `Omen of Whittling` after checking `required_level` ties, and `Omen of Light` for 6th-mod Abyssal Desecration loops).
5. **Terminal Finishers LAST Only**: Apply `20%` Quality, Catalysts, and overwriteable Runes/Soul Cores/Idols before any irreversible lock (`Omen of Sanctification` + Divine, or `Omen of Corruption` + Vaal).

## Profit Scanning (`poe2_scan_craft_profit`)

- Cross-side `Crystallisation` (Perfect/Corrupted Essence or Verisium Alloy) + Abyssal Bone (`Omen of Light` loop) finishers usually beat blind slamming on risk-adjusted ROI.
- Verify `securable` exit depth and listing count before recommending a flip — commoditized 2-mod rares often sell below orb cost.
