from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agents.message_writer import write_email_variants
from agents.outreach_executor import (
    SENT_STATUSES,
    OutreachError,
    email_status,
    send_email_message,
)
from api.leads import get_current_user
from database.connection import get_db
from database.models import EmailSuppression, Lead, Message, User
from schemas.messages import (
    EmailStatusResponse,
    MessageListItem,
    MessageListResponse,
    MessageResponse,
    MessageSendResponse,
    MessageUpdate,
    SuppressionResponse,
)

lead_messages_router = APIRouter(prefix="/api/v1/leads", tags=["messages"])
messages_router = APIRouter(prefix="/api/v1/messages", tags=["messages"])
email_router = APIRouter(prefix="/api/v1/email", tags=["email"])
suppressions_router = APIRouter(prefix="/api/v1/suppressions", tags=["email"])


async def get_owned_message(db: AsyncSession, user_id: UUID, message_id: UUID) -> Message:
    message = await db.scalar(
        select(Message).where(Message.id == message_id, Message.user_id == user_id)
    )
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    return message


def ensure_not_sent(message: Message) -> None:
    if message.status in SENT_STATUSES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already sent")
    if message.status == "cancelled":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This draft was cancelled")


# ------------------------------------------------------------------ lead messages


@lead_messages_router.get("/{lead_id}/messages", response_model=list[MessageResponse])
async def list_lead_messages(
    lead_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Message]:
    if await db.scalar(select(Lead.id).where(Lead.id == lead_id, Lead.user_id == user.id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    result = await db.execute(
        select(Message)
        .where(Message.lead_id == lead_id, Message.user_id == user.id)
        .order_by(Message.created_at.desc(), Message.variant)
    )
    return list(result.scalars().all())


@lead_messages_router.post("/{lead_id}/messages/generate", response_model=list[MessageResponse])
async def generate_lead_messages(
    lead_id: UUID,
    user: User = Depends(get_current_user),
) -> list[Message]:
    try:
        return await write_email_variants(str(lead_id), str(user.id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        code = status.HTTP_429_TOO_MANY_REQUESTS if "rate limit" in str(exc) else status.HTTP_503_SERVICE_UNAVAILABLE
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Message writing failed: {exc}",
        ) from exc


# ----------------------------------------------------------------------- messages


@messages_router.get("", response_model=MessageListResponse)
async def list_messages(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageListResponse:
    total = await db.scalar(select(func.count(Message.id)).where(Message.user_id == user.id))
    result = await db.execute(
        select(Message, Lead.company_name, Lead.contact_name, Lead.contact_email)
        .join(Lead, Lead.id == Message.lead_id)
        .where(Message.user_id == user.id)
        .order_by(func.coalesce(Message.sent_at, Message.created_at).desc())
        .limit(limit)
        .offset(offset)
    )
    items = [
        MessageListItem(
            **MessageResponse.model_validate(message).model_dump(),
            company_name=company_name,
            contact_name=contact_name,
            contact_email=contact_email,
        )
        for message, company_name, contact_name, contact_email in result.all()
    ]
    return MessageListResponse(items=items, total=total or 0)


@messages_router.post("/{message_id}/select", response_model=MessageResponse)
async def select_message(
    message_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    message = await get_owned_message(db, user.id, message_id)
    ensure_not_sent(message)
    if int(message.step or 0) != 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Follow-up drafts are approved with /approve, not /select",
        )
    # Only one approved initial variant per lead + channel; other APPROVED
    # step-0 variants go back to draft. Sent messages and follow-ups are never touched.
    await db.execute(
        update(Message)
        .where(
            Message.lead_id == message.lead_id,
            Message.user_id == user.id,
            Message.channel == message.channel,
            Message.status == "approved",
            Message.step == 0,
            Message.id != message.id,
        )
        .values(status="draft")
    )
    message.status = "approved"
    await db.commit()
    await db.refresh(message)
    return message


@messages_router.patch("/{message_id}", response_model=MessageResponse)
async def update_message(
    message_id: UUID,
    payload: MessageUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    message = await get_owned_message(db, user.id, message_id)
    ensure_not_sent(message)
    values = payload.model_dump(exclude_unset=True)
    if "subject" in values:
        message.subject = (values["subject"] or "").strip() or None
    if values.get("body"):
        message.body = values["body"].strip()
    await db.commit()
    await db.refresh(message)
    return message


@messages_router.delete("/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(
    message_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    message = await get_owned_message(db, user.id, message_id)
    ensure_not_sent(message)
    if int(message.step or 0) >= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Follow-up drafts can't be deleted; use Skip instead",
        )
    await db.delete(message)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@messages_router.post("/{message_id}/send", response_model=MessageSendResponse)
async def send_message(
    message_id: UUID,
    user: User = Depends(get_current_user),
) -> MessageSendResponse:
    try:
        result = await send_email_message(message_id, user.id)
    except OutreachError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return MessageSendResponse(
        **{**result, "message": MessageResponse.model_validate(result["message"])}
    )


# -------------------------------------------------------------------- email status


@email_router.get("/status", response_model=EmailStatusResponse, response_model_by_alias=True)
async def get_email_status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EmailStatusResponse:
    return EmailStatusResponse.model_validate(await email_status(db, user.id))


# -------------------------------------------------------------------- suppressions


@suppressions_router.get("", response_model=list[SuppressionResponse])
async def list_suppressions(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[EmailSuppression]:
    result = await db.execute(
        select(EmailSuppression)
        .where(EmailSuppression.user_id == user.id)
        .order_by(EmailSuppression.created_at.desc())
    )
    return list(result.scalars().all())


@suppressions_router.delete("/{suppression_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_suppression(
    suppression_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    suppression = await db.scalar(
        select(EmailSuppression).where(
            EmailSuppression.id == suppression_id, EmailSuppression.user_id == user.id
        )
    )
    if suppression is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Suppression not found")
    await db.delete(suppression)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
