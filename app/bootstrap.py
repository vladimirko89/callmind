"""Explicit compatibility initialization, separate from model/config imports.

Keep the existing DDL order until all legacy initialization is covered by Alembic.
"""
from sqlalchemy import text
from app.core.config import DATABASE_URL, DATA, UPLOADS, EXPORTS, MICROPHONE_UPLOADS
from app.core.database import engine
from app.models import Base
from app import deepseek_budget

def initialize_runtime():
    for path in (DATA, UPLOADS, EXPORTS, MICROPHONE_UPLOADS):
        path.mkdir(exist_ok=True)
    deepseek_budget.configure(engine)
    Base.metadata.create_all(engine)
    migrate_schema()

def migrate_schema():
    if DATABASE_URL.startswith('postgresql'):
        # The web container starts before the worker; user mapping must exist
        # before its first ORM query, rather than waiting for worker startup.
        with engine.begin() as conn:
            conn.execute(text('ALTER TABLE users ADD COLUMN IF NOT EXISTS operator_id INTEGER REFERENCES operators(id)'))
            conn.execute(text('CREATE INDEX IF NOT EXISTS ix_users_operator_id ON users(operator_id)'))
        return
    if not DATABASE_URL.startswith('sqlite'): return
    additions={
      'calls':{
        'callback_promised':'BOOLEAN','callback_evidence':"TEXT DEFAULT ''",'conversion_context_json':"TEXT DEFAULT '{}'",
        'conversion_success':'BOOLEAN DEFAULT 0','upsell_success':'BOOLEAN DEFAULT 0','upsell_offered':'BOOLEAN DEFAULT 0','conversion_note':"TEXT DEFAULT ''",'upsell_note':"TEXT DEFAULT ''",'upsell_evidence':"TEXT DEFAULT ''",'upsell_initiator':"VARCHAR(20) DEFAULT 'none'",'target':'BOOLEAN DEFAULT 1','non_target_reason':"TEXT DEFAULT ''",'complete_conversation':'BOOLEAN DEFAULT 1','quality_eligible':'BOOLEAN DEFAULT 1','emotion_score':'FLOAT DEFAULT 0','emotion_label':"TEXT DEFAULT 'neutral'",'emotion_note':"TEXT DEFAULT ''",'key_facts':"TEXT DEFAULT ''",'risks':"TEXT DEFAULT ''",'next_step':"TEXT DEFAULT ''",'search_tags':"TEXT DEFAULT '[]'",'analysis_version':'INTEGER DEFAULT 1','analysis_progress':'INTEGER DEFAULT 0','analysis_stage':"TEXT DEFAULT ''"},
      'folders':{'parent_id':'INTEGER REFERENCES folders(id)'},
      'script_scores':{'conversion_success':'BOOLEAN DEFAULT 0'},
      'triggers':{'backfill_status':"VARCHAR(30) DEFAULT 'idle'",'backfill_progress':'INTEGER DEFAULT 0','backfill_stage':"VARCHAR(160) DEFAULT ''",'backfill_matched':'INTEGER DEFAULT 0'},
      'operators':{'beeline_user_id':'VARCHAR(255)','mango_user_id':"VARCHAR(80) DEFAULT ''",'analysis_enabled':'BOOLEAN NOT NULL DEFAULT 1'},
      'users':{'permissions_json':"TEXT DEFAULT '{}'",'operator_id':'INTEGER REFERENCES operators(id)'},
      'tasks':{'phone_normalized':"VARCHAR(20) DEFAULT ''",'updated_at':'DATETIME','completed_by_call_id':'INTEGER REFERENCES calls(id)','completion_source':"VARCHAR(40) DEFAULT ''",'closure_reason':"VARCHAR(50) DEFAULT ''",'evidence':"TEXT DEFAULT ''",'status_changed_by_user_id':'INTEGER REFERENCES users(id)','status_changed_at':'DATETIME','analyst_comment':"TEXT DEFAULT ''",'confirmed_by_user_id':'INTEGER REFERENCES users(id)','confirmed_at':'DATETIME'},
      'transcription_usage':{'within_limit_seconds':'INTEGER NOT NULL DEFAULT 0','over_limit_seconds':'INTEGER NOT NULL DEFAULT 0','price_within_limit':'NUMERIC(12,6) NOT NULL DEFAULT 0','price_over_limit':'NUMERIC(12,6) NOT NULL DEFAULT 0','charged_amount':'NUMERIC(14,6) NOT NULL DEFAULT 0','balance_before':'NUMERIC(14,6) NOT NULL DEFAULT 0','balance_after':'NUMERIC(14,6) NOT NULL DEFAULT 0'},
      'transcription_billing_accounts':{'package_price':'NUMERIC(14,2) NOT NULL DEFAULT 0','fixed_monthly_payment':'NUMERIC(14,2) NOT NULL DEFAULT 0','package_charged_amount':'NUMERIC(14,6) NOT NULL DEFAULT 0','package_pricing_base_seconds':'BIGINT NOT NULL DEFAULT 0','package_pricing_base_amount':'NUMERIC(14,6) NOT NULL DEFAULT 0'},
      'reports':{'report_type':"VARCHAR(30) NOT NULL DEFAULT 'live'",'monitor_new_calls':'BOOLEAN NOT NULL DEFAULT 1','paid_over_limit':'BOOLEAN NOT NULL DEFAULT 0','price_per_minute':'NUMERIC(12,6) NOT NULL DEFAULT 0','billing_status':"VARCHAR(30) NOT NULL DEFAULT 'included'",'billing_error':"TEXT NOT NULL DEFAULT ''",'billing_pause_call_id':'BIGINT NOT NULL DEFAULT 0','creation_key':'VARCHAR(160)','creation_hash':"VARCHAR(64) NOT NULL DEFAULT ''",'created_by_user_id':'INTEGER REFERENCES users(id)','created_at':'DATETIME'},
      'research_reports':{'analytics_json':"TEXT NOT NULL DEFAULT '{}'"},
      'billing_transactions':{'category':"VARCHAR(50) NOT NULL DEFAULT ''",'effective_day':'DATE','created_by_user_id':'INTEGER REFERENCES users(id)','description':"VARCHAR(500) NOT NULL DEFAULT ''"},
    }
    additions['calls']['sale_amount']='FLOAT DEFAULT 0'
    additions['calls']['audio_size_bytes']='INTEGER DEFAULT 0'
    with engine.begin() as conn:
        for table, cols in additions.items():
            existing={r[1] for r in conn.execute(text(f'PRAGMA table_info({table})')).fetchall()}
            for col, ddl in cols.items():
                if col not in existing: conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {col} {ddl}'))
        conn.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS ix_reports_creation_key ON reports (creation_key)'))
        conn.execute(text("UPDATE tasks SET status='active' WHERE status IN ('new','planned','in_progress')"))
