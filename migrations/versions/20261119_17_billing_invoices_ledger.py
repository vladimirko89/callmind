"""Add invoice snapshots and daily billing ledger metadata.

Revision ID: 20261119_17
Revises: 20261118_16
"""
from alembic import op
from sqlalchemy import inspect


revision = '20261119_17'
down_revision = '20261118_16'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        op.execute("ALTER TABLE billing_transactions ADD COLUMN IF NOT EXISTS category VARCHAR(50) NOT NULL DEFAULT ''")
        op.execute('ALTER TABLE billing_transactions ADD COLUMN IF NOT EXISTS effective_day DATE NULL')
        op.execute('ALTER TABLE billing_transactions ADD COLUMN IF NOT EXISTS created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL')
        op.execute("ALTER TABLE billing_transactions ADD COLUMN IF NOT EXISTS description VARCHAR(500) NOT NULL DEFAULT ''")
        op.execute('''CREATE TABLE IF NOT EXISTS billing_invoices (
            id SERIAL PRIMARY KEY,
            idempotency_key VARCHAR(160) NOT NULL UNIQUE,
            number VARCHAR(80) NOT NULL UNIQUE,
            amount NUMERIC(14,2) NOT NULL CHECK (amount>0),
            customer_json TEXT NOT NULL,
            created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            created_by_name VARCHAR(160) NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )''')
    else:
        existing = {row[1] for row in bind.exec_driver_sql('PRAGMA table_info(billing_transactions)').fetchall()}
        additions = {
            'category': "VARCHAR(50) NOT NULL DEFAULT ''",
            'effective_day': 'DATE NULL',
            'created_by_user_id': 'INTEGER NULL REFERENCES users(id)',
            'description': "VARCHAR(500) NOT NULL DEFAULT ''",
        }
        for column, ddl in additions.items():
            if column not in existing:
                bind.exec_driver_sql(f'ALTER TABLE billing_transactions ADD COLUMN {column} {ddl}')
        bind.exec_driver_sql('''CREATE TABLE IF NOT EXISTS billing_invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key VARCHAR(160) NOT NULL UNIQUE,
            number VARCHAR(80) NOT NULL UNIQUE,
            amount NUMERIC(14,2) NOT NULL,
            customer_json TEXT NOT NULL,
            created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            created_by_name VARCHAR(160) NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )''')
    for statement in (
        'CREATE INDEX IF NOT EXISTS ix_billing_transactions_category_day ON billing_transactions (category,effective_day,id)',
        'CREATE INDEX IF NOT EXISTS ix_billing_transactions_created_by ON billing_transactions (created_by_user_id)',
        'CREATE INDEX IF NOT EXISTS ix_billing_invoices_created_at ON billing_invoices (created_at)',
        'CREATE INDEX IF NOT EXISTS ix_billing_invoices_created_by ON billing_invoices (created_by_user_id)',
    ):
        op.execute(statement)


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    invoice_count = int(bind.exec_driver_sql('SELECT COUNT(*) FROM billing_invoices').scalar_one() or 0) if inspector.has_table('billing_invoices') else 0
    new_ledger_count = int(bind.exec_driver_sql("SELECT COUNT(*) FROM billing_transactions WHERE category<>'' OR kind IN ('manual_credit','admin_day_reversal')").scalar_one() or 0) if inspector.has_table('billing_transactions') else 0
    if invoice_count or new_ledger_count:
        raise RuntimeError('Downgrade 20261119_17 запрещён: существуют счета или новые финансовые проводки. Сначала архивируйте данные вручную.')
    op.execute('DROP TABLE IF EXISTS billing_invoices')
    for statement in (
        'DROP INDEX IF EXISTS ix_billing_transactions_category_day',
        'DROP INDEX IF EXISTS ix_billing_transactions_created_by',
    ):
        op.execute(statement)
    if bind.dialect.name == 'postgresql':
        for column in ('description', 'created_by_user_id', 'effective_day', 'category'):
            op.execute(f'ALTER TABLE billing_transactions DROP COLUMN IF EXISTS {column}')
    else:
        for column in ('description', 'created_by_user_id', 'effective_day', 'category'):
            bind.exec_driver_sql(f'ALTER TABLE billing_transactions DROP COLUMN {column}')
