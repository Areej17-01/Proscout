from typing import Any, NotRequired, TypedDict


class PipelineState(TypedDict):
    trace_id: str
    company: str
    campaign_id: NotRequired[str]
    signal: NotRequired[dict[str, Any]]
    lead_profile: NotRequired[dict[str, Any]]
    persona_profile: NotRequired[dict[str, Any]]
    channel_decision: NotRequired[dict[str, Any]]
    message_variants: NotRequired[dict[str, Any]]
    send_receipt: NotRequired[dict[str, Any]]
    errors: NotRequired[list[str]]

