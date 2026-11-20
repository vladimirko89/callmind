"""Index billing history by usage creation time.

Revision ID: 20261120_18
Revises: 20261119_17
"""
from alembic import op


revision = '20261120_18'
down_revision = '20261119_17'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('CREATE INDEX IF NOT EXISTS ix_transcription_usage_created_at ON transcription_usage (created_at)')


def downgrade():
    op.execute('DROP INDEX IF EXISTS ix_transcription_usage_created_at')
