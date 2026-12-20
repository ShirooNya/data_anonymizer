"""create masking_events table

Revision ID: a8c4e1b2d903
Revises: fed5790f26e9
Create Date: 2026-12-17 17:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a8c4e1b2d903'
down_revision: Union[str, Sequence[str], None] = 'fed5790f26e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'masking_events',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('request_id', sa.String(length=64), nullable=True),
        sa.Column('operation_type', sa.String(length=16), nullable=False),
        sa.Column('batch_size', sa.Integer(), server_default='1', nullable=False),
        sa.Column('total_entities', sa.Integer(), server_default='0', nullable=False),
        sa.Column(
            'entity_counts',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column('cache_status', sa.String(length=16), nullable=False),
        sa.Column('rules_source', sa.String(length=16), nullable=False),
        sa.Column('rules_version', sa.String(length=64), nullable=False),
        sa.Column('processing_time_ms', sa.Float(), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_masking_events_created_at'),
        'masking_events',
        ['created_at'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_masking_events_created_at'), table_name='masking_events')
    op.drop_table('masking_events')
