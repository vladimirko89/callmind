"""Invoice numbering, immutable requisites and PDF delivery."""
from . import queries
import json
import re
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.modules.settings.models import Setting
from app.modules.settings.requisites import organization_customer_snapshot, invoice_provider_snapshot, invoice_provider_requisites
from .models import BillingInvoice
from .money import _billing_value, _validate_idempotency


def next_document_number(current):
    value=str(current or '').strip(); match=re.fullmatch(r'(.*?)(\d+)',value)
    if not match: raise HTTPException(422,'Номер счёта-договора должен заканчиваться цифрами, например КМ-0001')
    prefix,digits=match.groups(); next_value=str(int(digits)+1).zfill(len(digits))
    if len(prefix+next_value)>80: raise HTTPException(422,'Номер счёта-договора слишком длинный')
    return prefix+next_value

def billing_invoice_create(p:dict,u=None,s:Session=None):
    amount=_billing_value(p.get('amount'),'Сумма счёта',999999999999)
    if amount<=0: raise HTTPException(422,'Сумма счёта должна быть больше нуля')
    amount=amount.quantize(Decimal('0.01'),rounding=ROUND_HALF_UP);key=_validate_idempotency(p.get('idempotency_key'))
    number_setting=queries.locked_invoice_number(s)
    if not number_setting or not str(number_setting.value or '').strip(): raise HTTPException(422,'Укажите номер счёта-договора в реквизитах организации')
    existing=queries.invoice_by_key(s,key)
    if existing:
        return {'id':existing.id,'number':existing.number,'amount':float(existing.amount),'next_number':number_setting.value,'replayed':True}
    customer=organization_customer_snapshot(s);provider=invoice_provider_snapshot(s);customer['_provider']=provider
    number=str(number_setting.value).strip();next_number=next_document_number(number)
    if queries.invoice_id_by_number(s,number):
        raise HTTPException(409,'Счёт с таким номером уже существует. Укажите следующий номер в реквизитах организации')
    invoice=BillingInvoice(idempotency_key=key,number=number,amount=amount,customer_json=json.dumps(customer,ensure_ascii=False),
        created_by_user_id=u.id,created_by_name=u.name or u.email,created_at=datetime.utcnow())
    s.add(invoice);s.flush();number_setting.value=next_number;s.commit()
    return {'id':invoice.id,'number':invoice.number,'amount':float(invoice.amount),'next_number':next_number,'replayed':False}

def billing_invoice_pdf(invoice_id:int,u=None,s:Session=None):
    """Preserve the historical Response-returning main.py entry point."""
    from .http import invoice_response
    return invoice_response(*invoice_document(invoice_id,u=u,s=s))

def invoice_document(invoice_id:int,u=None,s:Session=None):
    invoice=queries.invoice(s,invoice_id)
    if not invoice: raise HTTPException(404,'Счёт не найден')
    try: customer=json.loads(invoice.customer_json)
    except json.JSONDecodeError: raise HTTPException(500,'Повреждены сохранённые реквизиты счёта')
    try:
        from .invoice_pdf import build_invoice_pdf
        provider=customer.get('_provider') if isinstance(customer.get('_provider'),dict) else {
            key.removeprefix('invoice_provider_'):value for key,value in invoice_provider_requisites(s).items()
        }
        document=build_invoice_pdf(invoice.number,invoice.amount,customer,(invoice.created_at+timedelta(hours=3)).date(),provider)
    except Exception as exc:
        print('Invoice PDF error:',invoice.id,type(exc).__name__)
        raise HTTPException(500,'Не удалось сформировать PDF счёта') from None
    return document,invoice.id
