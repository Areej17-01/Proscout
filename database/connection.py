import os
from collections.abc import AsyncGenerator
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

raw_database_url = os.getenv("DATABASE_URL") or os.getenv("NEON_DB_URL")
if not raw_database_url:
    raise RuntimeError("DATABASE_URL is not set")


def to_async_database_url(database_url: str) -> str:
    if database_url.startswith("postgresql+asyncpg://"):
        return normalize_asyncpg_query(database_url)
    if database_url.startswith("postgresql+psycopg://"):
        database_url = database_url.replace("postgresql+psycopg://", "postgresql+asyncpg://", 1)
        return normalize_asyncpg_query(database_url)
    if database_url.startswith("postgresql+psycopg2://"):
        database_url = database_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
        return normalize_asyncpg_query(database_url)
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return normalize_asyncpg_query(database_url)
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+asyncpg://", 1)
        return normalize_asyncpg_query(database_url)
    return database_url


def normalize_asyncpg_query(database_url: str) -> str:
    parts = urlsplit(database_url)
    if not parts.query:
        return database_url

    query_params = []
    ssl_mode = None
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "sslmode":
            ssl_mode = value
            continue
        if key == "channel_binding":
            continue
        query_params.append((key, value))

    if ssl_mode and not any(key == "ssl" for key, _ in query_params):
        query_params.append(("ssl", ssl_mode))

    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urlencode(query_params),
            parts.fragment,
        )
    )


DATABASE_URL = to_async_database_url(raw_database_url)

engine = create_async_engine(
    DATABASE_URL,
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

Base = declarative_base()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
