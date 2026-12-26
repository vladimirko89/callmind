"""Reassess candidates with administrative fields and rule context."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_46'
down_revision = '20261226_45'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('knowledge_conflicts', sa.Column('rule_key', sa.String(64), nullable=False, server_default=''))
    op.create_index('ix_knowledge_conflicts_rule_key', 'knowledge_conflicts', ['rule_key'])
    op.add_column('knowledge_candidates', sa.Column('rule_key', sa.String(64), nullable=False, server_default=''))
    op.add_column('knowledge_candidates', sa.Column('context_a', sa.Text(), nullable=False, server_default=''))
    op.add_column('knowledge_candidates', sa.Column('context_b', sa.Text(), nullable=False, server_default=''))
    op.create_index('ix_knowledge_candidates_rule_key', 'knowledge_candidates', ['rule_key'])
    candidates = sa.table('knowledge_candidates', sa.column('status'), sa.column('triage_state'),
                          sa.column('category'), sa.column('triage_reason'), sa.column('priority'),
                          sa.column('duplicate_of'))
    op.execute(candidates.update().where(candidates.c.status.in_(['pending', 'error'])).values(
        triage_state='pending', category='attention', triage_reason='', priority=50, duplicate_of=None))
    op.execute(candidates.update().where(candidates.c.status.in_(['queued', 'confirmed', 'no_conflict'])).values(
        triage_state='pending'))
    scans = sa.table('knowledge_scans', sa.column('status'), sa.column('cursor'),
                     sa.column('candidate_offset'), sa.column('candidate_order'), sa.column('error'))
    op.execute(scans.update().where(scans.c.status.in_(['done', 'queued', 'error'])).values(
        status='queued', cursor=0, candidate_offset=0, candidate_order='', error=''))


def downgrade():
    op.drop_index('ix_knowledge_conflicts_rule_key', table_name='knowledge_conflicts')
    op.drop_column('knowledge_conflicts', 'rule_key')
    op.drop_index('ix_knowledge_candidates_rule_key', table_name='knowledge_candidates')
    for column in ('context_b', 'context_a', 'rule_key'):
        op.drop_column('knowledge_candidates', column)
