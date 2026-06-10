from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.connection import get_db
from database.models import Lead, Message, Signal

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/summary")
async def analytics_summary(db: AsyncSession = Depends(get_db)) -> dict[str, int | float | None]:
    signals_detected = await db.scalar(select(func.count()).select_from(Signal))
    leads_enriched = await db.scalar(select(func.count()).select_from(Lead))
    messages_sent = await db.scalar(
        select(func.count())
        .select_from(Message)
        .where(Message.status.in_(["sent", "delivered", "opened", "clicked", "replied"]))
    )
    replied = await db.scalar(
        select(func.count())
        .select_from(Message)
        .where((Message.status == "replied") | (Message.replied_at.is_not(None)))
    )
    reply_rate = (replied / messages_sent) if messages_sent else None

    return {
        "signals_detected": signals_detected or 0,
        "leads_enriched": leads_enriched or 0,
        "messages_sent": messages_sent or 0,
        "reply_rate": reply_rate,
    }
