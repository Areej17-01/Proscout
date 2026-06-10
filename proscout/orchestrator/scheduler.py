from pydantic import BaseModel

from proscout.core.schemas import Channel


class FollowupStep(BaseModel):
    day: int
    channel: Channel
    condition: str
    action: str


DEFAULT_FOLLOWUP_SEQUENCE = [
    FollowupStep(day=0, channel=Channel.email, condition="start", action="send_variant_a"),
    FollowupStep(day=3, channel=Channel.email, condition="no_reply", action="send_variant_b"),
    FollowupStep(day=6, channel=Channel.whatsapp, condition="no_reply", action="send_check_in"),
    FollowupStep(day=10, channel=Channel.email, condition="no_reply", action="send_breakup"),
    FollowupStep(day=14, channel=Channel.email, condition="no_reply", action="mark_as_nurture"),
]

