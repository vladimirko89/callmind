"""Durable priority queue for call analysis."""
from alembic import op

revision='20260908_02'
down_revision='20260903_01'
branch_labels=None
depends_on=None

def upgrade():
    op.execute('''CREATE TABLE IF NOT EXISTS analysis_jobs (
        id SERIAL PRIMARY KEY,
        call_id INTEGER NOT NULL UNIQUE REFERENCES calls(id),
        priority INTEGER NOT NULL DEFAULT 0,
        status VARCHAR(30) NOT NULL DEFAULT 'queued',
        attempts INTEGER NOT NULL DEFAULT 0,
        available_at TIMESTAMP NOT NULL DEFAULT NOW(),
        created_at TIMESTAMP NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
        last_error TEXT NOT NULL DEFAULT ''
    )''')
    op.execute('CREATE INDEX IF NOT EXISTS ix_analysis_jobs_priority ON analysis_jobs(priority)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_analysis_jobs_status ON analysis_jobs(status)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_analysis_jobs_available_at ON analysis_jobs(available_at)')

def downgrade():
    op.execute('DROP TABLE IF EXISTS analysis_jobs')
