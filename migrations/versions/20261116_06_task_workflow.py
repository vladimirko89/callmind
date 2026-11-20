"""Add verified task workflow, completion evidence and status history."""
from alembic import op

revision='20261116_06'
down_revision='20261116_05'
branch_labels=None
depends_on=None


def upgrade():
    op.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS phone_normalized VARCHAR(20) NOT NULL DEFAULT ''")
    op.execute('ALTER TABLE tasks ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT NOW()')
    op.execute('ALTER TABLE tasks ADD COLUMN IF NOT EXISTS completed_by_call_id INTEGER REFERENCES calls(id) ON DELETE SET NULL')
    op.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS completion_source VARCHAR(40) NOT NULL DEFAULT ''")
    op.execute('ALTER TABLE tasks ADD COLUMN IF NOT EXISTS status_changed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL')
    op.execute('ALTER TABLE tasks ADD COLUMN IF NOT EXISTS status_changed_at TIMESTAMP NULL')
    op.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS analyst_comment TEXT NOT NULL DEFAULT ''")
    op.execute('ALTER TABLE tasks ADD COLUMN IF NOT EXISTS confirmed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL')
    op.execute('ALTER TABLE tasks ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMP NULL')
    op.execute("UPDATE tasks SET phone_normalized=regexp_replace(coalesce(phone,''),'[^0-9]','','g') WHERE phone_normalized='' AND phone<>''")
    op.execute("""UPDATE tasks t SET phone_normalized=regexp_replace(coalesce(c.phone,''),'[^0-9]','','g')
                  FROM calls c WHERE t.call_id=c.id AND t.phone_normalized='' AND coalesce(c.phone,'')<>''""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_tasks_phone_normalized ON tasks (phone_normalized)')
    op.execute("CREATE INDEX IF NOT EXISTS ix_tasks_active_phone ON tasks (phone_normalized,created_at) WHERE status IN ('new','planned','in_progress','pending_confirmation','cancel_requested')")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tasks_pending_confirmation ON tasks (updated_at DESC) WHERE status IN ('pending_confirmation','cancel_requested')")

    op.execute('''CREATE TABLE IF NOT EXISTS task_status_history (
        id SERIAL PRIMARY KEY,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
        actor_name VARCHAR(160) NOT NULL DEFAULT 'Система',
        from_status VARCHAR(30) NOT NULL DEFAULT '',
        to_status VARCHAR(30) NOT NULL DEFAULT '',
        source VARCHAR(40) NOT NULL DEFAULT 'user',
        comment TEXT NOT NULL DEFAULT '',
        related_call_id INTEGER NULL REFERENCES calls(id) ON DELETE SET NULL,
        created_at TIMESTAMP NOT NULL DEFAULT NOW()
    )''')
    op.execute('CREATE INDEX IF NOT EXISTS ix_task_status_history_task_id ON task_status_history (task_id,created_at DESC)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_task_status_history_user_id ON task_status_history (user_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_task_status_history_created_at ON task_status_history (created_at DESC)')


def downgrade():
    op.execute('DROP TABLE IF EXISTS task_status_history')
    op.execute('DROP INDEX IF EXISTS ix_tasks_pending_confirmation')
    op.execute('DROP INDEX IF EXISTS ix_tasks_active_phone')
    op.execute('DROP INDEX IF EXISTS ix_tasks_phone_normalized')
    for column in ('confirmed_at','confirmed_by_user_id','analyst_comment','status_changed_at','status_changed_by_user_id','completion_source','completed_by_call_id','updated_at','phone_normalized'):
        op.execute(f'ALTER TABLE tasks DROP COLUMN IF EXISTS {column}')
