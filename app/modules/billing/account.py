"""Account renewal, package pricing and existing quota calculations."""
import os
import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.config import DATABASE_URL
from app.modules.settings.service import getset
from .models import TranscriptionUsage, TranscriptionBillingAccount, BillingTransaction
from .money import _money, _decimal


def _month_bounds():
    now_msk=datetime.now(timezone(timedelta(hours=3)))
    start=now_msk.replace(day=1,hour=0,minute=0,second=0,microsecond=0).replace(tzinfo=None)
    if now_msk.month==12:
        nxt=now_msk.replace(year=now_msk.year+1,month=1,day=1,hour=0,minute=0,second=0,microsecond=0)
    else:
        nxt=now_msk.replace(month=now_msk.month+1,day=1,hour=0,minute=0,second=0,microsecond=0)
    return start,nxt.replace(tzinfo=None)

def _msk_today(): return datetime.now(timezone(timedelta(hours=3))).date()

def _next_renewal_date(current:date,renewal_day:int):
    year=current.year+(1 if current.month==12 else 0); month=1 if current.month==12 else current.month+1
    day=min(max(1,min(int(renewal_day or 1),31)),calendar.monthrange(year,month)[1])
    return date(year,month,day)

def _charge_fixed_payment_for_renewal(s:Session,account:TranscriptionBillingAccount,renewal_date:date):
    amount=max(Decimal('0'),_money(getattr(account,'fixed_monthly_payment',0)))
    if amount<=0: return None
    key=f'fixed-payment:{renewal_date.isoformat()}'
    existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key))
    if existing: return existing
    before=_money(account.balance);after=_money(before-amount);account.balance=after;account.updated_at=datetime.utcnow()
    entry=BillingTransaction(account_id=account.id,idempotency_key=key,kind='fixed_monthly_payment',category='fixed_payment',
        effective_day=renewal_date,reference_type='billing_period',reference_id=int(renewal_date.strftime('%Y%m%d')),
        amount_delta=-amount,balance_before=before,balance_after=after,
        description=f'Фиксированный платеж за период с {renewal_date.strftime("%d.%m.%Y")}')
    s.add(entry);s.flush();return entry

def _billing_account(s:Session,lock=False):
    stmt=select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1)
    if lock: stmt=stmt.with_for_update()
    account=s.scalar(stmt)
    if not account:
        start,renew=_month_bounds(); period_start=start.date()
        used=int(s.scalar(select(func.coalesce(func.sum(TranscriptionUsage.seconds),0)).where(
            TranscriptionUsage.period_start==period_start,TranscriptionUsage.status.in_(['reserved','consumed']))) or 0)
        account=TranscriptionBillingAccount(id=1,balance=Decimal('0'),price_within_limit=Decimal('0'),price_over_limit=Decimal('0'),
            package_price=Decimal('0'),fixed_monthly_payment=Decimal('0'),package_charged_amount=Decimal('0'),package_pricing_base_seconds=0,
            package_pricing_base_amount=Decimal('0'),period_start=period_start,next_renewal_date=renew.date(),
            renewal_day=renew.day,used_seconds=used,configured=False)
        s.add(account); s.flush()
    today=_msk_today()
    if not account.period_start: account.period_start=today.replace(day=1)
    if not account.next_renewal_date:
        account.next_renewal_date=_next_renewal_date(account.period_start,account.renewal_day or 1)
    if not lock and not DATABASE_URL.startswith('sqlite') and today>=account.next_renewal_date:
        s.expire(account)
        account=s.scalar(select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1).with_for_update())
    while today>=account.next_renewal_date:
        renewal_date=account.next_renewal_date;_charge_fixed_payment_for_renewal(s,account,renewal_date)
        account.period_start=renewal_date
        account.next_renewal_date=_next_renewal_date(renewal_date,account.renewal_day or renewal_date.day)
        account.used_seconds=0; account.package_charged_amount=Decimal('0'); account.package_pricing_base_seconds=0
        account.package_pricing_base_amount=Decimal('0'); account.updated_at=datetime.utcnow()
    if account.configured and _money(getattr(account,'package_price',0))==0 and _money(account.price_within_limit)>0:
        limit=max(Decimal('0'),_decimal(getset(s,'total_minutes_limit','0')))
        limit_seconds=max(0,int((limit*Decimal(60)).to_integral_value(rounding=ROUND_HALF_UP)))
        package_price=_money(limit*_money(account.price_within_limit)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
        used_within=min(max(0,int(account.used_seconds or 0)),limit_seconds) if limit_seconds>0 else 0
        charged=min(package_price,_money(Decimal(used_within)*_money(account.price_within_limit)/Decimal(60)))
        account.package_price=package_price; account.package_charged_amount=charged
        account.package_pricing_base_seconds=used_within; account.package_pricing_base_amount=charged
    return account

def _package_total(account:TranscriptionBillingAccount,limit_minutes):
    limit=max(Decimal('0'),_decimal(limit_minutes))
    configured=max(Decimal('0'),_money(getattr(account,'package_price',0)))
    if configured>0 or limit<=0: return configured
    # Backward compatibility for an account created before package_price existed.
    return _money(limit*max(Decimal('0'),_money(account.price_within_limit)))

def _package_minute_price(package_price,limit_minutes):
    limit=max(Decimal('0'),_decimal(limit_minutes))
    return Decimal('0') if limit<=0 else _money(_money(package_price)/limit)

def _billing_quote(account:TranscriptionBillingAccount,limit_minutes,duration_sec:int):
    duration=max(0,int(duration_sec or 0)); used=max(0,int(account.used_seconds or 0))
    limit_seconds=max(0,int((_decimal(limit_minutes)*Decimal(60)).to_integral_value(rounding=ROUND_HALF_UP)))
    within=min(duration,max(0,limit_seconds-used)) if limit_seconds>0 else 0
    over=duration-within
    package_price=_package_total(account,limit_minutes); within_price=_package_minute_price(package_price,limit_minutes)
    over_price=max(Decimal('0'),_money(account.price_over_limit))
    charged=max(Decimal('0'),min(package_price,_money(getattr(account,'package_charged_amount',0))))
    base_seconds=max(0,min(int(getattr(account,'package_pricing_base_seconds',0) or 0),used,limit_seconds))
    base_amount=max(Decimal('0'),min(charged,package_price,_money(getattr(account,'package_pricing_base_amount',0))))
    within_amount=Decimal('0')
    if within>0 and limit_seconds>0 and package_price>charged:
        used_after=min(limit_seconds,used+within)
        if used_after>=limit_seconds:
            target=package_price
        elif limit_seconds<=base_seconds:
            target=charged
        else:
            progress=max(0,used_after-base_seconds)
            target=_money(base_amount+(package_price-base_amount)*Decimal(progress)/Decimal(limit_seconds-base_seconds))
        within_amount=max(Decimal('0'),_money(target-charged))
    over_amount=_money(Decimal(over)*over_price/Decimal(60))
    amount=_money(within_amount+over_amount)
    balance=_money(account.balance)
    return {'seconds':duration,'within_limit_seconds':within,'over_limit_seconds':over,'amount':amount,
            'within_amount':within_amount,'over_amount':over_amount,'package_price':package_price,
            'price_within_limit':within_price,'price_over_limit':over_price,
            'balance':balance,'sufficient':amount<=balance,'limit_seconds':limit_seconds}

def transcription_quota(s:Session):
    account=_billing_account(s)
    limit=max(Decimal('0'),_decimal(getset(s,'total_minutes_limit',os.getenv('TOTAL_MINUTES_LIMIT','2000')) or 0))
    used_sec=max(0,int(account.used_seconds or 0)); used=round(used_sec/60.0,2)
    remaining=None if limit<=0 else round(max(0.0,float(limit)-used_sec/60.0),2)
    one_second=_billing_quote(account,limit,1)
    configured=bool(account.configured)
    balance_exhausted=bool(configured and not one_second['sufficient'])
    legacy_exhausted=bool(not configured and limit>0 and Decimal(used_sec)/Decimal(60)>=limit)
    package_price=_package_total(account,limit); within_price=_package_minute_price(package_price,limit)
    return {'limit':float(limit),'used':used,'used_seconds':used_sec,'remaining':remaining,
            'renewal_date':account.next_renewal_date.isoformat(),'period_start':account.period_start.isoformat(),
            'exhausted':balance_exhausted or legacy_exhausted,'balance_exhausted':balance_exhausted,
            'configured':configured,'balance':float(_money(account.balance)),
            'price_within_limit':float(within_price),
            'price_over_limit':float(_money(account.price_over_limit)),
            'package_cost':float(package_price),'package_price':float(package_price),
            'fixed_monthly_payment':float(max(Decimal('0'),_money(getattr(account,'fixed_monthly_payment',0))))}
