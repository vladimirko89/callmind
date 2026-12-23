"""Manual payments and compensating daily reversals with original locking."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import admin, manager
from .models import BillingTransaction
from .money import _money, _billing_value, _validate_idempotency
from .account import _billing_account, _msk_today
from .history import _billing_history_period, _billing_daily_rows, BILLING_CATEGORY_LABELS


def billing_history(page:int=1,page_size:int=25,date_from:str='',date_to:str='',u=Depends(manager),s:Session=Depends(db)):
    date_from_value,date_to_value=_billing_history_period(date_from,date_to)
    account=_billing_account(s,lock=True);s.flush()
    rows=_billing_daily_rows(s,date_from_value,date_to_value);page=max(1,int(page or 1));page_size=max(1,min(int(page_size or 25),100))
    total=len(rows);pages=max(1,(total+page_size-1)//page_size);page=min(page,pages);items=rows[(page-1)*page_size:page*page_size]
    s.commit()
    return {'items':[{'day':item['day'].isoformat(),'category':item['category'],'label':item['label'],'details':item['details'],
                      'amount_delta':float(_money(item['amount_delta'])),'operations':item['operations'],'calls':item['calls'],
                      'minutes':round(item['seconds']/60,2),'can_delete':u.role=='admin'} for item in items],
            'page':page,'page_size':page_size,'total':total,'pages':pages,'date_from':date_from_value.isoformat(),
            'date_to':date_to_value.isoformat(),'balance':float(_money(account.balance))}

def billing_credit(p:dict,u=Depends(admin),s:Session=Depends(db)):
    amount=_billing_value(p.get('amount'),'Сумма зачисления',1000000000000)
    if amount<=0: raise HTTPException(422,'Сумма зачисления должна быть больше нуля')
    key=_validate_idempotency(p.get('idempotency_key'));description=str(p.get('description') or 'Ручное зачисление платежа').strip()[:500]
    account=_billing_account(s,lock=True)
    existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key))
    if existing:
        return {'ok':True,'replayed':True,'balance':float(_money(account.balance)),'transaction_id':existing.id}
    before=_money(account.balance);after=_money(before+amount);account.balance=after;account.updated_at=datetime.utcnow()
    entry=BillingTransaction(account_id=account.id,idempotency_key=key,kind='manual_credit',category='manual_credit',
        reference_type='manual_payment',reference_id=0,amount_delta=amount,balance_before=before,balance_after=after,
        effective_day=_msk_today(),created_by_user_id=u.id,description=description)
    s.add(entry);s.flush();entry.reference_id=entry.id;s.commit()
    return {'ok':True,'replayed':False,'balance':float(after),'transaction_id':entry.id}

def billing_debit(p:dict,u=Depends(admin),s:Session=Depends(db)):
    amount=_billing_value(p.get('amount'),'Сумма списания',1000000000000)
    if amount<=0: raise HTTPException(422,'Сумма списания должна быть больше нуля')
    key=_validate_idempotency(p.get('idempotency_key'));description=str(p.get('description') or 'Ручное списание с баланса').strip()[:500]
    account=_billing_account(s,lock=True)
    existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key))
    if existing:
        return {'ok':True,'replayed':True,'balance':float(_money(account.balance)),'transaction_id':existing.id}
    before=_money(account.balance)
    if amount>before: raise HTTPException(409,f'Недостаточно средств для списания. Баланс: {float(before):.2f} ₽')
    after=_money(before-amount);account.balance=after;account.updated_at=datetime.utcnow()
    entry=BillingTransaction(account_id=account.id,idempotency_key=key,kind='manual_debit',category='manual_debit',
        reference_type='manual_debit',reference_id=0,amount_delta=-amount,balance_before=before,balance_after=after,
        effective_day=_msk_today(),created_by_user_id=u.id,description=description)
    s.add(entry);s.flush();entry.reference_id=entry.id;s.commit()
    return {'ok':True,'replayed':False,'balance':float(after),'transaction_id':entry.id}

def billing_history_reverse(p:dict,u=Depends(admin),s:Session=Depends(db)):
    try: day=date.fromisoformat(str(p.get('day') or '').strip())
    except ValueError: raise HTTPException(422,'Некорректная дата операции')
    category=str(p.get('category') or '').strip()
    if category not in BILLING_CATEGORY_LABELS: raise HTTPException(422,'Некорректный вид операции')
    try: expected=_money(Decimal(str(p.get('amount_delta')).replace(',','.')))
    except (InvalidOperation,TypeError,ValueError): raise HTTPException(422,'Некорректная сумма операции')
    key=_validate_idempotency(p.get('idempotency_key'));account=_billing_account(s,lock=True)
    existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key))
    if existing: return {'ok':True,'replayed':True,'balance':float(_money(account.balance))}
    row=next((item for item in _billing_daily_rows(s,day,day) if item['category']==category),None)
    if not row: raise HTTPException(409,'Операция уже удалена или сумма за день стала нулевой')
    current=_money(row['amount_delta'])
    if current!=expected: raise HTTPException(409,'Сумма за день изменилась. Обновите журнал и повторите действие')
    reversal=_money(-current);before=_money(account.balance);after=_money(before+reversal);account.balance=after;account.updated_at=datetime.utcnow()
    s.add(BillingTransaction(account_id=account.id,idempotency_key=key,kind='admin_day_reversal',category=category,
        reference_type='billing_day',reference_id=int(day.strftime('%Y%m%d')),amount_delta=reversal,balance_before=before,
        balance_after=after,effective_day=day,created_by_user_id=u.id,
        description=f'Удаление дневной операции: {BILLING_CATEGORY_LABELS[category]}'))
    s.commit();return {'ok':True,'replayed':False,'balance':float(after)}
