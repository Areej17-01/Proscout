"""add playbooks and campaign_playbooks

Revision ID: c9e4a7b1d352
Revises: 8b3f5d2a9c71
Create Date: 2026-12-13 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9e4a7b1d352'
down_revision: Union[str, Sequence[str], None] = '8b3f5d2a9c71'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create playbooks and campaign_playbooks only. The campaigns table is not touched."""
    op.create_table(
        'playbooks',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('source', sa.String(length=100), nullable=False),
        sa.Column('title', sa.String(length=500), nullable=True),
        sa.Column('url', sa.String(length=1000), nullable=True),
        sa.Column('content_text', sa.Text(), nullable=True),
        sa.Column('digest', sa.JSON(), nullable=True),
        sa.Column('content_hash', sa.String(length=64), nullable=True),
        sa.Column('source_edited_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_synced_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('truncated', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('char_count', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'source', name='uq_playbook_user_source'),
    )
    op.create_table(
        'campaign_playbooks',
        sa.Column('campaign_id', sa.UUID(), nullable=False),
        sa.Column('playbook_id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['playbook_id'], ['playbooks.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('campaign_id'),
    )
    op.create_index('idx_campaign_playbook_playbook_id', 'campaign_playbooks', ['playbook_id'])


def downgrade() -> None:
    """Drop campaign_playbooks and playbooks."""
    op.drop_index('idx_campaign_playbook_playbook_id', table_name='campaign_playbooks')
    op.drop_table('campaign_playbooks')
    op.drop_table('playbooks')
