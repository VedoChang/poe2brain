# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.http import BrowserVerificationRequired
from poe2brain.models.builds import BuildStats, ItemUpgradeDiff, SlotStatWeights
from poe2brain.models.common import SaleType
from poe2brain.models.trade import TradeListing
from poe2brain.pob import BuildService
from poe2brain.pob.upgrades import LiveSlotUpgradeReport, LiveUpgradeCandidate
from poe2brain.upgrade_auditor import (
    _allocate_slot_budgets,
    _is_safe_upgrade,
    _priority_gain_score,
    audit_build_upgrades,
    get_example_build,
    list_example_builds,
    normalize_upgrade_priority,
    parse_divine_budget,
)
from poe2brain.upgrade_card import render_upgrade_card_html
from poe2brain.web_app import AuditWebEngine, create_audit_http_server

# ---------------------------------------------------------------------------
# 1. Pure Math, Budget Parsing, Allocation & Safety Guardrail Unit Tests
# ---------------------------------------------------------------------------


def test_parse_divine_budget_and_priority_validation() -> None:
    assert parse_divine_budget(None) == 10.0
    assert parse_divine_budget("") == 10.0
    assert parse_divine_budget(10) == 10.0
    assert parse_divine_budget(5.256) == 5.26
    assert parse_divine_budget("10d") == 10.0
    assert parse_divine_budget("  25 DIV ") == 25.0
    assert parse_divine_budget("0.5 divine") == 0.5

    for invalid in (0, -3, 25_000, "50ex", "abc", True, False, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            parse_divine_budget(invalid)  # type: ignore[arg-type]

    assert normalize_upgrade_priority(None) == "balanced"
    assert normalize_upgrade_priority("DPS") == "dps"
    assert normalize_upgrade_priority("ehp") == "ehp"
    assert normalize_upgrade_priority("defence") == "ehp"
    with pytest.raises(ValueError):
        normalize_upgrade_priority("magic_find")


@pytest.mark.parametrize("budget", [0.3, 1.0, 5.0, 10.0, 37.5, 100.0])
def test_allocate_slot_budgets_never_exceeds_ceiling(budget: float) -> None:
    assert _allocate_slot_budgets(budget, 0) == []
    for n in (1, 2, 3, 4):
        slices = _allocate_slot_budgets(budget, n)
        assert len(slices) == n
        assert all(s > 0 for s in slices)
        assert round(sum(slices[:3]), 4) <= round(budget + 1e-6, 4)


def test_priority_scoring_and_spirit_resist_safety() -> None:
    baseline = BuildStats(
        level=90,
        effective_dps=50_000.0,
        total_ehp=12_000.0,
        fire_resist=75.0,
        cold_resist=55.0,
        lightning_resist=75.0,
        chaos_resist=20.0,
        spirit_unreserved=-40,
        attributes_met=True,
    )
    dps_heavy = ItemUpgradeDiff(
        equipment_slot="Weapon 1",
        full_dps_before=50_000.0,
        full_dps_after=70_000.0,
        full_dps_delta=20_000.0,
        full_dps_pct=40.0,
        total_ehp_before=12_000.0,
        total_ehp_after=12_000.0,
        total_ehp_delta=0.0,
        total_ehp_pct=0.0,
    )
    ehp_resist_fix = ItemUpgradeDiff(
        equipment_slot="Helmet",
        full_dps_before=50_000.0,
        full_dps_after=50_000.0,
        full_dps_delta=0.0,
        full_dps_pct=0.0,
        total_ehp_before=12_000.0,
        total_ehp_after=16_200.0,
        total_ehp_delta=4_200.0,
        total_ehp_pct=35.0,
        resist_deltas={"fire": 0.0, "cold": 20.0, "lightning": 0.0, "chaos": 19.0},
    )

    assert _priority_gain_score(dps_heavy, baseline, "dps") > _priority_gain_score(
        ehp_resist_fix, baseline, "dps"
    )
    assert _priority_gain_score(ehp_resist_fix, baseline, "ehp") > _priority_gain_score(
        dps_heavy, baseline, "ehp"
    )

    # Pre-existing negative Spirit (-40) stays allowed when Spirit deficit does not grow
    assert _is_safe_upgrade(
        dps_heavy,
        baseline,
        ["Insufficient Spirit after swap (SpiritUnreserved = -40)"],
        "balanced",
    )
    # Growing the Spirit deficit (-40 -> -60) is rejected
    worsened_spirit = dps_heavy.model_copy(update={"spirit_unreserved_delta": -20})
    assert not _is_safe_upgrade(worsened_spirit, baseline, [], "balanced")

    # Uncapping a previously capped elemental resistance (75% -> 60%) is rejected
    uncaps_fire = dps_heavy.model_copy(update={"resist_deltas": {"fire": -15.0}})
    assert not _is_safe_upgrade(uncaps_fire, baseline, [], "balanced")


# ---------------------------------------------------------------------------
# 2. Headless PoB2 Offline & Mocked-Live Auditor Integration Tests
# ---------------------------------------------------------------------------


def test_offline_upgrade_auditor_ranks_top3_and_preserves_caller_slot(
    shared_pob_service: BuildService,
) -> None:
    examples = list_example_builds()
    assert len(examples) >= 2
    preset = get_example_build("amazon")

    shared_pob_service.create_character("Warrior", "Titan", level=55, slot="caller_keep")
    before_stats = shared_pob_service.get_stats("caller_keep")

    report = audit_build_upgrades(
        preset.pob_code,
        budget_divine=10.0,
        priority="balanced",
        live_trade=False,
        service=shared_pob_service,
    )

    assert report.pricing_mode == "offline_pob2"
    assert report.divine_exalted_rate is None
    assert report.character_name == "Valeria_Frostbow"
    assert report.ascendancy_name == "Amazon"
    assert report.ascendancy_name_zh == "亚马逊"
    assert report.main_skill == "Ice Shot"
    assert report.main_skill_zh == "冰霜射击"
    assert report.bottlenecks_zh and all(
        any("\u4e00" <= ch <= "\u9fff" for ch in b) for b in report.bottlenecks_zh
    )
    assert len(report.top_upgrades) == 3
    assert len({u.slot for u in report.top_upgrades}) == 3
    assert report.estimated_spend_divine <= report.budget_divine == 10.0
    assert report.projected_dps > report.baseline_dps
    assert report.projected_ehp > report.baseline_ehp
    assert report.projected_resists["cold"] >= 75.0

    # Ranked strictly descending by priority_score_per_divine
    rois = [u.priority_score_per_divine for u in report.top_upgrades]
    assert rois == sorted(rois, reverse=True)
    for u in report.top_upgrades:
        assert u.estimated_cost_exalted is None
        assert u.trade_url.startswith("https://")
        assert (
            u.trade2_query["query"]["filters"]["trade_filters"]["filters"]["price"]["option"]
            == "divine"
        )
        assert u.rationale_en and u.rationale_zh
        assert u.trade_filter_hint_en and u.trade_filter_hint_zh
        assert all(any("\u4e00" <= ch <= "\u9fff" for ch in chip) for chip in u.key_affixes_zh)

    # Caller's active PoB2 slot was not mutated or overwritten
    assert shared_pob_service.get_stats("caller_keep") == before_stats


def test_auditor_graceful_fallback_on_network_failure_and_live_buyout_path(
    shared_pob_service: BuildService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Network / Cloudflare challenge triggers clean offline fallback
    def _boom_rates(_league: str) -> object:
        raise BrowserVerificationRequired(
            "https://poe.ninja/challenge",
            "Complete browser verification first.",
        )

    monkeypatch.setattr(shared_pob_service._economy_service, "get_reference_rates", _boom_rates)
    fallback_rep = audit_build_upgrades(
        "example:spark",
        budget_divine=10.0,
        priority="ehp",
        live_trade=True,
        service=shared_pob_service,
    )
    assert fallback_rep.pricing_mode == "offline_pob2"
    assert fallback_rep.offline_reason == "economy_unavailable:BrowserVerificationRequired"
    assert len(fallback_rep.top_upgrades) >= 2
    assert fallback_rep.projected_ehp > fallback_rep.baseline_ehp

    # 2. Live Trade2 buyout path converts Exalted -> Divine accurately
    monkeypatch.setattr(
        shared_pob_service._economy_service,
        "get_reference_rates",
        lambda _league: SimpleNamespace(divine_exalted=200.0, chaos_exalted=3.0),
    )

    def _fake_live_upgrades(slot_name: str, **kwargs: object) -> LiveSlotUpgradeReport:
        listing = TradeListing(
            listing_id=f"live_{slot_name}",
            item_name="Storm Fang",
            base_type="Attuned Wand" if slot_name == "Weapon 1" else "Solar Amulet",
            item_level=82,
            price_amount=400.0,
            price_currency="exalted",
            price_exalted=400.0,
            sale_type=SaleType.SECURABLE,
            account_name="seller_1",
            mod_lines=["92% increased Spell Damage", "+3 to Level of all Spell Skills"],
            pob_item_text=(
                "Rarity: RARE\nStorm Fang\nAttuned Wand\nImplicits: 0\n"
                "92% increased Spell Damage\n+3 to Level of all Spell Skills"
                if slot_name == "Weapon 1"
                else "Rarity: RARE\nSun Crest\nSolar Amulet\nImplicits: 0\n"
                "+2 to Level of all Spell Skills\n+90 to maximum Energy Shield\n"
                "+35% to Lightning Resistance\n+35 to Intelligence"
            ),
        )
        diff = ItemUpgradeDiff(
            equipment_slot=slot_name,
            candidate_label=f"Live {slot_name}",
            candidate_item_text=listing.pob_item_text,
            price_exalted=400.0,
            full_dps_before=400.0,
            full_dps_after=760.0,
            full_dps_delta=360.0,
            full_dps_pct=90.0,
            total_ehp_before=5400.0,
            total_ehp_after=6200.0,
            total_ehp_delta=800.0,
            total_ehp_pct=14.8,
            resist_deltas={"fire": 0.0, "cold": 0.0, "lightning": 25.0, "chaos": 0.0},
        )
        return LiveSlotUpgradeReport(
            equipment_slot=slot_name,
            slot_weights=SlotStatWeights(
                equipment_slot=slot_name,
                objective="FullDPS",
                weights=[],
                trade2_weighted_filter={"query": {"filters": {}, "stats": []}},
            ),
            candidates=[
                LiveUpgradeCandidate(
                    rank=1,
                    listing=listing,
                    trade_url=f"https://www.pathofexile.com/trade2/search/poe2/Forbidden%20Rites/q_{slot_name}",
                    upgrade_diff=diff,
                    effective_total_cost_exalted=400.0,
                )
            ],
        )

    monkeypatch.setattr(shared_pob_service, "find_live_slot_upgrades", _fake_live_upgrades)
    live_rep = audit_build_upgrades(
        "example:spark",
        budget_divine=10.0,
        priority="dps",
        live_trade=True,
        service=shared_pob_service,
    )
    assert live_rep.pricing_mode == "live_trade2"
    assert live_rep.divine_exalted_rate == 200.0
    assert live_rep.top_upgrades[0].cost_basis == "live_buyout"
    assert live_rep.top_upgrades[0].estimated_cost_divine == 2.0
    assert live_rep.top_upgrades[0].estimated_cost_exalted == 400.0
    assert live_rep.top_upgrades[0].listing_id is not None


# ---------------------------------------------------------------------------
# 3. Bilingual Shareable HTML Card & XSS Escape Tests
# ---------------------------------------------------------------------------


def test_bilingual_shareable_html_card_and_xss_escaping(
    shared_pob_service: BuildService,
) -> None:
    rep = audit_build_upgrades(
        "example:amazon",
        budget_divine=10.0,
        character_name='<script>alert("xss")</script>',
        live_trade=False,
        service=shared_pob_service,
    )
    html_en = render_upgrade_card_html(rep, lang="en")
    html_zh = render_upgrade_card_html(rep, lang="zh")

    assert '<html lang="en">' in html_en
    assert "Sustainable Pinnacle DPS" in html_en
    assert "Export PNG card" in html_en
    assert "uv run poe2 setup-mcp" in html_en
    assert '<script src="http' not in html_en
    assert '<link rel="stylesheet" href="http' not in html_en

    assert '<html lang="zh-CN">' in html_zh
    assert "去水实战 DPS" in html_zh
    assert "导出高清 PNG 卡" in html_zh
    assert "亚马逊" in html_zh

    # Strict XSS protection in both HTML body and embedded JSON script block
    assert '<script>alert("xss")</script>' not in html_en
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html_en
    assert "\\u003cscript\\u003e" in html_en


# ---------------------------------------------------------------------------
# 4. HTTP '/' & '/api/audit' Validation, Security & Live Server Tests
# ---------------------------------------------------------------------------


def test_http_validation_and_security_boundaries(
    shared_pob_service: BuildService,
    tmp_path: Path,
) -> None:
    engine = AuditWebEngine(
        service=shared_pob_service,
        default_live_trade=False,
        max_payload_bytes=4096,
    )

    # GET / EN & ZH + HEAD + 404 + 405
    r_en = engine.handle_request("GET", "/", {})
    assert r_en.status == 200
    assert "text/html" in r_en.content_type
    assert "Paste your PoB2 build" in r_en.text()

    r_zh = engine.handle_request("GET", "/?lang=zh", {})
    assert r_zh.status == 200
    assert "粘贴 PoB2 分享码" in r_zh.text()

    r_head = engine.handle_request("HEAD", "/", {})
    assert r_head.status == 200 and r_head.body == b""

    assert engine.handle_request("DELETE", "/", {}).status == 405
    assert engine.handle_request("GET", "/api/audit", {}).status == 405
    assert engine.handle_request("GET", "/unknown", {}).status == 404

    # 415 wrong Content-Type
    r_415 = engine.handle_request("POST", "/api/audit", {"Content-Type": "text/plain"}, b"{}")
    assert r_415.status == 415 and r_415.json()["error_code"] == "unsupported_media_type"

    # 413 oversized payload
    r_413 = engine.handle_request(
        "POST",
        "/api/audit",
        {"Content-Type": "application/json"},
        b"x" * 5000,
    )
    assert r_413.status == 413 and r_413.json()["error_code"] == "payload_too_large"

    # 400 empty / invalid JSON / non-object JSON
    for bad_body in (b"", b"{not-json", b"[1, 2, 3]"):
        r_400 = engine.handle_request(
            "POST", "/api/audit", {"Content-Type": "application/json"}, bad_body
        )
        assert r_400.status == 400

    # 422 schema validation errors: extra field, negative budget, bad priority, XXE, URL, local file
    secret_xml = tmp_path / "secret_build.xml"
    secret_xml.write_text("<PathOfBuilding2><Build level='1'/></PathOfBuilding2>", encoding="utf-8")

    invalid_payloads = [
        {"pob_code": "example:amazon", "unexpected_key": 1},
        {"pob_code": "example:amazon", "budget_divine": -5},
        {"pob_code": "example:amazon", "budget_divine": True},
        {"pob_code": "example:amazon", "priority": "invalid"},
        {"pob_code": "example:amazon", "league": "bad/league"},
        {"pob_code": '<!DOCTYPE foo [<!ENTITY xxe "bar">]><PathOfBuilding2/>'},
        {"pob_code": "https://pobb.in/somepaste"},
        {"pob_code": str(secret_xml)},
        {"pob_code": "not_a_valid_pob2_code_at_all"},
    ]
    for payload in invalid_payloads:
        resp = engine.handle_request(
            "POST",
            "/api/audit",
            {"Content-Type": "application/json"},
            json.dumps(payload).encode("utf-8"),
        )
        assert resp.status == 422, f"Expected 422 for {payload}, got {resp.status}: {resp.text()}"
        assert resp.json()["ok"] is False


def test_local_http_server_end_to_end_roundtrip(shared_pob_service: BuildService) -> None:
    engine = AuditWebEngine(
        service=shared_pob_service,
        default_live_trade=False,
        max_payload_bytes=32_768,
    )
    srv = create_audit_http_server("127.0.0.1", 0, engine=engine)
    host, port = srv.server_address[:2]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://{host}:{port}"

    try:
        with httpx.Client(trust_env=False, timeout=30.0) as client:
            health = client.get(f"{base_url}/api/health")
            assert health.status_code == 200 and health.json()["ok"] is True

            examples = client.get(f"{base_url}/api/examples")
            assert examples.status_code == 200
            assert len(examples.json()["examples"]) >= 2

            too_big = client.post(
                f"{base_url}/api/audit",
                headers={"Content-Type": "application/json"},
                content=b'{"pob_code":"' + (b"A" * 40_000) + b'"}',
            )
            assert too_big.status_code == 413

            audit_resp = client.post(
                f"{base_url}/api/audit",
                json={
                    "pob_code": "example:amazon",
                    "budget_divine": 10,
                    "priority": "balanced",
                    "lang": "zh",
                    "live_trade": False,
                },
            )
            assert audit_resp.status_code == 200
            data = audit_resp.json()
            assert data["ok"] is True
            assert len(data["report"]["top_upgrades"]) == 3
            assert "去水实战 DPS" in data["card_fragments"]["zh"]
            assert "Sustainable Pinnacle DPS" in data["card_fragments"]["en"]
            assert "<!DOCTYPE html>" in data["standalone_card_html"]
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------------------
# 5. CLI 'poe2 audit-card' & 'poe2 web' Subcommand Tests
# ---------------------------------------------------------------------------


def test_cli_audit_card_and_web_validation(
    pob_daemon_socket: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from poe2brain import mcp_server as mcp_mod
    from poe2brain.config import get_pob2_paths
    from poe2brain.pob.bridge import POB_SOCKET_ENV_VAR

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_paths().root_dir))
    monkeypatch.setenv(POB_SOCKET_ENV_VAR, str(pob_daemon_socket))
    mcp_mod.close_services()

    runner = CliRunner()
    out_card = tmp_path / "amazon_10d.html"

    res_json = runner.invoke(
        app,
        [
            "audit-card",
            "example:amazon",
            "--budget",
            "10d",
            "--priority",
            "balanced",
            "--offline",
            "--out",
            str(out_card),
            "--json",
        ],
    )
    assert res_json.exit_code == 0, res_json.output
    payload = json.loads(res_json.stdout)
    assert payload["card_html_path"] == str(out_card.resolve())
    assert len(payload["top_upgrades"]) == 3
    assert out_card.is_file()
    assert "<!DOCTYPE html>" in out_card.read_text(encoding="utf-8")

    res_zh = runner.invoke(
        app,
        [
            "audit-card",
            "example:spark",
            "--budget",
            "8",
            "--priority",
            "ehp",
            "--offline",
            "--lang",
            "zh",
        ],
    )
    assert res_zh.exit_code == 0, res_zh.output
    assert "风暴编织者" in res_zh.stdout

    bad_port = runner.invoke(app, ["web", "--port", "70000"])
    assert bad_port.exit_code != 0


def test_web_and_auditor_regressions_xss_lock_corrupted_blood_rejection_and_mcp_count(
    shared_pob_service: BuildService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from poe2brain.mcp import _MCP_TOOL_REGISTRY
    from poe2brain.web_app import render_web_studio_html

    # 1. renderWeaknesses uses DOM textContent/setAttribute instead of raw innerHTML
    studio_html = render_web_studio_html()
    assert "box.innerHTML" not in studio_html
    assert 'row.setAttribute("title", tip)' in studio_html
    assert "lblSpan.textContent = lbl" in studio_html

    # 2. Dynamic MCP tool count in EN & ZH shareable upgrade cards (not hardcoded 48)
    rep = audit_build_upgrades(
        "example:amazon", budget_divine=10.0, live_trade=False, service=shared_pob_service
    )
    expected_cnt = len(_MCP_TOOL_REGISTRY)
    card_en = render_upgrade_card_html(rep, lang="en")
    card_zh = render_upgrade_card_html(rep, lang="zh")
    assert f"{expected_cnt} MCP tools" in card_en
    assert f"{expected_cnt} 个 MCP 工具" in card_zh
    assert "48 MCP tools" not in card_en

    # 3. AuditWebEngine releases self._lock around Trade2 network HTTP calls
    engine = AuditWebEngine(service=shared_pob_service, default_live_trade=True)
    lock_states_during_http: list[bool] = []
    entered_http = threading.Event()
    release_http = threading.Event()

    def _blocking_rates(_league: str) -> object:
        lock_states_during_http.append(engine._lock.locked())
        entered_http.set()
        release_http.wait(timeout=30.0)
        return SimpleNamespace(divine_exalted=200.0, chaos_exalted=3.0)

    def _fast_empty_live(slot_name: str, **_kwargs: object) -> LiveSlotUpgradeReport:
        lock_states_during_http.append(engine._lock.locked())
        return LiveSlotUpgradeReport(
            equipment_slot=slot_name,
            slot_weights=SlotStatWeights(
                equipment_slot=slot_name,
                objective="balanced",
                weights=[],
                trade2_weighted_filter={},
            ),
            candidates=[],
        )

    monkeypatch.setattr(
        shared_pob_service._economy_service, "get_reference_rates", _blocking_rates
    )
    monkeypatch.setattr(shared_pob_service, "find_live_slot_upgrades", _fast_empty_live)

    live_res_holder: list[int] = []

    def _run_live_req() -> None:
        r = engine.handle_request(
            "POST",
            "/api/audit",
            {"Content-Type": "application/json"},
            json.dumps({"pob_code": "example:amazon", "live_trade": True}).encode("utf-8"),
        )
        live_res_holder.append(r.status)

    t_live = threading.Thread(target=_run_live_req, daemon=True)
    t_live.start()
    assert entered_http.wait(timeout=15.0)
    assert engine._lock.locked() is False

    # Concurrent offline request succeeds while live_trade request is blocked in network I/O!
    offline_resp = engine.handle_request(
        "POST",
        "/api/audit",
        {"Content-Type": "application/json"},
        json.dumps({"pob_code": "example:spark", "live_trade": False}).encode("utf-8"),
    )
    assert offline_resp.status == 200 and offline_resp.json()["ok"] is True

    release_http.set()
    t_live.join(timeout=15.0)
    assert live_res_holder == [200]
    assert all(locked is False for locked in lock_states_during_http)

    # 4. Standalone 'Corrupted' line check: 'Corrupted Blood cannot be inflicted on you'
    #    on an uncorrupted Helmet must NOT suppress missing_quality_or_runes top-off!
    cb_xml = """<PathOfBuilding2>
      <Build level="85" targetVersion="0_1" mainSocketGroup="1"/>
      <Tree activeSpec="1">
        <Spec treeVersion="0_5" classInternalId="11" ascendancyInternalId="Sorceress1"/>
      </Tree>
      <Skills activeSkillSet="1">
        <SkillSet id="1">
          <Skill enabled="true" mainActiveSkill="1">
            <Gem nameSpec="Spark" level="18" quality="0" enabled="true"/>
          </Skill>
        </SkillSet>
      </Skills>
      <Items activeItemSet="1">
        <Item id="1">Rarity: RARE
Pure Crown
Kamasan Tiara
Implicits: 1
Corrupted Blood cannot be inflicted on you
+120 to maximum Energy Shield
</Item>
        <ItemSet id="1">
          <Slot name="Helmet" itemId="1"/>
        </ItemSet>
      </Items>
    </PathOfBuilding2>"""
    rep_cb = audit_build_upgrades(cb_xml, live_trade=False, service=shared_pob_service)
    helm_weak = next(w for w in rep_cb.slot_weaknesses if w.slot == "Helmet")
    assert "missing_quality_or_runes" in helm_weak.weakness_tags

    # 5. measure_budget_combination rejections are surfaced instead of force-equipping combos
    orig_call = shared_pob_service.bridge.call
    equip_called = False

    def _reject_combo_call(
        method: str, params: dict[str, object] | None = None, **kw: object
    ) -> dict[str, object]:
        if method == "measure_budget_combination":
            return {"rejection": "level_requirement"}
        return orig_call(method, params, **kw)  # type: ignore[arg-type]

    def _forbid_equip(*_args: object, **_kwargs: object) -> None:
        nonlocal equip_called
        equip_called = True
        raise AssertionError("svc.equip_item must not be called on rejected combinations")

    monkeypatch.setattr(shared_pob_service.bridge, "call", _reject_combo_call)
    monkeypatch.setattr(shared_pob_service, "equip_item", _forbid_equip)

    rep_rej = audit_build_upgrades(
        "example:amazon", budget_divine=10.0, live_trade=False, service=shared_pob_service
    )
    assert equip_called is False
    assert rep_rej.projected_dps == rep_rej.baseline_dps
    assert rep_rej.projected_ehp == rep_rej.baseline_ehp
    assert any("level_requirement" in w for w in rep_rej.warnings)
