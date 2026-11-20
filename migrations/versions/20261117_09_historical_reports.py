"""Add paid durable historical reports."""
from alembic import op
from sqlalchemy import inspect

revision='20261117_09'
down_revision='20261116_08'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    if bind.dialect.name=='postgresql':
        op.execute("ALTER TABLE reports ADD COLUMN IF NOT EXISTS report_type VARCHAR(30) NOT NULL DEFAULT 'live'")
        op.execute('ALTER TABLE reports ADD COLUMN IF NOT EXISTS monitor_new_calls BOOLEAN NOT NULL DEFAULT TRUE')
        op.execute('ALTER TABLE reports ADD COLUMN IF NOT EXISTS created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL')
        op.execute('ALTER TABLE reports ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()')
        op.execute("UPDATE reports SET report_type='live', monitor_new_calls=TRUE WHERE report_type IS NULL")
        op.execute('CREATE INDEX IF NOT EXISTS ix_reports_report_type ON reports (report_type)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_reports_monitor_new_calls ON reports (monitor_new_calls)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_reports_created_at ON reports (created_at)')

        op.execute('''DELETE FROM report_calls a USING report_calls b
                      WHERE a.id>b.id AND a.report_id=b.report_id AND a.call_id=b.call_id''')
        op.execute('CREATE UNIQUE INDEX IF NOT EXISTS uq_report_calls_report_call ON report_calls (report_id,call_id)')

        op.execute('''CREATE TABLE IF NOT EXISTS historical_report_orders (
            id SERIAL PRIMARY KEY,
            idempotency_key VARCHAR(80) NOT NULL UNIQUE,
            request_hash VARCHAR(64) NOT NULL DEFAULT '',
            report_id INTEGER NULL REFERENCES reports(id) ON DELETE SET NULL,
            requested_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            requested_by_name VARCHAR(160) NOT NULL DEFAULT '',
            requested_by_email VARCHAR(180) NOT NULL DEFAULT '',
            requested_by_role VARCHAR(30) NOT NULL DEFAULT '',
            report_name_snapshot VARCHAR(160) NOT NULL,
            report_description_snapshot TEXT NOT NULL,
            status VARCHAR(30) NOT NULL DEFAULT 'queued',
            date_from DATE NOT NULL,
            date_to DATE NOT NULL,
            from_utc TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            to_utc TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            cutoff_call_id BIGINT NOT NULL DEFAULT 0,
            continue_new_calls BOOLEAN NOT NULL DEFAULT FALSE,
            eligible_call_count INTEGER NOT NULL DEFAULT 0,
            eligible_seconds BIGINT NOT NULL DEFAULT 0,
            price_per_minute NUMERIC(12,6) NOT NULL DEFAULT 0.15,
            reserved_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            captured_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            refunded_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_before NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_after NUMERIC(14,6) NOT NULL DEFAULT 0,
            processed_count INTEGER NOT NULL DEFAULT 0,
            matched_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            stage VARCHAR(200) NOT NULL DEFAULT 'В очереди',
            error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            started_at TIMESTAMP WITHOUT TIME ZONE NULL,
            finished_at TIMESTAMP WITHOUT TIME ZONE NULL
        )''')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_status_created ON historical_report_orders (status,created_at)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_lease ON historical_report_orders (status,updated_at,id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_report_id ON historical_report_orders (report_id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_user_id ON historical_report_orders (requested_by_user_id)')
        op.execute("CREATE INDEX IF NOT EXISTS ix_historical_report_orders_active ON historical_report_orders (created_at) WHERE status IN ('queued','processing')")

        op.execute('''CREATE TABLE IF NOT EXISTS historical_report_order_calls (
            id SERIAL PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES historical_report_orders(id) ON DELETE CASCADE,
            call_id INTEGER NULL REFERENCES calls(id) ON DELETE SET NULL,
            source_call_id INTEGER NOT NULL,
            source_started_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK (duration_seconds>=0),
            status VARCHAR(30) NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            available_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            matched BOOLEAN NULL,
            reason TEXT NOT NULL DEFAULT '',
            last_error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            finished_at TIMESTAMP WITHOUT TIME ZONE NULL,
            CONSTRAINT uq_historical_report_order_call UNIQUE (order_id,source_call_id)
        )''')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_order_status ON historical_report_order_calls (order_id,status,id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_queue ON historical_report_order_calls (status,available_at,id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_lease ON historical_report_order_calls (status,updated_at,order_id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_call_id ON historical_report_order_calls (call_id)')

        op.execute('''CREATE TABLE IF NOT EXISTS billing_transactions (
            id SERIAL PRIMARY KEY,
            account_id INTEGER NOT NULL DEFAULT 1 REFERENCES transcription_billing_accounts(id) ON DELETE RESTRICT,
            idempotency_key VARCHAR(160) NOT NULL UNIQUE,
            kind VARCHAR(50) NOT NULL,
            reference_type VARCHAR(50) NOT NULL,
            reference_id BIGINT NOT NULL,
            amount_delta NUMERIC(14,6) NOT NULL,
            balance_before NUMERIC(14,6) NOT NULL,
            balance_after NUMERIC(14,6) NOT NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )''')
        op.execute('CREATE INDEX IF NOT EXISTS ix_billing_transactions_reference ON billing_transactions (reference_type,reference_id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_billing_transactions_created_at ON billing_transactions (created_at)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_billing_transactions_kind ON billing_transactions (kind)')
    else:
        existing={row[1] for row in bind.exec_driver_sql('PRAGMA table_info(reports)').fetchall()}
        additions={'report_type':"VARCHAR(30) NOT NULL DEFAULT 'live'",'monitor_new_calls':'BOOLEAN NOT NULL DEFAULT 1',
                   'created_by_user_id':'INTEGER REFERENCES users(id)','created_at':'DATETIME'}
        for column,ddl in additions.items():
            if column not in existing: bind.exec_driver_sql(f'ALTER TABLE reports ADD COLUMN {column} {ddl}')
        bind.exec_driver_sql("UPDATE reports SET report_type='live' WHERE report_type IS NULL OR report_type=''")
        bind.exec_driver_sql('UPDATE reports SET monitor_new_calls=1 WHERE monitor_new_calls IS NULL')
        bind.exec_driver_sql('UPDATE reports SET created_at=CURRENT_TIMESTAMP WHERE created_at IS NULL')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_reports_report_type ON reports (report_type)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_reports_monitor_new_calls ON reports (monitor_new_calls)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_reports_created_at ON reports (created_at)')

        bind.exec_driver_sql('''DELETE FROM report_calls
                                WHERE id NOT IN (
                                  SELECT MIN(id) FROM report_calls GROUP BY report_id,call_id
                                )''')
        bind.exec_driver_sql('CREATE UNIQUE INDEX IF NOT EXISTS uq_report_calls_report_call ON report_calls (report_id,call_id)')

        bind.exec_driver_sql('''CREATE TABLE IF NOT EXISTS historical_report_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key VARCHAR(80) NOT NULL UNIQUE,
            request_hash VARCHAR(64) NOT NULL DEFAULT '',
            report_id INTEGER NULL REFERENCES reports(id) ON DELETE SET NULL,
            requested_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            requested_by_name VARCHAR(160) NOT NULL DEFAULT '',
            requested_by_email VARCHAR(180) NOT NULL DEFAULT '',
            requested_by_role VARCHAR(30) NOT NULL DEFAULT '',
            report_name_snapshot VARCHAR(160) NOT NULL,
            report_description_snapshot TEXT NOT NULL,
            status VARCHAR(30) NOT NULL DEFAULT 'queued',
            date_from DATE NOT NULL,
            date_to DATE NOT NULL,
            from_utc DATETIME NOT NULL,
            to_utc DATETIME NOT NULL,
            cutoff_call_id BIGINT NOT NULL DEFAULT 0,
            continue_new_calls BOOLEAN NOT NULL DEFAULT 0,
            eligible_call_count INTEGER NOT NULL DEFAULT 0,
            eligible_seconds BIGINT NOT NULL DEFAULT 0,
            price_per_minute NUMERIC(12,6) NOT NULL DEFAULT 0.15,
            reserved_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            captured_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            refunded_amount NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_before NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_after NUMERIC(14,6) NOT NULL DEFAULT 0,
            processed_count INTEGER NOT NULL DEFAULT 0,
            matched_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            stage VARCHAR(200) NOT NULL DEFAULT 'В очереди',
            error TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at DATETIME NULL,
            finished_at DATETIME NULL
        )''')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_status_created ON historical_report_orders (status,created_at)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_lease ON historical_report_orders (status,updated_at,id)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_report_id ON historical_report_orders (report_id)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_orders_user_id ON historical_report_orders (requested_by_user_id)')
        bind.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_historical_report_orders_active ON historical_report_orders (created_at) WHERE status IN ('queued','processing')")

        bind.exec_driver_sql('''CREATE TABLE IF NOT EXISTS historical_report_order_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES historical_report_orders(id) ON DELETE CASCADE,
            call_id INTEGER NULL REFERENCES calls(id) ON DELETE SET NULL,
            source_call_id INTEGER NOT NULL,
            source_started_at DATETIME NOT NULL,
            duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK (duration_seconds>=0),
            status VARCHAR(30) NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            available_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            matched BOOLEAN NULL,
            reason TEXT NOT NULL DEFAULT '',
            last_error TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            finished_at DATETIME NULL,
            CONSTRAINT uq_historical_report_order_call UNIQUE (order_id,source_call_id)
        )''')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_order_status ON historical_report_order_calls (order_id,status,id)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_queue ON historical_report_order_calls (status,available_at,id)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_lease ON historical_report_order_calls (status,updated_at,order_id)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_historical_report_order_calls_call_id ON historical_report_order_calls (call_id)')

        bind.exec_driver_sql('''CREATE TABLE IF NOT EXISTS billing_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL DEFAULT 1 REFERENCES transcription_billing_accounts(id) ON DELETE RESTRICT,
            idempotency_key VARCHAR(160) NOT NULL UNIQUE,
            kind VARCHAR(50) NOT NULL,
            reference_type VARCHAR(50) NOT NULL,
            reference_id BIGINT NOT NULL,
            amount_delta NUMERIC(14,6) NOT NULL,
            balance_before NUMERIC(14,6) NOT NULL,
            balance_after NUMERIC(14,6) NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )''')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_billing_transactions_reference ON billing_transactions (reference_type,reference_id)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_billing_transactions_created_at ON billing_transactions (created_at)')
        bind.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_billing_transactions_kind ON billing_transactions (kind)')


def downgrade():
    bind=op.get_bind()
    if inspect(bind).has_table('historical_report_orders'):
        order_count=int(bind.exec_driver_sql('SELECT COUNT(*) FROM historical_report_orders').scalar_one() or 0)
        if order_count:
            raise RuntimeError(
                'Downgrade 20261117_09 запрещён: существуют заказы исторических отчётов. '
                'Финансовый журнал и состояние отчётов должны быть сохранены или архивированы вручную.'
            )
    op.execute('DROP TABLE IF EXISTS billing_transactions')
    op.execute('DROP TABLE IF EXISTS historical_report_order_calls')
    op.execute('DROP TABLE IF EXISTS historical_report_orders')
    if bind.dialect.name=='postgresql':
        # A database created from the current SQLAlchemy metadata may already
        # expose this name as a UNIQUE constraint (whose backing index cannot
        # be dropped directly).  A database upgraded from the previous
        # revision has a standalone unique index instead.  Remove either form.
        op.execute('ALTER TABLE report_calls DROP CONSTRAINT IF EXISTS uq_report_calls_report_call')
        op.execute('DROP INDEX IF EXISTS uq_report_calls_report_call')
        for column in ('created_at','created_by_user_id','monitor_new_calls','report_type'):
            op.execute(f'ALTER TABLE reports DROP COLUMN IF EXISTS {column}')
    else:
        op.execute('DROP INDEX IF EXISTS uq_report_calls_report_call')
        for index in ('ix_reports_created_at','ix_reports_monitor_new_calls','ix_reports_report_type'):
            op.execute(f'DROP INDEX IF EXISTS {index}')
        existing={row[1] for row in bind.exec_driver_sql('PRAGMA table_info(reports)').fetchall()}
        removable=[column for column in ('created_at','created_by_user_id','monitor_new_calls','report_type') if column in existing]
        if removable:
            with op.batch_alter_table('reports',recreate='always') as batch:
                for column in removable: batch.drop_column(column)
