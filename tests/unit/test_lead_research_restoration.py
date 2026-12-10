from types import SimpleNamespace

import httpx
import pytest

from agents import lead_researcher as researcher
from main import app


class FakeClient:
    def __init__(self, response, calls):
        self.response = response
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.response

    async def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.response


@pytest.mark.asyncio
async def test_apollo_uses_get_with_key_header_and_continues_on_422(monkeypatch):
    monkeypatch.setenv("APOLLO_API_KEY", "test-key")
    calls = []
    response = httpx.Response(422, json={"error": "not found"})
    monkeypatch.setattr(researcher.httpx, "AsyncClient", lambda **_: FakeClient(response, calls))

    company, used, _ = await researcher.enrich_company_with_apollo("replit.com")

    assert not used
    assert company["name"] is None
    assert calls == [
        (
            "GET",
            researcher.APOLLO_ORG_ENRICH_URL,
            {
                "params": {"domain": "replit.com"},
                "headers": {"X-Api-Key": "test-key", "accept": "application/json"},
            },
        )
    ]


@pytest.mark.asyncio
async def test_prospeo_returns_one_preferred_verified_domain_contact(monkeypatch):
    monkeypatch.setenv("PROSPEO_API_KEY", "test-key")
    calls = []
    response = httpx.Response(
        200,
        json={
            "results": [
                {"full_name": "Marketing Lead", "job_title": "VP Marketing", "person_id": "1"},
                {"full_name": "Chief Executive", "job_title": "CEO", "person_id": "2"},
                {"full_name": "Other Chief", "job_title": "CEO", "person_id": "3"},
            ]
        },
    )
    monkeypatch.setattr(researcher.httpx, "AsyncClient", lambda **_: FakeClient(response, calls))
    enriched_ids = []

    async def enrich(contact, domain):
        enriched_ids.append(contact["prospeo_person_id"])
        email = "outside@example.com" if contact["prospeo_person_id"] == "2" else "lead@replit.com"
        return {**contact, "email": email, "email_status": "VERIFIED"}, 1

    monkeypatch.setattr(researcher, "enrich_person_with_prospeo", enrich)

    contact, used, credits = await researcher.find_contact_with_prospeo("replit.com")

    assert used
    assert credits == 3
    assert enriched_ids == ["2", "3"]
    assert contact == {
        "name": "Other Chief",
        "title": "CEO",
        "email": "lead@replit.com",
        "linkedin": None,
        "verification_status": "VERIFIED",
    }
    assert len(calls) == 1
    assert calls[0][0] == "POST"


def test_profile_uses_live_facts_and_single_contact_only():
    lead = SimpleNamespace(company_name="replit.com", industry=None, company_size=None, country=None)
    apollo = researcher.empty_apollo_data()
    apollo.update({"name": "Replit", "industry": "Software", "technologies": ["Python"]})
    ai = {
        "company_name": "Invented Inc",
        "funding_stage": "Series Z",
        "tech_stack": ["ImaginaryTool"],
        "pain_signals": ["Possible hiring pressure"],
        "business_model": "B2B",
        "data_confidence": {"pain_signals": "inferred"},
    }
    contact = {
        "name": "A Buyer",
        "title": "CEO",
        "email": "buyer@replit.com",
        "linkedin": None,
        "verification_status": "VERIFIED",
    }

    profile = researcher.build_profile(
        lead, "replit.com", apollo, {}, {}, ai, contact, ["apollo", "prospeo", "ai"], 1, 1, 0
    )

    assert profile["company_name"] == "Replit"
    assert profile["funding_stage"] is None
    assert profile["tech_stack"] == ["Python"]
    assert profile["primary_contact"] == contact
    assert "additional_contacts" not in profile
    assert "contacts_found" not in profile
    assert profile["data_confidence"]["pain_signals"] == "inferred"


def test_contact_selection_routes_are_absent():
    paths = {route.path for route in app.routes}
    assert "/api/v1/leads/{lead_id}/research" in paths
    assert "/api/v1/leads/{lead_id}/persona" in paths
    assert "/api/v1/leads/{lead_id}/agent-runs" in paths
    assert "/api/v1/leads/{lead_id}/contacts" not in paths
    assert "/api/v1/leads/{lead_id}/contacts/select" not in paths
