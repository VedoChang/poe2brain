# `poe.ninja` Builds & Loot Filter Studio

- **`poe.ninja` (`poe2_ninja_*`):** Keep `audit=False` during bulk character inspection; pass `audit=True` only when full Pinnacle dewatering is needed. Use `probe_timeline=True` for budget stepping stones and `load_into_pob=True` to persist into a PoB2 slot.
- **Loot Filter Studio (`poe2_filter_*`):** Default to `poe2_filter_restyle` (branch from local `.filter` or NeverSink preset; write to a separate `--out` path so the source stays intact). Pass `--no-base-only` only when intentionally injecting economy/0.5.5 override tiers. Use `poe2_filter_generate` only when asked for from-scratch filters, `poe2_filter_heal` for broken legacy filters, and `poe2_filter_validate` on external files.
- **Preview & Install:** Pass `--preview-html` for custom visuals/audio. Pass `--install` only on explicit user request; on CN realm ask for `--install-dir` pointing at the in-game filter folder, never `WeGameFilters`.
