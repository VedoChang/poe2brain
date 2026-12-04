# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Version-agnostic geared L90 headless PoB2 Day-0 ascendancy probe engine.

Evaluates ascendancy notables and legal 8-point connected paths against
standardized, synthetic T2-rare L90 templates (ES/Crit Caster, Martial
Attack/Evasion-ES, Life/Armour/Block Melee) directly inside headless PoB2 —
zero ladder data, zero prices, zero patch-specific hardcoded rankings.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr as xml_quoteattr

from pydantic import Field

from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.day0 import analyze_ascendancy_synergies
from poe2brain.knowledge.meta import AscendancyDetail, MetaService
from poe2brain.knowledge.tree import (
    PassiveTree,
    discover_latest_tree_version,
)
from poe2brain.models.builds import BuildStats
from poe2brain.models.common import Poe2Model
from poe2brain.pob.service import BuildService

TemplateKind = Literal["caster_es_crit", "attack_eva_crit", "melee_armour_block"]

_UNMODELED_STRUCTURAL_TAGS: frozenset[str] = frozenset(
    {
        "granted_skill_payload",
        "resource_replacement",
        "ailment_bridge",
        "universal_chassis",
        "meta_or_cd_engine",
        "companion_totem_minion",
    }
)


class NotableProbeDelta(Poe2Model):
    notable_name: str
    choice_option: str | None = None
    min_points: int
    dps_mult: float = 1.0
    ehp_mult: float = 1.0
    phys_max_mult: float = 1.0
    fire_max_mult: float = 1.0
    crit_chance: float = 0.0
    crit_multiplier: float = 0.0
    block_chance: float = 0.0
    spirit_total: int = 0
    mana_cost: float = 0.0
    unmodeled_tags: list[str] = Field(default_factory=list)
    inflation_warning: str | None = None


class HcTailRiskVector(Poe2Model):
    best_ehp_mult: float = 1.0
    best_phys_max_mult: float = 1.0
    best_fire_max_mult: float = 1.0
    crit_immune_available: bool = False
    bleed_poison_es_safe: bool = False
    dot_reduction_available: bool = False
    slow_immune_available: bool = False
    unlucky_enemy_hits_available: bool = False
    negative_passive_tax: bool = False
    zero_spirit_tax: bool = False
    normal_chest_lock: bool = False
    mana_sustainable: bool = True


class ComboProbeResult(Poe2Model):
    label: str
    notables: list[str] = Field(default_factory=list)
    points_spent: int = 0
    effective_dps: float = 0.0
    dps_mult: float = 1.0
    total_ehp: float = 0.0
    ehp_mult: float = 1.0
    phys_max_hit: float = 0.0
    phys_max_mult: float = 1.0
    fire_max_hit: float = 0.0
    fire_max_mult: float = 1.0
    chaos_max_hit: float = 0.0
    crit_chance: float = 0.0
    crit_multiplier: float = 0.0
    block_chance: float = 0.0
    spirit_total: int = 0
    mana_cost: float = 0.0


class AscendancyTemplateProbe(Poe2Model):
    ascendancy_name: str
    class_name: str
    template: TemplateKind
    skill_name: str
    baseline_dps: float
    baseline_ehp: float
    baseline_phys_max_hit: float
    baseline_fire_max_hit: float
    best_8pt_dps: ComboProbeResult | None = None
    best_8pt_ehp: ComboProbeResult | None = None
    hc_tail_risk: HcTailRiskVector | None = None
    cross_template_note: str | None = None
    inflation_warnings: list[str] = Field(default_factory=list)
    notable_deltas: list[NotableProbeDelta] = Field(default_factory=list)


class Day0ProbeSuiteReport(Poe2Model):
    tree_version: str
    probes: list[AscendancyTemplateProbe] = Field(default_factory=list)


def _latest_tree_version() -> str:
    return discover_latest_tree_version()


def _pick_live_bases(db_path: Path | None = None) -> dict[str, str]:
    """Dynamically pick high-level live PoE2 base item names from SQLite."""
    con = sqlite3.connect(db_path or get_gamedata_db_path())
    try:
        def pick(item_class: str, tag: str | None = None) -> str:
            rows = con.execute(
                """
                SELECT name, tags_json
                FROM base_items
                WHERE item_class = ?
                  AND is_live_poe2 = 1
                  AND name NOT LIKE 'Runeforged %'
                  AND name NOT LIKE 'Runemastered %'
                ORDER BY drop_level DESC, name ASC
                """,
                (item_class,),
            ).fetchall()
            if not rows:
                return item_class
            if tag is not None:
                for nm, tj in rows:
                    tags = json.loads(tj or "[]")
                    if tag in tags:
                        return str(nm)
            return str(rows[0][0])

        return {
            "wand": "Attuned Wand"
            if con.execute(
                "SELECT 1 FROM base_items WHERE name='Attuned Wand' AND is_live_poe2=1"
            ).fetchone()
            else pick("Wand"),
            "staff": pick("Staff"),
            "focus": pick("Focus"),
            "es_chest": pick("Body Armour", "int_armour"),
            "es_helm": pick("Helmet", "int_armour"),
            "es_gloves": pick("Gloves", "int_armour"),
            "es_boots": pick("Boots", "int_armour"),
            "eva_es_chest": pick("Body Armour", "dex_int_armour"),
            "eva_es_helm": pick("Helmet", "dex_int_armour"),
            "eva_es_gloves": pick("Gloves", "dex_int_armour"),
            "eva_es_boots": pick("Boots", "dex_int_armour"),
            "arm_chest": pick("Body Armour", "str_armour"),
            "arm_helm": pick("Helmet", "str_armour"),
            "arm_gloves": pick("Gloves", "str_armour"),
            "arm_boots": pick("Boots", "str_armour"),
            "bow": pick("Bow"),
            "warstaff": pick("Warstaff"),
            "mace1h": pick("One Hand Mace"),
            "shield": pick("Shield", "str_armour"),
            "amulet": pick("Amulet"),
            "ring": pick("Ring"),
            "belt": pick("Belt"),
        }
    finally:
        con.close()


def _template_items_and_skill(
    template: TemplateKind,
    bases: Mapping[str, str],
    *,
    use_bow: bool = False,
    normal_body_armour: bool = False,
    skill_override: str | None = None,
) -> tuple[str, list[tuple[int, str, str]], bool]:
    """Return (skill_name, [(item_id, slot_name, raw_item_text), ...], enable_rune_slots)."""
    if template == "caster_es_crit":
        skill = skill_override or "Comet"
        items = [
            (
                1,
                "Weapon 1",
                f"Rarity: RARE\nDay0 Wand\n{bases['wand']}\nImplicits: 0\n"
                "+3 to Level of all Spell Skills\n80% increased Spell Damage\n"
                "25% increased Cast Speed\n100% increased Critical Hit Chance for Spells\n"
                "+45% to Critical Damage Bonus",
            ),
            (
                2,
                "Weapon 2",
                f"Rarity: RARE\nDay0 Focus\n{bases['focus']}\nImplicits: 0\n"
                "+180 to maximum Energy Shield\n80% increased Energy Shield\n"
                "50% increased Spell Damage\n90% increased Critical Hit Chance for Spells\n"
                "+35% to Critical Damage Bonus\n+25% to all Elemental Resistances",
            ),
            (
                3,
                "Body Armour",
                f"Rarity: RARE\nDay0 ES Chest\n{bases['es_chest']}\nImplicits: 0\n"
                "+250 to maximum Energy Shield\n100% increased Energy Shield\n"
                "+100 to maximum Life\n+35% to Fire Resistance\n"
                "+35% to Cold Resistance\n+35% to Lightning Resistance",
            ),
            (
                4,
                "Helmet",
                f"Rarity: RARE\nDay0 ES Helm\n{bases['es_helm']}\nImplicits: 0\n"
                "+150 to maximum Energy Shield\n80% increased Energy Shield\n"
                "+80 to maximum Life\n60% increased Critical Hit Chance\n"
                "+30% to Fire Resistance\n+30% to Cold Resistance",
            ),
            (
                5,
                "Gloves",
                f"Rarity: RARE\nDay0 ES Gloves\n{bases['es_gloves']}\nImplicits: 0\n"
                "+100 to maximum Energy Shield\n80% increased Energy Shield\n"
                "+70 to maximum Life\n+30% to Critical Damage Bonus\n"
                "+30% to Lightning Resistance",
            ),
            (
                6,
                "Boots",
                f"Rarity: RARE\nDay0 ES Boots\n{bases['es_boots']}\nImplicits: 0\n"
                "+100 to maximum Energy Shield\n80% increased Energy Shield\n"
                "+70 to maximum Life\n30% increased Movement Speed\n"
                "+30% to all Elemental Resistances",
            ),
            (
                7,
                "Amulet",
                f"Rarity: RARE\nDay0 Amulet\n{bases['amulet']}\nImplicits: 0\n"
                "+2 to Level of all Spell Skills\n+100 to maximum Life\n"
                "+80 to maximum Mana\n+35% to Critical Damage Bonus\n"
                "60% increased Critical Hit Chance\n+30% to all Elemental Resistances",
            ),
            (
                8,
                "Ring 1",
                f"Rarity: RARE\nDay0 Ring1\n{bases['ring']}\nImplicits: 0\n"
                "+80 to maximum Life\n+100 to maximum Mana\n15% increased Cast Speed\n"
                "+35% to all Elemental Resistances",
            ),
            (
                9,
                "Ring 2",
                f"Rarity: RARE\nDay0 Ring2\n{bases['ring']}\nImplicits: 0\n"
                "+80 to maximum Life\n+100 to maximum Mana\n15% increased Cast Speed\n"
                "+30% to Chaos Resistance\n+30% to all Elemental Resistances",
            ),
            (
                10,
                "Belt",
                f"Rarity: RARE\nDay0 Belt\n{bases['belt']}\nImplicits: 0\n"
                "+120 to maximum Life\n+100 to maximum Mana\n"
                "+35% to all Elemental Resistances\n+25% to Chaos Resistance",
            ),
        ]
        return skill, items, False

    if template == "attack_eva_crit":
        skill = skill_override or ("Ice Shot" if use_bow else "Ice Strike")
        weapon_base = bases["bow"] if use_bow else bases["warstaff"]
        items = [
            (
                1,
                "Weapon 1",
                f"Rarity: RARE\nDay0 Weapon\n{weapon_base}\nImplicits: 0\n"
                "Adds 45 to 85 Physical Damage\n140% increased Physical Damage\n"
                "+350 to Accuracy Rating\n+3% to Critical Hit Chance\n"
                "+35% to Critical Damage Bonus\n20% increased Attack Speed",
            ),
            (
                2,
                "Body Armour",
                f"Rarity: RARE\nDay0 EvaES Chest\n{bases['eva_es_chest']}\nImplicits: 0\n"
                "+200 to Evasion Rating\n+120 to maximum Energy Shield\n"
                "90% increased Evasion and Energy Shield\n+100 to maximum Life\n"
                "+35% to all Elemental Resistances",
            ),
            (
                3,
                "Helmet",
                f"Rarity: RARE\nDay0 EvaES Helm\n{bases['eva_es_helm']}\nImplicits: 0\n"
                "+150 to Evasion Rating\n+90 to maximum Energy Shield\n"
                "80% increased Evasion and Energy Shield\n+80 to maximum Life\n"
                "+250 to Accuracy Rating\n+30% to Fire Resistance\n+30% to Cold Resistance",
            ),
            (
                4,
                "Gloves",
                f"Rarity: RARE\nDay0 EvaES Gloves\n{bases['eva_es_gloves']}\nImplicits: 0\n"
                "Adds 12 to 24 Physical Damage to Attacks\n14% increased Attack Speed\n"
                "+200 to Accuracy Rating\n+80 to maximum Life\n"
                "+100 to Evasion Rating\n+30% to Lightning Resistance",
            ),
            (
                5,
                "Boots",
                f"Rarity: RARE\nDay0 EvaES Boots\n{bases['eva_es_boots']}\nImplicits: 0\n"
                "+150 to Evasion Rating\n+80 to maximum Energy Shield\n"
                "+80 to maximum Life\n30% increased Movement Speed\n"
                "+30% to all Elemental Resistances",
            ),
            (
                6,
                "Amulet",
                f"Rarity: RARE\nDay0 Attack Amulet\n{bases['amulet']}\nImplicits: 0\n"
                "+2 to Level of all Projectile Skills\n+2 to Level of all Melee Skills\n"
                "+100 to maximum Life\n+35% to Critical Damage Bonus\n"
                "60% increased Critical Hit Chance\n+30% to all Elemental Resistances",
            ),
            (
                7,
                "Ring 1",
                f"Rarity: RARE\nDay0 Attack Ring1\n{bases['ring']}\nImplicits: 0\n"
                "Adds 10 to 20 Physical Damage to Attacks\n+250 to Accuracy Rating\n"
                "+80 to maximum Life\n+35% to all Elemental Resistances",
            ),
            (
                8,
                "Ring 2",
                f"Rarity: RARE\nDay0 Attack Ring2\n{bases['ring']}\nImplicits: 0\n"
                "Adds 10 to 20 Physical Damage to Attacks\n+80 to maximum Life\n"
                "+30% to Chaos Resistance\n+30% to all Elemental Resistances",
            ),
            (
                9,
                "Belt",
                f"Rarity: RARE\nDay0 Attack Belt\n{bases['belt']}\nImplicits: 0\n"
                "+120 to maximum Life\n+35% to all Elemental Resistances\n"
                "+25% to Chaos Resistance",
            ),
        ]
        return skill, items, True

    # melee_armour_block
    skill = skill_override or "Earthshatter"
    chest_txt = (
        f"Rarity: NORMAL\n{bases['arm_chest']}\nImplicits: 0"
        if normal_body_armour
        else f"Rarity: RARE\nDay0 Armour Chest\n{bases['arm_chest']}\nImplicits: 0\n"
        "+450 to Armour\n100% increased Armour\n+130 to maximum Life\n"
        "+35% to all Elemental Resistances"
    )
    items = [
        (
            1,
            "Weapon 1",
            f"Rarity: RARE\nDay0 Mace\n{bases['mace1h']}\nImplicits: 0\n"
            "Adds 40 to 75 Physical Damage\n140% increased Physical Damage\n"
            "+250 to Accuracy Rating\n+25% to Critical Damage Bonus\n"
            "18% increased Attack Speed",
        ),
        (
            2,
            "Weapon 2",
            f"Rarity: RARE\nDay0 Shield\n{bases['shield']}\nImplicits: 0\n"
            "+200 to Armour\n90% increased Armour\n+12% to Block Chance\n"
            "+110 to maximum Life\n+35% to all Elemental Resistances",
        ),
        (3, "Body Armour", chest_txt),
        (
            4,
            "Helmet",
            f"Rarity: RARE\nDay0 Armour Helm\n{bases['arm_helm']}\nImplicits: 0\n"
            "+250 to Armour\n80% increased Armour\n+100 to maximum Life\n"
            "+35% to Fire Resistance\n+35% to Cold Resistance",
        ),
        (
            5,
            "Gloves",
            f"Rarity: RARE\nDay0 Armour Gloves\n{bases['arm_gloves']}\nImplicits: 0\n"
            "Adds 12 to 24 Physical Damage to Attacks\n14% increased Attack Speed\n"
            "+200 to Accuracy Rating\n+90 to maximum Life\n+35% to Lightning Resistance",
        ),
        (
            6,
            "Boots",
            f"Rarity: RARE\nDay0 Armour Boots\n{bases['arm_boots']}\nImplicits: 0\n"
            "+220 to Armour\n80% increased Armour\n+90 to maximum Life\n"
            "30% increased Movement Speed\n+35% to all Elemental Resistances",
        ),
        (
            7,
            "Amulet",
            f"Rarity: RARE\nDay0 Melee Amulet\n{bases['amulet']}\nImplicits: 0\n"
            "+2 to Level of all Melee Skills\n+120 to maximum Life\n"
            "+30% to Armour\n120% increased Block Chance\n+35% to all Elemental Resistances",
        ),
        (
            8,
            "Ring 1",
            f"Rarity: RARE\nDay0 Melee Ring1\n{bases['ring']}\nImplicits: 0\n"
            "Adds 10 to 20 Physical Damage to Attacks\n+90 to maximum Life\n"
            "+35% to all Elemental Resistances",
        ),
        (
            9,
            "Ring 2",
            f"Rarity: RARE\nDay0 Melee Ring2\n{bases['ring']}\nImplicits: 0\n"
            "Adds 10 to 20 Physical Damage to Attacks\n+90 to maximum Life\n"
            "+30% to Chaos Resistance\n+35% to all Elemental Resistances",
        ),
        (
            10,
            "Belt",
            f"Rarity: RARE\nDay0 Melee Belt\n{bases['belt']}\nImplicits: 0\n"
            "+140 to maximum Life\n+35% to all Elemental Resistances\n"
            "+25% to Chaos Resistance",
        ),
    ]
    return skill, items, False


def _all_shortest_notable_paths(
    tree_or_data: PassiveTree | Mapping[str, Any],
    ascendancy_name: str,
    *,
    max_paths: int = 6,
) -> dict[str, list[list[int]]]:
    """Delegate shortest-path enumeration for an ascendancy to unified `PassiveTree`."""
    tree = (
        tree_or_data
        if isinstance(tree_or_data, PassiveTree)
        else PassiveTree.from_raw_dict(tree_or_data)
    )
    return tree.all_shortest_paths(ascendancy_name, max_paths=max_paths)


def _build_probe_xml(
    *,
    tree_version: str,
    class_name: str,
    ascendancy_name: str,
    class_id: int,
    class_internal_id: int,
    ascend_class_id: int,
    ascend_internal_id: str,
    node_ids: list[int],
    skill_name: str,
    items: list[tuple[int, str, str]],
    enable_rune_slots: bool = False,
) -> str:
    nodes_attr = ",".join(str(n) for n in dict.fromkeys(node_ids))
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<PathOfBuilding2>",
        f'  <Build level="90" targetVersion="0_1" className={xml_quoteattr(class_name)} '
        f"ascendClassName={xml_quoteattr(ascendancy_name)} mainSocketGroup=\"1\" "
        'characterLevelAutoMode="false"/>',
        '  <Tree activeSpec="1">',
        f'    <Spec treeVersion={xml_quoteattr(tree_version)} classId="{class_id}" '
        f'ascendClassId="{ascend_class_id}" classInternalId="{class_internal_id}" '
        f'ascendancyInternalId={xml_quoteattr(ascend_internal_id)} nodes="{nodes_attr}"/>',
        "  </Tree>",
        '  <Items activeItemSet="1">',
    ]
    for iid, _slot, raw_txt in items:
        lines.append(f'    <Item id="{iid}">\n{xml_escape(raw_txt)}\n    </Item>')
    lines.append('    <ItemSet id="1" title="Default">')
    for iid, slot_name, _raw in items:
        lines.append(f'      <Slot name={xml_quoteattr(slot_name)} itemId="{iid}"/>')
    if enable_rune_slots:
        for rs in (
            "Helmet Rune #1",
            "Body Armour Rune #1",
            "Body Armour Rune #2",
            "Gloves Rune #1",
            "Boots Rune #1",
        ):
            lines.append(f'      <RuneSlot runeName="Greater Body Rune" slotName="{rs}"/>')
    lines.append("    </ItemSet>")
    lines.append("  </Items>")
    lines.append("  <Skills activeSkillSet=\"1\">")
    lines.append('    <SkillSet id="1">')
    lines.append('      <Skill enabled="true" includeInFullDPS="true">')
    gem_attr = xml_quoteattr(skill_name)
    lines.append(f'        <Gem nameSpec={gem_attr} level="20" quality="20" enabled="true"/>')
    lines.append("      </Skill>")
    lines.append("    </SkillSet>")
    lines.append("  </Skills>")
    lines.append('  <Config activeConfigSet="1">')
    lines.append('    <ConfigSet id="1">')
    lines.append('      <Input name="enemyIsBoss" string="Pinnacle"/>')
    lines.append("    </ConfigSet>")
    lines.append("  </Config>")
    lines.append("</PathOfBuilding2>")
    return "\n".join(lines)


def _auto_select_templates(
    detail: AscendancyDetail,
) -> list[tuple[TemplateKind, bool, bool, str | None]]:
    """Select matching geared probe template(s) purely from class stats & notable text.

    Returns list of (template_kind, use_bow, normal_body_armour, skill_override).
    """
    all_text = " ".join(
        s
        for n in detail.notables
        for s in [*n.stats, *(os for o in n.choice_options for os in o.stats)]
    ).lower()

    has_normal_chest = "normal body armour" in all_text
    has_alt_q = (
        "gem quality grants" in all_text
        or "secondary quality" in all_text
        or "alternate quality" in all_text
    )
    has_bow_proj = bool(re.search(r"\b(?:bow|projectile|projectiles|crossbow|bolt)\b", all_text))
    has_spell = bool(
        re.search(r"\b(?:spell|mana|energy shield|arcane surge|elemental)\b", all_text)
    )
    has_block_arm = bool(
        re.search(r"\b(?:block|armour|slam|warcry|totem|heavy stun|mace)\b", all_text)
    )

    # Attribute-driven primary template (version-agnostic: works for any class!)
    if has_alt_q:
        return [("caster_es_crit", False, False, "Arc")]
    if detail.base_int >= detail.base_str and detail.base_int >= detail.base_dex:
        if detail.base_dex >= detail.base_int:
            return [("attack_eva_crit", False, False, None)]
        return [("caster_es_crit", False, False, None)]
    if detail.base_str > detail.base_dex and detail.base_str >= detail.base_int:
        return [("melee_armour_block", False, has_normal_chest, None)]
    if has_block_arm and not has_bow_proj and not has_spell:
        return [("melee_armour_block", False, has_normal_chest, None)]
    return [("attack_eva_crit", has_bow_proj, False, None)]


def _safe_ratio(num: float, den: float) -> float:
    return round(num / den, 3) if den > 1e-6 else 1.0


def probe_ascendancy_day0(
    ascendancy_name: str,
    *,
    template_override: TemplateKind | Literal["auto"] = "auto",
    meta_service: MetaService | None = None,
    build_service: BuildService | None = None,
    tree: PassiveTree | None = None,
    tree_data: Mapping[str, Any] | None = None,
    bases: Mapping[str, str] | None = None,
    tree_version: str | None = None,
    slot: str = "_day0_probe",
) -> AscendancyTemplateProbe:
    """Run geared L90 per-notable + exact branch-and-bound 8-pt PoB2 probes for one ascendancy."""
    ms = meta_service or MetaService()
    bs = build_service or BuildService()
    if tree is not None:
        active_tree = tree
    elif tree_data is not None:
        active_tree = PassiveTree.from_raw_dict(
            tree_data, tree_version=tree_version or discover_latest_tree_version()
        )
    else:
        active_tree = ms.get_tree()
    ver = tree_version or active_tree.tree_version
    live_bases = bases if bases is not None else _pick_live_bases()

    insp = ms.inspect_ascendancy(ascendancy_name, blind=True)
    detail = insp.primary
    if detail is None:
        raise ValueError(f"Unknown ascendancy: {ascendancy_name!r}")

    synergy = analyze_ascendancy_synergies(detail)
    tags_by_notable = {nt.notable_name: nt.tags for nt in synergy.notable_tags}

    auto_choices = _auto_select_templates(detail)
    tpl_kind, use_bow, normal_chest, skill_ovr = auto_choices[0]
    if template_override != "auto":
        tpl_kind = template_override
        joined_stats = " ".join(s for n in detail.notables for s in n.stats).lower()
        has_alt = "gem quality grants" in joined_stats or "secondary quality" in joined_stats
        skill_ovr = "Arc" if (tpl_kind == "caster_es_crit" and has_alt) else None

    asc_info = active_tree.get_ascendancy(detail.name)
    if asc_info is None:
        raise ValueError(f"Ascendancy {detail.name!r} not found in PassiveTree {ver}")

    cls_idx = asc_info.class_index
    cls_internal = asc_info.class_internal_id
    asc_idx = asc_info.ascendancy_id
    asc_internal = asc_info.internal_id or ""
    start_skill = asc_info.start_node_id or 0
    free_entry_skills = set(asc_info.free_entry_node_ids)
    choice_opts: dict[str, list[tuple[str, int]]] = {
        nm: [(opt.name, opt.node_id) for opt in opts]
        for nm, opts in asc_info.choice_options_by_notable.items()
    }
    alt_notable_paths = active_tree.all_shortest_paths(detail.name)
    small_nodes = active_tree.connected_small_nodes(detail.class_name, count=60)
    skill_name, base_items, _ = _template_items_and_skill(
        tpl_kind,
        live_bases,
        use_bow=use_bow,
        normal_body_armour=normal_chest,
        skill_override=skill_ovr,
    )

    # Detect unlock-aware item/socket adaptations purely from notable stat text
    notable_text_map = {
        n.name: " ".join(
            [*n.stats, *(os for o in n.choice_options for os in o.stats)]
        ).lower()
        for n in detail.notables
    }

    def _adapt_items_for_names(active_names: list[str]) -> tuple[list[tuple[int, str, str]], bool]:
        joined = " ".join(notable_text_map.get(nm, "") for nm in active_names)
        runes_on = bool(
            re.search(r"additional\s+rune(?:-only)?\s+sockets?|tattoo\s+runes?", joined)
        )
        items_out = list(base_items)
        # Equip identical 3rd Ring ONLY when an extra Ring Slot notable is allocated
        if re.search(r"(?:additional|extra)\s+ring\s+slot", joined):
            ring_item = next((it for it in items_out if it[1] == "Ring 1"), None)
            if ring_item is not None:
                next_id = max(it[0] for it in items_out) + 1
                items_out.append((next_id, "Ring 3", ring_item[2]))
        # Swap Weapon 1 from Wand to 2H Staff (keeping Focus) when Staff+Focus notable is allocated
        if "staff" in joined and "focus" in joined and tpl_kind == "caster_es_crit":
            staff_txt = (
                f"Rarity: RARE\nDay0 2H Staff\n{live_bases['staff']}\nImplicits: 0\n"
                "+5 to Level of all Spell Skills\n120% increased Spell Damage\n"
                "30% increased Cast Speed\n120% increased Critical Hit Chance for Spells\n"
                "+55% to Critical Damage Bonus"
            )
            items_out = [
                (it[0], it[1], staff_txt) if it[1] == "Weapon 1" else it
                for it in items_out
            ]
        return items_out, runes_on

    def eval_nodes(
        asc_node_ids: list[int],
        asc_name: str,
        a_id: int,
        a_int: str,
        active_names: list[str] | None = None,
    ) -> BuildStats:
        eff_items, runes_on = _adapt_items_for_names(active_names or [])
        xml = _build_probe_xml(
            tree_version=ver,
            class_name=detail.class_name,
            ascendancy_name=asc_name,
            class_id=cls_idx,
            class_internal_id=cls_internal,
            ascend_class_id=a_id,
            ascend_internal_id=a_int,
            node_ids=small_nodes + asc_node_ids,
            skill_name=skill_name,
            items=eff_items,
            enable_rune_slots=runes_on,
        )
        return bs.load_build(xml, slot=slot)

    # 1. Unascended class baseline (same gear + 60 small tree nodes, NO unlocked slots/runes)
    base_st = eval_nodes([], "None", 0, "", [])

    # 2. Per-notable marginal probe (all shortest connected paths from PassiveTree)
    deltas: list[NotableProbeDelta] = []
    best_opt_choice: dict[str, tuple[str | None, int | None, set[int]]] = {}
    inflation_warnings: list[str] = []

    for n in detail.notables:
        cand_paths = alt_notable_paths.get(n.name) or []
        if not cand_paths:
            continue
        path = cand_paths[0]
        paid_in_path = [x for x in path if x != start_skill and x not in free_entry_skills]
        pts = 0 if n.is_free_entry else max(1, len(paid_in_path))
        opts = choice_opts.get(n.name) or []
        chosen_opt_name: str | None = None
        chosen_opt_sk: int | None = None
        best_st: BuildStats | None = None
        best_path_nodes: set[int] = set(path)
        active_nms = [*n.prereq_notables, n.name]

        def _score(st_val: BuildStats) -> float:
            return _safe_ratio(st_val.effective_dps, base_st.effective_dps) + 0.5 * _safe_ratio(
                st_val.total_ehp, base_st.total_ehp
            )

        if opts:
            # Test each shortest bridge path x choice option and keep highest combined score
            for p_cand in cand_paths:
                for opt_nm, opt_sk in opts:
                    cand_nodes = [*p_cand, opt_sk]
                    st = eval_nodes(cand_nodes, detail.name, asc_idx, asc_internal, active_nms)
                    if best_st is None or _score(st) > _score(best_st):
                        best_st = st
                        chosen_opt_name = opt_nm
                        chosen_opt_sk = opt_sk
                        best_path_nodes = set(p_cand)
        else:
            for p_cand in cand_paths:
                st = eval_nodes(p_cand, detail.name, asc_idx, asc_internal, active_nms)
                if best_st is None or _score(st) > _score(best_st):
                    best_st = st
                    best_path_nodes = set(p_cand)

        assert best_st is not None
        best_opt_choice[n.name] = (chosen_opt_name, chosen_opt_sk, best_path_nodes)
        dps_m = _safe_ratio(best_st.effective_dps, base_st.effective_dps)
        ehp_m = _safe_ratio(best_st.total_ehp, base_st.total_ehp)
        pm_m = _safe_ratio(best_st.phys_max_hit, base_st.phys_max_hit)
        fm_m = _safe_ratio(best_st.fire_max_hit, base_st.fire_max_hit)

        infl_warn: str | None = None
        if dps_m >= 2.2:
            infl_warn = (
                f"STATIC_STACK_INFLATION ({dps_m:.2f}x from 1 notable — PoB2 likely "
                "assumed max theoretical floor-remnant/temporary stacks; dewater uptime!)"
            )
            inflation_warnings.append(f"{n.name}: {infl_warn}")

        raw_tags = tags_by_notable.get(n.name, [])
        unmodeled = (
            [t for t in raw_tags if t in _UNMODELED_STRUCTURAL_TAGS]
            if (dps_m < 1.03 and ehp_m < 1.03 and pm_m < 1.03 and fm_m < 1.03)
            else []
        )
        deltas.append(
            NotableProbeDelta(
                notable_name=n.name,
                choice_option=chosen_opt_name,
                min_points=pts,
                dps_mult=dps_m,
                ehp_mult=ehp_m,
                phys_max_mult=pm_m,
                fire_max_mult=fm_m,
                crit_chance=round(best_st.crit_chance, 1),
                crit_multiplier=round(best_st.crit_multiplier, 2),
                block_chance=round(best_st.block_chance, 1),
                spirit_total=best_st.spirit_total,
                mana_cost=round(best_st.mana_cost, 1),
                unmodeled_tags=unmodeled,
                inflation_warning=infl_warn,
            )
        )

    # 3. Exact branch-and-bound legal <=8-pt joint Offensive & Defensive combos via PassiveTree
    def build_optimal_combo(metric: Literal["dps", "ehp"]) -> ComboProbeResult:
        # Log-multiplicative per-notable score (dampening inflated single-notable stacks)
        scores: dict[str, float] = {}
        for d in deltas:
            raw_m = (
                (min(d.dps_mult, 1.55) if d.inflation_warning else d.dps_mult)
                if metric == "dps"
                else max(d.ehp_mult, d.fire_max_mult, d.phys_max_mult)
            )
            scores[d.notable_name] = max(0.0, math.log(max(raw_m, 1.0))) + 1e-4

        legal_paths = active_tree.enumerate_legal_ascendancy_paths(
            detail.name,
            max_points=8,
            notable_scores=scores,
            top_k=6,
            require_maximal=True,
        )
        if not legal_paths:
            chosen_node_ids = sorted({start_skill, *free_entry_skills})
            raw_names: list[str] = []
            pts_spent = 0
        else:
            # Among tied top-scoring paths (e.g. parallel entry bridges), prefer nodes matching
            # the per-notable probe's winning bridge paths.
            best_score = legal_paths[0].score
            tied_top = [p for p in legal_paths if abs(p.score - best_score) <= 1e-6]
            best_path = max(
                tied_top,
                key=lambda p: (
                    sum(
                        len(set(p.node_ids) & best_opt_choice[nm][2])
                        for nm in p.notable_names
                        if nm in best_opt_choice
                    ),
                    len(p.notable_names),
                    -p.points_spent,
                ),
            )
            raw_names = list(best_path.notable_names)
            node_set = set(best_path.node_ids)
            for nm in raw_names:
                opt_entry = best_opt_choice.get(nm)
                if opt_entry is not None and opt_entry[1] is not None:
                    node_set.add(opt_entry[1])
            chosen_node_ids = sorted(node_set)
            pts_spent = best_path.points_spent

        chosen_names = [
            f"{nm} [{best_opt_choice[nm][0]}]"
            if (nm in best_opt_choice and best_opt_choice[nm][0])
            else nm
            for nm in raw_names
        ]
        st = eval_nodes(chosen_node_ids, detail.name, asc_idx, asc_internal, raw_names)
        return ComboProbeResult(
            label=f"best_8pt_{metric}",
            notables=chosen_names,
            points_spent=pts_spent,
            effective_dps=round(st.effective_dps, 1),
            dps_mult=_safe_ratio(st.effective_dps, base_st.effective_dps),
            total_ehp=round(st.total_ehp, 1),
            ehp_mult=_safe_ratio(st.total_ehp, base_st.total_ehp),
            phys_max_hit=round(st.phys_max_hit, 1),
            phys_max_mult=_safe_ratio(st.phys_max_hit, base_st.phys_max_hit),
            fire_max_hit=round(st.fire_max_hit, 1),
            fire_max_mult=_safe_ratio(st.fire_max_hit, base_st.fire_max_hit),
            chaos_max_hit=round(st.chaos_max_hit, 1),
            crit_chance=round(st.crit_chance, 1),
            crit_multiplier=round(st.crit_multiplier, 2),
            block_chance=round(st.block_chance, 1),
            spirit_total=st.spirit_total,
            mana_cost=round(st.mana_cost, 1),
        )

    best_dps = build_optimal_combo("dps") if deltas else None
    best_ehp = build_optimal_combo("ehp") if deltas else None

    # 4. Structured HC Tail-Risk Vector (purely from notable + small passive text + PoB2 EHP)
    small_passive_text = " ".join(s.lower() for sp in detail.small_passives for s in sp.stats)
    full_asc_text = " ".join([*notable_text_map.values(), small_passive_text])
    hc_vec = HcTailRiskVector(
        best_ehp_mult=best_ehp.ehp_mult if best_ehp else 1.0,
        best_phys_max_mult=best_ehp.phys_max_mult if best_ehp else 1.0,
        best_fire_max_mult=best_ehp.fire_max_mult if best_ehp else 1.0,
        crit_immune_available=bool(
            re.search(
                r"no\s+extra\s+damage\s+from\s+critical|no\s+critical\s+damage\s+bonus",
                full_asc_text,
            )
        ),
        bleed_poison_es_safe=bool(
            re.search(r"cannot\s+change\s+while\s+you\s+have\s+energy\s+shield", full_asc_text)
        ),
        dot_reduction_available=bool(
            re.search(
                r"take\s+\d+%\s+less\s+damage\b|unaffected\s+by\s+damaging\s+ailments",
                full_asc_text,
            )
        ),
        slow_immune_available=bool(re.search(r"unaffected\s+by\s+slows", full_asc_text)),
        unlucky_enemy_hits_available=bool(
            re.search(
                r"damage\s+of\s+enemies.*unlucky|critical\s+hit\s+chance.*unlucky",
                full_asc_text,
            )
        ),
        negative_passive_tax=bool(
            re.search(
                r"-\d+%\s+to\s+all\s+elemental\s+resistances|\d+%\s+reduced\s+spirit",
                small_passive_text,
            )
        ),
        zero_spirit_tax=bool(re.search(r"you\s+have\s+no\s+spirit", full_asc_text)),
        normal_chest_lock=("normal body armour" in full_asc_text),
        mana_sustainable=bool(base_st.mana_sustainable),
    )

    return AscendancyTemplateProbe(
        ascendancy_name=detail.name,
        class_name=detail.class_name,
        template=tpl_kind,
        skill_name=skill_name,
        baseline_dps=round(base_st.effective_dps, 1),
        baseline_ehp=round(base_st.total_ehp, 1),
        baseline_phys_max_hit=round(base_st.phys_max_hit, 1),
        baseline_fire_max_hit=round(base_st.fire_max_hit, 1),
        best_8pt_dps=best_dps,
        best_8pt_ehp=best_ehp,
        hc_tail_risk=hc_vec,
        inflation_warnings=inflation_warnings,
        notable_deltas=deltas,
    )


def run_day0_probe_suite(
    ascendancies: list[str] | None = None,
    *,
    template_override: TemplateKind | Literal["auto"] = "auto",
) -> Day0ProbeSuiteReport:
    """Run geared L90 Day-0 PoB2 probes across all (or selected) ascendancies."""
    ms = MetaService()
    bs = BuildService()
    active_tree = ms.get_tree()
    ver = active_tree.tree_version
    bases = _pick_live_bases()
    targets = ascendancies or [s.name for s in ms.list_ascendancies(blind=True)]
    probes = [
        probe_ascendancy_day0(
            nm,
            template_override=template_override,
            meta_service=ms,
            build_service=bs,
            tree=active_tree,
            bases=bases,
            tree_version=ver,
        )
        for nm in targets
    ]
    return Day0ProbeSuiteReport(tree_version=ver, probes=probes)
