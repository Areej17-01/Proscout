from proscout.core.schemas import Channel
from proscout.orchestrator.channel_router import route_channel


def test_enterprise_cold_outreach_defaults_to_email() -> None:
    decision = route_channel(
        lead_profile={"firmographics": {"employee_count": 500, "region": "MENA"}},
        persona_profile={},
    )

    assert decision.primary_channel == Channel.email


def test_warm_lead_routes_to_whatsapp() -> None:
    decision = route_channel(
        lead_profile={"firmographics": {"employee_count": 500}},
        persona_profile={},
        campaign_settings={"relationship_state": "warm"},
    )

    assert decision.primary_channel == Channel.whatsapp

