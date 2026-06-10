from typing import Any

from proscout.integrations.base import IntegrationClient


class ZapierWebhookClient(IntegrationClient):
    def __init__(self, webhook_secret: str | None = None) -> None:
        super().__init__("zapier", webhook_secret)

    async def validate_payload(self, payload: dict[str, Any]) -> bool:
        self.require_configured()
        return bool(payload)

