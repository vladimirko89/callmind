import os
import importlib.util
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

os.environ.setdefault('DATABASE_URL','sqlite:////tmp/call_analytics_tests.sqlite3')

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.main import (
    Base, BillingTransaction, Call, COMPANY_TYPES, Setting, TranscriptionBalanceAdjustment,
    TranscriptionBillingAccount, TranscriptionFundsError, TranscriptionUsage, User,
    _billing_account, _money, _msk_today, me, reserve_transcription_usage,
    settings_save,
)
from fastapi import HTTPException


class TranscriptionBillingTest(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.Session=sessionmaker(self.engine,expire_on_commit=False)
        self.s=self.Session()
        today=_msk_today()
        self.account=TranscriptionBillingAccount(
            id=1,balance=Decimal('100'),price_within_limit=Decimal('3'),price_over_limit=Decimal('6'),
            package_price=Decimal('300'),fixed_monthly_payment=Decimal('0'),package_charged_amount=Decimal('0'),
            package_pricing_base_seconds=0,package_pricing_base_amount=Decimal('0'),
            period_start=today,next_renewal_date=today+timedelta(days=20),renewal_day=(today+timedelta(days=20)).day,
            used_seconds=0,configured=True,
        )
        self.s.add_all([self.account,Setting(key='total_minutes_limit',value='100')]); self.s.commit()

    def tearDown(self):
        self.s.close(); self.engine.dispose()

    def call(self,seconds,external_id):
        row=Call(external_id=external_id,duration=seconds,status='queued')
        self.s.add(row); self.s.flush(); return row

    def test_charges_exact_seconds_without_rounding_call_to_minute(self):
        usage=reserve_transcription_usage(self.s,self.call(30,'billing-30s'))
        self.assertEqual(_money(usage.charged_amount),Decimal('1.500000'))
        self.assertEqual(usage.within_limit_seconds,30)
        self.assertEqual(_money(self.account.balance),Decimal('98.500000'))

    def test_call_crossing_limit_is_split_between_both_prices(self):
        self.s.get(Setting,'total_minutes_limit').value='2'
        self.account.package_price=Decimal('6'); self.account.used_seconds=90
        self.account.package_charged_amount=Decimal('4.5')
        usage=reserve_transcription_usage(self.s,self.call(60,'billing-split'))
        self.assertEqual(usage.within_limit_seconds,30)
        self.assertEqual(usage.over_limit_seconds,30)
        self.assertEqual(_money(usage.charged_amount),Decimal('4.500000'))

    def test_non_terminating_minute_price_finishes_at_exact_package_total(self):
        self.s.get(Setting,'total_minutes_limit').value='3'
        self.account.balance=Decimal('10'); self.account.package_price=Decimal('1.00')
        self.account.price_within_limit=Decimal('0.333333')
        charges=[]
        for number in range(3):
            usage=reserve_transcription_usage(self.s,self.call(60,f'billing-third-{number}'))
            charges.append(_money(usage.charged_amount))
        self.assertEqual(sum(charges,Decimal('0')),_money(Decimal('1.00')))
        self.assertEqual(_money(self.account.package_charged_amount),_money(Decimal('1.00')))
        self.assertEqual(_money(self.account.balance),Decimal('9.000000'))

    def test_package_price_change_does_not_rebill_already_used_seconds(self):
        self.account.used_seconds=60; self.account.package_charged_amount=Decimal('3')
        admin=User(id=8,email='package@test.local',name='Админ',role='admin',password_hash='x')
        self.s.add(admin); self.s.commit(); before=self.account.balance
        payload={'total_minutes_limit':'100','transcription_package_price':'400',
                 'transcription_price_over_limit':'6','transcription_next_renewal_date':
                 (_msk_today()+timedelta(days=10)).isoformat()}
        settings_save(payload,admin,self.s)
        self.assertEqual(_money(self.account.balance),_money(before))
        self.assertEqual(self.account.package_pricing_base_seconds,60)
        self.assertEqual(_money(self.account.package_pricing_base_amount),Decimal('3.000000'))
        self.assertEqual(_money(self.account.package_price),Decimal('400.000000'))

    def test_same_call_is_never_charged_twice(self):
        call=self.call(40,'billing-idempotent')
        first=reserve_transcription_usage(self.s,call)
        balance=self.account.balance; used=self.account.used_seconds
        second=reserve_transcription_usage(self.s,call)
        self.assertEqual(first.id,second.id)
        self.assertEqual(self.account.balance,balance)
        self.assertEqual(self.account.used_seconds,used)
        self.assertEqual(len(self.s.scalars(select(TranscriptionUsage)).all()),1)

    def test_insufficient_balance_does_not_reserve_or_debit(self):
        self.account.balance=Decimal('0.99')
        call=self.call(30,'billing-no-money')
        with self.assertRaises(TranscriptionFundsError): reserve_transcription_usage(self.s,call)
        self.assertEqual(_money(self.account.balance),Decimal('0.990000'))
        self.assertEqual(self.account.used_seconds,0)
        self.assertIsNone(self.s.scalar(select(TranscriptionUsage).where(TranscriptionUsage.call_id==call.id)))

    def test_monthly_reset_without_fixed_payment_keeps_money_and_resets_package_seconds(self):
        today=_msk_today(); self.account.used_seconds=12345; self.account.balance=Decimal('77.25')
        self.account.period_start=today-timedelta(days=30); self.account.next_renewal_date=today; self.account.renewal_day=today.day
        account=_billing_account(self.s,lock=True)
        self.assertEqual(account.used_seconds,0)
        self.assertEqual(_money(account.package_charged_amount),Decimal('0.000000'))
        self.assertEqual(account.package_pricing_base_seconds,0)
        self.assertEqual(_money(account.balance),Decimal('77.250000'))
        self.assertGreater(account.next_renewal_date,today)

    def test_fixed_payment_is_charged_once_on_package_renewal(self):
        today=_msk_today();self.account.balance=Decimal('77.25');self.account.fixed_monthly_payment=Decimal('10.50')
        self.account.period_start=today-timedelta(days=30);self.account.next_renewal_date=today;self.account.renewal_day=today.day
        account=_billing_account(self.s,lock=True)
        self.assertEqual(_money(account.balance),Decimal('66.750000'))
        payment=self.s.scalar(select(BillingTransaction).where(BillingTransaction.category=='fixed_payment'))
        self.assertIsNotNone(payment);self.assertEqual(payment.effective_day,today)
        self.assertEqual(_money(payment.amount_delta),Decimal('-10.500000'))
        _billing_account(self.s,lock=True)
        self.assertEqual(_money(account.balance),Decimal('66.750000'))
        self.assertEqual(len(self.s.scalars(select(BillingTransaction).where(BillingTransaction.category=='fixed_payment')).all()),1)

    def test_fixed_payment_can_create_debt_and_zero_disables_it(self):
        today=_msk_today();self.account.balance=Decimal('5');self.account.fixed_monthly_payment=Decimal('10')
        self.account.next_renewal_date=today;self.account.renewal_day=today.day
        _billing_account(self.s,lock=True)
        self.assertEqual(_money(self.account.balance),Decimal('-5.000000'))
        self.s.query(BillingTransaction).delete();self.account.balance=Decimal('5');self.account.fixed_monthly_payment=Decimal('0')
        self.account.period_start=today-timedelta(days=30);self.account.next_renewal_date=today
        _billing_account(self.s,lock=True)
        self.assertEqual(_money(self.account.balance),Decimal('5.000000'))
        self.assertEqual(len(self.s.scalars(select(BillingTransaction).where(BillingTransaction.category=='fixed_payment')).all()),0)

    def test_balance_is_visible_only_to_admin_and_supervisor(self):
        admin=User(id=1,email='admin@test.local',name='Админ',role='admin',password_hash='x')
        supervisor=User(id=2,email='boss@test.local',name='Руководитель',role='supervisor',password_hash='x')
        analyst=User(id=3,email='analyst@test.local',name='Аналитик',role='analyst',password_hash='x')
        self.s.add_all([admin,supervisor,analyst]); self.s.commit()
        self.assertEqual(me(admin,self.s)['billing_balance'],100.0)
        self.assertEqual(me(supervisor,self.s)['billing_balance'],100.0)
        self.assertNotIn('billing_balance',me(analyst,self.s))

    def test_only_admin_can_change_tariff_and_balance_is_not_directly_editable(self):
        admin=User(id=1,email='admin2@test.local',name='Админ',role='admin',password_hash='x')
        supervisor=User(id=2,email='boss2@test.local',name='Руководитель',role='supervisor',password_hash='x')
        self.s.add_all([admin,supervisor]); self.s.commit()
        billing={'transcription_package_price':'300','transcription_price_over_limit':'6','transcription_balance':'250.25','transcription_next_renewal_date':(_msk_today()+timedelta(days=10)).isoformat()}
        with self.assertRaises(HTTPException) as denied:
            settings_save(billing,supervisor,self.s)
        self.assertEqual(denied.exception.status_code,403)
        payload={'company_type':COMPANY_TYPES[0],'company_description':'Тестовая компания','total_minutes_limit':'100',**billing}
        settings_save(payload,admin,self.s)
        self.assertEqual(_money(self.account.balance),Decimal('100.000000'))
        self.assertIsNone(self.s.scalar(select(TranscriptionBalanceAdjustment)))

    def test_first_activation_starts_fresh_package_without_retroactive_usage(self):
        self.account.configured=False; self.account.used_seconds=98765
        admin=User(id=1,email='activation@test.local',name='Админ',role='admin',password_hash='x')
        self.s.add(admin); self.s.commit()
        payload={'company_type':COMPANY_TYPES[0],'company_description':'Тестовая компания','total_minutes_limit':'100',
                 'transcription_package_price':'300','transcription_price_over_limit':'6',
                 'transcription_fixed_monthly_payment':'125.50',
                 'transcription_next_renewal_date':(_msk_today()+timedelta(days=10)).isoformat()}
        result=settings_save(payload,admin,self.s)
        self.assertTrue(self.account.configured)
        self.assertEqual(self.account.used_seconds,0)
        self.assertEqual(self.account.period_start,_msk_today())
        self.assertEqual(_money(self.account.balance),Decimal('100.000000'))
        self.assertEqual(_money(self.account.fixed_monthly_payment),Decimal('125.500000'))
        self.assertEqual(result['billing']['fixed_monthly_payment'],125.5)
        settings_source=(Path(__file__).resolve().parents[1]/'app'/'static'/'settings-pages.js').read_text(encoding='utf-8')
        self.assertIn('id="transcription_fixed_monthly_payment"',settings_source)
        self.assertIn('0 — без фиксированного платежа',settings_source)

    def test_fixed_payment_validation_rejects_negative_amount(self):
        admin=User(id=9,email='fixed-payment@test.local',name='Админ',role='admin',password_hash='x')
        self.s.add(admin);self.s.commit()
        payload={'total_minutes_limit':'100','transcription_package_price':'300','transcription_fixed_monthly_payment':'-1',
                 'transcription_price_over_limit':'6','transcription_next_renewal_date':(_msk_today()+timedelta(days=10)).isoformat()}
        with self.assertRaises(HTTPException) as invalid:
            settings_save(payload,admin,self.s)
        self.assertEqual(invalid.exception.status_code,422)


class FixedMonthlyPaymentMigrationSQLiteTest(unittest.TestCase):
    def test_upgrade_adds_zero_default_without_changing_existing_account(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql('''CREATE TABLE transcription_billing_accounts (
                    id INTEGER PRIMARY KEY,balance NUMERIC(14,6) NOT NULL,package_price NUMERIC(14,2) NOT NULL
                )''')
                connection.exec_driver_sql("INSERT INTO transcription_billing_accounts(id,balance,package_price) VALUES (1,77.25,300)")
                module_path=Path(__file__).resolve().parents[1]/'migrations'/'versions'/'20261203_26_fixed_monthly_payment.py'
                spec=importlib.util.spec_from_file_location('fixed_monthly_payment_migration_test',module_path)
                migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
                migration.op=Operations(MigrationContext.configure(connection));migration.upgrade();connection.commit()
                row=connection.exec_driver_sql('SELECT balance,package_price,fixed_monthly_payment FROM transcription_billing_accounts WHERE id=1').one()
                self.assertEqual(Decimal(str(row[0])),Decimal('77.25'))
                self.assertEqual(Decimal(str(row[1])),Decimal('300'))
                self.assertEqual(Decimal(str(row[2])),Decimal('0'))
        finally:
            engine.dispose()


class PackagePriceMigrationSQLiteTest(unittest.TestCase):
    def test_upgrade_backfills_current_period_without_changing_balance(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql('CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY,value TEXT NOT NULL)')
                connection.exec_driver_sql("INSERT INTO settings(key,value) VALUES ('total_minutes_limit','120000')")
                connection.exec_driver_sql('''CREATE TABLE transcription_billing_accounts (
                    id INTEGER PRIMARY KEY,balance NUMERIC(14,6) NOT NULL,price_within_limit NUMERIC(12,6) NOT NULL,
                    price_over_limit NUMERIC(12,6) NOT NULL,period_start DATE NOT NULL,next_renewal_date DATE NOT NULL,
                    renewal_day INTEGER NOT NULL,used_seconds BIGINT NOT NULL,configured BOOLEAN NOT NULL,updated_at DATETIME
                )''')
                connection.exec_driver_sql("""INSERT INTO transcription_billing_accounts
                    (id,balance,price_within_limit,price_over_limit,period_start,next_renewal_date,renewal_day,used_seconds,configured)
                    VALUES (1,28235.805847,0.333334,0.5,'2026-11-12','2026-12-12',12,2117224,1)""")
                module_path=Path(__file__).resolve().parents[1]/'migrations'/'versions'/'20261120_19_package_price_billing.py'
                spec=importlib.util.spec_from_file_location('package_price_migration_test',module_path)
                migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
                migration.op=Operations(MigrationContext.configure(connection));migration.upgrade();connection.commit()
                row=connection.exec_driver_sql('''SELECT balance,package_price,package_charged_amount,
                    package_pricing_base_seconds,package_pricing_base_amount FROM transcription_billing_accounts WHERE id=1''').one()
                self.assertEqual(Decimal(str(row[0])),Decimal('28235.805847'))
                self.assertEqual(Decimal(str(row[1])),Decimal('40000.08'))
                self.assertEqual(Decimal(str(row[2])),Decimal('11762.379080'))
                self.assertEqual(row[3],2117224)
                self.assertEqual(Decimal(str(row[4])),Decimal('11762.379080'))
        finally:
            engine.dispose()


if __name__=='__main__': unittest.main()
