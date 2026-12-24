"""Exactly-once reservations and consumption in the caller's transaction."""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from .models import TranscriptionUsage
from .money import _money, TranscriptionFundsError
from .account import _billing_account, _billing_quote, transcription_quota


def reserve_transcription_usage(s:Session,c:Call):
    """Atomically reserve package seconds and money once per call."""
    account=_billing_account(s,lock=True)
    usage=s.scalar(select(TranscriptionUsage).where(TranscriptionUsage.call_id==c.id).with_for_update())
    if usage: return usage
    q=transcription_quota(s); duration=max(0,int(c.duration or 0)); quote=_billing_quote(account,q['limit'],duration)
    if account.configured:
        if not quote['sufficient']:
            q['required_amount']=float(quote['amount']); raise TranscriptionFundsError(q)
    elif q['limit']>0 and (int(account.used_seconds or 0)+duration)>round(q['limit']*60):
        raise TranscriptionFundsError(q)
    before=_money(account.balance); after=_money(before-(quote['amount'] if account.configured else Decimal('0')))
    account.balance=after; account.used_seconds=max(0,int(account.used_seconds or 0))+duration
    account.package_charged_amount=_money(_money(getattr(account,'package_charged_amount',0))+quote['within_amount'])
    account.price_within_limit=quote['price_within_limit']; account.updated_at=datetime.utcnow()
    usage=TranscriptionUsage(call_id=c.id,period_start=account.period_start,seconds=duration,status='reserved',
        within_limit_seconds=quote['within_limit_seconds'],over_limit_seconds=quote['over_limit_seconds'],
        price_within_limit=quote['price_within_limit'],price_over_limit=quote['price_over_limit'],
        charged_amount=quote['amount'] if account.configured else Decimal('0'),balance_before=before,balance_after=after)
    s.add(usage); s.flush(); return usage

def consume_transcription_usage(s:Session,c:Call):
    usage=s.scalar(select(TranscriptionUsage).where(TranscriptionUsage.call_id==c.id).with_for_update())
    if not usage: usage=reserve_transcription_usage(s,c)
    usage.status='consumed'; usage.consumed_at=datetime.utcnow()

def quota_allows(s:Session, duration_sec:int=0):
    q=transcription_quota(s)
    if q['configured']:
        account=_billing_account(s); quote=_billing_quote(account,q['limit'],duration_sec)
        q['required_amount']=float(quote['amount'])
        return quote['sufficient'],q
    if q['limit']<=0: return True,q
    projected=q['used_seconds']+max(0,int(duration_sec or 0))
    return projected <= round(q['limit']*60),q

def quota_block_message(q):
    if q.get('configured'):
        required=q.get('required_amount')
        suffix=f" Для этого звонка требуется {required:.2f} ₽." if isinstance(required,(int,float)) else ''
        return f"Недостаточно средств на балансе для транскрибации. Баланс: {float(q.get('balance') or 0):.2f} ₽.{suffix}"
    return f"Лимит транскрибации исчерпан. Обновление {str(q.get('renewal_date') or '')[:10]}."
