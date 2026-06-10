from proscout.integrations.base import IntegrationClient


class SlackClient(IntegrationClient):
    def __init__(self, bot_token: str | None = None) -> None:
        super().__init__("slack", bot_token)

    async def post_message(self, channel_id: str, text: str) -> None:
        self.require_configured()
        raise NotImplementedError("Slack posting is not implemented yet")

