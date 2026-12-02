# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for version-agnostic Day-0 structural synergy analysis & geared PoB2 probes."""

from __future__ import annotations

import pytest

from poe2brain.knowledge.day0 import (
    analyze_ascendancy_synergies,
    build_day0_trigger_and_enabler_catalog,
    compute_patch_novelty_matrix,
)
from poe2brain.knowledge.meta import MetaService
from poe2brain.pob.day0_probe import probe_ascendancy_day0


def test_day0_synergy_classifier_and_patch_novelty_matrix() -> None:
    ms = MetaService()
    all_ascs = ms.list_ascendancies(blind=True)
    assert len(all_ascs) >= 20

    inf = ms.inspect_ascendancy("Infernalist", blind=True).primary
    assert inf is not None
    inf_syn = analyze_ascendancy_synergies(inf)
    assert "resource_replacement" in inf_syn.synergy_flags
    assert "ailment_bridge" in inf_syn.synergy_flags
    assert "crit_engine" in inf_syn.synergy_flags

    ma = ms.inspect_ascendancy("Martial Artist", blind=True).primary
    assert ma is not None
    ma_syn = analyze_ascendancy_synergies(ma)
    assert "universal_chassis" in ma_syn.synergy_flags
    assert "granted_skill_payload" in ma_syn.synergy_flags

    dv = ms.inspect_ascendancy("Disciple of Varashta", blind=True).primary
    assert dv is not None
    dv_syn = analyze_ascendancy_synergies(dv)
    assert dv_syn.max_notables_in_8pt >= 5
    assert any("Navira's Fracturing" in h for h in dv_syn.payload_highlights)

    all_details = [
        ms.inspect_ascendancy(s.name, blind=True, diff_from="0_4").primary for s in all_ascs
    ]
    novelty = compute_patch_novelty_matrix([d for d in all_details if d is not None])
    assert novelty["Martial Artist"].status == "NEW_ASCENDANCY"
    assert novelty["Spirit Walker"].status == "NEW_ASCENDANCY"
    assert novelty["Gemling Legionnaire"].status == "REWORKED_NOTABLES"
    assert novelty["Pathfinder"].status == "NERFED"
    assert novelty["Witchhunter"].status == "NERFED"
    assert "Martial Artist" in novelty["Invoker"].cannibalized_by_siblings
    assert novelty["Disciple of Varashta"].cannibalized_by_siblings == []


def test_day0_trigger_and_enabler_catalog_has_zero_economy_leak() -> None:
    cat = build_day0_trigger_and_enabler_catalog()
    gem_names = {g.name for g in cat.meta_and_spirit_gems}
    assert "Cast on Critical" in gem_names or any(n.startswith("Cast on ") for n in gem_names)
    assert "Archmage" in gem_names
    assert sum(len(v) for v in cat.enabler_uniques.values()) >= 20


def test_day0_geared_pob2_probes_unlock_slots_inflation_and_subascendancy() -> None:
    # 1. Infernalist geared crit & resource_replacement
    inf = probe_ascendancy_day0("Infernalist")
    assert inf.template == "caster_es_crit"
    assert inf.baseline_dps > 1000.0
    assert inf.best_8pt_dps is not None and inf.best_8pt_dps.dps_mult > 1.5
    inf_by = {nd.notable_name: nd for nd in inf.notable_deltas}
    assert inf_by["Grinning Immolation"].dps_mult == pytest.approx(1.309, abs=0.08)
    assert "resource_replacement" in inf_by["Pyromantic Pact"].unmodeled_tags

    # 2. Unlock-aware 2H Staff + Focus on Disciple of Varashta
    dv = probe_ascendancy_day0("Disciple of Varashta")
    dv_by = {nd.notable_name: nd for nd in dv.notable_deltas}
    assert dv_by["Instruments of Power"].dps_mult > 1.2
    assert dv.best_8pt_ehp is not None and dv.best_8pt_ehp.ehp_mult > 1.35

    # 3. Unlock-aware +5 Rune slots on Martial Artist
    ma = probe_ascendancy_day0("Martial Artist")
    ma_by = {nd.notable_name: nd for nd in ma.notable_deltas}
    assert ma_by["Runic Meridians"].ehp_mult > 1.08

    # 4. Sub-ascendancy Abyssal Lich resolves shared Lich nodes properly
    al = probe_ascendancy_day0("Abyssal Lich")
    assert al.best_8pt_ehp is not None and al.best_8pt_ehp.ehp_mult > 1.2
    assert al.hc_tail_risk is not None and al.hc_tail_risk.bleed_poison_es_safe is True

    # 5. Stack-inflation warning triggers automatically on static max-remnant placeholders
    ch = probe_ascendancy_day0("Acolyte of Chayula")
    assert len(ch.inflation_warnings) >= 1
    assert ch.hc_tail_risk is not None and ch.hc_tail_risk.zero_spirit_tax is True

    # 6. Optional notable taxes don't false-flag mandatory negative_passive_tax; Block-cap scales
    sw = probe_ascendancy_day0("Spirit Walker")
    assert sw.hc_tail_risk is not None and sw.hc_tail_risk.negative_passive_tax is False
    wb = probe_ascendancy_day0("Warbringer")
    wb_by = {nd.notable_name: nd for nd in wb.notable_deltas}
    assert wb_by["Turtle Charm"].block_chance >= 70.0
    assert wb_by["Turtle Charm"].ehp_mult > 1.10
