"""Add source validity dates to knowledge sources and revisions."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_35'
down_revision = '20261225_34'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('knowledge_sources', 'knowledge_revisions'):
        op.add_column(table, sa.Column('valid_until', sa.String(10), nullable=False, server_default=''))
    op.create_table('knowledge_scans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('source_id', sa.Integer(), sa.ForeignKey('knowledge_sources.id'), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False), sa.Column('cursor', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False), sa.Column('error', sa.Text(), nullable=False),
        sa.UniqueConstraint('source_id', 'revision'))
    op.create_index('ix_knowledge_scans_source_id', 'knowledge_scans', ['source_id'])
    op.create_table('knowledge_conflicts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('fingerprint', sa.String(64), nullable=False, unique=True),
        sa.Column('source_a', sa.Integer(), sa.ForeignKey('knowledge_sources.id'), nullable=False),
        sa.Column('revision_a', sa.Integer(), nullable=False),
        sa.Column('source_b', sa.Integer(), sa.ForeignKey('knowledge_sources.id'), nullable=False),
        sa.Column('revision_b', sa.Integer(), nullable=False),
        sa.Column('quote_a', sa.Text(), nullable=False), sa.Column('quote_b', sa.Text(), nullable=False),
        sa.Column('explanation', sa.Text(), nullable=False), sa.Column('status', sa.String(20), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('reviewed_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('reviewed_at', sa.DateTime(timezone=True)))


def downgrade():
    op.drop_table('knowledge_conflicts')
    op.drop_table('knowledge_scans')
    for table in ('knowledge_revisions', 'knowledge_sources'):
        op.drop_column(table, 'valid_until')
