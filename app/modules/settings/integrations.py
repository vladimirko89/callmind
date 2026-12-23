"""Existing provider selection and Rostelecom URL configuration rules."""
from urllib.parse import urlparse
from fastapi import HTTPException
from sqlalchemy.orm import Session
from .service import getset

def telephony_provider(s:Session):
    provider=(getset(s,'telephony_provider','mango') or 'mango').strip().lower()
    return provider if provider in ('mango','rostelecom','beeline') else 'mango'

def normalize_rostelecom_api_url(value):
    raw=str(value or '').strip().rstrip('/')
    try: parsed=urlparse(raw)
    except ValueError: parsed=None
    if not parsed or parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise HTTPException(422,'Укажите безопасный HTTPS-адрес API Ростелекома')
    if parsed.path not in ('','/'):
        raise HTTPException(422,'Адрес API Ростелекома должен быть без пути')
    return raw
