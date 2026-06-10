from proscout.integrations.base import IntegrationClient


class HunterClient(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("hunter", api_key)

    async def verify_email(self, email: str) -> dict[str, str | bool]:
        self.require_configured()
        raise NotImplementedError("Hunter email verification is not implemented yet")

