"""Rostelecom transport with the existing request signing and TLS configuration."""
import hashlib
import json
import os
import ssl
from urllib.parse import urlparse
import certifi
import httpx
from sqlalchemy.orm import Session
from app.core.config import UPLOADS
from app.core.database import release_db_connection
from app.modules.settings.service import getset
from app.modules.settings.integrations import normalize_rostelecom_api_url


def rostelecom_sign(client_id:str,signing_key:str,raw_body:bytes|str):
    body=raw_body.decode('utf-8') if isinstance(raw_body,bytes) else str(raw_body)
    return hashlib.sha256((client_id+body+signing_key).encode('utf-8')).hexdigest()

def rostelecom_call_external_id(session_id:str):
    value=str(session_id or '')
    return 'rostelecom-'+(value if len(value)<=160 else hashlib.sha256(value.encode('utf-8')).hexdigest())

def rostelecom_tls_verify():
    custom_ca=os.getenv('ROSTELECOM_CA_CERT','').strip()
    if not custom_ca: return True
    try:
        context=ssl.create_default_context(cafile=certifi.where())
        context.load_verify_locations(cafile=custom_ca)
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    except (OSError,ssl.SSLError) as exc:
        raise RuntimeError('Не удалось загрузить доверенный сертификат API Ростелекома') from exc
    return context

async def _rostelecom_api(s:Session,method:str,payload:dict):
    client_id=getset(s,'rostelecom_client_id','').strip()
    signing_key=getset(s,'rostelecom_signing_key','').strip()
    if not client_id or not signing_key: raise RuntimeError('Интеграция Ростелеком не настроена')
    api_url=normalize_rostelecom_api_url(getset(s,'rostelecom_api_url','https://api.cloudpbx.rt.ru'))
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    headers={'Content-Type':'application/json','X-Client-ID':client_id,'X-Client-Sign':rostelecom_sign(client_id,signing_key,raw)}
    release_db_connection(s)
    async with httpx.AsyncClient(timeout=httpx.Timeout(60,connect=10),follow_redirects=False,trust_env=False,verify=rostelecom_tls_verify()) as client:
        response=await client.post(f'{api_url}/{method.lstrip("/")}',content=raw,headers=headers)
    response.raise_for_status()
    try: data=response.json()
    except ValueError as exc: raise RuntimeError('Ростелеком вернул некорректный JSON') from exc
    if not isinstance(data,dict): raise RuntimeError('Ростелеком вернул некорректный ответ')
    if str(data.get('result',''))!='0':
        raise RuntimeError(str(data.get('resultMessage') or data.get('resultmessage') or 'Ошибка API Ростелекома'))
    return data

async def download_rostelecom(s:Session,session_id:str,call_id:str):
    data=await _rostelecom_api(s,'get_record',{'session_id':session_id})
    url=str(data.get('url') or '').strip()
    parsed=urlparse(url)
    if parsed.scheme!='https' or not parsed.hostname: raise RuntimeError('Ростелеком не вернул безопасную ссылку на запись')
    async with httpx.AsyncClient(timeout=httpx.Timeout(180,connect=10),follow_redirects=True,trust_env=False,verify=rostelecom_tls_verify()) as client:
        response=await client.get(url)
    response.raise_for_status()
    if not response.content: raise RuntimeError('Ростелеком вернул пустую запись')
    path=UPLOADS/f'{call_id}.mp3'; path.write_bytes(response.content); return str(path)
