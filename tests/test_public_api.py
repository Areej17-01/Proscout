"""Pure tests for Feature 23 (no database, no network except a DNS lookup that is skipped offline)."""

import asyncio
import hashlib
import hmac
import ipaddress
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from api.a2a import agent_card
from services import a2a_adapter as adapter
from services import api_keys
from services import webhooks


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- keys


def test_key_format_and_hash():
    key = api_keys.generate_key()
    assert key.startswith("psk_") and len(key) == 4 + 43  # 32 bytes urlsafe base64, no padding
    assert api_keys.key_prefix(key) == key[:12]
    assert api_keys.hash_key(key) == hashlib.sha256(key.encode()).hexdigest()
    assert api_keys.generate_key() != key


def test_looks_like_key():
    assert api_keys.looks_like_key(api_keys.generate_key())
    for bad in (None, "", "sk_live_123", "psk_short", "psk_" + "é" * 40):
        assert not api_keys.looks_like_key(bad)


def test_verify_rejects_malformed_without_db():
    assert run(api_keys.verify_key("not-a-key")) is None
    assert run(api_keys.verify_key(None)) is None


def test_clean_scopes():
    assert api_keys.clean_scopes(["drafts:read", "leads:read", "leads:read"]) == ["leads:read", "drafts:read"]
    for bad in ([], None, ["leads:delete"], ["send"]):
        with pytest.raises(api_keys.ApiError):
            api_keys.clean_scopes(bad)


def test_is_active():
    now = datetime.now(UTC)
    row = SimpleNamespace(revoked_at=None, expires_at=None)
    assert api_keys.is_active(row, now)
    assert not api_keys.is_active(SimpleNamespace(revoked_at=now, expires_at=None), now)
    assert not api_keys.is_active(SimpleNamespace(revoked_at=None, expires_at=now), now)


def test_rate_limiter_sliding_window():
    limiter = api_keys.SlidingWindowLimiter()
    key = uuid.uuid4()
    assert all(limiter.check(key, 3, now=100.0 + i) is None for i in range(3))
    retry = limiter.check(key, 3, now=103.0)
    assert retry is not None and 1 <= retry <= 61
    assert limiter.check(key, 3, now=160.5) is None  # the first hit left the window


def test_token_from_request_headers():
    def req(headers):
        return SimpleNamespace(headers={k.lower(): v for k, v in headers.items()})

    assert api_keys.token_from_request(req({"Authorization": "Bearer psk_abc"})) == "psk_abc"
    assert api_keys.token_from_request(req({"X-API-Key": "psk_xyz"})) == "psk_xyz"
    assert api_keys.token_from_request(req({"Authorization": "Basic Zm9v"})) is None


def test_scopes_cannot_send():
    assert set(api_keys.SCOPES) == {"leads:read", "leads:write", "pipeline:run", "drafts:read", "a2a:invoke"}


# ---------------------------------------------------------------- SSRF


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "0.0.0.0", "224.0.0.1",
     "100.64.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "::ffff:169.254.169.254", "2002:7f00:1::1"],
)
def test_private_ips_rejected(ip):
    assert not webhooks._ip_is_public(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_ips_allowed(ip):
    assert webhooks._ip_is_public(ipaddress.ip_address(ip))


@pytest.mark.parametrize(
    "url",
    ["https://169.254.169.254/latest/meta-data", "https://127.0.0.1/hook", "https://[::1]/x", "https://10.0.0.5/",
     "https://0x7f000001/", "https://2130706433/"],
)
def test_validate_rejects_internal_literals(url, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(webhooks.WebhookError):
        run(webhooks.validate_webhook_url(url))


@pytest.mark.parametrize(
    "url",
    ["ftp://example.com/x", "http://example.com/hook", "https://user:pass@example.com/", "https://", "not a url",
     "javascript:alert(1)", "http://localhost:9000/hook"],
)
def test_validate_rejects_bad_shapes(url, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(webhooks.WebhookError):
        run(webhooks.validate_webhook_url(url))


def test_dev_allows_http_localhost_only(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert run(webhooks.validate_webhook_url("http://localhost:9000/hook"))["dev_local"]
    assert run(webhooks.validate_webhook_url("http://127.0.0.1:9000/hook"))["dev_local"]
    with pytest.raises(webhooks.WebhookError):
        run(webhooks.validate_webhook_url("http://example.com/hook"))
    with pytest.raises(webhooks.WebhookError):
        run(webhooks.validate_webhook_url("https://169.254.169.254/"))  # metadata stays blocked in dev


def test_pinned_request_keeps_hostname_for_tls():
    checked = {
        "url": "https://hooks.example.com:8443/in?x=1",
        "parts": webhooks.urlsplit("https://hooks.example.com:8443/in?x=1"),
        "host": "hooks.example.com",
        "addresses": ["93.184.216.34"],
        "dev_local": False,
    }
    url, headers, extensions = webhooks.pinned_request(checked)
    assert url == "https://93.184.216.34:8443/in?x=1"
    assert headers == {"Host": "hooks.example.com:8443"}
    assert extensions == {"sni_hostname": "hooks.example.com"}


# ---------------------------------------------------------------- signatures and payloads


def test_signature_matches_documented_recipe():
    secret, t, body = "pws_test", 1735689600, b'{"id":"1","type":"webhook.test"}'
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    assert webhooks.sign(secret, t, body) == expected
    assert webhooks.signature_header(secret, t, body) == f"t={t},v1={expected}"
    assert webhooks.sign(secret, t, body + b" ") != expected


def test_secret_format():
    secret = webhooks.new_secret()
    assert secret.startswith("pws_") and len(secret) > 40


def test_clean_data_whitelists_and_scrubs():
    data = webhooks.clean_data(
        {
            "lead_id": uuid.uuid4(),
            "contact_email": "x@y.com",
            "phone": "+14155550100",
            "reason": "bounce for jane@acme.com, call +1 415 555 0100",
            "companies": [f"Co {i}" for i in range(9)],
        }
    )
    assert "contact_email" not in data and "phone" not in data
    assert "jane@acme.com" not in data["reason"] and "415" not in data["reason"]
    assert len(data["companies"]) == 5
    assert isinstance(data["lead_id"], str)


def test_envelope_shape():
    event_id = uuid.uuid4()
    env = webhooks.envelope(event_id, "email.sent", {"lead_id": "1"}, datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=UTC))
    assert env == {"id": str(event_id), "type": "email.sent", "created_at": "2026-01-02T03:04:05.678Z", "data": {"lead_id": "1"}}


def test_backoff_and_abandon():
    assert webhooks.next_delay(1).total_seconds() == 60
    assert webhooks.next_delay(2).total_seconds() == 300
    assert webhooks.next_delay(4).total_seconds() == 7200
    assert webhooks.next_delay(5) is None


def test_event_catalog_samples_have_no_contact_details():
    catalog = webhooks.event_catalog()
    assert {item["type"] for item in catalog} == set(webhooks.EVENT_TYPES)
    for item in catalog:
        text = str(item["sample"])
        assert "@" not in text and "phone" not in text


def test_notifier_mapping_is_complete():
    assert webhooks.NOTIFIER_EVENT_MAP["email_sent"] == "email.sent"
    assert webhooks.OUTCOME_EVENT_MAP == {
        "replied": "reply.received", "meeting_booked": "outcome.meeting_booked", "lost": "outcome.lost",
    }
    assert webhooks.PIPELINE_EVENT_MAP["input-required"] == "pipeline.input_required"


# ---------------------------------------------------------------- domain parsing


@pytest.mark.parametrize(
    ("text", "domain"),
    [
        ("Prepare outreach drafts for stripe.com", "stripe.com"),
        ("Prepare outreach drafts for stripe.com.", "stripe.com"),
        ("drafts for https://www.Notion.so/product please", "notion.so"),
        ("email bob@acme.io about linear.app", "linear.app"),
        ("company: sub.example.co.uk!", "sub.example.co.uk"),
        ("look at notes.txt", None),
        ("no domain here", None),
        ("", None),
    ],
)
def test_find_domain(text, domain):
    assert adapter.find_domain(text) == domain


def test_read_request_prefers_data_part():
    message = {"parts": [{"text": "for stripe.com"}, {"data": {"company_domain": "https://linear.app/x"}}]}
    assert adapter.read_request(message)[0] == "linear.app"
    with pytest.raises(adapter.RpcError) as err:
        adapter.read_request({"parts": [{"data": {"domain": "a.com", "campaign_id": "nope"}}]})
    assert err.value.code == adapter.INVALID_PARAMS


def test_clean_domain():
    assert adapter.clean_domain("HTTPS://WWW.Example.com/path") == "example.com"
    assert adapter.clean_domain("localhost") is None
    assert adapter.clean_domain("not a domain") is None


# ---------------------------------------------------------------- A2A shapes


def test_state_mapping():
    assert adapter.map_state("queued") == "TASK_STATE_SUBMITTED"
    assert adapter.map_state("running") == "TASK_STATE_WORKING"
    assert adapter.map_state("input-required") == "TASK_STATE_INPUT_REQUIRED"
    assert adapter.map_state("completed") == "TASK_STATE_COMPLETED"
    assert adapter.map_state("failed") == "TASK_STATE_FAILED"
    assert adapter.map_state("canceled") == "TASK_STATE_CANCELED"
    assert adapter.map_state("weird") == "TASK_STATE_UNSPECIFIED"


def test_error_codes():
    assert (adapter.PARSE_ERROR, adapter.INVALID_REQUEST, adapter.METHOD_NOT_FOUND, adapter.INVALID_PARAMS) == (
        -32700, -32600, -32601, -32602,
    )
    assert (adapter.TASK_NOT_FOUND, adapter.TASK_NOT_CANCELABLE, adapter.UNSUPPORTED_OPERATION) == (-32001, -32002, -32004)
    assert adapter.VERSION_NOT_SUPPORTED == -32009
    body = adapter.RpcError(adapter.VERSION_NOT_SUPPORTED, "no", {"supported": ["1.0"]}).body()
    assert body == {"code": -32009, "message": "no", "data": {"supported": ["1.0"]}}


def test_validate_user_message():
    ok = {"role": "ROLE_USER", "messageId": "m1", "parts": [{"text": "hi"}]}
    assert adapter.validate_user_message(ok) is ok
    for bad in (
        None,
        {**ok, "role": "user"},  # 0.3 role values are rejected
        {**ok, "messageId": ""},
        {**ok, "parts": []},
        {**ok, "parts": [{"kind": "text"}]},
    ):
        with pytest.raises(adapter.RpcError):
            adapter.validate_user_message(bad)


def test_agent_message_shape():
    message = adapter.agent_message("hello", {"a": 1}, task_id="t", context_id="t")
    assert message["role"] == "ROLE_AGENT" and "kind" not in message
    assert message["parts"] == [{"text": "hello"}, {"data": {"a": 1}}]
    uuid.UUID(message["messageId"])


def test_stored_parts_drop_kind():
    parts = adapter.stored_parts([{"kind": "text", "text": "hi a@b.com"}, {"kind": "data", "data": {"x": 1}}])
    assert parts == [{"text": "hi [email]"}, {"data": {"x": 1}}]


def test_history_length_validation():
    assert adapter.parse_history_length({}) is None
    assert adapter.parse_history_length({"historyLength": 3}) == 3
    for bad in (-1, "3", True):
        with pytest.raises(adapter.RpcError):
            adapter.parse_history_length({"historyLength": bad})


def test_cursor_roundtrip():
    when, lead_id = datetime(2026, 5, 1, 12, 0, tzinfo=UTC), uuid.uuid4()
    assert adapter.decode_cursor(adapter.encode_cursor(when, lead_id)) == (when, lead_id)
    with pytest.raises(api_keys.ApiError):
        adapter.decode_cursor("garbage!!")


def test_recommended_variant():
    drafts = [
        SimpleNamespace(variant="B", meta={"quality_passed": True}),
        SimpleNamespace(variant="A", meta={"quality_passed": False}),
    ]
    assert adapter.recommended_variant(drafts) == "B"
    assert adapter.recommended_variant([SimpleNamespace(variant="A", meta={"quality_passed": False})]) == "A"
    assert adapter.recommended_variant([]) is None


def test_agent_card_shape(monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", "https://proscout.example.com/")
    card = agent_card()
    for field in ("name", "description", "supportedInterfaces", "version", "capabilities",
                  "defaultInputModes", "defaultOutputModes", "skills"):
        assert field in card
    assert "url" not in card and "protocolVersion" not in card and "preferredTransport" not in card
    assert card["supportedInterfaces"] == [
        {"url": "https://proscout.example.com/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
    ]
    assert card["provider"] == {"organization": "Proscout", "url": "https://proscout.example.com"}
    scheme = card["securitySchemes"]["proscoutApiKey"]["httpAuthSecurityScheme"]
    assert scheme["scheme"] == "Bearer"
    assert card["securityRequirements"] == [{"schemes": {"proscoutApiKey": {"list": ["a2a:invoke"]}}}]
    skill = card["skills"][0]
    assert {"id", "name", "description", "tags"} <= set(skill) and skill["tags"]
    assert "Nothing is ever sent" in skill["description"]
