"""Reassess unreviewed candidates and repeat focused local retrieval."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_45'
down_revision = '20261226_44'
branch_labels = None
depends_on = None


def upgrade():
    candidates = sa.table('knowledge_candidates', sa.column('status'), sa.column('triage_state'),
                          sa.column('category'), sa.column('triage_reason'), sa.column('priority'),
                          sa.column('duplicate_of'))
    op.execute(candidates.update().where(candidates.c.status.in_(['pending', 'error'])).values(
        triage_state='pending', category='attention', triage_reason='', priority=50, duplicate_of=None))
    scans = sa.table('knowledge_scans', sa.column('status'), sa.column('cursor'),
                     sa.column('candidate_offset'), sa.column('candidate_order'), sa.column('error'))
    op.execute(scans.update().where(scans.c.status.in_(['done', 'queued', 'error'])).values(
        status='queued', cursor=0, candidate_offset=0, candidate_order='', error=''))


def downgrade():
    pass
