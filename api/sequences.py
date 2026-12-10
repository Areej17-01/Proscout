"""Follow-up sequence API (Feature 9). Nothing here sends email: approving a
follow-up only marks it approved; the user still sends it via /messages/{id}/send."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.followup_writer import FollowupError, subject_max_chars, word_limit_for, write_followup
from api.leads import get_current_user
from database.connection import get_db
from database.models import Campaign, Lead, Message, OutreachSequence, User
from schemas.messages import MessageResponse
from schemas.sequences import (
    FollowupQueueItem,
    LeadSequenceResponse,
    MakeDueResponse,
    OutcomeRequest,
    SequenceConfigResponse,
    SequenceResponse,
)
from services import sequence_service as seq
from workers.scheduler import process_due_sequences

lead_sequence_router = APIRouter(prefix="/api/v1/leads", tags=["sequences"])
followups_router = APIRouter(prefix="/api/v1/followups", tags=["sequences"])
sequences_router = APIRouter(prefix="/api/v1/sequences", tags=["sequences"])
followup_messages_router = APIRouter(prefix="/api/v1/messages", tags=["sequences"])


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


async def _owned_lead(db: AsyncSession, user: User, lead_id: UUID, lock: bool = False) -> Lead:
    query = select(Lead).where(Lead.id == lead_id, Lead.user_id == user.id)
    lead = await db.scalar(query.with_for_update() if lock else query)
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    return lead


async def _owned_sequence(db: AsyncSession, user: User, sequence_id: UUID) -> OutreachSequence:
    sequence = await db.scalar(
        select(OutreachSequence)
        .join(Lead, Lead.id == OutreachSequence.lead_id)
        .where(OutreachSequence.id == sequence_id, Lead.user_id == user.id)
        .with_for_update(of=OutreachSequence)
    )
    if sequence is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sequence not found")
    return sequence


async def _owned_followup(db: AsyncSession, user: User, message_id: UUID) -> Message:
    message = await db.scalar(
        select(Message).where(Message.id == message_id, Message.user_id == user.id).with_for_update()
    )
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    if int(message.step or 0) < 1:
        raise _conflict("Not a follow-up draft")
    return message


async def _sequence_payload(db: AsyncSession, sequence: OutreachSequence | None) -> LeadSequenceResponse:
    if sequence is None:
        return LeadSequenceResponse(sequence=None, steps=[])
    return LeadSequenceResponse(
        sequence=SequenceResponse.model_validate(sequence),
        steps=await seq.build_timeline(db, sequence),
    )


# ----------------------------------------------------------------------- lead level


@lead_sequence_router.get("/{lead_id}/sequence", response_model=LeadSequenceResponse)
async def get_lead_sequence(
    lead_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> LeadSequenceResponse:
    await _owned_lead(db, user, lead_id)
    return await _sequence_payload(db, await seq.latest_sequence_for_lead(db, lead_id))


@lead_sequence_router.post("/{lead_id}/outcome", response_model=LeadSequenceResponse)
async def record_lead_outcome(
    lead_id: UUID,
    payload: OutcomeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LeadSequenceResponse:
    lead = await _owned_lead(db, user, lead_id, lock=True)
    await seq.record_outcome(db, lead, payload.outcome)
    await db.commit()
    return await _sequence_payload(db, await seq.latest_sequence_for_lead(db, lead_id))


# ------------------------------------------------------------------------ queue


@followups_router.get("", response_model=list[FollowupQueueItem])
async def list_followups(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[FollowupQueueItem]:
    days = seq.schedule_days()
    total = len(days)
    rows = (
        await db.execute(
            select(Message, OutreachSequence, Lead, Campaign.name)
            .join(OutreachSequence, OutreachSequence.id == Message.sequence_id)
            .join(Lead, Lead.id == Message.lead_id)
            .outerjoin(Campaign, Campaign.id == OutreachSequence.campaign_id)
            .where(
                Message.user_id == user.id,
                Message.step >= 1,
                Message.status.in_(seq.PENDING_MESSAGE_STATUSES),
                OutreachSequence.status == "awaiting_approval",
            )
            .order_by(Message.created_at)
        )
    ).all()
    items = []
    for message, sequence, lead, campaign_name in rows:
        meta = message.meta if isinstance(message.meta, dict) else {}
        items.append(
            FollowupQueueItem(
                message_id=message.id,
                lead_id=lead.id,
                sequence_id=sequence.id,
                company_name=lead.company_name,
                contact_name=lead.contact_name,
                contact_email=lead.contact_email,
                campaign_name=campaign_name,
                step=message.step,
                steps_total=total,
                label=seq.step_label(message.step, total),
                status=message.status,
                subject=message.subject,
                body=message.body,
                quality_passed=meta.get("quality_passed"),
                quality_issues=meta.get("quality_issues") or [],
                quality_reviewed_by_llm=meta.get("quality_reviewed_by_llm"),
                word_limit=word_limit_for(message.step, total),
                subject_max_chars=subject_max_chars(),
                angle_used=meta.get("angle_used"),
                why_this_works=meta.get("why_this_works"),
                due_since=seq.step_due_at(sequence, message.step, days) or message.created_at,
            )
        )
    return items


# --------------------------------------------------------------- follow-up actions


@followup_messages_router.post("/{message_id}/approve", response_model=MessageResponse)
async def approve_followup(
    message_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Message:
    message = await _owned_followup(db, user, message_id)
    if message.status not in seq.PENDING_MESSAGE_STATUSES:
        raise _conflict("Only a pending follow-up draft can be approved")
    message.status = "approved"  # touches no other message
    await db.commit()
    await db.refresh(message)
    return message


@followup_messages_router.post("/{message_id}/skip", response_model=LeadSequenceResponse)
async def skip_followup(
    message_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> LeadSequenceResponse:
    message = await _owned_followup(db, user, message_id)
    try:
        sequence = await seq.skip_step(db, message)
    except ValueError as exc:
        raise _conflict(str(exc)) from exc
    await db.commit()
    return await _sequence_payload(db, sequence)


@followup_messages_router.post("/{message_id}/regenerate-followup", response_model=MessageResponse)
async def regenerate_followup(
    message_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Message:
    message = await _owned_followup(db, user, message_id)
    if message.status not in seq.PENDING_MESSAGE_STATUSES or message.sequence_id is None:
        raise _conflict("Only a pending follow-up draft can be regenerated")
    lead_id, sequence_id, step, user_id = message.lead_id, message.sequence_id, int(message.step), user.id
    await db.rollback()  # don't hold the row lock during the LLM call
    try:
        return await write_followup(lead_id, user_id, sequence_id, step, replace_message_id=message_id)
    except FollowupError as exc:
        text = str(exc)
        code = status.HTTP_429_TOO_MANY_REQUESTS if "rate limit" in text else status.HTTP_503_SERVICE_UNAVAILABLE
        if "changed" in text or "no longer" in text or "not the next step" in text or "Sequence is" in text:
            code = status.HTTP_409_CONFLICT
        raise HTTPException(status_code=code, detail=text) from exc


# ---------------------------------------------------------------------- sequences


@sequences_router.get("/config", response_model=SequenceConfigResponse)
async def sequence_config(user: User = Depends(get_current_user)) -> SequenceConfigResponse:
    return SequenceConfigResponse(
        enabled=seq.scheduler_enabled(),
        schedule_days=seq.schedule_days(),
        dev_mode=seq.dev_mode(),
        interval_seconds=seq.scheduler_interval_seconds(),
    )


@sequences_router.post("/{sequence_id}/stop", response_model=LeadSequenceResponse)
async def stop_sequence(
    sequence_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> LeadSequenceResponse:
    sequence = await _owned_sequence(db, user, sequence_id)
    if sequence.status not in seq.OPEN_STATUSES:
        raise _conflict(f"Sequence is already {sequence.status}")
    await seq.stop_sequence(db, sequence, "manual")
    await db.commit()
    return await _sequence_payload(db, sequence)


@sequences_router.post("/{sequence_id}/make-due", response_model=MakeDueResponse)
async def make_sequence_due(
    sequence_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> MakeDueResponse:
    if not seq.dev_mode():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    sequence = await _owned_sequence(db, user, sequence_id)
    if sequence.status not in seq.OPEN_STATUSES:
        raise _conflict(f"Sequence is {sequence.status}")
    sequence.status = "active"
    sequence.next_action_at = datetime.now(UTC)
    await db.commit()
    counts: dict[str, Any] = await process_due_sequences(db)
    sequence = await db.get(OutreachSequence, sequence_id, populate_existing=True)
    payload = await _sequence_payload(db, sequence)
    return MakeDueResponse(counts=counts, sequence=payload.sequence, steps=payload.steps)
