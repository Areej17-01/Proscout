from typing import Any

from proscout.integrations.base import IntegrationClient


class HubSpotClient(IntegrationClient):
    def __init__(self, access_token: str | None = None) -> None:
        super().__init__("hubspot", access_token)

    async def upsert_contact(self, contact: dict[str, Any]) -> dict[str, Any]:
        self.require_configured()
        raise NotImplementedError("HubSpot contact upsert is not implemented yet")

