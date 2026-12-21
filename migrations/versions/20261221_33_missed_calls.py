"""Store unanswered inbound calls separately from recorded conversations."""
from alembic import op
import sqlalchemy as sa

revision = '20261221_33'
down_revision = '20261220_32'
branch_labels = None
depends_on = None


def upgrade():
    if sa.inspect(op.get_bind()).has_table('missed_calls'):
        return
    op.create_table('missed_calls',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('provider', sa.String(30), nullable=False),
        sa.Column('external_key', sa.String(255), nullable=False, unique=True),
        sa.Column('phone', sa.String(60), nullable=False),
        sa.Column('dialed_number', sa.String(60), nullable=False, server_default=''),
        sa.Column('operator_id', sa.Integer(), sa.ForeignKey('operators.id'), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False))
    op.create_index('ix_missed_calls_phone', 'missed_calls', ['phone'])
    op.create_index('ix_missed_calls_started_at', 'missed_calls', ['started_at'])


def downgrade():
    op.drop_index('ix_missed_calls_started_at', table_name='missed_calls')
    op.drop_index('ix_missed_calls_phone', table_name='missed_calls')
    op.drop_table('missed_calls')
