# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from urllib.parse import quote, urlencode

import httpx

from poe2brain.config import GGG_TRADE2_WEB_BASE_URL


class BrowserVerificationRequired(RuntimeError):
    def __init__(self, browser_url: str, hint: str):
        super().__init__("Cloudflare requires verification in your browser. 请在浏览器中完成验证。")
        self.browser_url = browser_url
        self.hint = hint


def check_browser_challenge(
    response: httpx.Response, *, browser_url: str | None = None
) -> None:
    if response.headers.get("cf-mitigated", "").lower() != "challenge":
        return

    # Use the original request, never a redirect to a challenge URL with a temporary token.
    request = (response.history[0] if response.history else response).request
    url = request.url
    if browser_url is not None:
        raise BrowserVerificationRequired(
            browser_url, "在原网页复制 PoB 导出码，回到对话粘贴，或运行 poe2 pob load <PoB码>。"
        )
    ggg_host = url.host in {"www.pathofexile.com", "pathofexile.com"}
    if ggg_host and url.path.startswith("/api/trade2/"):
        page = "https://www.pathofexile.com/trade2"
        if url.path.startswith("/api/trade2/search/poe2/"):
            league = url.path.removeprefix("/api/trade2/search/poe2/")
            page = f"{GGG_TRADE2_WEB_BASE_URL}/{quote(league, safe='')}"
            if request.method == "POST":
                page += "?" + urlencode({"q": request.content.decode()})
        elif url.path.startswith("/api/trade2/exchange/poe2/"):
            league = url.path.removeprefix("/api/trade2/exchange/poe2/")
            page += f"/exchange/poe2/{quote(league, safe='')}"
            raise BrowserVerificationRequired(
                page, "打开官方通货交易页，完成验证后把两种通货、兑换比例和数量贴回对话。"
            )
        raise BrowserVerificationRequired(
            page,
            "打开官方市集，完成验证后复制装备文本和标价回到对话。"
            "装备文本可用 poe2 trade parse 解析。",
        )
    ninja_host = url.host in {"poe.ninja", "www.poe.ninja", "poe2.ninja"}
    build_paths = ("/poe2/api/data/", "/poe2/pob/", "/api/lookup/poe2/builds/")
    if ninja_host and url.path.startswith(build_paths):
        raise BrowserVerificationRequired(
            "https://poe.ninja/poe2/builds",
            "打开玩家角色页，复制 PoB 导出码回到对话，或运行 poe2 pob load <PoB码>。",
        )
