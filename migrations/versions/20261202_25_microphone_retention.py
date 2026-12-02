"""Add independent retention settings for microphone audio and transcripts.

Revision ID: 20261202_25
Revises: 20261201_24
"""
from alembic import op
from sqlalchemy import text


revision='20261202_25'
down_revision='20261201_24'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    bind.execute(text("INSERT INTO settings(key,value) SELECT 'microphone_audio_retention_days','30' WHERE NOT EXISTS (SELECT 1 FROM settings WHERE key='microphone_audio_retention_days')"))
    bind.execute(text("INSERT INTO settings(key,value) SELECT 'microphone_transcript_retention_days','365' WHERE NOT EXISTS (SELECT 1 FROM settings WHERE key='microphone_transcript_retention_days')"))


def downgrade():
    bind=op.get_bind()
    bind.execute(text("DELETE FROM settings WHERE key IN ('microphone_audio_retention_days','microphone_transcript_retention_days')"))
