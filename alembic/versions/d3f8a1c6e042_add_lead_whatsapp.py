"""Add lead_whatsapp (Feature 22). Additive only: one new table, nothing existing is altered.

Revision ID: d3f8a1c6e042
Revises: b5e0c2a7d913
Create Date: 2026-12-21
"""

import sqlalchemy as sa
from alembic import op

revision = "d3f8a1c6e042"
down_revision = "b5e0c2a7d913"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lead_whatsapp",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lead_id", sa.UUID(), sa.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phone_e164", sa.String(20), nullable=False),
        sa.Column("consent_status", sa.String(20), nullable=False, server_default="none"),
        sa.Column("consent_source", sa.String(30), nullable=True),
        sa.Column("consent_note", sa.Text(), nullable=True),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opted_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_inbound_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("lead_id", name="uq_lead_whatsapp_lead"),
        sa.UniqueConstraint("user_id", "phone_e164", name="uq_lead_whatsapp_user_phone"),
    )


def downgrade() -> None:
    op.drop_table("lead_whatsapp")
