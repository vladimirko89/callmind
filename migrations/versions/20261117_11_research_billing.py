"""Add paid research orders and billing journal.

Revision ID: 20261117_11
Revises: 20261117_10
"""
from alembic import op
from sqlalchemy import inspect


revision='20261117_11'
down_revision='20261117_10'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    if bind.dialect.name=='postgresql':
        op.execute('''CREATE TABLE IF NOT EXISTS research_report_orders (
            id SERIAL PRIMARY KEY,
            idempotency_key VARCHAR(160) NOT NULL UNIQUE,
            request_hash VARCHAR(64) NOT NULL DEFAULT '',
            research_report_id INTEGER NULL UNIQUE REFERENCES research_reports(id) ON DELETE SET NULL,
            research_report_id_snapshot BIGINT NOT NULL DEFAULT 0,
            requested_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            requested_by_name VARCHAR(160) NOT NULL DEFAULT '',
            requested_by_email VARCHAR(180) NOT NULL DEFAULT '',
            requested_by_role VARCHAR(30) NOT NULL DEFAULT '',
            research_name_snapshot VARCHAR(160) NOT NULL,
            research_question_snapshot TEXT NOT NULL,
            status VARCHAR(40) NOT NULL DEFAULT 'discovery_queued',
            stage VARCHAR(240) NOT NULL DEFAULT 'В очереди на подготовку категорий',
            date_from DATE NOT NULL,
            date_to DATE NOT NULL,
            eligible_call_count INTEGER NOT NULL DEFAULT 0 CHECK (eligible_call_count>=0),
            eligible_seconds BIGINT NOT NULL DEFAULT 0 CHECK (eligible_seconds>=0),
            price_per_minute NUMERIC(12,6) NOT NULL DEFAULT 0.15 CHECK (price_per_minute>=0),
            reserved_amount NUMERIC(14,6) NOT NULL DEFAULT 0 CHECK (reserved_amount>=0),
            captured_amount NUMERIC(14,6) NOT NULL DEFAULT 0 CHECK (captured_amount>=0),
            refunded_amount NUMERIC(14,6) NOT NULL DEFAULT 0 CHECK (refunded_amount>=0),
            balance_before NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_after NUMERIC(14,6) NOT NULL DEFAULT 0,
            processed_count INTEGER NOT NULL DEFAULT 0 CHECK (processed_count>=0),
            relevant_count INTEGER NOT NULL DEFAULT 0 CHECK (relevant_count>=0),
            failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count>=0),
            error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            started_at TIMESTAMP WITHOUT TIME ZONE NULL,
            finished_at TIMESTAMP WITHOUT TIME ZONE NULL
        )''')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_orders_status_updated ON research_report_orders (status,updated_at,id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_orders_created_at ON research_report_orders (created_at)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_orders_requested_by ON research_report_orders (requested_by_user_id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_orders_report_snapshot ON research_report_orders (research_report_id_snapshot)')
        op.execute("INSERT INTO settings (key,value) VALUES ('research_report_price_per_minute','0.15') ON CONFLICT (key) DO NOTHING")
    else:
        bind.exec_driver_sql('''CREATE TABLE IF NOT EXISTS research_report_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key VARCHAR(160) NOT NULL UNIQUE,
            request_hash VARCHAR(64) NOT NULL DEFAULT '',
            research_report_id INTEGER NULL UNIQUE REFERENCES research_reports(id) ON DELETE SET NULL,
            research_report_id_snapshot BIGINT NOT NULL DEFAULT 0,
            requested_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            requested_by_name VARCHAR(160) NOT NULL DEFAULT '',
            requested_by_email VARCHAR(180) NOT NULL DEFAULT '',
            requested_by_role VARCHAR(30) NOT NULL DEFAULT '',
            research_name_snapshot VARCHAR(160) NOT NULL,
            research_question_snapshot TEXT NOT NULL,
            status VARCHAR(40) NOT NULL DEFAULT 'discovery_queued',
            stage VARCHAR(240) NOT NULL DEFAULT 'В очереди на подготовку категорий',
            date_from DATE NOT NULL, date_to DATE NOT NULL,
            eligible_call_count INTEGER NOT NULL DEFAULT 0,
            eligible_seconds BIGINT NOT NULL DEFAULT 0,
            price_per_minute NUMERIC(12,6) NOT NULL DEFAULT 0.15,
            reserved_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            captured_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            refunded_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_before NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_after NUMERIC(14,6) NOT NULL DEFAULT 0,
            processed_count INTEGER NOT NULL DEFAULT 0,
            relevant_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at DATETIME NULL, finished_at DATETIME NULL
        )''')
        for sql in (
            'CREATE INDEX IF NOT EXISTS ix_research_report_orders_status_updated ON research_report_orders (status,updated_at,id)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_orders_created_at ON research_report_orders (created_at)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_orders_requested_by ON research_report_orders (requested_by_user_id)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_orders_report_snapshot ON research_report_orders (research_report_id_snapshot)',
        ): bind.exec_driver_sql(sql)
        bind.exec_driver_sql("INSERT OR IGNORE INTO settings (key,value) VALUES ('research_report_price_per_minute','0.15')")


def downgrade():
    bind=op.get_bind(); inspector=inspect(bind)
    order_count=0; ledger_count=0
    if inspector.has_table('research_report_orders'):
        order_count=int(bind.exec_driver_sql('SELECT COUNT(*) FROM research_report_orders').scalar_one() or 0)
    if inspector.has_table('billing_transactions'):
        ledger_count=int(bind.exec_driver_sql("SELECT COUNT(*) FROM billing_transactions WHERE reference_type='research_report_order' OR kind LIKE 'research_report_%'").scalar_one() or 0)
    if order_count or ledger_count:
        raise RuntimeError('Downgrade 20261117_11 запрещён: существуют заказы или проводки платных исследований. Сначала архивируйте данные вручную.')
    op.execute('DROP TABLE IF EXISTS research_report_orders')
    op.execute("DELETE FROM settings WHERE key='research_report_price_per_minute'")
