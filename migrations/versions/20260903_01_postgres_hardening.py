"""PostgreSQL constraints and call-list indexes."""
from alembic import op

revision='20260903_01'
down_revision=None
branch_labels=None
depends_on=None

def upgrade():
    op.execute('DELETE FROM operator_groups a USING operator_groups b WHERE a.id>b.id AND a.operator_id=b.operator_id AND a.group_id=b.group_id')
    op.execute('CREATE UNIQUE INDEX IF NOT EXISTS uq_operator_groups_operator_group ON operator_groups (operator_id,group_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_started_at ON calls (started_at DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_operator_started ON calls (operator_id,started_at DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_calls_topic_started ON calls (topic,started_at DESC)')
    op.execute("SELECT setval(pg_get_serial_sequence('notifications','id')::regclass, GREATEST(COALESCE((SELECT MAX(id) FROM notifications),0),1), COALESCE((SELECT MAX(id) FROM notifications),0)>0)")

def downgrade():
    op.execute('DROP INDEX IF EXISTS ix_calls_topic_started')
    op.execute('DROP INDEX IF EXISTS ix_calls_operator_started')
    op.execute('DROP INDEX IF EXISTS ix_calls_started_at')
    op.execute('DROP INDEX IF EXISTS uq_operator_groups_operator_group')
