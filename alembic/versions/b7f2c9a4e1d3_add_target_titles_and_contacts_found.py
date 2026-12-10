"""Historical migration from the abandoned contact-ranking change.

Kept in the revision chain so databases already at this revision can upgrade.
The next revision removes these columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7f2c9a4e1d3"
down_revision: str | None = "6c8b1a3e7d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "campaigns",
        sa.Column("target_titles", sa.JSON(), server_default=sa.text("'[]'::json"), nullable=True),
    )
    op.add_column(
        "leads",
        sa.Column("contacts_found", sa.JSON(), server_default=sa.text("'[]'::json"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("leads", "contacts_found")
    op.drop_column("campaigns", "target_titles")
