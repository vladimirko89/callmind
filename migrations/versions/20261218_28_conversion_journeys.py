"""Manual conversion attribution; automatic links are derived from call metadata."""
from alembic import op
import sqlalchemy as sa

revision = '20261218_28'
down_revision = '20261216_27'
branch_labels = None
depends_on = None


def upgrade():
    if not sa.inspect(op.get_bind()).has_table('conversion_overrides'):
        op.create_table('conversion_overrides',
            sa.Column('closing_call_id', sa.Integer(), sa.ForeignKey('calls.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('source_call_id', sa.Integer(), sa.ForeignKey('calls.id', ondelete='CASCADE'), unique=True),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.Column('user_id', sa.Integer()))


def downgrade():
    op.drop_table('conversion_overrides')
