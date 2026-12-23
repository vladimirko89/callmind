import importlib.util
import os
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace

os.environ['DATABASE_URL']='sqlite:////tmp/callmind_historical_report_tests.sqlite3'
os.environ['COOKIE_SECURE']='0'

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main as m


class HistoricalReportTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.s=Session(self.engine)
        today=m._msk_today()
        self.admin=m.User(id=1,email='history-admin@test.local',name='Администратор',role='admin',password_hash='x')
        self.account=m.TranscriptionBillingAccount(id=1,balance=Decimal('100'),price_within_limit=Decimal('0.33'),price_over_limit=Decimal('0.50'),period_start=today,next_renewal_date=today+timedelta(days=20),renewal_day=1,used_seconds=12345,configured=True)
        self.s.add_all([self.admin,self.account,m.Setting(key='historical_report_price_per_minute',value='0.15'),
                        m.Setting(key='deepseek_api_key',value='test-deepseek-key')])
        # Moscow date today-1, safely inside the quoted interval.
        started=datetime.combine(today-timedelta(days=1),datetime.min.time())+timedelta(hours=9)
        self.s.add_all([
            m.Call(id=1,external_id='history-one',started_at=started,duration=30,status='processed',analysis_progress=100,analysis_version=4,transcript='Первый содержательный разговор для исторического отчёта.'),
            m.Call(id=2,external_id='history-two',started_at=started+timedelta(hours=1),duration=91,status='processed',analysis_progress=100,analysis_version=4,transcript='Второй содержательный разговор для исторического отчёта.'),
            m.Call(id=3,external_id='history-zero',started_at=started+timedelta(hours=2),duration=0,status='processed',analysis_progress=100,analysis_version=4,transcript='Разговор с неизвестной длительностью не должен тарифицироваться.'),
        ])
        self.s.commit()
        m.app.dependency_overrides[m.db]=lambda:self.s
        m.app.dependency_overrides[m.current_user]=lambda:self.admin
        self.client=TestClient(m.app)
        self.date_from=(today-timedelta(days=2)).isoformat(); self.date_to=today.isoformat()

    def tearDown(self):
        m.app.dependency_overrides.clear(); self.client.close(); self.s.close(); self.engine.dispose()

    def quote(self):
        response=self.client.post('/api/reports/historical/quote',json={'date_from':self.date_from,'date_to':self.date_to})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def create_order(self,key='historical-idempotency-key-0001',continue_new=False):
        quote=self.quote()
        payload={'name':'Исторический отчёт','description':'Найти разговоры с заданным условием','date_from':self.date_from,'date_to':self.date_to,
                 'quote_hash':quote['quote_hash'],'idempotency_key':key,'continue_new_calls':continue_new,'paid_service_consent':True}
        response=self.client.post('/api/reports/historical',json=payload)
        self.assertEqual(response.status_code,200,response.text)
        return response.json(),payload

    def test_calendar_six_month_limit_and_moscow_boundaries(self):
        today=m._msk_today(); oldest=m._shift_calendar_months(today,-6)
        self.assertEqual(m._shift_calendar_months(date(2026,8,31),-6),date(2026,2,28))
        start,finish,from_utc,to_utc=m.historical_report_period(oldest.isoformat(),today.isoformat())
        self.assertEqual(start,oldest); self.assertEqual(finish,today)
        self.assertEqual(from_utc,datetime.combine(oldest,datetime.min.time())-timedelta(hours=3))
        self.assertEqual(to_utc,datetime.combine(today+timedelta(days=1),datetime.min.time())-timedelta(hours=3))
        with self.assertRaises(m.HTTPException) as too_old:
            m.historical_report_period((oldest-timedelta(days=1)).isoformat(),today.isoformat())
        self.assertEqual(too_old.exception.status_code,422)

    def test_quote_uses_exact_seconds_and_does_not_touch_package_usage(self):
        before=self.account.used_seconds; quote=self.quote()
        self.assertEqual(quote['call_count'],2)
        self.assertEqual(quote['seconds'],121)
        self.assertEqual(quote['minutes'],2.02)
        self.assertEqual(quote['price_per_minute'],0.15)
        self.assertEqual(quote['amount'],0.3025)
        self.s.refresh(self.account)
        self.assertEqual(self.account.used_seconds,before)
        self.assertEqual(self.account.balance,Decimal('100.000000'))

    def test_paid_service_consent_is_required_before_any_write(self):
        quote=self.quote(); before_balance=self.account.balance; before_used=self.account.used_seconds
        response=self.client.post('/api/reports/historical',json={
            'name':'Без подтверждения','description':'Условие платного отчёта','date_from':self.date_from,'date_to':self.date_to,
            'quote_hash':quote['quote_hash'],'idempotency_key':'historical-no-consent-key-0001','continue_new_calls':False})
        self.assertEqual(response.status_code,422,response.text)
        self.s.expire_all(); account=self.s.get(m.TranscriptionBillingAccount,1)
        self.assertEqual(account.balance,before_balance); self.assertEqual(account.used_seconds,before_used)
        self.assertEqual(self.s.scalar(select(func.count(m.HistoricalReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.Report.id)).where(m.Report.report_type=='historical')),0)

    def test_order_is_idempotent_debits_once_and_does_not_monitor_new_calls(self):
        before_used=self.account.used_seconds
        first,payload=self.create_order()
        self.assertFalse(first['replayed'])
        m.setset(self.s,'reports_limit','1'); self.s.commit()
        second=self.client.post('/api/reports/historical',json=payload)
        self.assertEqual(second.status_code,200,second.text)
        self.assertTrue(second.json()['replayed'])
        self.assertEqual(second.json()['order']['id'],first['order']['id'])
        self.s.expire_all(); account=self.s.get(m.TranscriptionBillingAccount,1)
        self.assertEqual(account.balance,Decimal('99.697500'))
        self.assertEqual(account.used_seconds,before_used)
        self.assertEqual(self.s.scalar(select(func.count(m.HistoricalReportOrder.id))),1)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),1)
        report=self.s.get(m.Report,first['report_id'])
        self.assertEqual(report.report_type,'historical')
        self.assertFalse(report.monitor_new_calls)
        different=dict(payload,name='Другое название')
        conflict=self.client.post('/api/reports/historical',json=different)
        self.assertEqual(conflict.status_code,409)

    def test_combined_report_limit_blocks_historical_before_debit(self):
        m.setset(self.s,'reports_limit','1')
        self.s.add(m.Report(name='Обычный отчёт',description='Условие',system=False,report_type='live'))
        self.s.commit(); quote=self.quote(); before=self.s.get(m.TranscriptionBillingAccount,1).balance
        response=self.client.post('/api/reports/historical',json={
            'name':'Исторический отчёт','description':'Условие','date_from':self.date_from,'date_to':self.date_to,
            'quote_hash':quote['quote_hash'],'idempotency_key':'historical-limit-key-0001',
            'continue_new_calls':False,'paid_service_consent':True})
        self.assertEqual(response.status_code,409,response.text)
        self.assertIn('лимит отчётов',response.json()['detail'].lower())
        self.s.expire_all()
        self.assertEqual(self.s.get(m.TranscriptionBillingAccount,1).balance,before)
        self.assertEqual(self.s.scalar(select(func.count(m.HistoricalReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)

    def test_idempotent_replay_survives_period_aging_out(self):
        first,payload=self.create_order(key='historical-aged-replay-key-0001')
        balance=self.s.get(m.TranscriptionBillingAccount,1).balance
        original_today=date.fromisoformat(self.date_to)
        with patch.object(m.report_billing,'dependencies',replace(m.report_billing.dependencies,today=lambda:original_today+timedelta(days=220))):
            replay=self.client.post('/api/reports/historical',json=payload)
        self.assertEqual(replay.status_code,200,replay.text)
        self.assertTrue(replay.json()['replayed'])
        self.assertEqual(replay.json()['order']['id'],first['order']['id'])
        self.s.expire_all()
        self.assertEqual(self.s.get(m.TranscriptionBillingAccount,1).balance,balance)
        self.assertEqual(self.s.scalar(select(func.count(m.HistoricalReportOrder.id))),1)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),1)

    def test_insufficient_balance_creates_nothing(self):
        self.account.balance=Decimal('0.10'); self.s.commit(); quote=self.quote()
        response=self.client.post('/api/reports/historical',json={'name':'Нет денег','description':'Условие','date_from':self.date_from,'date_to':self.date_to,
            'quote_hash':quote['quote_hash'],'idempotency_key':'historical-no-money-key-0001','continue_new_calls':False,'paid_service_consent':True})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(self.s.scalar(select(func.count(m.HistoricalReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.Report.id)).where(m.Report.report_type=='historical')),0)
        self.s.refresh(self.account); self.assertEqual(self.account.balance,Decimal('0.100000'))

    def test_paid_create_without_deepseek_does_not_create_or_debit(self):
        quote=self.quote(); self.s.get(m.Setting,'deepseek_api_key').value=''; self.s.commit()
        before_balance=self.account.balance; before_used=self.account.used_seconds
        response=self.client.post('/api/reports/historical',json={
            'name':'Без DeepSeek','description':'Платная проверка должна использовать полноценную модель',
            'date_from':self.date_from,'date_to':self.date_to,'quote_hash':quote['quote_hash'],
            'idempotency_key':'historical-without-deepseek-0001','continue_new_calls':False,'paid_service_consent':True})
        self.assertIn(response.status_code,(409,503),response.text)
        self.s.expire_all(); account=self.s.get(m.TranscriptionBillingAccount,1)
        self.assertEqual(account.balance,before_balance); self.assertEqual(account.used_seconds,before_used)
        self.assertEqual(self.s.scalar(select(func.count(m.HistoricalReportOrder.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id))),0)
        self.assertEqual(self.s.scalar(select(func.count(m.Report.id)).where(m.Report.report_type=='historical')),0)

    def test_analyst_historical_status_hides_financials_counts_and_requester(self):
        created,_=self.create_order(key='historical-redaction-key-0001')
        analyst=m.User(id=2,email='analyst-history@test.local',name='Аналитик',role='analyst',password_hash='x',permissions_json='{}')
        self.s.add(analyst); self.s.commit()
        m.app.dependency_overrides[m.current_user]=lambda:analyst
        response=self.client.get(f"/api/reports/{created['report_id']}/historical-status")
        self.assertEqual(response.status_code,200,response.text)
        payload=response.json(); self.assertIn('status',payload)
        forbidden={'amount','reserved_amount','price_per_minute','balance_before','balance_after','captured_amount','refunded_amount',
                   'call_count','eligible_call_count','seconds','eligible_seconds','minutes','processed_count','matched_count','failed_count','requested_by'}
        self.assertFalse(forbidden.intersection(payload),forbidden.intersection(payload))

    def test_report_date_only_filter_uses_moscow_day_boundary(self):
        target=m._msk_today()-timedelta(days=3)
        operator=m.Operator(id=1,name='Оператор границы',extension='901',analysis_enabled=True)
        start_utc=datetime.combine(target,datetime.min.time())-timedelta(hours=3)
        inside=m.Call(id=10,external_id='msk-boundary-inside',operator_id=1,started_at=start_utc+timedelta(minutes=30),duration=60,
                      status='processed',analysis_progress=100,analysis_version=4,transcript='Разговор в 00:30 по Москве.')
        outside=m.Call(id=11,external_id='msk-boundary-outside',operator_id=1,started_at=start_utc-timedelta(minutes=1),duration=60,
                       status='processed',analysis_progress=100,analysis_version=4,transcript='Разговор за минуту до начала московского дня.')
        self.s.add_all([operator,inside,outside]); self.s.commit()
        ids=set(self.s.scalars(m.report_filtered_query(self.s,date_from=target.isoformat(),date_to=target.isoformat(),u=self.admin)).all())
        self.assertIn(inside.id,ids); self.assertNotIn(outside.id,ids)

    def test_partial_failure_refunds_once_and_preserves_existing_report_call(self):
        created,_=self.create_order(key='historical-refund-key-0001')
        order=self.s.get(m.HistoricalReportOrder,created['order']['id']); report_id=created['report_id']
        first_item=self.s.scalar(select(m.HistoricalReportOrderCall).where(m.HistoricalReportOrderCall.order_id==order.id,m.HistoricalReportOrderCall.source_call_id==1))
        first_item.status='done'; first_item.matched=True
        self.s.add(m.ReportCall(report_id=report_id,call_id=1,reason='Результат уже сохранён'))
        self.s.commit()
        m._refund_historical_order(self.s,order,'Тестовая ошибка'); self.s.commit()
        self.s.refresh(order); self.s.refresh(self.account)
        self.assertEqual(order.status,'ready_partial')
        self.assertEqual(order.captured_amount,Decimal('0.075000'))
        self.assertEqual(order.refunded_amount,Decimal('0.227500'))
        self.assertEqual(self.account.balance,Decimal('99.925000'))
        self.assertIsNotNone(self.s.scalar(select(m.ReportCall).where(m.ReportCall.report_id==report_id,m.ReportCall.call_id==1)))
        balance=self.account.balance
        m._refund_historical_order(self.s,order,'Повторная финализация'); self.s.commit(); self.s.refresh(self.account)
        self.assertEqual(self.account.balance,balance)
        refund_count=self.s.scalar(select(func.count(m.BillingTransaction.id)).where(m.BillingTransaction.kind=='historical_report_refund'))
        self.assertEqual(refund_count,1)

    def test_active_report_can_be_cancelled_deleted_and_refunded_once(self):
        created,_=self.create_order(key='historical-cancel-delete-key-0001')
        order=self.s.get(m.HistoricalReportOrder,created['order']['id']); report_id=created['report_id']
        rows=self.s.scalars(select(m.HistoricalReportOrderCall).where(
            m.HistoricalReportOrderCall.order_id==order.id).order_by(m.HistoricalReportOrderCall.source_call_id)).all()
        rows[0].status='done'; rows[0].matched=True
        rows[1].status='processing'; order.status='processing'; order.processed_count=1
        self.s.add(m.ReportCall(report_id=report_id,call_id=rows[0].call_id,reason='Уже найдено'))
        self.s.commit()
        response=self.client.delete(f'/api/reports/{report_id}')
        self.assertEqual(response.status_code,200,response.text); payload=response.json()
        self.assertTrue(payload['cancelled']); self.assertEqual(payload['refunded_amount'],0.2275)
        self.s.expire_all(); order=self.s.get(m.HistoricalReportOrder,order.id); account=self.s.get(m.TranscriptionBillingAccount,1)
        self.assertIsNone(self.s.get(m.Report,report_id)); self.assertIsNone(order.report_id)
        self.assertEqual(order.report_id_snapshot,report_id); self.assertEqual(order.status,'cancelled')
        self.assertEqual(order.captured_amount,Decimal('0.075000')); self.assertEqual(order.refunded_amount,Decimal('0.227500'))
        self.assertEqual(account.balance,Decimal('99.925000')); self.assertEqual(account.used_seconds,12345)
        self.assertEqual(self.s.scalar(select(func.count(m.HistoricalReportOrderCall.id)).where(
            m.HistoricalReportOrderCall.order_id==order.id)),0)
        self.assertEqual(self.s.scalar(select(func.count(m.ReportCall.id)).where(m.ReportCall.report_id==report_id)),0)
        self.assertEqual(self.s.scalar(select(func.count(m.BillingTransaction.id)).where(
            m.BillingTransaction.reference_type=='historical_report_order',m.BillingTransaction.reference_id==order.id)),2)
        journal=self.client.get('/api/historical-report-settings?page=1&page_size=20')
        self.assertEqual(journal.status_code,200,journal.text)
        item=journal.json()['items'][0]; self.assertEqual(item['report_id'],report_id); self.assertFalse(item['report_exists'])
        balance=account.balance
        replay=self.client.delete(f'/api/reports/{report_id}')
        self.assertEqual(replay.status_code,404); self.s.expire_all()
        self.assertEqual(self.s.get(m.TranscriptionBillingAccount,1).balance,balance)


class HistoricalReportMigrationSQLiteTests(unittest.TestCase):
    @staticmethod
    def _prepare_schema(connection):
        connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        connection.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE calls (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql("CREATE TABLE reports (id INTEGER PRIMARY KEY,name VARCHAR(160) NOT NULL,description TEXT NOT NULL,system BOOLEAN NOT NULL DEFAULT 0,active BOOLEAN NOT NULL DEFAULT 1)")
        connection.exec_driver_sql('CREATE TABLE report_calls (id INTEGER PRIMARY KEY,report_id INTEGER NOT NULL REFERENCES reports(id),call_id INTEGER NOT NULL REFERENCES calls(id),reason TEXT)')
        connection.exec_driver_sql('CREATE TABLE transcription_billing_accounts (id INTEGER PRIMARY KEY,balance NUMERIC(14,6) NOT NULL DEFAULT 0)')
        connection.exec_driver_sql('INSERT INTO users(id) VALUES (1)')
        connection.exec_driver_sql('INSERT INTO calls(id) VALUES (1)')
        connection.exec_driver_sql("INSERT INTO reports(id,name,description) VALUES (1,'R','D')")
        connection.exec_driver_sql('INSERT INTO report_calls(id,report_id,call_id) VALUES (1,1,1),(2,1,1)')
        connection.exec_driver_sql('INSERT INTO transcription_billing_accounts(id,balance) VALUES (1,100)')

    @staticmethod
    def _migration(connection):
        module_path=Path(m.__file__).resolve().parents[1]/'migrations'/'versions'/'20261117_09_historical_reports.py'
        spec=importlib.util.spec_from_file_location('historical_report_migration_test',module_path)
        migration=importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        migration.op=Operations(MigrationContext.configure(connection))
        return migration

    @staticmethod
    def _snapshot_migration(connection):
        module_path=Path(m.__file__).resolve().parents[1]/'migrations'/'versions'/'20261117_12_historical_cancel_snapshot.py'
        spec=importlib.util.spec_from_file_location('historical_snapshot_migration_test',module_path)
        migration=importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        migration.op=Operations(MigrationContext.configure(connection))
        return migration

    def test_upgrade_creates_constraints_indexes_and_empty_downgrade(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                self._prepare_schema(connection)
                migration=self._migration(connection); migration.upgrade(); connection.commit()
                tables={row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn('historical_report_orders',tables); self.assertIn('historical_report_order_calls',tables); self.assertIn('billing_transactions',tables)
                indexes={row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='index'")}
                self.assertIn('ix_historical_report_orders_lease',indexes)
                self.assertIn('ix_historical_report_order_calls_lease',indexes)
                order_lease=[row[2] for row in connection.exec_driver_sql("PRAGMA index_info('ix_historical_report_orders_lease')")]
                call_lease=[row[2] for row in connection.exec_driver_sql("PRAGMA index_info('ix_historical_report_order_calls_lease')")]
                self.assertEqual(order_lease,['status','updated_at','id'])
                self.assertEqual(call_lease,['status','updated_at','order_id'])
                self.assertEqual(connection.exec_driver_sql('SELECT COUNT(*) FROM report_calls').scalar_one(),1)
                with self.assertRaises(IntegrityError):
                    connection.exec_driver_sql('INSERT INTO report_calls(id,report_id,call_id) VALUES (3,1,1)')
                connection.rollback()
                fk_rows=connection.exec_driver_sql('PRAGMA foreign_key_list(billing_transactions)').fetchall()
                self.assertTrue(any(row[2]=='transcription_billing_accounts' and row[3]=='account_id' and row[6].upper()=='RESTRICT' for row in fk_rows))
                with self.assertRaises(IntegrityError):
                    connection.exec_driver_sql("INSERT INTO billing_transactions(account_id,idempotency_key,kind,reference_type,reference_id,amount_delta,balance_before,balance_after) VALUES (999,'bad','x','x',1,0,0,0)")
                connection.rollback(); connection.exec_driver_sql('PRAGMA foreign_keys=OFF')
                migration.op=Operations(MigrationContext.configure(connection)); migration.downgrade()
                tables={row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn('historical_report_orders',tables); self.assertNotIn('historical_report_order_calls',tables); self.assertNotIn('billing_transactions',tables)
                report_columns={row[1] for row in connection.exec_driver_sql('PRAGMA table_info(reports)').fetchall()}
                for column in ('report_type','monitor_new_calls','created_by_user_id','created_at'):
                    self.assertNotIn(column,report_columns)
        finally:
            engine.dispose()

    def test_downgrade_guard_preserves_orders_and_financial_ledger(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                self._prepare_schema(connection)
                migration=self._migration(connection); migration.upgrade(); connection.commit()
                connection.exec_driver_sql("""INSERT INTO historical_report_orders
                    (idempotency_key,request_hash,report_id,report_name_snapshot,report_description_snapshot,date_from,date_to,from_utc,to_utc)
                    VALUES ('guard-order-key','hash',1,'Исторический отчёт','Условие','2026-11-01','2026-11-02','2026-10-31 21:00:00','2026-11-02 21:00:00')""")
                order_id=connection.exec_driver_sql("SELECT id FROM historical_report_orders WHERE idempotency_key='guard-order-key'").scalar_one()
                connection.exec_driver_sql("""INSERT INTO billing_transactions
                    (account_id,idempotency_key,kind,reference_type,reference_id,amount_delta,balance_before,balance_after)
                    VALUES (1,'guard-ledger-key','historical_report_reserve','historical_report_order',?, -1,100,99)""",(order_id,))
                connection.commit()
                migration.op=Operations(MigrationContext.configure(connection))
                with self.assertRaisesRegex(RuntimeError,'существуют заказы исторических отчётов'):
                    migration.downgrade()
                tables={row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn('historical_report_orders',tables); self.assertIn('billing_transactions',tables)
                self.assertEqual(connection.exec_driver_sql('SELECT COUNT(*) FROM historical_report_orders').scalar_one(),1)
                self.assertEqual(connection.exec_driver_sql('SELECT COUNT(*) FROM billing_transactions').scalar_one(),1)
                report_columns={row[1] for row in connection.exec_driver_sql('PRAGMA table_info(reports)').fetchall()}
                self.assertIn('report_type',report_columns); self.assertIn('monitor_new_calls',report_columns)
                connection.exec_driver_sql('DELETE FROM billing_transactions')
                connection.exec_driver_sql('DELETE FROM historical_report_orders')
                connection.commit(); connection.exec_driver_sql('PRAGMA foreign_keys=OFF')
                migration.op=Operations(MigrationContext.configure(connection)); migration.downgrade()
                tables={row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn('historical_report_orders',tables); self.assertNotIn('billing_transactions',tables)
        finally:
            engine.dispose()

    def test_snapshot_migration_backfills_id_and_is_repeatable(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                self._prepare_schema(connection); self._migration(connection).upgrade()
                connection.exec_driver_sql("""INSERT INTO historical_report_orders
                    (idempotency_key,request_hash,report_id,report_name_snapshot,report_description_snapshot,date_from,date_to,from_utc,to_utc)
                    VALUES ('snapshot-order-key','hash',1,'Исторический отчёт','Условие','2026-11-01','2026-11-02','2026-10-31 21:00:00','2026-11-02 21:00:00')""")
                connection.commit(); migration=self._snapshot_migration(connection)
                migration.upgrade(); migration.upgrade(); connection.commit()
                columns={row[1] for row in connection.exec_driver_sql('PRAGMA table_info(historical_report_orders)').fetchall()}
                indexes={row[1] for row in connection.exec_driver_sql("PRAGMA index_list('historical_report_orders')").fetchall()}
                self.assertIn('report_id_snapshot',columns); self.assertIn('ix_historical_report_orders_report_snapshot',indexes)
                self.assertEqual(connection.exec_driver_sql('SELECT report_id_snapshot FROM historical_report_orders').scalar_one(),1)
                connection.exec_driver_sql('UPDATE historical_report_orders SET report_id=NULL'); connection.commit()
                self.assertEqual(connection.exec_driver_sql('SELECT report_id_snapshot FROM historical_report_orders').scalar_one(),1)
                migration.op=Operations(MigrationContext.configure(connection))
                with self.assertRaisesRegex(RuntimeError,'номер которых хранится только'):
                    migration.downgrade()
                connection.exec_driver_sql('UPDATE historical_report_orders SET report_id=1'); connection.commit()
                migration.op=Operations(MigrationContext.configure(connection)); migration.downgrade(); connection.commit()
                columns={row[1] for row in connection.exec_driver_sql('PRAGMA table_info(historical_report_orders)').fetchall()}
                self.assertNotIn('report_id_snapshot',columns)
        finally:
            engine.dispose()


if __name__=='__main__': unittest.main()
