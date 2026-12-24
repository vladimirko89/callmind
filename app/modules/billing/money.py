"""Unchanged monetary precision, validation and insufficient-funds exception."""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from fastapi import HTTPException

_MONEY_QUANT=Decimal('0.000001')

class TranscriptionFundsError(RuntimeError):
    def __init__(self,quota):
        self.quota=quota
        message=('Недостаточно средств на балансе для транскрибации.' if quota.get('configured')
                 else 'Лимит транскрибации исчерпан.')
        super().__init__(message)


def _decimal(value,default='0'):
    try:
        result=Decimal(str(value if value is not None else default))
        return result if result.is_finite() else Decimal(default)
    except (InvalidOperation,TypeError,ValueError): return Decimal(default)

def _money(value): return _decimal(value).quantize(_MONEY_QUANT,rounding=ROUND_HALF_UP)

def _validate_idempotency(value):
    key=str(value or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9._:-]{8,160}',key): raise HTTPException(422,'Некорректный ключ операции')
    return key

def _billing_value(value,label,maximum):
    try: number=Decimal(str(value).replace(',','.').strip())
    except (InvalidOperation,AttributeError): raise HTTPException(422,f'{label} должна быть числом')
    if not number.is_finite() or number<0 or number>Decimal(str(maximum)):
        raise HTTPException(422,f'{label} должна быть от 0 до {maximum}')
    return number.quantize(_MONEY_QUANT,rounding=ROUND_HALF_UP)
