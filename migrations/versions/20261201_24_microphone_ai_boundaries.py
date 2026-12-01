"""Use a conservative AI boundary window for microphone conversations.

Revision ID: 20261201_24
Revises: 20261201_23
"""
from alembic import op
from sqlalchemy import text


revision='20261201_24'
down_revision='20261201_23'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    bind.execute(text("UPDATE settings SET value='300' WHERE key='microphone_conversation_gap_seconds' AND value='20'"))


def downgrade():
    # Keep an administrator's current value; this migration changes no schema.
    pass
