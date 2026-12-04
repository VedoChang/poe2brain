# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-dependency interactive PoE2 Build Upgrade Auditor web app & HTTP server.

Exposes:
- `GET /`: Clean dark PoE2-aesthetic web studio (EN / 中文) with 1-click example builds,
  Divine budget + priority controls, slot weakness diagnostics, and exportable PNG/HTML card.
- `GET /api/health` & `GET /api/examples`: Lightweight JSON metadata endpoints.
- `POST /api/audit`: Strict payload-size & schema-validated JSON audit endpoint.
"""

from __future__ import annotations

import binascii
import html
import json
import threading
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator

from poe2brain import ATTRIBUTION, __version__
from poe2brain.config import CN_REPO_URL, DEFAULT_LEAGUE, POE2_PATCH, REPO_URL
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.service import BuildService
from poe2brain.upgrade_auditor import (
    DEFAULT_DIVINE_BUDGET,
    MAX_DIVINE_BUDGET,
    MIN_DIVINE_BUDGET,
    UpgradeAuditReport,
    audit_build_upgrades,
    list_example_builds,
    parse_divine_budget,
)
from poe2brain.upgrade_card import (
    CARD_DESIGN_CSS,
    CARD_INTERACTIVE_JS,
    INSTALL_CMD_EN,
    INSTALL_CMD_ZH,
    CardLang,
    _safe_json_for_script,
    render_upgrade_card_fragment,
    render_upgrade_card_html,
)

MAX_AUDIT_PAYLOAD_BYTES: int = 512 * 1024  # 512 KiB strict HTTP body cap
MAX_POB_CODE_CHARS: int = 400_000


class AuditHttpRequest(BaseModel):
    """Strict input contract for `POST /api/audit`."""

    model_config = ConfigDict(extra="forbid")

    pob_code: str = Field(min_length=1, max_length=MAX_POB_CODE_CHARS)
    budget_divine: float | int | str = DEFAULT_DIVINE_BUDGET
    league: str = Field(default=DEFAULT_LEAGUE, min_length=1, max_length=64)
    priority: Literal["balanced", "dps", "ehp"] = "balanced"
    lang: Literal["en", "zh"] = "en"
    character_name: str | None = Field(default=None, max_length=64)
    live_trade: StrictBool | None = None
    dewater: StrictBool = True
    include_card_html: StrictBool = True

    @field_validator("pob_code")
    @classmethod
    def _validate_pob_code(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("pob_code cannot be blank.")
        if "\x00" in stripped:
            raise ValueError("pob_code contains invalid null bytes.")
        return stripped

    @field_validator("budget_divine", mode="before")
    @classmethod
    def _validate_budget(cls, v: Any) -> float:
        return parse_divine_budget(v)

    @field_validator("league")
    @classmethod
    def _validate_league(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("league cannot be blank.")
        if any(ch in cleaned for ch in ("/", "\\", "\x00", "\r", "\n")):
            raise ValueError("league contains disallowed characters.")
        return cleaned

    @field_validator("character_name")
    @classmethod
    def _validate_char_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("character_name contains control characters.")
        return cleaned or None


@dataclass(slots=True)
class HttpResponse:
    status: int
    content_type: str
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)

    def json(self) -> dict[str, Any]:
        return json.loads(self.body.decode("utf-8"))

    def text(self) -> str:
        return self.body.decode("utf-8")


def _json_response(status: int, payload: Mapping[str, Any]) -> HttpResponse:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return HttpResponse(
        status=status,
        content_type="application/json; charset=utf-8",
        body=raw,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _error_response(
    status: int,
    error_code: str,
    message: str,
    *,
    hint: str | None = None,
    details: Any = None,
) -> HttpResponse:
    payload: dict[str, Any] = {
        "ok": False,
        "error_code": error_code,
        "error": message,
    }
    if hint:
        payload["hint"] = hint
    if details is not None:
        payload["details"] = details
    return _json_response(status, payload)


WEB_STUDIO_CSS: str = """
.site-nav {
  position: sticky;
  top: 0;
  z-index: 30;
  background: rgba(9, 10, 15, 0.86);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border-bottom: 1px solid var(--hairline);
}

.nav-inner {
  width: min(1240px, calc(100% - 28px));
  margin: 0 auto;
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.brand-mark {
  display: inline-flex;
  align-items: baseline;
  gap: 10px;
}

.brand-title {
  font-family: var(--font-display);
  font-weight: 700;
  font-size: 1.08rem;
  color: var(--bone);
  letter-spacing: 0.02em;
}

.brand-badge {
  font-family: var(--font-mono);
  font-size: 0.74rem;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--brass-soft);
  color: var(--brass);
}

.studio-wrap {
  width: min(1240px, calc(100% - 28px));
  margin: 26px auto 56px;
}

.hero-intro {
  margin-bottom: 22px;
  max-width: 74ch;
}

.hero-intro h1 {
  margin: 0 0 8px;
  font-family: var(--font-display);
  font-size: clamp(1.55rem, 2.8vw, 2.2rem);
  line-height: 1.2;
  color: var(--bone);
}

.hero-intro p {
  margin: 0;
  color: var(--ash);
  font-size: 0.96rem;
}

.workbench-grid {
  display: grid;
  grid-template-columns: 390px minmax(0, 1fr);
  gap: 22px;
  align-items: start;
}

.forge-panel {
  background: var(--slate);
  border: 1px solid var(--hairline);
  border-radius: 14px;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.field-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: 0.83rem;
  font-weight: 600;
  color: var(--bone);
  display: flex;
  justify-content: space-between;
  align-items: baseline;
}

.field-hint {
  font-size: 0.75rem;
  font-weight: 400;
  color: var(--ash);
}

.code-input, .text-field, .select-field {
  width: 100%;
  background: var(--obsidian);
  border: 1px solid var(--hairline);
  border-radius: 8px;
  padding: 10px 12px;
  color: var(--bone);
  font-size: 0.86rem;
  transition: border-color 150ms var(--ease-out);
}

.code-input {
  font-family: var(--font-mono);
  font-size: 0.78rem;
  min-height: 112px;
  resize: vertical;
}

.code-input:focus, .text-field:focus, .select-field:focus {
  border-color: var(--brass);
  outline: none;
}

.example-row {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.example-btn {
  text-align: left;
  justify-content: space-between;
  width: 100%;
  padding: 9px 12px;
  background: var(--slate-2);
}

.budget-row {
  display: grid;
  grid-template-columns: 110px 1fr;
  gap: 8px;
  align-items: center;
}

.preset-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip-btn {
  padding: 6px 10px;
  font-family: var(--font-mono);
  font-size: 0.78rem;
  border-radius: 6px;
  border: 1px solid var(--hairline);
  background: var(--slate-2);
  color: var(--ash);
  cursor: pointer;
}

.chip-btn[aria-pressed="true"], .chip-btn:hover {
  border-color: var(--brass-line);
  color: var(--brass);
  background: var(--brass-soft);
}

.seg-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 4px;
  background: var(--obsidian);
  padding: 3px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
}

.seg-tabs button {
  border: 0;
  background: transparent;
  padding: 7px 6px;
  border-radius: 6px;
  font-size: 0.81rem;
  font-weight: 600;
  color: var(--ash);
  cursor: pointer;
}

.seg-tabs button[aria-pressed="true"] {
  background: var(--slate-3);
  color: var(--brass);
  box-shadow: inset 0 0 0 1px var(--brass-line);
}

.check-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 0.82rem;
  color: var(--ash);
  cursor: pointer;
}

.weakness-panel {
  border-top: 1px solid var(--hairline);
  padding-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.weakness-item {
  display: grid;
  grid-template-columns: 92px 1fr 44px;
  gap: 8px;
  align-items: center;
  font-size: 0.78rem;
}

.weakness-bar {
  height: 6px;
  background: var(--obsidian);
  border-radius: 99px;
  overflow: hidden;
}

.weakness-fill {
  height: 100%;
  background: linear-gradient(90deg, #BD923B, #E2BE6B);
  border-radius: 99px;
}

.stage-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.stage-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.empty-stage {
  background: var(--slate);
  border: 1px dashed var(--brass-line);
  border-radius: 14px;
  padding: 44px 28px;
  text-align: center;
}

.empty-stage h2 {
  font-family: var(--font-display);
  margin: 0 0 8px;
  font-size: 1.3rem;
}

.empty-stage p {
  margin: 0 auto 18px;
  color: var(--ash);
  max-width: 52ch;
  font-size: 0.9rem;
}

.error-banner {
  padding: 13px 16px;
  border-radius: 10px;
  background: var(--crimson-soft);
  border: 1px solid rgba(224, 82, 99, 0.4);
  color: #FFD6DB;
  font-size: 0.86rem;
}

.site-footer {
  width: min(1240px, calc(100% - 28px));
  margin: 0 auto 36px;
  padding-top: 18px;
  border-top: 1px solid var(--hairline);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 12px;
  font-size: 0.78rem;
  color: var(--muted);
}

@media (max-width: 960px) {
  .workbench-grid {
    grid-template-columns: 1fr;
  }

  .code-input, .text-field, .select-field {
    font-size: 16px;
  }
}
""".strip()


def _studio_ui_copy() -> dict[str, dict[str, str]]:
    return {
        "en": {
            "h1": "Paste your PoB2 build + Divine budget for ranked Top 3 upgrades",
            "lead": (
                "Powered by headless PathOfBuilding-PoE2 dewatering math (zero POESESSID): "
                "strips padded tooltip inflation, pinpoints slot bottlenecks, and generates "
                "a shareable PNG/HTML upgrade card."
            ),
            "examples": "Try a built-in 0.5.5 build",
            "zeroSetup": "Instant PoB2 run",
            "pob": "PoB2 share code or XML",
            "pobPh": "Paste your Path of Building (PoE2) eN... share code or XML...",
            "budget": "Total budget (Divine Orbs)",
            "priority": "Optimization priority",
            "pBal": "Balanced",
            "pDps": "Max DPS",
            "pEhp": "Max EHP",
            "league": "League",
            "liveTrade": "Query live Trade2 if reachable (graceful offline fallback)",
            "runBtn": "Run PoB2 upgrade audit",
            "runningBtn": "Evaluating in headless PoB2...",
            "weakness": "Slot upgrade headroom",
            "dlPng": "Export PNG card",
            "dlHtml": "Download shareable HTML",
            "copyMd": "Copy Markdown",
            "emptyTitle": "Ready to audit your next 10 Divine upgrades",
            "emptyDesc": (
                "Click a built-in 0.5.5 build on the left for an instant live PoB2 run, "
                "or paste your own eN... share code to compute your Top 3 "
                "DPS/EHP-per-Divine upgrades."
            ),
            "emptyCopy": "Copy AI copilot install",
        },
        "zh": {
            "h1": "粘贴 PoB2 分享码 + 神圣石预算，秒出 Top 3 真实提升处方卡",
            "lead": (
                "基于本地无头 PathOfBuilding-PoE2 去水精算（零 POESESSID）：自动剥离虚高面板、"
                "定位全身最弱部位，并生成可分享的 PNG / HTML 升级卡与市集筛选条件。"
            ),
            "examples": "一键体验内置流派样本",
            "zeroSetup": "免配置即点即测",
            "pob": "PoB2 分享码或 XML",
            "pobPh": "粘贴 Path of Building (PoE2) 导出的 eN... 分享码或 XML...",
            "budget": "升级总预算（神圣石 Divine）",
            "priority": "提升优先级",
            "pBal": "均衡攻防",
            "pDps": "极限 DPS",
            "pEhp": "生存 EHP",
            "league": "赛季名称",
            "liveTrade": "尝试拉取实时市集（离线自动回退本地 PoB2 精算）",
            "runBtn": "运行 PoB2 升级审计",
            "runningBtn": "正在无头 PoB2 中精算...",
            "weakness": "全身栏位短板热力排行",
            "dlPng": "导出 PNG 分享图",
            "dlHtml": "下载独立 HTML 卡",
            "copyMd": "复制 Markdown 报告",
            "emptyTitle": "准备好为你的流放之路 2 角色做 10D 体检了吗？",
            "emptyDesc": (
                "点击左侧任意内置流派样本立即演示，或粘贴你自己的 PoB2 eN... 分享码"
                "查看前 3 大性价比提升与市集搜索条件。"
            ),
            "emptyCopy": "复制 AI 副驾安装命令",
        },
    }


def render_web_studio_html(
    *,
    lang: CardLang = "en",
    default_league: str = DEFAULT_LEAGUE,
    default_live_trade: bool = True,
) -> str:
    """Render the interactive `GET /` PoE2 Build Upgrade Auditor web studio."""
    zh = lang == "zh"
    ui_all = _studio_ui_copy()
    c = ui_all[lang]
    examples = list_example_builds()
    examples_json = _safe_json_for_script(examples)
    ui_copy_json = _safe_json_for_script(ui_all)

    example_btns = []
    for ex in examples:
        lbl = ex["label_zh"] if zh else ex["label_en"]
        def_b = ex["default_budget_divine"]
        example_btns.append(
            f'<button type="button" class="btn example-btn js-example-btn" '
            f'data-example-id="{html.escape(ex["example_id"])}" '
            f'data-label-en="{html.escape(ex["label_en"])}" '
            f'data-label-zh="{html.escape(ex["label_zh"])}">'
            f'<span class="js-ex-lbl">{html.escape(lbl)}</span>'
            f'<span class="num" style="color:var(--brass);font-size:0.78rem;">{def_b:g}D</span>'
            f"</button>"
        )

    title_txt = (
        f"poe2brain · 10D 预算 Top 3 升级审计器（Patch {POE2_PATCH}）"
        if zh
        else f"poe2brain · 10D Budget -> Top 3 Upgrades Auditor (Patch {POE2_PATCH})"
    )
    en_pressed = "false" if zh else "true"
    zh_pressed = "true" if zh else "false"
    repo_href = html.escape(CN_REPO_URL if zh else REPO_URL, quote=True)
    init_cmd = html.escape(INSTALL_CMD_ZH if zh else INSTALL_CMD_EN)
    live_attr = "checked" if default_live_trade else ""
    league_esc = html.escape(default_league)

    return f"""<!DOCTYPE html>
<html lang="{"zh-CN" if zh else "en"}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title_txt)}</title>
  <style>
{CARD_DESIGN_CSS}
{WEB_STUDIO_CSS}
  </style>
</head>
<body>
  <header class="site-nav">
    <div class="nav-inner">
      <div class="brand-mark">
        <span class="brand-title">poe2brain</span>
        <span class="brand-badge">Patch {html.escape(POE2_PATCH)} · Upgrade Clinic</span>
      </div>
      <div class="toolbar-group">
        <div class="lang-pill" role="group" aria-label="Language">
          <button type="button" id="nav-lang-en" aria-pressed="{en_pressed}">EN</button>
          <button type="button" id="nav-lang-zh" aria-pressed="{zh_pressed}">中文</button>
        </div>
        <a class="btn btn-sm" href="{repo_href}" id="nav-repo-link"
          target="_blank" rel="noopener noreferrer">GitHub</a>
      </div>
    </div>
  </header>

  <main class="studio-wrap">
    <section class="hero-intro">
      <h1 id="hero-h1">{html.escape(c["h1"])}</h1>
      <p id="hero-lead">{html.escape(c["lead"])}</p>
    </section>

    <div class="workbench-grid">
      <aside class="forge-panel" aria-label="Audit controls">
        <div class="field-group">
          <div class="field-label">
            <span id="lbl-examples">{html.escape(c["examples"])}</span>
            <span class="field-hint" id="lbl-zero-setup">{html.escape(c["zeroSetup"])}</span>
          </div>
          <div class="example-row">
            {"".join(example_btns)}
          </div>
        </div>

        <form id="audit-form" novalidate>
          <div class="field-group" style="margin-bottom:14px;">
            <label class="field-label" for="pob-code-input">
              <span id="lbl-pob">{html.escape(c["pob"])}</span>
              <span class="field-hint">eN... / &lt;PathOfBuilding2&gt;</span>
            </label>
            <textarea id="pob-code-input" class="code-input" spellcheck="false"
              placeholder="{html.escape(c["pobPh"])}"></textarea>
          </div>

          <div class="field-group" style="margin-bottom:14px;">
            <label class="field-label" for="budget-input">
              <span id="lbl-budget">{html.escape(c["budget"])}</span>
            </label>
            <div class="budget-row">
              <input id="budget-input" type="number" class="text-field num"
                min="{MIN_DIVINE_BUDGET}" max="{MAX_DIVINE_BUDGET:.0f}" step="0.5" value="10" />
              <div class="preset-chips">
                <button type="button" class="chip-btn js-budget-chip"
                  data-val="5" aria-pressed="false">5D</button>
                <button type="button" class="chip-btn js-budget-chip"
                  data-val="10" aria-pressed="true">10D</button>
                <button type="button" class="chip-btn js-budget-chip"
                  data-val="25" aria-pressed="false">25D</button>
                <button type="button" class="chip-btn js-budget-chip"
                  data-val="50" aria-pressed="false">50D</button>
              </div>
            </div>
          </div>

          <div class="field-group" style="margin-bottom:14px;">
            <span class="field-label" id="lbl-priority">{html.escape(c["priority"])}</span>
            <div class="seg-tabs" role="group" aria-labelledby="lbl-priority">
              <button type="button" class="js-prio-btn" data-prio="balanced"
                aria-pressed="true" id="prio-balanced">{html.escape(c["pBal"])}</button>
              <button type="button" class="js-prio-btn" data-prio="dps"
                aria-pressed="false" id="prio-dps">{html.escape(c["pDps"])}</button>
              <button type="button" class="js-prio-btn" data-prio="ehp"
                aria-pressed="false" id="prio-ehp">{html.escape(c["pEhp"])}</button>
            </div>
          </div>

          <div class="field-group" style="margin-bottom:12px;">
            <label class="field-label" for="league-input">
              <span id="lbl-league">{html.escape(c["league"])}</span>
            </label>
            <input id="league-input" type="text" class="text-field"
              value="{league_esc}" maxlength="64" />
          </div>

          <label class="check-row" style="margin-bottom:16px;">
            <input id="live-trade-check" type="checkbox" {live_attr} />
            <span id="lbl-live-trade">{html.escape(c["liveTrade"])}</span>
          </label>

          <button type="submit" class="btn btn-primary" id="submit-audit-btn"
            style="width:100%;padding:11px 16px;font-size:0.94rem;">
            {html.escape(c["runBtn"])}
          </button>
        </form>

        <div class="weakness-panel" id="weakness-panel" hidden>
          <div class="field-label">
            <span id="lbl-weakness">{html.escape(c["weakness"])}</span>
            <span class="field-hint num">PoB2</span>
          </div>
          <div id="weakness-rows"></div>
        </div>
      </aside>

      <section class="stage-panel" aria-live="polite">
        <div id="error-box" class="error-banner" hidden></div>

        <div class="stage-actions" id="stage-actions" hidden>
          <div class="toolbar-group">
            <button type="button" class="btn btn-primary"
              id="btn-dl-png">{html.escape(c["dlPng"])}</button>
            <button type="button" class="btn"
              id="btn-dl-html">{html.escape(c["dlHtml"])}</button>
            <button type="button" class="btn"
              id="btn-copy-md">{html.escape(c["copyMd"])}</button>
          </div>
        </div>

        <div id="stage-mount">
          <div class="empty-stage" id="empty-stage">
            <h2 id="empty-title">{html.escape(c["emptyTitle"])}</h2>
            <p id="empty-desc">{html.escape(c["emptyDesc"])}</p>
            <div class="install-box" style="max-width:680px;margin:0 auto;">
              <code id="empty-install-code">{init_cmd}</code>
              <button type="button" class="btn btn-sm js-copy-btn" id="empty-copy-install"
                data-copy="{init_cmd}">{html.escape(c["emptyCopy"])}</button>
            </div>
          </div>
        </div>
      </section>
    </div>
  </main>

  <footer class="site-footer">
    <span>poe2brain v{html.escape(__version__)} ·
      Patch {html.escape(POE2_PATCH)} · Zero POESESSID</span>
    <span>{html.escape(ATTRIBUTION)}</span>
  </footer>

  <script>
    const EXAMPLES = {examples_json};
    const INSTALL_CMDS = {_safe_json_for_script({"en": INSTALL_CMD_EN, "zh": INSTALL_CMD_ZH})};
    const REPO_URLS = {_safe_json_for_script({"en": REPO_URL, "zh": CN_REPO_URL})};
    const UI_COPY = {ui_copy_json};
    let currentLang = "{lang}";
    let currentPriority = "balanced";
    let lastResponse = null;

{CARD_INTERACTIVE_JS}

    function renderWeaknesses(report) {{
      const panel = document.getElementById("weakness-panel");
      const box = document.getElementById("weakness-rows");
      if (!report || !report.slot_weaknesses || !report.slot_weaknesses.length) {{
        panel.hidden = true;
        return;
      }}
      panel.hidden = false;
      const zh = currentLang === "zh";
      box.textContent = "";
      report.slot_weaknesses.slice(0, 6).forEach((w) => {{
        const lbl = String((zh ? w.slot_zh : w.slot) || "");
        const rawScore = Number(w.headroom_score || 0);
        const score = Number.isFinite(rawScore) ? Math.max(0, Math.min(100, rawScore)) : 0;
        const tip = String((zh ? w.summary_zh : w.summary_en) || "");
        const row = document.createElement("div");
        row.className = "weakness-item";
        row.setAttribute("title", tip);
        const lblSpan = document.createElement("span");
        lblSpan.style.cssText =
          "color:var(--ash);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;";
        lblSpan.textContent = lbl;
        const bar = document.createElement("div");
        bar.className = "weakness-bar";
        const fill = document.createElement("div");
        fill.className = "weakness-fill";
        fill.style.width = `${{score}}%`;
        bar.appendChild(fill);
        const numSpan = document.createElement("span");
        numSpan.className = "num";
        numSpan.style.cssText = "text-align:right;color:var(--bone);";
        numSpan.textContent = String(Math.round(score));
        row.appendChild(lblSpan);
        row.appendChild(bar);
        row.appendChild(numSpan);
        box.appendChild(row);
      }});
    }}

    function applyStudioLang(nextLang) {{
      currentLang = nextLang === "zh" ? "zh" : "en";
      const c = UI_COPY[currentLang];
      document.documentElement.lang = currentLang === "zh" ? "zh-CN" : "en";
      const navEn = document.getElementById("nav-lang-en");
      const navZh = document.getElementById("nav-lang-zh");
      navEn.setAttribute("aria-pressed", String(currentLang === "en"));
      navZh.setAttribute("aria-pressed", String(currentLang === "zh"));
      document.getElementById("nav-repo-link").href = REPO_URLS[currentLang];
      document.getElementById("hero-h1").textContent = c.h1;
      document.getElementById("hero-lead").textContent = c.lead;
      document.getElementById("lbl-examples").textContent = c.examples;
      document.getElementById("lbl-zero-setup").textContent = c.zeroSetup;
      document.getElementById("lbl-pob").textContent = c.pob;
      document.getElementById("pob-code-input").placeholder = c.pobPh;
      document.getElementById("lbl-budget").textContent = c.budget;
      document.getElementById("lbl-priority").textContent = c.priority;
      document.getElementById("prio-balanced").textContent = c.pBal;
      document.getElementById("prio-dps").textContent = c.pDps;
      document.getElementById("prio-ehp").textContent = c.pEhp;
      document.getElementById("lbl-league").textContent = c.league;
      document.getElementById("lbl-live-trade").textContent = c.liveTrade;
      document.getElementById("submit-audit-btn").textContent = c.runBtn;
      document.getElementById("lbl-weakness").textContent = c.weakness;
      document.getElementById("btn-dl-png").textContent = c.dlPng;
      document.getElementById("btn-dl-html").textContent = c.dlHtml;
      document.getElementById("btn-copy-md").textContent = c.copyMd;

      const attrKey = currentLang === "zh" ? "data-label-zh" : "data-label-en";
      document.querySelectorAll(".js-example-btn").forEach((b) => {{
        const span = b.querySelector(".js-ex-lbl");
        if (span) span.textContent = b.getAttribute(attrKey);
      }});

      const emptyCode = document.getElementById("empty-install-code");
      if (emptyCode) {{
        emptyCode.textContent = INSTALL_CMDS[currentLang];
        const copyBtn = document.getElementById("empty-copy-install");
        copyBtn.textContent = c.emptyCopy;
        copyBtn.setAttribute("data-copy", INSTALL_CMDS[currentLang]);
        document.getElementById("empty-title").textContent = c.emptyTitle;
        document.getElementById("empty-desc").textContent = c.emptyDesc;
      }}

      if (lastResponse && lastResponse.card_fragments) {{
        const mount = document.getElementById("stage-mount");
        mount.innerHTML = lastResponse.card_fragments[currentLang];
        bindCopyButtons(mount);
        renderWeaknesses(lastResponse.report);
      }}
    }}

    async function runAudit() {{
      const errBox = document.getElementById("error-box");
      errBox.hidden = true;
      const pobCode = document.getElementById("pob-code-input").value.trim();
      const budgetVal = Number(document.getElementById("budget-input").value);
      const leagueInput = document.getElementById("league-input").value.trim();
      const leagueVal = leagueInput || "{league_esc}";
      const liveTrade = document.getElementById("live-trade-check").checked;
      const btn = document.getElementById("submit-audit-btn");
      const c = UI_COPY[currentLang];

      if (!pobCode) {{
        errBox.textContent = currentLang === "zh"
          ? "请先粘贴 PoB2 分享码 / XML，或点击上方内置流派样本。"
          : "Paste a PoB2 share code / XML first, or click a built-in example build above.";
        errBox.hidden = false;
        return;
      }}

      btn.disabled = true;
      btn.textContent = c.runningBtn;
      try {{
        const resp = await fetch("/api/audit", {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{
            pob_code: pobCode,
            budget_divine: budgetVal,
            priority: currentPriority,
            league: leagueVal,
            lang: currentLang,
            live_trade: liveTrade,
            include_card_html: true
          }})
        }});
        const data = await resp.json();
        if (!resp.ok || !data.ok) {{
          const msg = data.error || ("HTTP " + resp.status);
          const hint = data.hint ? (" — " + data.hint) : "";
          errBox.textContent = msg + hint;
          errBox.hidden = false;
          return;
        }}
        lastResponse = data;
        document.getElementById("stage-actions").hidden = false;
        const mount = document.getElementById("stage-mount");
        mount.innerHTML = data.card_fragments[currentLang];
        bindCopyButtons(mount);
        renderWeaknesses(data.report);
      }} catch (e) {{
        const pfx = currentLang === "zh" ? "请求失败：" : "Audit request failed: ";
        errBox.textContent = pfx + String(e);
        errBox.hidden = false;
      }} finally {{
        btn.disabled = false;
        btn.textContent = UI_COPY[currentLang].runBtn;
      }}
    }}

    document.getElementById("nav-lang-en").addEventListener("click", () => applyStudioLang("en"));
    document.getElementById("nav-lang-zh").addEventListener("click", () => applyStudioLang("zh"));

    document.querySelectorAll(".js-budget-chip").forEach((chip) => {{
      chip.addEventListener("click", () => {{
        document.getElementById("budget-input").value = chip.dataset.val;
        document.querySelectorAll(".js-budget-chip").forEach((c) => {{
          c.setAttribute("aria-pressed", String(c === chip));
        }});
      }});
    }});

    document.querySelectorAll(".js-prio-btn").forEach((b) => {{
      b.addEventListener("click", () => {{
        currentPriority = b.dataset.prio;
        document.querySelectorAll(".js-prio-btn").forEach((x) => {{
          x.setAttribute("aria-pressed", String(x === b));
        }});
      }});
    }});

    document.querySelectorAll(".js-example-btn").forEach((b) => {{
      b.addEventListener("click", () => {{
        const ex = EXAMPLES.find((x) => x.example_id === b.dataset.exampleId);
        if (!ex) return;
        document.getElementById("pob-code-input").value = ex.pob_code;
        document.getElementById("budget-input").value = ex.default_budget_divine;
        runAudit();
      }});
    }});

    document.getElementById("audit-form").addEventListener("submit", (ev) => {{
      ev.preventDefault();
      runAudit();
    }});

    document.getElementById("btn-dl-png").addEventListener("click", () => {{
      if (lastResponse && lastResponse.report) {{
        exportAuditCardPng(lastResponse.report, currentLang);
      }}
    }});

    document.getElementById("btn-dl-html").addEventListener("click", () => {{
      if (!lastResponse || !lastResponse.standalone_card_html) return;
      const blob = new Blob(
        [lastResponse.standalone_card_html],
        {{ type: "text/html;charset=utf-8" }}
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const rawName = String(lastResponse.report.character_name || "poe2_build");
      const slug = rawName.replace(/[^a-zA-Z0-9_-]+/g, "_");
      a.href = url;
      a.download = slug + "_" + lastResponse.report.budget_divine + "D_card.html";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
    }});

    document.getElementById("btn-copy-md").addEventListener("click", async () => {{
      if (!lastResponse || !lastResponse.report) return;
      const r = lastResponse.report;
      const zh = currentLang === "zh";
      const asc = (zh ? r.ascendancy_name_zh : r.ascendancy_name) || r.class_name;
      const planLbl = zh ? "升级处方" : "Upgrade Plan";
      const dSign = r.combined_dps_pct >= 0 ? "+" : "";
      const eSign = r.combined_ehp_pct >= 0 ? "+" : "";
      const bDps = Math.round(r.baseline_dps).toLocaleString();
      const pDps = Math.round(r.projected_dps).toLocaleString();
      const bEhp = Math.round(r.baseline_ehp).toLocaleString();
      const pEhp = Math.round(r.projected_ehp).toLocaleString();
      const lines = [
        `### ${{r.character_name}} · Lv.${{r.level}} ${{asc}} (${{r.budget_divine}}D ${{planLbl}})`,
        `- DPS: ${{bDps}} -> **${{pDps}}** (${{dSign}}${{r.combined_dps_pct}}%)`,
        `- EHP: ${{bEhp}} -> **${{pEhp}}** (${{eSign}}${{r.combined_ehp_pct}}%)`,
        ""
      ];
      (r.top_upgrades || []).forEach((u) => {{
        const slot = zh ? u.slot_zh : u.slot;
        const title = zh ? u.title_zh : u.title_en;
        const ud = (u.dps_pct >= 0 ? "+" : "") + u.dps_pct + "%";
        const ue = (u.ehp_pct >= 0 ? "+" : "") + u.ehp_pct + "%";
        const head = `${{u.rank}}. **[${{slot}}] ${{title}}** (~${{u.estimated_cost_divine}}D)`;
        lines.push(`${{head}} — DPS ${{ud}}, EHP ${{ue}}`);
        lines.push(`   - ${{zh ? u.trade_filter_hint_zh : u.trade_filter_hint_en}}`);
      }});
      lines.push("", `> Generated by poe2brain (${{REPO_URLS[currentLang]}})`);
      try {{
        await navigator.clipboard.writeText(lines.join("\\n"));
        const btn = document.getElementById("btn-copy-md");
        const prev = btn.textContent;
        btn.textContent = zh ? "已复制 Markdown" : "Copied Markdown";
        setTimeout(() => {{ btn.textContent = prev; }}, 1400);
      }} catch (_) {{}}
    }});

    bindCopyButtons(document);
  </script>
</body>
</html>
"""


class AuditWebEngine:
    """Thread-safe HTTP request dispatcher for the Upgrade Auditor web application."""

    def __init__(
        self,
        *,
        service: BuildService | None = None,
        default_league: str = DEFAULT_LEAGUE,
        default_lang: CardLang = "en",
        default_live_trade: bool = True,
        max_payload_bytes: int = MAX_AUDIT_PAYLOAD_BYTES,
        audit_fn: Callable[..., UpgradeAuditReport] = audit_build_upgrades,
    ) -> None:
        self._owns_service = service is None
        self._service = service
        self._lock = threading.Lock()
        self.default_league = default_league
        self.default_lang: CardLang = default_lang
        self.default_live_trade = default_live_trade
        self.max_payload_bytes = max_payload_bytes
        self._audit_fn = audit_fn

    def _get_service(self) -> BuildService:
        if self._service is None:
            self._service = BuildService()
        return self._service

    def close(self) -> None:
        with self._lock:
            if self._owns_service and self._service is not None:
                self._service.close()
                self._service = None

    def handle_request(
        self,
        method: str,
        raw_target: str,
        headers: Mapping[str, str],
        body: bytes = b"",
    ) -> HttpResponse:
        verb = method.upper()
        parsed = urlsplit(raw_target)
        path = parsed.path or "/"
        query = parse_qs(parsed.query)

        if path == "/":
            if verb not in ("GET", "HEAD"):
                return _error_response(
                    405, "method_not_allowed", f"Method {verb} not allowed on '/'."
                )
            q_lang = (query.get("lang") or [self.default_lang])[0].strip().lower()
            page_lang: CardLang = "zh" if q_lang.startswith("zh") or q_lang == "cn" else "en"
            page_bytes = render_web_studio_html(
                lang=page_lang,
                default_league=self.default_league,
                default_live_trade=self.default_live_trade,
            ).encode("utf-8")
            return HttpResponse(
                status=200,
                content_type="text/html; charset=utf-8",
                body=b"" if verb == "HEAD" else page_bytes,
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )

        if path == "/api/health":
            if verb != "GET":
                return _error_response(405, "method_not_allowed", "Use GET on /api/health.")
            return _json_response(
                200,
                {
                    "ok": True,
                    "version": __version__,
                    "patch": POE2_PATCH,
                    "default_league": self.default_league,
                },
            )

        if path == "/api/examples":
            if verb != "GET":
                return _error_response(405, "method_not_allowed", "Use GET on /api/examples.")
            return _json_response(200, {"ok": True, "examples": list_example_builds()})

        if path == "/api/audit":
            if verb != "POST":
                return _error_response(
                    405, "method_not_allowed", "Use POST with application/json on /api/audit."
                )
            return self._handle_post_audit(headers, body)

        return _error_response(404, "not_found", f"Unknown route {path!r}.")

    def _handle_post_audit(self, headers: Mapping[str, str], body: bytes) -> HttpResponse:
        lower_headers = {k.lower(): v for k, v in headers.items()}
        ctype = lower_headers.get("content-type", "")
        if not ctype.lower().startswith("application/json"):
            return _error_response(
                415,
                "unsupported_media_type",
                "Content-Type must be 'application/json'.",
            )

        if len(body) > self.max_payload_bytes:
            return _error_response(
                413,
                "payload_too_large",
                f"Request payload exceeds {self.max_payload_bytes:,} bytes limit.",
            )

        if not body:
            return _error_response(400, "empty_body", "Request JSON body cannot be empty.")

        try:
            decoded_text = body.decode("utf-8")
            raw_json = json.loads(decoded_text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(
                400,
                "invalid_json",
                f"Malformed UTF-8 JSON body: {exc}",
            )

        if not isinstance(raw_json, dict):
            return _error_response(
                400,
                "invalid_json_type",
                "JSON payload must be an object.",
            )

        # Allow `source` or `build` as ergonomic aliases if `pob_code` is omitted
        normalized_dict = dict(raw_json)
        if "pob_code" not in normalized_dict:
            for alias_key in ("source", "build"):
                if alias_key in normalized_dict:
                    normalized_dict["pob_code"] = normalized_dict.pop(alias_key)
                    break

        try:
            req = AuditHttpRequest.model_validate(normalized_dict)
        except ValidationError as exc:
            errs = exc.errors()
            first = errs[0] if errs else {}
            loc = ".".join(str(p) for p in first.get("loc", ()))
            msg = f"{loc}: {first.get('msg', 'invalid value')}" if loc else str(exc)
            return _error_response(
                422,
                "validation_error",
                msg,
                details=[
                    {
                        "loc": [str(p) for p in e.get("loc", ())],
                        "msg": e.get("msg", ""),
                        "type": e.get("type", ""),
                    }
                    for e in errs
                ],
            )

        eff_live = self.default_live_trade if req.live_trade is None else bool(req.live_trade)

        try:
            with self._lock:
                svc = self._get_service()
            audit_kwargs: dict[str, Any] = {
                "budget_divine": req.budget_divine,
                "league": req.league,
                "priority": req.priority,
                "character_name": req.character_name,
                "dewater": req.dewater,
                "live_trade": eff_live,
                "allow_file_paths": False,
                "allow_remote_urls": False,
                "service": svc,
            }
            if self._audit_fn is audit_build_upgrades:
                audit_kwargs["pob_lock"] = self._lock
            report = self._audit_fn(req.pob_code, **audit_kwargs)
        except (ValueError, binascii.Error, zlib.error, ET.ParseError, Pob2BridgeError) as exc:
            hint = (
                "请粘贴有效的流放之路 2 PoB 分享码（eN...）或 <PathOfBuilding2> XML。"
                if req.lang == "zh"
                else (
                    "Paste a valid Path of Exile 2 PoB share code (eN...) "
                    "or <PathOfBuilding2> XML."
                )
            )
            return _error_response(422, "invalid_build_code", str(exc), hint=hint)
        except Exception:
            return _error_response(
                500,
                "engine_error",
                "Headless PoB2 engine encountered an unexpected calculation error.",
            )

        out: dict[str, Any] = {
            "ok": True,
            "report": report.model_dump(mode="json"),
        }
        if req.include_card_html:
            out["card_fragments"] = {
                "en": render_upgrade_card_fragment(report, lang="en"),
                "zh": render_upgrade_card_fragment(report, lang="zh"),
            }
            out["standalone_card_html"] = render_upgrade_card_html(report, lang=req.lang)
        return _json_response(200, out)


def create_audit_http_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    engine: AuditWebEngine | None = None,
    default_league: str = DEFAULT_LEAGUE,
    default_lang: CardLang = "en",
    default_live_trade: bool = True,
) -> ThreadingHTTPServer:
    """Create a stdlib `ThreadingHTTPServer` bound to `(host, port)`."""
    app_engine = engine or AuditWebEngine(
        default_league=default_league,
        default_lang=default_lang,
        default_live_trade=default_live_trade,
    )

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _dispatch(self, method: str) -> None:
            hdrs = {k: v for k, v in self.headers.items()}
            body = b""
            if method == "POST":
                raw_len = self.headers.get("Content-Length")
                if raw_len is None:
                    resp = _error_response(
                        411,
                        "length_required",
                        "Content-Length header is required on POST requests.",
                    )
                    self._send(resp)
                    return
                try:
                    clen = int(raw_len.strip())
                except ValueError:
                    resp = _error_response(
                        400, "invalid_content_length", "Invalid Content-Length header."
                    )
                    self._send(resp)
                    return
                if clen < 0:
                    resp = _error_response(
                        400, "invalid_content_length", "Negative Content-Length header."
                    )
                    self._send(resp)
                    return
                if clen > app_engine.max_payload_bytes:
                    # Drain up to a tiny window then close cleanly with 413
                    resp = _error_response(
                        413,
                        "payload_too_large",
                        f"Request payload ({clen:,} bytes) exceeds "
                        f"{app_engine.max_payload_bytes:,} bytes limit.",
                    )
                    self._send(resp, close_conn=True)
                    return
                body = self.rfile.read(clen) if clen > 0 else b""

            resp = app_engine.handle_request(method, self.path, hdrs, body)
            self._send(resp)

        def _send(self, resp: HttpResponse, *, close_conn: bool = False) -> None:
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(resp.body)))
            if close_conn:
                self.send_header("Connection", "close")
                self.close_connection = True
            for hk, hv in resp.headers.items():
                self.send_header(hk, hv)
            self.end_headers()
            if resp.body:
                self.wfile.write(resp.body)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_HEAD(self) -> None:  # noqa: N802
            self._dispatch("HEAD")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._dispatch("PUT")

        def do_DELETE(self) -> None:  # noqa: N802
            self._dispatch("DELETE")

    srv = ThreadingHTTPServer((host, port), _Handler)
    srv.audit_engine = app_engine  # type: ignore[attr-defined]
    return srv
