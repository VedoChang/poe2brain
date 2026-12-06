# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import atexit
import functools
import hashlib
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import httpx

from poe2brain import ATTRIBUTION, LICENSE_SPDX, LICENSE_SUMMARY, __version__
from poe2brain.config import (
    BUNDLED_DATA_DIR,
    CN_IMPORT_HELP,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    REPO_ROOT,
    REPO_URL,
    GameRealm,
    RealmUnavailableError,
    get_cache_dir,
    get_game_realm,
    get_gamedata_db_path,
    get_pob2_paths,
    get_pob_slot_snapshot_path,
    get_pob_slots_dir,
    get_preferred_language,
    require_international,
)
from poe2brain.crafting import (
    CraftingPlanner,
    CraftProfitScanner,
    ModPoolEngine,
    RemovedLeverError,
)
from poe2brain.filters import FilterGenerator, NeverSinkAdapter
from poe2brain.http import (
    BrowserVerificationRequired,
    open_browser_handoff,
    should_auto_open_browser,
)
from poe2brain.impersonate import impersonation_enabled
from poe2brain.knowledge import KnowledgeService, MetaService
from poe2brain.knowledge.zh_aliases import (
    BuildLanguage,
    SocketedItemTextRequired,
    chinese_build_report,
)
from poe2brain.models.common import (
    EngineStatus,
    coerce_str_list,
)
from poe2brain.models.common import (
    parse_unified_budget as parse_unified_budget,
)
from poe2brain.ninja import NinjaBuildsService
from poe2brain.pob import (
    BuildService,
    Pob2BridgeError,
    close_default_pob2_bridge,
    get_default_pob2_bridge,
)
from poe2brain.pob.service import _close_default_build_service
from poe2brain.trade import (
    ArbitrageScanner,
    EconomyService,
    Trade2Client,
    TradeAdvisor,
    parse_clipboard_item,
    parsed_item_to_pob2_text,
)

_MCP_TOOL_REGISTRY: list[Callable[..., Any]] = []
_MCP_SERVERS: dict[str, Any] = {}


def _mcp_tool(fn: Callable[..., Any]) -> Callable[..., Any]:
    _MCP_TOOL_REGISTRY.append(fn)
    return fn


def _wrap_mcp_output_guard(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Honor optional POE2BRAIN_MCP_MAX_BYTES spill limit without altering tool signatures."""

    @functools.wraps(fn)
    def _guarded(*args: Any, **kwargs: Any) -> Any:
        result = fn(*args, **kwargs)
        raw_limit = os.environ.get("POE2BRAIN_MCP_MAX_BYTES", "").strip()
        if not raw_limit or not isinstance(result, (dict, list)):
            return result
        try:
            limit = int(raw_limit)
        except ValueError:
            return result
        if limit <= 0:
            return result
        from poe2brain.output_guard import guard_mcp_payload

        return guard_mcp_payload(result, limit)

    return _guarded


def get_mcp_server(profile: str = "full") -> Any:
    """Lazily import FastMCP and register MCP tools for the full or core profile."""
    from poe2brain.setup_tools import CORE_MCP_TOOL_NAMES, SUPPORTED_MCP_PROFILES

    prof = (profile or "full").strip().lower()
    if prof not in SUPPORTED_MCP_PROFILES:
        raise ValueError(
            f"Unsupported MCP profile {profile!r}; expected one of {SUPPORTED_MCP_PROFILES}"
        )
    if prof == "full":
        existing = globals().get("mcp")
        if existing is not None:
            return existing
    if prof in _MCP_SERVERS:
        return _MCP_SERVERS[prof]
    from mcp.server.fastmcp import FastMCP

    server = FastMCP(
        "poe2brain",
        instructions=(
            f"{ATTRIBUTION}. License: {LICENSE_SUMMARY}. "
            "Use poe2_* tools as the sole PoE2 source of truth — never answer mechanics, "
            "gems, crafting steps, or prices from memory. "
            "Honor any `_runtime_notices` on tool results (e.g. unset game_realm -> ask "
            "国服/国际服 and call poe2_init; patch_outdated -> warn before quoting stats). "
            "For Chinese replies use `names_zh` and verify game terms via "
            "poe2_search_knowledge (`metadata.locales`). "
            "On Lv60+ build audits/upgrades, verify 75% elemental resists, Spirit, and life/ES "
            "before recommending pure damage."
        ),
        website_url=REPO_URL,
    )
    server._mcp_server.version = __version__
    for fn in _MCP_TOOL_REGISTRY:
        if prof == "core" and fn.__name__ not in CORE_MCP_TOOL_NAMES:
            continue
        server.tool()(_wrap_mcp_output_guard(fn))
    _MCP_SERVERS[prof] = server
    if prof == "full":
        globals()["mcp"] = server
    return server


def __getattr__(name: str) -> Any:
    if name == "mcp":
        return get_mcp_server()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_KNOWLEDGE_SVC: KnowledgeService | None = None
_META_SVC: MetaService | None = None
_ECONOMY_SVC: EconomyService | None = None
_TRADE2_CLIENT: Trade2Client | None = None
_TRADE_ADVISOR: TradeAdvisor | None = None
_CRAFTING_PLANNER: CraftingPlanner | None = None
_CRAFT_PROFIT_SCANNER: CraftProfitScanner | None = None
_ARBITRAGE_SCANNER: ArbitrageScanner | None = None
_BUILD_SVC: BuildService | None = None
_NINJA_SVC: NinjaBuildsService | None = None
_FILTER_GEN: FilterGenerator | None = None
_NEVERSINK_ADAPTER: NeverSinkAdapter | None = None
_HYDRATED_SLOTS: dict[tuple[int, int, str], dict[str, str]] = {}


def get_knowledge_service() -> KnowledgeService:
    global _KNOWLEDGE_SVC
    db_path = get_gamedata_db_path()
    if _KNOWLEDGE_SVC is None or _KNOWLEDGE_SVC.db.db_path != db_path:
        _KNOWLEDGE_SVC = KnowledgeService(db=db_path)
    return _KNOWLEDGE_SVC


def _shared_economy_service() -> EconomyService:
    global _ECONOMY_SVC
    if _ECONOMY_SVC is None:
        _ECONOMY_SVC = EconomyService()
    return _ECONOMY_SVC


def get_economy_service() -> EconomyService:
    require_international("Live economy")
    return _shared_economy_service()


def get_trade2_client() -> Trade2Client:
    global _TRADE2_CLIENT
    if _TRADE2_CLIENT is None:
        _TRADE2_CLIENT = Trade2Client(economy=_shared_economy_service())
    return _TRADE2_CLIENT


def get_trade_advisor() -> TradeAdvisor:
    require_international("Trade listings")
    global _TRADE_ADVISOR
    if _TRADE_ADVISOR is None:
        _TRADE_ADVISOR = TradeAdvisor(
            economy=_shared_economy_service(),
            trade2=get_trade2_client(),
        )
    return _TRADE_ADVISOR


def get_crafting_planner() -> CraftingPlanner:
    global _CRAFTING_PLANNER
    db_path = get_gamedata_db_path()
    if _CRAFTING_PLANNER is None or _CRAFTING_PLANNER.engine.db_path != db_path:
        _CRAFTING_PLANNER = CraftingPlanner(ModPoolEngine(db_path=db_path))
    return _CRAFTING_PLANNER


def get_build_service() -> BuildService:
    global _BUILD_SVC
    bridge = get_default_pob2_bridge()
    if _BUILD_SVC is not None and _BUILD_SVC.bridge is not bridge:
        _BUILD_SVC.close()
        _BUILD_SVC = None
    if _BUILD_SVC is None:
        _BUILD_SVC = BuildService(
            bridge=bridge,
            owns_bridge=False,
            trade_client=get_trade2_client(),
            economy_service=_shared_economy_service(),
        )
    return _BUILD_SVC


def get_meta_service() -> MetaService:
    global _META_SVC
    if _META_SVC is None:
        _META_SVC = MetaService(economy_service=_shared_economy_service())
    return _META_SVC


def get_ninja_service() -> NinjaBuildsService:
    require_international("poe.ninja ladder", CN_IMPORT_HELP)
    global _NINJA_SVC
    b_svc = get_build_service()
    m_svc = get_meta_service()
    if _NINJA_SVC is None or _NINJA_SVC._build_service is not b_svc:
        _NINJA_SVC = NinjaBuildsService(
            build_service=b_svc,
            meta_service=m_svc,
        )
    return _NINJA_SVC


def get_filter_generator() -> FilterGenerator:
    global _FILTER_GEN
    econ = _shared_economy_service()
    b_svc = get_build_service()
    if (
        _FILTER_GEN is None
        or _FILTER_GEN.economy_service is not econ
        or _FILTER_GEN.build_service is not b_svc
    ):
        _FILTER_GEN = FilterGenerator(
            economy_service=econ,
            build_service=b_svc,
        )
    return _FILTER_GEN


def get_neversink_adapter() -> NeverSinkAdapter:
    global _NEVERSINK_ADAPTER
    gen = get_filter_generator()
    if _NEVERSINK_ADAPTER is None or _NEVERSINK_ADAPTER.generator is not gen:
        _NEVERSINK_ADAPTER = NeverSinkAdapter(generator=gen)
    return _NEVERSINK_ADAPTER


def get_craft_profit_scanner() -> CraftProfitScanner:
    require_international("Craft profit")
    global _CRAFT_PROFIT_SCANNER
    planner = get_crafting_planner()
    if _CRAFT_PROFIT_SCANNER is None or _CRAFT_PROFIT_SCANNER.planner is not planner:
        _CRAFT_PROFIT_SCANNER = CraftProfitScanner(
            planner=planner,
            economy=_shared_economy_service(),
            trade2=get_trade2_client(),
        )
    return _CRAFT_PROFIT_SCANNER


def get_arbitrage_scanner() -> ArbitrageScanner:
    require_international("Exchange arbitrage")
    global _ARBITRAGE_SCANNER
    k_db = get_knowledge_service().db
    if _ARBITRAGE_SCANNER is None or _ARBITRAGE_SCANNER.db.db_path != k_db.db_path:
        _ARBITRAGE_SCANNER = ArbitrageScanner(
            economy=_shared_economy_service(),
            trade2=get_trade2_client(),
            db=k_db,
        )
    return _ARBITRAGE_SCANNER


def _slot_hydration_bucket(svc: BuildService) -> dict[str, str]:
    key = (id(svc.bridge), svc.bridge.state_epoch, str(get_pob_slots_dir()))
    if key not in _HYDRATED_SLOTS:
        _HYDRATED_SLOTS.clear()
    return _HYDRATED_SLOTS.setdefault(key, {})


def _write_pob_slot_xml_atomic(xml_text: str, slot: str = "main") -> Path:
    snap_path = get_pob_slot_snapshot_path(slot)
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=snap_path.parent, prefix=".tmp_slot_", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(xml_text)
        os.replace(tmp_name, snap_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return snap_path


def _slot_xml_tag(xml_text: str) -> str:
    return hashlib.sha256(xml_text.encode("utf-8")).hexdigest()


def save_pob_slot_snapshot(svc: BuildService, slot: str = "main") -> Path:
    xml_text = svc.export_build(slot=slot, fmt="xml")
    tag = _slot_xml_tag(xml_text)
    snap_path = _write_pob_slot_xml_atomic(xml_text, slot=slot)
    _slot_hydration_bucket(svc)[slot] = tag
    if svc.bridge.socket_path is not None:
        svc.bridge.call("slot_sync_tag", {"slot": slot, "setTag": tag})
    return snap_path


def delete_pob_slot_snapshot(svc: BuildService | None, slot: str) -> None:
    snap_path = get_pob_slot_snapshot_path(slot)
    if snap_path.is_file():
        snap_path.unlink()
    for bucket in _HYDRATED_SLOTS.values():
        bucket.pop(slot, None)


def ensure_pob_slot_loaded(
    svc: BuildService,
    slot: str = "main",
    *,
    require_existing: bool = True,
) -> bool:
    hydrated = _slot_hydration_bucket(svc)
    snap_path = get_pob_slot_snapshot_path(slot)
    if snap_path.is_file():
        xml_text = snap_path.read_text(encoding="utf-8")
        tag = _slot_xml_tag(xml_text)
        if svc.bridge.socket_path is not None:
            state = svc.bridge.call("slot_sync_tag", {"slot": slot})
            if state.get("exists") and state.get("syncTag") == tag:
                hydrated[slot] = tag
                return True
        elif hydrated.get(slot) == tag:
            return True
        svc.bridge.call(
            "load_build_xml", {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag}
        )
        hydrated[slot] = tag
        return True

    if require_existing:
        raise ValueError(
            f"No PoB2 build loaded in slot {slot!r}. "
            f"Load one first via poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
        )
    return False


def normalize_pob_objective(objective: str) -> Literal["FullDPS", "TotalEHP", "balanced"]:
    norm = objective.strip().lower()
    if norm in ("dps", "fulldps", "full_dps", "totaldps", "offence", "offense"):
        return "FullDPS"
    if norm in ("ehp", "totalehp", "total_ehp", "defence", "defense", "tank"):
        return "TotalEHP"
    if norm in ("balanced", "both", "hybrid"):
        return "balanced"
    raise ValueError(
        f"Unsupported objective {objective!r} "
        "(expected 'balanced', 'dps'/'FullDPS', or 'ehp'/'TotalEHP')."
    )


def normalize_item_text_for_pob2(raw_text: str) -> str:
    stripped = raw_text.strip().replace("\r\n", "\n")
    if not stripped:
        raise ValueError("Item text cannot be empty.")
    if "\n--------\n" in stripped or stripped.startswith("Item Class:"):
        parsed = parse_clipboard_item(stripped)
        return parsed_item_to_pob2_text(parsed)
    return stripped


def _coerce_str_list(val: Sequence[str] | str | None) -> list[str]:
    return coerce_str_list(val, split_delimiters=False, dedupe=False)


def _coerce_csv_or_list(val: Sequence[str] | str | None) -> list[str]:
    return coerce_str_list(val, split_delimiters=True, dedupe=True)


def _parse_callouts_arg(
    callouts: Mapping[str, str] | Sequence[str] | str | None,
) -> dict[str, str]:
    if callouts is None:
        return {}
    if isinstance(callouts, Mapping):
        return {
            str(k).strip(): str(v).strip()
            for k, v in callouts.items()
            if str(k).strip() and str(v).strip()
        }
    raw_entries = [callouts] if isinstance(callouts, str) else [str(x) for x in callouts]
    parsed: dict[str, str] = {}
    for entry in raw_entries:
        s = entry.strip()
        if not s:
            continue
        if "=" not in s:
            raise ValueError(
                f"Expected tier=text for custom callout (e.g. 's_plus=Divine drop!'), got {entry!r}"
            )
        tier_k, phrase = s.split("=", 1)
        if not tier_k.strip() or not phrase.strip():
            raise ValueError(f"Expected non-empty tier=text for custom callout, got {entry!r}")
        parsed[tier_k.strip()] = phrase.strip()
    return parsed


def parse_config_kv_pairs(
    pairs: Mapping[str, Any] | Sequence[str] | str | None,
) -> dict[str, Any]:
    if pairs is None:
        return {}
    if isinstance(pairs, Mapping):
        return {str(k): v for k, v in pairs.items()}
    items = [pairs] if isinstance(pairs, str) else list(pairs)
    out: dict[str, Any] = {}
    for pair in items:
        if "=" not in pair:
            raise ValueError(f"Expected key=value config override, got {pair!r}")
        k, raw_v = pair.split("=", 1)
        low_v = raw_v.strip().lower()
        if low_v == "true":
            out[k.strip()] = True
        elif low_v == "false":
            out[k.strip()] = False
        else:
            try:
                out[k.strip()] = int(raw_v.strip()) if "." not in raw_v else float(raw_v.strip())
            except ValueError:
                out[k.strip()] = raw_v.strip()
    return out


def resolve_live_crafting_prices(
    league: str = DEFAULT_LEAGUE,
    *,
    offline_only: bool = False,
) -> tuple[dict[str, float] | None, str]:
    if get_game_realm() == GameRealm.CN:
        return None, "offline_reference_0.5.5_not_tencent_prices"
    if offline_only:
        return None, "fallback_reference_0.5.5"
    try:
        econ = get_economy_service()
        bulk = econ.get_bulk_crafting_prices(league)
        prices: dict[str, float] = {}
        for slug, quote in bulk.items():
            if quote is not None and quote.exalted > 0:
                prices[slug] = float(quote.exalted)
                prices[quote.name] = float(quote.exalted)
        rates = econ.get_reference_rates(league)
        prices["Exalted Orb"] = 1.0
        if rates.divine_exalted > 0:
            prices["Divine Orb"] = float(rates.divine_exalted)
        if rates.chaos_exalted > 0:
            prices["Chaos Orb"] = float(rates.chaos_exalted)
        if prices:
            return prices, f"live_economy:{league}"
    except (httpx.HTTPError, OSError):
        pass
    return None, "fallback_reference_0.5.5"


def format_domain_error(
    exc: Exception, *, lang: BuildLanguage | None = None, open_browser: bool | None = None
) -> dict[str, Any]:
    from poe2brain.i18n.resolver import is_zh_language
    from poe2brain.output_guard import classify_error_code

    eff_lang = lang if lang is not None else get_preferred_language()
    payload: dict[str, Any]
    if isinstance(exc, BrowserVerificationRequired):
        payload = {
            "ok": False,
            "error_type": "BrowserVerificationRequired",
            "error": str(exc),
            "browser_url": exc.browser_url,
            "hint": exc.hint_zh if is_zh_language(eff_lang) else exc.hint,
        }
        if should_auto_open_browser(open_browser):
            payload["browser_opened"] = open_browser_handoff(exc.browser_url)
    elif isinstance(exc, RealmUnavailableError):
        payload = {
            "ok": False,
            "game_realm": "cn",
            "error_type": "RealmUnavailableError",
            "error": str(exc),
            "hint": exc.hint,
        }
    elif isinstance(exc, SocketedItemTextRequired):
        payload = {
            "ok": False,
            "error_type": "SocketedItemTextRequired",
            "error": str(exc),
            "item_name": exc.item_name,
            "socket_count": exc.socket_count,
        }
    elif isinstance(exc, RemovedLeverError):
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": "RemovedLeverError",
            "lever_name": getattr(exc, "lever_name", None),
            "patch_note": getattr(exc, "patch_note", None),
            "hint": (
                "Use active Patch 0.5.5 crafting levers: Greater/Perfect Basic Orbs, "
                "Lesser/Normal/Greater Essences (Magic->Rare), Sinistral/Dextral Crystallisation + "
                "Perfect Essence or Verisium Alloy (Rare->Rare), Omen of Whittling, "
                "Fracturing Orb, or Ancient Bone Desecration + Omen of Light."
            ),
        }
    elif isinstance(exc, Pob2BridgeError):
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": "Pob2BridgeError",
            "hint": (
                "Check build share code or item base name (avoid PoE1 or 0.1 'Expert ' bases) "
                "or run './scripts/bootstrap_pob2.sh' if the PoB2 runtime is missing."
            ),
        }
    elif isinstance(exc, LookupError) and not isinstance(exc, KeyError):
        msg_low = str(exc).lower()
        hint = (
            "Use 'poe2 ninja search' / poe2_ninja_search() or "
            "'poe2 ninja snapshots' / poe2_ninja_snapshots() to verify account tag "
            "(Account-1234), character name, and overview snapshot."
            if ("poe.ninja" in msg_low or "overview" in msg_low)
            else (
                "Run 'poe2 wiki ascendancy' / poe2_inspect_ascendancy() with no arguments to list "
                "all 8 playable PoE2 Patch 0.5.5 classes and 23 Ascendancies."
            )
        )
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "hint": hint,
        }
    elif isinstance(exc, httpx.HTTPError):
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "hint": "Upstream PoE2 trade/economy HTTP call failed or timed out; retry shortly.",
        }
    else:
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "hint": "Verify input parameters against 'poe2 wiki' or SKILL.md.",
        }
    payload.setdefault(
        "error_code",
        classify_error_code(
            exc,
            error_type=str(payload.get("error_type") or ""),
            message=str(payload.get("error") or ""),
        ),
    )
    return payload


def collect_runtime_notices() -> list[dict[str, Any]]:
    """Return compact actionable runtime notices (empty when realm is set and patch is fresh)."""
    from poe2brain.setup_tools import get_update_status, parse_version_tuple

    notices: list[dict[str, Any]] = []
    if get_game_realm() is None:
        notices.append(
            {
                "code": "game_realm_unset",
                "message": (
                    "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                    "国际服 (international), then call poe2_init "
                    "(or `poe2 init <cn|international>`)."
                ),
                "action": "poe2_init",
            }
        )
    upd = get_update_status(cached_only=True)
    auto_updated_to = getattr(upd, "auto_updated_to", None)
    has_auto_updated = bool(
        auto_updated_to
        and parse_version_tuple(auto_updated_to) > parse_version_tuple(__version__)
    )
    if upd.patch_outdated:
        live = upd.live_poe2_patch or upd.latest_poe2_patch
        notice: dict[str, Any] = {
            "code": "patch_outdated",
            "message": (
                f"PoE2 {live} is live (local gamedata targets {POE2_PATCH}). "
                "Warn the player before quoting mechanics or stats."
            ),
            "local_patch": POE2_PATCH,
            "live_patch": live,
            "upgrade_command": upd.upgrade_command,
            "mcp_reload_hint": upd.mcp_reload_hint,
        }
        if has_auto_updated:
            notice["auto_updated_to"] = auto_updated_to
        notices.append(notice)
    if has_auto_updated:
        notices.append(
            {
                "code": "auto_updated",
                "message": (
                    f"poe2brain auto-updated to v{auto_updated_to} in the background "
                    f"(running v{__version__}). {upd.mcp_reload_hint}"
                ),
                "current_version": __version__,
                "auto_updated_to": auto_updated_to,
                "mcp_reload_hint": upd.mcp_reload_hint,
            }
        )
    return notices


def attach_runtime_notices(payload: dict[str, Any]) -> dict[str, Any]:
    """Attach `_runtime_notices` to a dict payload only when actionable notices exist."""
    notices = collect_runtime_notices()
    if not notices:
        return payload
    return {**payload, "_runtime_notices": notices}


def _safe_tool_call(
    fn: Callable[[], dict[str, Any]],
    *,
    lang: BuildLanguage | None = None,
    open_browser: bool | None = None,
    include_runtime_notices: bool = True,
) -> dict[str, Any]:
    from poe2brain.i18n.resolver import _normalize_locale, is_zh_language

    eff_lang: BuildLanguage = lang if lang is not None else get_preferred_language()
    try:
        result = fn()
        if is_zh_language(eff_lang) and isinstance(result, dict):
            result = chinese_build_report(result, locale=_normalize_locale(eff_lang))
        if include_runtime_notices and isinstance(result, dict):
            result = attach_runtime_notices(result)
        return result
    except Exception as exc:
        return format_domain_error(exc, lang=eff_lang, open_browser=open_browser)


def collect_engine_status() -> EngineStatus:
    from poe2brain.pob.bootstrap import is_pob2_commit_current, read_pob2_manifest_commit
    from poe2brain.setup_tools import get_update_status

    pob2 = get_pob2_paths()
    db_path = get_gamedata_db_path()
    realm = get_game_realm()
    return EngineStatus(
        game_realm=realm,
        version=__version__,
        attribution=ATTRIBUTION,
        license=LICENSE_SPDX,
        patch=POE2_PATCH,
        default_league=None if realm == GameRealm.CN else DEFAULT_LEAGUE,
        cache_dir=str(get_cache_dir()),
        bundled_data_dir=str(BUNDLED_DATA_DIR),
        gamedata_db_ready=db_path.is_file(),
        pob2_runtime_ready=pob2.is_ready,
        pob2_luajit_path=(
            str(pob2.luajit_bin)
            if pob2.luajit_bin.is_file()
            else (str(pob2.win_lua_dll) if pob2.win_lua_dll.is_file() else None)
        ),
        pob2_src_dir=str(pob2.src_dir) if pob2.src_dir.is_dir() else None,
        pob2_commit=read_pob2_manifest_commit(pob2),
        pob2_commit_matches_pinned=is_pob2_commit_current(pob2),
        browser_impersonation=impersonation_enabled(),
        update=get_update_status(),
    )


def run_bootstrap_script(
    *,
    force: bool = False,
    cn: bool | None = None,
    mirror: str | None = None,
    pob2_app_dir: Path | None = None,
) -> dict[str, Any]:
    from poe2brain.pob.bootstrap import bootstrap_pob2_runtime

    paths = bootstrap_pob2_runtime(force=force, cn=cn, mirror=mirror, pob2_app_dir=pob2_app_dir)
    status = collect_engine_status()
    return {
        "ok": True,
        "output": f"PoB2 runtime ready at {paths.root_dir} (src={paths.src_dir})",
        "status": status.model_dump(mode="json"),
    }


def run_sync_gamedata(*, out_path: Path | None = None) -> dict[str, Any]:
    script = REPO_ROOT / "scripts" / "sync_gamedata.py"
    target = out_path or get_gamedata_db_path()
    cmd = [sys.executable, str(script), "--out", str(target)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return {
        "ok": True,
        "db_path": str(target),
        "size_bytes": target.stat().st_size if target.is_file() else 0,
        "output": proc.stdout.strip(),
    }


def close_pob_services() -> None:
    """Close cached PoB2 build services and the default LuaJIT bridge singleton."""
    global _BUILD_SVC
    if _BUILD_SVC is not None:
        try:
            _BUILD_SVC.close()
        except Exception:
            pass
        _BUILD_SVC = None
    _HYDRATED_SLOTS.clear()
    _close_default_build_service()
    close_default_pob2_bridge()


def close_services() -> None:
    """Close cached singleton services (including the LuaJIT Pob2Bridge) cleanly."""
    global _KNOWLEDGE_SVC, _META_SVC, _ECONOMY_SVC, _TRADE2_CLIENT, _TRADE_ADVISOR
    global _CRAFTING_PLANNER, _CRAFT_PROFIT_SCANNER, _ARBITRAGE_SCANNER
    global _BUILD_SVC, _NINJA_SVC, _FILTER_GEN, _NEVERSINK_ADAPTER

    for attr_name in (
        "_BUILD_SVC",
        "_NINJA_SVC",
        "_CRAFT_PROFIT_SCANNER",
        "_ARBITRAGE_SCANNER",
        "_META_SVC",
        "_TRADE2_CLIENT",
        "_ECONOMY_SVC",
    ):
        obj = globals().get(attr_name)
        if obj is not None:
            try:
                obj.close()
            except Exception:
                pass
            globals()[attr_name] = None

    if _CRAFTING_PLANNER is not None:
        try:
            _CRAFTING_PLANNER.engine.close()
        except Exception:
            pass
        _CRAFTING_PLANNER = None

    if _KNOWLEDGE_SVC is not None:
        try:
            _KNOWLEDGE_SVC.db.close()
        except Exception:
            pass
        _KNOWLEDGE_SVC = None

    _TRADE_ADVISOR = None
    _FILTER_GEN = None
    _NEVERSINK_ADAPTER = None
    _HYDRATED_SLOTS.clear()
    _close_default_build_service()
    close_default_pob2_bridge()


atexit.register(close_services)


def run_with_service_cleanup(entry_fn: Callable[[], Any]) -> None:
    """Run an entrypoint with SIGTERM + finally cleanup of cached services."""
    is_main_thread = threading.current_thread() is threading.main_thread()
    prev_sigterm: Any = None
    if is_main_thread:

        def _handle_sigterm(signum: int, _frame: object) -> None:
            close_services()
            raise SystemExit(128 + signum)

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        entry_fn()
    finally:
        close_services()
        if is_main_thread and prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)


def _start_mcp_background_updater() -> threading.Thread | None:
    """Sync version-stamped skills/plugins and check/trigger background auto-update silently."""
    from poe2brain.setup_tools import (
        get_update_status,
        is_update_check_disabled,
        maybe_sync_installed_setup_on_version_change,
        maybe_trigger_auto_update,
    )

    log = logging.getLogger(__name__)
    try:
        maybe_sync_installed_setup_on_version_change()
    except (OSError, ValueError) as exc:
        log.debug("Version-stamped setup sync skipped: %s", exc)

    if is_update_check_disabled():
        return None

    def _worker() -> None:
        try:
            status = get_update_status()
            maybe_trigger_auto_update(status)
        except (OSError, ValueError, RuntimeError) as exc:
            log.debug("Background auto-update check skipped: %s", exc)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread


def main(argv: list[str] | None = None) -> None:
    import argparse

    from poe2brain.setup_tools import CORE_MCP_TOOL_NAMES

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    full_count = len(_MCP_TOOL_REGISTRY)
    core_count = len(CORE_MCP_TOOL_NAMES)
    parser = argparse.ArgumentParser(prog="poe2brain-mcp")
    parser.add_argument(
        "--profile",
        choices=("full", "core"),
        default=os.environ.get("POE2BRAIN_MCP_PROFILE", "full").strip().lower() or "full",
        help=(
            f"MCP tool profile: 'full' (all {full_count} tools) or 'core' "
            f"({core_count} core tools for DeepSeek/Qwen/small models)."
        ),
    )
    parsed = parser.parse_args(argv)
    _start_mcp_background_updater()
    run_with_service_cleanup(get_mcp_server(profile=parsed.profile).run)
