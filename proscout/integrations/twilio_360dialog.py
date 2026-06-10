from proscout.integrations.base import IntegrationClient


class Dialog360Client(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("360dialog", api_key)

    async def send_message(self, to: str, body: str) -> str:
        self.require_configured()
        raise NotImplementedError("360dialog sending is not implemented yet")

