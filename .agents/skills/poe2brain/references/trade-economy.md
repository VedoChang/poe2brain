# PoE2 Live Trade & Currency Economy Reference (`Forbidden Rites` / `0.5.5`)

## 1. Currency Baseline & Active Leagues

- **Exalted Orb (`exalted = 1.0`) is the PoE2 unit currency**, NOT Chaos Orb!
  - **Always pull live `Divine` / `Chaos` / `Exalted` ratios via `poe2_currency_price` (`EconomyService.get_reference_rates`)** — never hardcode exchange rates.
  - **Tiered Basic Currencies** trade independently at distinct premiums: `exalted` vs `greater-exalted-orb` vs `perfect-exalted-orb`, `chaos` vs `greater-chaos-orb` vs `perfect-chaos-orb`, `regal` vs `greater-regal-orb` vs `perfect-regal-orb`, `greater-orb-of-transmutation` / `perfect-orb-of-transmutation`, `greater-orb-of-augmentation` / `perfect-orb-of-augmentation`.
- **Active League IDs** (identical across `trade2`, `poe2scout`, and `poe.ninja`):
  - `Forbidden Rites` (default SC challenge league)
  - `HC Forbidden Rites`
  - `Runes of Aldur` / `HC Runes of Aldur` (active secondary/event leagues)
  - `Standard` / `Hardcore`

---

## 2. The 3-Tier Pricing Router & Endpoint Traps

`poe2brain` routes every pricing request to the fastest authoritative source with disk TTL caching (`~/.cache/poe2brain/http`):

### Tier 1: Bulk Currency, Omen, Essence, Gem & Base-Unique Snapshot (`15m` TTL)
Combines two zero-CAPTCHA public APIs:
1. **`https://api.poe2scout.com`** (**NEVER** `https://poe2scout.com/api`, which returns HTML):
   - `/poe2/Leagues/{league}/ReferenceCurrencies` and `/poe2/Leagues/{league}/Items` (priced Currencies & Uniques in Exalted).
   - `/Currencies/ByCategory` across categories: `currency`, `ritual` (Omens), `essences`, `ultimatum` (Soul Cores), `runes`, `abyss` (Gnawed/Preserved/Ancient Bones & Desecrated mats), `uncutgems`, `lineagesupportgems`, `fragments`, `breach`, `delirium`, `expedition`, `verisium` (Alloys), `incursion`, `idol`, `vaultkeys`, `vaal` — with 7-day `PriceLogs`.
   - `/Uniques/ByCategory` across 7 categories (`accessory`, `armour`, `flask`, `jewel`, `map`, `weapon`, `sanctum`) with `CurrentPrice`, `CurrentQuantity`, and **`IsChanceable`**.
2. **`https://poe.ninja/poe2/api/economy/exchange/current/overview?league={league}&type={type}`**:
   - Adds **real in-game Currency Exchange liquidity** (`volumePrimaryValue` in Divines, `maxVolumeCurrency`) and 7-day sparklines across 13 exchange types (`Currency`, `Fragments`, `Runes`, `Essences`, `Ritual`, `SoulCores`, `Delirium`, `Breach`, `Expedition`, `Verisium`, `Abyss`, `UncutGems`, `LineageSupportGems`).
   - **CRITICAL TRAP**: `poe.ninja`'s PoE2 Stash/Unique endpoint (`/poe2/api/economy/stash/...`) returns **`HTTP 404`** (`"indexed": false`). Always use `poe2scout` for base Unique prices and Official `trade2` for roll-sensitive or corrupted Uniques!

### Tier 2: Live Official `trade2` Search & Fetch (`https://www.pathofexile.com/api/trade2/...`)
- **Zero Auth Required**: `100%` unauthenticated (`no POESESSID`), requiring only `poe2brain`'s descriptive `USER_AGENT` and dynamic `GGGRateLimiter` (`X-Rate-Limit-Ip` + `X-Rate-Limit-Ip-State` headers with `+1.0s` safety buffer).
- Static metadata (`/data/{leagues,stats,items,static,filters}`) cached `4h`.
- Used for all **Rare equipment, Magic/Fractured crafting bases, Waystones, Precursor Tablets, Jewels, Cut/21-20/6-socket Skill Gems, Sanctified items, and roll-specific/corrupted Uniques**.

### Tier 3: Clipboard (`Ctrl+C` / `Ctrl+Alt+C`) Price-Check, Quad-Tab Triage & PoB2 Upgrade Loop
- `TradeAdvisor.price_check_item` (`poe2_price_check`) parses `Ctrl+C` text -> auto-routes stackables/uncorrupted base Uniques to Tier 1 and affix-bearing items to Tier 2 (`roll_tolerance = 0.9` default, preserving exact discrete `+Level of Skills` / `+Arrows` / `+Charm Slots` rolls and normalizing legacy `Breach Precursor Tablet -> Breach Tablet` `0.5.5` base names) -> returns `PriceCheckResult` + clickable `https://www.pathofexile.com/trade2/search/poe2/<League>/<query_id>`.
- `TradeAdvisor.triage_clipboard_dump` (`poe2_triage_dump` / `poe2 trade triage`) splits multi-item `Ctrl+C` pastes on `Item Class:` / `Rarity:` boundaries, multiplies `Stack Size: k/N` stackables via `EconomyService`, and classifies every item into `sell_instant`, `craft_finish_ev`, `high_variance_id_or_unveil` (`Unidentified (Tier 3–5)` or unrevealed `Desecrated`), or `salvage_or_vendor`.

---

## Multi-slot budget plans

Load the player's build into a named PoB2 slot. Compare several budgets against the same offers. The best feasible combination can use several pieces, a single piece, or the player's current equipment. The objective is effective DPS by default. Use `--objective defence` for total EHP.

```sh
poe2 trade plan --slot main --budget 25 --budget 100 --equip-slot Gloves --equip-slot Boots --json > plan.json
jq '.offer_source.offers' plan.json > offers.json
poe2 trade plan --slot main --budget 25 --budget 100 --offers offers.json --objective defence --json
```

International discovery uses PoB2 to search for high-impact affixes at rolls that exist on the chosen slot. For an attack weapon whose strongest affix is local physical damage, one search asks for at least the equipped weapon's panel physical DPS. For a single gear swap that needs resistance to protect the build, one search asks for the missing resistance alongside a useful affix. The planner samples both price extremes of a crowded broad search and up to ten of the cheapest buyouts in each focused search. A listing can match several searches and enters the slot pool once. Different items from the same seller can both be upgrades.

PoB2 evaluates every affordable combination in the offer pool when it fits the 256-combination limit. For larger pools the planner first measures individual gains, keeps candidates for the requested budgets and looks for pairs that compensate for resistance or requirement losses. PoB2 then measures the shortlisted combinations on the character. The report includes each search, listing ID, asking currency, Exalted equivalent and separate Gold fee. Refresh the winning asks before purchase.

Supply your own offer array to compare a shortlist from either realm. Use the English base and modifier lines recognized by PoB2. Chinese clipboard headers are supported when those lines are available. This example illustrates the file format with one item priced at 12 Exalted.

```json
[
  {
    "slot": "Boots", "listing_id": "my-boots-1", "price_exalted": 12,
    "item_text": "Rarity: RARE\nWind Stride\nStraw Sandals\nImplicits: 0\n25% increased Movement Speed\n+35% to Fire Resistance"
  }
]
```

`label`, `trade_url`, `required_level`, `price_amount`, `price_currency` and `gold_fee` are optional. Record the asking price and conversion together when an offer is quoted in another currency. Reuse the same `listing_id` for one ring that could go in either ring slot. The purchasable item can appear only once in a final plan. The solver checks up to four equipment slots and 256 affordable nonempty combinations in PoB2. Use the `constraints` and `rejection_counts` fields to explain why a tempting combination was excluded.

## 3. Instant Buyout (`securable`) vs In-Person (`whisper`) & Price-Fixer Defense

Trade searches query Instant Buyout listings by default (`status.option = "securable"`). Pass `--include-whisper` to include whisper listings (`"available"`).

| Listing Field / Mode | Instant Buyout (`SaleType.SECURABLE`) | In-Person Whisper (`SaleType.WHISPER`) |
| :--- | :--- | :--- |
| **`trade2` `status.option`** | `"securable"` (or subset of `"available"`) | Included in `"available"` / `"online"` |
| **JSON Marker in `/fetch`** | `listing.fee` is an integer **Gold cost** | `listing.fee` is `null`; `listing.whisper` present |
| **Seller Online Required?** | **No** — instant purchase even when seller is offline | **Yes** — seller must invite & trade manually |
| **Price-Fixer Risk** | **Near-zero** (underpriced items get bought instantly by bots/players) | **High** (AFK/DND accounts list at 1–5 Exalted and never reply) |

### Mandatory Pricing Rules for Agents
1. For searches that include whisper listings, compare `distribution.securable_min_exalted` / `securable_median_exalted` with the overall `median_exalted`.
2. **Never quote raw `min_exalted` on `"available"` as market value** when `securable_min_exalted >> min_exalted` or `fixer_warnings` is non-empty (`Trade2Client` deduplicates repeated listings from the same `account_name`).
3. **Factor Gold `fee`**: High-ilvl equipment and bulk maps carry non-trivial Gold buyout fees (`listing.fee`); surface the Gold fee alongside Exalted price when recommending `securable` Instant Buyouts.
4. **When feeding `CraftingPlanner` (`buy_price_ex`)**: Anchor `buy_price_ex` to `securable_min_exalted` / `securable_median_exalted` (or deduplicated `p25_exalted` if only whisper listings exist) so fake 1-Exalt whisper fixers don't trick the planner into saying *"Buy instead of Craft"*.

---

## 4. `Ctrl+C` / `Ctrl+Alt+C` Parsing & Stat-Matching Nuances

`poe2brain.trade` (`item_parser.py` + `stat_matcher.py`, backed by `Exiled-Exchange-2` MIT data + official `trade2/data/stats`) handles eight PoE2-specific traps automatically — keep these in mind when constructing manual filters:

1. **Wiki Markup in `trade2/fetch`**: Official fetch descriptions contain `[MaximumLife|maximum Life]` or `[CriticalHitChance|Critical Hit Chance]` tags -> stripped cleanly via `strip_wiki_markup`.
2. **Hidden Desecrated Mods in `explicitMods`**: `trade2/fetch` can return Abyssal Desecrated mods inside `item.explicitMods` with `mod.domain == "desecrated"` or `flags.desecrated == true` rather than `item.desecratedMods`. Always inspect `ParsedMod.domain`.
3. **Jewellery Catalyst Double-Counting**: In `trade2/fetch`, Catalyst `%` quality (`Quality (Caster Modifiers): +20%`) is **already multiplied into the displayed explicit stat numbers**. `trade2_fetch_to_pob2_text` omits Jewellery Catalyst headers when emitting PoB2 text so PoB2 does not multiply them a second time (whereas Weapon/Armour `Quality: +20%` IS emitted because PoB2 computes base weapon/armour stats from base item tables).
4. **`Spirit` & `Exalted Equivalent` Price Filter Split**:
   - **`Spirit`**: Only **Sceptres** (`weapon.sceptre`) carry an intrinsic base Spirit property (`equipment_filters.filters.spirit`). On **Body Armour, Amulets, Shields, and Foci** (e.g. `Feathered Raiment`, `Solar Amulet`), `stat_matcher` queries `count min: 1` across `explicit` / `implicit` / `fractured` / `desecrated` `# to Spirit` (`stat_2704225257`, `stat_3981240776`).
   - **`max_price_exalted`**: Omit `"option": "exalted"` inside `trade_filters.filters.price` (`{"max": max_price_exalted}`) so GGG `trade2` uses **Exalted Orb Equivalent** and includes `Divine`-denominated endgame upgrades.
5. **Local vs Global Stat Collisions**: Lines like `#% increased Attack Speed` or `#% increased Energy Shield` map to distinct `local` (Weapons/Armour) vs `global` (Jewellery/Gloves) `trade2` stat IDs. Whenever ambiguous, `stat_matcher` emits `{ "type": "count", "value": {"min": 1}, "filters": [...] }` so neither variant is missed.
6. **Reduced -> Negated Increased**: PoE2 merges many `"#% reduced X"` lines into negative values of `"#% increased X"` (`negate: true`), requiring sign and min/max bound inversion (`max` instead of `min`).
7. **Sockets, `Rune: <Name>` & Shaman `Bonded:` Runes**: Equipment rune sockets format as `Sockets: S S` (`equipment_filters.filters.rune_sockets`), whereas Skill/Meta Gem support sockets format as `Sockets: G G G G G` (`misc_filters.filters.gem_sockets`). When `trade2/fetch` includes `item.socketedItems`, `trade2_fetch_to_pob2_text` emits `Rune: <Name>` lines under `Sockets:` so `Morior Invictus` `per Socket filled` (`RunesSocketedIn<Slot>`) evaluates accurately in PoB2.
8. **Meta Gems & Reliquary Key Disambiguation**: Clipboard text for Meta Gems (`Cast on Shock`, `Cast on Crit`) starts directly at `Rarity: Gem` with no `Item Class:` header. In `EconomyService`, `Zarokh's Reliquary Key: <Item>` (`vaultkeys`) is namespaced separately from the actual Unique (`Against the Darkness`, `Temporalis`, `Sandstorm Visage`).

---

## 5. Currency Market Arbitrage & Gold-Tax Hygiene (`poe2_scan_arbitrage`)

Use `poe2_scan_arbitrage` (`poe2 econ arbitrage --json`) rather than eyeballing raw cross-indexer spreads:

1. **Strip Aggregator Numeraire Lag First**: `poe2scout` and `poe.ninja` compute `Div/Ex` VWAP over different windows (`scout_divine_exalted` vs `ninja_divine_exalted`), creating illusory `13–18%` Exalted spreads on Divine-quoted items whose true Divine spread is `<0.5%`. Always normalize each source by its contemporaneous `Div/Ex` rate first.
2. **Avoid Public `/api/trade2/exchange` Shark Traps**: `99%+` of PoE2 currency volume executes asynchronously inside **Alva's in-game Currency Exchange**. Public `/api/trade2/exchange` (`status_option="online"`) is thin and dominated by wide two-sided sharks and misclick tags — post two-way asynchronous Alva limit orders instead of crossing public bids.
3. **Price Exact Received-Item Gold Friction (`profit_ex_per_10k_gold`)**: Alva charges Gold strictly on the **received (left-side/bought)** item and quantity (`CurrencyExchange.datc64`, bundled in `data/alva_gold_fees.json`: `3g` splinters, `120g` Exalted, `160g` Chaos, `250g` Vaal Cultivation Orb / Extraction, `800g` Divine / Omen of Whittling, `1,500g` Masterwork Rune). Buying 1 Vaal Cultivation Orb (`250g`) and selling it for 4 Divine (`4 × 800 = 3,200g`) costs `3,450g` total. Flipping large Exalted stacks per Divine burns huge Gold per cycle; always quote bulk legs in **`Divine` or `Chaos`** rather than `Exalted` stacks.
4. **Patch `0.5.5` Conversion Rules & Bench Traps**:
   - **Valid Plays**: Multi-socket **`Masterwork Rune` + `Orb of Extraction` -> `Perfect Runes`** (`Orb of Extraction` extracts ALL socketed augments simultaneously, halving/thirding extraction cost on 2–3 socket trash gear), **`Origin Spark` + `Origin Cradle` -> `Origin Core`**, **`300x Simulacrum Splinter` -> `Simulacrum`**, **`DistilledEmotion` 3-to-1** up to `Concentrated Liquid Isolation`, and empirical drop-weighted **`Catalyst` / `Refined Catalyst` 3-to-1 EV**.
   - **Blocked Traps**: **`3x Greater Rune` CANNOT 3-to-1 into `Perfect Rune`**; **`Potent Liquid Melancholy / Ferocity / Contempt`** are NOT on the `DistilledEmotion` 3-to-1 ladder; and **`300x Breach Splinter` combines into `Revelatory Wombgift`** (requires non-tradeable **Hiveblood** at The Genesis Tree), NOT directly into a Breachstone.
5. **Capital Ceilings & Broke-to-Rich Compounding Ladder**:
   - Pass `--budget 5d` and `--gold <g>` to filter plays to a mapper's exact liquid bankroll and Gold cap.
   - Pass `--budget 250 --gold 80000 --ladder-target-divine 50` (`starting_exalted`, `gold_budget`, `target_divine` on `poe2_scan_arbitrage`) to chain multi-rung hideout conversions from `<1 Div` to `50+ Div` while transitioning quote tabs (`Exalted -> Chaos -> Divine`) to stay within Gold tax limits.

---

## 6. Endgame Precursor Tablet Planner & Stash Regex (`poe2_tablet_plan`)

In Patch `0.5.5`, Precursor Tablets socket directly into the personal **Map Device** (up to 3 slots — not Watchtowers). Run `poe2 wiki tablet` (`poe2_tablet_plan`) for:
- **`plan`**: Optimal 1–3 tablet base loadouts for `currency`, `breach`, `delirium`, `expedition`, `ritual`, `boss_rush`, `abyss`, `temple`, `xp`, or `ssf` with exact SQLite `mod_tiers` prefix/suffix roll probabilities and a compiled `<=50`-char stash regex.
- **`inspect`**: Full legal prefix/suffix pool for any of the 8 `0.5.5` tablets (EN or ZH aliases) or a `keep` / `sell_high_value` / `reroll` verdict on pasted `Ctrl+C` tablet text.
- **`regex`**: Verified `<=50`-char `want_regex` / `avoid_regex` directly against SQLite tablet mod pools with `0` false negatives.

---

## 7. Trial of the Sekhemas Relic 2D Exact-Cover Placer (`poe2_relic_plan`)

Trial of the Sekhemas relics sit on a non-rotating `6×3` Relic Altar (`18` cells) across 7 SQLite-verified base shapes (`Urn 1×2`, `Seal 2×1`, `Amphora 1×3`, `Tapestry 3×1`, `Vase 1×4`, `Coffer 2×2`, `Incense 4×1`). Run `poe2 wiki relic` (`poe2_relic_plan`) for:
- **`plan`**: Optimal relic loadout for `honour_cap`, `merchant`, `boss_rush`, `zarokh_carry`, `quant_rarity`, or `speed` enforcing the strict **`75%` Honour Resistance cap** + a compiled `<=50`-char stash regex.
- **`pack`**: Exact non-rotating 2D bitmask placement of your own owned relics (`--relics-json`) maximizing score while capping Honour Resistance cleanly without overcap waste.
- **`inspect`**: SQLite prefix/suffix pools and dimensions for any of the 7 relic bases (EN or ZH aliases).
