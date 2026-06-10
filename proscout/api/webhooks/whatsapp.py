from typing import Any

from fastapi import APIRouter, status

router = APIRouter(prefix="/webhooks/whatsapp", tags=["webhooks"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def receive_whatsapp_webhook(payload: dict[str, Any]) -> dict[str, str]:
    return {"status": "accepted", "source": "whatsapp"}

