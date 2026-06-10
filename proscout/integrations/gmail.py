from proscout.integrations.base import IntegrationClient


class GmailClient(IntegrationClient):
    def __init__(self, credentials_path: str | None = None) -> None:
        super().__init__("gmail", credentials_path)

    async def send_email(self, to: str, subject: str, body: str) -> str:
        self.require_configured()
        raise NotImplementedError("Gmail sending is not implemented yet")

