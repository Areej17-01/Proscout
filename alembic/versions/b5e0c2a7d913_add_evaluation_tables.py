"""Add evaluation tables (Feature 21). Additive only: five new tables, nothing existing is altered.

Revision ID: b5e0c2a7d913
Revises: a7d20e4c9b31
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from alembic import op

revision = "b5e0c2a7d913"
down_revision = "a7d20e4c9b31"
branch_labels = None
depends_on = None


def _id() -> sa.Column:
    return sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _user() -> sa.Column:
    return sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "eval_cases",
        _id(),
        _user(),
        sa.Column("suite", sa.String(30), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("source", sa.String(30), nullable=False, server_default="seed"),
        sa.Column("tags", sa.JSON(), nullable=True),
        sa.Column("input", sa.JSON(), nullable=False),
        sa.Column("expected", sa.JSON(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        _created(),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "suite", "name", name="uq_eval_case_user_suite_name"),
    )
    op.create_table(
        "eval_runs",
        _id(),
        _user(),
        sa.Column("suite", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("label", sa.String(120), nullable=True),
        sa.Column("baseline", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("metrics", sa.JSON(), nullable=True),
        sa.Column("progress_done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("n_cases", sa.Integer(), nullable=True),
        sa.Column("n_items", sa.Integer(), nullable=True),
        sa.Column("llm_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("error", sa.Text(), nullable=True),
        _created(),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("idx_eval_run_user_suite_created", "eval_runs", ["user_id", "suite", "created_at"])
    op.create_table(
        "eval_results",
        _id(),
        sa.Column("run_id", sa.UUID(), sa.ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("case_id", sa.UUID(), sa.ForeignKey("eval_cases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("item_key", sa.String(20), nullable=False),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("rule_results", sa.JSON(), nullable=True),
        sa.Column("judge", sa.JSON(), nullable=True),
        sa.Column("overall", sa.Float(), nullable=True),
        sa.Column("predicted", sa.JSON(), nullable=True),
        sa.Column("correct", sa.Boolean(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        _created(),
    )
    op.create_index("idx_eval_result_run_id", "eval_results", ["run_id"])
    op.create_table(
        "eval_human_ratings",
        _id(),
        _user(),
        sa.Column("result_id", sa.UUID(), sa.ForeignKey("eval_results.id", ondelete="CASCADE"), nullable=False),
        sa.Column("overall", sa.Integer(), nullable=False),
        sa.Column("would_send", sa.String(10), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        _created(),
        sa.UniqueConstraint("user_id", "result_id", name="uq_eval_rating_user_result"),
    )
    op.create_table(
        "writing_lessons",
        _id(),
        _user(),
        sa.Column("text", sa.String(160), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="suggested"),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("template_key", sa.String(60), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        _created(),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("idx_writing_lesson_user_status", "writing_lessons", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_writing_lesson_user_status", table_name="writing_lessons")
    op.drop_table("writing_lessons")
    op.drop_table("eval_human_ratings")
    op.drop_index("idx_eval_result_run_id", table_name="eval_results")
    op.drop_table("eval_results")
    op.drop_index("idx_eval_run_user_suite_created", table_name="eval_runs")
    op.drop_table("eval_runs")
    op.drop_table("eval_cases")
