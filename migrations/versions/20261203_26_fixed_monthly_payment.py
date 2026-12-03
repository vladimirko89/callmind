"""Add fixed monthly billing payment.

Revision ID: 20261203_26
Revises: 20261202_25
"""
from alembic import op
from sqlalchemy import inspect


revision='20261203_26'
down_revision='20261202_25'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    columns={column['name'] for column in inspect(bind).get_columns('transcription_billing_accounts')}
    if 'fixed_monthly_payment' not in columns:
        op.execute('ALTER TABLE transcription_billing_accounts ADD COLUMN fixed_monthly_payment NUMERIC(14,2) NOT NULL DEFAULT 0')


def downgrade():
    bind=op.get_bind()
    columns={column['name'] for column in inspect(bind).get_columns('transcription_billing_accounts')}
    if 'fixed_monthly_payment' in columns:
        op.execute('ALTER TABLE transcription_billing_accounts DROP COLUMN fixed_monthly_payment')
