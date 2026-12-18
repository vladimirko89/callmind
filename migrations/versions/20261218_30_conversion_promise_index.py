"""Small partial index for conversion promise bounds; no call data changes."""
from alembic import op
import sqlalchemy as sa

revision = '20261218_30'
down_revision = '20261218_29'
branch_labels = None
depends_on = None

NAME = 'ix_calls_conversion_promises'
PREDICATE = sa.text("status = 'processed' AND analysis_progress = 100 AND analysis_version >= 2 "
                    "AND direction = 'incoming' AND target IS TRUE "
                    "AND callback_promised IS TRUE AND conversion_success IS NOT TRUE")


def upgrade():
    if NAME not in {i['name'] for i in sa.inspect(op.get_bind()).get_indexes('calls')}:
        op.create_index(NAME, 'calls', ['started_at', 'id'],
                        postgresql_where=PREDICATE, sqlite_where=PREDICATE)


def downgrade():
    op.drop_index(NAME, table_name='calls')
