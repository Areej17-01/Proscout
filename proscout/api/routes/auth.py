from fastapi import APIRouter

from proscout.core.config import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/config")
async def clerk_config() -> dict[str, str | bool | None]:
    settings = get_settings()
    publishable_key = (
        settings.clerk_publishable_key
        or settings.next_public_clerk_publishable_key
        or settings.vite_clerk_publishable_key
    )

    return {
        "configured": bool(publishable_key),
        "publishable_key": publishable_key,
    }
