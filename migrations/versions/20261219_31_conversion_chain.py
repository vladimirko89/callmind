"""Per-call chain evidence; retain published 2.x revisions for safe upgrades."""
from alembic import op
import sqlalchemy as sa

revision = '20261219_31'
down_revision = '20261218_30'
branch_labels = None
depends_on = None


def upgrade():
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('calls')}
    if 'conversion_context_json' not in columns:
        op.add_column('calls', sa.Column('conversion_context_json', sa.Text(), server_default='{}', nullable=True))


def downgrade():
    op.drop_column('calls', 'conversion_context_json')
