# PoE2 Trade, Economy, Tablets & Relics (`0.5.5`)

- **Currency Baseline**: **Exalted Orb = `1.0`** (never Chaos). Pull live rates via `poe2_currency_price`; never hardcode ratios or default missing quotes to `0`.
- **Buyout vs Whisper Pricing**: `trade2` defaults to Instant Buyout (`securable`). When whisper listings are included (`--include-whisper`), anchor quotes and `CraftingPlanner` `buy_price_ex` to `recommended_market_value_exalted` / `securable_median_exalted` (never raw `min_exalted` when `fixer_warnings` fire) and surface the Gold buyout `fee` alongside Exalted cost.
- **Triage & Price-Check**: Use `poe2_price_check` for single `Ctrl+C` items and `poe2_triage_dump` for multi-item quad-tab dumps (`sell_instant`, `craft_finish_ev`, `high_variance_id_or_unveil`, `salvage_or_vendor`).

## Multi-Slot Budget Plans (`poe2_plan_upgrades`)

Compare multiple budgets against one offer set (`--objective defence` for EHP). Reuse the same `listing_id` for one ring usable in either ring slot; use `constraints` and `rejection_counts` to explain excluded combos, and refresh winning asks before buying.

For CN realm or custom shortlists, pass an `offers.json` array (English PoB2 base/mod lines; optional `label`, `trade_url`, `required_level`, `price_amount`, `price_currency`, `gold_fee`):

```json
[
  {
    "slot": "Boots", "listing_id": "my-boots-1", "price_exalted": 12,
    "item_text": "Rarity: RARE\nWind Stride\nStraw Sandals\nImplicits: 0\n25% increased Movement Speed\n+35% to Fire Resistance"
  }
]
```

## Alva Arbitrage, Tablets & Relics

- **Arbitrage (`poe2_scan_arbitrage`)**: Pass `--budget` and `--gold` (or `--ladder-start-exalted` / `--gold-budget` / `--ladder-target-divine`). Post asynchronous Alva limit orders rather than crossing public exchange sharks, and quote bulk legs in Divine/Chaos to control received-item Gold fees (`profit_ex_per_10k_gold`).
- **Precursor Tablets (`poe2_tablet_plan`)**: Up to 3 Map Device slots; use `mode="plan"` (loadouts), `inspect` (mod pools / `Ctrl+C` verdict), or `regex` (`<=50c` stash string).
- **Sekhema Relics (`poe2_relic_plan`)**: `6x3` non-rotating altar with strict `75%` Honour Resistance cap; use `mode="plan"`, `pack` (exact 2D placement via `--relics-json`), or `inspect`.
