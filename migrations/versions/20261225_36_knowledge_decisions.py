"""Preserve each review decision for a knowledge conflict."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_36'
down_revision = '20261225_35'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('knowledge_scans', sa.Column('candidate_offset', sa.Integer(), nullable=False, server_default='0'))
    op.create_table('knowledge_decisions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('conflict_id', sa.Integer(), sa.ForeignKey('knowledge_conflicts.id'), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('reviewed_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_knowledge_decisions_conflict_id', 'knowledge_decisions', ['conflict_id'])
    op.execute(sa.text(
        'INSERT INTO knowledge_decisions (conflict_id, status, reason, reviewed_by, reviewed_at) '
        'SELECT id, status, reason, reviewed_by, reviewed_at FROM knowledge_conflicts WHERE reviewed_at IS NOT NULL'))


def downgrade():
    op.drop_index('ix_knowledge_decisions_conflict_id', table_name='knowledge_decisions')
    op.drop_table('knowledge_decisions')
    op.drop_column('knowledge_scans', 'candidate_offset')
