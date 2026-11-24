"""Telegram trigger delivery; no network work runs in the analysis transaction."""
import asyncio
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import Depends, HTTPException
from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint, select, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

DEFAULT_SITE_URL=(os.getenv('PUBLIC_BASE_URL','https://example.com').strip().rstrip('/') or 'https://example.com')

class Base(DeclarativeBase): pass
class Config(Base):
    __tablename__='telegram_config'
    id:Mapped[int]=mapped_column(primary_key=True,default=1)
    token:Mapped[str]=mapped_column(Text,default='')
    bot_name:Mapped[str]=mapped_column(String(100),default='')
    chat_id:Mapped[str]=mapped_column(String(80),default='')
    chat_title:Mapped[str]=mapped_column(String(255),default='')
    enabled:Mapped[bool]=mapped_column(Boolean,default=False)
    audio:Mapped[bool]=mapped_column(Boolean,default=False)
    summary:Mapped[bool]=mapped_column(Boolean,default=True)
    since:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    cutoff:Mapped[int]=mapped_column(Integer,default=0)
    revision:Mapped[int]=mapped_column(Integer,default=1)
    site_url:Mapped[str]=mapped_column(String(255),default=DEFAULT_SITE_URL)
class TriggerConfig(Base):
    __tablename__='telegram_trigger_config'
    id:Mapped[int]=mapped_column(primary_key=True)
    enabled:Mapped[bool]=mapped_column(Boolean,default=False)
    since:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    cutoff:Mapped[int]=mapped_column(Integer,default=0)
class Seen(Base):
    __tablename__='telegram_analysis_seen'
    id:Mapped[int]=mapped_column(primary_key=True)
    eligible:Mapped[bool]=mapped_column(Boolean,default=False)
class Delivery(Base):
    __tablename__='telegram_deliveries'
    __table_args__=(UniqueConstraint('call_id','trigger_id',name='uq_telegram_call_trigger'),)
    id:Mapped[int]=mapped_column(primary_key=True)
    call_id:Mapped[int]=mapped_column(Integer,index=True)
    trigger_id:Mapped[int]=mapped_column(Integer,index=True)
    notification_id:Mapped[int]=mapped_column(Integer)
    revision:Mapped[int]=mapped_column(Integer)
    chat_id:Mapped[str]=mapped_column(String(80))
    message:Mapped[str]=mapped_column(Text)
    audio:Mapped[bool]=mapped_column(Boolean,default=False)
    status:Mapped[str]=mapped_column(String(20),default='pending',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    error:Mapped[str]=mapped_column(Text,default='')
    message_id:Mapped[str]=mapped_column(String(80),default='')

CTX={}
MAX_DELIVERY_ATTEMPTS=5
UNCERTAIN_RETRY_SECONDS=600
DELIVERY_RETENTION_DAYS=30
DELIVERY_MAX_ROWS=1000
DELIVERY_PAGE_SIZE=10
RETRY_ROLLOUT_AT=datetime(2026,11,6,16,37,0)
LEGACY_RETRY_CALL_IDS={87919}
class TelegramError(Exception):
    def __init__(self,message,retry=0,uncertain=False):
        super().__init__(message); self.retry=retry; self.uncertain=uncertain

def config(s):
    c=s.get(Config,1)
    if not c:
        c=Config(id=1);s.add(c);s.flush()
    return c

def enabled_for(s,tid):
    row=s.get(TriggerConfig,tid)
    return bool(row and row.enabled)

def begin_analysis(s,call):
    """Persist initial eligibility across retries, but never allow manual reanalysis."""
    job=s.scalar(select(CTX['AnalysisJob']).where(CTX['AnalysisJob'].call_id==call.id))
    manual=bool(job and job.priority>=100)
    seen=s.get(Seen,call.id)
    if not seen:
        seen=Seen(id=call.id,eligible=(call.analysis_version<2 and not manual));s.add(seen);s.flush()
    return bool(seen.eligible and not manual)

def compact(value,limit):
    value=' '.join(str(value or '').split())
    return value if len(value)<=limit else value[:limit-1]+'…'

def compose(c,call,trigger,notification,operator=''):
    when=(call.started_at+timedelta(hours=3)).strftime('%d.%m.%Y %H:%M') if call.started_at else '—'
    lines=['🔔 '+compact(trigger.name,90),f'Звонок #{call.id} · {when} МСК',
           'Номер: '+compact(call.phone or 'не определён',50),'Сотрудник: '+compact(operator or 'не указан',80),
           'Причина: '+compact(notification.body,240)]
    if c.summary: lines.append('Кратко: '+compact(call.summary or 'Краткое содержание отсутствует.',230))
    lines.append(c.site_url.rstrip('/')+'/app/calls/'+str(call.id))
    return '\n'.join(lines)

def enqueue(s,call,notification,eligible):
    if not eligible: return
    c=config(s);t=s.get(TriggerConfig,notification.trigger_id);trigger=s.get(CTX['Trigger'],notification.trigger_id)
    if not (c.enabled and c.token and c.chat_id and t and t.enabled and trigger and trigger.active):return
    if call.id<=max(c.cutoff,t.cutoff) or not call.started_at or call.started_at<max(c.since,t.since):return
    if s.scalar(select(Delivery.id).where(Delivery.call_id==call.id,Delivery.trigger_id==trigger.id)):return
    s.flush()
    op=s.get(CTX['Operator'],call.operator_id) if call.operator_id else None
    s.add(Delivery(call_id=call.id,trigger_id=trigger.id,notification_id=notification.id,revision=c.revision,
        chat_id=c.chat_id,message=compose(c,call,trigger,notification,op.name if op else ''),audio=False))
    s.flush()
    cleanup_delivery_history(s)

async def request(token,method,data=None,files=None):
    # Never propagate httpx exceptions: their URLs contain the bot token.
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(75,connect=10),follow_redirects=False,
                proxy=(os.getenv('TELEGRAM_PROXY_URL') or '').strip() or None) as client:
            r=await client.post('https://api.telegram.org/bot'+token+'/'+method,data=data or {},files=files)
        result=r.json()
    except httpx.ConnectError:
        raise TelegramError('Нет соединения с Telegram.',retry=30) from None
    except (httpx.TimeoutException,httpx.NetworkError):
        raise TelegramError('Telegram не подтвердил результат запроса.',uncertain=True) from None
    except (ValueError,httpx.HTTPError):
        raise TelegramError('Некорректный ответ Telegram.',uncertain=True) from None
    if not result.get('ok'):
        code=result.get('error_code',r.status_code)
        if code==429:raise TelegramError('Telegram ограничил частоту отправки.',retry=min(3600,max(5,int(result.get('parameters',{}).get('retry_after',30)))))
        messages={401:'Неверный или отозванный токен бота.',403:'Боту запрещено писать в эту группу. Проверьте его права.',400:'Telegram отклонил запрос. Проверьте ID группы и права бота.',409:'Бот используется другим получателем обновлений. Укажите ID группы вручную.'}
        raise TelegramError(messages.get(code,'Ошибка Telegram.'),uncertain=code>=500)
    return result['result']

async def deliver(token,row,path=''):
    # Telegram notifications are deliberately text-only. Large multipart audio
    # uploads caused read timeouts that could hide the notification itself.
    return await request(token,'sendMessage',{'chat_id':row.chat_id,'text':row.message,'disable_web_page_preview':'true'})

def apply_delivery_error(saved,error,now=None):
    now=now or datetime.utcnow()
    saved.updated_at=now
    if error.uncertain and saved.attempts<MAX_DELIVERY_ATTEMPTS:
        saved.status='uncertain'
        saved.available_at=now+timedelta(seconds=UNCERTAIN_RETRY_SECONDS)
        saved.error=f'{error} Повторная попытка через 10 минут ({saved.attempts}/{MAX_DELIVERY_ATTEMPTS}).'
    elif error.retry and saved.attempts<MAX_DELIVERY_ATTEMPTS:
        saved.status='pending'
        saved.available_at=now+timedelta(seconds=error.retry)
        saved.error=str(error)
    else:
        saved.status='failed'
        saved.error=str(error)

def cleanup_delivery_history(s,now=None):
    cutoff=(now or datetime.utcnow())-timedelta(days=DELIVERY_RETENTION_DAYS)
    deleted=s.query(Delivery).filter(Delivery.created_at<cutoff).delete(synchronize_session=False)
    threshold=s.scalar(select(Delivery.id).order_by(Delivery.id.desc()).offset(DELIVERY_MAX_ROWS-1).limit(1))
    if threshold is not None:
        deleted+=s.query(Delivery).filter(Delivery.id<threshold).delete(synchronize_session=False)
    return deleted

def delivery_json(row):
    return {'id':row.id,'call_id':row.call_id,'status':row.status,'error':row.error,'attempts':row.attempts,
        'available_at':row.available_at.isoformat()+'Z','created_at':row.created_at.isoformat()+'Z'}

async def worker():
    factory=CTX['SessionLocal']
    next_cleanup=datetime.utcnow()
    while True:
        ident=None
        try:
            with factory() as s:
                now=datetime.utcnow()
                if now>=next_cleanup:
                    cleanup_delivery_history(s,now);s.commit();next_cleanup=now+timedelta(hours=1)
                # A crashed in-flight request is retried after the same grace period.
                stale=s.scalars(select(Delivery).where(Delivery.status=='sending',Delivery.updated_at<datetime.utcnow()-timedelta(minutes=5))).all()
                for row in stale:
                    if row.attempts>=MAX_DELIVERY_ATTEMPTS:
                        row.status='failed';row.error='Telegram не подтвердил доставку после 5 попыток.'
                    else:
                        row.status='uncertain';row.available_at=datetime.utcnow()+timedelta(seconds=UNCERTAIN_RETRY_SECONDS)
                        row.error=f'Отправка прервана. Повторная попытка через 10 минут ({row.attempts}/{MAX_DELIVERY_ATTEMPTS}).'
                s.commit()
                row=s.scalar(select(Delivery).where(Delivery.status.in_(('pending','uncertain')),Delivery.available_at<=datetime.utcnow(),Delivery.attempts<MAX_DELIVERY_ATTEMPTS).order_by(Delivery.id).with_for_update(skip_locked=True).limit(1))
                if row:
                    c=config(s);t=s.get(TriggerConfig,row.trigger_id);trigger=s.get(CTX['Trigger'],row.trigger_id)
                    call=s.get(CTX['Call'],row.call_id);notification=s.get(CTX['Notification'],row.notification_id)
                    if not (c.enabled and c.token and c.revision==row.revision and c.chat_id==row.chat_id and t and t.enabled and trigger and trigger.active and call and notification):
                        row.status='cancelled';row.error='Отправка отключена или исходное уведомление удалено.';s.commit()
                    else:
                        row.status='sending';row.attempts+=1;row.updated_at=datetime.utcnow();s.commit()
                        ident=row.id;token=c.token
                else:s.rollback()
            if ident:
                try:
                    result=await deliver(token,row)
                    with factory() as s:
                        saved=s.get(Delivery,ident);saved.status='sent';saved.message_id=str(result.get('message_id',''));saved.error='';saved.updated_at=datetime.utcnow();s.commit()
                except TelegramError as e:
                    with factory() as s:
                        saved=s.get(Delivery,ident);apply_delivery_error(saved,e)
                        s.commit()
        except asyncio.CancelledError:raise
        except Exception:
            # No token, request URL, transcript or credentials in logs.
            print('Telegram delivery worker: internal error; delivery will remain visible in settings')
        await asyncio.sleep(2)

def public(s,u=None):
    c=config(s)
    rows=s.scalars(select(Delivery).order_by(Delivery.id.desc()).limit(15)).all()
    result={'has_token':bool(c.token),'bot_name':c.bot_name,'chat_id':c.chat_id,'chat_title':c.chat_title,
        'enabled':c.enabled,'audio':False,'summary':c.summary,'site_url':c.site_url,
        'deliveries':[delivery_json(r) for r in rows]}
    if getattr(u,'role','')=='admin':
        limit=CTX['triggers_limit'](s);used=CTX['triggers_count'](s)
        result.update({'trigger_limit':limit,'trigger_count':used,'trigger_remaining':max(0,limit-used)})
    return result

def install(app,ctx):
    CTX.update(ctx)
    manager,admin,db=ctx['manager'],ctx['admin'],ctx['db']
    tasks=[]
    @app.on_event('startup')
    async def start():
        Base.metadata.create_all(ctx['engine'])
        with ctx['SessionLocal']() as s:
            c=config(s);c.audio=False
            cleanup_delivery_history(s)
            for row in s.scalars(select(Delivery).where(Delivery.status.in_(('pending','uncertain','sending')))).all():
                row.audio=False
                if row.created_at<RETRY_ROLLOUT_AT and row.call_id not in LEGACY_RETRY_CALL_IDS:
                    row.status='failed'
                    row.error='Старая неподтверждённая доставка не повторяется автоматически, чтобы не отправлять историю массово.'
            s.commit()
        tasks.append(asyncio.create_task(worker()))
    @app.on_event('shutdown')
    async def stop():
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    @app.get('/api/telegram')
    def get_config(u=Depends(manager),s=Depends(db)):
        return public(s,u)
    @app.get('/api/telegram/deliveries')
    def delivery_history(page:int=1,page_size:int=DELIVERY_PAGE_SIZE,u=Depends(manager),s=Depends(db)):
        page=max(1,page);page_size=max(1,min(page_size,100))
        total=s.scalar(select(func.count(Delivery.id))) or 0
        pages=max(1,(total+page_size-1)//page_size);page=min(page,pages)
        rows=s.scalars(select(Delivery).order_by(Delivery.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        return {'items':[delivery_json(row) for row in rows],'page':page,'page_size':page_size,'total':total,'pages':pages}
    @app.post('/api/telegram')
    async def save(p:dict,u=Depends(manager),s=Depends(db)):
        c=config(s);token=str(p.get('token') or '').strip() or c.token
        enabled=p.get('enabled',False)
        if not isinstance(enabled,bool) or any(k in p and not isinstance(p[k],bool) for k in ['audio','summary']):raise HTTPException(422,'Переключатели должны быть логическими значениями.')
        if token and not re.fullmatch(r'\d{5,20}:[A-Za-z0-9_-]{20,100}',token):raise HTTPException(422,'Проверьте формат токена бота.')
        chat_id=str(p.get('chat_id') or '').strip();site=str(p.get('site_url') or DEFAULT_SITE_URL).strip().rstrip('/')
        parsed=urlparse(site)
        if len(site)>200 or parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:raise HTTPException(422,'Укажите HTTPS-адрес сайта без параметров и пароля.')
        if chat_id and not re.fullmatch(r'-\d{1,20}',chat_id):raise HTTPException(422,'Укажите числовой ID группы, начинающийся с минуса.')
        if enabled and not (token and chat_id):raise HTTPException(422,'Сначала укажите токен бота и группу.')
        try:
            bot=await request(token,'getMe') if token else {}
            chat=await request(token,'getChat',{'chat_id':chat_id}) if token and chat_id else {}
        except TelegramError as e:raise HTTPException(400,str(e)) from None
        if chat and chat.get('type') not in ('group','supergroup'):raise HTTPException(422,'Нужна общая группа Telegram, а не личный чат или канал.')
        changed=(token!=c.token or chat_id!=c.chat_id or enabled!=c.enabled or p.get('summary',True)!=c.summary or site!=c.site_url)
        if changed:
            c.revision+=1;c.since=datetime.utcnow();c.cutoff=s.scalar(select(func.max(ctx['Call'].id))) or 0
            for row in s.scalars(select(Delivery).where(Delivery.status=='pending')).all():row.status='cancelled';row.error='Настройки доставки изменены.'
        c.token=token;c.bot_name=bot.get('username','');c.chat_id=chat_id;c.chat_title=chat.get('title','');c.enabled=enabled
        c.audio=False;c.summary=p.get('summary',True);c.site_url=site;s.commit()
        return public(s,u)
    @app.post('/api/telegram/trigger-limit')
    def save_trigger_limit(p:dict,u=Depends(admin),s=Depends(db)):
        limit=CTX['_validated_triggers_limit'](p.get('trigger_limit'))
        CTX['setset'](s,'triggers_limit',str(limit));s.commit()
        used=CTX['triggers_count'](s)
        return {'ok':True,'trigger_limit':limit,'trigger_count':used,'trigger_remaining':max(0,limit-used)}
    @app.post('/api/telegram/groups')
    async def groups(p:dict,u=Depends(manager),s=Depends(db)):
        token=str(p.get('token') or '').strip() or config(s).token
        if not re.fullmatch(r'\d{5,20}:[A-Za-z0-9_-]{20,100}',token):raise HTTPException(422,'Сначала введите токен бота.')
        try:
            info=await request(token,'getWebhookInfo')
            if info.get('url'):raise HTTPException(409,'У бота уже настроен webhook. Укажите ID группы вручную; существующее подключение не изменено.')
            updates=await request(token,'getUpdates',{'limit':'100','timeout':'0'})
        except TelegramError as e:raise HTTPException(400,str(e)) from None
        found={}
        for update in updates:
            for key in ['message','my_chat_member']:
                chat=(update.get(key) or {}).get('chat') or {}
                if chat.get('type') in ('group','supergroup'):found[str(chat['id'])]={'id':str(chat['id']),'title':chat.get('title','Группа')}
        return list(found.values())
    @app.post('/api/telegram/test')
    async def test(u=Depends(manager),s=Depends(db)):
        c=config(s)
        if not c.token or not c.chat_id:raise HTTPException(422,'Сначала сохраните токен и группу.')
        try:await request(c.token,'sendMessage',{'chat_id':c.chat_id,'text':'✅ CallMind: тестовое сообщение. Группа подключена для уведомлений о новых звонках.'})
        except TelegramError as e:raise HTTPException(400,str(e)) from None
        return {'ok':True}
    @app.get('/api/telegram/triggers')
    def trigger_states(u=Depends(manager),s=Depends(db)):
        return {str(t.id):t.enabled for t in s.scalars(select(TriggerConfig)).all()}
    @app.patch('/api/telegram/triggers/{tid}')
    def toggle(tid:int,p:dict,u=Depends(manager),s=Depends(db)):
        if not s.get(ctx['Trigger'],tid):raise HTTPException(404,'Триггер не найден.')
        if not isinstance(p.get('enabled'),bool):raise HTTPException(422,'Укажите состояние переключателя.')
        t=s.get(TriggerConfig,tid)
        if not t:t=TriggerConfig(id=tid,enabled=False);s.add(t)
        if p['enabled'] and not t.enabled:t.since=datetime.utcnow();t.cutoff=s.scalar(select(func.max(ctx['Call'].id))) or 0
        t.enabled=p['enabled']
        if not t.enabled:
            for row in s.scalars(select(Delivery).where(Delivery.trigger_id==tid,Delivery.status=='pending')).all():row.status='cancelled';row.error='Отправка по триггеру отключена.'
        s.commit();return {'enabled':t.enabled}
