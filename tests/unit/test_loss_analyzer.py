"""The Lost Deal Analyzer may only report what the recorded data supports."""

import pytest

from agents.loss_analyzer import REASONS, validate_report
from services.loss_facts import stall_stage, title_bucket

FACTS = {
    "replied": False, "reply_intent": None, "contact_relevance": "ideal", "persona_overall_fit": 8,
    "bounced": False, "complained": False, "send_failed": False, "unsubscribed": False,
    "emails_sent": 2, "days_active": 3,
}
FACT = {"id": "S1", "type": "fact", "ref": "activity", "text": "2 emails sent"}


def answer(**changes):
    return {
        "primary_reason": "no_engagement", "confidence": "high", "summary": "From the model",
        "evidence": [{"claim": "Nobody replied", "source_ids": ["S1"]}], **changes,
    }


def reply(objection=None, intent="objection", text="Some reply"):
    return {"id": "S1", "type": "reply", "ref": "r", "text": text, "intent": intent, "objection_type": objection}


@pytest.mark.parametrize("reason", [r for r in REASONS if r not in ("no_engagement", "unknown")])
def test_silent_lead_never_gets_an_unproven_reason(reason):
    report, _ = validate_report(answer(primary_reason=reason), FACTS, [FACT])
    assert (report["primary_reason"], report["confidence"]) == ("no_engagement", "low")
    assert report["summary"] != "From the model"
    assert report["validation_notes"]


@pytest.mark.parametrize(
    ("objection", "reason"), [("price", "budget"), ("timing", "timing"), ("competitor", "competitor"), ("need", "no_need")]
)
def test_reply_reason_needs_a_reply_that_says_so(objection, reason):
    facts = {**FACTS, "replied": True, "reply_intent": "objection"}
    assert validate_report(answer(primary_reason=reason), facts, [reply(objection)])[0]["primary_reason"] == reason
    assert validate_report(answer(primary_reason=reason), facts, [reply()])[0]["primary_reason"] == "unknown"


def test_quoted_reason_needs_real_words_from_the_reply():
    facts = {**FACTS, "replied": True, "reply_intent": "other"}
    source = reply(intent="other", text="This is not relevant to us.")
    for quote, expected in (("not relevant to us", "message_relevance"), ("your email was irrelevant", "unknown")):
        quotes = [{"reason": "message_relevance", "source_id": "S1", "quote": quote}]
        report, _ = validate_report(answer(primary_reason="message_relevance", reason_quotes=quotes), facts, [source])
        assert report["primary_reason"] == expected


def test_claims_without_a_real_source_are_dropped():
    report, dropped = validate_report(answer(evidence=[{"claim": "Invented", "source_ids": ["S9"]}]), FACTS, [FACT])
    assert (report["evidence"], dropped) == ([], 1)
    assert (report["primary_reason"], report["confidence"]) == ("unknown", "low")


def test_stage_and_title_rules():
    facts = {**FACTS, "clicks": 0, "opens": 0, "delivered": 0, "tracking_data": False}
    assert stall_stage(facts) == "no_tracking_data"
    assert stall_stage({**facts, "tracking_data": True, "delivered": 1}) == "delivered_no_open"
    assert stall_stage({**facts, "unsubscribed": True, "bounced": True}) == "unsubscribed"
    assert title_bucket("Vice President of Sales") == "vp"
    assert title_bucket("Product Owner") == "ic"
