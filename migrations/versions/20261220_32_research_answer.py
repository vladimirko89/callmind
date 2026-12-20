"""Add durable evidence processing; existing research and billing are unchanged."""
from alembic import op
import sqlalchemy as sa

revision = '20261220_32'
down_revision = '20261219_31'
branch_labels = None
depends_on = None


def upgrade():
    inspector=sa.inspect(op.get_bind())
    # Minimal legacy installations/tests may not have enabled the independent
    # research module. Application metadata creates it with the current schema.
    if not inspector.has_table('research_reports'):
        return
    if 'pipeline_version' not in {c['name'] for c in inspector.get_columns('research_reports')}:
        op.add_column('research_reports', sa.Column('pipeline_version', sa.Integer(), nullable=False, server_default='1'))
    if not inspector.has_table('research_analysis'):
        op.create_table('research_analysis',
        sa.Column('item_id', sa.Integer(), sa.ForeignKey('research_report_calls.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('snapshot_text', sa.Text(), nullable=False, server_default=''),
        sa.Column('cursor', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('parts_json', sa.Text(), nullable=False, server_default='[]'),
        sa.Column('stage', sa.String(30), nullable=False, server_default='extract'),
        sa.Column('verdict', sa.String(30), nullable=False, server_default=''))
    if not inspector.has_table('research_findings'):
        op.create_table('research_findings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('report_id', sa.Integer(), sa.ForeignKey('research_reports.id', ondelete='CASCADE'), nullable=False),
        sa.Column('item_id', sa.Integer(), sa.ForeignKey('research_report_calls.id', ondelete='CASCADE'), nullable=False),
        sa.Column('label_key', sa.String(32), nullable=False),
        sa.Column('label', sa.String(160), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('evidence', sa.Text(), nullable=False),
        sa.Column('confidence', sa.Float(), nullable=False),
        sa.UniqueConstraint('item_id', 'label_key', name='uq_research_finding_item_label'))
    if 'ix_research_findings_report_label' not in {x['name'] for x in sa.inspect(op.get_bind()).get_indexes('research_findings')}:
        op.create_index('ix_research_findings_report_label', 'research_findings', ['report_id', 'label_key'])


def downgrade():
    bind=op.get_bind()
    if bind.execute(sa.text('select count(*) from research_reports where pipeline_version=2')).scalar():
        raise RuntimeError('Cannot remove the schema of existing paid research. Roll back application code without dropping data.')
    op.drop_table('research_findings')
    op.drop_table('research_analysis')
    op.drop_column('research_reports', 'pipeline_version')
