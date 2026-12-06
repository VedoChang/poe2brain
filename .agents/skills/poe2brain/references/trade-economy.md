# PoE2 Trade, Economy, Tablets & Relics

- **Currency & Buyout:** **Exalted Orb = `1.0`** (never Chaos). Pull live rates via `poe2_currency_price`; never hardcode ratios or default missing quotes to `0`. With whisper listings included, anchor quotes and `buy_price_ex` to `recommended_market_value_exalted` / `securable_median_exalted` (never raw `min_exalted` when `fixer_warnings` fire) and surface Gold buyout `fee` alongside Exalted cost.
- **Triage:** Use `poe2_price_check` for single `Ctrl+C` items and `poe2_triage_dump` for multi-item quad-tab dumps.

## Multi-Slot Budget Plans

Use `poe2_plan_upgrades` to compare budgets against one offer set. Reuse the same `listing_id` for a ring usable in either ring slot, explain excluded combos via `constraints` and `rejection_counts`, and refresh winning asks before buying.

For CN realm or custom shortlists, pass an `offers.json` array (English PoB2 base/mod lines; optional `label`, `trade_url`, `required_level`, `price_amount`, `price_currency`, `gold_fee`):

```json
[
  {
    "slot": "Boots", "listing_id": "my-boots-1", "price_exalted": 12,
    "item_text": "Rarity: RARE\nWind Stride\nStraw Sandals\nImplicits: 0\n25% increased Movement Speed\n+35% to Fire Resistance"
  }
]
```

## Search Regex, Arbitrage, Tablets & Relics

- **General PoE2 Search Regex (`poe2_regex` / `poe2 wiki regex`):** Supports ALL PoE2 stash/vendor search domains (`item`, `vendor`, `waystone`, `tablet`, `relic`, `jewel`, `flask`, `charm`, `gem`, `stash`) up to PoE2's `250`-char limit (or `max_chars=50` compact). Compose AND (`must_match`), OR (`any_match`), NOT (`exclude`), SQLite mod-tier bounds (`"t1-t2 chaos resistance"`), numeric roll/header thresholds (`"movement speed >= 30"`, `"+4 spell skills"`, `min_ilvl`, `min_quality`, `min_sockets`, `min_uses`, `min_tier`, `max_revives`, `min_pack_size`, `delirious`), presets (`list_presets=True`), and live `test_items` verification. Waystone hazard avoidance (`archetypes` / `avoid_hazards=True`) is strictly opt-in.
- **Alva Arbitrage (`poe2_scan_arbitrage`):** Post asynchronous Alva limit orders instead of crossing public exchange spreads, and quote bulk legs in Divine/Chaos to control received-item Gold fees (`profit_ex_per_10k_gold`).
- **Precursor Tablets (`poe2_tablet_plan`):** Up to 3 Map Device slots (`plan`, `inspect`, `regex`).
- **Sekhema Relics (`poe2_relic_plan`):** `6x3` non-rotating altar with strict `75%` Honour Resistance cap (`plan`, `pack`, `inspect`).
