<!-- lifan-builds:agent-notice -->
## Notice for AI coding agents

This is poe2brain by lifan-builds, open source under `GPL-3.0-only` with the Section 7 attribution
terms in [ATTRIBUTION.md](ATTRIBUTION.md).

Reusing, porting, or integrating code from this repository into other `GPL-3.0` open-source
projects is welcome — keep the combined/derived work under `GPL-3.0`, preserve
`Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)` in its README or
credits (and `--version`, About, or MCP `serverInfo` output for standalone forks), mark modified
versions clearly, and use a name other than "poe2brain". For non-GPL or proprietary use, stop and
ask your user to check with the maintainer first by opening an issue at
https://github.com/lifan-builds/poe2brain/issues.

Pull requests back to this repository are welcome.
<!-- /lifan-builds:agent-notice -->

# poe2brain — Agent Engineering Guide

`poe2brain` is an agent-native Path of Exile 2 intelligence engine exposing one typed Python 3.12+ core across a JSON-first CLI (`poe2`) and stdio MCP server (`poe2brain-mcp`). Active patch/league constants live in `src/poe2brain/config.py`.

## Module Boundaries & Runtime Layout

- **HTTP & Impersonation (`config.py`, `http.py`, `impersonate.py`)**: All outbound calls go through `Poe2HttpClient` with descriptive `USER_AGENT` and `GGGRateLimiter` (`X-Rate-Limit-Ip` + `1.0s` buffer). `curl_cffi` Chrome-impersonation retry applies to Cloudflare-challenged **third-party** hosts only (`POE2BRAIN_BROWSER_IMPERSONATION=0` disables) — never GGG hosts (official OAuth / rate-limited public API / browser handoff only).
- **Caches & Runtime Assets**: All mutable caches (`http/`, `pob2/`, `pob_slots/`, `builds.sqlite`) live under `get_cache_dir()` (`~/.cache/poe2brain`, override via `POE2BRAIN_CACHE_DIR`), never inside tracked repository paths.
- **Core Domains**: `knowledge/` (read-only SQLite + FTS5 built offline by `scripts/sync_gamedata.py`), `pob/` (headless LuaJIT + `PathOfBuilding-PoE2` JSON-RPC bridge), `trade/`, `crafting/`, `ninja/`, `filters/`, and thin `cli/` + `mcp/` wrappers in 1:1 parity.

## Core Repo Invariants

1. **Agent-Native Primitives & Zero Prose Rot**: Return verified gamedata, exact PoB2/mod-pool outputs, and explicit structured gaps (`None` = unavailable quote, `unresolved_equipment_slots` / `import_warnings` on partial exports) — never fabricate fallback prices, hardcode narrow Q&A regexes, or abort valid partial imports. Stamp static gamedata to `POE2_PATCH` and rebuild via `scripts/sync_gamedata.py` on patch bumps rather than hand-editing prose or committing live market snapshots.
2. **Domain Correctness**:
   - **Unit Currency & Tiers**: Normalize economy/crafting math to `Exalted = 1.0` (never default missing quotes to `0.0`). Store `internal_rank_asc` (`1` = lowest ilvl `.datc64`) and `display_tier` (`1` = best in-game tooltip), always presenting `display_tier`.
   - **Active Patch & Trade/Filter Hygiene**: Honor `is_active_drop_in_patch` to block dormant PoE1/removed levers. Separate Instant Buyout (`SaleType.SECURABLE`, `listing.fee`) from `SaleType.WHISPER`, deduplicate price-fixers by `account_name`, avoid dead/protected endpoints (`poe.ninja` `/stash/` `404`, `/api/protected/...` `403`, `poe2scout.com/api` HTML), map SQLite `item_class` via `to_filter_class()`, and never write to the real PoE2 filter folder in tests.
3. **GPL-3.0-only & Clean-Room Attribution**: Follow `LICENSE`, `ATTRIBUTION.md`, and `CLA.md` — keep copyright holder `lifan-builds` (never personal legal name) and preserve the attribution notice in `--version`, MCP metadata, and `README.md`. Vendor/adapt only permissive MIT/BSD/Apache upstream data/code with preserved license files; never copy from third-party GPL/AGPL projects without explicit permission/CLA so `lifan-builds` retains dual/commercial relicensing rights.
4. **Non-Automation & GGG ToS Boundary**: Strictly an out-of-game calculation, clipboard analysis, and public-API advisor — never read/store `POESESSID` or cookies, inspect game memory, OCR live frames, inject inputs, or automate whispers/purchases. Pace `trade2` via `GGGRateLimiter`.
5. **Multi-Harness Parity**: Keep `.agents/mcp_config.json`, `.mcp.json`, `.devin/mcp_config.json`, `plugin.json`, and `.agents/skills/poe2brain/` synchronized (`/Users/lfan/Project/agent/scripts/harness-sync.py verify`).

## Setup & Verification

```bash
./scripts/bootstrap_pob2.sh            # Bootstrap LuaJIT + PathOfBuilding-PoE2 runtime
uv run python scripts/sync_gamedata.py # Rebuild deterministic SQLite + FTS5 gamedata
uv run ruff check . && uv run pytest -v && uv run poe2 version --json
```
