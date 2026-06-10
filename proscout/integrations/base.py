from dataclasses import dataclass

from proscout.core.exceptions import IntegrationNotConfiguredError


@dataclass
class IntegrationClient:
    name: str
    api_key: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def require_configured(self) -> None:
        if not self.configured:
            raise IntegrationNotConfiguredError(f"{self.name} is not configured")

    async def healthcheck(self) -> dict[str, str | bool]:
        return {"name": self.name, "configured": self.configured}

