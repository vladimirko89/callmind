"""Telegram configuration API and explicit worker lifecycle registration."""
import asyncio
import re
from contextlib import asynccontextmanager
from datetime import datetime
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from app.core.database import db, engine, SessionLocal
from app.modules.calls.models import Call
from app.modules.identity.auth import manager, admin
from app.modules.settings.service import setset
from .models import Trigger
from .telegram_models import Base, Delivery, TriggerConfig, DEFAULT_SITE_URL
from .triggers import _validated_triggers_limit, triggers_count
from . import telegram
from .telegram import TelegramError, DELIVERY_PAGE_SIZE, RETRY_ROLLOUT_AT, LEGACY_RETRY_CALL_IDS

def create_router(*, database_engine=engine, session_factory=SessionLocal):
    tasks=[]
    async def start():
        Base.metadata.create_all(database_engine)
        with session_factory() as s:
            c=telegram.config(s);c.audio=False
            telegram.cleanup_delivery_history(s)
            for row in s.scalars(select(Delivery).where(Delivery.status.in_(('pending','uncertain','sending')))).all():
                row.audio=False
                if row.created_at<RETRY_ROLLOUT_AT and row.call_id not in LEGACY_RETRY_CALL_IDS:
                    row.status='failed'
                    row.error='Старая неподтверждённая доставка не повторяется автоматически, чтобы не отправлять историю массово.'
            s.commit()
        tasks.append(asyncio.create_task(telegram.worker(session_factory=session_factory)))
    async def stop():
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)

    @asynccontextmanager
    async def lifespan(router):
        await start()
        try:
            yield
        finally:
            await stop()

    router = APIRouter(lifespan=lifespan)

    @router.get('/api/telegram')
    def get_config(u=Depends(manager),s=Depends(db)):
        return telegram.public(s,u)
    @router.get('/api/telegram/deliveries')
    def delivery_history(page:int=1,page_size:int=DELIVERY_PAGE_SIZE,u=Depends(manager),s=Depends(db)):
        page=max(1,page);page_size=max(1,min(page_size,100))
        total=s.scalar(select(func.count(Delivery.id))) or 0
        pages=max(1,(total+page_size-1)//page_size);page=min(page,pages)
        rows=s.scalars(select(Delivery).order_by(Delivery.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        return {'items':[telegram.delivery_json(row) for row in rows],'page':page,'page_size':page_size,'total':total,'pages':pages}
    @router.post('/api/telegram')
    async def save(p:dict,u=Depends(manager),s=Depends(db)):
        c=telegram.config(s);token=str(p.get('token') or '').strip() or c.token
        enabled=p.get('enabled',False)
        if not isinstance(enabled,bool) or any(k in p and not isinstance(p[k],bool) for k in ['audio','summary']):raise HTTPException(422,'Переключатели должны быть логическими значениями.')
        if token and not re.fullmatch(r'\d{5,20}:[A-Za-z0-9_-]{20,100}',token):raise HTTPException(422,'Проверьте формат токена бота.')
        chat_id=str(p.get('chat_id') or '').strip();site=str(p.get('site_url') or DEFAULT_SITE_URL).strip().rstrip('/')
        parsed=urlparse(site)
        if len(site)>200 or parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:raise HTTPException(422,'Укажите HTTPS-адрес сайта без параметров и пароля.')
        if chat_id and not re.fullmatch(r'-\d{1,20}',chat_id):raise HTTPException(422,'Укажите числовой ID группы, начинающийся с минуса.')
        if enabled and not (token and chat_id):raise HTTPException(422,'Сначала укажите токен бота и группу.')
        try:
            bot=await telegram.request(token,'getMe') if token else {}
            chat=await telegram.request(token,'getChat',{'chat_id':chat_id}) if token and chat_id else {}
        except TelegramError as e:raise HTTPException(400,str(e)) from None
        if chat and chat.get('type') not in ('group','supergroup'):raise HTTPException(422,'Нужна общая группа Telegram, а не личный чат или канал.')
        changed=(token!=c.token or chat_id!=c.chat_id or enabled!=c.enabled or p.get('summary',True)!=c.summary or site!=c.site_url)
        if changed:
            c.revision+=1;c.since=datetime.utcnow();c.cutoff=s.scalar(select(func.max(Call.id))) or 0
            for row in s.scalars(select(Delivery).where(Delivery.status=='pending')).all():row.status='cancelled';row.error='Настройки доставки изменены.'
        c.token=token;c.bot_name=bot.get('username','');c.chat_id=chat_id;c.chat_title=chat.get('title','');c.enabled=enabled
        c.audio=False;c.summary=p.get('summary',True);c.site_url=site;s.commit()
        return telegram.public(s,u)
    @router.post('/api/telegram/trigger-limit')
    def save_trigger_limit(p:dict,u=Depends(admin),s=Depends(db)):
        limit=_validated_triggers_limit(p.get('trigger_limit'))
        setset(s,'triggers_limit',str(limit));s.commit()
        used=triggers_count(s)
        return {'ok':True,'trigger_limit':limit,'trigger_count':used,'trigger_remaining':max(0,limit-used)}
    @router.post('/api/telegram/groups')
    async def groups(p:dict,u=Depends(manager),s=Depends(db)):
        token=str(p.get('token') or '').strip() or telegram.config(s).token
        if not re.fullmatch(r'\d{5,20}:[A-Za-z0-9_-]{20,100}',token):raise HTTPException(422,'Сначала введите токен бота.')
        try:
            info=await telegram.request(token,'getWebhookInfo')
            if info.get('url'):raise HTTPException(409,'У бота уже настроен webhook. Укажите ID группы вручную; существующее подключение не изменено.')
            updates=await telegram.request(token,'getUpdates',{'limit':'100','timeout':'0'})
        except TelegramError as e:raise HTTPException(400,str(e)) from None
        found={}
        for update in updates:
            for key in ['message','my_chat_member']:
                chat=(update.get(key) or {}).get('chat') or {}
                if chat.get('type') in ('group','supergroup'):found[str(chat['id'])]={'id':str(chat['id']),'title':chat.get('title','Группа')}
        return list(found.values())
    @router.post('/api/telegram/test')
    async def test(u=Depends(manager),s=Depends(db)):
        c=telegram.config(s)
        if not c.token or not c.chat_id:raise HTTPException(422,'Сначала сохраните токен и группу.')
        try:await telegram.request(c.token,'sendMessage',{'chat_id':c.chat_id,'text':'✅ CallMind: тестовое сообщение. Группа подключена для уведомлений о новых звонках.'})
        except TelegramError as e:raise HTTPException(400,str(e)) from None
        return {'ok':True}
    @router.get('/api/telegram/triggers')
    def trigger_states(u=Depends(manager),s=Depends(db)):
        return {str(t.id):t.enabled for t in s.scalars(select(TriggerConfig)).all()}
    @router.patch('/api/telegram/triggers/{tid}')
    def toggle(tid:int,p:dict,u=Depends(manager),s=Depends(db)):
        if not s.get(Trigger,tid):raise HTTPException(404,'Триггер не найден.')
        if not isinstance(p.get('enabled'),bool):raise HTTPException(422,'Укажите состояние переключателя.')
        t=s.get(TriggerConfig,tid)
        if not t:t=TriggerConfig(id=tid,enabled=False);s.add(t)
        if p['enabled'] and not t.enabled:t.since=datetime.utcnow();t.cutoff=s.scalar(select(func.max(Call.id))) or 0
        t.enabled=p['enabled']
        if not t.enabled:
            for row in s.scalars(select(Delivery).where(Delivery.trigger_id==tid,Delivery.status=='pending')).all():row.status='cancelled';row.error='Отправка по триггеру отключена.'
        s.commit();return {'enabled':t.enabled}

    return router
