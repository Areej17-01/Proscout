"""Remove columns from the abandoned contact-ranking change.

Revision ID: c52e9a7d184f
Revises: b7f2c9a4e1d3
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c52e9a7d184f"
down_revision: str | None = "b7f2c9a4e1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {
        table: {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}
        for table in ("leads", "campaigns")
    }
    for column in (
        "contacts_found",
        "selected_contact_id",
        "contact_fit_score",
        "contact_title_relevance",
    ):
        if column in columns["leads"]:
            op.drop_column("leads", column)
    if "target_titles" in columns["campaigns"]:
        op.drop_column("campaigns", "target_titles")


def downgrade() -> None:
    op.add_column(
        "campaigns",
        sa.Column("target_titles", sa.JSON(), server_default=sa.text("'[]'::json"), nullable=True),
    )
    op.add_column(
        "leads",
        sa.Column("contacts_found", sa.JSON(), server_default=sa.text("'[]'::json"), nullable=True),
    )
