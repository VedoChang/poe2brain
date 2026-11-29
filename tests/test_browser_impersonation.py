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


# ----------------------------------------------------------------------
# impersonate.py internals (fake curl session, no network)
# ----------------------------------------------------------------------

import threading  # noqa: E402

from poe2brain.ninja.protobuf import encode_ndic_dictionary  # noqa: E402


class _FakeCurlResp:
    def __init__(
        self, status: int = 200, content: bytes = b"ok", headers: dict[str, str] | None = None
    ) -> None:
        self.status_code = status
        self.content = content
        self.headers = headers or {"content-type": "text/plain"}


class _FakeSession:
    def __init__(self, warmup_raises: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.warmup_raises = warmup_raises

    def get(self, url: str, **kwargs: Any) -> _FakeCurlResp:
        self.calls.append(("GET", url))
        if self.warmup_raises:
            raise RuntimeError("warmup boom")
        return _FakeCurlResp()

    def request(self, method: str, url: str, **kwargs: Any) -> _FakeCurlResp:
        self.calls.append((method, url))
        return _FakeCurlResp(
            200, b'{"x":1}', {"content-type": "application/json", "set-cookie": "cf_clearance=abc"}
        )


@pytest.fixture()
def fake_session_inject(monkeypatch: pytest.MonkeyPatch):
    """Reset impersonate module state and yield an injector for fake curl sessions."""
    saved_sessions = dict(impersonate._sessions)
    saved_locks = dict(impersonate._session_locks)
    saved_warmed = set(impersonate._warmed)
    impersonate._sessions.clear()
    impersonate._session_locks.clear()
    impersonate._warmed.clear()

    def inject(base_url: str, session: _FakeSession) -> None:
        impersonate._sessions[base_url] = session
        impersonate._session_locks[base_url] = threading.Lock()

    yield inject

    impersonate._sessions.clear()
    impersonate._sessions.update(saved_sessions)
    impersonate._session_locks.clear()
    impersonate._session_locks.update(saved_locks)
    impersonate._warmed.clear()
    impersonate._warmed.update(saved_warmed)


def test_warmup_precedes_request_and_happens_once(fake_session_inject) -> None:
    fake = _FakeSession()
    fake_session_inject("https://poe.ninja", fake)
    impersonate.request("GET", "https://poe.ninja/poe2/pob/raw/overview/code")
    impersonate.request("GET", "https://poe.ninja/poe2/pob/raw/Share123")
    assert fake.calls[0] == ("GET", "https://poe.ninja")  # warm-up first
    assert fake.calls[1] == ("GET", "https://poe.ninja/poe2/pob/raw/overview/code")
    assert fake.calls[2] == ("GET", "https://poe.ninja/poe2/pob/raw/Share123")
    assert len(fake.calls) == 3  # no second warm-up


def test_warmup_failure_retries_next_call(fake_session_inject) -> None:
    fake = _FakeSession(warmup_raises=True)
    fake_session_inject("https://poe.ninja", fake)
    impersonate.request("GET", "https://poe.ninja/x")
    impersonate.request("GET", "https://poe.ninja/y")
    warmups = [c for c in fake.calls if c == ("GET", "https://poe.ninja")]
    assert len(warmups) == 2  # failed warm-up is not remembered


def test_httpx_response_conversion(fake_session_inject) -> None:
    fake = _FakeSession()
    fake_session_inject("https://pobb.in", fake)
    resp = impersonate.request("GET", "https://pobb.in/abc/raw", params={"a": "1"})
    assert resp.status_code == 200
    assert resp.json() == {"x": 1}
    assert resp.headers["set-cookie"] == "cf_clearance=abc"
    assert resp.request.url.path == "/abc/raw"


def test_per_host_sessions_are_independent(fake_session_inject) -> None:
    fake_ninja = _FakeSession()
    fake_pobbin = _FakeSession()
    fake_session_inject("https://poe.ninja", fake_ninja)
    fake_session_inject("https://pobb.in", fake_pobbin)
    impersonate.request("GET", "https://poe.ninja/a")
    impersonate.request("GET", "https://pobb.in/b")
    assert fake_ninja.calls[-1] == ("GET", "https://poe.ninja/a")
    assert fake_pobbin.calls[-1] == ("GET", "https://pobb.in/b")
    assert all(u.startswith("https://poe.ninja") for _, u in fake_ninja.calls)


# ----------------------------------------------------------------------
# get_text path + service-level integration
# ----------------------------------------------------------------------


def test_get_text_impersonation_fallback(
    client: Poe2HttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_BROWSER_IMPERSONATION", "1")
    url = "https://poe.ninja/poe2/pob/raw/overview/code"

    def fake_imp(method: str, imp_url: str, **kwargs: Any) -> httpx.Response:
        return httpx.Response(
            200, text="eNq1WmtsUEE", request=httpx.Request(method, imp_url)
        )

    monkeypatch.setattr(impersonate, "request", fake_imp)
    text = client.get_text(url, headers={"Accept": "text/plain, */*"})
    assert text == "eNq1WmtsUEE"


def test_ninja_fetch_dictionary_rescued_by_impersonation(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.ninja.service import NinjaBuildsService

    monkeypatch.setenv("POE2BRAIN_BROWSER_IMPERSONATION", "1")
    vocab = ["Abyssal Lich", "Gemling Legionnaire", "Oracle"]
    ndic = encode_ndic_dictionary(vocab)
    dict_hash = "ab" * 32

    def upstream(request: httpx.Request) -> httpx.Response:
        return _cf_challenge(method="GET", url=str(request.url))

    def fake_imp(method: str, url: str, **kwargs: Any) -> httpx.Response:
        return httpx.Response(200, content=ndic, request=httpx.Request(method, url))

    monkeypatch.setattr(impersonate, "request", fake_imp)
    transport = httpx.MockTransport(upstream)
    client = Poe2HttpClient(sync_transport=transport, rate_limiter=GGGRateLimiter())
    with NinjaBuildsService(http_client=client, cache_dir=tmp_path) as svc:
        result = svc.fetch_dictionary(dict_hash)
    assert result == vocab
