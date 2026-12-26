"""Index callback lookups by phone, direction and time."""
from alembic import op

revision = '20261226_37'
down_revision = '20261225_36'
branch_labels = None
depends_on = None

NAME = 'ix_calls_callback_lookup'


def upgrade():
    if op.get_bind().dialect.name == 'postgresql':
        # Building this index concurrently avoids blocking call ingestion.
        with op.get_context().autocommit_block():
            op.execute('CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_calls_callback_lookup ON calls (phone, direction, started_at)')
    else:
        op.create_index(NAME, 'calls', ['phone', 'direction', 'started_at'], if_not_exists=True)


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        with op.get_context().autocommit_block():
            op.execute('DROP INDEX CONCURRENTLY IF EXISTS ix_calls_callback_lookup')
    else:
        op.drop_index(NAME, table_name='calls', if_exists=True)
