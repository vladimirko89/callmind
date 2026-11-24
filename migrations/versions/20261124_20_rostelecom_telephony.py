"""Add durable webhook queue for telephony providers.

Revision ID: 20261124_20
Revises: 20261120_19
"""
from alembic import op
import sqlalchemy as sa


revision='20261124_20'
down_revision='20261120_19'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table(
        'telephony_webhook_events',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('dedup_key',sa.String(length=64),nullable=False,unique=True),
        sa.Column('provider',sa.String(length=30),nullable=False),
        sa.Column('external_id',sa.String(length=255),nullable=False),
        sa.Column('event_type',sa.String(length=80),nullable=False),
        sa.Column('event_at',sa.DateTime(),nullable=False),
        sa.Column('payload_json',sa.Text(),nullable=False,server_default='{}'),
        sa.Column('received_at',sa.DateTime(),nullable=False,server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('status',sa.String(length=30),nullable=False,server_default='pending'),
        sa.Column('attempts',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('available_at',sa.DateTime(),nullable=False,server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('last_error',sa.String(length=500),nullable=False,server_default=''),
    )
    op.create_index('ix_telephony_webhook_events_provider','telephony_webhook_events',['provider'])
    op.create_index('ix_telephony_webhook_events_external_id','telephony_webhook_events',['external_id'])
    op.create_index('ix_telephony_webhook_events_received_at','telephony_webhook_events',['received_at'])
    op.create_index('ix_telephony_webhook_events_status','telephony_webhook_events',['status'])
    op.create_index('ix_telephony_webhook_events_available_at','telephony_webhook_events',['available_at'])
    op.execute("""CREATE INDEX IF NOT EXISTS ix_telephony_webhook_events_done_received
        ON telephony_webhook_events (received_at, id) WHERE status='done'""")


def downgrade():
    op.drop_table('telephony_webhook_events')
