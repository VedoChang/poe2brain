# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import json
from functools import partial
from pathlib import Path
from time import time

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server
from poe2brain.cli import app
from poe2brain.config import get_pob2_dir, get_pob_slot_snapshot_path
from poe2brain.http import Poe2HttpClient
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.oauth import GggOAuthClient, GggOAuthError, OAuthTokenSet


@pytest.mark.parametrize("race", ["refresh", "replace", "logout"])
@pytest.mark.parametrize("shared_http", [False, True])
def test_401_reloads_saved_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, race: str, shared_http: bool
) -> None:
    path = tmp_path / "oauth_tokens.json"
    other = GggOAuthClient(token_path=path)
    original = OAuthTokenSet(access_token="first", refresh_token="one", expires_at=time() + 3600)
    rotated = OAuthTokenSet(access_token="second", refresh_token="two", expires_at=time() + 3600)
    other.save_tokens(original)
    requests = []
    exchanges = []

    def api(request: httpx.Request) -> httpx.Response:
        requests.append(request.headers["Authorization"])
        if len(requests) == 1:
            if race == "replace":
                other.save_tokens(rotated)
            elif race == "logout":
                other.logout()
            return httpx.Response(401)
        return httpx.Response(200, json={"characters": []})

    def exchange(form: dict[str, str]) -> OAuthTokenSet:
        assert other.load_tokens() == original
        exchanges.append(form["refresh_token"])
        return rotated

    transport = httpx.MockTransport(api)
    http = Poe2HttpClient(sync_transport=transport) if shared_http else None
    if http is None:
        monkeypatch.setattr(httpx, "Client", partial(httpx.Client, transport=transport))
    client = GggOAuthClient(token_path=path, http_client=http)
    monkeypatch.setattr(client, "_exchange_token", exchange)

    if race == "logout":
        with pytest.raises(GggOAuthError, match="Not authenticated"):
            client.list_characters()
        assert not path.exists()
        assert requests == ["Bearer first"]
    else:
        assert client.list_characters() == []
        assert requests == ["Bearer first", "Bearer second"]
        assert other.load_tokens() == rotated
    assert exchanges == (["one"] if race == "refresh" else [])


def test_expired_token_refresh_holds_file_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fcntl = pytest.importorskip("fcntl")
    client = GggOAuthClient(token_path=tmp_path / "oauth_tokens.json")
    client.save_tokens(OAuthTokenSet(access_token="first", refresh_token="one"))

    def exchange(_form: dict[str, str]) -> OAuthTokenSet:
        with (tmp_path / "oauth_tokens.lock").open("rb") as lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return OAuthTokenSet(access_token="second", refresh_token="two", expires_at=time() + 3600)

    monkeypatch.setattr(client, "_exchange_token", exchange)
    refreshed = client.ensure_valid_token()
    assert refreshed.access_token == "second"
    assert client.load_tokens() == refreshed


def test_cli_imports_account_gear_and_preserves_slot_on_native_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pob2_dir = get_pob2_dir()
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    character = {
        "id": "a" * 64,
        "name": "Éclat",
        "realm": "poe2",
        "class": "Stormweaver",
        "level": 84,
        "league": "Forbidden Rites",
        "experience": 1111111111,
        "passives": {"hashes": [], "specialisations": {}, "skill_overrides": {}, "jewel_data": {}},
        "equipment": [
            {
                "id": "b" * 64,
                "verified": True,
                "identified": True,
                "w": 1,
                "h": 1,
                "icon": "",
                "inventoryId": "Ring",
                "name": "Dusk Coil",
                "typeLine": "Ruby Ring",
                "baseType": "Ruby Ring",
                "frameTypeId": "Rare",
                "rarity": "Rare",
                "ilvl": 82,
                "explicitMods": [{"description": "+85 to maximum Life"}],
            }
        ],
        "skills": [
            {
                "verified": True,
                "identified": True,
                "w": 1,
                "h": 1,
                "icon": "",
                "name": "",
                "typeLine": "Spark",
                "baseType": "Spark",
                "ilvl": 0,
                "frameTypeId": "Gem",
                "properties": [{"name": "Level", "values": [["18", 0]]}],
            }
        ],
    }

    def account(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/character/poe2/Éclat"
        assert request.headers["Authorization"] == "Bearer test-only"
        return httpx.Response(200, json={"character": character})

    GggOAuthClient().save_tokens(OAuthTokenSet(access_token="test-only", expires_at=time() + 3600))
    monkeypatch.setattr(
        httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(account))
    )
    with BuildService(
        bridge=Pob2Bridge(pob2_dir=pob2_dir, use_daemon=False), owns_bridge=True
    ) as svc:
        monkeypatch.setattr(mcp_server, "get_build_service", lambda: svc)
        args = ["pob", "import-character", "Éclat", "--slot", "account", "--json"]
        runner = CliRunner()
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        stats = json.loads(result.stdout)["stats"]
        assert (stats["class_name"], stats["ascendancy_name"], stats["level"]) == (
            "Sorceress",
            "Stormweaver",
            84,
        )
        assert stats["main_skill"] == "Spark"
        summary = svc.inspect_build("account", include_item_raw=True)
        assert summary["skills"]["socketGroups"][0]["gems"][0]["level"] == 18
        ring = next(item for item in summary["items"] if item["slot"] == "Ring 1")
        assert (ring["title"], ring["baseName"]) == ("Dusk Coil", "Ruby Ring")
        assert "+85 to maximum Life" in ring["raw"]
        snapshot = get_pob_slot_snapshot_path("account").read_bytes()

        character["class"] = "Titan"
        character["level"] = 61
        character["equipment"] = [{"inventoryId": "Ring"}]
        failed = runner.invoke(app, args)
        assert failed.exit_code != 0
        assert "Could not import GGG character" in failed.output
        assert svc.inspect_build("account", include_item_raw=True) == summary
        assert get_pob_slot_snapshot_path("account").read_bytes() == snapshot

        for section in ("passives", "equipment", "skills", "league"):
            del character[section]
        fresh = runner.invoke(app, args)
        assert fresh.exit_code == 0, fresh.output
        fresh_stats = json.loads(fresh.stdout)["stats"]
        assert (
            fresh_stats["class_name"],
            fresh_stats["ascendancy_name"],
            fresh_stats["level"],
        ) == (
            "Warrior",
            "Titan",
            61,
        )
        assert not svc.inspect_build("account")["items"]
        assert svc.undo("account") == summary["stats"]


def test_resumable_pkce_flow_permissions_client_id_refresh_and_cxapi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import urllib.parse

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_REALM", "international")
    tok_path = tmp_path / "oauth_tokens.json"
    state_path = tmp_path / "oauth_pending.json"
    oauth = GggOAuthClient(client_id="custom-app-id", token_path=tok_path)

    pending = oauth.start_login(
        redirect_uri="http://localhost:45781/callback",
        scopes=("account:profile", "service:cxapi"),
        state_path=state_path,
    )
    assert state_path.is_file()
    if os.name != "nt":
        assert (state_path.stat().st_mode & 0o777) == 0o600
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(pending.authorize_url).query)
    expected_state = qs["state"][0]

    with pytest.raises(GggOAuthError, match="state mismatch"):
        oauth.complete_login(
            "http://localhost:45781/callback?code=auth123&state=wrong",
            state_path=state_path,
        )
    assert state_path.is_file()

    captured_forms: list[dict[str, str]] = []

    def token_and_cxapi(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            form = dict(urllib.parse.parse_qsl(request.content.decode("utf-8")))
            captured_forms.append(form)
            idx = len(captured_forms)
            return httpx.Response(
                200,
                json={
                    "access_token": f"tok-{idx}",
                    "refresh_token": f"ref-{idx}",
                    "expires_in": 3600,
                    "scope": "account:profile service:cxapi",
                    "username": "Exile#0001",
                },
            )
        assert request.url.path == "/currency-exchange/poe2/1732900000"
        assert request.headers["Authorization"] == "Bearer tok-2"
        return httpx.Response(
            200,
            json={
                "next_change_id": 1732903600,
                "markets": [{"league": "Forbidden Rites", "market_id": "chaos|exalted"}],
            },
        )

    monkeypatch.setattr(
        httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(token_and_cxapi))
    )
    st = oauth.complete_login(
        f"http://localhost:45781/callback?code=auth123&state={expected_state}",
        state_path=state_path,
    )
    assert st.authenticated is True
    assert st.client_id == "custom-app-id"
    assert not state_path.exists()
    if os.name != "nt":
        assert (tok_path.stat().st_mode & 0o777) == 0o600

    # Refresh with a different default GggOAuthClient preserves saved tok.client_id!
    expired = oauth.load_tokens()
    assert expired is not None
    expired.expires_at = 0.0
    oauth.save_tokens(expired)

    default_client = GggOAuthClient(client_id="default-id", token_path=tok_path)
    digest = default_client.fetch_currency_exchange(realm="poe2", cursor_id=1732900000)
    assert digest["next_change_id"] == 1732903600
    assert captured_forms[1]["client_id"] == "custom-app-id"
    refreshed = default_client.load_tokens()
    assert refreshed is not None and refreshed.client_id == "custom-app-id"

    # CLI auth start -> complete roundtrip (requires explicit approved client_id)
    monkeypatch.setenv("POE2BRAIN_OAUTH_CLIENT_ID", "custom-app-id")
    runner = CliRunner()
    start_res = runner.invoke(app, ["auth", "start", "--json"])
    assert start_res.exit_code == 0, start_res.output
    start_json = json.loads(start_res.stdout)
    auth_qs = urllib.parse.urlsplit(start_json["authorize_url"]).query
    cli_state = urllib.parse.parse_qs(auth_qs)["state"][0]
    cb_url = f"http://localhost:45781/callback?code=cli789&state={cli_state}"
    comp_res = runner.invoke(app, ["auth", "complete", cb_url, "--json"])
    assert comp_res.exit_code == 0, comp_res.output
    assert json.loads(comp_res.stdout)["authenticated"] is True


def test_default_unapproved_oauth_client_fails_fast_with_zero_auth_alternatives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2BRAIN_OAUTH_CLIENT_ID", raising=False)
    oauth = GggOAuthClient(token_path=tmp_path / "oauth_tokens.json")

    status = oauth.status()
    assert status.authenticated is False
    assert status.note is not None
    assert "invalid_client" in status.note
    assert "import-local" in status.note

    with pytest.raises(GggOAuthError, match="invalid_client"):
        oauth.login(open_browser=False)

    with pytest.raises(GggOAuthError, match="import-local"):
        oauth.start_login(open_browser=False)

    with pytest.raises(GggOAuthError, match="Not authenticated.*invalid_client"):
        oauth.ensure_valid_token()

    # Custom client_id still surfaces helpful invalid_client guidance if GGG rejects it
    custom = GggOAuthClient(client_id="bad-custom-id", token_path=tmp_path / "oauth_tokens.json")

    def reject_client(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": "invalid_client",
                "error_description": "The client id supplied is invalid",
            },
        )

    monkeypatch.setattr(
        httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(reject_client))
    )
    with pytest.raises(GggOAuthError, match="POE2BRAIN_OAUTH_CLIENT_ID"):
        custom._exchange_token({"client_id": "bad-custom-id", "grant_type": "authorization_code"})
