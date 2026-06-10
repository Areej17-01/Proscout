from typing import Any

from proscout.integrations.base import IntegrationClient


class NotionClient(IntegrationClient):
    def __init__(self, api_key: str | None = None) -> None:
        super().__init__("notion", api_key)

    async def read_playbook(self, playbook_id: str) -> dict[str, Any]:
        self.require_configured()
        raise NotImplementedError("Notion playbook reads are not implemented yet")

