"""Meter cloud knowledge requests against the shared billing balance."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import httpx
from fastapi import HTTPException
from sqlalchemy import select
from app.modules.settings.service import getset
from app.modules.billing.account import _billing_account, _msk_today
from app.modules.billing.money import _money
from app.modules.billing.models import BillingTransaction
from .models import KnowledgeCharge


def tariff(s):
    return Decimal(getset(s, 'knowledge_price_per_1000', '0'))


def amount_for(tokens, price):
    return _money(Decimal(tokens) * price / Decimal(1000))


def finish(s, charge, input_tokens=0, output_tokens=0, status='charged'):
    account = _billing_account(s, lock=True)
    s.refresh(charge, with_for_update=True)
    if charge.status != 'reserved':
        return
    actual = min(charge.reserved, amount_for(input_tokens + output_tokens, charge.price_per_1000))
    refund = _money(charge.reserved - actual)
    before = _money(account.balance)
    account.balance = _money(before + refund)
    account.updated_at = datetime.utcnow()
    if refund:
        s.add(BillingTransaction(account_id=1, idempotency_key=f'knowledge:{charge.id}:refund',
            kind='knowledge_refund', category='knowledge', reference_type='knowledge_charge',
            reference_id=charge.id, amount_delta=refund, balance_before=before,
            balance_after=account.balance, effective_day=_msk_today()))
    charge.input_tokens, charge.output_tokens = input_tokens, output_tokens
    charge.charged, charge.status = actual, status
    s.commit()


def make_post(s, user_id, kind, transport=None):
    price = tariff(s)
    if not price:
        return None

    def post(url, **kwargs):
        payload = kwargs['json']
        # Bound the completion and reserve conservatively using UTF-8 bytes.
        payload['max_tokens'] = 2048
        upper = len(json.dumps(payload, ensure_ascii=False).encode('utf-8')) + 4096 + 2048
        reserve = amount_for(upper, price)
        account = _billing_account(s, lock=True)
        before = _money(account.balance)
        if before < reserve:
            s.rollback()
            raise HTTPException(402, 'Недостаточно средств для запроса базы знаний')
        account.balance = _money(before - reserve)
        account.updated_at = datetime.utcnow()
        charge = KnowledgeCharge(user_id=user_id, kind=kind, price_per_1000=price,
                                 reserved=reserve, charged=0)
        s.add(charge)
        s.flush()
        s.add(BillingTransaction(account_id=1, idempotency_key=f'knowledge:{charge.id}:reserve',
            kind='knowledge_reserve', category='knowledge', reference_type='knowledge_charge',
            reference_id=charge.id, amount_delta=-reserve, balance_before=before,
            balance_after=account.balance, effective_day=_msk_today(), created_by_user_id=user_id))
        s.commit()
        try:
            response = (transport or httpx.post)(url, **kwargs)
            response.raise_for_status()
            usage = response.json().get('usage') or {}
            if 'prompt_tokens' not in usage or 'completion_tokens' not in usage:
                finish(s, charge, status='unmetered')
            else:
                finish(s, charge, max(0, int(usage['prompt_tokens'])),
                       max(0, int(usage['completion_tokens'])))
            return response
        except Exception:
            s.rollback()
            finish(s, charge, status='refunded')
            raise
    return post


def recover(s):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    rows = list(s.scalars(select(KnowledgeCharge).where(KnowledgeCharge.status == 'reserved',
                                                       KnowledgeCharge.created_at < cutoff)))
    for row in rows:
        finish(s, row, status='refunded')
    return bool(rows)
