"""Tables of the evaluation framework. Kept here so database/models.py is not edited.

Schema lives in alembic/versions/b5e0c2a7d913_add_evaluation_tables.py.
"""

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UUID, UniqueConstraint

from database.connection import Base
from database.models import created_at_column, updated_at_column, uuid_primary_key

SUITES = ("writer", "reply_intent", "claim_guard")
LLM_SUITES = ("writer", "reply_intent")
CASE_SOURCES = ("seed", "lead_snapshot", "reply_log", "manual")
RUN_STATUSES = ("queued", "running", "completed", "failed", "canceled")
OPEN_RUN_STATUSES = ("queued", "running")
LESSON_KINDS = ("do", "dont", "tone")
LESSON_STATUSES = ("suggested", "approved", "rejected", "retired")


class EvalCase(Base):
    __tablename__ = "eval_cases"
    __table_args__ = (UniqueConstraint("user_id", "suite", "name", name="uq_eval_case_user_suite_name"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    suite = Column(String(30), nullable=False)
    name = Column(String(200), nullable=False)
    source = Column(String(30), nullable=False, default="seed")
    tags = Column(JSON, nullable=True)
    input = Column(JSON, nullable=False)
    expected = Column(JSON, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = created_at_column()
    updated_at = updated_at_column()


class EvalRun(Base):
    __tablename__ = "eval_runs"
    __table_args__ = (Index("idx_eval_run_user_suite_created", "user_id", "suite", "created_at"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    suite = Column(String(30), nullable=False)
    status = Column(String(20), nullable=False, default="queued")
    label = Column(String(120), nullable=True)
    baseline = Column(Boolean, nullable=False, default=False)
    config = Column(JSON, nullable=True)
    metrics = Column(JSON, nullable=True)
    progress_done = Column(Integer, nullable=False, default=0)
    progress_total = Column(Integer, nullable=False, default=0)
    n_cases = Column(Integer, nullable=True)
    n_items = Column(Integer, nullable=True)
    llm_calls = Column(Integer, nullable=False, default=0)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    error = Column(Text, nullable=True)
    created_at = created_at_column()
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class EvalResult(Base):
    __tablename__ = "eval_results"
    __table_args__ = (Index("idx_eval_result_run_id", "run_id"),)

    id = uuid_primary_key()
    run_id = Column(UUID, ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False)
    case_id = Column(UUID, ForeignKey("eval_cases.id", ondelete="SET NULL"), nullable=True)
    item_key = Column(String(20), nullable=False)
    output = Column(JSON, nullable=True)
    rule_results = Column(JSON, nullable=True)
    judge = Column(JSON, nullable=True)
    overall = Column(Float, nullable=True)
    predicted = Column(JSON, nullable=True)
    correct = Column(Boolean, nullable=True)
    error = Column(Text, nullable=True)
    created_at = created_at_column()


class EvalHumanRating(Base):
    __tablename__ = "eval_human_ratings"
    __table_args__ = (UniqueConstraint("user_id", "result_id", name="uq_eval_rating_user_result"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    result_id = Column(UUID, ForeignKey("eval_results.id", ondelete="CASCADE"), nullable=False)
    overall = Column(Integer, nullable=False)
    would_send = Column(String(10), nullable=False)
    notes = Column(Text, nullable=True)
    created_at = created_at_column()


class WritingLesson(Base):
    __tablename__ = "writing_lessons"
    __table_args__ = (Index("idx_writing_lesson_user_status", "user_id", "status"),)

    id = uuid_primary_key()
    user_id = Column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    text = Column(String(160), nullable=False)
    kind = Column(String(10), nullable=False)
    status = Column(String(20), nullable=False, default="suggested")
    source = Column(String(20), nullable=False)
    template_key = Column(String(60), nullable=True)
    evidence = Column(JSON, nullable=True)
    created_at = created_at_column()
    decided_at = Column(DateTime(timezone=True), nullable=True)
