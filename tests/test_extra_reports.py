import os
import importlib.util
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

os.environ['DATABASE_URL']='sqlite:////tmp/callmind_extra_report_tests.sqlite3'

from fastapi.testclient import TestClient
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main as m
from app.modules.reports import service as report_service


class ExtraReportTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.s=Session(self.engine)
        today=m._msk_today()
        self.admin=SimpleNamespace(id=1,name='Администратор',email='admin@test.local',role='admin')
        self.account=m.TranscriptionBillingAccount(id=1,balance=Decimal('10'),price_within_limit=Decimal('0'),
            price_over_limit=Decimal('0'),period_start=today,next_renewal_date=today+timedelta(days=20),renewal_day=1,configured=True)
        self.s.add_all([
            self.account,m.Setting(key='reports_limit',value='1'),m.Setting(key='extra_report_price_per_minute',value='0.05'),
            m.Report(id=1,name='В лимите',description='Условие',system=False,report_type='live'),
            m.Call(id=1,external_id='extra-one',started_at=datetime.utcnow(),duration=60,status='processed',transcript='Первый разговор.'),
            m.Call(id=2,external_id='extra-two',started_at=datetime.utcnow(),duration=120,status='processed',transcript='Второй разговор.'),
        ])
        self.s.commit()
        m.app.dependency_overrides[m.db]=lambda:self.s
        m.app.dependency_overrides[m.current_user]=lambda:self.admin
        self.client=TestClient(m.app)

    def tearDown(self):
        m.app.dependency_overrides.clear();self.client.close();self.s.close();self.engine.dispose()

    def create_paid(self,key='extra-report-create-key-0001'):
        with patch.object(report_service,'enqueue_report_classification'):
            response=self.client.post('/api/reports',json={'name':'Дополнительный','description':'Искать условие',
                'idempotency_key':key,'paid_service_consent':True})
        self.assertEqual(response.status_code,200,response.text)
        return response.json(),self.s.get(m.Report,response.json()['id'])

    def test_creation_info_explains_tariff_and_initial_estimate(self):
        response=self.client.get('/api/reports/creation-info')
        self.assertEqual(response.status_code,200,response.text);data=response.json()
        self.assertTrue(data['over_limit']);self.assertEqual(data['reports_limit'],1);self.assertEqual(data['reports_count'],1)
        self.assertEqual(data['call_count'],2);self.assertEqual(data['seconds'],180);self.assertEqual(data['minutes'],3)
        self.assertEqual(data['price_per_minute'],0.05);self.assertEqual(data['estimated_initial_cost'],0.15)
        self.assertTrue(data['sufficient']);self.assertEqual(data['balance_after'],9.85)

    def test_paid_creation_requires_consent_snapshots_tariff_and_is_idempotent(self):
        denied=self.client.post('/api/reports',json={'name':'Дополнительный','description':'Условие','idempotency_key':'extra-no-consent-0001'})
        self.assertEqual(denied.status_code,422,denied.text)
        created,report=self.create_paid()
        self.assertTrue(created['paid']);self.assertTrue(report.paid_over_limit)
        self.assertEqual(report.price_per_minute,Decimal('0.050000'));self.assertEqual(report.billing_status,'active')
        m.setset(self.s,'extra_report_price_per_minute','0.20');self.s.commit()
        replay,_=self.create_paid()
        self.assertTrue(replay['replayed']);self.assertEqual(self.s.query(m.Report).count(),2)
        self.s.refresh(report);self.assertEqual(report.price_per_minute,Decimal('0.050000'))

    def test_successful_evaluation_is_charged_once_even_without_a_match(self):
        _,report=self.create_paid();call=self.s.get(m.Call,1)
        self.assertTrue(m.charge_extra_report_call(self.s,report,call));self.s.commit()
        self.s.refresh(self.account);self.assertEqual(self.account.balance,Decimal('9.950000'))
        transaction=self.s.scalar(select(m.BillingTransaction).where(m.BillingTransaction.category=='extra_report'))
        self.assertIsNotNone(transaction);self.assertEqual(transaction.amount_delta,Decimal('-0.050000'))
        self.assertEqual(transaction.reference_type,f'report:{report.id}');self.assertEqual(transaction.reference_id,call.id)
        self.assertTrue(m.charge_extra_report_call(self.s,report,call));self.s.commit()
        self.s.refresh(self.account);self.assertEqual(self.account.balance,Decimal('9.950000'))
        self.assertEqual(self.s.query(m.BillingTransaction).filter_by(category='extra_report').count(),1)

    def test_insufficient_balance_pauses_report_and_resume_queues_every_unpaid_call(self):
        _,report=self.create_paid();m.charge_extra_report_call(self.s,report,self.s.get(m.Call,1));self.s.commit()
        self.account.balance=Decimal('0.01');self.s.commit()
        self.assertFalse(m.charge_extra_report_call(self.s,report,self.s.get(m.Call,2)));self.s.commit()
        self.s.refresh(report);self.assertFalse(report.active);self.assertEqual(report.billing_status,'paused')
        self.assertEqual(report.billing_pause_call_id,1);self.assertIn('Недостаточно средств',report.billing_error)
        self.account.balance=Decimal('1');self.s.commit();queued=[]
        with patch.object(report_service,'enqueue_report_classification',side_effect=lambda session,call:queued.append(call.id)):
            response=self.client.post(f'/api/reports/{report.id}/resume')
        self.assertEqual(response.status_code,200,response.text);self.assertEqual(response.json()['queued_calls'],1)
        self.assertEqual(queued,[2]);self.s.refresh(report);self.assertTrue(report.active);self.assertEqual(report.billing_status,'active')

    def test_billing_history_has_separate_extra_report_category(self):
        _,report=self.create_paid();m.charge_extra_report_call(self.s,report,self.s.get(m.Call,1));self.s.commit()
        rows=m._billing_daily_rows(self.s,m._msk_today(),m._msk_today())
        row=next(item for item in rows if item['category']=='extra_report')
        self.assertEqual(row['label'],'Дополнительные отчёты');self.assertEqual(row['amount_delta'],Decimal('-0.050000'))

    def test_ui_contains_paid_notice_consent_and_resume(self):
        app_js=(m.BASE/'app'/'static'/'app.js').read_text(encoding='utf-8')
        settings_js=(m.BASE/'app'/'static'/'settings-pages.js').read_text(encoding='utf-8')
        self.assertIn('/api/reports/creation-info',app_js);self.assertIn('nr_paid_consent',app_js)
        self.assertIn('независимо от того, попадёт звонок в отчёт или нет',app_js)
        self.assertIn("'/resume'",app_js);self.assertIn('extra_report_price_per_minute',settings_js)


class ExtraReportMigrationSQLiteTests(unittest.TestCase):
    @staticmethod
    def migration_module():
        path=Path(__file__).resolve().parents[1]/'migrations'/'versions'/'20261126_21_extra_paid_reports.py'
        spec=importlib.util.spec_from_file_location('extra_paid_reports_migration',path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

    def test_upgrade_is_repeatable_and_downgrade_removes_only_new_columns(self):
        engine=create_engine('sqlite:///:memory:')
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE reports (id INTEGER PRIMARY KEY,name VARCHAR(160) NOT NULL)")
            operations=Operations(MigrationContext.configure(connection));migration=self.migration_module()
            with patch.object(migration,'op',operations):
                migration.upgrade();migration.upgrade()
                columns={column['name'] for column in inspect(connection).get_columns('reports')}
                self.assertTrue({'paid_over_limit','price_per_minute','billing_status','billing_error','billing_pause_call_id','creation_key','creation_hash'}<=columns)
                indexes={index['name']:index for index in inspect(connection).get_indexes('reports')}
                self.assertTrue(indexes['ix_reports_creation_key']['unique'])
                migration.downgrade()
                columns={column['name'] for column in inspect(connection).get_columns('reports')}
                self.assertEqual(columns,{'id','name'})
        engine.dispose()


if __name__=='__main__':
    unittest.main()
