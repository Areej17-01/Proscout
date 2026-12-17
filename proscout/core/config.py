from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Proscout"
    environment: str = "development"
    debug: bool = True
    api_prefix: str = "/api/v1"

    anthropic_api_key: str | None = None
    openai_api_key: str | None = None

    clerk_publishable_key: str | None = None
    next_public_clerk_publishable_key: str | None = None
    vite_clerk_publishable_key: str | None = None
    clerk_secret_key: str | None = None

    redis_url: str = "redis://localhost:6379/0"
    pinecone_api_key: str | None = None
    pinecone_index_name: str = "proscout-memory"
    qdrant_url: str | None = None
    qdrant_api_key: str | None = None
    qdrant_path: str | None = None
    qdrant_collection: str = "proscout-memory"
    database_url: str = "postgresql+psycopg://proscout:proscout@localhost:5432/proscout"
    neon_db_url: str | None = None

    hubspot_access_token: str | None = None
    gmail_credentials_path: str | None = None
    outlook_client_id: str | None = None
    outlook_client_secret: str | None = None

    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_whatsapp_number: str | None = None

    apollo_api_key: str | None = None
    clearbit_api_key: str | None = None
    hunter_api_key: str | None = None
    builtwith_api_key: str | None = None

    notion_api_key: str | None = None
    notion_loss_reports_db_id: str | None = None
    notion_playbooks_db_id: str | None = None
    slack_bot_token: str | None = None
    slack_pipeline_channel_id: str | None = None

    calendly_api_key: str | None = None
    fireflies_api_key: str | None = None

    newsapi_key: str | None = None
    linkedin_jobs_api_key: str | None = None
    zapier_webhook_secret: str | None = None

    langsmith_api_key: str | None = None
    langchain_tracing_v2: bool = True
    langchain_project: str = "proscout"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("debug", mode="before")
    @classmethod
    def parse_debug(cls, value: object) -> object:
        if isinstance(value, str) and value.lower() in {"release", "production", "prod"}:
            return False
        return value

    @model_validator(mode="after")
    def apply_neon_database_url(self) -> "Settings":
        default_database_url = "postgresql+psycopg://proscout:proscout@localhost:5432/proscout"
        if self.neon_db_url and self.database_url == default_database_url:
            self.database_url = self.neon_db_url
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
