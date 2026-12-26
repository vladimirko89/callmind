"""Existing Moscow-day ledger aggregation, including legacy usage/adjustments."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import select, func, text, case, and_, or_
from sqlalchemy.orm import Session
from app.core.config import DATABASE_URL
from .models import BillingTransaction, TranscriptionUsage, TranscriptionBalanceAdjustment
from .money import _money, _decimal
from .account import _msk_today

BILLING_CATEGORY_LABELS={
    'manual_credit':'Зачисления','manual_debit':'Ручные списания','legacy_adjustment':'Ручные корректировки',
    'fixed_payment':'Фиксированный платеж',
    'transcription':'Транскрибация звонков','historical':'Исторические отчёты',
    'extra_report':'Дополнительные отчёты','research':'Исследования','microphones':'Микрофоны','knowledge':'База знаний','other':'Прочие операции',
}


def _billing_timestamp_day(column):
    if DATABASE_URL.startswith('postgresql'):
        return func.date(column+text("INTERVAL '3 hours'"))
    return func.date(column,'+3 hours')

def _billing_transaction_category():
    return case(
        (BillingTransaction.category!='',BillingTransaction.category),
        (BillingTransaction.kind.like('historical_report%'),'historical'),
        (BillingTransaction.kind.like('extra_report%'),'extra_report'),
        (BillingTransaction.kind.like('research_report%'),'research'),
        (BillingTransaction.kind.like('microphone_%'),'microphones'),
        (BillingTransaction.kind=='manual_credit','manual_credit'),
        (BillingTransaction.kind=='manual_debit','manual_debit'),
        else_='other',
    )

def _billing_daily_rows(s:Session,date_from:date,date_to:date):
    rows={}
    from_utc=datetime.combine(date_from,datetime.min.time())-timedelta(hours=3)
    to_utc=datetime.combine(date_to+timedelta(days=1),datetime.min.time())-timedelta(hours=3)
    def merge(day_value,category,amount,count=0,seconds=0):
        if not day_value: return
        day_value=date.fromisoformat(str(day_value)[:10]); key=(day_value,str(category or 'other'))
        item=rows.setdefault(key,{'day':day_value,'category':key[1],'amount_delta':Decimal('0'),'operations':0,'calls':0,'seconds':0})
        item['amount_delta']=_money(item['amount_delta']+_decimal(amount))
        if key[1]=='transcription': item['calls']+=int(count or 0)
        else: item['operations']+=int(count or 0)
        item['seconds']+=int(seconds or 0)

    transaction_day=func.coalesce(BillingTransaction.effective_day,_billing_timestamp_day(BillingTransaction.created_at)); transaction_category=_billing_transaction_category()
    transaction_window=or_(
        and_(BillingTransaction.effective_day>=date_from,BillingTransaction.effective_day<=date_to),
        and_(BillingTransaction.effective_day.is_(None),BillingTransaction.created_at>=from_utc,BillingTransaction.created_at<to_utc),
    )
    for day_value,category,amount,count_value in s.execute(select(transaction_day,transaction_category,func.coalesce(func.sum(BillingTransaction.amount_delta),0),func.count(BillingTransaction.id)).where(transaction_window).group_by(transaction_day,transaction_category)).all():
        merge(day_value,category,amount,count_value)

    usage_day=_billing_timestamp_day(TranscriptionUsage.created_at)
    for day_value,amount,count_value,seconds_value in s.execute(select(usage_day,func.coalesce(func.sum(TranscriptionUsage.charged_amount),0),func.count(TranscriptionUsage.id),func.coalesce(func.sum(TranscriptionUsage.seconds),0)).where(TranscriptionUsage.created_at>=from_utc,TranscriptionUsage.created_at<to_utc,TranscriptionUsage.status.in_(['reserved','consumed'])).group_by(usage_day)).all():
        merge(day_value,'transcription',-_decimal(amount),count_value,seconds_value)

    adjustment_day=_billing_timestamp_day(TranscriptionBalanceAdjustment.created_at)
    for day_value,amount,count_value in s.execute(select(adjustment_day,func.coalesce(func.sum(TranscriptionBalanceAdjustment.delta),0),func.count(TranscriptionBalanceAdjustment.id)).where(TranscriptionBalanceAdjustment.created_at>=from_utc,TranscriptionBalanceAdjustment.created_at<to_utc).group_by(adjustment_day)).all():
        merge(day_value,'legacy_adjustment',amount,count_value)

    result=[]
    for item in rows.values():
        amount=_money(item['amount_delta'])
        if amount==0: continue
        details=f"{item['calls']} звонков · {round(item['seconds']/60,2)} мин" if item['category']=='transcription' else (f"Операций: {item['operations']}" if item['operations'] else '')
        result.append({**item,'amount_delta':amount,'label':BILLING_CATEGORY_LABELS.get(item['category'],'Прочие операции'),'details':details})
    return sorted(result,key=lambda item:(item['day'],item['category']),reverse=True)

def _billing_history_period(date_from_value='',date_to_value=''):
    today=_msk_today()
    try:
        date_to=date.fromisoformat(str(date_to_value).strip()) if str(date_to_value or '').strip() else today
        date_from=date.fromisoformat(str(date_from_value).strip()) if str(date_from_value or '').strip() else date_to-timedelta(days=29)
    except ValueError: raise HTTPException(422,'Укажите корректный период истории платежей')
    if date_from>date_to: raise HTTPException(422,'Начало периода не может быть позже окончания')
    if (date_to-date_from).days>3660: raise HTTPException(422,'Период истории не должен превышать 10 лет')
    return date_from,date_to
