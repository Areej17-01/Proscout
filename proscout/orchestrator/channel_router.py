from typing import Any

from proscout.core.schemas import Channel, ChannelDecision

WHATSAPP_FIRST_REGIONS = {"mena", "middle east", "south asia", "latin america", "latam"}
ENTERPRISE_EMPLOYEE_THRESHOLD = 250


def _company_size(lead_profile: dict[str, Any]) -> int | None:
    firmographics = lead_profile.get("firmographics", {})
    value = firmographics.get("employee_count") or firmographics.get("employees")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def route_channel(
    lead_profile: dict[str, Any],
    persona_profile: dict[str, Any],
    campaign_settings: dict[str, Any] | None = None,
) -> ChannelDecision:
    campaign_settings = campaign_settings or {}
    firmographics = lead_profile.get("firmographics", {})
    region = str(firmographics.get("region", "")).lower()
    relationship_state = str(campaign_settings.get("relationship_state", "cold")).lower()
    preferred_channel = persona_profile.get("preferred_channel")
    employees = _company_size(lead_profile)

    if relationship_state in {"warm", "active", "reply"}:
        return ChannelDecision(
            primary_channel=Channel.whatsapp,
            fallback_channel=Channel.email,
            rationale="Warm conversation state allows conversational WhatsApp follow-up.",
        )

    if employees is not None and employees >= ENTERPRISE_EMPLOYEE_THRESHOLD:
        return ChannelDecision(
            primary_channel=Channel.email,
            fallback_channel=None,
            rationale="Enterprise cold outreach should start with email.",
        )

    if region in WHATSAPP_FIRST_REGIONS:
        return ChannelDecision(
            primary_channel=Channel.whatsapp,
            fallback_channel=Channel.email,
            rationale="Region is configured as WhatsApp-first for outbound.",
        )

    if preferred_channel == Channel.whatsapp or preferred_channel == Channel.whatsapp.value:
        return ChannelDecision(
            primary_channel=Channel.whatsapp,
            fallback_channel=Channel.email,
            rationale="Persona profile indicates WhatsApp preference.",
        )

    return ChannelDecision(
        primary_channel=Channel.email,
        fallback_channel=Channel.whatsapp,
        rationale="Default cold outreach path starts with email.",
    )


class ChannelRouter:
    async def route(
        self,
        lead_profile: dict[str, Any],
        persona_profile: dict[str, Any],
        campaign_settings: dict[str, Any] | None = None,
    ) -> ChannelDecision:
        return route_channel(lead_profile, persona_profile, campaign_settings)

