# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.models.builds import (
    BuildSlotComparison,
    BuildStats,
    EquipmentSlotDiff,
    GoldRespecEstimate,
    ItemUpgradeDiff,
    SkillGroupDiff,
    SlotStatWeights,
    StatWeightEntry,
)
from poe2brain.models.common import Poe2Model
from poe2brain.models.trade import TradeListing
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.cn import normalize_item_text_for_pob2

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


# Exact PoE2 Patch 0.5.5 GoldRespecPrices.dat (Levels 1..100) from PoB2 v0.23.1 Data/Misc.lua.
GOLD_RESPEC_PRICES_0_5_5: tuple[int, ...] = (
    15,
    19,
    25,
    31,
    39,
    46,
    60,
    73,
    85,
    98,
    113,
    128,
    145,
    163,
    182,
    211,
    225,
    241,
    257,
    273,
    290,
    308,
    326,
    344,
    364,
    384,
    404,
    425,
    447,
    470,
    493,
    517,
    542,
    567,
    593,
    620,
    648,
    676,
    706,
    736,
    767,
    799,
    832,
    866,
    900,
    936,
    973,
    1010,
    1049,
    1089,
    1130,
    1172,
    1215,
    1259,
    1304,
    1351,
    1399,
    1448,
    1498,
    1550,
    1603,
    1657,
    1713,
    1770,
    1829,
    1889,
    1950,
    2014,
    2078,
    2145,
    2213,
    2282,
    2354,
    2427,
    2502,
    2578,
    2657,
    2737,
    2820,
    2904,
    3089,
    3281,
    3480,
    3686,
    3899,
    4120,
    4349,
    4585,
    4829,
    5081,
    5509,
    5952,
    6412,
    6889,
    7383,
    7895,
    8425,
    8974,
    9542,
    10129,
)

ASCENDANCY_RESPEC_MULTIPLIER_0_5_5: int = 5
ATLAS_PASSIVE_RESPEC_GOLD_0_5_5: int = 5000


def estimate_poe2_gold_respec(
    level: int,
    *,
    refunded_passives: int = 0,
    refunded_ascendancy: int = 0,
    allocated_new: int = 0,
) -> GoldRespecEstimate:
    """Compute exact PoE2 Patch 0.5.5 Gold respec cost (Orbs of Regret do not exist in PoE2)."""
    clamped_lvl = max(1, min(100, int(level)))
    per_passive = GOLD_RESPEC_PRICES_0_5_5[clamped_lvl - 1]
    per_asc = per_passive * ASCENDANCY_RESPEC_MULTIPLIER_0_5_5
    ref_p = max(0, int(refunded_passives))
    ref_a = max(0, int(refunded_ascendancy))
    alloc_n = max(0, int(allocated_new))
    total_gold = ref_p * per_passive + ref_a * per_asc
    note = (
        f"Level {clamped_lvl}: {per_passive:,} Gold/passive refund, "
        f"{per_asc:,} Gold/Ascendancy refund (5x); allocating unspent points costs 0 Gold "
        "(Orbs of Regret do not exist in PoE2 0.5.5)."
    )
    return GoldRespecEstimate(
        character_level=clamped_lvl,
        gold_per_passive_point=per_passive,
        gold_per_ascendancy_point=per_asc,
        refunded_passive_points=ref_p,
        refunded_ascendancy_points=ref_a,
        allocated_new_points=alloc_n,
        total_gold_cost=total_gold,
        atlas_respec_gold_per_point=ATLAS_PASSIVE_RESPEC_GOLD_0_5_5,
        note=note,
    )


class LiveUpgradeCandidate(Poe2Model):
    rank: int
    listing: TradeListing
    trade_url: str
    upgrade_diff: ItemUpgradeDiff
    raw_full_dps_delta: float | None = None
    raw_total_ehp_delta: float | None = None
    top_off_applied: list[str] = Field(default_factory=list)
    top_off_cost_exalted: float = 0.0
    effective_total_cost_exalted: float | None = None
    dps_gain_per_exalted: float | None = None
    ehp_gain_per_exalted: float | None = None
    warnings: list[str] = Field(default_factory=list)


class LiveSlotUpgradeReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    build_slot: str = "main"
    equipment_slot: str
    metric: str = "FullDPS"
    max_price_exalted: float | None = None
    securable_only: bool = True
    normalize_craft_topoff: bool = True
    query_id: str | None = None
    trade_url: str | None = None
    total_market_matches: int = 0
    slot_weights: SlotStatWeights
    candidates: list[LiveUpgradeCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


_RAW_SPIRIT_PROP_RE = re.compile(r"^Spirit:\s*(\d+)", re.IGNORECASE | re.MULTILINE)
_RAW_SPIRIT_MOD_RE = re.compile(r"(?<!-)\+(\d+)\s+to\s+Spirit\b", re.IGNORECASE)
_MANGLED_LABEL_RE = re.compile(r"\?{2,}|\ufffd")


def _extract_item_nameplate(item_text: str | None) -> tuple[str | None, str | None]:
    """Extract `(title, base_name)` from PoB2 or clipboard item text preserving UTF-8."""
    if not item_text:
        return None, None
    lines = [ln.strip() for ln in item_text.replace("\r\n", "\n").splitlines()]
    rarity_idx: int | None = None
    for idx, ln in enumerate(lines):
        if ln.lower().startswith("rarity:"):
            rarity_idx = idx
            break
    if rarity_idx is None:
        return None, None
    nameplate: list[str] = []
    for ln in lines[rarity_idx + 1 :]:
        if not ln:
            continue
        if ln == "--------" or ":" in ln:
            break
        nameplate.append(ln)
        if len(nameplate) >= 2:
            break
    if len(nameplate) >= 2:
        return nameplate[0], nameplate[1]
    if len(nameplate) == 1:
        return nameplate[0], None
    return None, None


def _clean_candidate_label(
    raw_label: Any,
    item_text: str | None,
    *,
    base_name: Any = None,
) -> str | None:
    """Replace Lua ASCII-sanitized `?`-mangled labels with the clean UTF-8 item title."""
    lbl_str = str(raw_label).strip() if raw_label not in (None, "") else None
    if lbl_str and not _MANGLED_LABEL_RE.search(lbl_str):
        return lbl_str
    title, parsed_base = _extract_item_nameplate(item_text)
    base_str = parsed_base
    if not base_str and base_name not in (None, ""):
        cand_base = str(base_name).strip()
        if cand_base and not _MANGLED_LABEL_RE.search(cand_base):
            base_str = cand_base
    if title and base_str and title != base_str:
        return f"{title}, {base_str}"
    if title:
        return title
    if base_str:
        return base_str
    return lbl_str


def _equipped_slot_spirit(
    service: BuildService,
    slot_name: str,
    build_slot: str,
    items: Sequence[Mapping[str, Any]],
) -> int:
    equipped = next(
        (it for it in items if isinstance(it, Mapping) and str(it.get("slot") or "") == slot_name),
        None,
    )
    if equipped is None:
        return 0

    item_names = {
        str(equipped.get(k) or "").strip()
        for k in ("name", "title")
        if str(equipped.get(k) or "").strip()
    }
    slot_tag = f"({slot_name})"
    try:
        cb = service.explain_calc("Spirit", slot=build_slot)
        total = 0.0
        for mod in cb.modifiers:
            if mod.stat_name != "Spirit" or mod.mod_type != "BASE":
                continue
            if not isinstance(mod.value, (int, float)):
                continue
            label = mod.source_label.strip()
            if slot_tag in label or label in item_names:
                total += float(mod.value)
        if total > 0:
            return int(round(total))
    except Exception:
        pass

    raw_text = str(equipped.get("raw") or "")
    if not raw_text:
        return 0
    prop_match = _RAW_SPIRIT_PROP_RE.search(raw_text)
    prop_val = int(prop_match.group(1)) if prop_match else 0
    mod_sum = sum(int(m.group(1)) for m in _RAW_SPIRIT_MOD_RE.finditer(raw_text))
    return prop_val + mod_sum if prop_val else mod_sum


def _to_item_upgrade_diff(
    raw: Mapping[str, Any],
    *,
    item_text: str | None = None,
    price_exalted: float | None = None,
) -> ItemUpgradeDiff:
    before = raw.get("before") or {}
    after = raw.get("after") or {}
    delta = raw.get("delta") or {}
    pct = raw.get("pctChange") or {}

    full_before = float(before["EffectiveDPS"])
    full_after = float(after["EffectiveDPS"])
    full_delta = full_after - full_before
    full_pct = float(pct["EffectiveDPS"])

    ehp_delta = float(delta.get("TotalEHP") or 0.0)
    dps_per_ex: float | None = None
    ehp_per_ex: float | None = None
    if price_exalted is not None and price_exalted > 0:
        dps_per_ex = round(full_delta / price_exalted, 4)
        ehp_per_ex = round(ehp_delta / price_exalted, 4)

    warnings = [str(w) for w in (raw.get("warnings") or []) if str(w).strip()]
    sp_before_raw = before.get("SpiritUnreserved")
    spirit_unreserved_before: int | None = (
        int(round(float(sp_before_raw))) if sp_before_raw is not None else None
    )
    sp_after_raw = after.get("SpiritUnreserved")
    spirit_unreserved_after: int | None = (
        int(round(float(sp_after_raw))) if sp_after_raw is not None else None
    )
    spirit_already_overflowing = (
        spirit_unreserved_before is not None and spirit_unreserved_before < 0
    )
    if spirit_unreserved_after is not None:
        if spirit_unreserved_before is not None:
            breaks_spirit = (spirit_unreserved_after < 0) and (
                spirit_unreserved_before >= 0
                or spirit_unreserved_after < spirit_unreserved_before
            )
        else:
            breaks_spirit = spirit_unreserved_after < 0
    else:
        breaks_spirit = any("insufficient spirit" in w.lower() for w in warnings)

    uncaps_resists = False
    saw_any_resist = False
    for elem in ("Fire", "Cold", "Lightning"):
        b_miss = before.get(f"Missing{elem}Resist")
        a_miss = after.get(f"Missing{elem}Resist")
        if b_miss is not None and a_miss is not None:
            saw_any_resist = True
            if float(a_miss) > 0.0 and float(a_miss) > float(b_miss):
                uncaps_resists = True
                break
        else:
            b_res = before.get(f"{elem}Resist")
            a_res = after.get(f"{elem}Resist")
            if a_res is not None:
                saw_any_resist = True
                if float(a_res) < 75.0 and (b_res is None or float(a_res) < float(b_res)):
                    uncaps_resists = True
                    break
    if not saw_any_resist:
        uncaps_resists = any("resistance uncapped" in w.lower() for w in warnings)

    breaks_attrs = any("unmet " in w.lower() and "requirement" in w.lower() for w in warnings)
    for attr_key, attr_label in (
        ("Str", "Strength"),
        ("Dex", "Dexterity"),
        ("Int", "Intelligence"),
    ):
        a_have = after.get(attr_key)
        a_req = after.get(f"Req{attr_key}")
        if a_have is None or a_req is None:
            continue
        a_have_i = int(round(float(a_have)))
        a_req_i = int(round(float(a_req)))
        a_def = max(0, a_req_i - a_have_i)
        b_have = before.get(attr_key)
        b_req = before.get(f"Req{attr_key}")
        if b_have is not None and b_req is not None:
            b_def = max(0, int(round(float(b_req))) - int(round(float(b_have))))
        else:
            b_def = 0
        if a_def > 0 and (b_def == 0 or a_def > b_def):
            breaks_attrs = True
            if not any(
                "unmet " in w.lower() and attr_label.lower() in w.lower() for w in warnings
            ):
                warnings.append(
                    f"Unmet build {attr_label} requirement after swap "
                    f"({a_req_i} required, {a_have_i} available)"
                )

    is_brick = breaks_spirit or uncaps_resists or breaks_attrs

    cand_info = raw.get("candidate") or {}
    raw_label = raw.get("label") or cand_info.get("name") or raw.get("id")
    label = _clean_candidate_label(
        raw_label,
        item_text,
        base_name=cand_info.get("baseName"),
    )

    return ItemUpgradeDiff(
        equipment_slot=str(raw.get("targetSlot") or "Unknown"),
        candidate_label=label,
        candidate_item_text=item_text,
        price_exalted=price_exalted,
        full_dps_before=full_before,
        full_dps_after=full_after,
        full_dps_delta=full_delta,
        full_dps_pct=full_pct,
        total_dps_before=float(before.get("TotalDPS") or 0.0),
        total_dps_after=float(after.get("TotalDPS") or 0.0),
        total_dps_pct=float(pct.get("TotalDPS") or 0.0),
        total_ehp_before=float(before.get("TotalEHP") or 0.0),
        total_ehp_after=float(after.get("TotalEHP") or 0.0),
        total_ehp_delta=ehp_delta,
        total_ehp_pct=float(pct.get("TotalEHP") or 0.0),
        life_delta=float(delta.get("Life") or 0.0),
        es_delta=float(delta.get("EnergyShield") or 0.0),
        mana_delta=float(delta.get("Mana") or 0.0),
        spirit_unreserved_delta=int(round(float(delta.get("SpiritUnreserved") or 0.0))),
        spirit_unreserved_after=spirit_unreserved_after,
        spirit_already_overflowing=spirit_already_overflowing,
        breaks_spirit=breaks_spirit,
        breaks_attrs=breaks_attrs,
        uncaps_resists=uncaps_resists,
        is_brick=is_brick,
        phys_max_hit_delta=float(delta.get("PhysicalMaximumHitTaken") or 0.0),
        elemental_max_hit_delta=float(delta.get("ElementalMaximumHitTaken") or 0.0),
        chaos_max_hit_delta=float(delta.get("ChaosMaximumHitTaken") or 0.0),
        resist_deltas={
            "fire": float(delta.get("FireResist") or 0.0),
            "cold": float(delta.get("ColdResist") or 0.0),
            "lightning": float(delta.get("LightningResist") or 0.0),
            "chaos": float(delta.get("ChaosResist") or 0.0),
        },
        dps_per_exalted=dps_per_ex,
        ehp_per_exalted=ehp_per_ex,
        warnings=warnings,
    )


def _classify_topoff_slot_profile(
    equipment_slot: str,
    base_type: str,
) -> tuple[int, str | None, str | None]:
    """Return `(max_artificer_sockets, quality_currency, greater_iron_rune_mod_line)`."""
    low_slot = equipment_slot.strip().lower()
    low_base = base_type.strip().lower()

    if any(
        tok in low_slot or tok in low_base
        for tok in ("ring", "amulet", "belt", "quiver", "flask", "charm", "jewel", "sceptre")
    ):
        return 0, None, None

    if "body" in low_slot:
        return 2, "Armourer's Scrap", "18% increased Armour, Evasion and Energy Shield"

    if any(tok in low_slot for tok in ("helmet", "gloves", "boots")) or any(
        tok in low_base for tok in ("shield", "buckler", "focus", "targe", "crest")
    ):
        return 1, "Armourer's Scrap", "18% increased Armour, Evasion and Energy Shield"

    if "quarterstaff" in low_base or any(
        tok in low_base
        for tok in (
            "bow",
            "crossbow",
            "greathammer",
            "greatmace",
            "two hand",
            "maul",
            "greatsword",
            "longsword",
            "greataxe",
            "poleaxe",
        )
    ):
        return 2, "Blacksmith's Whetstone", "18% increased Physical Damage"

    if "staff" in low_base:
        return 2, None, "30% increased Spell Damage"

    if "wand" in low_base:
        return 1, None, "30% increased Spell Damage"

    if "weapon" in low_slot or any(
        tok in low_base
        for tok in ("mace", "spear", "sword", "axe", "dagger", "claw", "flail", "talon")
    ):
        return 1, "Blacksmith's Whetstone", "18% increased Physical Damage"

    return 0, None, None


def _synthesize_topoff_pob_item_text(
    pob_text: str,
    *,
    equipment_slot: str,
    base_type: str,
    corrupted: bool,
) -> tuple[str, list[str], dict[str, int]]:
    """Virtually top off an uncorrupted (or empty-socket corrupted) PoB2 item with
    `Quality: 20` and `Greater Iron Rune` sockets so raw market listings compete fairly
    against pre-qualitied/pre-socketed listings.
    """
    if not pob_text.strip():
        return pob_text, [], {}

    max_sockets, qual_currency, rune_mod_line = _classify_topoff_slot_profile(
        equipment_slot, base_type
    )
    if max_sockets == 0 and qual_currency is None:
        return pob_text, [], {}

    lines = pob_text.splitlines()
    cur_quality = 0
    quality_line_idx: int | None = None
    cur_sockets = 0
    sockets_line_idx: int | None = None
    implicits_line_idx: int | None = None
    implicits_count = 0
    rune_spec_indices: list[int] = []
    rune_mod_count = 0

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("Quality:"):
            quality_line_idx = idx
            m_q = re.search(r"\d+", stripped)
            if m_q:
                cur_quality = int(m_q.group(0))
        elif stripped.startswith("Sockets:"):
            sockets_line_idx = idx
            cur_sockets = stripped.split(":", 1)[1].count("S")
        elif stripped.startswith("Rune:"):
            rune_spec_indices.append(idx)
        elif stripped.startswith("Implicits:"):
            implicits_line_idx = idx
            m_imp = re.search(r"\d+", stripped)
            if m_imp:
                implicits_count = int(m_imp.group(0))
        elif stripped.startswith("{rune}"):
            rune_mod_count += 1

    existing_filled_runes = max(len(rune_spec_indices), rune_mod_count)
    applied: list[str] = []
    materials: dict[str, int] = {}
    out_lines = list(lines)

    header_insert_idx = (
        implicits_line_idx if implicits_line_idx is not None else min(3, len(out_lines))
    )

    if not corrupted and qual_currency is not None and cur_quality < 20:
        qual_needed = 20 - cur_quality
        if quality_line_idx is not None:
            out_lines[quality_line_idx] = "Quality: 20"
        else:
            out_lines.insert(header_insert_idx, "Quality: 20")
            header_insert_idx += 1
            if sockets_line_idx is not None and sockets_line_idx >= header_insert_idx - 1:
                sockets_line_idx += 1
            if implicits_line_idx is not None:
                implicits_line_idx += 1
            rune_spec_indices = [
                ri + 1 if ri >= header_insert_idx - 1 else ri for ri in rune_spec_indices
            ]
        materials[qual_currency] = qual_needed
        applied.append(f"Quality {cur_quality}% -> 20% ({qual_needed}x {qual_currency})")

    target_sockets = cur_sockets if corrupted else max(cur_sockets, max_sockets)
    artificers_needed = 0 if corrupted else max(0, target_sockets - cur_sockets)
    empty_rune_slots = max(0, target_sockets - existing_filled_runes) if rune_mod_line else 0

    if artificers_needed > 0:
        materials["Artificer's Orb"] = artificers_needed
        applied.append(f"+{artificers_needed}x Artificer's Orb")

    if empty_rune_slots > 0 and rune_mod_line:
        sock_line = "Sockets: " + " ".join(["S"] * target_sockets)
        if sockets_line_idx is not None:
            out_lines[sockets_line_idx] = sock_line
            rune_insert_at = (
                rune_spec_indices[-1] + 1 if rune_spec_indices else sockets_line_idx + 1
            )
        else:
            ins_at = implicits_line_idx if implicits_line_idx is not None else header_insert_idx
            out_lines.insert(ins_at, sock_line)
            if implicits_line_idx is not None:
                implicits_line_idx += 1
            rune_insert_at = ins_at + 1

        if rune_mod_count > 0 and not rune_spec_indices and implicits_line_idx is not None:
            out_lines[implicits_line_idx] = f"Implicits: {implicits_count + empty_rune_slots}"
            for _ in range(empty_rune_slots):
                out_lines.insert(implicits_line_idx + 1, f"{{rune}}{rune_mod_line}")
        else:
            for _ in range(empty_rune_slots):
                out_lines.insert(rune_insert_at, "Rune: Greater Iron Rune")
                rune_insert_at += 1

        materials["Greater Iron Rune"] = empty_rune_slots
        applied.append(f"+{empty_rune_slots}x Greater Iron Rune ({rune_mod_line})")

    return "\n".join(out_lines), applied, materials


def estimate_gold_respec_cost(
    service: BuildService,
    level: int | None = None,
    *,
    refunded_passives: int = 0,
    refunded_ascendancy: int = 0,
    allocated_new: int = 0,
    slot: str = "main",
) -> GoldRespecEstimate:
    eff_level = level if level is not None else service.get_stats(slot=slot).level
    return estimate_poe2_gold_respec(
        eff_level,
        refunded_passives=refunded_passives,
        refunded_ascendancy=refunded_ascendancy,
        allocated_new=allocated_new,
    )


def compare_slots(
    service: BuildService,
    slot_a: str,
    slot_b: str,
    *,
    dewater: bool = False,
) -> BuildSlotComparison:
    """Compare two loaded PoB2 slots (e.g. early league vs current) across stats, gear,
    skills/supports, passives/keystones, and exact PoE2 0.5.5 Gold respec cost.
    """
    insp_a = service.inspect_build(slot_a, include_item_raw=True)
    insp_b = service.inspect_build(slot_b, include_item_raw=True)

    stats_a: BuildStats = insp_a["stats"]
    stats_b: BuildStats = insp_b["stats"]
    if dewater:
        stats_a = service.audit_build(slot_a, apply_dewater=False).sustainable_pinnacle_stats
        stats_b = service.audit_build(slot_b, apply_dewater=False).sustainable_pinnacle_stats

    eff_a = stats_a.full_dps if stats_a.full_dps > 0 else stats_a.effective_dps
    eff_b = stats_b.full_dps if stats_b.full_dps > 0 else stats_b.effective_dps
    eff_delta = round(eff_b - eff_a, 2)
    eff_pct = (
        round((eff_delta / eff_a) * 100.0, 2) if eff_a > 0 else (100.0 if eff_b > 0 else 0.0)
    )

    ehp_a = stats_a.total_ehp
    ehp_b = stats_b.total_ehp
    ehp_delta = round(ehp_b - ehp_a, 2)
    ehp_pct = (
        round((ehp_delta / ehp_a) * 100.0, 2) if ehp_a > 0 else (100.0 if ehp_b > 0 else 0.0)
    )

    stat_deltas = {
        "life": round(stats_b.life - stats_a.life, 2),
        "energy_shield": round(stats_b.energy_shield - stats_a.energy_shield, 2),
        "mana": round(stats_b.mana - stats_a.mana, 2),
        "mana_regen": round(stats_b.mana_regen - stats_a.mana_regen, 2),
        "spirit_total": float(stats_b.spirit_total - stats_a.spirit_total),
        "spirit_unreserved": float(stats_b.spirit_unreserved - stats_a.spirit_unreserved),
        "phys_max_hit": round(stats_b.phys_max_hit - stats_a.phys_max_hit, 2),
        "fire_max_hit": round(stats_b.fire_max_hit - stats_a.fire_max_hit, 2),
        "cold_max_hit": round(stats_b.cold_max_hit - stats_a.cold_max_hit, 2),
        "lightning_max_hit": round(stats_b.lightning_max_hit - stats_a.lightning_max_hit, 2),
        "chaos_max_hit": round(stats_b.chaos_max_hit - stats_a.chaos_max_hit, 2),
        "armour": round(stats_b.armour - stats_a.armour, 2),
        "evasion": round(stats_b.evasion - stats_a.evasion, 2),
        "evade_chance": round(stats_b.evade_chance - stats_a.evade_chance, 2),
        "deflect_chance": round(stats_b.deflect_chance - stats_a.deflect_chance, 2),
        "effective_block_chance": round(
            stats_b.effective_block_chance - stats_a.effective_block_chance, 2
        ),
    }

    items_a = {
        str(it["slot"]): it
        for it in insp_a["items"]
        if isinstance(it, Mapping) and it.get("slot")
    }
    items_b = {
        str(it["slot"]): it
        for it in insp_b["items"]
        if isinstance(it, Mapping) and it.get("slot")
    }
    all_eq_slots = list(dict.fromkeys([*items_a.keys(), *items_b.keys()]))

    def _clean_item_title(it: Mapping[str, Any]) -> str:
        raw_nm = str(it.get("title") or it.get("name") or "").strip()
        base_nm = str(it.get("baseName") or "").strip()
        if raw_nm and base_nm and raw_nm.endswith(f", {base_nm}"):
            return raw_nm[: -(len(base_nm) + 2)].strip()
        return raw_nm or base_nm

    def _item_lines(item: Mapping[str, Any]) -> list[str]:
        return [line for line in item["raw"].splitlines() if not line.startswith("Unique ID:")]

    uniques_a = {
        _clean_item_title(it)
        for it in items_a.values()
        if str(it.get("rarity") or "").upper() == "UNIQUE" and _clean_item_title(it)
    }
    uniques_b = {
        _clean_item_title(it)
        for it in items_b.values()
        if str(it.get("rarity") or "").upper() == "UNIQUE" and _clean_item_title(it)
    }
    added_uniques = sorted(uniques_b - uniques_a)
    removed_uniques = sorted(uniques_a - uniques_b)

    equipment_changes: list[EquipmentSlotDiff] = []
    for eq_slot in all_eq_slots:
        ia = items_a.get(eq_slot)
        ib = items_b.get(eq_slot)
        if ia is None and ib is not None:
            equipment_changes.append(
                EquipmentSlotDiff(
                    equipment_slot=eq_slot,
                    after_name=str(ib.get("name") or "") or None,
                    after_base=str(ib.get("baseName") or "") or None,
                    after_rarity=str(ib.get("rarity") or "") or None,
                    change_type="added",
                )
            )
        elif ia is not None and ib is None:
            equipment_changes.append(
                EquipmentSlotDiff(
                    equipment_slot=eq_slot,
                    before_name=str(ia.get("name") or "") or None,
                    before_base=str(ia.get("baseName") or "") or None,
                    before_rarity=str(ia.get("rarity") or "") or None,
                    change_type="removed",
                )
            )
        elif ia is not None and ib is not None:
            sig_a = (ia.get("name"), ia.get("baseName"), ia.get("rarity"))
            sig_b = (ib.get("name"), ib.get("baseName"), ib.get("rarity"))
            change_type: Literal["replaced", "modified", "unchanged"] = "replaced"
            if sig_a == sig_b:
                change_type = "modified" if _item_lines(ia) != _item_lines(ib) else "unchanged"
            equipment_changes.append(
                EquipmentSlotDiff(
                    equipment_slot=eq_slot,
                    before_name=str(ia.get("name") or "") or None,
                    before_base=str(ia.get("baseName") or "") or None,
                    before_rarity=str(ia.get("rarity") or "") or None,
                    after_name=str(ib.get("name") or "") or None,
                    after_base=str(ib.get("baseName") or "") or None,
                    after_rarity=str(ib.get("rarity") or "") or None,
                    change_type=change_type,
                )
            )

    def _index_skill_groups(
        skills_blk: Mapping[str, Any],
    ) -> dict[str, tuple[int | None, set[str]]]:
        out_map: dict[str, tuple[int | None, set[str]]] = {}
        for grp in skills_blk.get("socketGroups") or []:
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            gems = [
                g
                for g in (grp.get("gems") or [])
                if isinstance(g, Mapping) and g.get("enabled", True)
            ]
            act_name = grp.get("mainActiveSkillName")
            act_lvl: int | None = None
            supps: set[str] = set()
            for g in gems:
                g_nm = str(g.get("name") or "").strip()
                if not g_nm:
                    continue
                if g.get("isSupport"):
                    supps.add(g_nm)
                elif act_lvl is None:
                    if not act_name:
                        act_name = g_nm
                    act_lvl = int(g.get("level") or 1)
            if isinstance(act_name, str) and act_name:
                prev = out_map.get(act_name)
                if prev is None:
                    out_map[act_name] = (act_lvl, supps)
                else:
                    out_map[act_name] = (
                        max(act_lvl or 0, prev[0] or 0) or None,
                        prev[1] | supps,
                    )
        return out_map

    sk_a = _index_skill_groups(insp_a["skills"])
    sk_b = _index_skill_groups(insp_b["skills"])
    added_skills = sorted(set(sk_b) - set(sk_a))
    removed_skills = sorted(set(sk_a) - set(sk_b))
    skill_changes: list[SkillGroupDiff] = []
    for sk_nm in dict.fromkeys([*sk_a.keys(), *sk_b.keys()]):
        if sk_nm in sk_b and sk_nm not in sk_a:
            lvl_b, sup_b = sk_b[sk_nm]
            skill_changes.append(
                SkillGroupDiff(
                    active_skill=sk_nm,
                    change_type="added",
                    added_supports=sorted(sup_b),
                    level_after=lvl_b,
                )
            )
        elif sk_nm in sk_a and sk_nm not in sk_b:
            lvl_a, sup_a = sk_a[sk_nm]
            skill_changes.append(
                SkillGroupDiff(
                    active_skill=sk_nm,
                    change_type="removed",
                    removed_supports=sorted(sup_a),
                    level_before=lvl_a,
                )
            )
        else:
            lvl_a, sup_a = sk_a[sk_nm]
            lvl_b, sup_b = sk_b[sk_nm]
            add_s = sorted(sup_b - sup_a)
            rem_s = sorted(sup_a - sup_b)
            changed = bool(add_s or rem_s or lvl_a != lvl_b)
            skill_changes.append(
                SkillGroupDiff(
                    active_skill=sk_nm,
                    change_type="modified" if changed else "unchanged",
                    added_supports=add_s,
                    removed_supports=rem_s,
                    level_before=lvl_a,
                    level_after=lvl_b,
                )
            )

    tree_a = insp_a["tree"]
    tree_b = insp_b["tree"]
    ks_a = {
        str(n["name"])
        for n in (tree_a.get("keystones") or [])
        if isinstance(n, Mapping) and n.get("name")
    }
    ks_b = {
        str(n["name"])
        for n in (tree_b.get("keystones") or [])
        if isinstance(n, Mapping) and n.get("name")
    }
    not_a = {
        str(n["name"])
        for n in (tree_a.get("notables") or [])
        if isinstance(n, Mapping) and n.get("name")
    }
    not_b = {
        str(n["name"])
        for n in (tree_b.get("notables") or [])
        if isinstance(n, Mapping) and n.get("name")
    }

    asc_map_a = {
        int(n["id"]): str(n.get("name") or "")
        for n in (tree_a.get("ascendancyNodes") or [])
        if isinstance(n, Mapping)
        and isinstance(n.get("id"), int)
        and n.get("type") != "AscendClassStart"
    }
    asc_map_b = {
        int(n["id"]): str(n.get("name") or "")
        for n in (tree_b.get("ascendancyNodes") or [])
        if isinstance(n, Mapping)
        and isinstance(n.get("id"), int)
        and n.get("type") != "AscendClassStart"
    }
    asc_names_a = {nm for nm in asc_map_a.values() if nm}
    asc_names_b = {nm for nm in asc_map_b.values() if nm}

    alloc_ids_a = {
        int(nid) for nid in (tree_a.get("allocatedNodeIds") or []) if int(nid) < 65536
    }
    alloc_ids_b = {
        int(nid) for nid in (tree_b.get("allocatedNodeIds") or []) if int(nid) < 65536
    }
    removed_ids = alloc_ids_a - alloc_ids_b
    added_ids = alloc_ids_b - alloc_ids_a
    refunded_asc = len(removed_ids & set(asc_map_a.keys()))
    refunded_passives = max(0, len(removed_ids) - refunded_asc)

    respec_est = estimate_poe2_gold_respec(
        max(stats_a.level, stats_b.level),
        refunded_passives=refunded_passives,
        refunded_ascendancy=refunded_asc,
        allocated_new=len(added_ids),
    )

    return BuildSlotComparison(
        slot_a=slot_a,
        slot_b=slot_b,
        dewatered=dewater,
        stats_a=stats_a,
        stats_b=stats_b,
        level_delta=stats_b.level - stats_a.level,
        effective_dps_before=round(eff_a, 2),
        effective_dps_after=round(eff_b, 2),
        effective_dps_delta=eff_delta,
        effective_dps_pct=eff_pct,
        total_ehp_before=round(ehp_a, 2),
        total_ehp_after=round(ehp_b, 2),
        total_ehp_delta=ehp_delta,
        total_ehp_pct=ehp_pct,
        stat_deltas=stat_deltas,
        added_uniques=added_uniques,
        removed_uniques=removed_uniques,
        equipment_changes=equipment_changes,
        added_skills=added_skills,
        removed_skills=removed_skills,
        skill_changes=skill_changes,
        added_keystones=sorted(ks_b - ks_a),
        removed_keystones=sorted(ks_a - ks_b),
        added_notables=sorted(not_b - not_a),
        removed_notables=sorted(not_a - not_b),
        added_ascendancy_nodes=sorted(asc_names_b - asc_names_a),
        removed_ascendancy_nodes=sorted(asc_names_a - asc_names_b),
        passive_nodes_added_count=len(added_ids),
        passive_nodes_removed_count=len(removed_ids),
        respec_estimate=respec_est,
    )


def diff_item(
    service: BuildService,
    item_text: str,
    *,
    target_slot: str | None = None,
    slot: str = "main",
    label: str | None = None,
    price_exalted: float | None = None,
) -> ItemUpgradeDiff:
    pob_item_text = normalize_item_text_for_pob2(item_text)
    params: dict[str, Any] = {"slot": slot, "itemText": pob_item_text}
    if target_slot is not None:
        params["targetSlot"] = target_slot
    if label is not None:
        params["label"] = label
    raw = service.bridge.call("diff_item", params)
    return _to_item_upgrade_diff(raw, item_text=pob_item_text, price_exalted=price_exalted)


def diff_items_batch(
    service: BuildService,
    items: Sequence[Mapping[str, Any] | str],
    *,
    target_slot: str | None = None,
    slot: str = "main",
) -> list[ItemUpgradeDiff]:
    normalized: list[dict[str, Any]] = []
    prices_by_idx: dict[int, float | None] = {}
    texts_by_idx: dict[int, str] = {}

    for idx, entry in enumerate(items, start=1):
        if isinstance(entry, str):
            item_txt = normalize_item_text_for_pob2(entry)
            req: dict[str, Any] = {"id": str(idx), "itemText": item_txt}
            if target_slot is not None:
                req["targetSlot"] = target_slot
            prices_by_idx[idx] = None
            texts_by_idx[idx] = item_txt
        else:
            raw_txt = str(
                entry.get("itemText")
                or entry.get("item_text")
                or entry.get("pob_item_text")
                or ""
            )
            item_txt = normalize_item_text_for_pob2(raw_txt)
            req = {
                "id": str(entry.get("id") or idx),
                "itemText": item_txt,
            }
            lbl = entry.get("label") or entry.get("candidate_label")
            if lbl is not None:
                req["label"] = str(lbl)
            tslot = entry.get("targetSlot") or entry.get("target_slot") or target_slot
            if tslot is not None:
                req["targetSlot"] = str(tslot)
            raw_price = entry.get("price_exalted")
            prices_by_idx[idx] = float(raw_price) if raw_price is not None else None
            texts_by_idx[idx] = item_txt
        normalized.append(req)

    res = service.bridge.call("diff_items_batch", {"slot": slot, "items": normalized})
    diffs: list[ItemUpgradeDiff] = []
    for idx, r in enumerate(res.get("results") or [], start=1):
        if not isinstance(r, Mapping) or not r.get("ok"):
            continue
        diffs.append(
            _to_item_upgrade_diff(
                r,
                item_text=texts_by_idx.get(idx),
                price_exalted=prices_by_idx.get(idx),
            )
        )
    return diffs


def slot_resistance_floors(
    service: BuildService, target_slot: str, *, build_slot: str
) -> dict[str, int]:
    """Resistance needed from a replacement to preserve this build's effective resistances."""
    floors = service.bridge.call(
        "slot_resistance_floors", {"slot": build_slot, "targetSlot": target_slot}
    )
    return {element: amount for element, amount in floors.items() if amount > 0}


def compute_slot_trade_weights(
    service: BuildService,
    slot_name: str,
    *,
    build_slot: str = "main",
    metric: Literal["FullDPS", "TotalEHP", "balanced"] = "FullDPS",
    league: str = DEFAULT_LEAGUE,
    max_price_exalted: float | None = None,
    securable_only: bool = True,
    min_rune_sockets: int = 0,
    top_n: int = 35,
) -> SlotStatWeights:
    from poe2brain.trade.stat_matcher import validate_trade_budget

    validate_trade_budget(max_price_exalted)
    if metric == "FullDPS":
        stat_weights = [{"stat": "FullDPS", "weightMult": 1.0}]
    elif metric == "TotalEHP":
        stat_weights = [{"stat": "TotalEHP", "weightMult": 1.0}]
    elif metric == "balanced":
        stat_weights = [
            {"stat": "FullDPS", "weightMult": 1.0},
            {"stat": "TotalEHP", "weightMult": 0.6},
        ]
    else:
        raise ValueError(
            f"Unsupported metric {metric!r} (expected FullDPS, TotalEHP, balanced)"
        )

    params: dict[str, Any] = {
        "slot": build_slot,
        "targetSlot": slot_name,
        "statWeights": stat_weights,
        "statusOption": "securable" if securable_only else "available",
        "sockets": min_rune_sockets,
        "topN": top_n,
    }
    if max_price_exalted is not None:
        params["maxPrice"] = max_price_exalted

    res = service.bridge.call("slot_stat_weights", params)

    entries: list[StatWeightEntry] = []
    count_filters: list[dict[str, Any]] = []
    raw_weights = [w for w in (res.get("weights") or []) if isinstance(w, Mapping)]
    for w in raw_weights:
        wt = float(w.get("weight") or 0.0)
        mean_diff = float(w.get("meanStatDiff") or 0.0)
        stat_id = str(w["tradeModId"])
        entries.append(
            StatWeightEntry(
                stat_id=stat_id,
                stat_label=str(w.get("text") or stat_id),
                weight=round(wt, 4),
                roll_min=w.get("rollMin"),
                roll_max=w.get("rollMax"),
                dps_per_unit=round(w["dpsPerUnit"], 3),
                ehp_per_unit=round(w["ehpPerUnit"], 3),
            )
        )
        if wt > 0 and len(count_filters) < 8:
            midpoint = abs(mean_diff / wt) if abs(wt) > 1e-6 else 1.0
            min_roll = max(1, int(round(midpoint * 0.55)))
            count_filters.append({"id": stat_id, "value": {"min": min_roll}})

    # Note: GGG's unauthenticated trade2 API rejects `type: "weight"` (complexity >= 54
    # requires POESESSID login), whereas `type: "count"` with PoB2-derived midpoint min
    # thresholds succeeds with HTTP 200 unauthenticated and feeds real candidates into
    # PoB2's exact GetMiscCalculator() ranker.
    raw_payload = res.get("trade2Payload")
    raw_query = (
        dict(raw_payload["query"])
        if isinstance(raw_payload, Mapping) and isinstance(raw_payload.get("query"), Mapping)
        else {}
    )
    raw_filters = dict(raw_query.get("filters") or {})
    clean_filters = {
        k: v
        for k, v in raw_filters.items()
        if k in ("type_filters", "trade_filters", "equipment_filters", "req_filters")
    }
    min_count = 3 if len(count_filters) >= 5 else (2 if len(count_filters) >= 2 else 1)
    sort_spec = {"price": "desc" if max_price_exalted is not None else "asc"}
    unauth_trade2_payload: dict[str, Any] = (
        {
            "query": {
                "status": raw_query.get(
                    "status",
                    {"option": "securable" if securable_only else "available"},
                ),
                "filters": clean_filters,
                "stats": (
                    [
                        {
                            "type": "count",
                            "value": {"min": min_count},
                            "filters": count_filters,
                        }
                    ]
                    if count_filters
                    else []
                ),
            },
            "sort": sort_spec,
        }
        if raw_query
        else {}
    )

    return SlotStatWeights(
        equipment_slot=slot_name,
        objective=metric,
        equipped_physical_dps=res.get("equippedPhysicalDps"),
        weights=entries,
        trade2_weighted_filter=unauth_trade2_payload,
    )


def find_live_slot_upgrades(
    service: BuildService,
    slot_name: str,
    *,
    build_slot: str = "main",
    metric: Literal["FullDPS", "TotalEHP", "balanced"] = "FullDPS",
    league: str = DEFAULT_LEAGUE,
    max_price_exalted: float | None = None,
    min_spirit: int = 0,
    stat_filters: Sequence[str] | None = None,
    securable_only: bool = True,
    min_rune_sockets: int = 0,
    candidate_limit: int = 10,
    sort_by_value: bool = False,
    normalize_craft_topoff: bool = True,
    pob_lock: Any | None = None,
) -> LiveSlotUpgradeReport:
    from poe2brain.trade.trade2_client import TRADE2_MAX_FETCH_BATCH
    from poe2brain.trade.upgrade_queries import (
        search_upgrade_listings,
        targeted_upgrade_queries,
    )

    lock_ctx = pob_lock if pob_lock is not None else nullcontext()
    report_warnings: list[str] = []
    with lock_ctx:
        slot_weights = service.compute_slot_trade_weights(
            slot_name,
            build_slot=build_slot,
            metric=metric,
            league=league,
            max_price_exalted=max_price_exalted,
            securable_only=securable_only,
            min_rune_sockets=min_rune_sockets,
        )
        payload = slot_weights.trade2_weighted_filter
        if not payload or not payload.get("query"):
            raise Pob2BridgeError(
                f"PoB2 could not generate a weighted trade2 query for slot {slot_name!r}"
            )
        inspected = service.inspect_build(build_slot, include_item_raw=True)
        stats: BuildStats = inspected["stats"]
        level = stats.level
        if stats.unresolved_equipment_slots:
            report_warnings.append(
                f"Partial build warning: unresolved equipment slots "
                f"({', '.join(stats.unresolved_equipment_slots)}) are empty in PoB2 — "
                "upgrade DPS/EHP and resistance/Spirit deltas may be skewed until those slots "
                "have valid item text."
            )
        if min_spirit == 0 and (stats.spirit_calculated or stats.spirit_reserved > 0):
            equipped_slot_spirit = _equipped_slot_spirit(
                service, slot_name, build_slot, inspected.get("items") or []
            )
            if equipped_slot_spirit > 0:
                inferred_spirit = max(0, equipped_slot_spirit - stats.spirit_unreserved)
                if inferred_spirit > 0:
                    min_spirit = inferred_spirit
                    report_warnings.append(
                        f"Auto-inferred min_spirit={min_spirit} for {slot_name} "
                        f"(equipped item supplies +{equipped_slot_spirit} Spirit with "
                        f"{stats.spirit_unreserved:+d} unreserved)."
                    )
    filters = payload["query"]["filters"]
    filters.setdefault("req_filters", {"filters": {}})["filters"]["lvl"] = {"max": level}
    required_stats = []
    if min_spirit > 0 or stat_filters:
        from poe2brain.trade.stat_matcher import build_natural_trade_query

        category = filters["type_filters"]["filters"]["category"]["option"]
        required = build_natural_trade_query(
            category=category,
            stat_constraints=stat_filters,
            min_spirit_prop=min_spirit or None,
        )["query"]
        required_stats = [group for group in required["stats"] if group["filters"]]
        properties = required["filters"].get("equipment_filters")
        if properties:
            equipment = filters.setdefault("equipment_filters", {"filters": {}})
            equipment["filters"].update(properties["filters"])
    queries = [("broad", payload), *targeted_upgrade_queries(slot_weights)]
    if required_stats:
        constrained = []
        for strategy, body in queries:
            query = body["query"]
            if len(query["stats"]) + len(required_stats) > 3:
                # The public market accepts three stat groups. Keep all user requirements.
                if strategy != "broad":
                    continue
                query["stats"] = []
            query["stats"].extend(required_stats)
            constrained.append((strategy, body))
        queries = constrained

    pages, url_by_id, fetched, _ = search_upgrade_listings(
        service._trade_client,
        queries,
        league=league,
        securable_only=securable_only,
        fetch_limit=max(TRADE2_MAX_FETCH_BATCH, candidate_limit),
    )
    market = pages[0][2]
    listings = [
        item
        for item in fetched
        if item.listing_id in url_by_id
        and item.price_exalted > 0
        and (not securable_only or item.is_instant_buyout)
        and (max_price_exalted is None or item.price_exalted <= max_price_exalted)
        and (item.required_level is None or item.required_level <= level)
    ]
    if not listings:
        return LiveSlotUpgradeReport(
            league=league,
            build_slot=build_slot,
            equipment_slot=slot_name,
            metric=metric,
            max_price_exalted=max_price_exalted,
            securable_only=securable_only,
            normalize_craft_topoff=normalize_craft_topoff,
            query_id=market.id,
            trade_url=market.trade_url,
            total_market_matches=market.total,
            slot_weights=slot_weights,
            candidates=[],
            warnings=report_warnings,
        )

    batch_inputs: list[dict[str, Any]] = []
    listings_by_id: dict[str, TradeListing] = {}
    topoff_meta_by_id: dict[str, tuple[str, list[str], float]] = {}
    topoff_warnings: dict[str, str] = {}
    unit_price_cache: dict[str, float | None] = {}

    for idx, lst in enumerate(listings, start=1):
        lid = lst.listing_id or f"cand_{idx}"
        listings_by_id[lid] = lst
        cand_label = f"{lst.item_name + ' ' if lst.item_name else ''}{lst.base_type}".strip()
        raw_txt = lst.pob_item_text or ""
        batch_inputs.append(
            {
                "id": lid,
                "label": cand_label,
                "targetSlot": slot_name,
                "itemText": raw_txt,
            }
        )
        if not normalize_craft_topoff:
            continue
        top_txt, top_applied, materials = _synthesize_topoff_pob_item_text(
            raw_txt,
            equipment_slot=slot_name,
            base_type=lst.base_type,
            corrupted=lst.corrupted,
        )
        if not materials:
            continue
        total_cost = 0.0
        for currency, amount in materials.items():
            if currency not in unit_price_cache:
                unit_price_cache[currency] = service._resolve_currency_to_exalted(
                    currency, 1.0, league
                )
            unit_price = unit_price_cache[currency]
            if unit_price is None:
                topoff_warnings[lid] = f"Top-off skipped: No market quote for {currency}."
                break
            total_cost += unit_price * amount
        else:
            topoff_meta_by_id[lid] = (top_txt, top_applied, total_cost)
            batch_inputs.append(
                {
                    "id": f"__topoff__{lid}",
                    "label": f"{cand_label} (20% Qual + Runes)",
                    "targetSlot": slot_name,
                    "itemText": top_txt,
                }
            )

    with lock_ctx:
        raw_batch = service.bridge.call(
            "diff_items_batch",
            {"slot": build_slot, "items": batch_inputs},
        )
    results_by_id: dict[str, Mapping[str, Any]] = {}
    for raw_res in raw_batch.get("results") or []:
        if isinstance(raw_res, Mapping) and raw_res.get("ok") and raw_res.get("id"):
            results_by_id[str(raw_res["id"])] = raw_res

    def objective_gain(diff: ItemUpgradeDiff) -> float:
        if metric == "TotalEHP":
            return diff.total_ehp_delta
        if metric == "balanced":
            return diff.full_dps_pct + 0.6 * diff.total_ehp_pct
        return diff.full_dps_delta

    scored: list[tuple[float, LiveUpgradeCandidate]] = []
    for lid, lst in listings_by_id.items():
        raw_res = results_by_id.get(lid)
        if raw_res is None:
            continue
        base_price = lst.price_exalted
        raw_diff = _to_item_upgrade_diff(
            raw_res, item_text=lst.pob_item_text, price_exalted=base_price
        )
        diff_model = raw_diff
        raw_gain = objective_gain(raw_diff)
        score = raw_gain / base_price if sort_by_value else raw_gain
        effective_price_ex = base_price
        top_applied: list[str] = []
        top_cost = 0.0
        top_res = results_by_id.get(f"__topoff__{lid}")
        if top_res is not None:
            top_txt, materials, material_cost = topoff_meta_by_id[lid]
            all_in = round(base_price + material_cost, 4)
            if max_price_exalted is None or all_in <= max_price_exalted:
                top_diff = _to_item_upgrade_diff(
                    top_res, item_text=top_txt, price_exalted=all_in
                )
                top_gain = objective_gain(top_diff)
                top_score = top_gain / all_in if sort_by_value else top_gain
                if (
                    (not top_diff.is_brick or raw_diff.is_brick)
                    and top_gain > raw_gain
                    and top_score > score
                ):
                    diff_model = top_diff
                    score = top_score
                    effective_price_ex = all_in
                    top_applied = materials
                    top_cost = material_cost
        warns = list(diff_model.warnings)
        if lid in topoff_warnings:
            warns.append(topoff_warnings[lid])

        scored.append(
            (
                score,
                LiveUpgradeCandidate(
                    rank=0,
                    listing=lst,
                    trade_url=url_by_id[lid],
                    upgrade_diff=diff_model,
                    raw_full_dps_delta=round(raw_diff.full_dps_delta, 2),
                    raw_total_ehp_delta=round(raw_diff.total_ehp_delta, 2),
                    top_off_applied=top_applied,
                    top_off_cost_exalted=top_cost,
                    effective_total_cost_exalted=effective_price_ex,
                    dps_gain_per_exalted=diff_model.dps_per_exalted,
                    ehp_gain_per_exalted=diff_model.ehp_per_exalted,
                    warnings=warns,
                ),
            )
        )

    secondary = "full_dps_delta" if metric == "TotalEHP" else "total_ehp_delta"
    scored.sort(
        key=lambda pair: (
            pair[1].upgrade_diff.is_brick,
            -pair[0],
            pair[1].effective_total_cost_exalted,
            -getattr(pair[1].upgrade_diff, secondary),
        )
    )
    ranked_candidates: list[LiveUpgradeCandidate] = []
    for rank, (_, cand) in enumerate(scored[:candidate_limit], start=1):
        cand.rank = rank
        ranked_candidates.append(cand)

    return LiveSlotUpgradeReport(
        league=league,
        build_slot=build_slot,
        equipment_slot=slot_name,
        metric=metric,
        max_price_exalted=max_price_exalted,
        securable_only=securable_only,
        normalize_craft_topoff=normalize_craft_topoff,
        query_id=market.id,
        trade_url=market.trade_url,
        total_market_matches=market.total,
        slot_weights=slot_weights,
        candidates=ranked_candidates,
        warnings=report_warnings,
    )
