"""Durable queue for report classification."""
from alembic import op

revision='20260908_03'
down_revision='20260908_02'
branch_labels=None
depends_on=None

def upgrade():
    op.execute('''CREATE TABLE IF NOT EXISTS report_classification_jobs (
        id SERIAL PRIMARY KEY,
        call_id INTEGER NOT NULL UNIQUE REFERENCES calls(id),
        status VARCHAR(30) NOT NULL DEFAULT 'queued',
        attempts INTEGER NOT NULL DEFAULT 0,
        available_at TIMESTAMP NOT NULL DEFAULT NOW(),
        created_at TIMESTAMP NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
        last_error TEXT NOT NULL DEFAULT ''
    )''')
    op.execute('CREATE INDEX IF NOT EXISTS ix_report_classification_jobs_status ON report_classification_jobs(status)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_report_classification_jobs_available_at ON report_classification_jobs(available_at)')

def downgrade():
    op.execute('DROP TABLE IF EXISTS report_classification_jobs')
