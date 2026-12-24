"""Payment and invoice reads, preserving the original row-lock order."""
from sqlalchemy import select
from app.modules.settings.models import Setting
from .models import BillingTransaction, BillingInvoice


def transaction_by_key(s,key):
    return s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key))


def locked_invoice_number(s):
    return s.scalar(select(Setting).where(Setting.key=='organization_contract_number').with_for_update())


def invoice_by_key(s,key):
    return s.scalar(select(BillingInvoice).where(BillingInvoice.idempotency_key==key))


def invoice_id_by_number(s,number):
    return s.scalar(select(BillingInvoice.id).where(BillingInvoice.number==number))


def invoice(s,invoice_id):
    return s.get(BillingInvoice,invoice_id)
