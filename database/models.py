from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UUID,
    UniqueConstraint,
    func,
    text,
)

from database.connection import Base


def uuid_primary_key() -> Column:
    return Column(UUID, primary_key=True, server_default=text("gen_random_uuid()"))


def created_at_column() -> Column:
    return Column(DateTime(timezone=True), nullable=False, server_default=func.now())


def updated_at_column() -> Column:
    return Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class User(Base):
    __tablename__ = "users"

    id = uuid_primary_key()
    clerk_id = Column(String(255), unique=True, index=True, nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=False)
    full_name = Column(String(255), nullable=True)
    created_at = created_at_column()
    updated_at = updated_at_column()


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (
        Index("idx_campaign_user_id", "user_id"),
        Index("idx_campaign_status", "status"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(50), nullable=False, default="draft")
    icp_description = Column(Text, nullable=True)
    created_at = created_at_column()
    updated_at = updated_at_column()


class Lead(Base):
    __tablename__ = "leads"
    __table_args__ = (
        Index("idx_lead_user_id", "user_id"),
        Index("idx_lead_campaign_id", "campaign_id"),
        Index("idx_lead_status", "status"),
        Index("idx_lead_email", "contact_email"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    campaign_id = Column(UUID, ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    company_name = Column(String(255), nullable=False)
    company_domain = Column(String(255), nullable=True)
    company_size = Column(String(100), nullable=True)
    industry = Column(String(255), nullable=True)
    country = Column(String(100), nullable=True)
    contact_name = Column(String(255), nullable=True)
    contact_title = Column(String(255), nullable=True)
    contact_email = Column(String(255), index=True, nullable=True)
    contact_linkedin = Column(String(500), nullable=True)
    status = Column(String(50), nullable=False, default="new")
    signal_type = Column(String(50), nullable=True)
    signal_strength = Column(String(50), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = created_at_column()
    updated_at = updated_at_column()


class LeadProfile(Base):
    __tablename__ = "lead_profiles"
    __table_args__ = (Index("idx_lead_profile_lead_id", "lead_id"),)

    id = uuid_primary_key()
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="CASCADE"), unique=True, nullable=False)
    raw_enrichment = Column(JSON, nullable=True)
    persona_profile = Column(JSON, nullable=True)
    tech_stack = Column(JSON, nullable=True)
    pain_signals = Column(JSON, nullable=True)
    cached_at = Column(DateTime(timezone=True), nullable=True)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index("idx_message_lead_id", "lead_id"),
        Index("idx_message_campaign_id", "campaign_id"),
        Index("idx_message_status", "status"),
        Index("idx_message_sequence_id", "sequence_id"),
    )

    id = uuid_primary_key()
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    # Matches migration 6c8b1a3e7d20 (nullable, SET NULL).
    campaign_id = Column(UUID, ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    channel = Column(String(50), nullable=False)
    direction = Column(String(50), nullable=False)
    subject = Column(String(500), nullable=True)
    body = Column(Text, nullable=False)
    status = Column(String(50), nullable=False, default="draft")
    sent_at = Column(DateTime(timezone=True), nullable=True)
    opened_at = Column(DateTime(timezone=True), nullable=True)
    replied_at = Column(DateTime(timezone=True), nullable=True)
    variant = Column(String(10), nullable=True)
    provider_message_id = Column(String(255), nullable=True)
    sent_to = Column(String(255), nullable=True)
    send_mode = Column(String(20), nullable=True)
    send_error = Column(Text, nullable=True)
    # Follow-up sequence (Feature 9). step 0 = initial email, 1..N = follow-ups.
    sequence_id = Column(
        UUID, ForeignKey("outreach_sequences.id", ondelete="SET NULL"), nullable=True
    )
    step = Column(Integer, nullable=False, default=0, server_default=text("0"))
    meta = Column(JSON, nullable=True)
    created_at = created_at_column()


class EmailSuppression(Base):
    __tablename__ = "email_suppressions"
    __table_args__ = (UniqueConstraint("user_id", "email", name="uq_email_suppression_user_email"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    email = Column(String(255), nullable=False)  # always stored lowercased
    reason = Column(String(50), nullable=False)  # unsubscribed | bounced | manual
    created_at = created_at_column()


class OutreachSequence(Base):
    __tablename__ = "outreach_sequences"
    __table_args__ = (
        Index("idx_outreach_seq_lead_id", "lead_id"),
        Index("idx_outreach_seq_campaign_id", "campaign_id"),
        Index("idx_outreach_seq_status", "status"),
        Index("idx_outreach_seq_next_action", "next_action_at"),
    )

    id = uuid_primary_key()
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    # Nullable: leads without a campaign can still run a follow-up sequence.
    campaign_id = Column(UUID, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=True)
    current_step = Column(Integer, nullable=False, default=0)
    # active | awaiting_approval | completed | stopped
    status = Column(String(50), nullable=False, default="active")
    next_action_at = Column(DateTime(timezone=True), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    # replied | meeting_booked | lost | unsubscribed | manual | finished
    stop_reason = Column(String(50), nullable=True)
    created_at = created_at_column()
    updated_at = updated_at_column()


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("idx_agent_run_user_id", "user_id"),
        Index("idx_agent_run_lead_id", "lead_id"),
        Index("idx_agent_run_status", "status"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="SET NULL"), nullable=True)
    agent_name = Column(String(100), nullable=False)
    status = Column(String(50), nullable=False, default="running")
    input = Column(JSON, nullable=True)
    output = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    tokens_used = Column(Integer, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    created_at = created_at_column()


class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (
        Index("idx_signal_user_id", "user_id"),
        Index("idx_signal_type", "signal_type"),
        Index("idx_signal_processed", "processed"),
        Index("idx_signal_detected_at", "detected_at"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    company_name = Column(String(255), nullable=False)
    company_domain = Column(String(255), nullable=True)
    signal_type = Column(String(50), nullable=False)
    signal_strength = Column(String(50), nullable=False)
    trigger_reason = Column(Text, nullable=False)
    raw_data = Column(JSON, nullable=True)
    processed = Column(Boolean, nullable=False, default=False)
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="SET NULL"), nullable=True)
    detected_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
