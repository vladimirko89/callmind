"""Phase-one indexes and persisted research aggregates for larger datasets."""
from alembic import op

revision='20261118_14'
down_revision='20261118_13'
branch_labels=None
depends_on=None


def upgrade():
    op.execute("ALTER TABLE research_reports ADD COLUMN IF NOT EXISTS analytics_json TEXT NOT NULL DEFAULT '{}'")
    op.execute("""CREATE INDEX IF NOT EXISTS ix_calls_ready_operator_started
        ON calls (operator_id, started_at DESC, id DESC)
        WHERE status='processed' AND analysis_progress=100 AND analysis_version>=2""")
    op.execute("""CREATE INDEX IF NOT EXISTS ix_calls_ready_started
        ON calls (started_at DESC, id DESC)
        WHERE status='processed' AND analysis_progress=100 AND analysis_version>=2""")
    op.execute("""CREATE INDEX IF NOT EXISTS ix_research_calls_report_status_started
        ON research_report_calls (research_report_id, status, source_started_at DESC, id DESC)""")


def downgrade():
    op.execute('DROP INDEX IF EXISTS ix_research_calls_report_status_started')
    op.execute('DROP INDEX IF EXISTS ix_calls_ready_started')
    op.execute('DROP INDEX IF EXISTS ix_calls_ready_operator_started')
    op.execute('ALTER TABLE research_reports DROP COLUMN IF EXISTS analytics_json')
