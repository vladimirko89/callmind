"""Microphone pricing and existing per-conversation debit, without audio work."""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.microphones.models import MicrophoneConversation
from app.modules.settings.service import getset
from .models import BillingTransaction
from .money import _money
from .account import _billing_account, _msk_today

MICROPHONE_PRICE_DEFAULT=Decimal('0')


def microphone_price(s:Session):
    return max(Decimal('0'),_money(getset(s,'microphone_price_per_1000_characters',str(MICROPHONE_PRICE_DEFAULT))))

def charge_microphone_conversation(s:Session,conversation:MicrophoneConversation):
    key=f'microphone-conversation:{conversation.id}:charge'; account=_billing_account(s,lock=True)
    existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key))
    if existing:
        conversation.charged_amount=_money(-existing.amount_delta); conversation.billing_status='paid'; return True
    characters=max(0,int(conversation.billable_characters or 0)); rate=max(Decimal('0'),_money(conversation.price_per_1000_characters))
    amount=_money(Decimal(characters)*rate/Decimal(1000)); before=_money(account.balance)
    if amount>before:
        conversation.billing_status='awaiting_balance'; conversation.status='awaiting_balance'; conversation.progress=95
        conversation.stage=f'Недостаточно средств: требуется {float(amount):.2f} ₽'; conversation.error=conversation.stage
        return False
    after=_money(before-amount); account.balance=after; account.updated_at=datetime.utcnow()
    conversation.charged_amount=amount; conversation.billing_status='paid' if amount>0 else 'free'
    s.add(BillingTransaction(account_id=account.id,idempotency_key=key,kind='microphone_conversation_charge',category='microphones',
        effective_day=_msk_today(),reference_type='microphone_conversation',reference_id=conversation.id,amount_delta=-amount,
        balance_before=before,balance_after=after,description=f'{characters} символов по тарифу {rate} ₽ за 1000'))
    return True
