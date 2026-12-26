"""Store local semantic matches awaiting optional manual confirmation."""
from alembic import op
import sqlalchemy as sa
revision = '20261226_40'
down_revision = '20261226_39'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('knowledge_candidates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('fingerprint', sa.String(64), nullable=False, unique=True),
        sa.Column('source_a', sa.Integer(), sa.ForeignKey('knowledge_sources.id'), nullable=False),
        sa.Column('revision_a', sa.Integer(), nullable=False),
        sa.Column('source_b', sa.Integer(), sa.ForeignKey('knowledge_sources.id'), nullable=False),
        sa.Column('revision_b', sa.Integer(), nullable=False),
        sa.Column('quote_a', sa.Text(), nullable=False),
        sa.Column('quote_b', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('requested_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_knowledge_candidates_status', 'knowledge_candidates', ['status'])
    # Build the local candidate list once for existing active revisions.
    op.execute("UPDATE knowledge_scans SET status='queued', cursor=0, candidate_offset=0, candidate_order='', error='' WHERE status IN ('done','queued','error')")

def downgrade():
    op.drop_index('ix_knowledge_candidates_status', table_name='knowledge_candidates')
    op.drop_table('knowledge_candidates')
