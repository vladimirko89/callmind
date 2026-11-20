"""Bound completed Mango transport history."""
from alembic import op

revision='20261118_15'
down_revision='20261118_14'
branch_labels=None
depends_on=None


def upgrade():
    op.execute("""CREATE INDEX IF NOT EXISTS ix_mango_webhook_events_done_received
        ON mango_webhook_events (received_at, id) WHERE status='done'""")


def downgrade():
    op.execute('DROP INDEX IF EXISTS ix_mango_webhook_events_done_received')
