"""allow nullable message campaign

Revision ID: 6c8b1a3e7d20
Revises: d437cb0734a9
Create Date: 2026-06-15 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "6c8b1a3e7d20"
down_revision: str | None = "d437cb0734a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "messages",
        "campaign_id",
        existing_type=sa.UUID(),
        nullable=True,
    )
    op.drop_constraint("messages_campaign_id_fkey", "messages", type_="foreignkey")
    op.create_foreign_key(
        "messages_campaign_id_fkey",
        "messages",
        "campaigns",
        ["campaign_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("messages_campaign_id_fkey", "messages", type_="foreignkey")
    op.create_foreign_key(
        "messages_campaign_id_fkey",
        "messages",
        "campaigns",
        ["campaign_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.alter_column(
        "messages",
        "campaign_id",
        existing_type=sa.UUID(),
        nullable=False,
    )
