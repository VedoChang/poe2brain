# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from poe2brain.i18n.resolver import is_zh_language
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    ActiveSkillTelemetry,
    BuildStats,
    DewateredAudit,
    QuestRewardStatus,
    SkillPartTelemetry,
    SkillWeaponSetBinding,
    SpiritReservationEntry,
    StrippedPobFlag,
    UnmodeledMechanicWarning,
    VaalLimbAudit,
    WeaponSwapAudit,
)
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.cn import unverified_item_resistances
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks, _to_zh_locale
from poe2brain.pob.stats import _elemental_resistances, _spirit_reading, _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


_CONDITIONAL_PADDING_SUPPORTS: tuple[tuple[str, str], ...] = (
    (
        "rageforged",
        "Rageforged (怒火锤炼) consumes Rage per hit for conditional More damage — "
        "verify Rage generation sustains 100% uptime in Pinnacle fights.",
    ),
    (
        "minion pact",
        "Minion Pact (召唤契约) sacrifices Minion life for conditional More damage — "
        "verify disposable minions stay alive every cast/attack.",
    ),
    (
        "ambush",
        "Ambush only applies on Full-Life / opening hits and severely inflates sustained Boss DPS.",
    ),
    (
        "execute",
        "Execute only applies against Low-Life enemies — "
        "check true sustained DPS rather than execute-window tooltip.",
    ),
    (
        "hourglass",
        "Hourglass adds a long cooldown for burst More damage — check sustained rotation uptime.",
    ),
    (
        "exploit weakness",
        "Exploit Weakness requires consuming Broken Armour — "
        "verify reliable Armour Break application on bosses.",
    ),
    (
        "close combat",
        "Close Combat requires point-blank range for full More damage — "
        "account for boss movement downtime.",
    ),
)


def _detect_conditional_support_padding(
    skills_block: Mapping[str, Any] | None,
    sust_stats: BuildStats,
) -> list[str]:
    """Flag conditional burst/bait support gems and unsustainable attack/cast speed padding."""
    flags: list[str] = []
    if isinstance(skills_block, Mapping):
        groups = [
            g
            for g in (skills_block.get("socketGroups") or [])
            if isinstance(g, Mapping) and g.get("enabled", True)
        ]
        target_groups = [g for g in groups if g.get("isMainSkill")] or groups[:1]
        seen_keys: set[str] = set()
        for grp in target_groups:
            for gem in grp.get("gems") or []:
                if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                    continue
                if not gem.get("isSupport"):
                    continue
                raw_name = str(gem.get("name") or "").strip()
                low = raw_name.lower()
                for prefix, note in _CONDITIONAL_PADDING_SUPPORTS:
                    if low.startswith(prefix) and prefix not in seen_keys:
                        seen_keys.add(prefix)
                        flags.append(f"Conditional support padding ({raw_name}): {note}")
                        break

    if (
        sust_stats.attack_cast_speed >= 8.0
        and sust_stats.mana_per_second_cost > 0
        and not sust_stats.mana_sustainable
    ):
        flags.append(
            f"Inflated attack/cast speed ({sust_stats.attack_cast_speed:.2f}/s) exceeds "
            f"sustainable mana recovery ({sust_stats.mana_regen:.0f}/s vs "
            f"{sust_stats.mana_per_second_cost:.0f}/s cost) — "
            "sheet DPS may be padded by unplayable APS/CPS."
        )
    return flags


_UNMODELED_SKILL_RULES: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    (
        "unmodeled_tempest_bell",
        ("tempest bell",),
        "high",
        "PoB2 does not simulate Tempest Bell combo shockwave pulses or multi-ailment resonance; "
        "actual boss burst DPS substantially exceeds single-strike sheet DPS.",
    ),
    (
        "unmodeled_meta_trigger_energy",
        (
            "cast on critical",
            "cast on shock",
            "cast on freeze",
            "cast on ignite",
            "cast on minion death",
            "cast on melee kill",
            "cast on melee stun",
            "barrier invocation",
            "elemental invocation",
            "reaper's invocation",
        ),
        "high",
        "PoB2 does not dynamically simulate Meta Energy gain rate vs trigger cooldowns; "
        "verify trigger frequency and mana sustain separately from sheet DPS.",
    ),
    (
        "unmodeled_infernal_cry_empower",
        ("infernal cry",),
        "medium",
        "PoB2 does not fully model Infernal Cry exerted combustion explosions or warcry "
        "cadence uptime across multi-skill rotations.",
    ),
    (
        "unmodeled_glory_accumulation",
        ("hammer of the gods", "ancestral cry", "spear of solaris"),
        "medium",
        "PoB2 does not simulate combat Glory accumulation rate or Glory-gated skill cadence; "
        "treat average DPS as a single-cast snapshot rather than sustained boss uptime.",
    ),
    (
        "unmodeled_fists_of_stone_combo",
        ("fists of stone", "hollow palm"),
        "medium",
        "PoB2 only models static single-skill hit stats for unarmed/Stonefist setups and "
        "underweights multi-skill combo/Bell/Wave interactions.",
    ),
)


def _detect_unmodeled_poe2_mechanics(
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
    *,
    has_headhunter: bool = False,
) -> list[UnmodeledMechanicWarning]:
    """Flag PoE2 0.5.5 skills/items with known PoB2 simulation gaps."""
    observed: list[str] = []
    if sust_stats.main_skill:
        observed.append(sust_stats.main_skill)
    observed.extend(sust_stats.active_skills)
    observed.extend(sust_stats.keystones)
    observed.extend(sust_stats.ascendancy_notables)
    if isinstance(skills_block, Mapping):
        for grp in skills_block.get("socketGroups") or []:
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            for key in ("label", "mainActiveSkill", "sourceItemName"):
                val = str(grp.get(key) or "").strip()
                if val:
                    observed.append(val)
            for gem in grp.get("gems") or []:
                if isinstance(gem, Mapping) and gem.get("enabled", True):
                    gname = str(gem.get("name") or "").strip()
                    if gname:
                        observed.append(gname)

    out: list[UnmodeledMechanicWarning] = []
    seen_codes: set[str] = set()
    for code, needles, severity, reason in _UNMODELED_SKILL_RULES:
        for label in observed:
            low = label.lower()
            if any(nd in low for nd in needles):
                if code not in seen_codes:
                    seen_codes.add(code)
                    out.append(
                        UnmodeledMechanicWarning(
                            code=code,
                            skill_or_item=label,
                            severity=severity,  # type: ignore[arg-type]
                            reason=reason,
                        )
                    )
                break
    if has_headhunter and "unmodeled_headhunter_buffs" not in seen_codes:
        out.append(
            UnmodeledMechanicWarning(
                code="unmodeled_headhunter_buffs",
                skill_or_item="Headhunter",
                severity="info",
                reason=(
                    "PoB2 cannot simulate dynamic rare-monster stolen modifiers; "
                    "mapping DPS/speed/EHP will far exceed static boss sheet stats."
                ),
            )
        )
    return out


@lru_cache(maxsize=1)
def _load_lineage_support_index() -> tuple[dict[str, str], dict[str, str]]:
    """Return `(by_id_lower -> canonical_name, by_name_lower -> canonical_name)` for SQLite
    Lineage Support gems (`max_copies_per_char = 1`).
    """
    by_id: dict[str, str] = {}
    by_name: dict[str, str] = {}
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT id, name FROM gems "
            "WHERE max_copies_per_char = 1 OR gem_kind = 'lineage_support'"
        )
    for row in rows:
        canonical = str(row["name"] or "").strip()
        if not canonical:
            continue
        gid = str(row["id"] or "").strip().lower()
        if gid:
            by_id[gid] = canonical
        by_name[canonical.lower()] = canonical
    return by_id, by_name


def _detect_duplicate_lineage_supports(
    skills_block: Mapping[str, Any] | None,
) -> list[tuple[str, list[str]]]:
    """Detect PoE2 Lineage Support gems (`max_copies_per_char = 1`) equipped more than once."""
    if not isinstance(skills_block, Mapping):
        return []
    by_id, by_name = _load_lineage_support_index()
    occurrences: dict[str, list[str]] = {}
    for grp in skills_block.get("socketGroups") or []:
        if not isinstance(grp, Mapping) or not grp.get("enabled", True):
            continue
        g_idx = grp.get("index")
        grp_label = str(grp.get("mainActiveSkillName") or "").strip()
        if not grp_label:
            for g in grp.get("gems") or []:
                if isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport"):
                    grp_label = str(g.get("name") or g.get("nameSpec") or "").strip()
                    if grp_label:
                        break
        if not grp_label:
            grp_label = str(grp.get("label") or f"Group #{g_idx or '?'}").strip()
        loc_tag = f"#{g_idx} {grp_label}" if g_idx is not None else grp_label

        for gem in grp.get("gems") or []:
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            canonical: str | None = None
            for id_key in ("gemId", "gameId", "skillId"):
                raw_id = str(gem.get(id_key) or "").strip().lower()
                if raw_id and raw_id in by_id:
                    canonical = by_id[raw_id]
                    break
            if canonical is None:
                for nm_key in ("name", "nameSpec"):
                    raw_nm = str(gem.get(nm_key) or "").strip().lower()
                    if raw_nm and raw_nm in by_name:
                        canonical = by_name[raw_nm]
                        break
            if canonical is None and gem.get("isLineage"):
                raw_nm = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if raw_nm:
                    canonical = raw_nm
            if canonical is not None:
                occurrences.setdefault(canonical, []).append(loc_tag)

    return [
        (name, locs)
        for name, locs in sorted(occurrences.items())
        if len(locs) >= 2
    ]


_BONDED_LINE_RE = re.compile(
    r"^\s*(?:\{[^}]+\}\s*)*(?:\[[^\]]*\|)?(?:bonded|羁绊|绑定)(?:\])?\s*[:：]",
    re.IGNORECASE,
)

_CHARM_SLOT_RE = re.compile(r"^charm\s*[123]$", re.IGNORECASE)

_UNIQUE_CHARM_NAMES: frozenset[str] = frozenset(
    {
        "arakaali's gift",
        "beira's anguish",
        "the black cat",
        "breath of the mountains",
        "the fall of the axe",
        "for utopia",
        "forsaken bangle",
        "nascent hope",
        "ngamahu's chosen",
        "rite of passage",
        "sanguis heroum",
        "valako's roar",
    }
)

_CHARM_PRESERVE_RE = re.compile(
    r"(?:"
    r"charges?\s+per\s+second|"
    r"gain\s+(?:a\s+|\d+\s+)?charge|"
    r"charges?\s+gained|"
    r"charges?\s+(?:used|per\s+use)|"
    r"(?:power|frenzy|endurance)\s+charge|"
    r"\brage\b|\bonslaught\b|consecrated\s+ground|ignited\s+ground|"
    r"possessed\s+by|unlucky|recouped|energy\s+shield\s+recharge|"
    r"defend\s+with|rarity\s+of\s+items|rare\s+or\s+unique\s+enemy|"
    r"充能|暴击球|狂怒球|耐力球|能量球|怒火|猛攻|奉献地面|点燃地面|附身|不幸|护盾充能|稀有度|稀有或传奇"
    r")",
    re.IGNORECASE,
)

_MUNDANE_CHARM_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Generic EN ailment/defensive triggers on ordinary charms
    re.compile(
        r"^used\s+when\s+you\s+(?:become|start|are\s+affected\s+by)\s+"
        r"(?:a\s+)?(?:frozen|bleeding|poisoned|ignited|shocked|stunned|cursed|slow|chilled|maimed|hindered|blinded)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^used\s+when\s+you\s+take\s+(?:fire|cold|lightning|chaos|elemental|physical)\s+"
        r"damage\s+from\s+a\s+hit\b",
        re.IGNORECASE,
    ),
    # Generic EN Guard / ailment immunity / flat life-mana recovery affixes on charms
    re.compile(r"^(?:also\s+)?grants?\s+\+?\d+(?:\s*[-–]\s*\d+)?\s+guard\b", re.IGNORECASE),
    re.compile(
        r"^(?:you\s+are\s+)?immune\s+to\s+(?:freeze|bleeding|poison|ignite|shock|chill|curses?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^cannot\s+be\s+stunned\b", re.IGNORECASE),
    re.compile(r"^your\s+speed\s+is\s+unaffected\s+by\s+slows?\b", re.IGNORECASE),
    re.compile(
        r"^recover\s+\d+(?:\s*[-–]\s*\d+)?\s+(?:life|mana)\s+when\s+used\b",
        re.IGNORECASE,
    ),
    # Generic CJK defensive/ailment/Guard charm triggers & effects
    re.compile(
        r"^(?:当)?你(?:被|陷入|开始|受到)(?:冰冻|流血|中毒|点燃|感电|晕眩|眩晕|诅咒|减速|冰缓).*时使用"
    ),
    re.compile(r"^(?:当)?你受到(?:火焰|冰霜|闪电|混沌|元素|物理)(?:击中)?伤害时使用"),
    re.compile(r"^(?:额外|同时)?(?:获得|提供)\s*\+?\d+(?:\s*[-~]\s*\d+)?\s*(?:点)?(?:护卫|守卫|防卫)"),
    re.compile(r"^免疫(?:冰冻|流血|中毒|点燃|感电|冰缓|诅咒)"),
    re.compile(r"^无法被(?:晕眩|眩晕)"),
    re.compile(r"^使用时(?:恢复|回复)\s*\d+(?:\s*[-~]\s*\d+)?\s*(?:点)?(?:生命|魔力)"),
)


def _is_bonded_modifier_line(line: str) -> bool:
    return bool(_BONDED_LINE_RE.match(str(line or "")))


@lru_cache(maxsize=1)
def _load_bonded_augment_index() -> dict[str, str]:
    """Return `{augment_name_lower: augment_type}` for PoE2 augments carrying Bonded modifiers."""
    index: dict[str, str] = {}
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT name, augment_type FROM augments "
            "WHERE bonded_effects_json IS NOT NULL "
            "AND bonded_effects_json NOT IN ('', '{}', '[]')"
        )
    for row in rows:
        name = str(row["name"] or "").strip()
        if name:
            index[name.lower()] = str(row["augment_type"] or "").strip()
    return index


def _item_has_fox_idol(item: Mapping[str, Any]) -> bool:
    for rune in item.get("runes") or ():
        r_low = str(rune or "").strip().lower()
        if "fox idol" in r_low or "狐狸雕像" in r_low:
            return True
    for field in ("name", "title", "baseName"):
        v_low = str(item.get(field) or "").strip().lower()
        if "fox idol" in v_low or "狐狸雕像" in v_low:
            return True
    raw_low = str(item.get("raw") or "").lower()
    return (
        "idols socketed in this item gain the benefits of their bonded modifiers" in raw_low
        or "fox idol" in raw_low
        or "狐狸雕像" in raw_low
    )


def _has_shaman_bonded_unlock(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
) -> bool:
    """Return True when character-wide Bonded unlock (Shaman Wisdom of the Maji) is active."""
    alloc_asc: set[str] = {n.strip().lower() for n in sust_stats.ascendancy_notables if n}
    alloc_notables: set[str] = {n.strip().lower() for n in sust_stats.notables if n}
    if isinstance(tree_info, Mapping):
        for node in tree_info.get("ascendancyNodes") or ():
            if not isinstance(node, Mapping):
                continue
            nm = str(node.get("name") or "").strip().lower()
            if nm:
                alloc_asc.add(nm)
            for sd in node.get("stats") or ():
                if "gain the benefits of bonded modifiers" in str(sd).lower():
                    return True
    if "wisdom of the maji" in alloc_asc or "wisdom of the maji" in alloc_notables:
        return True
    asc_name = (sust_stats.ascendancy_name or "").strip().lower()
    return asc_name in ("shaman", "萨满") and not alloc_asc


def _detect_inactive_bonded_items(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    raw_unparsed: Sequence[Any],
) -> list[str]:
    """Return formatted item labels carrying inactive Bonded runes/idols on non-Shaman builds.

    Idols socketed in the same item as a Fox Idol are active and excluded; other items without
    Fox Idol (or non-Idol Bonded runes on non-Shaman) are flagged.
    """
    if _has_shaman_bonded_unlock(sust_stats, tree_info):
        return []

    bonded_idx = _load_bonded_augment_index()
    unparsed_bonded_slots: set[str] = set()
    for entry in raw_unparsed:
        if not isinstance(entry, Mapping):
            continue
        src = str(entry.get("source") or "").strip()
        line_str = str(entry.get("line") or "")
        if src and src != "Custom modifiers" and _is_bonded_modifier_line(line_str):
            unparsed_bonded_slots.add(src)

    flagged: list[str] = []
    seen_slots: set[str] = set()
    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "").strip()
        if not slot_nm or slot_nm in seen_slots:
            continue
        has_fox = _item_has_fox_idol(it)
        inactive_runes: list[str] = []
        for rune in it.get("runes") or ():
            r_str = str(rune or "").strip()
            if not r_str:
                continue
            aug_type = bonded_idx.get(r_str.lower())
            if aug_type is None:
                continue
            if has_fox and aug_type.lower() == "idol":
                continue
            inactive_runes.append(r_str)

        has_raw_bonded = (
            not has_fox
            and (
                slot_nm in unparsed_bonded_slots
                or any(_is_bonded_modifier_line(ln) for ln in str(it.get("raw") or "").splitlines())
            )
        )
        if inactive_runes or has_raw_bonded:
            seen_slots.add(slot_nm)
            title = str(it.get("name") or it.get("baseName") or slot_nm).strip()
            if inactive_runes:
                flagged.append(f"{slot_nm} ({title}: {', '.join(inactive_runes)})")
            else:
                flagged.append(f"{slot_nm} ({title})")
    return flagged


_VAAL_LIMB_SLOTS: frozenset[str] = frozenset({"Arm 1", "Arm 2", "Leg 1", "Leg 2"})
_VAAL_LIMB_SLOT_XML_RE = re.compile(
    r'(<Slot\b[^>]*?\bname="(?:Arm [12]|Leg [12])"[^>]*?\bitemId=")(\d+)(")'
    r'|(<Slot\b[^>]*?\bitemId=")(\d+)("[^>]*?\bname="(?:Arm [12]|Leg [12])")',
    re.IGNORECASE,
)


def _detect_vaal_limbs(items: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """Return `[(slot, display_name), ...]` for equipped Vaal Incursion prosthetic limbs."""
    limbs: list[tuple[str, str]] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "").strip()
        item_type = str(it.get("type") or "").strip().lower()
        if slot_nm in _VAAL_LIMB_SLOTS or item_type == "transcendent limb":
            name = str(it.get("name") or it.get("baseName") or slot_nm).strip()
            limbs.append((slot_nm, name))
    return limbs


def _strip_vaal_limbs_from_xml(xml_text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return f"{match.group(1)}0{match.group(3)}"
        return f"{match.group(4)}0{match.group(6)}"

    return _VAAL_LIMB_SLOT_XML_RE.sub(_repl, xml_text)


def _simulate_vaal_limb_death_loss(
    service: BuildService,
    slot: str,
    raw_stats: BuildStats,
    limbs: Sequence[tuple[str, str]],
    *,
    lang: str | None = None,
) -> VaalLimbAudit:
    """Measure DPS/EHP loss when equipped Vaal Incursion limbs are destroyed on death."""
    equipped_labels = [f"{s}: {nm}" for s, nm in limbs]
    dps_loss: float | None = None
    dps_loss_pct: float | None = None
    ehp_loss: float | None = None
    ehp_loss_pct: float | None = None

    try:
        exported = service.bridge.call("export_build_xml", {"slot": slot})
        orig_xml = str(exported.get("xml") or "")
        if orig_xml:
            stripped_xml = _strip_vaal_limbs_from_xml(orig_xml)
            if stripped_xml != orig_xml:
                with service._scratch_slot(slot, prefix="vaallimb", restore_slot=slot) as tmp:
                    service.bridge.call(
                        "load_build_xml",
                        {"slot": tmp, "xml": stripped_xml},
                    )
                    no_limb_stats = service.get_stats(slot=tmp)
                base_dps = raw_stats.effective_dps
                after_dps = no_limb_stats.effective_dps
                dps_loss = round(max(0.0, base_dps - after_dps), 2)
                dps_loss_pct = (
                    round((dps_loss / base_dps) * 100.0, 2) if base_dps > 0.0 else 0.0
                )
                base_ehp = raw_stats.total_ehp
                after_ehp = no_limb_stats.total_ehp
                ehp_loss = round(max(0.0, base_ehp - after_ehp), 2)
                ehp_loss_pct = (
                    round((ehp_loss / base_ehp) * 100.0, 2) if base_ehp > 0.0 else 0.0
                )
    except (Pob2BridgeError, OSError, ValueError):
        pass

    zh = is_zh_language(lang)
    limb_list_str = ", ".join(equipped_labels)
    if dps_loss is not None and dps_loss_pct is not None:
        if zh:
            summary = _to_zh_locale(
                f"已装备 {len(limbs)} 件瓦尔义肢（{limb_list_str}），死亡后会永久损毁"
                f"（失去后预计损失 {dps_loss:,.0f} 秒伤 / -{dps_loss_pct:.1f}%，"
                f"有效生命 -{ehp_loss or 0.0:,.0f} / -{ehp_loss_pct or 0.0:.1f}%）。",
                lang,
            )
        else:
            summary = (
                f"{len(limbs)} Vaal Incursion prosthetic limb(s) equipped ({limb_list_str}) — "
                f"permanently destroyed on death (drops DPS by -{dps_loss:,.0f} / "
                f"-{dps_loss_pct:.1f}%, EHP by -{ehp_loss or 0.0:,.0f} / "
                f"-{ehp_loss_pct or 0.0:.1f}%)."
            )
    else:
        if zh:
            summary = _to_zh_locale(
                f"已装备 {len(limbs)} 件瓦尔义肢（{limb_list_str}），死亡后会永久损毁。",
                lang,
            )
        else:
            summary = (
                f"{len(limbs)} Vaal Incursion prosthetic limb(s) equipped ({limb_list_str}) — "
                "permanently destroyed on death in PoE2 0.5.5."
            )

    return VaalLimbAudit(
        equipped_limbs=equipped_labels,
        limb_count=len(limbs),
        dps_loss_on_death=dps_loss,
        dps_loss_pct=dps_loss_pct,
        ehp_loss_on_death=ehp_loss,
        ehp_loss_pct=ehp_loss_pct,
        summary=summary,
    )


def _has_fox_idol_equipped(items: Sequence[Mapping[str, Any]]) -> bool:
    return any(isinstance(it, Mapping) and _item_has_fox_idol(it) for it in items)


def _has_bonded_unlock(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    """Return True when Bonded rune/idol modifiers are actually active on this build."""
    if _has_fox_idol_equipped(items):
        return True
    return _has_shaman_bonded_unlock(sust_stats, tree_info)


def _is_mundane_charm_unparsed_line(
    source: str,
    item_name: str | None,
    line: str,
    item_by_slot: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Return True for mundane non-unique Charm 1..3 red-text lines that add audit noise."""
    if not _CHARM_SLOT_RE.match(source.strip()):
        return False

    slot_item = item_by_slot.get(source.strip().lower())
    if slot_item is not None and str(slot_item.get("rarity") or "").strip().upper() == "UNIQUE":
        return False

    name_low = str(item_name or "").strip().lower()
    if any(uname in name_low for uname in _UNIQUE_CHARM_NAMES):
        return False

    cleaned = str(line or "").strip()
    if not cleaned:
        return False
    if _CHARM_PRESERVE_RE.search(cleaned):
        return False
    return any(pat.search(cleaned) for pat in _MUNDANE_CHARM_PATTERNS)


def _filter_unparsed_modifiers(
    raw_unparsed: Sequence[Any],
    *,
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Read-only filter silencing inactive non-Shaman Bonded lines and mundane Charm 1..3 noise."""
    bonded_active = _has_bonded_unlock(sust_stats, tree_info, items)
    item_by_slot: dict[str, Mapping[str, Any]] = {
        str(it.get("slot") or "").strip().lower(): it
        for it in items
        if isinstance(it, Mapping) and it.get("slot")
    }
    kept: list[dict[str, Any]] = []
    for entry in raw_unparsed:
        if not isinstance(entry, Mapping):
            continue
        source = str(entry.get("source") or "")
        item_name = entry.get("item_name")
        line = str(entry.get("line") or "")
        if (
            not bonded_active
            and source != "Custom modifiers"
            and _is_bonded_modifier_line(line)
        ):
            continue
        if _is_mundane_charm_unparsed_line(
            source,
            str(item_name) if item_name is not None else None,
            line,
            item_by_slot,
        ):
            continue
        kept.append(dict(entry))
    return kept


def _detect_reverie_constant_life_flask(
    items: Sequence[Mapping[str, Any]],
    raw_unparsed: Sequence[Any],
    *,
    lua_flag: bool = False,
) -> tuple[bool, str | None]:
    """Detect Reverie-style constant non-unique Life Flask mechanic + non-unique Life Flask."""
    has_reverie_mechanic = lua_flag
    non_unique_life_flask: str | None = None

    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "")
        name = str(it.get("name") or "").strip()
        title = str(it.get("title") or "").strip()
        base_name = str(it.get("baseName") or "").strip()
        rarity = str(it.get("rarity") or "").strip().upper()
        raw_low = str(it.get("raw") or "").lower()
        combined_low = f"{name} {title} {base_name}".lower()

        if (
            "non-unique life flasks apply their effects constantly" in raw_low
            or (rarity == "UNIQUE" and ("reverie" in combined_low or "遐想" in combined_low))
        ):
            has_reverie_mechanic = True

        if slot_nm.startswith("Flask") and rarity != "UNIQUE":
            if "life flask" in combined_low or "生命药剂" in combined_low:
                non_unique_life_flask = name or base_name or slot_nm

    if not has_reverie_mechanic:
        for entry in raw_unparsed:
            if not isinstance(entry, Mapping):
                continue
            line_low = str(entry.get("line") or "").lower()
            if "non-unique life flasks apply their effects constantly" in line_low:
                has_reverie_mechanic = True
                break

    if has_reverie_mechanic and non_unique_life_flask is not None:
        return True, non_unique_life_flask
    return False, None


def _find_equipped_herbalism(skills_block: Mapping[str, Any] | None) -> str | None:
    if not isinstance(skills_block, Mapping):
        return None
    for grp in skills_block.get("socketGroups") or ():
        if not isinstance(grp, Mapping) or not grp.get("enabled", True):
            continue
        for gem in grp.get("gems") or ():
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            gname = str(gem.get("name") or gem.get("nameSpec") or "").strip()
            if gname.lower().startswith("herbalism"):
                return gname
    return None


def _format_spirit_breakdown_entry(entry: Mapping[str, Any]) -> str:
    label = str(entry.get("label") or entry.get("skillName") or "Unknown")
    flat = int(round(float(entry.get("flatReserved") or 0)))
    pct = round(float(entry.get("percentReserved") or 0.0), 2)
    sup = int(round(float(entry.get("supportFlatReserved") or 0)))
    total = int(round(float(entry.get("totalReserved", entry.get("reserved", 0)) or 0)))
    item_granted = bool(entry.get("itemGranted")) or bool(entry.get("sourceItemName"))
    no_res = bool(entry.get("noReservation"))

    parts: list[str] = []
    if pct > 0.0:
        parts.append(f"{pct:g}%")
    if flat > 0:
        parts.append(str(flat))
    elif (item_granted or no_res) and pct == 0.0:
        parts.append("0 base, item-granted")
    if sup > 0:
        parts.append(f"+{sup} sup")
    if parts and (sup > 0 or pct > 0.0 or item_granted or no_res):
        detail = " ".join(parts)
        return f"{label} ({detail} = {total})" if total > 0 else f"{label} ({detail})"
    return f"{label} ({total})"


def _detect_duplicate_item_granted_spirit_groups(
    spirit_breakdown: Sequence[Any],
    spirit_reservations: Sequence[SpiritReservationEntry],
) -> list[dict[str, Any]]:
    """Detect manual Spirit skill groups duplicating an active item-granted copy."""
    rows: list[dict[str, Any]] = []
    if spirit_breakdown:
        for b in spirit_breakdown:
            if not isinstance(b, Mapping):
                continue
            lbl = str(b.get("label") or b.get("skillName") or "").strip()
            if not lbl:
                continue
            rows.append(
                {
                    "skill_name": lbl,
                    "group_index": b.get("groupIndex"),
                    "slot_name": b.get("slotName"),
                    "source_item_name": b.get("sourceItemName"),
                    "weapon_set": str(b.get("weaponSet") or "Both"),
                    "item_granted": bool(b.get("itemGranted")) or bool(b.get("sourceItemName")),
                    "no_reservation": bool(b.get("noReservation")),
                    "flat_reserved": int(round(float(b.get("flatReserved") or 0))),
                    "support_flat_reserved": int(round(float(b.get("supportFlatReserved") or 0))),
                    "total_reserved": int(round(float(b.get("totalReserved") or 0))),
                }
            )
    else:
        for sr in spirit_reservations:
            if not sr.enabled:
                continue
            rows.append(
                {
                    "skill_name": sr.skill_name,
                    "group_index": sr.group_index,
                    "slot_name": None,
                    "source_item_name": sr.source_item_name,
                    "weapon_set": sr.weapon_set,
                    "item_granted": sr.source_item_name is not None,
                    "no_reservation": sr.source_item_name is not None and sr.base_flat == 0.0,
                    "flat_reserved": int(round(sr.base_flat)),
                    "support_flat_reserved": max(0, sr.reserved - int(round(sr.base_flat))),
                    "total_reserved": sr.reserved,
                }
            )

    grants_by_skill: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["item_granted"] or row["no_reservation"]:
            grants_by_skill.setdefault(row["skill_name"].lower(), []).append(row)

    duplicates: list[dict[str, Any]] = []
    seen_manual: set[tuple[str, Any]] = set()
    for row in rows:
        if row["item_granted"] or row["no_reservation"] or row["total_reserved"] <= 0:
            continue
        low = row["skill_name"].lower()
        matching_grants = grants_by_skill.get(low) or []
        for grant in matching_grants:
            ws_a, ws_b = row["weapon_set"], grant["weapon_set"]
            if ws_a == "Both" or ws_b == "Both" or ws_a == ws_b:
                sig = (low, row["group_index"])
                if sig not in seen_manual:
                    seen_manual.add(sig)
                    duplicates.append(
                        {
                            "skill_name": row["skill_name"],
                            "manual_group": row["group_index"],
                            "manual_total": row["total_reserved"],
                            "manual_flat": row["flat_reserved"],
                            "manual_support_flat": row["support_flat_reserved"],
                            "grant_group": grant["group_index"],
                            "grant_source": (
                                grant["source_item_name"]
                                or grant["slot_name"]
                                or "equipped item"
                            ),
                        }
                    )
                break
    return duplicates


def _resolve_audit_ws2_flags(
    sust_stats_raw: Mapping[str, Any],
    ws_raw: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    skills_info: Mapping[str, Any] | None,
) -> tuple[bool, bool]:
    if "ws2Populated" in sust_stats_raw or "ws2TreeConfigured" in sust_stats_raw:
        ws2_pop = bool(sust_stats_raw.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(sust_stats_raw.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree
    if "ws2Populated" in ws_raw or "ws2TreeConfigured" in ws_raw:
        ws2_pop = bool(ws_raw.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(ws_raw.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree

    has_swap_weapon = any(
        isinstance(it, Mapping) and str(it.get("slot") or "") in ("Weapon 1 Swap", "Weapon 2 Swap")
        for it in items
    )
    has_ws2_skill = False
    if isinstance(skills_info, Mapping):
        for sg in skills_info.get("socketGroups") or ():
            if not isinstance(sg, Mapping) or not sg.get("enabled", True):
                continue
            is_ws2_only = (
                str(sg.get("weaponSet") or "") == "Set 2"
                or (sg.get("weaponSet1") is False and sg.get("weaponSet2", True) is not False)
                or str(sg.get("slot") or "") in ("Weapon 1 Swap", "Weapon 2 Swap")
            )
            if not is_ws2_only:
                continue
            gems = sg.get("gems") or ()
            if sg.get("mainActiveSkillName") or any(
                isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport")
                for g in gems
            ):
                has_ws2_skill = True
                break
    has_ws2_tree = int(ws_raw.get("weaponSet2Passives") or 0) > 0
    ws2_pop = has_swap_weapon or has_ws2_skill
    ws2_tree = (not ws2_pop) and has_ws2_tree
    return ws2_pop, ws2_tree


def audit_build(
    service: BuildService,
    slot: str = "main",
    *,
    apply_dewater: bool = False,
    keep: Sequence[str] | None = None,
    skill_group: int | None = None,
    overcap_target: int = 15,
    lang: str | None = None,
) -> DewateredAudit:
    zh = is_zh_language(lang)

    def _loc(en_text: str, zh_text: str) -> str:
        return _to_zh_locale(zh_text, lang) if zh else en_text

    params: dict[str, Any] = {"slot": slot, "apply": apply_dewater}
    if keep:
        params["keep"] = list(keep)
    timeout_s = max(service.bridge.request_timeout, 120.0)
    if skill_group is not None:
        sg_int = int(skill_group)
        if apply_dewater:
            exported = service.bridge.call("export_build_xml", {"slot": slot})
            service.bridge.call(
                "load_build_xml",
                {"slot": slot, "xml": exported["xml"], "skillGroup": sg_int},
            )
            res = service.bridge.call("audit_build", params, timeout=timeout_s)
        else:
            active_slot = slot
            try:
                active_slot = str(service.list_slots().get("activeSlot") or slot)
            except Exception:
                active_slot = slot
            with service._scratch_slot(
                slot, prefix="audit_sg", restore_slot=active_slot
            ) as work_slot:
                exported = service.bridge.call("export_build_xml", {"slot": work_slot})
                service.bridge.call(
                    "load_build_xml",
                    {"slot": work_slot, "xml": exported["xml"], "skillGroup": sg_int},
                )
                res = service.bridge.call(
                    "audit_build",
                    {**params, "slot": work_slot},
                    timeout=timeout_s,
                )
    else:
        res = service.bridge.call("audit_build", params, timeout=timeout_s)

    char_info = res.get("character")
    skills_info = res.get("skills") or {}
    tree_info = res.get("tree")
    sust_stats_raw = res.get("sustainableStats") or {}

    if isinstance(res.get("items"), list):
        summary_items = res["items"]
    else:
        summary_items = (
            service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False}).get(
                "items"
            )
            or []
        )

    raw_stats = _to_build_stats(
        res.get("rawStats") or {},
        character=char_info,
        skills=skills_info,
        tree=tree_info,
        items=summary_items,
    )
    sust_stats = _to_build_stats(
        sust_stats_raw,
        character=char_info,
        skills=skills_info,
        tree=tree_info,
        items=summary_items,
    )
    ws_raw = res.get("weaponSwap") or {}
    alt_stats = (
        _to_build_stats(
            ws_raw["alternateStats"], character=char_info, skills=skills_info, tree=tree_info
        )
        if ws_raw.get("alternateStats")
        else None
    )

    raw_unparsed = res.get("unparsedModifiers") or []
    filtered_unparsed = _filter_unparsed_modifiers(
        raw_unparsed,
        sust_stats=sust_stats,
        tree_info=tree_info,
        items=summary_items,
    )

    has_reverie_life_flask, reverie_flask_name = _detect_reverie_constant_life_flask(
        summary_items,
        raw_unparsed,
        lua_flag=bool(res.get("hasReverieConstantLifeFlask")),
    )
    herbalism_gem = _find_equipped_herbalism(skills_info)

    non_unique_life_flask_slots: set[str] = set()
    any_life_flask_slots: set[str] = set()
    for it in summary_items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "")
        if not slot_nm.startswith("Flask"):
            continue
        comb = f"{it.get('name') or ''} {it.get('baseName') or ''}".lower()
        if "life flask" in comb or "生命药剂" in comb:
            any_life_flask_slots.add(slot_nm)
            if str(it.get("rarity") or "").strip().upper() != "UNIQUE":
                non_unique_life_flask_slots.add(slot_nm)

    stripped: list[StrippedPobFlag] = []
    for c in res.get("culprits") or []:
        flag_key = str(c.get("key") or c.get("id") or "unknown")
        if has_reverie_life_flask and (
            flag_key in non_unique_life_flask_slots or flag_key == "conditionUsingFlask"
        ):
            continue
        stripped.append(
            StrippedPobFlag(
                flag=flag_key,
                raw_value=c.get("originalValue"),
                sustainable_value=c.get("sustainableValue"),
                dps_inflation_pct=round(float(c.get("dpsInflationPct") or 0.0), 2),
                ehp_inflation_pct=round(float(c.get("ehpInflationPct") or 0.0), 2),
                reason=str(c.get("label") or c.get("category") or ""),
            )
        )

    ambiguous_grants = [str(x) for x in (skills_info.get("ambiguousGrantedSkills") or [])]
    unresolved_eq = [str(x) for x in (skills_info.get("unresolvedEquipment") or [])]
    unplaced_chakra = [str(x) for x in (skills_info.get("unplacedChakraRunes") or [])]
    empty_chakra = int(skills_info.get("emptyChakraSlots") or 0)
    warnings: list[str] = []
    for raw_warn in sust_stats.import_warnings:
        if zh and ambiguous_grants and "appear on equipped item/passive grants" in raw_warn:
            warnings.append(
                _to_zh_locale(
                    f"技能「{'、'.join(ambiguous_grants)}」同时出现在已装备物品/天赋赋予技能"
                    "与独立技能组中，两者目前均已启用（若仅使用装备赋予版本，请检查是否重复"
                    "保留精魂）。",
                    lang,
                )
            )
        elif (
            zh
            and unresolved_eq
            and raw_warn.startswith("Planner slots without full PoB item text")
        ):
            warnings.append(
                _to_zh_locale(
                    f"以下装备槽缺少完整 PoB 装备文本（{'、'.join(unresolved_eq)}），已暂留空；"
                    "其余天赋、技能与有效装备均已正常加载。",
                    lang,
                )
            )
        elif (
            zh
            and unplaced_chakra
            and raw_warn.startswith("Chakra runes without slot coordinates")
        ):
            warnings.append(
                _to_zh_locale(
                    f"以下符文纹身缺少槽位坐标（{'、'.join(unplaced_chakra)}），"
                    "其效果依赖槽位位置或超出空槽上限，未计入面板。",
                    lang,
                )
            )
        elif zh and empty_chakra > 0 and raw_warn.startswith("Runic Meridians unlocks"):
            warnings.append(
                _to_zh_locale(
                    f"「符文经络」解锁了 {empty_chakra} 个身体纹身符文槽，当前均为空"
                    "（外部/WeGame 分享接口常省略身体纹身符文，可能导致护盾/闪避/回复"
                    "/移速低于游戏内）。",
                    lang,
                )
            )
        elif zh and raw_warn.startswith("skill_group_mismatch:"):
            continue
        else:
            warnings.append(raw_warn)
    warning_codes: list[str] = []
    if ambiguous_grants:
        warning_codes.append("ambiguous_granted_skills")
    skill_weapon_sets: list[SkillWeaponSetBinding] = []
    for sg in skills_info.get("socketGroups") or []:
        if not sg.get("enabled", True):
            continue
        active_nm = sg.get("mainActiveSkillName")
        if not active_nm:
            gems_raw = sg.get("gems") or []
            active_nm = next(
                (
                    g.get("name")
                    for g in gems_raw
                    if g.get("enabled", True) and not g.get("isSupport")
                ),
                None,
            )
        if active_nm:
            ws_lbl = sg.get("weaponSet")
            skill_weapon_sets.append(
                SkillWeaponSetBinding(
                    group_index=int(sg.get("index") or 0),
                    skill_name=str(active_nm),
                    weapon_set=ws_lbl if ws_lbl in ("Set 1", "Set 2", "Both") else "Both",
                    weapon_set_locked=bool(sg.get("weaponSetLocked")),
                    slot=sg.get("slot") or None,
                    source_item_name=sg.get("sourceItemName") or None,
                    include_in_full_dps=bool(sg.get("includeInFullDPS")),
                )
            )

    spirit_breakdown_raw = (
        sust_stats_raw.get("spiritBreakdown")
        if isinstance(sust_stats_raw.get("spiritBreakdown"), list)
        else []
    )
    spirit_reservations: list[SpiritReservationEntry] = []
    for sr in skills_info.get("spiritReservations") or []:
        if not isinstance(sr, Mapping) or not sr.get("skillName"):
            continue
        ws_lbl = sr.get("weaponSet")
        spirit_reservations.append(
            SpiritReservationEntry(
                group_index=int(sr.get("groupIndex") or 0),
                skill_name=str(sr.get("skillName")),
                enabled=bool(sr.get("enabled", True)),
                weapon_set=ws_lbl if ws_lbl in ("Set 1", "Set 2", "Both") else "Both",
                active_in_weapon_set=bool(sr.get("activeInWeaponSet", True)),
                base_flat=round(float(sr.get("baseFlat") or 0.0), 2),
                base_percent=round(
                    float(sr.get("percentReserved", sr.get("basePercent", 0.0)) or 0.0), 2
                ),
                reserved=int(round(float(sr.get("totalReserved", sr.get("reserved", 0)) or 0))),
                source_item_name=sr.get("sourceItemName") or None,
            )
        )
    if not spirit_reservations and spirit_breakdown_raw:
        for sb in spirit_breakdown_raw:
            if not isinstance(sb, Mapping) or not sb.get("label"):
                continue
            ws_lbl = sb.get("weaponSet")
            spirit_reservations.append(
                SpiritReservationEntry(
                    group_index=int(sb.get("groupIndex") or 0),
                    skill_name=str(sb.get("label")),
                    enabled=True,
                    weapon_set=ws_lbl if ws_lbl in ("Set 1", "Set 2", "Both") else "Both",
                    active_in_weapon_set=True,
                    base_flat=round(float(sb.get("flatReserved") or 0.0), 2),
                    base_percent=round(float(sb.get("percentReserved") or 0.0), 2),
                    reserved=int(round(float(sb.get("totalReserved") or 0))),
                    source_item_name=sb.get("sourceItemName") or None,
                )
            )

    unselected_quests = [
        QuestRewardStatus.model_validate(q) for q in (res.get("unselectedQuestRewards") or [])
    ]
    if sust_stats.level >= 65 and unselected_quests:
        warning_codes.append("unselected_quest_rewards")
        quest_labels = [f"{q.act}: {q.area}" for q in unselected_quests[:4]]
        more = f" (+{len(unselected_quests) - 4} more)" if len(unselected_quests) > 4 else ""
        more_zh = f" 等共 {len(unselected_quests)} 项" if len(unselected_quests) > 4 else ""
        warnings.append(
            _loc(
                f"{len(unselected_quests)} permanent campaign quest reward(s) are unselected "
                f"in this export ({', '.join(quest_labels)}{more}) — exported resistances, "
                "attributes, or Spirit may be lower than in-game.",
                f"导出档中有 {len(unselected_quests)} 项剧情永久奖励未勾选"
                f"（{'、'.join(quest_labels)}{more_zh}），面板抗性、属性或精魂可能低于游戏内实际值。",
            )
        )

    unknown_resists = unverified_item_resistances(filtered_unparsed)
    if unknown_resists:
        warning_codes.append("unverified_item_resistances")
        warnings.append(
            _loc(
                "PoB could not calculate an equipment resistance modifier. Verify the source "
                "with the original item text or a converted PoE2DB character page before "
                "recommending resistance upgrades.",
                "PoB2 未能识别部分装备的抗性词缀，建议先核对游戏内原装备文本后再补抗性。",
            )
        )
    needs_skill_confirmation = (
        not sust_stats.skill_group_confirmed
        and sust_stats.source_skill_group != sust_stats.calculated_skill_group
    )
    if needs_skill_confirmation:
        warning_codes.append("skill_group_mismatch")
        if not any("skill_group_mismatch" in w for w in warnings):
            warnings.append(
                _loc(
                    f"The saved build selected skill group #{sust_stats.source_skill_group} "
                    f"({sust_stats.source_main_skill}). PoB2 used group "
                    f"#{sust_stats.calculated_skill_group} ({sust_stats.main_skill}). "
                    "Confirm the intended skill before choosing upgrades.",
                    f"原存档选中技能组 #{sust_stats.source_skill_group}"
                    f"（{sust_stats.source_main_skill}），"
                    f"PoB2 实际按技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）计算，换装前请确认主攻技能。",
                )
            )

    duplicate_lineages = _detect_duplicate_lineage_supports(skills_info)
    for lineage_name, locations in duplicate_lineages:
        warning_codes.append("duplicate_lineage_support")
        warnings.append(
            _loc(
                f"Duplicate Lineage Support '{lineage_name}' (max 1 copy per character) socketed "
                f"in {len(locations)} groups ({', '.join(locations)}) — PoE2 forbids equipping "
                "more than one copy of the same Lineage Support gem per character.",
                f"重复镶嵌血脉辅助「{lineage_name}」（每角色限带 1 颗），"
                f"出现在 {len(locations)} 组技能中（{'、'.join(locations)}），"
                "PoE2 禁止同角色装备多颗相同血脉辅助。",
            )
        )

    duplicate_granted_spirit = _detect_duplicate_item_granted_spirit_groups(
        spirit_breakdown_raw, spirit_reservations
    )
    for dup in duplicate_granted_spirit:
        warning_codes.append("duplicate_item_granted_spirit_skill")
        sup_note = (
            f" ({dup['manual_flat']} base + {dup['manual_support_flat']} supports)"
            if dup["manual_support_flat"] > 0
            else ""
        )
        m_grp = f"#{dup['manual_group']}" if dup["manual_group"] is not None else "manual"
        g_grp = f"#{dup['grant_group']}" if dup["grant_group"] is not None else "item-granted"
        warnings.append(
            _loc(
                f"Duplicate Spirit skill '{dup['skill_name']}': manual group {m_grp} reserves "
                f"{dup['manual_total']} Spirit{sup_note} alongside item-granted group {g_grp} "
                f"from {dup['grant_source']} (0 base Spirit) — disable the manual group or move "
                "supports onto the item-granted skill to reclaim Spirit.",
                f"重复精魂技能「{dup['skill_name']}」：手动技能组 {m_grp} 保留 "
                f"{dup['manual_total']} 精魂，与装备 {dup['grant_source']} 自带技能组 "
                f"{g_grp}（0 基础精魂）重复，建议关闭手动组以回收精魂。",
            )
        )

    total_dps_inf = float(res.get("totalDpsInflationPct") or 0.0)
    total_ehp_inf = float(res.get("totalEhpInflationPct") or 0.0)
    if total_dps_inf >= 25.0:
        warning_codes.append("dps_inflated")
        warnings.append(
            _loc(
                f"Configured DPS is inflated by +{total_dps_inf:.1f}% above "
                "sustainable Pinnacle Boss baseline.",
                f"当前面板秒伤较可持续巅峰首领基准虚高 +{total_dps_inf:.1f}%。",
            )
        )
    if total_ehp_inf >= 25.0:
        warning_codes.append("ehp_inflated")
        warnings.append(
            _loc(
                f"Configured EHP is inflated by +{total_ehp_inf:.1f}% above "
                "sustainable Pinnacle Boss baseline.",
                f"当前面板有效生命较可持续巅峰首领基准虚高 +{total_ehp_inf:.1f}%。",
            )
        )

    ws2_populated, ws2_tree_configured = _resolve_audit_ws2_flags(
        sust_stats_raw, ws_raw, summary_items, skills_info
    )
    has_both_generic_auras = any(
        isinstance(b, Mapping)
        and str(b.get("weaponSet") or "Both") == "Both"
        and (
            int(round(float(b.get("totalReserved") or 0))) > 0
            or float(b.get("percentReserved") or 0.0) > 0.0
        )
        for b in spirit_breakdown_raw
    ) or any(
        sr.enabled and sr.weapon_set == "Both" and (sr.reserved > 0 or sr.base_percent > 0.0)
        for sr in spirit_reservations
    )
    is_dual_ws_spirit_overlap = False
    if sust_stats.spirit_calculated and sust_stats.spirit_unreserved < 0:
        readings = [_spirit_reading(sust_stats)]
        if alt_stats and alt_stats.spirit_calculated:
            readings.append(_spirit_reading(alt_stats))
        if spirit_breakdown_raw:
            active_res = [
                _format_spirit_breakdown_entry(b)
                for b in spirit_breakdown_raw
                if isinstance(b, Mapping)
                and (
                    int(round(float(b.get("totalReserved") or 0))) > 0
                    or float(b.get("percentReserved") or 0.0) > 0.0
                )
            ]
        else:
            active_res = [
                f"{sr.skill_name} ({sr.reserved})"
                for sr in spirit_reservations
                if sr.enabled and sr.active_in_weapon_set and sr.reserved > 0
            ]
        res_detail = f" Active reservations: {', '.join(active_res)}." if active_res else ""
        alt_spirit_ok = (
            alt_stats is not None
            and alt_stats.spirit_calculated
            and alt_stats.spirit_unreserved >= 0
        )
        if ws2_populated and (alt_spirit_ok or has_both_generic_auras):
            is_dual_ws_spirit_overlap = True
            warning_codes.append("spirit_dual_weapon_set_overlap")
            warnings.append(
                _loc(
                    f"Dual-weapon-set Spirit overlap on group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), "
                    + ". ".join(readings)
                    + f".{res_detail} PoB2 defaults generic persistent auras/buffs to 'Both' "
                    "weapon sets simultaneously — assign per-set buffs to Set 1 vs Set 2 in PoB2 "
                    "rather than treating this as an impossible Spirit overload.",
                    f"双武器组精魂重叠：技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）精魂 {sust_stats.spirit_total}，"
                    f"保留 {sust_stats.spirit_reserved}，剩余 {sust_stats.spirit_unreserved:+d}。"
                    "PoB2 默认将通用光环同时计入两套武器组，"
                    "请在 PoB2 中区分武器组 1 与武器组 2 分配。",
                )
            )
        else:
            warning_codes.append("spirit_over_reserved")
            tree_only_note = (
                " Weapon Set 2 only has passive tree overrides (no swap gear or WS2-exclusive "
                "skills), so this is a real Spirit overload."
                if ws2_tree_configured
                else " Check which set and persistent buffs are toggled on in game."
            )
            tree_only_note_zh = (
                "武器组 2 仅有天赋差异（无副手切枪或专属技能），属于真实的精魂超载。"
                if ws2_tree_configured
                else "请核对游戏内当前武器组实际开启的持续技能。"
            )
            warnings.append(
                _loc(
                    f"PoB2 skill group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), "
                    + ". ".join(readings)
                    + f".{res_detail}{tree_only_note}",
                    f"精魂超额保留：技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）精魂 {sust_stats.spirit_total}，"
                    f"保留 {sust_stats.spirit_reserved}，剩余 {sust_stats.spirit_unreserved:+d}。"
                    f"{tree_only_note_zh}",
                )
            )
    if ws_raw.get("hasWeaponSwap") and alt_stats is None:
        warning_codes.append("weapon_swap_same_set")
        warnings.append(
            f"PoB2 kept skill group #{sust_stats.calculated_skill_group} on Weapon Set "
            f"{sust_stats.weapon_set}. No separate calculation for Weapon Set "
            f"{ws_raw['alternateSet']}."
        )
    if not apply_dewater and not res.get("restoredVerified", True):
        warning_codes.append("snapshot_drift")
        warnings.append("Warning: Post-audit snapshot verification drifted.")

    combo_diag = res.get("comboDiagnostics") or {}
    verglas_pct = float(combo_diag.get("verglasExtraColdPct") or 0)
    if combo_diag.get("verglasActive") and verglas_pct > 0:
        warning_codes.append("unmodeled_verglas_crystal_life")
        icl_val = int(round(float(combo_diag.get("maxIceCrystalLife") or 0)))
        icl_sk = combo_diag.get("iceCrystalSkill") or "Frost Wall"
        v_pct = int(combo_diag["verglasExtraColdPct"])
        warnings.append(
            f"Unmodeled PoB2 interaction: {icl_sk} has {icl_val:,} Ice Crystal Life, "
            f"granting +{v_pct}% of Damage as Extra Cold via Verglas on crystal shatter "
            f"(not included in PoB2 {sust_stats.main_skill} tooltip)."
        )
    if combo_diag.get("mirrorOfRefractionActive"):
        warning_codes.append("unmodeled_mirror_of_refraction")
        warnings.append(
            "Unmodeled PoB2 interaction: Mirror of Refraction (Atziri's Rule) is active — "
            "spell projectiles copy across mirrors (not multiplied in single-cast PoB2 DPS)."
        )
    higher_groups = combo_diag.get("higherDpsGroups") or []
    if higher_groups and not sust_stats.skill_group_confirmed:
        top_alt = higher_groups[0]
        warning_codes.append("higher_dps_skill_group_available")
        warnings.append(
            f"Skill group #{top_alt['groupIndex']} ({top_alt['skillName']}) deals "
            f"{float(top_alt['sustainableDps']):,.0f} sustainable Pinnacle DPS vs "
            f"group #{sust_stats.calculated_skill_group} ({sust_stats.main_skill}, "
            f"{sust_stats.effective_dps:,.0f}) — pass --skill-group {top_alt['groupIndex']} "
            f"if {top_alt['skillName']} is your primary damage skill."
        )

    support_padding_flags = _detect_conditional_support_padding(skills_info, sust_stats)
    for sp_warn in support_padding_flags:
        if sp_warn.startswith("Conditional support"):
            warning_codes.append("conditional_support_padding")
        elif sp_warn.startswith("Inflated attack/cast speed"):
            warning_codes.append("unsustainable_speed_padding")
        warnings.append(f"[PADDING] {sp_warn}")

    if herbalism_gem and not has_reverie_life_flask:
        stripped_life_flasks = [
            sf
            for sf in stripped
            if sf.flag in any_life_flask_slots
            or sf.flag == "conditionUsingFlask"
            or ("life flask" in sf.reason.lower())
        ]
        if stripped_life_flasks:
            flask_lbl = stripped_life_flasks[0].flag
            warning_codes.append("herbalism_flask_uptime_padding")
            warnings.append(
                f"[PADDING] {herbalism_gem} amplifies temporary Life Flask recovery — active "
                f"Life Flask uptime ({flask_lbl}) was stripped as padded EHP / fake flask uptime "
                "(only permanent with Reverie + a non-unique Life Flask)."
            )

    resist_overcaps: dict[str, float] = {}
    for elem in ("Fire", "Cold", "Lightning", "Chaos"):
        ov_key = f"{elem}ResistOverCap"
        if ov_key in sust_stats_raw:
            ov_val = max(0.0, float(sust_stats_raw.get(ov_key) or 0.0))
            resist_overcaps[elem.lower()] = round(ov_val, 1)

    inactive_bonded_items = _detect_inactive_bonded_items(
        sust_stats, tree_info, summary_items, raw_unparsed
    )
    equipped_vaal_limbs = _detect_vaal_limbs(summary_items)
    vaal_limb_audit: VaalLimbAudit | None = (
        _simulate_vaal_limb_death_loss(
            service, slot, raw_stats, equipped_vaal_limbs, lang=lang
        )
        if equipped_vaal_limbs
        else None
    )

    hc_risks, pinnacle_ready, _ = _evaluate_hc_rip_risks(
        sust_stats,
        raw_pob_stats=sust_stats_raw,
        items=summary_items,
        alternate_stats=alt_stats,
        unknown_resists=unknown_resists,
        overcap_target=overcap_target,
        inactive_bonded_items=inactive_bonded_items,
        vaal_limb_audit=vaal_limb_audit,
        lang=lang,
    )
    if is_dual_ws_spirit_overlap:
        hc_risks = [r for r in hc_risks if r.risk_id != "negative_spirit_reservation"]
        pinnacle_ready = not unknown_resists and not any(
            r.severity in ("critical", "high") for r in hc_risks
        )
    sev_zh_map = {"critical": "严重", "high": "高危", "medium": "注意", "info": "提示"}
    for risk in hc_risks:
        if risk.risk_id.startswith("uncapped_"):
            warnings.append(risk.title)
        elif risk.risk_id in (
            "thin_resist_overcap",
            "brass_dome_max_res_cap",
            "inactive_bonded_augments",
            "vaal_limbs_lost_on_death",
        ):
            warning_codes.append(risk.risk_id)
            warnings.append(f"{risk.title} — {risk.summary}")
        elif risk.risk_id == "negative_life_regen":
            warning_codes.append("negative_life_regen")
            sev_tag = (
                sev_zh_map.get(risk.severity, risk.severity.upper())
                if zh
                else risk.severity.upper()
            )
            warnings.append(f"[{sev_tag}] {risk.title}")
        elif risk.severity in ("critical", "high") and risk.risk_id in (
            "bleed_poison_es_bypass",
            "chaos_2x_es_vulnerability",
            "low_pinnacle_phys_max_hit",
            "unmet_attribute_requirements",
            "unpayable_mana_cost",
        ):
            sev_tag = (
                sev_zh_map.get(risk.severity, risk.severity.upper())
                if zh
                else risk.severity.upper()
            )
            warnings.append(f"[{sev_tag}] {risk.title}")

    # Attribute headroom margins (catches razor-thin gear-swap bricks)
    attr_margins: dict[str, int] = {}
    for attr_label, have_v, req_v in (
        ("str", sust_stats.str_total, sust_stats.req_str),
        ("dex", sust_stats.dex_total, sust_stats.req_dex),
        ("int", sust_stats.int_total, sust_stats.req_int),
    ):
        if req_v > 0:
            attr_margins[attr_label] = int(have_v - req_v)

    # Weapon Swap Safety Audit (Reddit/Bilibili #1 hidden death trap)
    weapon_swap_audit: WeaponSwapAudit | None = None
    if alt_stats:
        swap_warns: list[str] = []
        if not alt_stats.attributes_met:
            swap_warns.append(
                f"Weapon Set {ws_raw.get('alternateSet', 2)} FAILS attribute requirements "
                f"(Str {alt_stats.str_total}/{alt_stats.req_str}, "
                f"Dex {alt_stats.dex_total}/{alt_stats.req_dex}, "
                f"Int {alt_stats.int_total}/{alt_stats.req_int}) — "
                "swapping silently disables gear/gems!"
            )
        if alt_stats.spirit_calculated and alt_stats.spirit_unreserved < 0:
            if (
                ws2_populated
                and sust_stats.spirit_calculated
                and sust_stats.spirit_unreserved >= 0
                and has_both_generic_auras
            ):
                warning_codes.append("spirit_dual_weapon_set_overlap")
                warnings.append(
                    f"Dual-weapon-set Spirit overlap on alternate Weapon Set "
                    f"{ws_raw.get('alternateSet', 2)}: {_spirit_reading(alt_stats)} — "
                    "PoB2 defaults generic persistent buffs to 'Both' weapon sets simultaneously."
                )
            else:
                swap_warns.append(
                    f"PoB2 skill group #{alt_stats.calculated_skill_group} "
                    f"({alt_stats.main_skill}), {_spirit_reading(alt_stats)}. "
                    "Check which reservations are enabled on this set."
                )
        newly_uncapped = []
        alternate_resistances = _elemental_resistances(alt_stats)
        for rn, (base_r, base_missing) in _elemental_resistances(sust_stats).items():
            alt_r, alt_missing = alternate_resistances[rn]
            if (
                rn not in unknown_resists
                and base_missing == 0
                and alt_missing > 0
                and alt_r < base_r
            ):
                newly_uncapped.append(rn.lower())
                swap_warns.append(
                    f"Swapping to Weapon Set {ws_raw.get('alternateSet', 2)} "
                    f"uncaps {rn} Resistance ({base_r:g}% -> {alt_r:g}%)."
                )
        ehp_drop = (
            ((sust_stats.total_ehp - alt_stats.total_ehp) / sust_stats.total_ehp * 100.0)
            if sust_stats.total_ehp > 0
            else 0.0
        )
        if ehp_drop >= 20.0:
            swap_warns.append(
                f"Swapping to Weapon Set {ws_raw.get('alternateSet', 2)} cuts TotalEHP by "
                f"-{ehp_drop:.1f}% ({sust_stats.total_ehp:,.0f} -> {alt_stats.total_ehp:,.0f})."
            )
        weapon_swap_audit = WeaponSwapAudit(
            has_weapon_swap=True,
            active_set=int(ws_raw.get("activeSet") or 1),
            alternate_set=int(ws_raw.get("alternateSet") or 2),
            alternate_skill_group=alt_stats.calculated_skill_group,
            alternate_main_skill=alt_stats.main_skill,
            weapon_set1_passives=int(ws_raw.get("weaponSet1Passives") or 0),
            weapon_set2_passives=int(ws_raw.get("weaponSet2Passives") or 0),
            alternate_full_dps=round(alt_stats.effective_dps, 2),
            alternate_total_ehp=round(alt_stats.total_ehp, 2),
            ehp_drop_pct=round(ehp_drop, 2),
            alternate_spirit_calculated=alt_stats.spirit_calculated,
            alternate_spirit_total=alt_stats.spirit_total,
            alternate_spirit_reserved=alt_stats.spirit_reserved,
            alternate_spirit_unreserved=alt_stats.spirit_unreserved,
            alternate_attributes_met=alt_stats.attributes_met,
            alternate_resists={
                "fire": round(alt_stats.fire_resist, 1),
                "cold": round(alt_stats.cold_resist, 1),
                "lightning": round(alt_stats.lightning_resist, 1),
                "chaos": round(alt_stats.chaos_resist, 1),
            },
            newly_uncapped_resists=newly_uncapped,
            swap_warnings=swap_warns,
        )
        for sw in swap_warns:
            warnings.append(f"[WEAPON SWAP] {sw}")

    bottlenecks: list[str] = []
    bottleneck_codes: list[str] = []
    if duplicate_lineages:
        first_lin, first_locs = duplicate_lineages[0]
        bottleneck_codes.append("duplicate_lineage_support")
        bottlenecks.append(
            _loc(
                f"Illegal duplicate Lineage Support '{first_lin}' across {', '.join(first_locs)} "
                "(max 1 copy per character in PoE2).",
                f"重复装备血脉辅助「{first_lin}」（{'、'.join(first_locs)}），每角色限带 1 颗。",
            )
        )
    if weapon_swap_audit and weapon_swap_audit.swap_warnings:
        bottleneck_codes.append("weapon_swap_trap")
        bottlenecks.append(
            _loc(
                f"Weapon Swap Trap: {weapon_swap_audit.swap_warnings[0]}",
                f"切武器陷阱：{weapon_swap_audit.swap_warnings[0]}",
            )
        )
    neg_regen_risk = next((r for r in hc_risks if r.risk_id == "negative_life_regen"), None)
    if neg_regen_risk is not None:
        bottleneck_codes.append("negative_life_regen")
        bottlenecks.append(
            _loc(
                f"{neg_regen_risk.title} — offset life degen with regen, leech, "
                "or constant Life Flask.",
                f"{neg_regen_risk.title} — 建议通过生命回复、生命偷取或持续生命药剂抵消扣血。",
            )
        )
    tight_attrs = [f"{k.upper()} +{v}" for k, v in attr_margins.items() if 0 <= v <= 10]
    if tight_attrs:
        bottleneck_codes.append("thin_attribute_margin")
        bottlenecks.append(
            _loc(
                f"Razor-thin attribute margin ({', '.join(tight_attrs)}) — "
                "swapping jewelry/weapons may silently disable gems or armour.",
                f"属性余量极小（{'、'.join(tight_attrs)}），更换饰品或武器时可能导致技能或装备失效。",
            )
        )
    uncapped_ele = [
        f"{rn} {val:g}% / {val + missing:g}%"
        for rn, (val, missing) in _elemental_resistances(sust_stats).items()
        if missing > 0 and rn not in unknown_resists
    ]
    if uncapped_ele:
        bottleneck_codes.append("uncapped_elemental_resistances")
        bottlenecks.append(
            _loc(
                f"Cap Elemental Resistances first ({', '.join(uncapped_ele)}) "
                "via equipment or runes.",
                f"优先补满元素抗性（{'、'.join(uncapped_ele)}），可通过装备或符文解决。",
            )
        )
    if (
        not sust_stats.chaos_immune
        and "Chaos" not in unknown_resists
        and sust_stats.level >= 75
        and sust_stats.chaos_resist < 50.0
    ):
        bottleneck_codes.append("low_chaos_resist")
        bottlenecks.append(
            _loc(
                f"Low Chaos Resistance ({sust_stats.chaos_resist:.0f}%) — Chaos deals 2x to ES; "
                "prioritize Chaos Res on Amethyst Ring / Belt / Soul Cores.",
                f"混沌抗性偏低（{sust_stats.chaos_resist:.0f}%）——PoE2 混沌伤害对护盾造成双倍损耗，"
                "优先通过紫晶戒指、腰带或塔卡提灵魂核心补足。",
            )
        )
    if not sust_stats.mana_sustainable and sust_stats.mana_per_second_cost > 0:
        bottleneck_codes.append("unsustainable_mana")
        bottlenecks.append(
            _loc(
                f"Unsustainable Mana ({sust_stats.mana_regen:.0f}/s vs "
                f"{sust_stats.mana_per_second_cost:.0f}/s cost) — check `poe2 pob calc-breakdown "
                "ManaCost` or Mana Remnants / Efficiency support.",
                f"魔力续航不足（回复 {sust_stats.mana_regen:.0f}/秒 vs 消耗 "
                f"{sust_stats.mana_per_second_cost:.0f}/秒），建议排查耗蓝或补充魔力残片/降耗辅助。",
            )
        )
    if sust_stats.level >= 75 and sust_stats.phys_max_hit < 6000.0:
        bottleneck_codes.append("low_phys_max_hit")
        bottlenecks.append(
            _loc(
                f"Low Pinnacle Physical Max Hit ({sust_stats.phys_max_hit:,.0f} < 6,000) — "
                "run `poe2 pob hc-audit` for highest-EHP defensive passives/gear.",
                f"巅峰物理最大承伤过低（{sust_stats.phys_max_hit:,.0f} < 6,000），"
                "建议运行 `poe2 pob hc-audit` 排查高性价比防御天赋与装备。",
            )
        )
    if sust_stats.level >= 70 and 0.0 < sust_stats.movement_speed_mod < 1.2:
        bottleneck_codes.append("slow_mobility")
        bottlenecks.append(
            _loc(
                f"Slow map mobility ({(sust_stats.movement_speed_mod - 1.0) * 100:+.0f}% MS) — "
                "upgrade Boots MS (30–35%) or add a travel skill (Blink/Shattering Palm/Pounce).",
                f"刷图移速偏慢（{(sust_stats.movement_speed_mod - 1.0) * 100:+.0f}% 移速），"
                "建议升级高移速鞋子（30–35%）或携带位移技能。",
            )
        )
    if sust_stats.level >= 78 and sust_stats.item_rarity_pct > 165.0:
        bottleneck_codes.append("over_invested_iir")
        bottlenecks.append(
            _loc(
                f"Over-invested Player IIR ({sust_stats.item_rarity_pct:.0f}% > 150% soft cap) — "
                "PoE2 Item Rarity hits steep diminishing returns past ~125–150%; "
                "reclaim suffixes for DPS/EHP/MS.",
                f"物品稀有度（IIR {sust_stats.item_rarity_pct:.0f}%）超过 150% 边际软上限，"
                "可将溢出后缀转投伤害、防御或移速。",
            )
        )
    elif sust_stats.level >= 78 and 0.0 <= sust_stats.item_rarity_pct < 35.0:
        warning_codes.append("low_player_iir")
        warnings.append(
            _loc(
                f"Low Player Item Rarity ({sust_stats.item_rarity_pct:.0f}% IIR) — "
                "for endgame mapping (Breach/Wildwood/Expedition), targeting ~100–125% IIR "
                "on rings/helm gives the steepest drop-tier gain.",
                f"角色物品稀有度偏低（{sust_stats.item_rarity_pct:.0f}% IIR），"
                "终局刷图建议在戒指/头盔适当堆至约 100–125% IIR。",
            )
        )
    elif sust_stats.item_rarity_pct < 0.0:
        warning_codes.append("negative_player_iir")
        warnings.append(
            _loc(
                f"Negative Player Item Rarity ({sust_stats.item_rarity_pct:+.0f}% IIR) — "
                "configured for white/Exceptional ilvl 82 crafting-base farming "
                "rather than raw currency/unique drops.",
                f"角色物品稀有度为负（{sust_stats.item_rarity_pct:+.0f}% IIR），"
                "当前偏向刷白底/高物等底材而非通货与传奇掉落。",
            )
        )
    if total_dps_inf >= 30.0:
        top_culprit = stripped[0].flag if stripped else "config"
        bottleneck_codes.append("high_pob_inflation")
        bottlenecks.append(
            _loc(
                f"High PoB inflation (+{total_dps_inf:.0f}%, top culprit: {top_culprit}) — "
                "evaluate upgrades against sustainable Pinnacle DPS rather than padded tooltip.",
                f"PoB2 面板虚高明显（+{total_dps_inf:.0f}%，主因：{top_culprit}），"
                "请以脱水后的可持续巅峰秒伤评估换装收益。",
            )
        )
    if support_padding_flags:
        bottleneck_codes.append("support_padding")
        bottlenecks.append(support_padding_flags[0])

    buff_prov_raw = res.get("buffProvenance") or {}
    buff_provenance: dict[str, list[str]] = {
        str(k): [str(v) for v in vals]
        for k, vals in buff_prov_raw.items()
        if isinstance(vals, list) and vals
    }
    flag_to_prov = {
        "multiplierRage": "Rage",
        "usePowerCharges": "PowerCharges",
        "useFrenzyCharges": "FrenzyCharges",
        "conditionEnemyCriticalWeakness": "CriticalWeakness",
        "conditionEnemyLightningExposure": "Exposure",
        "conditionEnemyColdExposure": "Exposure",
        "conditionEnemyFireExposure": "Exposure",
    }
    for sf in stripped:
        pkey = flag_to_prov.get(sf.flag.removeprefix("config:"))
        if pkey and pkey in buff_provenance:
            sf.backed_by = list(buff_provenance[pkey])

    telem_raw = res.get("activeSkillTelemetry")
    active_skill_telemetry = None
    if isinstance(telem_raw, Mapping) and telem_raw.get("skillName"):
        active_skill_telemetry = ActiveSkillTelemetry(
            skill_name=str(telem_raw.get("skillName") or ""),
            totem_limit=int(telem_raw.get("totemLimit") or 0),
            triggered_by=(
                str(telem_raw["triggeredBy"]) if telem_raw.get("triggeredBy") else None
            ),
            trigger_rate_cap=round(float(telem_raw.get("triggerRateCap") or 0.0), 3),
            skill_trigger_rate=round(float(telem_raw.get("skillTriggerRate") or 0.0), 3),
            parts=[
                SkillPartTelemetry(
                    part_index=int(p.get("partIndex") or idx),
                    label=str(p.get("label") or f"Part {idx}"),
                    combined_dps=round(float(p.get("combinedDps") or 0.0), 2),
                    average_damage=round(float(p.get("averageDamage") or 0.0), 2),
                    speed=round(float(p.get("speed") or 0.0), 3),
                    hit_chance=round(float(p.get("hitChance") or 100.0), 1),
                )
                for idx, p in enumerate(telem_raw.get("parts") or [], start=1)
                if isinstance(p, Mapping)
            ],
        )
        if active_skill_telemetry.totem_limit > 1 and sust_stats.full_dps <= 0:
            warning_codes.append("totem_per_totem_dps")
            warnings.append(
                _loc(
                    f"Per-totem PoB2 DPS: active totem limit is "
                    f"{active_skill_telemetry.totem_limit} while FullDPS is not enabled — "
                    f"multiply single-totem DPS (~{sust_stats.effective_dps:,.0f}) by active "
                    "totems placed on boss.",
                    f"单图腾 PoB2 秒伤：当前图腾上限为 {active_skill_telemetry.totem_limit} "
                    f"且未启用 FullDPS，请将单图腾秒伤（约 {sust_stats.effective_dps:,.0f}）"
                    "乘以实战放置的图腾数量。",
                )
            )
        active_parts = [p for p in active_skill_telemetry.parts if p.combined_dps > 0]
        if len(active_parts) >= 2:
            part_summary = ", ".join(
                f"{p.label}: {p.combined_dps:,.0f}" for p in active_parts[:4]
            )
            warning_codes.append("multi_part_skill_dps")
            warnings.append(
                _loc(
                    f"Multi-part skill ({active_skill_telemetry.skill_name}: {part_summary}) — "
                    "sheet DPS reflects one part only; overlapping hits or combo stages may "
                    "scale real boss/clear damage higher.",
                    f"多段技能（{active_skill_telemetry.skill_name}：{part_summary}）——"
                    "面板秒伤仅反映其中一段，重叠命中或连段机制在实战首领/清图时可能更高。",
                )
            )

    if bool(res.get("hasHeadhunter")):
        warning_codes.append("unmodeled_headhunter_buffs")
        warnings.append(
            _loc(
                "Headhunter equipped — PoB2 cannot simulate dynamic rare-monster stolen "
                "modifiers; mapping DPS/speed/EHP will far exceed static boss sheet stats.",
                "已装备猎首（Headhunter）——PoB2 无法模拟动态偷取稀有怪词缀，实际刷图伤害"
                "/移速/有效生命远高于静态首领面板。",
            )
        )

    unmodeled_mechanics = _detect_unmodeled_poe2_mechanics(
        sust_stats,
        skills_info,
        has_headhunter=bool(res.get("hasHeadhunter")),
    )
    if has_reverie_life_flask:
        synergy_label = (
            f"Reverie + {reverie_flask_name} + {herbalism_gem}"
            if herbalism_gem
            else f"Reverie + {reverie_flask_name}"
        )
        herb_note = (
            f" {herbalism_gem} is exempt from fake-flask-uptime / padded-EHP warnings."
            if herbalism_gem
            else ""
        )
        herb_note_zh = (
            f" {herbalism_gem} 已豁免虚假药剂覆盖/虚高有效生命告警。"
            if herbalism_gem
            else ""
        )
        unmodeled_mechanics.append(
            UnmodeledMechanicWarning(
                code="reverie_constant_life_flask_synergy",
                skill_or_item=synergy_label,
                severity="info",
                reason=_loc(
                    f"Reverie applies non-unique Life Flask ({reverie_flask_name}) constantly — "
                    f"permanent Life Flask recovery synergy.{herb_note} Note: PoB2 does not "
                    "natively model Reverie's constant Life Flask or less-recovery modifiers in "
                    "sheet regen/EHP.",
                    f"Reverie 持续施加非传奇生命药剂（{reverie_flask_name}）的常驻回复联动。"
                    f"{herb_note_zh}注：PoB2 面板回复/有效生命未原生模拟 Reverie 常驻药剂"
                    "及降低回复词缀。",
                ),
            )
        )
    for um in unmodeled_mechanics:
        if um.code not in warning_codes:
            warning_codes.append(um.code)
            warnings.append(
                _loc(
                    f"Unmodeled PoB2 mechanic ({um.skill_or_item}): {um.reason}",
                    f"PoB2 未建模机制（{um.skill_or_item}）：{um.reason}",
                )
            )

    return DewateredAudit(
        slot_name=slot,
        configured_boss=res.get("configuredBoss"),
        audited_boss=res.get("auditedBoss"),
        raw_stats=raw_stats,
        sustainable_pinnacle_stats=sust_stats,
        dps_inflation_pct=round(total_dps_inf, 2),
        ehp_inflation_pct=round(total_ehp_inf, 2),
        stripped_flags=stripped,
        unparsed_modifiers=filtered_unparsed,
        skill_weapon_sets=skill_weapon_sets,
        spirit_reservations=spirit_reservations,
        unselected_quest_rewards=unselected_quests,
        active_skill_telemetry=active_skill_telemetry,
        buff_provenance=buff_provenance,
        unmodeled_mechanics=unmodeled_mechanics,
        warnings=warnings,
        warning_codes=list(dict.fromkeys(warning_codes)),
        bottlenecks=[] if needs_skill_confirmation else bottlenecks[:6],
        bottleneck_codes=[] if needs_skill_confirmation else bottleneck_codes[:6],
        hc_rip_risks=hc_risks,
        attribute_margins=attr_margins,
        resist_overcaps=resist_overcaps,
        inactive_bonded_items=inactive_bonded_items,
        vaal_limb_audit=vaal_limb_audit,
        weapon_swap_audit=weapon_swap_audit,
        pinnacle_ready=pinnacle_ready,
    )
