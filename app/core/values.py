"""Shared phone, datetime and JSON value helpers; no runtime initialization."""
import re
from datetime import timedelta, timezone

def clean_phone(value:str):
    v=(value or '').strip()
    if not v: return ''
    if v.lower().startswith('sip:'):
        m=re.search(r'(?<!\d)([78]\d{10})(?!\d)',v)
        digits=m.group(1) if m else ''
    else:
        digits=re.sub(r'\D','',v)
    if len(digits)==11 and digits.startswith('8'): digits='7'+digits[1:]
    if 7 <= len(digits) <= 15: return digits
    return ''

def display_phone(value:str): return clean_phone(value) or 'Номер не определён'

MSK_TZ=timezone(timedelta(hours=3))

def msk_iso(dt):
    """Serialize a naive-UTC datetime as a Moscow-local ISO string."""
    if dt is None: return None
    try:
        if dt.tzinfo is not None: dt=dt.astimezone(MSK_TZ).replace(tzinfo=None)
        else: dt=dt+timedelta(hours=3)
        return dt.isoformat()
    except Exception:
        return str(dt)

def require_object(value, label='Ответ ИИ'):
    if not isinstance(value,dict):
        raise RuntimeError(f'{label}: ожидался JSON-объект, получен {type(value).__name__}')
    return value

def as_object(value): return value if isinstance(value,dict) else {}

def object_list(value): return [item for item in value if isinstance(item,dict)] if isinstance(value,list) else []
