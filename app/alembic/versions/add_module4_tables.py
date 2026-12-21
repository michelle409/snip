"""add module4 tables: notifications, notification_prefs, email_log, idempotency_keys; attempt column for reports

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = 'c3d4e5f6a7b8'
down_revision = 'b2c3d4e5f6a7'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'notifications',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('type', sa.String(), nullable=False),
        sa.Column('title', sa.String(), nullable=False),
        sa.Column('body', sa.Text(), nullable=True),
        sa.Column('link', sa.String(), nullable=True),
        sa.Column('read_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )

    op.create_table(
        'notification_prefs',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), primary_key=True),
        sa.Column('event_type', sa.String(), primary_key=True),
        sa.Column('in_app', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('email', sa.Boolean(), nullable=False, server_default='true'),
    )

    op.create_table(
        'email_log',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('event_id', sa.String(), nullable=False),
        sa.Column('to', sa.String(), nullable=False),
        sa.Column('template', sa.String(), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=True, server_default='1'),
        sa.Column('attempt', sa.Integer(), nullable=True, server_default='1'),
        sa.Column('last_response', sa.Text(), nullable=True),
        sa.Column('next_try_at', sa.DateTime(), nullable=True),
        sa.Column('status', sa.String(), nullable=True, server_default='queued'),
        sa.Column('sent_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )

    op.create_table(
        'idempotency_keys',
        sa.Column('key', sa.String(), primary_key=True),
        sa.Column('user_id', sa.Integer(), nullable=False, primary_key=True),
        sa.Column('endpoint', sa.String(), nullable=False, primary_key=True),
        sa.Column('response_body', JSONB(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )

    op.add_column('reports', sa.Column('attempt', sa.Integer(), nullable=True, server_default='1'))

    op.create_table(
        'event_log',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('event_id', sa.String(), nullable=False, unique=True),
        sa.Column('event_type', sa.String(), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=True),
        sa.Column('workspace_id', sa.Integer(), nullable=True),
        sa.Column('payload', JSONB(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table('event_log')
    op.drop_column('reports', 'attempt')
    op.drop_table('idempotency_keys')
    op.drop_table('email_log')
    op.drop_table('notification_prefs')
    op.drop_table('notifications')
