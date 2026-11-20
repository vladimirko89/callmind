"""Add prepaid per-second transcription billing."""
from alembic import op

revision='20261116_08'
down_revision='20261116_07'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    if bind.dialect.name=='postgresql':
        op.execute('ALTER TABLE transcription_usage ADD COLUMN IF NOT EXISTS within_limit_seconds INTEGER NOT NULL DEFAULT 0')
        op.execute('ALTER TABLE transcription_usage ADD COLUMN IF NOT EXISTS over_limit_seconds INTEGER NOT NULL DEFAULT 0')
        op.execute('ALTER TABLE transcription_usage ADD COLUMN IF NOT EXISTS price_within_limit NUMERIC(12,6) NOT NULL DEFAULT 0')
        op.execute('ALTER TABLE transcription_usage ADD COLUMN IF NOT EXISTS price_over_limit NUMERIC(12,6) NOT NULL DEFAULT 0')
        op.execute('ALTER TABLE transcription_usage ADD COLUMN IF NOT EXISTS charged_amount NUMERIC(14,6) NOT NULL DEFAULT 0')
        op.execute('ALTER TABLE transcription_usage ADD COLUMN IF NOT EXISTS balance_before NUMERIC(14,6) NOT NULL DEFAULT 0')
        op.execute('ALTER TABLE transcription_usage ADD COLUMN IF NOT EXISTS balance_after NUMERIC(14,6) NOT NULL DEFAULT 0')
        op.execute('''CREATE TABLE IF NOT EXISTS transcription_billing_accounts (
            id INTEGER PRIMARY KEY,
            balance NUMERIC(14,6) NOT NULL DEFAULT 0,
            price_within_limit NUMERIC(12,6) NOT NULL DEFAULT 0,
            price_over_limit NUMERIC(12,6) NOT NULL DEFAULT 0,
            period_start DATE NOT NULL,
            next_renewal_date DATE NOT NULL,
            renewal_day INTEGER NOT NULL DEFAULT 1,
            used_seconds BIGINT NOT NULL DEFAULT 0,
            configured BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )''')
        op.execute('''CREATE TABLE IF NOT EXISTS transcription_balance_adjustments (
            id SERIAL PRIMARY KEY,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            balance_before NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_after NUMERIC(14,6) NOT NULL DEFAULT 0,
            delta NUMERIC(14,6) NOT NULL DEFAULT 0,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )''')
        op.execute('CREATE INDEX IF NOT EXISTS ix_transcription_balance_adjustments_user_id ON transcription_balance_adjustments (user_id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_transcription_balance_adjustments_created_at ON transcription_balance_adjustments (created_at)')
        op.execute('''INSERT INTO transcription_billing_accounts
            (id,balance,price_within_limit,price_over_limit,period_start,next_renewal_date,renewal_day,used_seconds,configured,updated_at)
            SELECT 1,0,0,0,date_trunc('month',CURRENT_DATE)::date,
                   (date_trunc('month',CURRENT_DATE)+INTERVAL '1 month')::date,1,
                   COALESCE((SELECT SUM(seconds) FROM transcription_usage
                             WHERE period_start=date_trunc('month',CURRENT_DATE)::date
                               AND status IN ('reserved','consumed')),0),FALSE,NOW()
            ON CONFLICT (id) DO NOTHING''')
    else:
        existing={row[1] for row in bind.exec_driver_sql('PRAGMA table_info(transcription_usage)').fetchall()}
        additions={
            'within_limit_seconds':'INTEGER NOT NULL DEFAULT 0','over_limit_seconds':'INTEGER NOT NULL DEFAULT 0',
            'price_within_limit':'NUMERIC(12,6) NOT NULL DEFAULT 0','price_over_limit':'NUMERIC(12,6) NOT NULL DEFAULT 0',
            'charged_amount':'NUMERIC(14,6) NOT NULL DEFAULT 0','balance_before':'NUMERIC(14,6) NOT NULL DEFAULT 0',
            'balance_after':'NUMERIC(14,6) NOT NULL DEFAULT 0'}
        for column,ddl in additions.items():
            if column not in existing: bind.exec_driver_sql(f'ALTER TABLE transcription_usage ADD COLUMN {column} {ddl}')


def downgrade():
    bind=op.get_bind()
    op.execute('DROP TABLE IF EXISTS transcription_balance_adjustments')
    op.execute('DROP TABLE IF EXISTS transcription_billing_accounts')
    if bind.dialect.name=='postgresql':
        for column in ('balance_after','balance_before','charged_amount','price_over_limit','price_within_limit','over_limit_seconds','within_limit_seconds'):
            op.execute(f'ALTER TABLE transcription_usage DROP COLUMN IF EXISTS {column}')
