"""Distribution reports and durable, auditable category assignments."""
from alembic import op
import sqlalchemy as sa

revision='20261230_47'
down_revision='20261226_46'
branch_labels=None
depends_on=None

def upgrade():
    bind=op.get_bind();existing={c['name'] for c in sa.inspect(bind).get_columns('reports')}
    for column in (sa.Column('kind',sa.String(30),nullable=False,server_default='collection'),
                   sa.Column('distribution_json',sa.Text(),nullable=False,server_default='{}'),
                   sa.Column('monitor_after_call_id',sa.BigInteger(),nullable=False,server_default='0')):
        if column.name not in existing:op.add_column('reports',column)
    if 'ix_reports_kind' not in {i['name'] for i in sa.inspect(bind).get_indexes('reports')}:op.create_index('ix_reports_kind','reports',['kind'])
    # Runtime create_all can precede migration on existing installations.
    from app import models  # Register foreign-key targets, including calls/users.
    from app.modules.reports.models import DistributionResult, DistributionMatch
    DistributionResult.__table__.create(bind,checkfirst=True)
    DistributionMatch.__table__.create(bind,checkfirst=True)

def downgrade():
    op.drop_table('distribution_matches');op.drop_table('distribution_results')
    op.drop_index('ix_reports_kind',table_name='reports')
    for column in ('monitor_after_call_id','distribution_json','kind'):op.drop_column('reports',column)
