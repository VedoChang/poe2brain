# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Bilingual (EN / 中文) self-contained Shareable HTML Upgrade Card renderer."""

from __future__ import annotations

import html
import json
from typing import Any, Literal

from poe2brain import ATTRIBUTION, __version__
from poe2brain.config import CN_REPO_URL, REPO_URL
from poe2brain.upgrade_auditor import UpgradeAuditReport, UpgradeRecommendation

CardLang = Literal["en", "zh"]

INSTALL_CMD_EN: str = (
    "git clone https://github.com/lifan-builds/poe2brain.git && cd poe2brain "
    "&& uv sync && uv run poe2 bootstrap pob2 && uv run poe2 setup-mcp"
)
INSTALL_CMD_ZH: str = (
    "git clone https://gitcode.com/lifan-builds/poe2brain.git && cd poe2brain "
    "&& uv sync && uv run poe2 init cn && uv run poe2 bootstrap pob2 "
    "&& uv run poe2 setup-mcp --profile core"
)

CARD_DESIGN_CSS: str = """
:root {
  --obsidian: #090A0F;
  --slate: #11141D;
  --slate-2: #171C28;
  --slate-3: #1E2535;
  --brass: #D8B15A;
  --brass-soft: rgba(216, 177, 90, 0.16);
  --brass-line: rgba(216, 177, 90, 0.34);
  --hairline: rgba(237, 232, 220, 0.10);
  --bone: #EDE8DC;
  --ash: #A39E93;
  --muted: #6E6A61;
  --jade: #38C988;
  --jade-soft: rgba(56, 201, 136, 0.14);
  --crimson: #E05263;
  --crimson-soft: rgba(224, 82, 99, 0.14);
  --amethyst: #B57EDC;
  --cold: #5EB4F6;
  --fire: #F07B52;
  --lightning: #F2C94C;
  --font-display: "Cinzel", "Songti SC", "STSong", Georgia, serif;
  --font-sans: "Plus Jakarta Sans", "PingFang SC", "Hiragino Sans GB",
    "Microsoft YaHei", system-ui, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  --ease-out: cubic-bezier(0.22, 1, 0.36, 1);
}

*, *::before, *::after { box-sizing: border-box; }

html, body {
  margin: 0;
  padding: 0;
  background-color: var(--obsidian);
  color: var(--bone);
  font-family: var(--font-sans);
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
  overflow-x: hidden;
}

body {
  background-image:
    radial-gradient(65% 40% at 50% 0%, rgba(216, 177, 90, 0.10), transparent 70%);
  min-height: 100vh;
}

button, input, select, textarea {
  font: inherit;
  color: inherit;
}

a { color: inherit; text-decoration: none; }

:focus-visible {
  outline: 2px solid var(--brass);
  outline-offset: 2px;
}

.num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.standalone-shell {
  width: min(920px, calc(100% - 28px));
  margin: 24px auto 48px;
}

.card-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.toolbar-group {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.lang-pill {
  display: inline-flex;
  background: var(--slate);
  border: 1px solid var(--hairline);
  border-radius: 8px;
  padding: 2px;
}

.lang-pill button {
  background: transparent;
  border: 0;
  padding: 5px 11px;
  border-radius: 6px;
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--ash);
  cursor: pointer;
  transition: background-color 160ms var(--ease-out), color 160ms var(--ease-out);
}

.lang-pill button[aria-pressed="true"] {
  background: var(--brass-soft);
  color: var(--brass);
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  padding: 8px 14px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
  background: var(--slate-2);
  color: var(--bone);
  font-size: 0.85rem;
  font-weight: 600;
  cursor: pointer;
  transition:
    border-color 160ms var(--ease-out),
    background-color 160ms var(--ease-out),
    transform 140ms var(--ease-out);
}

.btn:hover {
  border-color: var(--brass-line);
  background: var(--slate-3);
}

.btn:active {
  transform: translateY(1px);
}

.btn-primary {
  background: linear-gradient(180deg, #E2BE6B 0%, #BD923B 100%);
  border-color: #E5C578;
  color: #120E06;
  font-weight: 700;
}

.btn-primary:hover {
  background: linear-gradient(180deg, #EAD086 0%, #C99E46 100%);
  border-color: #F0D999;
}

.btn-sm {
  padding: 4px 10px;
  font-size: 0.78rem;
  border-radius: 6px;
}

.audit-card {
  background: linear-gradient(180deg, #131722 0%, #0D1018 100%);
  border: 1px solid var(--brass-line);
  border-radius: 14px;
  box-shadow: 0 22px 50px rgba(0, 0, 0, 0.55), inset 0 1px 0 rgba(255, 244, 214, 0.08);
  overflow: hidden;
}

.card-banner {
  padding: 22px 24px 18px;
  border-bottom: 1px solid var(--hairline);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  background:
    radial-gradient(80% 120% at 0% 0%, rgba(216, 177, 90, 0.12), transparent 62%);
}

.build-identity h2 {
  margin: 4px 0 6px;
  font-family: var(--font-display);
  font-size: clamp(1.3rem, 2.3vw, 1.72rem);
  font-weight: 700;
  letter-spacing: 0.01em;
  color: var(--bone);
}

.patch-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.78rem;
  color: var(--brass);
  font-weight: 600;
}

.build-sub {
  margin: 0;
  color: var(--ash);
  font-size: 0.9rem;
}

.budget-seal {
  background: var(--slate-2);
  border: 1px solid var(--brass-line);
  border-radius: 10px;
  padding: 10px 15px;
  text-align: right;
  min-width: 156px;
}

.budget-seal .budget-main {
  font-family: var(--font-mono);
  font-size: 1.25rem;
  font-weight: 700;
  color: var(--brass);
}

.budget-seal .budget-sub {
  font-size: 0.78rem;
  color: var(--ash);
  margin-top: 2px;
}

.telemetry-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-bottom: 1px solid var(--hairline);
  background: rgba(9, 10, 15, 0.45);
}

.telemetry-cell {
  padding: 15px 20px;
  border-right: 1px solid var(--hairline);
}

.telemetry-cell:last-child {
  border-right: 0;
}

.telemetry-label {
  font-size: 0.8rem;
  color: var(--ash);
  margin-bottom: 5px;
}

.telemetry-values {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
}

.telemetry-now {
  font-size: 0.95rem;
  color: var(--ash);
}

.telemetry-after {
  font-size: 1.22rem;
  font-weight: 700;
  color: var(--bone);
}

.delta-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 7px;
  border-radius: 5px;
  font-family: var(--font-mono);
  font-size: 0.78rem;
  font-weight: 700;
}

.delta-pos {
  background: var(--jade-soft);
  color: var(--jade);
}

.delta-warn {
  background: var(--crimson-soft);
  color: var(--crimson);
}

.resist-pips {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px 10px;
  margin-top: 4px;
  font-size: 0.81rem;
}

.res-pip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.res-fire { color: var(--fire); }
.res-cold { color: var(--cold); }
.res-lightning { color: var(--lightning); }
.res-chaos { color: var(--amethyst); }
.res-uncapped { color: var(--crimson); font-weight: 700; }

.budget-meter-bar {
  padding: 11px 24px;
  border-bottom: 1px solid var(--hairline);
  background: var(--slate);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 0.81rem;
  color: var(--ash);
}

.meter-track {
  flex: 1 1 200px;
  height: 7px;
  background: var(--obsidian);
  border: 1px solid var(--hairline);
  border-radius: 99px;
  overflow: hidden;
  display: flex;
}

.meter-seg-1 { background: #E2BE6B; }
.meter-seg-2 { background: #5EB4F6; }
.meter-seg-3 { background: #38C988; }

.upgrades-list {
  padding: 18px 24px 10px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.upgrade-row {
  background: var(--slate-2);
  border: 1px solid var(--hairline);
  border-radius: 11px;
  padding: 15px 18px;
  transition: border-color 160ms var(--ease-out);
}

.upgrade-row.rank-1 {
  border-color: var(--brass-line);
  background: linear-gradient(90deg, rgba(216, 177, 90, 0.08) 0%, var(--slate-2) 48%);
}

.upgrade-top {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.upgrade-title-wrap {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 9px;
}

.rank-tag {
  font-family: var(--font-mono);
  font-size: 0.8rem;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 5px;
  background: var(--brass-soft);
  color: var(--brass);
}

.slot-pill {
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--ash);
}

.upgrade-name {
  margin: 0;
  font-size: 1.03rem;
  font-weight: 700;
  color: var(--bone);
}

.cost-cluster {
  text-align: right;
}

.cost-div {
  font-family: var(--font-mono);
  font-size: 1.02rem;
  font-weight: 700;
  color: var(--brass);
}

.roi-note {
  font-family: var(--font-mono);
  font-size: 0.76rem;
  color: var(--jade);
}

.upgrade-deltas {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 10px 0 8px;
}

.upgrade-rationale {
  margin: 0 0 10px;
  font-size: 0.88rem;
  color: var(--bone);
  max-width: 76ch;
}

.affix-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}

.affix-chip {
  font-size: 0.77rem;
  padding: 3px 8px;
  border-radius: 5px;
  background: var(--obsidian);
  border: 1px solid var(--hairline);
  color: var(--ash);
}

.trade-hint-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 11px;
  border-radius: 7px;
  background: rgba(9, 10, 15, 0.65);
  border: 1px solid var(--hairline);
}

.trade-hint-text {
  font-family: var(--font-mono);
  font-size: 0.77rem;
  color: var(--ash);
  word-break: break-word;
  flex: 1 1 280px;
}

.bottleneck-box {
  margin: 6px 24px 16px;
  padding: 12px 15px;
  border-radius: 9px;
  background: rgba(224, 82, 99, 0.07);
  border: 1px solid rgba(224, 82, 99, 0.24);
  font-size: 0.83rem;
  color: var(--bone);
}

.bottleneck-box ul {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--ash);
}

.copilot-cta {
  padding: 18px 24px;
  border-top: 1px solid var(--hairline);
  background:
    linear-gradient(90deg, rgba(216, 177, 90, 0.10) 0%, rgba(17, 20, 29, 0.95) 65%);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cta-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}

.cta-title {
  margin: 0;
  font-size: 0.96rem;
  font-weight: 700;
  color: var(--bone);
}

.cta-desc {
  margin: 2px 0 0;
  font-size: 0.82rem;
  color: var(--ash);
}

.install-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  background: var(--obsidian);
  border: 1px solid var(--hairline);
  border-radius: 8px;
  padding: 8px 12px;
}

.install-box code {
  font-family: var(--font-mono);
  font-size: 0.77rem;
  color: var(--brass);
  overflow-x: auto;
  white-space: nowrap;
}

.card-colophon {
  padding: 10px 24px;
  border-top: 1px solid var(--hairline);
  background: var(--obsidian);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  font-size: 0.75rem;
  color: var(--muted);
}

@media (max-width: 740px) {
  .telemetry-strip {
    grid-template-columns: 1fr;
  }
  .telemetry-cell {
    border-right: 0;
    border-bottom: 1px solid var(--hairline);
  }
  .telemetry-cell:last-child {
    border-bottom: 0;
  }
  .card-banner, .upgrades-list, .copilot-cta, .budget-meter-bar, .card-colophon {
    padding-left: 16px;
    padding-right: 16px;
  }
  .bottleneck-box {
    margin-left: 16px;
    margin-right: 16px;
  }
  .budget-seal {
    text-align: left;
    width: 100%;
  }
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    transition: none !important;
    animation: none !important;
  }
}
""".strip()


def _fmt_compact(val: float) -> str:
    abs_v = abs(val)
    if abs_v >= 1_000_000:
        return f"{val / 1_000_000:.2f}M"
    if abs_v >= 10_000:
        return f"{val / 1_000:.1f}k"
    return f"{val:,.0f}"


def _safe_json_for_script(data: Any) -> str:
    return (
        json.dumps(data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _priority_label(priority: str, lang: CardLang) -> str:
    if lang == "zh":
        return {"balanced": "均衡攻防", "dps": "极限输出", "ehp": "生存抗性"}.get(
            priority, "均衡攻防"
        )
    return {"balanced": "Balanced ROI", "dps": "Max DPS", "ehp": "Max EHP"}.get(
        priority, "Balanced ROI"
    )


def _pricing_badge(report: UpgradeAuditReport, lang: CardLang) -> str:
    if report.pricing_mode == "live_trade2" and report.divine_exalted_rate:
        return (
            f"实时市集汇率 1D = {report.divine_exalted_rate:g} Ex"
            if lang == "zh"
            else f"Live Trade2 · 1D = {report.divine_exalted_rate:g} Ex"
        )
    return (
        "离线 PoB2 边际精算（免 Cookie）"
        if lang == "zh"
        else "Offline PoB2 Marginal Sim (Zero Cookie)"
    )


def _render_upgrade_item_html(u: UpgradeRecommendation, lang: CardLang) -> str:
    zh = lang == "zh"
    slot_lbl = html.escape(u.slot_zh if zh else u.slot)
    title = html.escape(u.title_zh if zh else u.title_en)
    cur_item = html.escape(u.current_item_zh if zh else u.current_item_en)
    rationale = html.escape(u.rationale_zh if zh else u.rationale_en)
    hint = html.escape(u.trade_filter_hint_zh if zh else u.trade_filter_hint_en)
    affixes = u.key_affixes_zh if zh else u.key_affixes_en
    trade_url = html.escape(u.trade_url, quote=True)

    cost_prefix = "" if u.cost_basis == "live_buyout" else "~"
    cost_str = f"{cost_prefix}{u.estimated_cost_divine:g}D"
    if u.estimated_cost_exalted is not None:
        cost_str += f" ({u.estimated_cost_exalted:g} Ex)"

    roi_str = (
        f"+{_fmt_compact(u.dps_per_divine)} DPS/D"
        if u.dps_delta >= abs(u.ehp_delta) or u.dps_pct >= u.ehp_pct
        else f"+{_fmt_compact(u.ehp_per_divine)} EHP/D"
    )

    deltas: list[str] = []
    if abs(u.dps_pct) >= 0.05 or u.dps_delta != 0:
        cls = "delta-pos" if u.dps_delta >= 0 else "delta-warn"
        dps_s = _fmt_compact(u.dps_delta) if u.dps_delta < 0 else f"+{_fmt_compact(u.dps_delta)}"
        deltas.append(f'<span class="delta-badge {cls}">DPS {u.dps_pct:+.1f}% ({dps_s})</span>')
    if abs(u.ehp_pct) >= 0.05 or u.ehp_delta != 0:
        cls = "delta-pos" if u.ehp_delta >= 0 else "delta-warn"
        ehp_s = _fmt_compact(u.ehp_delta) if u.ehp_delta < 0 else f"+{_fmt_compact(u.ehp_delta)}"
        deltas.append(f'<span class="delta-badge {cls}">EHP {u.ehp_pct:+.1f}% ({ehp_s})</span>')
    for el, label_en, label_zh in (
        ("fire", "Fire", "火抗"),
        ("cold", "Cold", "冰抗"),
        ("lightning", "Light", "电抗"),
        ("chaos", "Chaos", "混抗"),
    ):
        rv = float(u.resist_deltas.get(el, 0.0))
        if abs(rv) >= 1.0:
            r_cls = "delta-pos" if rv > 0 else "delta-warn"
            r_lbl = label_zh if zh else label_en
            deltas.append(f'<span class="delta-badge {r_cls}">{r_lbl} {rv:+.0f}%</span>')

    chips_html = "".join(f'<span class="affix-chip">{html.escape(a)}</span>' for a in affixes[:4])
    copy_lbl = "复制筛选" if zh else "Copy filter"
    open_lbl = "打开市集" if zh else "Open Trade2"
    replaces_lbl = f"替换：{cur_item}" if zh else f"Replaces: {cur_item}"

    rank_cls = " rank-1" if u.rank == 1 else ""
    return f"""
    <section class="upgrade-row{rank_cls}" data-rank="{u.rank}">
      <div class="upgrade-top">
        <div>
          <div class="upgrade-title-wrap">
            <span class="rank-tag">#{u.rank}</span>
            <span class="slot-pill">{slot_lbl}</span>
            <h3 class="upgrade-name">{title}</h3>
          </div>
          <div class="build-sub" style="font-size:0.79rem;margin-top:3px;">{replaces_lbl}</div>
        </div>
        <div class="cost-cluster">
          <div class="cost-div">{html.escape(cost_str)}</div>
          <div class="roi-note">{html.escape(roi_str)}</div>
        </div>
      </div>
      <div class="upgrade-deltas">{"".join(deltas)}</div>
      <p class="upgrade-rationale">{rationale}</p>
      {f'<div class="affix-chips">{chips_html}</div>' if chips_html else ""}
      <div class="trade-hint-bar">
        <span class="trade-hint-text">{hint}</span>
        <div class="toolbar-group">
          <button type="button" class="btn btn-sm js-copy-btn"
            data-copy="{hint}">{copy_lbl}</button>
          <a class="btn btn-sm" href="{trade_url}"
            target="_blank" rel="noopener noreferrer">{open_lbl}</a>
        </div>
      </div>
    </section>
    """.strip()


def render_upgrade_card_fragment(
    report: UpgradeAuditReport,
    *,
    lang: CardLang = "en",
) -> str:
    """Render the `<article class="audit-card">` HTML fragment in `lang`."""
    zh = lang == "zh"
    asc_disp = (report.ascendancy_name_zh if zh else report.ascendancy_name) or (
        report.class_name_zh if zh else report.class_name
    )
    skill_disp = (report.main_skill_zh if zh else report.main_skill) or (
        "主技能" if zh else "Main Skill"
    )
    char_esc = html.escape(report.character_name)
    prio_lbl = html.escape(_priority_label(report.priority, lang))
    mode_lbl = html.escape(_pricing_badge(report, lang))
    league_esc = html.escape(report.league)

    patch_line = (
        f"流放之路 2 · Patch {html.escape(report.patch)} · {league_esc}"
        if zh
        else f"Path of Exile 2 · Patch {html.escape(report.patch)} · {league_esc}"
    )
    sub_line = f"Lv.{report.level} {html.escape(asc_disp)} · {html.escape(skill_disp)} · {prio_lbl}"

    budget_title = (
        f"{report.budget_divine:g}D 升级预算" if zh else f"{report.budget_divine:g}D Upgrade Budget"
    )
    spend_sub = (
        f"预计投入 {report.estimated_spend_divine:g} / {report.budget_divine:g} 神圣石"
        if zh
        else f"Est. spend {report.estimated_spend_divine:g} / {report.budget_divine:g} Divine"
    )

    dps_lbl = "去水实战 DPS（换装前后）" if zh else "Sustainable Pinnacle DPS"
    ehp_lbl = "有效生命池 Total EHP" if zh else "Effective Hit Pool (EHP)"
    res_lbl = "四抗面板（当前 → 换装后）" if zh else "Resistances (Now → Projected)"

    infl_note = ""
    if report.dps_inflation_pct >= 5.0:
        infl_pfx = "已剥离面板虚高 +" if zh else "Stripped PoB padding +"
        infl_note = (
            f'<div class="build-sub" style="font-size:0.75rem;margin-top:4px;">'
            f"{infl_pfx}{report.dps_inflation_pct:.1f}%</div>"
        )

    res_cells: list[str] = []
    for key, cls, short_en, short_zh in (
        ("fire", "res-fire", "Fire", "火"),
        ("cold", "res-cold", "Cold", "冰"),
        ("lightning", "res-lightning", "Light", "电"),
        ("chaos", "res-chaos", "Chaos", "混"),
    ):
        b_v = report.baseline_resists.get(key, 0.0)
        p_v = report.projected_resists.get(key, b_v)
        if key == "chaos" and report.chaos_immune:
            val_txt = "CI"
            uncapped_cls = ""
        else:
            val_txt = f"{b_v:.0f}%→{p_v:.0f}%" if abs(p_v - b_v) >= 0.5 else f"{p_v:.0f}%"
            uncapped_cls = (
                " res-uncapped"
                if (key != "chaos" and p_v < 75.0) or (key == "chaos" and p_v < 30.0)
                else ""
            )
        res_cells.append(
            f'<div class="res-pip"><span class="{cls}">{short_zh if zh else short_en}</span>'
            f'<span class="num{uncapped_cls}">{val_txt}</span></div>'
        )

    segs: list[str] = []
    for idx, u in enumerate(report.top_upgrades[:3], start=1):
        pct_w = min(
            100.0, max(4.0, (u.estimated_cost_divine / max(0.1, report.budget_divine)) * 100.0)
        )
        segs.append(f'<div class="meter-seg-{idx}" style="width:{pct_w:.1f}%"></div>')

    if report.top_upgrades:
        upgrades_html = "\n".join(_render_upgrade_item_html(u, lang) for u in report.top_upgrades)
    else:
        empty_msg = (
            (
                "当前装备在所给神圣石预算内已接近饱和，"
                "建议提高预算或使用完整版 poe2brain 检查天赋与辅助。"
            )
            if zh
            else (
                "Equipped gear already exceeds baseline Rare rolls at this Divine ceiling "
                "— raise budget or run full poe2brain passive/gem sweeps."
            )
        )
        upgrades_html = (
            f'<div class="upgrade-row"><p class="upgrade-rationale">{empty_msg}</p></div>'
        )

    b_list = report.bottlenecks_zh if zh else report.bottlenecks
    bottleneck_html = ""
    if b_list:
        b_head = "构建体检诊断" if zh else "Build Audit Diagnostics"
        b_items = "".join(f"<li>{html.escape(b)}</li>" for b in b_list[:3])
        bottleneck_html = (
            f'<div class="bottleneck-box"><strong>{b_head}</strong><ul>{b_items}</ul></div>'
        )

    cta_title = (
        "想要实时锁价捡漏、做装期望精算与防崩语音过滤器？一键接入完整 poe2brain AI 副驾"
        if zh
        else (
            "Want live Trade2 sniping, exact crafting EV & custom loot filters? "
            "Connect full poe2brain"
        )
    )
    from poe2brain.mcp import _MCP_TOOL_REGISTRY

    tool_count = len(_MCP_TOOL_REGISTRY)
    cta_desc = (
        (
            f"开源免费（零 POESESSID）· {tool_count} 个 MCP 工具直连 "
            "Claude Code / Cursor / Antigravity / Cherry Studio"
        )
        if zh
        else (
            f"Free GPL-3.0 · Zero POESESSID · {tool_count} MCP tools for Claude Code, Cursor, "
            "Antigravity, Codex & Cherry Studio"
        )
    )
    install_cmd = html.escape(INSTALL_CMD_ZH if zh else INSTALL_CMD_EN)
    copy_cmd_lbl = "复制一键安装命令" if zh else "Copy 1-click setup"
    repo_href = html.escape(CN_REPO_URL if zh else REPO_URL, quote=True)
    dps_cls = "delta-pos" if report.combined_dps_delta >= 0 else "delta-warn"
    ehp_cls = "delta-pos" if report.combined_ehp_delta >= 0 else "delta-warn"

    return f"""
    <article class="audit-card" data-card-lang="{lang}">
      <header class="card-banner">
        <div class="build-identity">
          <div class="patch-chip">{patch_line} · {mode_lbl}</div>
          <h2>{char_esc}</h2>
          <p class="build-sub">{sub_line}</p>
        </div>
        <div class="budget-seal">
          <div class="budget-main">{html.escape(budget_title)}</div>
          <div class="budget-sub num">{html.escape(spend_sub)}</div>
        </div>
      </header>

      <div class="telemetry-strip">
        <div class="telemetry-cell">
          <div class="telemetry-label">{dps_lbl}</div>
          <div class="telemetry-values num">
            <span class="telemetry-now">{_fmt_compact(report.baseline_dps)}</span>
            <span>→</span>
            <span class="telemetry-after">{_fmt_compact(report.projected_dps)}</span>
            <span class="delta-badge {dps_cls}">{report.combined_dps_pct:+.1f}%</span>
          </div>
          {infl_note}
        </div>
        <div class="telemetry-cell">
          <div class="telemetry-label">{ehp_lbl}</div>
          <div class="telemetry-values num">
            <span class="telemetry-now">{_fmt_compact(report.baseline_ehp)}</span>
            <span>→</span>
            <span class="telemetry-after">{_fmt_compact(report.projected_ehp)}</span>
            <span class="delta-badge {ehp_cls}">{report.combined_ehp_pct:+.1f}%</span>
          </div>
          <div class="build-sub num" style="font-size:0.76rem;margin-top:4px;">
            Life {report.life:,.0f} · ES {report.energy_shield:,.0f} ·
            Spirit {report.spirit_unreserved}/{report.spirit_total}
          </div>
        </div>
        <div class="telemetry-cell">
          <div class="telemetry-label">{res_lbl}</div>
          <div class="resist-pips">{"".join(res_cells)}</div>
        </div>
      </div>

      <div class="budget-meter-bar">
        <span>{"Top 3 性价比方案预算分配" if zh else "Top 3 DPS/EHP-per-Divine allocation"}</span>
        <div class="meter-track" aria-hidden="true">{"".join(segs)}</div>
        <span class="num">{report.estimated_spend_divine:g}D / {report.budget_divine:g}D</span>
      </div>

      <div class="upgrades-list">
        {upgrades_html}
      </div>

      {bottleneck_html}

      <footer class="copilot-cta">
        <div class="cta-head">
          <div>
            <p class="cta-title">{cta_title}</p>
            <p class="cta-desc">{cta_desc}</p>
          </div>
          <a class="btn btn-sm" href="{repo_href}"
            target="_blank" rel="noopener noreferrer">GitHub / GitCode</a>
        </div>
        <div class="install-box">
          <code>{install_cmd}</code>
          <button type="button" class="btn btn-primary btn-sm js-copy-btn"
            data-copy="{install_cmd}">{copy_cmd_lbl}</button>
        </div>
      </footer>

      <div class="card-colophon">
        <span>poe2brain v{html.escape(__version__)} · Headless PathOfBuilding-PoE2</span>
        <span>{html.escape(ATTRIBUTION)}</span>
      </div>
    </article>
    """.strip()


CARD_INTERACTIVE_JS: str = """
function exportAuditCardPng(report, lang) {
  if (!report || typeof document === "undefined") return;
  const zh = lang === "zh";
  const W = 1080;
  const H = 680;
  const canvas = document.createElement("canvas");
  canvas.width = W * 2;
  canvas.height = H * 2;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(2, 2);

  const fmt = (n) => {
    const v = Number(n || 0);
    const a = Math.abs(v);
    if (a >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (a >= 1e4) return (v / 1e3).toFixed(1) + "k";
    return Math.round(v).toLocaleString("en-US");
  };

  const bg = ctx.createLinearGradient(0, 0, 0, H);
  bg.addColorStop(0, "#131722");
  bg.addColorStop(1, "#090A0F");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  ctx.strokeStyle = "rgba(216, 177, 90, 0.45)";
  ctx.lineWidth = 2;
  ctx.strokeRect(16, 16, W - 32, H - 32);

  ctx.fillStyle = "#D8B15A";
  ctx.font = "600 13px monospace";
  ctx.fillText(
    (zh ? "流放之路 2 · PoB2 升级处方卡 · " : "PATH OF EXILE 2 · POB2 UPGRADE CARD · ") +
      "PATCH " + report.patch + " · " + report.league.toUpperCase(),
    40,
    50
  );

  ctx.fillStyle = "#EDE8DC";
  ctx.font = "700 30px Georgia, serif";
  ctx.fillText(String(report.character_name || "Exile").slice(0, 32), 40, 90);

  const asc =
    (zh ? report.ascendancy_name_zh : report.ascendancy_name) ||
    (zh ? report.class_name_zh : report.class_name) ||
    "";
  const sk = (zh ? report.main_skill_zh : report.main_skill) || "";
  ctx.fillStyle = "#A39E93";
  ctx.font = "500 15px sans-serif";
  ctx.fillText(["Lv." + report.level, asc, sk].filter(Boolean).join(" · "), 40, 116);

  // Budget badge top-right
  ctx.fillStyle = "#171C28";
  ctx.fillRect(W - 250, 36, 210, 74);
  ctx.strokeStyle = "rgba(216, 177, 90, 0.5)";
  ctx.strokeRect(W - 250, 36, 210, 74);
  ctx.fillStyle = "#D8B15A";
  ctx.font = "700 24px monospace";
  ctx.fillText(report.budget_divine + "D " + (zh ? "预算" : "BUDGET"), W - 234, 70);
  ctx.fillStyle = "#A39E93";
  ctx.font = "500 13px monospace";
  ctx.fillText(
    (zh ? "预计花费 " : "Est. Spend ") + report.estimated_spend_divine + "D",
    W - 234,
    94
  );

  // Telemetry boxes
  const boxes = [
    {
      label: zh ? "去水实战 DPS" : "Sustainable DPS",
      val: fmt(report.baseline_dps) + " -> " + fmt(report.projected_dps),
      delta: (report.combined_dps_pct >= 0 ? "+" : "") + report.combined_dps_pct.toFixed(1) + "%"
    },
    {
      label: zh ? "有效生命 Total EHP" : "Effective HP (EHP)",
      val: fmt(report.baseline_ehp) + " -> " + fmt(report.projected_ehp),
      delta: (report.combined_ehp_pct >= 0 ? "+" : "") + report.combined_ehp_pct.toFixed(1) + "%"
    },
    {
      label: zh ? "换装后四抗 (火/冰/电/混)" : "Projected Resists (F/C/L/Ch)",
      val: [
        Math.round(report.projected_resists.fire || 0),
        Math.round(report.projected_resists.cold || 0),
        Math.round(report.projected_resists.lightning || 0),
        report.chaos_immune ? "CI" : Math.round(report.projected_resists.chaos || 0)
      ].join(" / ") + (report.chaos_immune ? "" : "%"),
      delta: "Life " + Math.round(report.life) + " · ES " + Math.round(report.energy_shield)
    }
  ];

  boxes.forEach((b, idx) => {
    const x = 40 + idx * 338;
    ctx.fillStyle = "#171C28";
    ctx.fillRect(x, 136, 324, 86);
    ctx.strokeStyle = "rgba(237, 232, 220, 0.12)";
    ctx.strokeRect(x, 136, 324, 86);
    ctx.fillStyle = "#A39E93";
    ctx.font = "500 13px sans-serif";
    ctx.fillText(b.label, x + 16, 160);
    ctx.fillStyle = "#EDE8DC";
    ctx.font = "700 20px monospace";
    ctx.fillText(b.val, x + 16, 189);
    ctx.fillStyle = "#38C988";
    ctx.font = "700 13px monospace";
    ctx.fillText(b.delta, x + 16, 210);
  });

  // Top 3 Upgrades
  let y = 244;
  (report.top_upgrades || []).slice(0, 3).forEach((u) => {
    ctx.fillStyle = u.rank === 1 ? "#1B2030" : "#141824";
    ctx.fillRect(40, y, W - 80, 112);
    ctx.strokeStyle = u.rank === 1 ? "rgba(216, 177, 90, 0.45)" : "rgba(237, 232, 220, 0.10)";
    ctx.strokeRect(40, y, W - 80, 112);

    ctx.fillStyle = "#D8B15A";
    ctx.font = "700 15px monospace";
    const slotTxt = zh ? u.slot_zh : u.slot;
    ctx.fillText("#" + u.rank + " [" + slotTxt + "]", 58, y + 30);

    ctx.fillStyle = "#EDE8DC";
    ctx.font = "700 17px sans-serif";
    const titleTxt = String(zh ? u.title_zh : u.title_en).slice(0, 48);
    ctx.fillText(titleTxt, 210, y + 30);

    ctx.fillStyle = "#D8B15A";
    ctx.font = "700 17px monospace";
    ctx.fillText("~" + u.estimated_cost_divine + "D", W - 140, y + 30);

    ctx.fillStyle = "#38C988";
    ctx.font = "700 14px monospace";
    const dLine =
      "DPS " + (u.dps_pct >= 0 ? "+" : "") + u.dps_pct.toFixed(1) + "%   " +
      "EHP " + (u.ehp_pct >= 0 ? "+" : "") + u.ehp_pct.toFixed(1) + "%";
    ctx.fillText(dLine, 58, y + 58);

    ctx.fillStyle = "#A39E93";
    ctx.font = "400 13px monospace";
    const hintTxt = String(zh ? u.trade_filter_hint_zh : u.trade_filter_hint_en).slice(0, 96);
    ctx.fillText(hintTxt, 58, y + 88);
    y += 124;
  });

  ctx.fillStyle = "#D8B15A";
  ctx.font = "600 13px monospace";
  ctx.fillText(
    zh
      ? "poe2brain 开源免费 AI 配装引擎 · github.com/lifan-builds/poe2brain"
      : "poe2brain · Open-Source PoE2 AI Copilot · github.com/lifan-builds/poe2brain",
    40,
    H - 32
  );

  const link = document.createElement("a");
  const slug = String(report.character_name || "poe2_build").replace(/[^a-zA-Z0-9_-]+/g, "_");
  link.download = slug + "_" + report.budget_divine + "D_upgrades.png";
  link.href = canvas.toDataURL("image/png");
  link.click();
}

function bindCopyButtons(root) {
  (root || document).querySelectorAll(".js-copy-btn").forEach((btn) => {
    if (btn.dataset.bound === "1") return;
    btn.dataset.bound = "1";
    btn.addEventListener("click", async () => {
      const text = btn.getAttribute("data-copy") || "";
      if (!text) return;
      const prev = btn.textContent;
      try {
        await navigator.clipboard.writeText(text);
        const isZh = (document.documentElement.lang || "").startsWith("zh");
        btn.textContent = isZh ? "已复制" : "Copied";
        setTimeout(() => { btn.textContent = prev; }, 1400);
      } catch (_) {}
    });
  });
}
""".strip()


def render_upgrade_card_html(
    report: UpgradeAuditReport,
    *,
    lang: CardLang = "en",
) -> str:
    """Render a complete, self-contained bilingual Shareable HTML Upgrade Card."""
    zh = lang == "zh"
    html_lang = "zh-CN" if zh else "en"
    title_str = (
        f"{report.character_name} · {report.budget_divine:g}D Top 3 升级处方卡 — poe2brain"
        if zh
        else f"{report.character_name} · {report.budget_divine:g}D Top 3 Upgrades — poe2brain"
    )

    frag_en = render_upgrade_card_fragment(report, lang="en")
    frag_zh = render_upgrade_card_fragment(report, lang="zh")
    report_json = _safe_json_for_script(report.model_dump(mode="json"))
    frags_json = _safe_json_for_script({"en": frag_en, "zh": frag_zh})
    initial_frag = frag_zh if zh else frag_en
    png_lbl = "导出高清 PNG 卡" if zh else "Export PNG card"

    en_pressed = "false" if zh else "true"
    zh_pressed = "true" if zh else "false"
    return f"""<!DOCTYPE html>
<html lang="{html_lang}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title_str)}</title>
  <style>
{CARD_DESIGN_CSS}
  </style>
</head>
<body>
  <main class="standalone-shell">
    <div class="card-toolbar">
      <div class="lang-pill" role="group" aria-label="Language">
        <button type="button" id="btn-lang-en" aria-pressed="{en_pressed}">EN</button>
        <button type="button" id="btn-lang-zh" aria-pressed="{zh_pressed}">中文</button>
      </div>
      <div class="toolbar-group">
        <button type="button" class="btn btn-primary" id="btn-export-png">{png_lbl}</button>
      </div>
    </div>
    <div id="card-mount">
      {initial_frag}
    </div>
  </main>
  <script>
    const AUDIT_REPORT = {report_json};
    const CARD_FRAGMENTS = {frags_json};
    let activeLang = "{lang}";
{CARD_INTERACTIVE_JS}
    function setCardLang(nextLang) {{
      activeLang = nextLang === "zh" ? "zh" : "en";
      document.documentElement.lang = activeLang === "zh" ? "zh-CN" : "en";
      const enBtn = document.getElementById("btn-lang-en");
      const zhBtn = document.getElementById("btn-lang-zh");
      enBtn.setAttribute("aria-pressed", String(activeLang === "en"));
      zhBtn.setAttribute("aria-pressed", String(activeLang === "zh"));
      document.getElementById("btn-export-png").textContent =
        activeLang === "zh" ? "导出高清 PNG 卡" : "Export PNG card";
      const mount = document.getElementById("card-mount");
      mount.innerHTML = CARD_FRAGMENTS[activeLang];
      bindCopyButtons(mount);
    }}
    document.getElementById("btn-lang-en").addEventListener("click", () => setCardLang("en"));
    document.getElementById("btn-lang-zh").addEventListener("click", () => setCardLang("zh"));
    document.getElementById("btn-export-png").addEventListener("click", () => {{
      exportAuditCardPng(AUDIT_REPORT, activeLang);
    }});
    bindCopyButtons(document);
  </script>
</body>
</html>
"""
