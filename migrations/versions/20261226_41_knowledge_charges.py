"""Knowledge AI tariff reservations and charges."""
from alembic import op
import sqlalchemy as sa
revision = '20261226_41'
down_revision = '20261226_40'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('knowledge_charges',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('price_per_1000', sa.Numeric(14, 6), nullable=False),
        sa.Column('reserved', sa.Numeric(14, 6), nullable=False),
        sa.Column('charged', sa.Numeric(14, 6), nullable=False),
        sa.Column('input_tokens', sa.BigInteger(), nullable=False),
        sa.Column('output_tokens', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_knowledge_charges_status', 'knowledge_charges', ['status'])

def downgrade():
    op.drop_index('ix_knowledge_charges_status', table_name='knowledge_charges')
    op.drop_table('knowledge_charges')
