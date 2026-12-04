# `poe.ninja` Builds & Loot Filter Studio (`0.5.5`)

## `poe.ninja` Discovery (`poe2_ninja_*`)

- Use `poe2_ninja_snapshots` for live SC/HC/SSF/HCSSF totals and time-machine labels.
- Use `poe2_ninja_search` with intent presets (`sleeper`, `zoom_mapper`, `league_start`, `boss_killer`, `hc_tank`), `!Negation` filters, `--ssf-viable`, `--exclude-unique`, and `--max-uniques`.
- Keep `audit=False` during bulk character inspection (fast); pass `audit=True` only when you need full Pinnacle dewatering. Pass `probe_timeline=True` to find earlier budget stepping-stone snapshots, and `load_into_pob=True` to persist directly into a PoB2 slot.

## Loot Filter Studio (`poe2_filter_*`)

- **Default Workflow (`poe2_filter_restyle`)**: Branch from the player's local `.filter` or a NeverSink preset (`semi_strict`, `strict`, etc.). `base_only=True` and non-overwrite protection are on by default — always write to a separate `--out` path so the source filter stays intact.
- **Customizing & Overlays**: Add `--theme` / `--look` / `--cvd-safe` / `--sound-style` / `--warm-night` / `--callout` for styling/audio, `--slot` / `--slots` for build or co-op highlights, and `--no-base-only` (`base_only=False`) only when intentionally injecting international economy/0.5.5 override tiers.
- **Native, Doctor & Validate**: Use `poe2_filter_generate` only when explicitly asked for a from-scratch filter, `poe2_filter_heal` for broken PoE1/0.1 filters, and `poe2_filter_validate` on any external `.filter`.
- **Preview & Install UX**: Pass `--preview-html` when designing custom visuals/audio so the player can audition nameplates and sounds. Only pass `--install` when the player explicitly asks to install into their local PoE2 folder (and under CN realm, ask for `--install-dir` pointing at the in-game filter directory, never `WeGameFilters`).
