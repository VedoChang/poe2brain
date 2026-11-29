# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Optional curl_cffi browser-impersonation fallback for third-party Cloudflare challenges.

Adopted from nitan-mcp's dual-bypass architecture: when a polite identifying-UA
request hits a Cloudflare challenge on a third-party public-data host
(poe.ninja / pobb.in / poe2db.tw / maxroll.gg / api.poe2scout.com), retry once
through a `curl_cffi` Chrome TLS/JA3-impersonated session warmed on the host
base URL so `cf_` cookies persist across calls. If impersonation still gets
challenged, callers fall back to the normal `BrowserVerificationRequired`
handoff. GGG hosts (pathofexile.com / api.pathofexile.com) are never
impersonated: official OAuth, `GGGRateLimiter` pacing, and browser handoff are
the only supported paths there.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import threading
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

import httpx

BROWSER_IMPERSONATION_ENV = "POE2BRAIN_BROWSER_IMPERSONATION"
IMPERSONATE_TARGET = "chrome"

_THIRD_PARTY_CF_HOSTS = frozenset(
    {
        "poe.ninja",
        "www.poe.ninja",
        "poe2.ninja",
        "pobb.in",
        "www.pobb.in",
        "poe2db.tw",
        "www.poe2db.tw",
        "maxroll.gg",
        "www.maxroll.gg",
        "api.poe2scout.com",
    }
)

_LOG = logging.getLogger(__name__)
_sessions: dict[str, Any] = {}
_session_locks: dict[str, threading.Lock] = {}
_warmed: set[str] = set()
_lock = threading.Lock()


def _curl_cffi_available() -> bool:
    return importlib.util.find_spec("curl_cffi") is not None


def impersonation_enabled() -> bool:
    raw = os.environ.get(BROWSER_IMPERSONATION_ENV, "").strip().lower()
    if raw:
        return raw in {"1", "true", "yes", "on"}
    return _curl_cffi_available()


def impersonation_allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in _THIRD_PARTY_CF_HOSTS and impersonation_enabled()


def _session_for(base_url: str) -> tuple[Any, threading.Lock]:
    """Return a per-host `curl_cffi` Chrome session and its request lock.

    `curl_cffi` sessions share one curl handle and are not thread-safe, so all
    warm-up and request traffic for a host must hold the host lock.
    """
    from curl_cffi import requests as creq

    with _lock:
        session = _sessions.get(base_url)
        if session is None:
            session = creq.Session(impersonate=IMPERSONATE_TARGET)
            _sessions[base_url] = session
            _session_locks[base_url] = threading.Lock()
        return session, _session_locks[base_url]


def _warm_up(session: Any, base_url: str) -> None:
    """Prime the host base URL once so cf_ clearance cookies persist in-session.

    Only completed warm-ups are remembered; transient failures retry next call.
    """
    if base_url in _warmed:
        return
    try:
        session.get(base_url, timeout=15, allow_redirects=True)
    except Exception as exc:
        _LOG.debug("impersonated warm-up failed for %s: %s", base_url, exc)
    else:
        _warmed.add(base_url)


def request(
    method: str,
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    json_body: Any = None,
    timeout: float = 30.0,
) -> httpx.Response:
    """Issue `method url` through the impersonated session, returning an httpx.Response."""
    parsed = urlparse(url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"
    session, lock = _session_for(base_url)
    kwargs: dict[str, Any] = {"timeout": timeout, "allow_redirects": True}
    if params:
        kwargs["params"] = dict(params)
    if headers:
        kwargs["headers"] = dict(headers)
    if json_body is not None:
        kwargs["json"] = json_body
    with lock:
        _warm_up(session, base_url)
        resp = session.request(method, url, **kwargs)
    return httpx.Response(
        resp.status_code,
        headers=list(resp.headers.items()),
        content=resp.content,
        request=httpx.Request(method, url, params=params),
    )
