"""Add independent cross-call research reports.

Revision ID: 20261117_10
Revises: 20261117_09
"""
from alembic import op
from sqlalchemy import inspect


revision='20261117_10'
down_revision='20261117_09'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    if bind.dialect.name=='postgresql':
        op.execute('''CREATE TABLE IF NOT EXISTS research_reports (
            id SERIAL PRIMARY KEY,
            idempotency_key VARCHAR(80) NOT NULL UNIQUE,
            request_hash VARCHAR(64) NOT NULL DEFAULT '',
            name VARCHAR(160) NOT NULL,
            question TEXT NOT NULL,
            status VARCHAR(40) NOT NULL DEFAULT 'discovery_queued',
            stage VARCHAR(240) NOT NULL DEFAULT 'В очереди на подготовку категорий',
            filters_json TEXT NOT NULL DEFAULT '{}',
            categories_json TEXT NOT NULL DEFAULT '[]',
            summary_json TEXT NOT NULL DEFAULT '{}',
            date_from DATE NOT NULL,
            date_to DATE NOT NULL,
            from_utc TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            to_utc TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            cutoff_call_id BIGINT NOT NULL DEFAULT 0,
            eligible_call_count INTEGER NOT NULL DEFAULT 0 CHECK (eligible_call_count>=0),
            processed_count INTEGER NOT NULL DEFAULT 0 CHECK (processed_count>=0),
            relevant_count INTEGER NOT NULL DEFAULT 0 CHECK (relevant_count>=0),
            failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count>=0),
            discovery_sample_size INTEGER NOT NULL DEFAULT 0 CHECK (discovery_sample_size>=0),
            generation INTEGER NOT NULL DEFAULT 1,
            attempts INTEGER NOT NULL DEFAULT 0,
            available_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            created_by_name VARCHAR(160) NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            started_at TIMESTAMP WITHOUT TIME ZONE NULL,
            finished_at TIMESTAMP WITHOUT TIME ZONE NULL
        )''')
        op.execute('''CREATE TABLE IF NOT EXISTS research_report_calls (
            id SERIAL PRIMARY KEY,
            research_report_id INTEGER NOT NULL REFERENCES research_reports(id) ON DELETE CASCADE,
            call_id INTEGER NULL REFERENCES calls(id) ON DELETE SET NULL,
            source_call_id INTEGER NOT NULL,
            source_started_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            operator_id INTEGER NULL REFERENCES operators(id) ON DELETE SET NULL,
            operator_name VARCHAR(160) NOT NULL DEFAULT '',
            direction VARCHAR(20) NOT NULL DEFAULT '',
            duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK (duration_seconds>=0),
            status VARCHAR(30) NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            available_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            relevant BOOLEAN NULL,
            category_key VARCHAR(80) NOT NULL DEFAULT '',
            category_name VARCHAR(160) NOT NULL DEFAULT '',
            confidence DOUBLE PRECISION NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '',
            last_error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            finished_at TIMESTAMP WITHOUT TIME ZONE NULL,
            CONSTRAINT uq_research_report_call UNIQUE (research_report_id,source_call_id)
        )''')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_reports_status_updated ON research_reports (status,available_at,updated_at,id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_reports_created_at ON research_reports (created_at)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_reports_created_by ON research_reports (created_by_user_id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_calls_queue ON research_report_calls (status,available_at,id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_calls_report_status ON research_report_calls (research_report_id,status,id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_calls_report_category ON research_report_calls (research_report_id,category_key)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_calls_report_operator ON research_report_calls (research_report_id,operator_id)')
        op.execute('CREATE INDEX IF NOT EXISTS ix_research_report_calls_call_id ON research_report_calls (call_id)')
        op.execute("INSERT INTO settings (key,value) VALUES ('research_enabled','0') ON CONFLICT (key) DO NOTHING")
    else:
        bind.exec_driver_sql('''CREATE TABLE IF NOT EXISTS research_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key VARCHAR(80) NOT NULL UNIQUE,
            request_hash VARCHAR(64) NOT NULL DEFAULT '',
            name VARCHAR(160) NOT NULL,
            question TEXT NOT NULL,
            status VARCHAR(40) NOT NULL DEFAULT 'discovery_queued',
            stage VARCHAR(240) NOT NULL DEFAULT 'В очереди на подготовку категорий',
            filters_json TEXT NOT NULL DEFAULT '{}', categories_json TEXT NOT NULL DEFAULT '[]', summary_json TEXT NOT NULL DEFAULT '{}',
            date_from DATE NOT NULL, date_to DATE NOT NULL, from_utc DATETIME NOT NULL, to_utc DATETIME NOT NULL,
            cutoff_call_id BIGINT NOT NULL DEFAULT 0,
            eligible_call_count INTEGER NOT NULL DEFAULT 0, processed_count INTEGER NOT NULL DEFAULT 0,
            relevant_count INTEGER NOT NULL DEFAULT 0, failed_count INTEGER NOT NULL DEFAULT 0,
            discovery_sample_size INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL DEFAULT 1,
            attempts INTEGER NOT NULL DEFAULT 0, available_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            created_by_name VARCHAR(160) NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at DATETIME NULL, finished_at DATETIME NULL
        )''')
        bind.exec_driver_sql('''CREATE TABLE IF NOT EXISTS research_report_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            research_report_id INTEGER NOT NULL REFERENCES research_reports(id) ON DELETE CASCADE,
            call_id INTEGER NULL REFERENCES calls(id) ON DELETE SET NULL,
            source_call_id INTEGER NOT NULL, source_started_at DATETIME NOT NULL,
            operator_id INTEGER NULL REFERENCES operators(id) ON DELETE SET NULL,
            operator_name VARCHAR(160) NOT NULL DEFAULT '', direction VARCHAR(20) NOT NULL DEFAULT '', duration_seconds INTEGER NOT NULL DEFAULT 0,
            status VARCHAR(30) NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
            available_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, relevant BOOLEAN NULL,
            category_key VARCHAR(80) NOT NULL DEFAULT '', category_name VARCHAR(160) NOT NULL DEFAULT '', confidence FLOAT NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '', last_error TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, finished_at DATETIME NULL,
            CONSTRAINT uq_research_report_call UNIQUE (research_report_id,source_call_id)
        )''')
        for sql in (
            'CREATE INDEX IF NOT EXISTS ix_research_reports_status_updated ON research_reports (status,available_at,updated_at,id)',
            'CREATE INDEX IF NOT EXISTS ix_research_reports_created_at ON research_reports (created_at)',
            'CREATE INDEX IF NOT EXISTS ix_research_reports_created_by ON research_reports (created_by_user_id)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_calls_queue ON research_report_calls (status,available_at,id)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_calls_report_status ON research_report_calls (research_report_id,status,id)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_calls_report_category ON research_report_calls (research_report_id,category_key)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_calls_report_operator ON research_report_calls (research_report_id,operator_id)',
            'CREATE INDEX IF NOT EXISTS ix_research_report_calls_call_id ON research_report_calls (call_id)',
        ): bind.exec_driver_sql(sql)
        bind.exec_driver_sql("INSERT OR IGNORE INTO settings (key,value) VALUES ('research_enabled','0')")


def downgrade():
    bind=op.get_bind()
    if inspect(bind).has_table('research_reports'):
        count=int(bind.exec_driver_sql('SELECT COUNT(*) FROM research_reports').scalar_one() or 0)
        if count:
            raise RuntimeError('Downgrade 20261117_10 запрещён: существуют исследовательские отчёты. Сначала архивируйте данные вручную.')
    op.execute('DROP TABLE IF EXISTS research_report_calls')
    op.execute('DROP TABLE IF EXISTS research_reports')
    op.execute("DELETE FROM settings WHERE key='research_enabled'")
