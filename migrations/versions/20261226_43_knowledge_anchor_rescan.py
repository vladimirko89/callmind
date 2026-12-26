"""Repeat local discovery after improving chunk alignment."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_43'
down_revision = '20261226_42'
branch_labels = None
depends_on = None


def upgrade():
    scans = sa.table('knowledge_scans', sa.column('status'), sa.column('cursor'),
                     sa.column('candidate_offset'), sa.column('candidate_order'), sa.column('error'))
    # Keep candidates, review decisions and usage totals.
    op.execute(scans.update().where(scans.c.status.in_(['done', 'queued', 'error'])).values(
        status='queued', cursor=0, candidate_offset=0, candidate_order='', error=''))


def downgrade():
    pass
