"""Persist callback promise independently of task feature settings."""
from alembic import op
import sqlalchemy as sa
revision='20261218_29'
down_revision='20261218_28'
branch_labels=None
depends_on=None

def upgrade():
    columns={c['name'] for c in sa.inspect(op.get_bind()).get_columns('calls')}
    if 'callback_promised' not in columns:
        op.add_column('calls',sa.Column('callback_promised',sa.Boolean(),nullable=True))
    if 'callback_evidence' not in columns:
        op.add_column('calls',sa.Column('callback_evidence',sa.Text(),server_default='',nullable=True))

def downgrade():
    op.drop_column('calls','callback_evidence')
    op.drop_column('calls','callback_promised')
