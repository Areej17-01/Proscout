"""add followup sequences

Additive only:
- messages: sequence_id (FK, SET NULL), step (default 0), meta (JSON)
- outreach_sequences: started_at (backfilled from created_at), stop_reason
- outreach_sequences.campaign_id: relaxed NOT NULL -> NULL (non-destructive) so
  leads without a campaign can still run a follow-up sequence.

Revision ID: 217841a9a747
Revises: dd2bb5124d2d
Create Date: 2026-12-10 15:43:16.245019

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '217841a9a747'
down_revision: Union[str, Sequence[str], None] = 'dd2bb5124d2d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('messages', sa.Column('sequence_id', sa.UUID(), nullable=True))
    op.add_column('messages', sa.Column('step', sa.Integer(), server_default=sa.text('0'), nullable=False))
    op.add_column('messages', sa.Column('meta', sa.JSON(), nullable=True))
    op.create_foreign_key(
        'fk_messages_sequence_id', 'messages', 'outreach_sequences',
        ['sequence_id'], ['id'], ondelete='SET NULL',
    )
    op.create_index('idx_message_sequence_id', 'messages', ['sequence_id'])

    op.add_column('outreach_sequences', sa.Column('started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('outreach_sequences', sa.Column('stop_reason', sa.String(length=50), nullable=True))
    op.execute("UPDATE outreach_sequences SET started_at = created_at WHERE started_at IS NULL")
    op.alter_column('outreach_sequences', 'campaign_id', existing_type=sa.UUID(), nullable=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column('outreach_sequences', 'campaign_id', existing_type=sa.UUID(), nullable=False)
    op.drop_column('outreach_sequences', 'stop_reason')
    op.drop_column('outreach_sequences', 'started_at')
    op.drop_index('idx_message_sequence_id', table_name='messages')
    op.drop_constraint('fk_messages_sequence_id', 'messages', type_='foreignkey')
    op.drop_column('messages', 'meta')
    op.drop_column('messages', 'step')
    op.drop_column('messages', 'sequence_id')
