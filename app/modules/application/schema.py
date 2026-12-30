"""Existing compatibility DDL and restart recovery, in their original order."""
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.core.config import DATABASE_URL
from app.core.database import engine

def migrate_schema():
    if DATABASE_URL.startswith('postgresql'):
        # The web container starts before the worker; user mapping must exist
        # before its first ORM query, rather than waiting for worker startup.
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE reports ADD COLUMN IF NOT EXISTS kind VARCHAR(30) NOT NULL DEFAULT 'collection'"))
            conn.execute(text("ALTER TABLE reports ADD COLUMN IF NOT EXISTS distribution_json TEXT NOT NULL DEFAULT '{}'"))
            conn.execute(text('ALTER TABLE reports ADD COLUMN IF NOT EXISTS monitor_after_call_id BIGINT NOT NULL DEFAULT 0'))
            conn.execute(text('CREATE INDEX IF NOT EXISTS ix_reports_kind ON reports(kind)'))
            for table in ('knowledge_sources', 'knowledge_revisions'):
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS valid_until VARCHAR(10) NOT NULL DEFAULT ''"))
            conn.execute(text('ALTER TABLE users ADD COLUMN IF NOT EXISTS operator_id INTEGER REFERENCES operators(id)'))
            conn.execute(text('CREATE INDEX IF NOT EXISTS ix_users_operator_id ON users(operator_id)'))
        return
    if not DATABASE_URL.startswith('sqlite'): return
    additions={
      'knowledge_sources':{'valid_until':"VARCHAR(10) NOT NULL DEFAULT ''"},
      'knowledge_revisions':{'valid_until':"VARCHAR(10) NOT NULL DEFAULT ''"},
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
    additions['reports'].update(kind="VARCHAR(30) NOT NULL DEFAULT 'collection'",distribution_json="TEXT NOT NULL DEFAULT '{}'",monitor_after_call_id='BIGINT NOT NULL DEFAULT 0')
    additions['calls']['audio_size_bytes']='INTEGER DEFAULT 0'
    with engine.begin() as conn:
        for table, cols in additions.items():
            existing={r[1] for r in conn.execute(text(f'PRAGMA table_info({table})')).fetchall()}
            for col, ddl in cols.items():
                if col not in existing: conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {col} {ddl}'))
        conn.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS ix_reports_creation_key ON reports (creation_key)'))
        conn.execute(text('CREATE INDEX IF NOT EXISTS ix_reports_kind ON reports (kind)'))
        conn.execute(text("UPDATE tasks SET status='active' WHERE status IN ('new','planned','in_progress')"))


def maintain_postgres_schema(s:Session):
    """Idempotent data/schema fixes until all deployments run Alembic automatically."""
    if not DATABASE_URL.startswith('postgresql'): return
    # Schema changes are intentionally idempotent. Never walk the full call history on startup.
    s.execute(text('ALTER TABLE calls ADD COLUMN IF NOT EXISTS audio_size_bytes BIGINT NOT NULL DEFAULT 0'))
    s.execute(text('ALTER TABLE operators ADD COLUMN IF NOT EXISTS analysis_enabled BOOLEAN NOT NULL DEFAULT TRUE'))
    s.execute(text('ALTER TABLE users ADD COLUMN IF NOT EXISTS operator_id INTEGER REFERENCES operators(id)'))
    s.execute(text("ALTER TABLE research_reports ADD COLUMN IF NOT EXISTS analytics_json TEXT NOT NULL DEFAULT '{}'"))
    s.execute(text("ALTER TABLE calls SET (autovacuum_vacuum_scale_factor=0.02, autovacuum_analyze_scale_factor=0.01)"))
    s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_started_brin ON calls USING brin (started_at) WITH (pages_per_range=32)'))
    s.commit()
    s.execute(text('DELETE FROM operator_groups a USING operator_groups b WHERE a.id>b.id AND a.operator_id=b.operator_id AND a.group_id=b.group_id'))
    s.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS uq_operator_groups_operator_group ON operator_groups (operator_id,group_id)'))
    # Interrupted in-process jobs cannot survive a container restart.
    s.execute(text("UPDATE calls SET status='error', analysis_progress=0, analysis_stage='Ошибка: обработка прервана перезапуском приложения' WHERE status IN ('processing','reanalyzing')"))
    s.execute(text("UPDATE analysis_jobs SET status='queued', available_at=NOW(), updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE report_classification_jobs SET status='queued', available_at=NOW(), updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE operator_profile_jobs SET status='queued', available_at=NOW(), updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE operator_profiles SET status='queued', updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE export_jobs SET status='queued', progress=0, stage='В очереди' WHERE status='processing'"))
    s.execute(text("UPDATE telephony_webhook_events SET status='pending', available_at=NOW() WHERE status='processing'"))
    s.execute(text("SELECT setval(pg_get_serial_sequence('notifications','id')::regclass, GREATEST(COALESCE((SELECT MAX(id) FROM notifications),0),1), COALESCE((SELECT MAX(id) FROM notifications),0)>0)"))
    s.commit()
