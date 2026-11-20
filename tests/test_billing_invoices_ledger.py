import json
import os
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO

os.environ.setdefault('DATABASE_URL', 'sqlite:////tmp/call_analytics_tests.sqlite3')

from fastapi import HTTPException
from pypdf import PdfReader
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.invoice_pdf import amount_in_words
from app.main import (
    Base,
    BillingInvoice,
    BillingTransaction,
    Setting,
    TranscriptionBillingAccount,
    TranscriptionUsage,
    User,
    _money,
    _msk_today,
    admin,
    billing_credit,
    billing_debit,
    billing_history,
    billing_history_reverse,
    billing_invoice_create,
    billing_invoice_pdf,
    me,
    next_document_number,
)


class BillingInvoicesLedgerTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(self.engine, expire_on_commit=False)
        self.s = self.Session()
        today = _msk_today()
        self.admin = User(id=1, email='admin@test.local', name='Администратор', role='admin', password_hash='x')
        self.supervisor = User(id=2, email='boss@test.local', name='Руководитель', role='supervisor', password_hash='x')
        self.analyst = User(id=3, email='analyst@test.local', name='Аналитик', role='analyst', password_hash='x')
        self.account = TranscriptionBillingAccount(
            id=1,
            balance=Decimal('100'),
            price_within_limit=Decimal('0.33'),
            price_over_limit=Decimal('0.50'),
            period_start=today,
            next_renewal_date=today + timedelta(days=20),
            renewal_day=(today + timedelta(days=20)).day,
            used_seconds=0,
            configured=True,
        )
        self.s.add_all([self.admin, self.supervisor, self.analyst, self.account])
        self.s.commit()

    def tearDown(self):
        self.s.close()
        self.engine.dispose()

    def requisites(self, number='КМ-0099', include_provider=True):
        values = {
            'organization_legal_name': 'ООО «Тест»',
            'organization_legal_address': '123456, г. Москва, ул. Тестовая, д. 1',
            'organization_inn': '7701234567',
            'organization_kpp': '770101001',
            'organization_ogrn': '1237700123456',
            'organization_settlement_account': '40702810900000000001',
            'organization_bank_name': 'ПАО «Тест Банк»',
            'organization_correspondent_account': '30101810400000000001',
            'organization_bik': '044525001',
            'organization_director_name': 'Иванов Иван Иванович',
            'organization_contract_number': number,
        }
        if include_provider:
            values.update({
                'invoice_provider_name': 'ИП Поставщик Пётр Петрович',
                'invoice_provider_short_name': 'Поставщик П.П.',
                'invoice_provider_legal_address': '690000, г. Владивосток, ул. Морская, д. 1',
                'invoice_provider_inn': '250100000001',
                'invoice_provider_kpp': '',
                'invoice_provider_ogrn': '325250100000001',
                'invoice_provider_settlement_account': '40802810900000000001',
                'invoice_provider_bank_name': 'ПАО «Банк поставщика»',
                'invoice_provider_correspondent_account': '30101810400000000002',
                'invoice_provider_bik': '040507001',
            })
        self.s.add_all([Setting(key=key, value=value) for key, value in values.items()])
        self.s.commit()

    def test_manual_credit_is_idempotent_and_admin_only(self):
        payload = {'amount': '250.25', 'description': 'Оплата', 'idempotency_key': 'credit:test:0001'}
        result = billing_credit(payload, self.admin, self.s)
        self.assertEqual(result['balance'], 350.25)
        replay = billing_credit(payload, self.admin, self.s)
        self.assertTrue(replay['replayed'])
        self.assertEqual(_money(self.account.balance), Decimal('350.250000'))
        self.assertEqual(len(self.s.scalars(select(BillingTransaction)).all()), 1)
        with self.assertRaises(HTTPException):
            admin(self.supervisor)

    def test_me_marks_balance_low_only_below_fifteen_percent_of_package(self):
        self.account.package_price = Decimal('1000')
        self.account.balance = Decimal('149.99')
        self.s.commit()
        low = me(self.admin, self.s)
        self.assertEqual(low['billing_package_price'], 1000.0)
        self.assertTrue(low['billing_low_balance'])

        self.account.balance = Decimal('150')
        self.s.commit()
        threshold = me(self.supervisor, self.s)
        self.assertFalse(threshold['billing_low_balance'])
        self.assertNotIn('billing_low_balance', me(self.analyst, self.s))

    def test_manual_debit_is_idempotent_visible_in_history_and_reversible(self):
        payload = {'amount': '25.50', 'description': 'Ручная корректировка', 'idempotency_key': 'debit:test:0001'}
        result = billing_debit(payload, self.admin, self.s)
        self.assertEqual(result['balance'], 74.5)
        replay = billing_debit(payload, self.admin, self.s)
        self.assertTrue(replay['replayed'])
        self.assertEqual(len(self.s.scalars(select(BillingTransaction)).all()), 1)

        day = _msk_today().isoformat()
        history = billing_history(1, 25, day, day, self.admin, self.s)
        debit_row = next(row for row in history['items'] if row['category'] == 'manual_debit')
        self.assertEqual(debit_row['label'], 'Ручные списания')
        self.assertEqual(debit_row['amount_delta'], -25.5)

        restored = billing_history_reverse({
            'day': day,
            'category': 'manual_debit',
            'amount_delta': '-25.5',
            'idempotency_key': 'reverse:debit:0001',
        }, self.admin, self.s)
        self.assertEqual(restored['balance'], 100.0)
        history = billing_history(1, 25, day, day, self.admin, self.s)
        self.assertNotIn('manual_debit', {row['category'] for row in history['items']})

        with self.assertRaises(HTTPException) as error:
            billing_debit({'amount': '100.01', 'idempotency_key': 'debit:test:too-large'}, self.admin, self.s)
        self.assertEqual(error.exception.status_code, 409)

    def test_history_is_grouped_by_day_and_category(self):
        event_time = datetime(2026, 11, 19, 10, 0, 0)
        self.s.add_all([
            TranscriptionUsage(
                call_id=101, period_start=date(2026, 11, 1), seconds=60, status='consumed',
                charged_amount=Decimal('0.33'), created_at=event_time,
            ),
            TranscriptionUsage(
                call_id=102, period_start=date(2026, 11, 1), seconds=120, status='reserved',
                charged_amount=Decimal('0.66'), created_at=event_time,
            ),
            BillingTransaction(
                account_id=1, idempotency_key='historical:test:1', kind='historical_report_reserve',
                reference_type='historical_report', reference_id=1, amount_delta=Decimal('-15'),
                balance_before=Decimal('100'), balance_after=Decimal('85'), category='historical',
                effective_day=date(2026, 11, 19), created_at=event_time,
            ),
            BillingTransaction(
                account_id=1, idempotency_key='research:test:1', kind='research_report_reserve',
                reference_type='research_report', reference_id=1, amount_delta=Decimal('-10'),
                balance_before=Decimal('85'), balance_after=Decimal('75'), category='research',
                effective_day=date(2026, 11, 19), created_at=event_time,
            ),
        ])
        self.s.commit()
        data = billing_history(1, 25, '2026-11-19', '2026-11-19', self.supervisor, self.s)
        by_category = {row['category']: row for row in data['items']}
        self.assertEqual(set(by_category), {'transcription', 'historical', 'research'})
        self.assertEqual(by_category['transcription']['calls'], 2)
        self.assertEqual(by_category['transcription']['minutes'], 3.0)
        self.assertEqual(by_category['transcription']['amount_delta'], -0.99)
        self.assertFalse(by_category['research']['can_delete'])

    def test_reversal_changes_balance_and_removes_daily_row_without_erasing_audit(self):
        created = billing_credit({'amount': '50', 'idempotency_key': 'credit:reverse:1'}, self.admin, self.s)
        day = _msk_today().isoformat()
        result = billing_history_reverse({
            'day': day,
            'category': 'manual_credit',
            'amount_delta': '50',
            'idempotency_key': 'reverse:credit:1',
        }, self.admin, self.s)
        self.assertEqual(result['balance'], 100.0)
        history = billing_history(1, 25, day, day, self.admin, self.s)
        self.assertNotIn('manual_credit', {row['category'] for row in history['items']})
        self.assertEqual(len(self.s.scalars(select(BillingTransaction)).all()), 2)
        replay = billing_history_reverse({
            'day': day,
            'category': 'manual_credit',
            'amount_delta': '50',
            'idempotency_key': 'reverse:credit:1',
        }, self.admin, self.s)
        self.assertTrue(replay['replayed'])
        self.assertEqual(created['transaction_id'], 1)

    def test_invoice_uses_snapshot_increments_number_and_generates_pdf(self):
        self.requisites()
        payload = {'amount': '40000', 'idempotency_key': 'invoice:test:0001'}
        created = billing_invoice_create(payload, self.supervisor, self.s)
        self.assertEqual(created['number'], 'КМ-0099')
        self.assertEqual(created['next_number'], 'КМ-0100')
        replay = billing_invoice_create(payload, self.supervisor, self.s)
        self.assertTrue(replay['replayed'])
        self.assertEqual(self.s.get(Setting, 'organization_contract_number').value, 'КМ-0100')
        self.assertEqual(len(self.s.scalars(select(BillingInvoice)).all()), 1)
        invoice = self.s.get(BillingInvoice, created['id'])
        snapshot = json.loads(invoice.customer_json)
        self.assertEqual(snapshot['legal_name'], 'ООО «Тест»')
        self.assertEqual(snapshot['_provider']['name'], 'ИП Поставщик Пётр Петрович')
        self.assertEqual(snapshot['_provider']['inn'], '250100000001')
        response = billing_invoice_pdf(created['id'], self.supervisor, self.s)
        self.assertEqual(response.media_type, 'application/pdf')
        self.assertTrue(response.body.startswith(b'%PDF-'))
        self.assertGreater(len(response.body), 10_000)
        pdf_text='\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(response.body)).pages)
        self.assertIn('ИП Поставщик Пётр Петрович',pdf_text)
        self.assertIn('250100000001',pdf_text)

    def test_missing_provider_requisites_do_not_consume_number(self):
        self.requisites(include_provider=False)
        with self.assertRaises(HTTPException) as error:
            billing_invoice_create({'amount': '100', 'idempotency_key': 'invoice:missing-provider:1'}, self.admin, self.s)
        self.assertEqual(error.exception.status_code, 422)
        self.assertIn('реквизиты поставщика', error.exception.detail)
        self.assertEqual(self.s.get(Setting, 'organization_contract_number').value, 'КМ-0099')

    def test_missing_requisites_do_not_consume_number(self):
        self.s.add(Setting(key='organization_contract_number', value='КМ-0001'))
        self.s.commit()
        with self.assertRaises(HTTPException) as error:
            billing_invoice_create({'amount': '100', 'idempotency_key': 'invoice:missing:1'}, self.admin, self.s)
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(self.s.get(Setting, 'organization_contract_number').value, 'КМ-0001')

    def test_number_and_amount_words(self):
        self.assertEqual(next_document_number('КМ-0099'), 'КМ-0100')
        self.assertEqual(amount_in_words(40000), 'Сорок тысяч рублей 00 копеек')
        self.assertEqual(amount_in_words('101.01'), 'Сто один рубль 01 копейка')


if __name__ == '__main__':
    unittest.main()
