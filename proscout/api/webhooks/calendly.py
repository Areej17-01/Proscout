from typing import Any

from fastapi import APIRouter, status

router = APIRouter(prefix="/webhooks/calendly", tags=["webhooks"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def receive_calendly_webhook(payload: dict[str, Any]) -> dict[str, str]:
    return {"status": "accepted", "source": "calendly"}

