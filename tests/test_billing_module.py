"""Independent billing API, real transactions and PostgreSQL serialization."""
import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date, timedelta
from decimal import Decimal
from io import BytesIO
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select, func

from test_reports_module import reports
from app.core.database import db
from app.models import User, Operator, MicrophonePoint, MicrophoneConversation
from app.modules.calls.models import Call
from app.modules.settings.service import getset, setset
from app.modules.billing.api import create_router
from app.modules.billing.models import TranscriptionBillingAccount, TranscriptionUsage, BillingTransaction, BillingInvoice, TranscriptionBalanceAdjustment
from app.modules.billing.account import _billing_account, _msk_today, transcription_quota
from app.modules.billing.money import TranscriptionFundsError
from app.modules.billing.transcription import reserve_transcription_usage, consume_transcription_usage
from app.modules.billing.microphones import charge_microphone_conversation
from app.modules.billing.backlog import QuotaBacklog
from app.modules.billing import ledger, invoices


def requisites(s):
    values={'organization_legal_name':'Old customer','organization_legal_address':'Test address',
            'organization_inn':'7701234567','organization_kpp':'770101001','organization_ogrn':'1237700123456',
            'organization_settlement_account':'40702810900000000001','organization_bank_name':'Test bank',
            'organization_correspondent_account':'30101810400000000001','organization_bik':'044525001',
            'organization_director_name':'Test director','organization_contract_number':'КМ-0099',
            'invoice_provider_name':'Old provider','invoice_provider_short_name':'Provider',
            'invoice_provider_legal_address':'Provider address','invoice_provider_inn':'250100000001',
            'invoice_provider_ogrn':'325250100000001','invoice_provider_settlement_account':'40802810900000000001',
            'invoice_provider_bank_name':'Provider bank','invoice_provider_correspondent_account':'30101810400000000002',
            'invoice_provider_bik':'040507001'}
    for key,value in values.items():setset(s,key,value)


@pytest.fixture
def billing(reports):
    with reports.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1); account.used_seconds=0; account.package_price=Decimal('1')
        account.package_charged_amount=0; account.price_within_limit=Decimal('0.333333')
        setset(s,'total_minutes_limit','3'); requisites(s); s.commit()
    def session_dependency():
        with reports.sessions() as s:yield s
    app=FastAPI();app.include_router(create_router());app.dependency_overrides[db]=session_dependency
    client=TestClient(app);client.cookies.set('session',reports.tokens['admin'])
    try:yield SimpleNamespace(client=client,sessions=reports.sessions,ids=reports.ids,tokens=reports.tokens)
    finally:client.close()


def payment(billing,kind,amount,key=None):
    response=billing.client.post('/api/billing/'+kind,json={'amount':amount,'idempotency_key':key or uuid4().hex})
    assert response.status_code==200,response.text
    return response.json()


def test_credit_debit_and_replay_keep_ledger_and_account_consistent(billing):
    key=uuid4().hex; first=payment(billing,'credit','25.123456',key)
    repeat=payment(billing,'credit','99',key)
    assert repeat['replayed'] and repeat['transaction_id']==first['transaction_id']
    assert repeat['balance']==125.123456
    payment(billing,'debit','10')
    response=billing.client.post('/api/billing/debit',json={'amount':'999','idempotency_key':uuid4().hex})
    assert response.status_code==409
    with billing.sessions() as s:
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('115.123456')
        rows=s.scalars(select(BillingTransaction).order_by(BillingTransaction.id)).all()
        assert len(rows)==2 and rows[1].balance_before==rows[0].balance_after
        assert all(row.reference_id==row.id for row in rows)


def test_roles_history_visibility_and_invoice_access(billing):
    payment(billing,'credit',10)
    billing.client.cookies.set('session',billing.tokens['supervisor'])
    assert billing.client.get('/api/billing/history').json()['items'][0]['can_delete'] is False
    for path in ['credit','debit','history/reverse']:
        assert billing.client.post('/api/billing/'+path,json={}).status_code==403
    assert billing.client.post('/api/billing/invoices',json={'amount':20,'idempotency_key':uuid4().hex}).status_code==200
    billing.client.cookies.set('session',billing.tokens['analyst'])
    assert billing.client.get('/api/billing/history').status_code==403
    assert billing.client.post('/api/billing/invoices',json={}).status_code==403
    assert billing.client.get('/api/billing/invoices/1/pdf').status_code==403
    billing.client.cookies.clear()
    assert billing.client.get('/api/billing/history').status_code==401


def test_reversal_rechecks_daily_amount_and_preserves_original_entries(billing):
    payment(billing,'credit',25);payment(billing,'debit',10)
    payload={'day':_msk_today().isoformat(),'category':'manual_credit','amount_delta':25,'idempotency_key':uuid4().hex}
    payment(billing,'credit',1)
    assert billing.client.post('/api/billing/history/reverse',json=payload).status_code==409
    payload['amount_delta']=26
    response=billing.client.post('/api/billing/history/reverse',json=payload)
    assert response.status_code==200 and response.json()['balance']==90
    assert billing.client.post('/api/billing/history/reverse',json=payload).json()['replayed']
    history=billing.client.get('/api/billing/history?page=999&page_size=1').json()
    assert history['page']==1 and history['total']==1 and history['items'][0]['category']=='manual_debit'
    with billing.sessions() as s:
        assert s.scalar(select(func.count(BillingTransaction.id)))==4
        assert s.get(TranscriptionBillingAccount,1).balance==90


def test_history_preserves_moscow_day_legacy_adjustments_and_usage(billing):
    with billing.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'))
        s.add(TranscriptionUsage(call_id=billing.ids.first,period_start=date(2026,1,1),seconds=30,status='reserved',
                                charged_amount=Decimal('0.5'),created_at=datetime(2026,1,1,21,30)))
        s.add(TranscriptionBalanceAdjustment(user_id=user.id,balance_before=100,balance_after=105,delta=5,created_at=datetime(2026,1,1,21,30)))
        s.add(BillingTransaction(account_id=1,idempotency_key=uuid4().hex,kind='manual_credit',category='manual_credit',
            reference_type='fixture',reference_id=0,amount_delta=2,balance_before=105,balance_after=107,
            effective_day=date(2026,1,1),created_at=datetime(2026,1,1,21,30)))
        s.commit()
    rows=billing.client.get('/api/billing/history?date_from=2026-01-01&date_to=2026-01-02').json()['items']
    values={(x['day'],x['category']):x for x in rows}
    assert values[('2026-01-02','transcription')]['amount_delta']==-0.5
    assert values[('2026-01-02','transcription')]['minutes']==0.5
    assert values[('2026-01-02','legacy_adjustment')]['amount_delta']==5
    assert values[('2026-01-01','manual_credit')]['amount_delta']==2


def test_invoice_replay_numbering_snapshot_pdf_and_no_automatic_credit(billing):
    payload={'amount':'12.345','idempotency_key':uuid4().hex}
    response=billing.client.post('/api/billing/invoices',json=payload)
    assert response.status_code==200,response.text
    created=response.json(); assert created['number']=='КМ-0099' and created['next_number']=='КМ-0100' and created['amount']==12.35
    assert billing.client.post('/api/billing/invoices',json=payload).json()['replayed']
    with billing.sessions() as s:
        setset(s,'organization_legal_name','New customer');setset(s,'invoice_provider_name','New provider');s.commit()
        assert s.get(TranscriptionBillingAccount,1).balance==100
        assert s.scalar(select(func.count(BillingTransaction.id)))==0
        assert s.scalar(select(func.count(BillingInvoice.id)))==1
    pdf=billing.client.get(f"/api/billing/invoices/{created['id']}/pdf")
    assert pdf.status_code==200 and pdf.headers['cache-control']=='private, no-store'
    assert pdf.headers['content-type']=='application/pdf'
    text='\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(pdf.content)).pages)
    assert 'Old customer' in text and 'Old provider' in text and 'New customer' not in text


def test_invoice_failure_does_not_consume_number_or_create_partial_record(billing):
    with billing.sessions() as s:setset(s,'invoice_provider_inn','');s.commit()
    response=billing.client.post('/api/billing/invoices',json={'amount':100,'idempotency_key':uuid4().hex})
    assert response.status_code==422
    with billing.sessions() as s:
        assert getset(s,'organization_contract_number')=='КМ-0099'
        assert s.scalar(select(func.count(BillingInvoice.id)))==0
    assert billing.client.get('/api/billing/invoices/999999/pdf').status_code==404


def test_reservations_consume_exact_package_and_replay_in_new_session(billing):
    with billing.sessions() as s:
        call=s.get(Call,billing.ids.first); first=reserve_transcription_usage(s,call); ident=first.id
        assert first.charged_amount==Decimal('0.333333');s.commit()
    with billing.sessions() as s:
        call=s.get(Call,billing.ids.first); assert reserve_transcription_usage(s,call).id==ident
        consume_transcription_usage(s,call)
        second=reserve_transcription_usage(s,s.get(Call,billing.ids.second))
        assert second.charged_amount==Decimal('0.666667');s.commit()
        assert s.get(TranscriptionBillingAccount,1).balance==99
        assert s.get(TranscriptionBillingAccount,1).package_charged_amount==1
        assert s.get(TranscriptionUsage,ident).status=='consumed'


def test_failed_reservation_and_rollback_leave_balance_and_usage_unchanged(billing):
    with billing.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1);account.balance=Decimal('0.1');s.commit()
        with pytest.raises(TranscriptionFundsError):reserve_transcription_usage(s,s.get(Call,billing.ids.first))
        s.rollback();assert account.used_seconds==0
        account.balance=100;s.commit()
        reserve_transcription_usage(s,s.get(Call,billing.ids.first));s.rollback()
        assert account.balance==100 and account.used_seconds==0
        assert s.scalar(select(func.count(TranscriptionUsage.id)))==0


def test_legacy_quota_and_fixed_payment_renewal_keep_their_existing_rules(billing):
    with billing.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1);account.configured=False;account.used_seconds=180;s.commit()
        with pytest.raises(TranscriptionFundsError):reserve_transcription_usage(s,s.get(Call,billing.ids.first))
        s.rollback();assert account.balance==100
        account.configured=True;account.fixed_monthly_payment=Decimal('7.5');account.next_renewal_date=_msk_today();s.commit()
        _billing_account(s,lock=True);s.commit()
    with billing.sessions() as s:
        quota=transcription_quota(s);s.commit()
        assert quota['balance']==92.5 and quota['used_seconds']==0
        assert s.scalar(select(func.count(BillingTransaction.id)).where(BillingTransaction.kind=='fixed_monthly_payment'))==1


def test_microphone_charge_preserves_snapshot_and_retries_after_top_up(billing):
    with billing.sessions() as s:
        point=MicrophonePoint(name='Billing fixture');s.add(point);s.flush()
        conversation=MicrophoneConversation(point_id=point.id,started_at=datetime.utcnow(),billable_characters=2000,
                                           price_per_1000_characters=Decimal('60'))
        s.add(conversation);s.commit();ident=conversation.id
        assert not charge_microphone_conversation(s,conversation)
        assert conversation.billing_status=='awaiting_balance';s.commit()
    payment(billing,'credit',50)
    with billing.sessions() as s:
        row=s.get(MicrophoneConversation,ident);assert charge_microphone_conversation(s,row);s.commit()
    with billing.sessions() as s:
        row=s.get(MicrophoneConversation,ident);assert charge_microphone_conversation(s,row);s.commit()
        assert row.charged_amount==120 and s.get(TranscriptionBillingAccount,1).balance==30
        assert s.scalar(select(func.count(BillingTransaction.id)).where(BillingTransaction.kind=='microphone_conversation_charge'))==1


def test_backlog_keeps_provider_and_operator_filter_and_reservation(billing,tmp_path):
    audio=tmp_path/'call.wav';audio.write_bytes(b'fixture')
    with billing.sessions() as s:
        call=s.get(Call,billing.ids.first);call.status='quota_exhausted';call.recording_id='one'
        other=s.get(Call,billing.ids.second);other.status='quota_exhausted';other.recording_id='two';other.external_id='beeline-fixture'
        setset(s,'telephony_provider','mango');s.commit()
    downloader=AsyncMock(return_value=str(audio));enqueue=Mock()
    backlog=QuotaBacklog(download_telephony_recording=downloader,enqueue_analysis=enqueue)
    with billing.sessions() as s:
        assert asyncio.run(backlog.process_quota_backlog(s))==1;s.commit()
        assert s.get(Call,billing.ids.first).audio_size_bytes==7
        assert s.get(Call,billing.ids.second).status=='quota_exhausted'
    downloader.assert_awaited_once();enqueue.assert_called_once()
    with billing.sessions() as s:
        s.get(Call,billing.ids.first).status='quota_exhausted';s.get(Operator,billing.ids.anna).analysis_enabled=False;s.commit()
        assert asyncio.run(backlog.process_quota_backlog(s))==0
        assert s.get(Call,billing.ids.first).status=='operator_disabled'


@pytest.mark.skipif(not os.getenv('CALLMIND_TEST_POSTGRES_URL'),reason='Requires PostgreSQL row locks')
@pytest.mark.parametrize('operation',['credit','debit','reservation','invoice','distinct_invoices'])
def test_concurrent_requests_serialize_without_duplicate_money_usage_or_numbers(billing,operation):
    barrier=Barrier(2);key=uuid4().hex
    def execute(index):
        with billing.sessions() as s:
            user=s.scalar(select(User).where(User.role=='admin'))
            call=s.get(Call,billing.ids.first);barrier.wait(timeout=10)
            if operation=='reservation':
                result=reserve_transcription_usage(s,call).id;s.commit();return result
            if operation in ('invoice','distinct_invoices'):
                return invoices.billing_invoice_create({'amount':10,'idempotency_key':key+str(index) if operation=='distinct_invoices' else key},u=user,s=s)['number']
            method=ledger.billing_credit if operation=='credit' else ledger.billing_debit
            return method({'amount':10,'idempotency_key':key},u=user,s=s)['transaction_id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(execute,i) for i in range(2)]
        results=[f.result(timeout=30) for f in futures]
    with billing.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1)
        if operation=='distinct_invoices':
            assert sorted(results)==['КМ-0099','КМ-0100'] and getset(s,'organization_contract_number')=='КМ-0101'
        else:assert results[0]==results[1]
        if operation in ('credit','debit'):
            assert account.balance==(110 if operation=='credit' else 90)
            assert s.scalar(select(func.count(BillingTransaction.id)))==1
        elif operation=='reservation':
            assert account.balance==Decimal('99.666667') and account.used_seconds==60
            assert s.scalar(select(func.count(TranscriptionUsage.id)))==1
        else:
            assert account.balance==100
            assert s.scalar(select(func.count(BillingInvoice.id)))==(2 if operation=='distinct_invoices' else 1)
