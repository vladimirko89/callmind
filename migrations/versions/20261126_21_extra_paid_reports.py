"""Add paid live reports beyond the configured report limit.

Revision ID: 20261126_21
Revises: 20261124_20
"""
from alembic import op
from sqlalchemy import inspect


revision='20261126_21'
down_revision='20261124_20'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    columns={column['name'] for column in inspect(bind).get_columns('reports')}
    additions={
        'paid_over_limit':'BOOLEAN NOT NULL DEFAULT FALSE',
        'price_per_minute':'NUMERIC(12,6) NOT NULL DEFAULT 0',
        'billing_status':"VARCHAR(30) NOT NULL DEFAULT 'included'",
        'billing_error':"TEXT NOT NULL DEFAULT ''",
        'billing_pause_call_id':'BIGINT NOT NULL DEFAULT 0',
        'creation_key':'VARCHAR(160)',
        'creation_hash':"VARCHAR(64) NOT NULL DEFAULT ''",
    }
    for name,ddl in additions.items():
        if name not in columns:
            op.execute(f'ALTER TABLE reports ADD COLUMN {name} {ddl}')
    indexes={index['name'] for index in inspect(bind).get_indexes('reports')}
    if 'ix_reports_paid_over_limit' not in indexes:
        op.create_index('ix_reports_paid_over_limit','reports',['paid_over_limit'])
    if 'ix_reports_billing_status' not in indexes:
        op.create_index('ix_reports_billing_status','reports',['billing_status'])
    if 'ix_reports_creation_key' not in indexes:
        op.create_index('ix_reports_creation_key','reports',['creation_key'],unique=True)


def downgrade():
    bind=op.get_bind(); indexes={index['name'] for index in inspect(bind).get_indexes('reports')}
    for name in ('ix_reports_creation_key','ix_reports_billing_status','ix_reports_paid_over_limit'):
        if name in indexes: op.drop_index(name,table_name='reports')
    for name in ('creation_hash','creation_key','billing_pause_call_id','billing_error','billing_status','price_per_minute','paid_over_limit'):
        op.drop_column('reports',name)
