"""Indexes for responsive filtering and analytics at larger call volumes."""
from alembic import op

revision='20260925_04'
down_revision='20260908_03'
branch_labels=None
depends_on=None

def upgrade():
    op.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_started_at_desc ON calls (started_at DESC, id DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_operator_started ON calls (operator_id, started_at DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_topic_started ON calls (topic, started_at DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_direction_started ON calls (direction, started_at DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_status_progress_version ON calls (status, analysis_progress, analysis_version)')
    op.execute("CREATE INDEX IF NOT EXISTS ix_calls_analysis_ready ON calls (id) WHERE status='processed' AND analysis_progress=100 AND analysis_version>=2 AND length(btrim(transcript))>0")
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_custom_score ON calls (custom_score)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_emotion_score ON calls (emotion_score)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_target ON calls (target)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_conversion_success ON calls (conversion_success)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_favorite_started ON calls (started_at DESC) WHERE favorite')
    op.execute("CREATE INDEX IF NOT EXISTS ix_calls_phone_normalized ON calls ((regexp_replace(phone, '\\D', '', 'g')))")
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_phone_trgm ON calls USING gin (phone gin_trgm_ops)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_details_trgm ON calls USING gin (custom_details_json gin_trgm_ops)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_report_calls_report_call ON report_calls (report_id, call_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_report_calls_cal_report ON report_calls (call_id, report_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_tasks_call_status ON tasks (call_id, status)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_tasks_due_status ON tasks (due_at, status)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_tasks_operator_due ON tasks (operator_id, due_at)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_notifications_call_trigger ON notifications (call_id, trigger_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_notifications_created_desc ON notifications (created_at DESC, id DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_operator_groups_group_operator ON operator_groups (group_id, operator_id)')

def downgrade():
    for name in (
        'ix_operator_groups_group_operator','ix_notifications_created_desc','ix_notifications_call_trigger',
        'ix_tasks_operator_due','ix_tasks_due_status','ix_tasks_call_status','ix_report_calls_call_report',
        'ix_report_calls_report_call','ix_calls_details_trgm','ix_calls_phone_trgm','ix_calls_phone_normalized',
        'ix_calls_favorite_started','ix_calls_conversion_success','ix_calls_target','ix_calls_emotion_score',
        'ix_calls_custom_score','ix_calls_analysis_ready','ix_calls_status_progress_version','ix_calls_direction_started',
        'ix_calls_topic_started','ix_calls_operator_started','ix_calls_started_at_desc'):
        op.execute(f'DROP INDEX IF EXISTS {name}')
