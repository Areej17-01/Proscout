from typing import Any

from proscout.integrations.base import IntegrationClient


class FirefliesClient(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("fireflies", api_key)

    async def get_transcript(self, meeting_id: str) -> dict[str, Any]:
        self.require_configured()
        raise NotImplementedError("Fireflies transcript retrieval is not implemented yet")

