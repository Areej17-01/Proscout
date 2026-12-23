"""One-click Connect (services/oauth.py): signing, single use, browser binding, URLs, token exchange."""

import asyncio
import base64
import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from services import oauth
from services.oauth import OAuthError


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", "https://proscout.example")
    monkeypatch.setenv("OAUTH_STATE_SECRET", "test-secret")
    for prefix in ("SLACK", "HUBSPOT", "NOTION"):
        monkeypatch.setenv(f"{prefix}_CLIENT_ID", f"{prefix.lower()}-id")
        monkeypatch.setenv(f"{prefix}_CLIENT_SECRET", f"{prefix.lower()}-secret")
    monkeypatch.delenv("HUBSPOT_OAUTH_TOKEN_URL", raising=False)


# ---------------------------------------------------------------- signing


def test_sign_round_trip_and_tamper():
    token = oauth.sign({"k": "state", "u": "u1", "e": time.time() + 60})
    assert oauth.unsign(token, kind="state")["u"] == "u1"
    body, mac = token.split(".")
    forged_body = base64.urlsafe_b64encode(json.dumps({"k": "state", "u": "attacker", "e": time.time() + 60}).encode()).rstrip(b"=").decode()
    with pytest.raises(OAuthError):
        oauth.unsign(f"{forged_body}.{mac}", kind="state")
    with pytest.raises(OAuthError):
        oauth.unsign(token[:-2] + "xx", kind="state")
    with pytest.raises(OAuthError):
        oauth.unsign("garbage", kind="state")


def test_secret_changes_invalidate(monkeypatch):
    token = oauth.sign({"k": "state", "u": "u1", "e": time.time() + 60})
    monkeypatch.setenv("OAUTH_STATE_SECRET", "rotated")
    with pytest.raises(OAuthError):
        oauth.unsign(token, kind="state")


def test_expiry_and_kind():
    old = oauth.sign({"k": "state", "u": "u1", "e": time.time() - 1})
    with pytest.raises(OAuthError, match="too long"):
        oauth.unsign(old, kind="state")
    ticket = oauth.make_ticket("u1", "slack")
    with pytest.raises(OAuthError):
        oauth.unsign(ticket, kind="state")  # a ticket is not a state


# ---------------------------------------------------------------- tickets and states


def test_ticket_single_use_and_provider_bound():
    ticket = oauth.make_ticket("user-1", "slack")
    with pytest.raises(OAuthError):
        oauth.redeem_ticket(ticket, "hubspot")
    t2 = oauth.make_ticket("user-1", "slack")
    assert oauth.redeem_ticket(t2, "slack") == "user-1"
    with pytest.raises(OAuthError, match="already used"):
        oauth.redeem_ticket(t2, "slack")


def test_ticket_expires_after_a_minute():
    ticket = oauth.make_ticket("user-1", "slack", now=time.time() - oauth.TICKET_TTL_SECONDS - 1)
    with pytest.raises(OAuthError):
        oauth.redeem_ticket(ticket, "slack")


def test_state_needs_matching_cookie_and_is_single_use():
    state, nonce = oauth.make_state("user-1", "notion")
    with pytest.raises(OAuthError, match="same browser"):
        oauth.check_state(state, "notion", None)
    with pytest.raises(OAuthError, match="same browser"):
        oauth.check_state(state, "notion", "someone-elses-nonce")
    with pytest.raises(OAuthError):
        oauth.check_state(state, "slack", nonce)  # wrong provider
    assert oauth.check_state(state, "notion", nonce) == "user-1"
    with pytest.raises(OAuthError, match="already completed"):
        oauth.check_state(state, "notion", nonce)


# ---------------------------------------------------------------- URLs and status


def _query(url):
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_authorize_urls():
    q = _query(oauth.authorize_url("slack", "S"))
    assert q == {"client_id": "slack-id", "redirect_uri": "https://proscout.example/api/v1/oauth/slack/callback", "state": "S", "scope": "incoming-webhook"}
    q = _query(oauth.authorize_url("hubspot", "S"))
    assert q["client_id"] == "hubspot-id" and "crm.objects.contacts.write" in q["scope"].split(" ")
    assert urlparse(oauth.authorize_url("hubspot", "S")).netloc == "app.hubspot.com"
    q = _query(oauth.authorize_url("notion", "S"))
    assert q["response_type"] == "code" and q["owner"] == "user" and "scope" not in q
    for p in ("slack", "hubspot", "notion"):
        assert "secret" not in oauth.authorize_url(p, "S")


def test_provider_status(monkeypatch):
    assert oauth.provider_status("slack")["ready"] is True
    monkeypatch.setenv("APP_BASE_URL", "http://localhost:8000")
    slack = oauth.provider_status("slack")
    assert slack["configured"] and not slack["ready"] and "https" in slack["problem"]
    assert oauth.provider_status("hubspot")["ready"] is True  # localhost allowed
    monkeypatch.setenv("NOTION_CLIENT_SECRET", "")
    notion = oauth.provider_status("notion")
    assert not notion["ready"] and "NOTION_CLIENT_SECRET" in notion["problem"]
    assert "secret" not in json.dumps(oauth.provider_status("hubspot")).replace("CLIENT_SECRET", "")


def test_unknown_provider():
    with pytest.raises(OAuthError):
        oauth.get_provider("dropbox")


# ---------------------------------------------------------------- HubSpot refresh rule


def test_needs_refresh():
    soon = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    later = (datetime.now(UTC) + timedelta(minutes=20)).isoformat()
    assert oauth.needs_refresh({"auth": "oauth", "refresh_token": "r", "expires_at": soon})
    assert not oauth.needs_refresh({"auth": "oauth", "refresh_token": "r", "expires_at": later})
    assert not oauth.needs_refresh({"access_token": "pat-1"})  # pasted tokens never refresh
    assert oauth.needs_refresh({"auth": "oauth", "refresh_token": "r", "expires_at": "bad"})


# ---------------------------------------------------------------- token exchange (mocked)


def _transport(handler):
    return httpx.MockTransport(handler)


def test_exchange_slack_uses_basic_auth_and_reads_webhook():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = parse_qs(request.content.decode())
        return httpx.Response(200, json={
            "ok": True, "access_token": "xoxb-1", "team": {"name": "Acme"},
            "incoming_webhook": {"url": "https://hooks.slack.com/services/T/B/X", "channel": "#sales"},
        })

    out = asyncio.run(oauth.exchange_slack("CODE", transport=_transport(handler)))
    assert out == {"webhook_url": "https://hooks.slack.com/services/T/B/X", "channel": "#sales", "team_name": "Acme", "access_token": "xoxb-1"}
    assert seen["auth"] == "Basic " + base64.b64encode(b"slack-id:slack-secret").decode()
    assert "client_secret" not in seen["body"] and seen["body"]["code"] == ["CODE"]


def test_exchange_slack_errors():
    t = _transport(lambda r: httpx.Response(200, json={"ok": False, "error": "invalid_code"}))
    with pytest.raises(OAuthError, match="invalid_code"):
        asyncio.run(oauth.exchange_slack("C", transport=t))
    t = _transport(lambda r: httpx.Response(200, json={"ok": True, "access_token": "x"}))
    with pytest.raises(OAuthError, match="channel"):
        asyncio.run(oauth.exchange_slack("C", transport=t))


def test_exchange_hubspot_falls_back_to_legacy_on_404():
    urls = []

    def handler(request):
        urls.append(str(request.url))
        if "/oauth/v1/" not in str(request.url):
            return httpx.Response(404, json={"message": "not found"})
        body = parse_qs(request.content.decode())
        assert body["grant_type"] == ["authorization_code"] and body["client_secret"] == ["hubspot-secret"]
        return httpx.Response(200, json={"access_token": "A", "refresh_token": "R", "expires_in": 1800})

    out = asyncio.run(oauth.exchange_hubspot("C", transport=_transport(handler)))
    assert out["access_token"] == "A" and out["refresh_token"] == "R"
    assert urls[0] == oauth.HUBSPOT_TOKEN_URL_DEFAULT and urls[1] == oauth.HUBSPOT_TOKEN_URL_LEGACY
    assert datetime.fromisoformat(out["expires_at"]) > datetime.now(UTC) + timedelta(minutes=29)


def test_exchange_hubspot_rejected():
    t = _transport(lambda r: httpx.Response(400, json={"message": "invalid code"}))
    with pytest.raises(OAuthError, match="invalid code"):
        asyncio.run(oauth.exchange_hubspot("C", transport=t))


def test_exchange_notion_json_body_and_basic_auth():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        seen["version"] = request.headers.get("notion-version")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"access_token": "ntn", "refresh_token": "rt", "workspace_name": "Acme HQ", "bot_id": "b"})

    out = asyncio.run(oauth.exchange_notion("C", transport=_transport(handler)))
    assert out["access_token"] == "ntn" and out["refresh_token"] == "rt" and out["workspace_name"] == "Acme HQ"
    assert seen["auth"] == "Basic " + base64.b64encode(b"notion-id:notion-secret").decode()
    assert seen["body"]["grant_type"] == "authorization_code" and seen["version"]


def test_refresh_keeps_old_refresh_token_when_none_returned():
    out = oauth._hubspot_tokens({"access_token": "A2", "expires_in": 1800}, previous_refresh="R1")
    assert out["refresh_token"] == "R1"
