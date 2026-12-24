"""HTTP payload decoding and provider authentication, before application operations."""
import hmac
import json
import os
from fastapi import HTTPException, Request
from sqlalchemy.orm import Session
from app.modules.settings.service import getset
from app.modules.settings.integrations import telephony_provider
from .providers.mango import mango_sign
from .providers.rostelecom import rostelecom_sign
from . import application

async def _authenticated_mango_payload(request,s):
    try:
        raw=await request.body()
        if len(raw)>65536: raise HTTPException(413,'Слишком большой запрос')
        if 'application/json' in request.headers.get('content-type',''):
            raw_payload=raw.decode('utf-8'); data=json.loads(raw_payload)
            provided_sign=request.headers.get('x-mango-signature') or request.headers.get('x-signature') or request.headers.get('sign') or ''
            provided_key=request.headers.get('x-mango-api-key') or request.headers.get('vpbx-api-key') or ''
        else:
            form=await request.form();raw_payload=str(form.get('json') or '')
            data=json.loads(raw_payload)
            provided_sign=str(form.get('sign') or '');provided_key=str(form.get('vpbx_api_key') or '')
        if not isinstance(data,dict): raise ValueError('object required')
    except HTTPException: raise
    except Exception: raise HTTPException(400,'Некорректный webhook Mango')
    key=getset(s,'mango_api_key',os.getenv('MANGO_API_KEY',''));salt=getset(s,'mango_api_salt',os.getenv('MANGO_API_SALT',''))
    if not key or not salt: raise HTTPException(503,'Интеграция Mango не настроена')
    if not hmac.compare_digest(provided_key,key) or not hmac.compare_digest(provided_sign.lower(),mango_sign(key,salt,raw_payload)):
        raise HTTPException(401,'Неверная подпись webhook Mango')
    return data


async def _authenticated_rostelecom_payload(request:Request,s:Session):
    if telephony_provider(s)!='rostelecom': raise HTTPException(409,'Активный провайдер телефонии — не Ростелеком')
    client_id=getset(s,'rostelecom_client_id','').strip()
    signing_key=getset(s,'rostelecom_signing_key','').strip()
    if not client_id or not signing_key: raise HTTPException(503,'Интеграция Ростелеком не настроена')
    provided_id=request.headers.get('X-Client-ID','').strip()
    provided_sign=request.headers.get('X-Client-Sign','').strip().lower()
    raw=await request.body()
    try: data=json.loads(raw)
    except (ValueError,UnicodeDecodeError): raise HTTPException(400,'Некорректный JSON события Ростелекома')
    expected=rostelecom_sign(client_id,signing_key,raw)
    if not hmac.compare_digest(provided_id,client_id) or not hmac.compare_digest(provided_sign,expected):
        raise HTTPException(401,'Неверная подпись webhook Ростелекома')
    if not isinstance(data,dict): raise HTTPException(400,'Некорректные данные события Ростелекома')
    return data


async def mango_connection_check():
    return {'ok':True}


async def mango_event(request:Request,event_path:str='',s:Session=None):
    if telephony_provider(s)!='mango': raise HTTPException(409,'Mango не выбран провайдером телефонии')
    data=await _authenticated_mango_payload(request,s)
    return application.accept_mango_event(data,event_path=event_path,s=s)


async def mango_service_result(request:Request,result_path:str,s:Session=None):
    await _authenticated_mango_payload(request,s)
    return {'ok':True}


async def rostelecom_connection_check():
    return {'ok':True}


async def rostelecom_call_event(request:Request,s:Session=None):
    data=await _authenticated_rostelecom_payload(request,s)
    return application.accept_rostelecom_event(data,s=s)

