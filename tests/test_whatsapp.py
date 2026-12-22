"""Pure-function tests for WhatsApp (Feature 22). No database, no network."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from agents.whatsapp_writer import scrub_phones, validate
from integrations.twilio_whatsapp import compute_signature, friendly_error, validate_signature
from services.whatsapp_events import JOIN_RE, apply_status
from services.whatsapp_service import WINDOW_CLOSED, _blockers, is_opt_out, mask_phone, normalize_phone, window_state

# The reference example used by Twilio's own request-validator tests.
TOKEN = "12345"
URL = "https://mycompany.com/myapp.php?foo=1&bar=2"
PARAMS = {"CallSid": "CA1234567890ABCDE", "Caller": "+14158675309", "Digits": "1234", "From": "+14158675309", "To": "+18005551212"}
EXPECTED = "RSOYDt4T1cUTdK1PDd93/VVr8B8="


def test_signature_matches_twilio_reference():
    assert compute_signature(TOKEN, URL, list(PARAMS.items())) == EXPECTED
    assert validate_signature(TOKEN, URL, PARAMS, EXPECTED)


def test_signature_rejects_tampering_and_missing():
    assert not validate_signature(TOKEN, URL, {**PARAMS, "Digits": "9999"}, EXPECTED)
    assert not validate_signature(TOKEN, URL + "&x=1", PARAMS, EXPECTED)
    assert not validate_signature("wrong", URL, PARAMS, EXPECTED)
    assert not validate_signature(TOKEN, URL, PARAMS, None)
    assert not validate_signature(TOKEN, URL, PARAMS, "")
    # Port is part of the signed URL for messaging webhooks.
    assert not validate_signature(TOKEN, URL.replace(".com/", ".com:443/"), PARAMS, EXPECTED)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("+92 300 123-4567", "+923001234567"),
        ("(+1) 415-555-0100", "+14155550100"),
        ("0044 20 7946 0958", "+442079460958"),
        ("whatsapp:+923001234567", "+923001234567"),
    ],
)
def test_normalize_phone_ok(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw", ["03001234567", "923001234567", "+0123456789", "+12", "+1234567890123456", "", None, "+92abc"])
def test_normalize_phone_rejects_without_guessing(raw):
    with pytest.raises(ValueError):
        normalize_phone(raw)


@pytest.mark.parametrize("body", ["STOP", " stop ", "Stop please", "UNSUBSCRIBE", "opt out", "OptOut", "quit", "End", "cancel my messages", "stopall"])
def test_opt_out_keywords(body):
    assert is_opt_out(body)


@pytest.mark.parametrize("body", ["", "Please don't stop", "stopping by tomorrow", "endless options", "can we talk?", "quitting time"])
def test_not_opt_out(body):
    assert not is_opt_out(body)


def test_window():
    now = datetime(2026, 12, 21, 12, tzinfo=UTC)
    assert window_state(None, now) == {"open": False, "expires_at": None, "seconds_left": 0}
    state = window_state(now - timedelta(hours=23), now)
    assert state["open"] and state["seconds_left"] == 3600
    assert not window_state(now - timedelta(hours=24), now)["open"]
    assert not window_state(now - timedelta(hours=25), now)["open"]


def test_friendly_errors():
    assert friendly_error(63016) == WINDOW_CLOSED
    assert "3 days" in friendly_error("63015")
    assert friendly_error(63003) == "This number is not on WhatsApp"
    assert friendly_error(21211) == "That phone number is not valid"
    assert friendly_error(20003) == "Twilio rejected your credentials"
    assert friendly_error(99999, "Something  odd") == "Something odd"
    assert friendly_error(None, None) == "Twilio could not send this message"


def test_join_regex():
    assert JOIN_RE.match("join silver-tiger")
    assert JOIN_RE.match("JOIN two words")
    assert not JOIN_RE.match("join us for lunch tomorrow")
    assert not JOIN_RE.match("please join")


def _msg(status="sent", delivered=None, opened=None):
    return SimpleNamespace(status=status, delivered_at=delivered, opened_at=opened, send_error=None)


def test_status_moves_forward_only():
    now = datetime.now(UTC)
    m = _msg()
    assert apply_status(m, "read", None, None, now)
    assert m.status == "opened" and m.delivered_at == now and m.opened_at == now
    assert not apply_status(m, "delivered", None, None, now)  # late delivered never moves back
    assert m.status == "opened"
    failed = _msg()
    assert apply_status(failed, "undelivered", "63016", None, now)
    assert failed.status == "failed" and failed.send_error == WINDOW_CLOSED
    assert not apply_status(failed, "read", None, None, now)  # failed is final
    assert failed.status == "failed"


def _contact(consent="opted_in", hours_ago=1, phone="+923001234567"):
    last = datetime.now(UTC) - timedelta(hours=hours_ago) if hours_ago is not None else None
    return SimpleNamespace(consent_status=consent, last_inbound_at=last, phone_e164=phone)


def test_blockers():
    config = {"account_sid": "AC", "auth_token": "t", "from_number": "whatsapp:+14155238886"}
    contact = _contact()
    window = window_state(contact.last_inbound_at)
    assert _blockers("dry_run", None, contact, window, 0, 20) == []
    assert _blockers("sandbox", None, contact, window, 0, 20)[0].startswith("Connect Twilio")
    assert "opted out" in _blockers("dry_run", None, _contact("opted_out"), window, 0, 20)[0]
    assert "Record the contact's consent" in _blockers("dry_run", None, _contact("none"), window, 0, 20)[0]
    closed = _contact(hours_ago=25)
    assert _blockers("dry_run", None, closed, window_state(closed.last_inbound_at), 0, 20) == [WINDOW_CLOSED]
    assert "Daily WhatsApp limit" in _blockers("dry_run", None, contact, window, 20, 20)[0]
    assert "sandbox number" in _blockers("live", config, contact, window, 0, 20)[0]
    assert _blockers("bogus", None, contact, window, 0, 20)[0].startswith("WHATSAPP_MODE")


def test_mask_and_scrub():
    assert mask_phone("+923001234567") == "***4567"
    assert scrub_phones("call me on +92 300 123 4567 tomorrow") == "call me on [number] tomorrow"
    assert scrub_phones("we have 250 reps and $1,200 budget in 2026") == "we have 250 reps and $1,200 budget in 2026"


def test_writer_validate():
    assert validate({"text": None, "rationale": "they said stop", "flags": ["no_reply_needed"]})["text"] is None
    assert validate({"text": "  ", "rationale": ""})["flags"] == ["no_reply_needed"]
    long = validate({"text": " ".join(["word"] * 70), "rationale": "r", "flags": ["hack"]})
    assert long["flags"] == ["over_word_limit"] and long["text"]
