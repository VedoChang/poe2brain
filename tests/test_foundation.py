# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import os
import subprocess
import sys
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import (
    BUNDLED_DATA_DIR,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    REPO_ROOT,
    USER_AGENT,
    get_cache_dir,
    get_pob2_paths,
)
from poe2brain.http import (
    GGGRateLimiter,
    Poe2HttpClient,
    aget_cached_json,
    compute_rate_limit_delay,
    create_async_client,
    create_sync_client,
    get_cached_json,
    parse_rate_limit_headers,
)
from poe2brain.mcp_server import mcp, poe2_status
from poe2brain.models import (
    AffixSide,
    BaseItemSummary,
    BuildStats,
    CraftActionEval,
    CraftPlanResult,
    CraftPolicyStep,
    CurrencyQuote,
    DewateredAudit,
    GemSummary,
    ItemRarity,
    ItemUpgradeDiff,
    KnowledgeRecord,
    MechanicFact,
    ModDomain,
    ModTierSpec,
    ParsedItem,
    ParsedMod,
    PriceCheckResult,
    PriceDistribution,
    SaleType,
    SlotStatWeights,
    StatWeightEntry,
    StrippedPobFlag,
    TradeListing,
    TradeVsCraftComparison,
    UniqueSummary,
)


def test_config_defaults_and_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import tomllib

    from poe2brain import __version__

    assert REPO_ROOT.is_dir()
    assert BUNDLED_DATA_DIR == REPO_ROOT / "data"
    assert DEFAULT_LEAGUE == "Forbidden Rites"
    assert POE2_PATCH == "0.5.5"
    assert USER_AGENT.startswith(f"poe2brain/{__version__}")

    py_ver = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    plug_ver = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
    assert __version__ == py_ver == plug_ver

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "custom-cache"))
    monkeypatch.delenv("POE2BRAIN_POB2_DIR", raising=False)
    assert get_cache_dir() == (tmp_path / "custom-cache").resolve()
    assert get_pob2_paths().root_dir == (tmp_path / "custom-cache" / "pob2").resolve()


def test_http_clients_enforce_user_agent() -> None:
    with create_sync_client(headers={"User-Agent": ""}) as sync_client:
        assert sync_client.headers["User-Agent"] == USER_AGENT

    async_client = create_async_client()
    assert async_client.headers["User-Agent"] == USER_AGENT


def test_parse_ggg_rate_limit_headers() -> None:
    headers = {
        "X-Rate-Limit-Policy": "trade-search-request-limit",
        "X-Rate-Limit-Rules": "Ip",
        "X-Rate-Limit-Ip": "5:10:60,15:60:300,30:300:1800,600:21600:3600",
        "X-Rate-Limit-Ip-State": "2:10:0,7:60:0,12:300:0,44:21600:0",
    }
    windows = parse_rate_limit_headers(headers)
    assert len(windows) == 4
    assert windows[0].max_hits == 5
    assert windows[0].window_seconds == 10.0
    assert windows[0].ban_penalty_seconds == 60.0
    assert windows[0].current_hits == 2
    assert windows[0].remaining_hits == 3
    assert not windows[0].is_exhausted
    assert compute_rate_limit_delay(headers) == 0.0


@pytest.mark.parametrize(
    ("raw", "delay"),
    [("NaN", 0.0), ("+inf", 0.0), ("-inf", 0.0), ("-0.5", 0.0), ("0", 1.0), ("2.5", 3.5)],
)
def test_retry_after_delay(raw: str, delay: float) -> None:
    headers = {"Retry-After": raw}
    limiter = GGGRateLimiter(clock=lambda: 100.0)
    assert compute_rate_limit_delay(headers) == delay
    assert limiter.update_from_headers(headers, bucket="test") == delay
    assert limiter.pending_delay("test") == delay


@pytest.mark.parametrize("header", ["X-Rate-Limit-Ip", "X-Rate-Limit-Ip-State"])
@pytest.mark.parametrize("triplet", ["2:NaN:0", "2:+inf:0", "2:10:-inf", "2:10:NaN"])
def test_rate_limit_triplets_reject_nonfinite_fields(header: str, triplet: str) -> None:
    headers = {"X-Rate-Limit-Ip": "5:10:60", "X-Rate-Limit-Ip-State": "2:10:0"}
    headers[header] = triplet
    with pytest.raises(ValueError):
        parse_rate_limit_headers(headers)


def test_rate_limiter_safety_buffer_and_sliding_window() -> None:
    now = 100.0
    slept: list[float] = []

    def fake_clock() -> float:
        return now

    def fake_sleep(seconds: float) -> None:
        nonlocal now
        slept.append(seconds)
        now += seconds

    limiter = GGGRateLimiter(safety_buffer=1.0, clock=fake_clock, sleep_sync=fake_sleep)
    bucket = "trade-search-request-limit"

    # Without prior local timestamps, hitting 5/5 waits full 10s window + 1.0s buffer = 11.0s
    delay = limiter.update_from_headers(
        {
            "X-Rate-Limit-Policy": bucket,
            "X-Rate-Limit-Ip": "5:10:60,15:60:300",
            "X-Rate-Limit-Ip-State": "5:10:0,5:60:0",
        }
    )
    assert delay == pytest.approx(11.0)
    waited = limiter.acquire_sync(bucket)
    assert waited == pytest.approx(11.0)
    assert slept == [pytest.approx(11.0)]

    # Active server ban adds +1.0s safety buffer
    ban_delay = limiter.update_from_headers(
        {
            "X-Rate-Limit-Policy": bucket,
            "X-Rate-Limit-Ip": "5:10:60",
            "X-Rate-Limit-Ip-State": "6:10:58",
        }
    )
    assert ban_delay == pytest.approx(59.0)

    # Sliding-window timestamp awareness: 5 local hits spaced over 3s -> 7s remaining + 1s buffer
    now2 = 500.0
    limiter2 = GGGRateLimiter(safety_buffer=1.0, clock=lambda: now2)
    for offset in (0.0, 0.5, 1.0, 2.0, 3.0):
        limiter2.record_request("trade-fetch-request-limit", now=500.0 + offset)
    now2 = 503.0
    sliding_delay = limiter2.update_from_headers(
        {
            "X-Rate-Limit-Policy": "trade-fetch-request-limit",
            "X-Rate-Limit-Ip": "5:10:10",
            "X-Rate-Limit-Ip-State": "5:10:0",
        },
        now=503.0,
    )
    assert sliding_delay == pytest.approx(8.0)


async def test_http_client_429_retry_and_disk_ttl_cache(tmp_path: Path) -> None:
    calls = 0
    slept_async: list[float] = []

    async def fake_sleep_async(seconds: float) -> None:
        slept_async.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers["User-Agent"] == USER_AGENT
        if calls == 1:
            return httpx.Response(
                429,
                headers={
                    "X-Rate-Limit-Policy": "trade-search-request-limit",
                    "X-Rate-Limit-Ip": "5:10:60",
                    "X-Rate-Limit-Ip-State": "6:10:4",
                },
                json={"error": {"message": "Rate limit exceeded"}},
            )
        return httpx.Response(
            200,
            headers={
                "X-Rate-Limit-Policy": "trade-search-request-limit",
                "X-Rate-Limit-Ip": "5:10:60",
                "X-Rate-Limit-Ip-State": "1:10:0",
            },
            json={"id": "q123", "total": 42},
        )

    clock_val = 10.0

    def fake_clock() -> float:
        return clock_val

    async def advancing_sleep_async(seconds: float) -> None:
        nonlocal clock_val
        slept_async.append(seconds)
        clock_val += seconds

    limiter = GGGRateLimiter(safety_buffer=1.0, clock=fake_clock, sleep_async=advancing_sleep_async)
    client = Poe2HttpClient(
        rate_limiter=limiter,
        async_transport=httpx.MockTransport(handler),
    )
    data = await client.apost_json(
        "https://www.pathofexile.com/api/trade2/search/poe2/Forbidden%20Rites",
        json_body={"query": {"status": {"option": "available"}}},
    )
    await client.aclose()
    assert data == {"id": "q123", "total": 42}
    assert calls == 2
    assert slept_async == [pytest.approx(5.0)]

    # Disk TTL cache sync + stale fallback
    fetch_count = 0
    fake_epoch = 1000.0

    def fetch_payload() -> dict[str, int]:
        nonlocal fetch_count
        fetch_count += 1
        return {"run": fetch_count}

    res1 = get_cached_json(
        "poe2scout:items",
        ttl_seconds=60.0,
        fetcher=fetch_payload,
        cache_dir=tmp_path,
        now_fn=lambda: fake_epoch,
    )
    res2 = get_cached_json(
        "poe2scout:items",
        ttl_seconds=60.0,
        fetcher=fetch_payload,
        cache_dir=tmp_path,
        now_fn=lambda: fake_epoch + 30.0,
    )
    assert res1 == {"run": 1}
    assert res2 == {"run": 1}
    assert fetch_count == 1

    # Expired TTL triggers refresh
    res3 = get_cached_json(
        "poe2scout:items",
        ttl_seconds=60.0,
        fetcher=fetch_payload,
        cache_dir=tmp_path,
        now_fn=lambda: fake_epoch + 120.0,
    )
    assert res3 == {"run": 2}

    # Stale fallback on upstream error
    def broken_fetcher() -> dict[str, int]:
        raise httpx.ConnectError("network down")

    stale = get_cached_json(
        "poe2scout:items",
        ttl_seconds=60.0,
        fetcher=broken_fetcher,
        cache_dir=tmp_path,
        now_fn=lambda: fake_epoch + 500.0,
    )
    assert stale == {"run": 2}

    async_res = await aget_cached_json(
        "poe2ninja:currency",
        ttl_seconds=60.0,
        fetcher=lambda: _async_val({"divine": 453}),
        cache_dir=tmp_path,
    )
    assert async_res == {"divine": 453}


async def _async_val(val: dict[str, int]) -> dict[str, int]:
    return val


@pytest.fixture(params=[get_cached_json, aget_cached_json], ids=["sync", "async"])
async def cached_endpoint(request: pytest.FixtureRequest, tmp_path: Path):
    handler = Mock(return_value=httpx.Response(200, json={"version": 1}))
    transport = httpx.MockTransport(handler)
    client = Poe2HttpClient(
        sync_transport=transport,
        async_transport=transport,
        rate_limiter=GGGRateLimiter(sleep_sync=Mock(), sleep_async=AsyncMock()),
    )

    async def fetch(**options):
        result = request.param(
            "https://example.test/data", client=client, cache_dir=tmp_path, **options
        )
        return await result if request.param is aget_cached_json else result

    assert await fetch(now_fn=lambda: 100.0) == {"version": 1}
    yield handler, fetch
    client.close()
    await client.aclose()


@pytest.mark.parametrize(
    "failure",
    [
        408,
        429,
        500,
        502,
        503,
        504,
        599,
        httpx.ConnectError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
    ],
)
async def test_stale_cache_serves_transient_failures(cached_endpoint, failure) -> None:
    handler, fetch = cached_endpoint
    if isinstance(failure, int):
        handler.return_value = httpx.Response(failure)
        error_type = httpx.HTTPStatusError
    else:
        handler.side_effect = failure("disconnected")
        error_type = failure

    assert await fetch() == {"version": 1}
    with pytest.raises(error_type):
        await fetch(allow_stale_on_error=False)


@pytest.mark.parametrize("status", [401, 403, 404, 407, 410])
@pytest.mark.parametrize("allow_stale", [True, False])
async def test_denied_or_gone_invalidates_cache(cached_endpoint, status, allow_stale) -> None:
    handler, fetch = cached_endpoint
    handler.return_value = httpx.Response(status)
    with pytest.raises(httpx.HTTPStatusError) as error:
        await fetch(force_refresh=True, allow_stale_on_error=allow_stale)
    assert error.value.response.status_code == status

    handler.side_effect = httpx.ConnectError("disconnected")
    with pytest.raises(httpx.ConnectError):
        await fetch(now_fn=lambda: 101.0)


@pytest.mark.parametrize(
    ("make_failure", "error_type"),
    [
        (partial(httpx.Response, 422), httpx.HTTPStatusError),
        (partial(httpx.Response, 200, text="invalid JSON"), json.JSONDecodeError),
        (partial(httpx.LocalProtocolError, "invalid request"), httpx.LocalProtocolError),
    ],
    ids=["unprocessable", "invalid-json", "invalid-request"],
)
async def test_stale_cache_propagates_permanent_and_payload_errors(
    cached_endpoint, make_failure, error_type
) -> None:
    handler, fetch = cached_endpoint
    handler.side_effect = [make_failure()]
    with pytest.raises(error_type):
        await fetch()


@pytest.mark.parametrize("entry", ["sync-json", "async-json", "text"])
async def test_get_timeout_retry_with_429_retries_disabled(entry: str) -> None:
    handler = Mock(
        side_effect=[
            httpx.ReadTimeout("first read"),
            httpx.Response(200, text="42"),
            httpx.ReadTimeout("first read"),
            httpx.ReadTimeout("second read"),
            httpx.Response(429),
            httpx.Response(200, text="unexpected retry"),
        ]
    )
    transport = httpx.MockTransport(handler)
    client = Poe2HttpClient(
        sync_transport=transport,
        async_transport=transport,
        rate_limiter=GGGRateLimiter(sleep_sync=Mock(), sleep_async=AsyncMock()),
    )
    url = "https://example.test/data"

    async def fetch():
        if entry == "text":
            return client.get_text(url, retry_on_429=False)
        if entry == "async-json":
            return await client.arequest_json("GET", url, retry_on_429=False)
        return client.request_json("GET", url, retry_on_429=False)

    try:
        assert int(await fetch()) == 42
        with pytest.raises(httpx.ReadTimeout, match="second read"):
            await fetch()
        with pytest.raises(httpx.HTTPStatusError) as error:
            await fetch()
        assert error.value.response.status_code == 429
        assert handler.call_count == 5
    finally:
        client.close()
        await client.aclose()


def test_text_cache_uses_effective_url_and_headers(tmp_path: Path) -> None:
    url = "https://example.test/document"
    handler = Mock(side_effect=[httpx.Response(200, text=str(i)) for i in range(1, 10)])
    client = Poe2HttpClient(sync_transport=httpx.MockTransport(handler))
    fetch = partial(client.get_text, cache_dir=tmp_path, ttl_seconds=60)
    try:
        assert fetch(url) == fetch(url) == "1"
        assert fetch(url, headers={"Accept": "text/csv"}) == "2"
        assert fetch(url, headers={"accept": "text/csv"}) == "2"
        client.sync_client.headers["X-Audience"] = "fixture-audience"
        assert fetch(url) == "3"
        client.sync_client.cookies.set("layout", "compact")
        assert fetch(url) == "4"
        assert fetch(url, params={"view": "fixture-view"}) == "5"
        assert fetch(f"{url}?view=fixture-view") == "5"
        client.sync_client.params = {"view": "other"}
        assert fetch(url) == "6"
        assert fetch(url + "/other") == "7"
        assert fetch(url, headers={"Authorization": "fixture-account-a"}) == "8"
        assert fetch(url, headers={"Authorization": "fixture-account-b"}) == "9"
        assert handler.call_count == 9
        cache_files = list(tmp_path.glob("*.json"))
        assert cache_files
        for path in cache_files:
            assert "fixture-" not in path.name
            assert "fixture-" not in path.read_text()
    finally:
        client.close()


@pytest.mark.parametrize("source", ["auth", "hook"])
def test_text_cache_respects_headers_applied_at_send_time(source: str, tmp_path: Path) -> None:
    language = "en"

    def set_language(request: httpx.Request) -> httpx.Request:
        request.headers["Accept-Language"] = language
        return request

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=request.headers["Accept-Language"])

    client = Poe2HttpClient(sync_transport=httpx.MockTransport(handler))
    try:
        if source == "auth":
            client.sync_client.auth = set_language
        else:
            client.sync_client.event_hooks["request"].append(set_language)
        fetch = partial(
            client.get_text, "https://example.test/doc", cache_dir=tmp_path, ttl_seconds=60
        )
        assert fetch() == "en"
        language = "de"
        assert fetch() == "de"
    finally:
        client.close()


def test_domain_models_contracts() -> None:
    expected_domains = {
        "explicit",
        "implicit",
        "fractured",
        "desecrated",
        "rune",
        "enchant",
        "crafted",
        "corrupted",
        "skill",
    }
    assert {d.value for d in ModDomain} == expected_domains

    item = ParsedItem(
        item_class="Sceptres",
        rarity="Rare",
        name="Sol Chant",
        base_type="Omen Sceptre",
        item_level=82,
        quality=20,
        catalyst_type="Caster Modifiers",
        spirit=154,
        rune_sockets=2,
        gem_sockets=4,
        unidentified_tier=3,
        twice_corrupted=True,
        sanctified=True,
        waystone_revives=2,
        mods=[
            ParsedMod(raw_text="+35% to Spirit", domain="fractured", values=[35.0]),
            ParsedMod(raw_text="Bonded: +15% to Chaos Resistance", domain="augment", bonded=True),
            ParsedMod(raw_text="+2 to Level of all Minion Skills", domain="desecrated"),
        ],
    )
    assert item.rarity == ItemRarity.RARE
    assert item.corrupted is True
    assert item.fractured is True
    assert item.identified is False
    assert item.mods[1].domain == ModDomain.RUNE

    # Knowledge schemas
    fact = MechanicFact(
        slug="es_chaos_bleed",
        title="Energy Shield vs Chaos, Bleeding, and Poison",
        poe1_trap="Chaos bypasses ES; Poison hits ES.",
        poe2_live_rule="Chaos removes 2x ES; Bleeding and Poison both bypass ES directly to Life.",
        source_ref="PoB2 CalcDefence.lua",
    )
    rec = KnowledgeRecord(
        id=fact.slug, kind="mechanic", title=fact.title, summary=fact.poe2_live_rule
    )
    gem = GemSummary(id="archmage", name="Archmage", gem_kind="spirit", spirit_cost=100)
    base = BaseItemSummary(
        id="Metadata/Items/Weapons/Wand1", name="Attuned Wand", item_class="Wands"
    )
    uniq = UniqueSummary(
        id="kaoms", name="Kaom's Heart", base_type="Conqueror Plate", price_exalted=900.0
    )
    assert (
        rec.patch == POE2_PATCH
        and gem.spirit_cost == 100
        and base.is_live_poe2
        and uniq.price_exalted == 900.0
    )

    # Build schemas (with PoB2 PascalCase alias support)
    raw_stats = BuildStats.model_validate(
        {
            "FullDPS": 125_000.0,
            "TotalDPS": 125_000.0,
            "TotalEHP": 42_000.0,
            "Life": 2100,
            "ES": 4800,
            "Mana": 1600,
            "Spirit": 240,
            "SpiritReserved": 190,
            "SpiritUnreserved": 50,
            "FireResist": 75,
            "ColdResist": 75,
            "LightningResist": 75,
            "ChaosResist": 45,
            "BlockChance": 50,
            "DeflectionChance": 38,
            "Evasion": 8400,
            "Armour": 1200,
        }
    )
    sustainable = raw_stats.model_copy(update={"full_dps": 82_000.0, "total_dps": 82_000.0})
    audit = DewateredAudit(
        raw_stats=raw_stats,
        sustainable_pinnacle_stats=sustainable,
        dps_inflation_pct=52.4,
        stripped_flags=[StrippedPobFlag(flag="overrideShock=50", dps_inflation_pct=35.0)],
    )
    diff = ItemUpgradeDiff(
        equipment_slot="Weapon 1",
        full_dps_before=82_000.0,
        full_dps_after=98_400.0,
        full_dps_pct=20.0,
    )
    weights = SlotStatWeights(
        equipment_slot="Weapon 1",
        weights=[StatWeightEntry(stat_id="explicit.stat_1", stat_label="Spell Damage", weight=1.0)],
    )
    assert (
        audit.raw_stats.energy_shield == 4800.0
        and diff.full_dps_pct == 20.0
        and len(weights.weights) == 1
    )

    # Trade schemas (Instant Buyout Gold fee vs In-Person whisper)
    quote = CurrencyQuote(
        id="divine",
        name="Divine Orb",
        exalted=461.9,
        chaos=12.67,
        divine=1.0,
        volume_primary=4200.0,
        change_7d_pct=4.5,
        source="poe2scout+poe.ninja",
    )
    buyout_listing = TradeListing(
        listing_id="l1",
        base_type="Dualstring Bow",
        price_amount=4.0,
        price_currency="exalted",
        price_exalted=4.0,
        fee=12028,
        account_name="Merchant#0001",
    )
    whisper_listing = TradeListing(
        listing_id="l2",
        base_type="Dualstring Bow",
        price_amount=3.0,
        price_currency="exalted",
        price_exalted=3.0,
        whisper="@Trader Hi, I would like to buy...",
        account_name="Trader#0002",
        online=True,
    )
    assert buyout_listing.sale_type == SaleType.SECURABLE
    assert buyout_listing.is_instant_buyout is True
    assert whisper_listing.sale_type == SaleType.WHISPER
    assert whisper_listing.is_instant_buyout is False

    pc = PriceCheckResult(
        trade_url="https://www.pathofexile.com/trade2/search/poe2/Forbidden%20Rites/abc",
        total_matches=2,
        estimated_exalted=4.0,
        distribution=PriceDistribution(
            count_total=2, count_deduplicated=2, count_securable=1, count_whisper=1
        ),
        listings=[buyout_listing, whisper_listing],
        fixer_warnings=["1 lowball offline whisper outlier below Instant Buyout floor"],
    )
    assert quote.exalted > 400 and pc.listings[0].fee == 12028

    # Crafting schemas (internal_rank_asc vs display_tier=1 best)
    t1_mod = ModTierSpec(
        mod_id="SpellDamageOnWeapon8_",
        family_id="WeaponSpellDamage",
        affix_side=AffixSide.PREFIX,
        internal_rank_asc=8,
        display_tier=1,
        required_level=80,
        weight=250,
        tags=["caster", "damage"],
        stat_text="(100-109)% increased Spell Damage",
    )
    assert t1_mod.display_tier == 1 and t1_mod.internal_rank_asc == 8
    with pytest.raises(ValueError):
        ModTierSpec(
            mod_id="Bad",
            family_id="Bad",
            internal_rank_asc=0,
            display_tier=0,
            required_level=1,
            weight=100,
        )

    plan = CraftPlanResult(
        base_type="Siphoning Wand",
        item_level=82,
        expected_cost_exalted=620.0,
        expected_cost_divine=1.34,
        p50_cost_exalted=410.0,
        p80_cost_exalted=940.0,
        p95_cost_exalted=1850.0,
        policy_steps=[
            CraftPolicyStep(
                step_index=1,
                when_state="Clean Magic base",
                recommended_action="Apply Greater Essence of Sorcery",
                lever_ids=["essence_greater_sorcery"],
                step_cost_exalted=18.0,
            )
        ],
        candidate_actions=[
            CraftActionEval(
                lever_id="exalted_perfect",
                action_label="Perfect Exalted Orb",
                step_cost_exalted=95.0,
                hit_probability=0.085,
            )
        ],
        trade_vs_craft=TradeVsCraftComparison(
            recommendation="craft",
            market_price_exalted=920.0,
            expected_craft_exalted=620.0,
            savings_exalted=300.0,
        ),
    )
    assert plan.trade_vs_craft is not None
    assert plan.trade_vs_craft.recommendation == "craft"


async def test_cli_and_mcp_status() -> None:
    runner = CliRunner()
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    assert "poe2brain" in help_res.stdout

    from poe2brain import __version__

    ver_res = runner.invoke(app, ["version", "--json"])
    assert ver_res.exit_code == 0
    parsed = json.loads(ver_res.stdout)
    assert parsed["version"] == __version__
    assert parsed["patch"] == POE2_PATCH
    assert parsed["default_league"] == DEFAULT_LEAGUE
    assert "update" in parsed

    assert mcp.name == "poe2brain"
    tools = await mcp.list_tools()
    assert any(t.name == "poe2_status" for t in tools)
    status_dict = poe2_status()
    assert status_dict["patch"] == POE2_PATCH


def test_pob2_runtime_ready() -> None:
    paths = get_pob2_paths()
    assert paths.is_ready, f"Expected bootstrapped PoB2 runtime at {paths.root_dir}"
    env = os.environ.copy()
    if paths.uses_windows_dll_host:
        env["LUA_CPATH"] = f"{paths.runtime_dir}\\?.dll;{paths.bin_dir}\\?.dll;;"
        env["POB2_RUNTIME_DIR"] = str(paths.runtime_dir)
        cmd = [
            sys.executable,
            "-m",
            "poe2brain.pob.win_luajit",
            "-e",
            'local u = require("lua-utf8"); local z = require("ffi").load("zlib1"); '
            'local x = 1; x += 2; assert(x == 3 and u.len("PoE2") == 4); print("POB2_RT_OK")',
        ]
    else:
        env["LUA_CPATH"] = f"{paths.bin_dir}/?.so;;"
        cmd = [
            str(paths.luajit_bin),
            "-e",
            'local u = require("lua-utf8"); local z = require("ffi").load("z"); '
            'local x = 1; x += 2; assert(x == 3 and u.len("PoE2") == 4); print("POB2_RT_OK")',
        ]
    proc = subprocess.run(
        cmd,
        cwd=paths.src_dir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "POB2_RT_OK" in proc.stdout
    assert (paths.src_dir / "HeadlessWrapper.lua").is_file()


def test_ggg_rate_limiter_cross_loop_and_atomic_threads() -> None:
    import asyncio
    import threading

    limiter = GGGRateLimiter(safety_buffer=0.0, clock=lambda: 100.0)
    # Must never bind an asyncio.Lock to an event loop across separate asyncio.run() calls.
    assert asyncio.run(limiter.acquire_async("trade-search-request-limit")) == 0.0
    assert asyncio.run(limiter.acquire_async("trade-search-request-limit")) == 0.0

    # Atomic check-and-record under concurrent threads: with max_hits=1, strictly 1 thread
    # acquires without sleeping while concurrent threads wait.
    clock_lock = threading.Lock()
    now = 500.0
    slept_calls: list[float] = []

    def fake_clock() -> float:
        with clock_lock:
            return now

    def fake_sleep(seconds: float) -> None:
        nonlocal now
        with clock_lock:
            slept_calls.append(seconds)
            now += seconds

    atomic_limiter = GGGRateLimiter(
        safety_buffer=0.5,
        clock=fake_clock,
        sleep_sync=fake_sleep,
    )
    atomic_limiter.update_from_headers(
        {
            "X-Rate-Limit-Rules": "Ip",
            "X-Rate-Limit-Ip": "1:10:60",
            "X-Rate-Limit-Ip-State": "0:10:0",
        },
        bucket="atomic-bucket",
        now=500.0,
    )

    barrier = threading.Barrier(4)
    waits: list[float] = []

    def worker() -> None:
        barrier.wait()
        waits.append(atomic_limiter.acquire_sync("atomic-bucket"))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert sorted(w == 0.0 for w in waits) == [False, False, False, True]
    assert len(slept_calls) >= 3


def test_get_gamedata_db_path_prefers_highest_numeric_patch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain import config as cfg

    monkeypatch.setattr(cfg, "BUNDLED_DATA_DIR", tmp_path)
    monkeypatch.setenv("POE2BRAIN_PATCH", "9.9.9")

    for name in (
        "poe2_0.5.5.sqlite",
        "poe2_0.9.0.sqlite",
        "poe2_0.10.0.sqlite",
        "poe2_test.sqlite",
    ):
        (tmp_path / name).write_bytes(b"sqlite")

    assert cfg.get_gamedata_db_path().name == "poe2_0.10.0.sqlite"

    monkeypatch.setenv("POE2BRAIN_PATCH", "0.9.0")
    assert cfg.get_gamedata_db_path().name == "poe2_0.9.0.sqlite"
