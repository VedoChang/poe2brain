# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for the curl_cffi browser-impersonation Cloudflare fallback layer."""
from __future__ import annotations

from typing import Any

import httpx
import pytest

from poe2brain import impersonate
from poe2brain.http import BrowserVerificationRequired, GGGRateLimiter, Poe2HttpClient

CHALLENGE_HTML = (
    "<html><head><title>Just a moment...</title></head>"
    "<body><script>/cdn-cgi/challenge-platform/h/b/</script></body></html>"
)


def _cf_challenge(
    status: int = 403, method: str = "GET", url: str = "https://poe.ninja/"
) -> httpx.Response:
    return httpx.Response(
        status,
        text=CHALLENGE_HTML,
        headers={"content-type": "text/html", "server": "cloudflare"},
        request=httpx.Request(method, url),
    )


def _ok_json(payload: dict[str, Any], method: str, url: str) -> httpx.Response:
    return httpx.Response(
        200, json=payload, request=httpx.Request(method, url)
    )


@pytest.fixture()
def client() -> Poe2HttpClient:
    def upstream(request: httpx.Request) -> httpx.Response:
        return _cf_challenge()

    return Poe2HttpClient(
        sync_transport=httpx.MockTransport(upstream),
        async_transport=httpx.MockTransport(upstream),
        rate_limiter=GGGRateLimiter(),
    )


@pytest.fixture()
def spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def fake_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
        calls.append((method, url))
        return _ok_json({"ok": True}, method, url)

    monkeypatch.setenv("POE2BRAIN_BROWSER_IMPERSONATION", "1")
    monkeypatch.setattr(impersonate, "request", fake_request)
    return calls


def test_impersonation_rescues_third_party_challenge(
    client: Poe2HttpClient, spy: list[tuple[str, str]]
) -> None:
    url = "https://poe.ninja/poe2/api/data/buildoverview?overview=abc"
    data = client.get_json(url)
    assert data == {"ok": True}
    assert spy == [("GET", url)]


def test_get_response_impersonation_fallback(
    client: Poe2HttpClient, spy: list[tuple[str, str]]
) -> None:
    url = "https://poe.ninja/poe2/pob/raw/overview/code"
    resp = client.get_response(url)
    assert resp.status_code == 200
    assert spy == [("GET", url)]


def test_ggg_host_never_impersonated(
    client: Poe2HttpClient, spy: list[tuple[str, str]]
) -> None:
    with pytest.raises(BrowserVerificationRequired):
        client.post_json(
            "https://www.pathofexile.com/api/trade2/search/poe2/Standard",
            json_body={"query": {}},
        )
    assert spy == []


def test_impersonated_still_challenged_raises_handoff(
    client: Poe2HttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_BROWSER_IMPERSONATION", "1")
    monkeypatch.setattr(
        impersonate,
        "request",
        lambda method, url, **k: _cf_challenge(method=method, url=url),
    )
    with pytest.raises(BrowserVerificationRequired):
        client.get_json("https://poe.ninja/poe2/api/data/buildoverview")
    # json error body shape raises via challenge path, not HTTPStatusError


def test_impersonation_disabled_by_env(
    client: Poe2HttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_BROWSER_IMPERSONATION", "0")
    called: list[str] = []
    monkeypatch.setattr(
        impersonate, "request", lambda *a, **k: called.append("hit") or _cf_challenge()
    )
    with pytest.raises(BrowserVerificationRequired):
        client.get_json("https://poe.ninja/poe2/api/data/buildoverview")
    assert called == []


def test_impersonation_failure_falls_back_to_original_response(
    client: Poe2HttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_BROWSER_IMPERSONATION", "1")

    def boom(*a: Any, **k: Any) -> httpx.Response:
        raise RuntimeError("curl_cffi unavailable")

    monkeypatch.setattr(impersonate, "request", boom)
    with pytest.raises(BrowserVerificationRequired):
        client.get_json("https://pobb.in/testid/raw", browser_url="https://pobb.in/testid")


async def test_async_path_impersonation(
    client: Poe2HttpClient, spy: list[tuple[str, str]]
) -> None:
    url = "https://poe2db.tw/cn/qq_build?id=abc"
    data = await client.arequest_json("GET", url)
    assert data == {"ok": True}
    assert spy == [("GET", url)]


def test_host_allowlist_is_third_party_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2BRAIN_BROWSER_IMPERSONATION", "1")
    assert impersonate.impersonation_allowed("https://poe.ninja/poe2/builds")
    assert impersonate.impersonation_allowed("https://pobb.in/abc/raw")
    assert impersonate.impersonation_allowed("https://poe2db.tw/cn/qq_build")
    assert impersonate.impersonation_allowed("https://maxroll.gg/poe2/planner/xyz")
    assert impersonate.impersonation_allowed("https://api.poe2scout.com/api/items")
    assert not impersonate.impersonation_allowed("https://www.pathofexile.com/api/trade2/search/poe2/Standard")
    assert not impersonate.impersonation_allowed("https://api.pathofexile.com/currency-exchange/poe2")
    assert not impersonate.impersonation_allowed("https://github.com/lifan-builds/poe2brain")
