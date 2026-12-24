"""Mango server-client state source for the live assistant."""
import asyncio
import time
from datetime import datetime, timedelta
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import SessionLocal
from app.core.values import clean_phone
from app.modules.identity.models import User
from app.modules.operators.models import Operator
from app.modules.settings.service import getset, setset
from app.modules.settings.integrations import telephony_provider
from .models import LiveSession
from .policy import live_enabled
from .protocol import mango_client_user_state

_MANGO_LIVE_CLIENT_URL='https://api-client.mango-office.ru/api/v1'

def _live_mango_operator_map(s:Session):
    """Only operators assigned to an active CallMind Live account are monitored."""
    rows=s.execute(select(Operator.id,Operator.extension).join(User,User.operator_id==Operator.id)
                   .where(User.active==True).distinct()).all()
    return {str(extension).strip():operator_id for operator_id,extension in rows
            if str(extension or '').strip().isdigit()}


def _apply_mango_client_state(s:Session,operator_id:int,item:dict):
    """Apply a snapshot to Live sessions; never create calls in the analytics importer."""
    state=item['state']
    current=s.scalar(select(LiveSession).where(LiveSession.operator_id==operator_id,
        LiveSession.call_id.like('client:%'),LiveSession.state.in_(['connected','onhold']))
        .order_by(LiveSession.updated_at.desc()))
    if state=='free':
        if current:
            current.state='disconnected';current.sequence+=1;current.updated_at=datetime.utcnow()
        return
    if state not in ('connected','onhold') or not item['call_id']:
        return
    call_id='client:'+item['call_id']
    if len(call_id)>128:
        return
    if current and current.call_id!=call_id:
        current.state='disconnected';current.sequence+=1;current.updated_at=datetime.utcnow()
    row=s.scalar(select(LiveSession).where(LiveSession.call_id==call_id))
    if not row:
        if state!='connected':
            return
        # A local audio fallback may have started before Mango reported CONNECTED.
        # Attach Mango's identity to that same session so its transcript stays intact.
        row=s.scalar(select(LiveSession).where(LiveSession.operator_id==operator_id,
            LiveSession.call_id.like('local:%'),LiveSession.state=='connected',
            LiveSession.updated_at>=datetime.utcnow()-timedelta(seconds=20))
            .order_by(LiveSession.updated_at.desc()))
        if row:
            row.call_id=call_id;row.entry_id=item['entry_id'];row.sequence+=1
            row.updated_at=datetime.utcnow()
            if item['phone']:
                row.phone=clean_phone(item['phone'])[:60]
        else:
            row=LiveSession(entry_id=item['entry_id'],call_id=call_id,operator_id=operator_id,
                            phone=clean_phone(item['phone'])[:60],state='connected',sequence=1)
            s.add(row)
    else:
        if row.state!=state:
            row.sequence+=1
        row.state=state
        row.operator_id=operator_id
        if item['phone']:
            row.phone=clean_phone(item['phone'])[:60]
        row.updated_at=datetime.utcnow()


async def _mango_live_state_worker():
    """Read Mango's user state only for Live; the existing iiko callback stays untouched."""
    registered=set()
    current_token=''
    missing={}
    last_health_write=0.0
    async with httpx.AsyncClient(timeout=12) as client:
        while True:
            try:
                s=SessionLocal()
                try:
                    enabled=getset(s,'live_mango_client_enabled','0')=='1' and live_enabled(s)
                    provider=telephony_provider(s)
                    key=getset(s,'mango_api_key','').strip()
                    token=getset(s,'live_mango_client_token','').strip()
                    operators=_live_mango_operator_map(s) if enabled and provider=='mango' else {}
                finally:
                    s.close()
                if not enabled or provider!='mango' or not operators:
                    registered.clear();missing.clear()
                    await asyncio.sleep(5)
                    continue
                if not token:
                    if len(key)!=32:
                        raise RuntimeError('Mango API key не настроен')
                    response=await client.post(_MANGO_LIVE_CLIENT_URL+'/integration/create',
                        json={'vpbx_key':key,'description':'CallMind Live'})
                    body=response.json()
                    if response.status_code!=200 or str(body.get('result',{}).get('code'))!='0':
                        raise RuntimeError(f'Mango integration/create: HTTP {response.status_code}')
                    token=str(body.get('data',{}).get('token') or '')
                    if not token:
                        raise RuntimeError('Mango integration/create: пустой токен')
                    s=SessionLocal()
                    try:
                        setset(s,'live_mango_client_token',token);s.commit()
                    finally:
                        s.close()
                if token!=current_token:
                    registered.clear();missing.clear();current_token=token
                headers={'X-Mango-API-Token':token}
                for extension in operators:
                    if extension in registered:
                        continue
                    response=await client.post(_MANGO_LIVE_CLIENT_URL+'/users/create',
                        headers=headers,json={'ext':extension})
                    body=response.json()
                    result=body.get('result') or {}
                    if not (response.status_code==200 and str(result.get('code'))=='0') and not (
                        response.status_code==400 and result.get('message')=='User exist'):
                        raise RuntimeError(f'Mango users/create: HTTP {response.status_code}')
                    registered.add(extension)
                response=await client.post(_MANGO_LIVE_CLIENT_URL+'/users/state',
                    headers=headers,json={})
                body=response.json()
                if response.status_code!=200 or str((body.get('result') or {}).get('code')) not in ('0','109'):
                    raise RuntimeError(f'Mango users/state: HTTP {response.status_code}')
                raw_rows=body.get('data') or []
                if not isinstance(raw_rows,list):
                    raise RuntimeError('Mango users/state: неверный формат')
                states={}
                for raw in raw_rows:
                    item=mango_client_user_state(raw)
                    if item and item['extension'] in operators:
                        states[item['extension']]=item
                s=SessionLocal()
                try:
                    for extension,operator_id in operators.items():
                        item=states.get(extension)
                        if item:
                            missing.pop(extension,None)
                            _apply_mango_client_state(s,operator_id,item)
                        else:
                            missing[extension]=missing.get(extension,0)+1
                            if missing[extension]>=3:
                                _apply_mango_client_state(s,operator_id,{'state':'free'})
                    if time.monotonic()-last_health_write>=15:
                        setset(s,'live_mango_client_last_ok',datetime.utcnow().isoformat())
                        setset(s,'live_mango_client_error','')
                        last_health_write=time.monotonic()
                    s.commit()
                finally:
                    s.close()
                await asyncio.sleep(2)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Never log Mango credentials, customer numbers or full API responses.
                error=str(exc)[:180]
                print('Mango Live state warning:',error)
                s=SessionLocal()
                try:
                    setset(s,'live_mango_client_error',error);s.commit()
                finally:
                    s.close()
                await asyncio.sleep(10)
