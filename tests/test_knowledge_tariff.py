from decimal import Decimal
import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from tests.test_knowledge_base import knowledge
from app.modules.knowledge_base import tariff
from app.modules.knowledge_base.models import KnowledgeCharge
from app.modules.billing.account import _billing_account
from app.modules.billing.models import BillingTransaction
from app.modules.settings.service import setset


def test_tariff_charges_actual_tokens_and_refunds_reservation(knowledge, monkeypatch):
    _, _, sessions = knowledge
    with sessions() as s:
        setset(s, 'knowledge_price_per_1000', '10')
        account = _billing_account(s, lock=True)
        account.balance = Decimal('1000')
        s.commit()
        def send(url, **kwargs):
            return httpx.Response(200, json={'usage': {'prompt_tokens': 100, 'completion_tokens': 20}},
                                  request=httpx.Request('POST', url))
        monkeypatch.setattr(tariff.httpx, 'post', send)
        post = tariff.make_post(s, 1, 'chat')
        post('https://example.test', json={'messages': [{'content': 'Question'}]})
        assert _billing_account(s).balance == Decimal('998.8')
        charge = s.scalar(select(KnowledgeCharge))
        assert charge.charged == Decimal('1.2') and charge.status == 'charged'
        entries = list(s.scalars(select(BillingTransaction)))
        assert sum(e.amount_delta for e in entries) == Decimal('-1.2')


def test_tariff_rejects_insufficient_balance_and_refunds_failure(knowledge, monkeypatch):
    _, _, sessions = knowledge
    with sessions() as s:
        setset(s, 'knowledge_price_per_1000', '10')
        account = _billing_account(s, lock=True)
        account.balance = Decimal('0')
        s.commit()
        post = tariff.make_post(s, 1, 'check')
        with pytest.raises(HTTPException) as exc:
            post('https://example.test', json={})
        assert exc.value.status_code == 402
        account = _billing_account(s, lock=True)
        account.balance = Decimal('1000')
        s.commit()
        def fail(*args, **kwargs):
            raise httpx.ConnectError('offline')
        monkeypatch.setattr(tariff.httpx, 'post', fail)
        with pytest.raises(httpx.ConnectError):
            post('https://example.test', json={})
        assert _billing_account(s).balance == Decimal('1000')
