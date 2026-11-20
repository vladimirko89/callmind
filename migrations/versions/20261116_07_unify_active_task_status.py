"""Unify new, planned and in-progress tasks into one active status."""
from alembic import op

revision='20261116_07'
down_revision='20261116_06'
branch_labels=None
depends_on=None


def upgrade():
    op.execute("UPDATE tasks SET status='active' WHERE status IN ('new','planned','in_progress')")
    op.execute("ALTER TABLE tasks ALTER COLUMN status SET DEFAULT 'active'")
    op.execute('DROP INDEX IF EXISTS ix_tasks_active_phone')
    op.execute("""CREATE INDEX IF NOT EXISTS ix_tasks_active_phone ON tasks (phone_normalized,created_at)
                  WHERE status IN ('active','pending_confirmation','cancel_requested')""")


def downgrade():
    op.execute("UPDATE tasks SET status='new' WHERE status='active'")
    op.execute("ALTER TABLE tasks ALTER COLUMN status SET DEFAULT 'new'")
    op.execute('DROP INDEX IF EXISTS ix_tasks_active_phone')
    op.execute("""CREATE INDEX IF NOT EXISTS ix_tasks_active_phone ON tasks (phone_normalized,created_at)
                  WHERE status IN ('new','planned','in_progress','pending_confirmation','cancel_requested')""")
