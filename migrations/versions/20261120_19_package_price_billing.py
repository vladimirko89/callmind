"""Make package price authoritative for transcription billing.

Revision ID: 20261120_19
Revises: 20261120_18
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from alembic import op
from sqlalchemy import inspect, text


revision = '20261120_19'
down_revision = '20261120_18'
branch_labels = None
depends_on = None

MONEY = Decimal('0.000001')


def _decimal(value):
    try:
        number = Decimal(str(value or 0))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0')
    return number if number.is_finite() else Decimal('0')


def _limit_minutes(bind):
    row = bind.execute(text("SELECT value FROM settings WHERE key='total_minutes_limit'")).first()
    return max(Decimal('0'), _decimal(row[0] if row else 0))


def upgrade():
    bind = op.get_bind()
    columns = {column['name'] for column in inspect(bind).get_columns('transcription_billing_accounts')}
    additions = {
        'package_price': 'NUMERIC(14,2) NOT NULL DEFAULT 0',
        'package_charged_amount': 'NUMERIC(14,6) NOT NULL DEFAULT 0',
        'package_pricing_base_seconds': 'BIGINT NOT NULL DEFAULT 0',
        'package_pricing_base_amount': 'NUMERIC(14,6) NOT NULL DEFAULT 0',
    }
    for name, ddl in additions.items():
        if name not in columns:
            op.execute(f'ALTER TABLE transcription_billing_accounts ADD COLUMN {name} {ddl}')

    limit = _limit_minutes(bind)
    limit_seconds = max(0, int((limit * Decimal(60)).to_integral_value(rounding=ROUND_HALF_UP)))
    rows = bind.execute(text('''
        SELECT id, price_within_limit, used_seconds, package_price,
               package_charged_amount, package_pricing_base_seconds, package_pricing_base_amount
        FROM transcription_billing_accounts
    ''')).mappings().all()
    for row in rows:
        legacy_price = max(Decimal('0'), _decimal(row['price_within_limit']))
        package_price = max(Decimal('0'), _decimal(row['package_price']))
        if package_price == 0 and legacy_price > 0 and limit > 0:
            package_price = (legacy_price * limit).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        used_seconds = max(0, int(row['used_seconds'] or 0))
        used_within = min(used_seconds, limit_seconds) if limit_seconds > 0 else 0
        charged = max(Decimal('0'), _decimal(row['package_charged_amount']))
        if charged == 0 and used_within > 0 and legacy_price > 0:
            charged = (Decimal(used_within) * legacy_price / Decimal(60)).quantize(MONEY, rounding=ROUND_HALF_UP)
        charged = min(package_price, charged) if package_price > 0 else Decimal('0')
        base_seconds = max(0, int(row['package_pricing_base_seconds'] or 0))
        base_amount = max(Decimal('0'), _decimal(row['package_pricing_base_amount']))
        if base_seconds == 0 and used_within > 0:
            base_seconds = used_within
            base_amount = charged
        bind.execute(text('''
            UPDATE transcription_billing_accounts
            SET package_price=:package_price,
                package_charged_amount=:charged,
                package_pricing_base_seconds=:base_seconds,
                package_pricing_base_amount=:base_amount
            WHERE id=:id
        '''), {
            'id': row['id'], 'package_price': format(package_price, 'f'), 'charged': format(charged, 'f'),
            'base_seconds': base_seconds, 'base_amount': format(base_amount, 'f'),
        })


def downgrade():
    bind = op.get_bind()
    limit = _limit_minutes(bind)
    if limit > 0:
        rows = bind.execute(text('SELECT id,package_price FROM transcription_billing_accounts')).mappings().all()
        for row in rows:
            price = (_decimal(row['package_price']) / limit).quantize(MONEY, rounding=ROUND_HALF_UP)
            bind.execute(text('UPDATE transcription_billing_accounts SET price_within_limit=:price WHERE id=:id'),
                         {'price': format(price, 'f'), 'id': row['id']})
    for name in ('package_pricing_base_amount', 'package_pricing_base_seconds', 'package_charged_amount', 'package_price'):
        op.execute(f'ALTER TABLE transcription_billing_accounts DROP COLUMN {name}')
