from proscout.integrations.base import IntegrationClient


class WhatsAppClient(IntegrationClient):
    def __init__(self, auth_token: str | None = None) -> None:
        super().__init__("twilio_whatsapp", auth_token)

    async def send_message(self, to: str, body: str) -> str:
        self.require_configured()
        raise NotImplementedError("WhatsApp sending is not implemented yet")

