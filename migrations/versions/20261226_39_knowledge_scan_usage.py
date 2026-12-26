"""Track DeepSeek usage and stable comparison ordering."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_39'
down_revision = '20261226_38'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('knowledge_scans', sa.Column('candidate_order', sa.Text(), nullable=False, server_default=''))
    for name in ('prompt_tokens', 'cache_hit_tokens', 'completion_tokens', 'usage_requests'):
        op.add_column('knowledge_scans', sa.Column(name, sa.BigInteger(), nullable=False, server_default='0'))

def downgrade():
    for name in ('usage_requests', 'completion_tokens', 'cache_hit_tokens', 'prompt_tokens', 'candidate_order'):
        op.drop_column('knowledge_scans', name)
