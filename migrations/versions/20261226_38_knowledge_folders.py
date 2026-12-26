"""Store source folder paths."""
from alembic import op
import sqlalchemy as sa

revision = '20261226_38'
down_revision = '20261226_37'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('knowledge_sources', sa.Column('folder_path', sa.Text(), nullable=False, server_default=''))


def downgrade():
    op.drop_column('knowledge_sources', 'folder_path')
