"""create tasks table

Revision ID: c3f9a1d7e204
Revises: a8c4e1b2d903
Create Date: 2026-12-23 16:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3f9a1d7e204'
down_revision: Union[str, Sequence[str], None] = 'a8c4e1b2d903'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'tasks',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column(
            'status',
            sa.Enum(
                'PENDING',
                'PROCESSING',
                'COMPLETED',
                'FAILED',
                name='task_status_enum',
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column('progress', sa.Integer(), server_default='0', nullable=False),
        sa.Column('file_ext', sa.String(length=8), nullable=False),
        sa.Column('file_size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('total_entities', sa.Integer(), server_default='0', nullable=False),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint('progress >= 0 AND progress <= 100', name='ck_tasks_progress_range'),
        sa.CheckConstraint('file_size_bytes >= 0', name='ck_tasks_file_size_non_negative'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_tasks_status'), 'tasks', ['status'], unique=False)
    op.create_index(op.f('ix_tasks_created_at'), 'tasks', ['created_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_tasks_created_at'), table_name='tasks')
    op.drop_index(op.f('ix_tasks_status'), table_name='tasks')
    op.drop_table('tasks')
