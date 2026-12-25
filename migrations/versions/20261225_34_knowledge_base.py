"""Shared knowledge sources, revisions and private chat history."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_34'
down_revision = '20261221_33'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('knowledge_sources',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('filename', sa.String(255), nullable=False),
        sa.Column('original', sa.LargeBinary(), nullable=True),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('operation', sa.String(20), nullable=False),
        sa.Column('engine_path', sa.Text(), nullable=False),
        sa.Column('pending_path', sa.Text(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('updated_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_knowledge_sources_status', 'knowledge_sources', ['status'])
    op.create_table('knowledge_revisions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('source_id', sa.Integer(), sa.ForeignKey('knowledge_sources.id'), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('original', sa.LargeBinary(), nullable=True),
        sa.Column('filename', sa.String(255), nullable=False),
        sa.Column('changed_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_knowledge_revisions_source_id', 'knowledge_revisions', ['source_id'])
    op.create_table('knowledge_messages',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('conversation_id', sa.String(36), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('answer', sa.Text(), nullable=False),
        sa.Column('sources_json', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_knowledge_messages_user_id', 'knowledge_messages', ['user_id'])
    op.create_index('ix_knowledge_messages_conversation_id', 'knowledge_messages', ['conversation_id'])


def downgrade():
    op.drop_table('knowledge_messages')
    op.drop_table('knowledge_revisions')
    op.drop_table('knowledge_sources')
