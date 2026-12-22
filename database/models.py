from sqlalchemy import (
    Boolean,
    Column,
    Date,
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
    # Delivery tracking from Resend webhooks (Feature 17).
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    clicked_at = Column(DateTime(timezone=True), nullable=True)
    bounced_at = Column(DateTime(timezone=True), nullable=True)
    complained_at = Column(DateTime(timezone=True), nullable=True)
    bounce_type = Column(String(50), nullable=True)
    bounce_message = Column(Text, nullable=True)
    open_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    click_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    last_event_type = Column(String(50), nullable=True)
    last_event_at = Column(DateTime(timezone=True), nullable=True)


class WebhookEvent(Base):
    """One row per received provider webhook; the unique key makes retries idempotent."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_webhook_event_provider_event"),
        Index("idx_webhook_event_received", "received_at"),
    )

    id = uuid_primary_key()
    provider = Column(String(50), nullable=False)
    event_id = Column(String(255), nullable=False)  # svix-id
    type = Column(String(100), nullable=True)
    message_id = Column(UUID, ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    matched = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    received_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    processed_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(Text, nullable=True)
    summary = Column(JSON, nullable=True)


class MemoryItem(Base):
    """One thing to remember about a lead. Postgres is the source of truth; the vector store only indexes it."""

    __tablename__ = "memory_items"
    __table_args__ = (
        UniqueConstraint("source_message_id", "kind", name="uq_memory_item_source_kind"),
        Index("idx_memory_item_user_lead_occurred", "user_id", "lead_id", "occurred_at"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    campaign_id = Column(UUID, nullable=True)
    kind = Column(String(20), nullable=False)  # email_sent|reply|note|outcome
    direction = Column(String(20), nullable=False)  # outbound|inbound|internal
    channel = Column(String(50), nullable=True)
    step = Column(Integer, nullable=True)
    text = Column(Text, nullable=False)  # max 4000 chars, enforced in memory_service
    meta = Column(JSON, nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    source_message_id = Column(UUID, ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    indexed_at = Column(DateTime(timezone=True), nullable=True)
    index_error = Column(Text, nullable=True)
    created_at = created_at_column()


class LossReport(Base):
    """Why one lead was lost. lead_id is null for sample reports and after the lead is deleted."""

    __tablename__ = "loss_reports"
    __table_args__ = (
        UniqueConstraint("lead_id", name="uq_loss_report_lead"),
        Index("idx_loss_report_user_analyzed", "user_id", "analyzed_at"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="SET NULL"), nullable=True)
    campaign_id = Column(UUID, nullable=True)
    loss_type = Column(String(30), nullable=True)  # not_interested|unsubscribed|no_response|other
    stall_stage = Column(String(40), nullable=True)
    primary_reason = Column(String(40), nullable=True)
    confidence = Column(String(10), nullable=True)  # high|medium|low
    report = Column(JSON, nullable=True)
    facts = Column(JSON, nullable=True)  # categories and numbers only, never names or emails
    summary = Column(Text, nullable=True)
    status = Column(String(20), nullable=False)  # completed|failed
    error = Column(Text, nullable=True)
    sample = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    version = Column(Integer, nullable=False, default=1, server_default=text("1"))
    notion_page_url = Column(Text, nullable=True)
    created_at = created_at_column()
    analyzed_at = Column(DateTime(timezone=True), nullable=True)


class EmailSuppression(Base):
    __tablename__ = "email_suppressions"
    __table_args__ = (UniqueConstraint("user_id", "email", name="uq_email_suppression_user_email"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    email = Column(String(255), nullable=False)  # always stored lowercased
    reason = Column(String(50), nullable=False)  # unsubscribed | bounced | manual
    created_at = created_at_column()


class UserIntegration(Base):
    """Per-user connection settings for outside tools (Slack now; HubSpot and Notion later)."""

    __tablename__ = "user_integrations"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_user_integration_provider"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider = Column(String(50), nullable=False)  # slack | hubspot | notion
    config = Column(JSON, nullable=False, server_default=text("'{}'"))
    enabled = Column(Boolean, nullable=False, server_default=text("true"))
    created_at = created_at_column()
    updated_at = updated_at_column()


class CrmLink(Base):
    """Where a lead lives in the user's CRM (HubSpot record ids). One row per lead and provider."""

    __tablename__ = "crm_links"
    __table_args__ = (UniqueConstraint("lead_id", "provider", name="uq_crm_link_lead_provider"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    provider = Column(String(50), nullable=False)  # hubspot
    hub_id = Column(String(50), nullable=True)
    company_id = Column(String(50), nullable=True)
    contact_id = Column(String(50), nullable=True)
    deal_id = Column(String(50), nullable=True)
    synced_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)


class Playbook(Base):
    """A messaging playbook read from a Notion page (read-only copy plus an LLM digest)."""

    __tablename__ = "playbooks"
    __table_args__ = (UniqueConstraint("user_id", "source", name="uq_playbook_user_source"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    source = Column(String(100), nullable=False)  # Notion page id
    title = Column(String(500), nullable=True)
    url = Column(String(1000), nullable=True)
    content_text = Column(Text, nullable=True)
    digest = Column(JSON, nullable=True)
    content_hash = Column(String(64), nullable=True)
    source_edited_at = Column(DateTime(timezone=True), nullable=True)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    truncated = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    char_count = Column(Integer, nullable=True)
    created_at = created_at_column()


class CampaignPlaybook(Base):
    """Which playbook a campaign's writers follow (at most one per campaign)."""

    __tablename__ = "campaign_playbooks"
    __table_args__ = (Index("idx_campaign_playbook_playbook_id", "playbook_id"),)

    campaign_id = Column(UUID, ForeignKey("campaigns.id", ondelete="CASCADE"), primary_key=True)
    playbook_id = Column(UUID, ForeignKey("playbooks.id", ondelete="CASCADE"), nullable=False)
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
        Index("idx_signal_user_status", "user_id", "status"),
        Index("idx_signal_user_domain", "user_id", "company_domain"),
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
    # Signal Watcher (migration e5b1c8d4f207). Company-level data only.
    campaign_id = Column(UUID, ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(20), nullable=False, default="new", server_default=text("'new'"))  # new|approved|dismissed
    fit_score = Column(Integer, nullable=True)
    fit_reason = Column(Text, nullable=True)
    evidence_url = Column(Text, nullable=True)
    evidence_quote = Column(Text, nullable=True)
    event_date = Column(Date, nullable=True)


class SignalScan(Base):
    """One Signal Watcher run for a campaign (manual or auto). credits_used = Tavily searches."""

    __tablename__ = "signal_scans"
    __table_args__ = (
        Index("idx_signal_scan_user_started", "user_id", "started_at"),
        Index("idx_signal_scan_campaign_started", "campaign_id", "started_at"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    campaign_id = Column(UUID, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    trigger = Column(String(20), nullable=False)  # manual|auto
    status = Column(String(20), nullable=False)  # running|completed|failed
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)
    queries = Column(JSON, nullable=True)
    results_count = Column(Integer, nullable=True)
    candidates_count = Column(Integer, nullable=True)
    created_count = Column(Integer, nullable=True)
    dropped = Column(JSON, nullable=True)
    credits_used = Column(Integer, nullable=False, default=0, server_default=text("0"))
    error = Column(Text, nullable=True)


class CampaignSignalSettings(Base):
    __tablename__ = "campaign_signal_settings"

    campaign_id = Column(UUID, ForeignKey("campaigns.id", ondelete="CASCADE"), primary_key=True)
    auto_scan = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    last_scan_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now())


class PipelineRun(Base):
    """One orchestrated run (research -> contacts -> persona -> drafts) for a lead.
    Resume after a pause is a new run with parent_run_id set; no LangGraph checkpointer."""

    __tablename__ = "pipeline_runs"
    __table_args__ = (
        Index("idx_pipeline_run_user_created", "user_id", "created_at"),
        Index("idx_pipeline_run_lead_created", "lead_id", "created_at"),
    )

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    lead_id = Column(UUID, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    campaign_id = Column(UUID, nullable=True)
    parent_run_id = Column(UUID, nullable=True)
    trigger = Column(String(20), nullable=False)  # manual|signal|resume
    status = Column(String(20), nullable=False)  # queued|running|input-required|completed|failed|canceled
    start_at = Column(String(40), nullable=True)
    current_agent = Column(String(40), nullable=True)
    contact_confirmed = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    previous_lead_status = Column(String(50), nullable=True)
    steps = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    input_required = Column(JSON, nullable=True)
    summary = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    cancel_requested = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    created_at = created_at_column()
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class AgentMessage(Base):
    """A2A-shaped message between agents inside one pipeline run (context_id = run id)."""

    __tablename__ = "agent_messages"
    __table_args__ = (Index("idx_agent_message_run_created", "run_id", "created_at"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    run_id = Column(UUID, ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False)
    context_id = Column(String(64), nullable=False)
    task_id = Column(String(64), nullable=True)
    from_agent = Column(String(40), nullable=False)
    to_agent = Column(String(40), nullable=False)
    role = Column(String(10), nullable=False)  # user|agent
    kind = Column(String(20), nullable=False)  # task|result|handoff|error|input-required|summary
    state = Column(String(20), nullable=False)  # submitted|working|input-required|completed|failed|canceled|skipped
    parts = Column(JSON, nullable=False)
    # "metadata" is reserved on declarative models; the column keeps the A2A name.
    meta = Column("metadata", JSON, nullable=True)
    created_at = created_at_column()
