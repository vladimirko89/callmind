"""Indexes for Mango deduplication, queue repair and audio accounting."""
from alembic import op

revision='20261118_16'
down_revision='20261118_15'
branch_labels=None
depends_on=None


def upgrade():
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_recording_id_exact ON calls (recording_id)')
    op.execute("""CREATE INDEX IF NOT EXISTS ix_calls_reanalysis_candidate_started
        ON calls (started_at DESC, id DESC)
        WHERE (analysis_version<2 OR status IN ('error','queued','processing','reanalyzing'))
          AND status NOT IN ('quota_exhausted','storage_purged','analytics_expired','no_speech','operator_disabled')""")
    op.execute("""CREATE INDEX IF NOT EXISTS ix_calls_audio_size_present
        ON calls (audio_size_bytes) WHERE audio_path<>''""")


def downgrade():
    op.execute('DROP INDEX IF EXISTS ix_calls_audio_size_present')
    op.execute('DROP INDEX IF EXISTS ix_calls_reanalysis_candidate_started')
    op.execute('DROP INDEX IF EXISTS ix_calls_recording_id_exact')
