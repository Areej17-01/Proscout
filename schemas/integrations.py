from pydantic import BaseModel, Field


class SlackEvents(BaseModel):
    email_sent: bool = True
    followup_ready: bool = True
    outcome: bool = True
    unsubscribed: bool = True
    send_problem: bool = True


class SlackEventsUpdate(BaseModel):
    email_sent: bool | None = None
    followup_ready: bool | None = None
    outcome: bool | None = None
    unsubscribed: bool | None = None
    send_problem: bool | None = None


class SlackIntegrationResponse(BaseModel):
    connected: bool
    webhook_masked: str | None = None
    events: SlackEvents = Field(default_factory=SlackEvents)
    via_oauth: bool = False  # connected with "Connect with Slack" (one-click sign-in)
    channel: str | None = None
    team_name: str | None = None


class SlackIntegrationUpdate(BaseModel):
    # Optional so the event checkboxes can be saved without re-sending the secret URL.
    webhook_url: str | None = Field(default=None, max_length=500)
    events: SlackEventsUpdate | None = None


class SlackTestResponse(BaseModel):
    ok: bool
    error: str | None = None
