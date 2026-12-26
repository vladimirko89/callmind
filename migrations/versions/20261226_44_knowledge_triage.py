"""Persist local candidate classification and duplicate grouping."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_44'
down_revision = '20261226_43'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('knowledge_candidates', sa.Column('triage_state', sa.String(20), nullable=False, server_default='pending'))
    op.add_column('knowledge_candidates', sa.Column('category', sa.String(20), nullable=False, server_default='attention'))
    op.add_column('knowledge_candidates', sa.Column('triage_reason', sa.Text(), nullable=False, server_default=''))
    op.add_column('knowledge_candidates', sa.Column('priority', sa.Integer(), nullable=False, server_default='50'))
    op.add_column('knowledge_candidates', sa.Column('duplicate_of', sa.Integer(), nullable=True))
    for column in ('triage_state', 'category', 'duplicate_of'):
        op.create_index('ix_knowledge_candidates_' + column, 'knowledge_candidates', [column])
    op.create_index('ix_knowledge_candidates_pair', 'knowledge_candidates',
                    ['source_a', 'revision_a', 'source_b', 'revision_b'])


def downgrade():
    op.drop_index('ix_knowledge_candidates_pair', table_name='knowledge_candidates')
    for column in ('duplicate_of', 'category', 'triage_state'):
        op.drop_index('ix_knowledge_candidates_' + column, table_name='knowledge_candidates')
    for column in ('duplicate_of', 'priority', 'triage_reason', 'category', 'triage_state'):
        op.drop_column('knowledge_candidates', column)
