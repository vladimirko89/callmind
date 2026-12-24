"""Database-backed settings and shared feature checks."""
import os
from urllib.parse import urlparse
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.core.config import DEFAULT_PUBLIC_BASE_URL
from .models import Setting  # Preserve the shared model import used by existing callers.
from . import queries

def getset(s,k,default=''):
    x=queries.setting(s,k); return x.value if x else os.getenv(k.upper(),default)

def setset(s,k,v):
    queries.set_value(s,k,v)

def normalize_public_base_url(value:str):
    value=str(value or '').strip().rstrip('/')
    try: parsed=urlparse(value); port=parsed.port
    except ValueError: raise HTTPException(422,'Укажите корректный HTTPS-адрес CallMind') from None
    if (len(value)>200 or parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ('','/') or parsed.params or parsed.query or parsed.fragment or port is not None and not 1<=port<=65535):
        raise HTTPException(422,'Укажите HTTPS-адрес CallMind без пути, параметров и пароля')
    return value

def public_base_url(s:Session):
    value=getset(s,'public_base_url',DEFAULT_PUBLIC_BASE_URL)
    try: return normalize_public_base_url(value)
    except HTTPException:
        # A malformed legacy environment value must not break exports.
        return 'https://example.com'

def feature_enabled(s:Session,key:str,default:bool=True):
    return getset(s,key,'1' if default else '0')=='1'

def require_feature(s:Session,key:str,label:str):
    if not feature_enabled(s,key):
        raise HTTPException(404,f'{label} отключён администратором')


def conversion_enabled(s:Session): return feature_enabled(s,'conversion_enabled')
