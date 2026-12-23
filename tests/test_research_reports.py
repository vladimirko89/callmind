import importlib.util
import os
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

os.environ.setdefault('DATABASE_URL','sqlite:////tmp/callmind_research_report_tests.sqlite3')
os.environ.setdefault('COOKIE_SECURE','0')

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main as m
from app import research_reports as rr
from app.modules.research import analytics as research_analytics


class ResearchHelperTests(unittest.TestCase):
    def test_category_normalization_is_bounded_unique_and_stable(self):
        raw=[
            {'name':'  Цена  ','description':'  Клиент считает цену высокой  '},
            {'name':'цена','description':'Дубликат'},
            {'name':'','description':'Пустое название'},
            {'name':'Не удалось определить','description':'Системная категория'},
            {'name':'Нет доверия','description':'Клиент сомневается в компании'},
        ]
        self.assertEqual(rr.normalize_categories(raw),[
            {'key':'c1','name':'Цена','description':'Клиент считает цену высокой'},
            {'key':'c2','name':'Нет доверия','description':'Клиент сомневается в компании'},
        ])
        with self.assertRaises(ValueError):
            rr.validate_categories([{'name':'Одна','description':'Недостаточно'}])

    def test_redaction_masks_contacts_and_payment_identifiers(self):
        text='Позвоните +7 (999) 123-45-67, почта test.user@example.ru, карта 4111 1111 1111 1111.'
        redacted=rr.redact_transcript(text)
        self.assertNotIn('999',redacted); self.assertNotIn('example.ru',redacted); self.assertNotIn('4111',redacted)
        self.assertIn('[ТЕЛЕФОН]',redacted); self.assertIn('[EMAIL]',redacted); self.assertIn('[РЕКВИЗИТЫ]',redacted)

    def test_classification_rejects_hallucinated_ids_categories_and_quotes(self):
        categories=rr.validate_categories([
            {'name':'Цена','description':'Возражение по цене'},
            {'name':'Срок','description':'Возражение по сроку'},
        ])
        transcripts={1:'Клиент сказал: для меня это слишком дорого.',2:'Клиент уточнил срок поставки.'}
        payload={'results':[
            {'call_id':1,'relevant':True,'category_key':'c1','confidence':2,'reason':'Цена','evidence':'для меня это слишком дорого'},
            {'call_id':2,'relevant':True,'category_key':'c2','confidence':0.8,'reason':'Срок','evidence':'выдуманная цитата'},
            {'call_id':999,'relevant':True,'category_key':'c1','confidence':1,'reason':'Чужой звонок','evidence':'что-то длинное'},
        ]}
        parsed=rr.parse_classification(payload,transcripts=transcripts,categories=categories)
        self.assertEqual(set(parsed),{1,2})
        self.assertTrue(parsed[1]['relevant']); self.assertEqual(parsed[1]['category_key'],'c1'); self.assertEqual(parsed[1]['confidence'],1.0)
        self.assertFalse(parsed[2]['relevant']); self.assertEqual(parsed[2]['category_key'],rr.UNDETERMINED_KEY); self.assertEqual(parsed[2]['evidence'],'')


class ResearchApiTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.s=Session(self.engine)
        self.admin=m.User(id=1,email='research-admin@test.local',name='Администратор',role='admin',password_hash='x')
        self.supervisor=m.User(id=2,email='research-supervisor@test.local',name='Руководитель',role='supervisor',password_hash='x')
        self.analyst=m.User(id=3,email='research-analyst@test.local',name='Аналитик',role='analyst',password_hash='x')
        self.operator=m.Operator(id=1,name='Оператор Один',extension='101',analysis_enabled=True)
        self.disabled_operator=m.Operator(id=2,name='Отключённый оператор',extension='102',analysis_enabled=False)
        today=m._msk_today()
        self.account=m.TranscriptionBillingAccount(id=1,balance=Decimal('1000'),price_within_limit=Decimal('0.33'),
            price_over_limit=Decimal('0.50'),period_start=today,next_renewal_date=today+timedelta(days=30),renewal_day=1,
            used_seconds=321,configured=True)
        self.s.add_all([self.admin,self.supervisor,self.analyst,self.operator,self.disabled_operator,
                        self.account,m.Setting(key='research_enabled',value='1'),m.Setting(key='deepseek_api_key',value='test-key'),
                        m.Setting(key='research_report_price_per_minute',value='0.15')])
        started=datetime.combine(today-timedelta(days=1),datetime.min.time())+timedelta(hours=9)
        self.s.add_all([
            m.Call(id=1,external_id='research-1',operator_id=1,started_at=started,duration=60,status='processed',analysis_progress=100,analysis_version=4,transcript='Клиент отказался из-за высокой цены.'),
            m.Call(id=2,external_id='research-2',operator_id=1,started_at=started+timedelta(hours=1),duration=90,status='processed',analysis_progress=100,analysis_version=4,transcript='Клиент попросил перезвонить позднее.'),
            m.Call(id=3,external_id='research-unprocessed',operator_id=1,started_at=started,duration=100,status='processing',analysis_progress=40,analysis_version=4,transcript='Этот звонок ещё обрабатывается.'),
            m.Call(id=4,external_id='research-disabled',operator_id=2,started_at=started,duration=100,status='processed',analysis_progress=100,analysis_version=4,transcript='Отключённый оператор.'),
        ])
        self.s.commit()
        m.app.dependency_overrides[m.db]=lambda:self.s
        m.app.dependency_overrides[m.current_user]=lambda:self.admin
        self.client=TestClient(m.app)
        self.payload={'name':'Причины отказов','question':'Почему клиенты отказываются от предложения компании?',
                      'date_from':(today-timedelta(days=2)).isoformat(),'date_to':today.isoformat(),
                      'direction':'','operator_ids':[],'group_id':0,'paid_service_consent':True}

    def tearDown(self):
        m.app.dependency_overrides.clear(); self.client.close(); self.s.close(); self.engine.dispose()

    def preview(self):
        response=self.client.post('/api/research/preview',json=self.payload)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def create(self,key='research-idempotency-key-0001'):
        preview=self.preview(); payload={**self.payload,'scope_hash':preview['scope_hash'],'quote_hash':preview['quote_hash'],'idempotency_key':key}
        response=self.client.post('/api/research',json=payload)
        self.assertEqual(response.status_code,200,response.text)
        return response.json(),payload

    def test_preview_and_create_snapshot_only_ready_enabled_calls(self):
        preview=self.preview()
        self.assertEqual(preview['call_count'],2); self.assertEqual(preview['seconds'],150); self.assertEqual(preview['minutes'],2.5)
        self.assertEqual(preview['price_per_minute'],.15); self.assertEqual(preview['amount'],.375)
        self.assertEqual(preview['balance'],1000); self.assertEqual(preview['balance_after'],999.625); self.assertTrue(preview['sufficient'])
        result,_=self.create()
        self.assertFalse(result['replayed']); report_id=result['report']['id']
        report=self.s.get(m.ResearchReport,report_id)
        self.assertEqual(report.status,'classification_queued'); self.assertEqual(report.pipeline_version,2); self.assertEqual(report.eligible_call_count,2)
        order=self.s.scalar(select(m.ResearchReportOrder).where(m.ResearchReportOrder.research_report_id==report_id))
        self.assertIsNotNone(order); self.assertEqual(order.eligible_seconds,150); self.assertEqual(order.price_per_minute,Decimal('0.150000'))
        self.assertEqual(order.reserved_amount,Decimal('0.375000')); self.assertEqual(order.balance_before,Decimal('1000.000000'))
        self.assertEqual(order.balance_after,Decimal('999.625000'))
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('999.625000')); self.assertEqual(self.account.used_seconds,321)
        txn=self.s.scalar(select(m.BillingTransaction).where(m.BillingTransaction.reference_type=='research_report_order',m.BillingTransaction.reference_id==order.id))
        self.assertIsNotNone(txn); self.assertEqual(txn.kind,'research_report_reserve'); self.assertEqual(txn.amount_delta,Decimal('-0.375000'))
        rows=self.s.scalars(select(m.ResearchReportCall).where(m.ResearchReportCall.research_report_id==report_id).order_by(m.ResearchReportCall.source_call_id)).all()
        self.assertEqual([x.source_call_id for x in rows],[1,2]); self.assertEqual({x.status for x in rows},{'queued'})

    def test_create_is_idempotent_and_detects_changed_payload(self):
        first,payload=self.create('research-idempotency-key-0002')
        self.s.get(m.Setting,'research_report_price_per_minute').value='0.20'
        today=m._msk_today(); self.s.add(m.Call(id=5,external_id='research-idempotency-new',operator_id=1,
            started_at=datetime.combine(today,datetime.min.time())+timedelta(hours=8),duration=45,status='processed',
            analysis_progress=100,analysis_version=4,transcript='Новый разговор не должен нарушать повтор уже созданного заказа.'))
        self.s.commit()
        replay=self.client.post('/api/research',json=payload)
        self.assertEqual(replay.status_code,200,replay.text); self.assertTrue(replay.json()['replayed'])
        self.assertEqual(replay.json()['report']['id'],first['report']['id'])
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('999.625000'))
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportOrder.id))),1)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id)).where(m.BillingTransaction.kind=='research_report_reserve')),1)
        conflict=self.client.post('/api/research',json={**payload,'name':'Иное исследование'})
        self.assertEqual(conflict.status_code,409,conflict.text)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReport.id))),1)

    def test_scope_hash_detects_call_added_after_preview(self):
        preview=self.preview(); today=m._msk_today()
        self.s.add(m.Call(id=5,external_id='research-new',operator_id=1,started_at=datetime.combine(today,datetime.min.time())+timedelta(hours=8),duration=45,status='processed',analysis_progress=100,analysis_version=4,transcript='Новый разговор изменяет выборку.'))
        self.s.commit()
        response=self.client.post('/api/research',json={**self.payload,'scope_hash':preview['scope_hash'],'quote_hash':preview['quote_hash'],'idempotency_key':'research-scope-change-key-0001'})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReport.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('1000.000000')); self.assertEqual(self.account.used_seconds,321)

    def test_insufficient_balance_creates_nothing_and_does_not_touch_usage(self):
        self.account.balance=Decimal('0.10'); before_used=self.account.used_seconds; self.s.commit()
        preview=self.preview(); self.assertFalse(preview['sufficient']); self.assertEqual(preview['amount'],.375)
        response=self.client.post('/api/research',json={**self.payload,'scope_hash':preview['scope_hash'],'quote_hash':preview['quote_hash'],
            'idempotency_key':'research-insufficient-key-0001'})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReport.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('0.100000')); self.assertEqual(self.account.used_seconds,before_used)

    def test_price_change_invalidates_quote_without_charging(self):
        preview=self.preview(); setting=self.s.get(m.Setting,'research_report_price_per_minute'); setting.value='0.20'; self.s.commit()
        response=self.client.post('/api/research',json={**self.payload,'scope_hash':preview['scope_hash'],'quote_hash':preview['quote_hash'],
            'idempotency_key':'research-price-change-key-0001'})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReport.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('1000.000000')); self.assertEqual(self.account.used_seconds,321)

    def test_create_requires_current_quote_hash_without_charging(self):
        preview=self.preview()
        response=self.client.post('/api/research',json={**self.payload,'scope_hash':preview['scope_hash'],
            'idempotency_key':'research-missing-quote-key-0001'})
        self.assertEqual(response.status_code,422,response.text)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReport.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('1000.000000')); self.assertEqual(self.account.used_seconds,321)

    def test_create_requires_explicit_paid_service_consent(self):
        preview=self.preview(); payload={**self.payload,'scope_hash':preview['scope_hash'],'quote_hash':preview['quote_hash'],
            'idempotency_key':'research-no-consent-key-0001'}; payload.pop('paid_service_consent')
        missing=self.client.post('/api/research',json=payload)
        self.assertEqual(missing.status_code,422,missing.text)
        refused=self.client.post('/api/research',json={**payload,'paid_service_consent':False})
        self.assertEqual(refused.status_code,422,refused.text)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReport.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('1000.000000'))

    def test_detail_shows_saved_period_direction_and_selected_operator_names(self):
        self.payload={**self.payload,'direction':'incoming','operator_ids':[self.operator.id]}
        created,_=self.create('research-filter-summary-key-0001'); report_id=created['report']['id']
        detail=self.client.get(f'/api/research/{report_id}')
        self.assertEqual(detail.status_code,200,detail.text); filters=detail.json()['filters']
        self.assertEqual(filters['date_from'],self.payload['date_from']); self.assertEqual(filters['date_to'],self.payload['date_to'])
        self.assertEqual(filters['direction'],'incoming'); self.assertEqual(filters['direction_label'],'Входящие')
        self.assertEqual(filters['operator_ids'],[self.operator.id]); self.assertEqual(filters['operator_names'],[self.operator.name])
        self.assertFalse(filters['all_operators'])

    def test_ready_settlement_captures_full_reserve_without_second_debit(self):
        created,_=self.create('research-ready-settlement-key-0001'); report=self.s.get(m.ResearchReport,created['report']['id'])
        rows=self.s.scalars(select(m.ResearchReportCall).where(m.ResearchReportCall.research_report_id==report.id)).all()
        for row in rows:
            row.status='done'; row.relevant=True
        report.status='ready'; report.processed_count=len(rows); report.relevant_count=len(rows); report.finished_at=datetime.utcnow()
        order=m._settle_research_order(self.s,report); self.s.commit()
        self.assertEqual(order.captured_amount,Decimal('0.375000')); self.assertEqual(order.refunded_amount,Decimal('0.000000'))
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('999.625000')); self.assertEqual(self.account.used_seconds,321)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),1)
        m._settle_research_order(self.s,report); self.s.commit(); self.s.refresh(self.account)
        self.assertEqual(self.account.balance,Decimal('999.625000')); self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),1)

    def test_partial_settlement_refunds_only_unprocessed_seconds_once(self):
        created,_=self.create('research-partial-settlement-key-0001'); report=self.s.get(m.ResearchReport,created['report']['id'])
        rows=self.s.scalars(select(m.ResearchReportCall).where(m.ResearchReportCall.research_report_id==report.id).order_by(m.ResearchReportCall.source_call_id)).all()
        rows[0].status='done'; rows[0].relevant=True; rows[1].status='failed'
        report.status='ready_partial'; report.processed_count=1; report.failed_count=1; report.finished_at=datetime.utcnow()
        order=m._settle_research_order(self.s,report); self.s.commit()
        self.assertEqual(order.captured_amount,Decimal('0.150000')); self.assertEqual(order.refunded_amount,Decimal('0.225000'))
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('999.850000')); self.assertEqual(self.account.used_seconds,321)
        refunds=self.s.scalars(select(m.BillingTransaction).where(m.BillingTransaction.kind=='research_report_refund')).all()
        self.assertEqual(len(refunds),1); self.assertEqual(refunds[0].amount_delta,Decimal('0.225000'))
        m._settle_research_order(self.s,report); self.s.commit(); self.s.refresh(self.account)
        self.assertEqual(self.account.balance,Decimal('999.850000'))
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id)).where(m.BillingTransaction.kind=='research_report_refund')),1)

    def test_delete_before_category_approval_refunds_and_keeps_journal_snapshot(self):
        created,_=self.create('research-cancel-refund-key-0001'); report_id=created['report']['id']
        report=self.s.get(m.ResearchReport,report_id); report.status='awaiting_categories'; report.stage='Ожидает подтверждения категорий'; self.s.commit()
        deleted=self.client.delete(f'/api/research/{report_id}')
        self.assertEqual(deleted.status_code,200,deleted.text)
        self.s.expire_all(); self.assertIsNone(self.s.get(m.ResearchReport,report_id))
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportCall.id)).where(m.ResearchReportCall.research_report_id==report_id)),0)
        order=self.s.scalar(select(m.ResearchReportOrder).where(m.ResearchReportOrder.research_report_id_snapshot==report_id))
        self.assertIsNotNone(order); self.assertIsNone(order.research_report_id); self.assertEqual(order.status,'cancelled')
        self.assertEqual(order.captured_amount,Decimal('0.000000')); self.assertEqual(order.refunded_amount,Decimal('0.375000'))
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('1000.000000')); self.assertEqual(self.account.used_seconds,321)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),2)
        journal=self.client.get('/api/research-settings').json()
        self.assertEqual(journal['total'],1); self.assertEqual(journal['items'][0]['research_report_id'],report_id)
        self.assertFalse(journal['items'][0]['report_exists']); self.assertEqual(journal['items'][0]['refunded_amount'],.375)

    def test_active_research_can_be_cancelled_deleted_and_partially_refunded(self):
        created,_=self.create('research-active-cancel-key-0001'); report_id=created['report']['id']
        report=self.s.get(m.ResearchReport,report_id); rows=self.s.scalars(select(m.ResearchReportCall).where(
            m.ResearchReportCall.research_report_id==report_id).order_by(m.ResearchReportCall.source_call_id)).all()
        rows[0].status='done'; rows[0].relevant=True; rows[1].status='processing'
        report.status='classifying'; report.stage='Классифицируем разговоры'; self.s.commit()
        deleted=self.client.delete(f'/api/research/{report_id}')
        self.assertEqual(deleted.status_code,200,deleted.text); result=deleted.json()
        self.assertTrue(result['cancelled']); self.assertEqual(result['captured_amount'],.15); self.assertEqual(result['refunded_amount'],.225)
        self.s.expire_all(); self.assertIsNone(self.s.get(m.ResearchReport,report_id))
        self.assertEqual(self.s.scalar(select(func.count(m.ResearchReportCall.id)).where(m.ResearchReportCall.research_report_id==report_id)),0)
        order=self.s.scalar(select(m.ResearchReportOrder).where(m.ResearchReportOrder.research_report_id_snapshot==report_id))
        self.assertIsNotNone(order); self.assertIsNone(order.research_report_id); self.assertEqual(order.status,'cancelled')
        self.assertEqual(order.processed_count,1); self.assertEqual(order.failed_count,1)
        self.assertEqual(order.captured_amount,Decimal('0.150000')); self.assertEqual(order.refunded_amount,Decimal('0.225000'))
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('999.850000')); self.assertEqual(self.account.used_seconds,321)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id)).where(m.BillingTransaction.kind=='research_report_refund')),1)

    def test_ready_legacy_research_purchase_is_idempotent(self):
        today=m._msk_today(); started=datetime.combine(today-timedelta(days=1),datetime.min.time())+timedelta(hours=9)
        report=m.ResearchReport(idempotency_key='legacy-ready-research-key',request_hash='legacy',name='Старое исследование',
            question='Почему клиенты отказываются от предложения?',status='ready',stage='Готово',filters_json='{}',categories_json='[]',summary_json='{}',
            date_from=today-timedelta(days=2),date_to=today,from_utc=started-timedelta(days=1),to_utc=started+timedelta(days=1),
            cutoff_call_id=2,eligible_call_count=2,processed_count=2,relevant_count=1,created_by_user_id=self.admin.id,created_by_name=self.admin.name,
            created_at=started,updated_at=started,started_at=started,finished_at=started+timedelta(minutes=5))
        self.s.add(report); self.s.flush()
        self.s.add_all([
            m.ResearchReportCall(research_report_id=report.id,call_id=1,source_call_id=1,source_started_at=started,operator_id=1,
                operator_name='Оператор Один',direction='incoming',duration_seconds=60,status='done',relevant=True),
            m.ResearchReportCall(research_report_id=report.id,call_id=2,source_call_id=2,source_started_at=started+timedelta(hours=1),operator_id=1,
                operator_name='Оператор Один',direction='incoming',duration_seconds=90,status='done',relevant=False),
        ]); self.s.commit()
        purchased=m.backfill_ready_research_purchase(self.s,report.id)
        self.assertFalse(purchased['replayed']); self.assertEqual(purchased['order']['amount'],.375); self.assertEqual(purchased['order']['captured_amount'],.375)
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('999.625000')); self.assertEqual(self.account.used_seconds,321)
        order=self.s.scalar(select(m.ResearchReportOrder).where(m.ResearchReportOrder.research_report_id==report.id))
        txn=self.s.scalar(select(m.BillingTransaction).where(m.BillingTransaction.reference_type=='research_report_order',m.BillingTransaction.reference_id==order.id))
        self.assertEqual(txn.kind,'research_report_backfill_charge'); self.assertEqual(txn.amount_delta,Decimal('-0.375000'))
        replay=m.backfill_ready_research_purchase(self.s,report.id)
        self.assertTrue(replay['replayed']); self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('999.625000'))
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id)).where(m.BillingTransaction.kind=='research_report_backfill_charge')),1)

    def test_categories_approval_is_validated_and_idempotent(self):
        created,_=self.create('research-categories-key-0001'); report=self.s.get(m.ResearchReport,created['report']['id'])
        report.pipeline_version=1; report.status='awaiting_categories'; report.categories_json='[]'; self.s.commit()
        one=self.client.post(f'/api/research/{report.id}/categories/approve',json={'categories':[{'name':'Цена','description':'Высокая цена'}]})
        self.assertEqual(one.status_code,422,one.text)
        categories=[{'name':'Цена','description':'Высокая цена'},{'name':'Срок','description':'Не подходит срок'}]
        approved=self.client.post(f'/api/research/{report.id}/categories/approve',json={'categories':categories})
        self.assertEqual(approved.status_code,200,approved.text); self.assertFalse(approved.json()['replayed'])
        self.s.expire_all(); report=self.s.get(m.ResearchReport,report.id)
        self.assertEqual(report.status,'classification_queued')
        self.assertEqual(set(self.s.scalars(select(m.ResearchReportCall.status).where(m.ResearchReportCall.research_report_id==report.id)).all()),{'queued'})
        replay=self.client.post(f'/api/research/{report.id}/categories/approve',json={'categories':categories})
        self.assertEqual(replay.status_code,200,replay.text); self.assertTrue(replay.json()['replayed'])

    def test_calls_filter_by_category_preserves_pagination(self):
        created,_=self.create('research-category-filter-key-0001'); report_id=created['report']['id']
        report=self.s.get(m.ResearchReport,report_id)
        report.pipeline_version=1; report.status='ready'; report.categories_json='[{"key":"c1","name":"Цена","description":"Высокая цена"},{"key":"c2","name":"Срок","description":"Не подходит срок"}]'
        rows=self.s.scalars(select(m.ResearchReportCall).where(m.ResearchReportCall.research_report_id==report_id).order_by(m.ResearchReportCall.source_call_id)).all()
        rows[0].status='done'; rows[0].relevant=True; rows[0].category_key='c1'; rows[0].category_name='Цена'; rows[0].confidence=.9; rows[0].reason='Цена'; rows[0].evidence='высокой цены'
        rows[1].status='done'; rows[1].relevant=True; rows[1].category_key='c2'; rows[1].category_name='Срок'; rows[1].confidence=.8; rows[1].reason='Срок'; rows[1].evidence='перезвонить позднее'
        started=rows[0].source_started_at
        self.s.add_all([m.ResearchReportCall(research_report_id=report_id,call_id=None,source_call_id=100+i,
            source_started_at=started+timedelta(minutes=i),operator_id=1,operator_name='Оператор Один',direction='incoming',duration_seconds=60,
            status='done',relevant=True,category_key='c1',category_name='Цена',confidence=.75,reason='Цена',evidence='демонстрационное доказательство') for i in range(10)])
        self.s.add(m.ResearchReportCall(research_report_id=report_id,call_id=None,source_call_id=999,source_started_at=started,
            operator_id=1,operator_name='Оператор Один',direction='incoming',duration_seconds=60,status='queued',relevant=True,
            category_key='c1',category_name='Цена'))
        self.s.commit()

        first=self.client.get(f'/api/research/{report_id}/calls?category_key=c1&page=1&page_size=10')
        self.assertEqual(first.status_code,200,first.text); payload=first.json()
        self.assertEqual(payload['total'],11); self.assertEqual(payload['pages'],2); self.assertEqual(payload['page'],1)
        self.assertEqual(len(payload['items']),10); self.assertEqual({x['category_key'] for x in payload['items']},{'c1'})
        second=self.client.get(f'/api/research/{report_id}/calls?category_key=c1&page=2&page_size=10').json()
        self.assertEqual(second['page'],2); self.assertEqual(len(second['items']),1); self.assertEqual(second['items'][0]['category_key'],'c1')
        other=self.client.get(f'/api/research/{report_id}/calls?category_key=c2&page=1&page_size=10').json()
        self.assertEqual(other['total'],1); self.assertEqual(other['pages'],1); self.assertEqual(other['items'][0]['category_key'],'c2')
        missing=self.client.get(f'/api/research/{report_id}/calls?category_key=unknown&page=1&page_size=10').json()
        self.assertEqual(missing['total'],0); self.assertEqual(missing['pages'],1); self.assertEqual(missing['page'],1); self.assertEqual(missing['items'],[])

        detail=self.client.get(f'/api/research/{report_id}')
        self.assertEqual(detail.status_code,200,detail.text)
        self.s.expire_all(); self.assertNotEqual(self.s.get(m.ResearchReport,report_id).analytics_json,'{}')
        with patch.object(research_analytics,'_research_analytics_data',side_effect=AssertionError('ready analytics must be cached')):
            self.assertEqual(self.client.get(f'/api/research/{report_id}').status_code,200)

    def test_toggle_and_role_guards_preserve_data(self):
        created,_=self.create('research-toggle-key-0001'); report_id=created['report']['id']
        disabled=self.client.post('/api/research-settings',json={'enabled':False})
        self.assertEqual(disabled.status_code,200,disabled.text); self.assertFalse(disabled.json()['enabled'])
        self.assertEqual(self.client.get('/api/research').status_code,404)
        self.assertIsNotNone(self.s.get(m.ResearchReport,report_id))
        m.app.dependency_overrides[m.current_user]=lambda:self.supervisor
        enabled=self.client.post('/api/research-settings',json={'enabled':True})
        self.assertEqual(enabled.status_code,200,enabled.text); self.assertTrue(enabled.json()['enabled'])
        self.assertEqual(self.client.get('/api/research').status_code,200)
        m.app.dependency_overrides[m.current_user]=lambda:self.analyst
        self.assertEqual(self.client.get('/api/research').status_code,403)

    def test_admin_settings_price_and_purchase_journal_keep_order_snapshot(self):
        created,_=self.create('research-settings-journal-key-0001')
        saved=self.client.post('/api/research-settings',json={'enabled':True,'price_per_minute':'0.20'})
        self.assertEqual(saved.status_code,200,saved.text); self.assertEqual(saved.json()['price_per_minute'],.2)
        self.s.expire_all(); self.assertEqual(self.s.get(m.Setting,'research_report_price_per_minute').value,'0.2')
        journal=self.client.get('/api/research-settings?page=1&page_size=10')
        self.assertEqual(journal.status_code,200,journal.text); payload=journal.json()
        self.assertTrue(payload['can_edit_price']); self.assertEqual(payload['price_per_minute'],.2)
        self.assertEqual(payload['total'],1); self.assertEqual(len(payload['items']),1)
        item=payload['items'][0]
        self.assertEqual(item['research_report_id'],created['report']['id']); self.assertEqual(item['name'],'Причины отказов')
        self.assertEqual(item['eligible_call_count'],2); self.assertEqual(item['eligible_seconds'],150)
        self.assertEqual(item['price_per_minute'],.15); self.assertEqual(item['amount'],.375)
        self.assertEqual(item['requested_by']['id'],self.admin.id); self.assertEqual(item['requested_by']['role'],'admin')
        m.app.dependency_overrides[m.current_user]=lambda:self.supervisor
        supervisor_view=self.client.get('/api/research-settings?page=1&page_size=10')
        self.assertEqual(supervisor_view.status_code,200,supervisor_view.text)
        supervisor_payload=supervisor_view.json()
        self.assertFalse(supervisor_payload['can_edit_price'])
        self.assertTrue(supervisor_payload['enabled']); self.assertEqual(supervisor_payload['price_per_minute'],.2)
        self.assertEqual(supervisor_payload['total'],1); self.assertEqual(len(supervisor_payload['items']),1)
        blocked=self.client.post('/api/research-settings',json={'enabled':False,'price_per_minute':'9.99'})
        self.assertEqual(blocked.status_code,403,blocked.text)
        self.s.expire_all()
        self.assertEqual(self.s.get(m.Setting,'research_enabled').value,'1')
        self.assertEqual(self.s.get(m.Setting,'research_report_price_per_minute').value,'0.2')
        enabled_only=self.client.post('/api/research-settings',json={'enabled':False})
        self.assertEqual(enabled_only.status_code,200,enabled_only.text); self.assertFalse(enabled_only.json()['enabled'])
        self.s.expire_all(); self.assertEqual(self.s.get(m.Setting,'research_report_price_per_minute').value,'0.2')
        m.app.dependency_overrides[m.current_user]=lambda:self.analyst
        self.assertEqual(self.client.get('/api/research-settings').status_code,403)


class ResearchMigrationSQLiteTests(unittest.TestCase):
    @staticmethod
    def migration(connection):
        module_path=Path(m.__file__).resolve().parents[1]/'migrations'/'versions'/'20261117_10_research_reports.py'
        spec=importlib.util.spec_from_file_location('research_report_migration_test',module_path)
        migration=importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        migration.op=Operations(MigrationContext.configure(connection)); return migration

    @staticmethod
    def billing_migration(connection):
        module_path=Path(m.__file__).resolve().parents[1]/'migrations'/'versions'/'20261117_11_research_billing.py'
        spec=importlib.util.spec_from_file_location('research_billing_migration_test',module_path)
        migration=importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        migration.op=Operations(MigrationContext.configure(connection)); return migration

    @staticmethod
    def prepare(connection):
        connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        connection.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE operators (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE calls (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY,value TEXT NOT NULL DEFAULT \'\')')
        connection.exec_driver_sql('''CREATE TABLE billing_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key VARCHAR(160) NOT NULL UNIQUE,
            kind VARCHAR(80) NOT NULL,
            reference_type VARCHAR(80) NOT NULL,
            reference_id INTEGER NOT NULL,
            amount_delta NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_before NUMERIC(14,6) NOT NULL DEFAULT 0,
            balance_after NUMERIC(14,6) NOT NULL DEFAULT 0
        )''')

    def test_upgrade_is_repeatable_and_empty_downgrade_works(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                self.prepare(connection); migration=self.migration(connection)
                migration.upgrade(); migration.upgrade(); connection.commit()
                tables={x[0] for x in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn('research_reports',tables); self.assertIn('research_report_calls',tables)
                indexes={x[0] for x in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='index'")}
                self.assertIn('ix_research_reports_status_updated',indexes); self.assertIn('ix_research_report_calls_queue',indexes)
                self.assertEqual(connection.exec_driver_sql("SELECT value FROM settings WHERE key='research_enabled'").scalar_one(),'0')
                migration.downgrade(); connection.commit()
                tables={x[0] for x in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn('research_reports',tables); self.assertNotIn('research_report_calls',tables)
        finally: engine.dispose()

    def test_downgrade_refuses_to_drop_existing_research(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                self.prepare(connection); migration=self.migration(connection); migration.upgrade()
                connection.exec_driver_sql("""INSERT INTO research_reports
                    (id,idempotency_key,name,question,date_from,date_to,from_utc,to_utc)
                    VALUES (1,'research-migration-key','Test','Question','2026-11-01','2026-11-02','2026-10-31 21:00:00','2026-11-02 21:00:00')""")
                connection.commit()
                with self.assertRaises(RuntimeError): migration.downgrade()
                self.assertEqual(connection.exec_driver_sql('SELECT COUNT(*) FROM research_reports').scalar_one(),1)
        finally: engine.dispose()

    def test_billing_upgrade_is_repeatable_creates_indexes_and_default_price(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                self.prepare(connection); self.migration(connection).upgrade()
                billing=self.billing_migration(connection); billing.upgrade(); billing.upgrade(); connection.commit()
                self.assertEqual(billing.revision,'20261117_11'); self.assertEqual(billing.down_revision,'20261117_10')
                tables={x[0] for x in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn('research_report_orders',tables)
                indexes={x[0] for x in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='index'")}
                for name in ('ix_research_report_orders_status_updated','ix_research_report_orders_created_at',
                             'ix_research_report_orders_requested_by','ix_research_report_orders_report_snapshot'):
                    self.assertIn(name,indexes)
                status_index=[x[2] for x in connection.exec_driver_sql("PRAGMA index_info('ix_research_report_orders_status_updated')")]
                self.assertEqual(status_index,['status','updated_at','id'])
                self.assertEqual(connection.exec_driver_sql("SELECT value FROM settings WHERE key='research_report_price_per_minute'").scalar_one(),'0.15')
                foreign_keys=connection.exec_driver_sql('PRAGMA foreign_key_list(research_report_orders)').fetchall()
                self.assertTrue(any(row[2]=='research_reports' and row[3]=='research_report_id' and row[6].upper()=='SET NULL' for row in foreign_keys))
                self.assertTrue(any(row[2]=='users' and row[3]=='requested_by_user_id' and row[6].upper()=='SET NULL' for row in foreign_keys))
                billing.downgrade(); connection.commit()
                tables={x[0] for x in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn('research_report_orders',tables); self.assertIn('research_reports',tables)
                self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM settings WHERE key='research_report_price_per_minute'").scalar_one(),0)
                self.assertEqual(connection.exec_driver_sql("SELECT value FROM settings WHERE key='research_enabled'").scalar_one(),'0')
        finally: engine.dispose()

    def test_billing_downgrade_refuses_orders_and_financial_ledger(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                self.prepare(connection); self.migration(connection).upgrade(); billing=self.billing_migration(connection); billing.upgrade()
                connection.exec_driver_sql("INSERT INTO users(id) VALUES (1)")
                connection.exec_driver_sql("""INSERT INTO research_reports
                    (id,idempotency_key,name,question,date_from,date_to,from_utc,to_utc)
                    VALUES (1,'paid-research-report','Исследование','Исследовательский вопрос','2026-11-01','2026-11-02','2026-10-31 21:00:00','2026-11-02 21:00:00')""")
                connection.exec_driver_sql("""INSERT INTO research_report_orders
                    (id,idempotency_key,request_hash,research_report_id,research_report_id_snapshot,requested_by_user_id,
                     research_name_snapshot,research_question_snapshot,date_from,date_to,reserved_amount,captured_amount)
                    VALUES (1,'paid-research-order','hash',1,1,1,'Исследование','Исследовательский вопрос','2026-11-01','2026-11-02',10,10)""")
                connection.exec_driver_sql("""INSERT INTO billing_transactions
                    (idempotency_key,kind,reference_type,reference_id,amount_delta,balance_before,balance_after)
                    VALUES ('paid-research-ledger','research_report_reserve','research_report_order',1,-10,100,90)""")
                connection.commit()
                with self.assertRaisesRegex(RuntimeError,'существуют заказы или проводки платных исследований'):
                    billing.downgrade()
                self.assertEqual(connection.exec_driver_sql('SELECT COUNT(*) FROM research_report_orders').scalar_one(),1)
                connection.exec_driver_sql('DELETE FROM research_report_orders'); connection.commit()
                with self.assertRaisesRegex(RuntimeError,'существуют заказы или проводки платных исследований'):
                    billing.downgrade()
                connection.exec_driver_sql("DELETE FROM billing_transactions WHERE reference_type='research_report_order'"); connection.commit()
                billing.downgrade(); connection.commit()
                tables={x[0] for x in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn('research_report_orders',tables); self.assertIn('billing_transactions',tables)
                self.assertIsNotNone(connection.exec_driver_sql('SELECT id FROM research_reports WHERE id=1').scalar_one())
        finally: engine.dispose()


if __name__=='__main__':
    unittest.main()
