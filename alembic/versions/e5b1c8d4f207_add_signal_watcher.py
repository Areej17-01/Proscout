"""signal watcher: extend signals, add signal_scans and campaign_signal_settings

Revision ID: e5b1c8d4f207
Revises: c9e4a7b1d352
Create Date: 2026-12-14 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e5b1c8d4f207'
down_revision: Union[str, Sequence[str], None] = 'c9e4a7b1d352'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Additive only: new nullable/defaulted columns on signals plus two new tables.
    No existing column is dropped or altered."""
    op.add_column('signals', sa.Column('campaign_id', sa.UUID(), nullable=True))
    op.create_foreign_key(
        'fk_signals_campaign_id', 'signals', 'campaigns', ['campaign_id'], ['id'], ondelete='SET NULL'
    )
    op.add_column(
        'signals', sa.Column('status', sa.String(length=20), server_default=sa.text("'new'"), nullable=False)
    )
    op.add_column('signals', sa.Column('fit_score', sa.Integer(), nullable=True))
    op.add_column('signals', sa.Column('fit_reason', sa.Text(), nullable=True))
    op.add_column('signals', sa.Column('evidence_url', sa.Text(), nullable=True))
    op.add_column('signals', sa.Column('evidence_quote', sa.Text(), nullable=True))
    op.add_column('signals', sa.Column('event_date', sa.Date(), nullable=True))
    op.create_index('idx_signal_user_status', 'signals', ['user_id', 'status'], unique=False)
    op.create_index('idx_signal_user_domain', 'signals', ['user_id', 'company_domain'], unique=False)

    op.create_table(
        'signal_scans',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('campaign_id', sa.UUID(), nullable=False),
        sa.Column('trigger', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('queries', sa.JSON(), nullable=True),
        sa.Column('results_count', sa.Integer(), nullable=True),
        sa.Column('candidates_count', sa.Integer(), nullable=True),
        sa.Column('created_count', sa.Integer(), nullable=True),
        sa.Column('dropped', sa.JSON(), nullable=True),
        sa.Column('credits_used', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_signal_scan_user_started', 'signal_scans', ['user_id', 'started_at'], unique=False)
    op.create_index('idx_signal_scan_campaign_started', 'signal_scans', ['campaign_id', 'started_at'], unique=False)

    op.create_table(
        'campaign_signal_settings',
        sa.Column('campaign_id', sa.UUID(), nullable=False),
        sa.Column('auto_scan', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('last_scan_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('campaign_id'),
    )


def downgrade() -> None:
    op.drop_table('campaign_signal_settings')
    op.drop_index('idx_signal_scan_campaign_started', table_name='signal_scans')
    op.drop_index('idx_signal_scan_user_started', table_name='signal_scans')
    op.drop_table('signal_scans')
    op.drop_index('idx_signal_user_domain', table_name='signals')
    op.drop_index('idx_signal_user_status', table_name='signals')
    for column in ('event_date', 'evidence_quote', 'evidence_url', 'fit_reason', 'fit_score', 'status'):
        op.drop_column('signals', column)
    op.drop_constraint('fk_signals_campaign_id', 'signals', type_='foreignkey')
    op.drop_column('signals', 'campaign_id')
