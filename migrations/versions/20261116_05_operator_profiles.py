"""Add durable per-operator cross-call profiles and their background queue."""
from alembic import op

revision='20261116_05'
down_revision='20260925_04'
branch_labels=None
depends_on=None


def upgrade():
    # app.main currently calls metadata.create_all before Alembic in the container
    # entrypoint, so every statement must remain safe when the tables already exist.
    op.execute('''CREATE TABLE IF NOT EXISTS operator_profiles (
        id SERIAL PRIMARY KEY,
        operator_id INTEGER NOT NULL REFERENCES operators(id),
        status VARCHAR(30) NOT NULL DEFAULT 'idle',
        requested_limit INTEGER NOT NULL DEFAULT 100,
        sample_size INTEGER NOT NULL DEFAULT 0,
        processed_batches INTEGER NOT NULL DEFAULT 0,
        total_batches INTEGER NOT NULL DEFAULT 0,
        last_call_id INTEGER NOT NULL DEFAULT 0,
        source_from TIMESTAMP NULL,
        source_to TIMESTAMP NULL,
        profile_json TEXT NOT NULL DEFAULT '{}',
        last_error TEXT NOT NULL DEFAULT '',
        generated_at TIMESTAMP NULL,
        created_at TIMESTAMP NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
        CONSTRAINT uq_operator_profiles_operator_id UNIQUE (operator_id)
    )''')
    op.execute('CREATE UNIQUE INDEX IF NOT EXISTS ix_operator_profiles_operator_id ON operator_profiles (operator_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_operator_profiles_status ON operator_profiles (status)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_operator_profiles_last_call_id ON operator_profiles (last_call_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_operator_profiles_updated_at ON operator_profiles (updated_at)')

    op.execute('''CREATE TABLE IF NOT EXISTS operator_profile_jobs (
        id SERIAL PRIMARY KEY,
        operator_id INTEGER NOT NULL REFERENCES operators(id),
        status VARCHAR(30) NOT NULL DEFAULT 'queued',
        requested_limit INTEGER NOT NULL DEFAULT 100,
        generation INTEGER NOT NULL DEFAULT 1,
        attempts INTEGER NOT NULL DEFAULT 0,
        reason VARCHAR(80) NOT NULL DEFAULT 'settings_saved',
        available_at TIMESTAMP NOT NULL DEFAULT NOW(),
        created_at TIMESTAMP NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
        last_error TEXT NOT NULL DEFAULT '',
        CONSTRAINT uq_operator_profile_jobs_operator_id UNIQUE (operator_id)
    )''')
    op.execute('CREATE UNIQUE INDEX IF NOT EXISTS ix_operator_profile_jobs_operator_id ON operator_profile_jobs (operator_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_operator_profile_jobs_status ON operator_profile_jobs (status)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_operator_profile_jobs_available_at ON operator_profile_jobs (available_at)')


def downgrade():
    op.drop_table('operator_profile_jobs')
    op.drop_table('operator_profiles')
