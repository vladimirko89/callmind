"""Keep Beeline subscriber identities independent of extension numbers."""
from alembic import op
import sqlalchemy as sa

revision = '20261216_27'
down_revision = '20261203_26'
branch_labels = None
depends_on = None


def upgrade():
    db = sa.inspect(op.get_bind())
    if not any(c['name'] == 'beeline_user_id' for c in db.get_columns('operators')):
        op.add_column('operators', sa.Column('beeline_user_id', sa.String(255), nullable=True))
    if not any(i['name'] == 'ix_operators_beeline_user_id' for i in db.get_indexes('operators')):
        op.create_index('ix_operators_beeline_user_id', 'operators', ['beeline_user_id'], unique=True)


def downgrade():
    op.drop_index('ix_operators_beeline_user_id', table_name='operators')
    op.drop_column('operators', 'beeline_user_id')
