from proscout.integrations.base import IntegrationClient


class OutlookClient(IntegrationClient):
    def __init__(self, client_secret: str | None = None) -> None:
        super().__init__("outlook", client_secret)

    async def send_email(self, to: str, subject: str, body: str) -> str:
        self.require_configured()
        raise NotImplementedError("Outlook sending is not implemented yet")

