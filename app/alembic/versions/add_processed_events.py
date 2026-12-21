"""add processed_events table for idempotent consumers

Revision ID: a1b2c3d4e5f6
Revises: 676c80fa94a5
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa

revision = 'a1b2c3d4e5f6'
down_revision = '676c80fa94a5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'processed_events',
        sa.Column('consumer', sa.String(), nullable=False),
        sa.Column('event_id', sa.String(), nullable=False),
        sa.Column('processed_at', sa.DateTime(), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint('consumer', 'event_id'),
    )


def downgrade():
    op.drop_table('processed_events')
