"""Add analytics indexes (Feature 20). Additive only: six indexes, no tables or columns.

Revision ID: a7d20e4c9b31
Revises: c69bf133616f
Create Date: 2026-12-20
"""

from alembic import op

revision = "a7d20e4c9b31"
down_revision = "c69bf133616f"
branch_labels = None
depends_on = None

INDEXES = (
    ("idx_message_user_sent", "messages", "user_id, sent_at"),
    ("idx_message_user_lead", "messages", "user_id, lead_id"),
    ("idx_agent_run_user_created", "agent_runs", "user_id, created_at"),
    ("idx_agent_run_user_agent_created", "agent_runs", "user_id, agent_name, created_at"),
    ("idx_lead_user_created", "leads", "user_id, created_at"),
    ("idx_signal_user_detected", "signals", "user_id, detected_at"),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({columns})")


def downgrade() -> None:
    for name, _table, _columns in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
