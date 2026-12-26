"""Reindex existing sources with stable identity and repeat local discovery."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_42'
down_revision = '20261226_41'
branch_labels = None
depends_on = None


def upgrade():
    sources = sa.table('knowledge_sources', sa.column('status'), sa.column('operation'))
    scans = sa.table('knowledge_scans', sa.column('status'), sa.column('cursor'),
                     sa.column('candidate_offset'), sa.column('candidate_order'), sa.column('error'))
    op.execute(sources.update().where(sources.c.status == 'ready').values(status='queued', operation='publish'))
    op.execute(scans.update().where(scans.c.status.in_(['done', 'queued', 'error'])).values(
        status='queued', cursor=0, candidate_offset=0, candidate_order='', error=''))


def downgrade():
    pass
