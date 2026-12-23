"""Telegram trigger delivery; no network work runs in the analysis transaction."""
import asyncio
import os
from datetime import datetime, timedelta

import httpx
from app.core.database import SessionLocal
from app.modules.call_analysis.models import AnalysisJob
from app.modules.calls.models import Call
from app.modules.operators.models import Operator
from .models import Trigger, Notification
from .telegram_models import Base, Config, TriggerConfig, Seen, Delivery, DEFAULT_SITE_URL
from .triggers import triggers_limit, triggers_count
from sqlalchemy import select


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
    job=s.scalar(select(AnalysisJob).where(AnalysisJob.call_id==call.id))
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
    c=config(s);t=s.get(TriggerConfig,notification.trigger_id);trigger=s.get(Trigger,notification.trigger_id)
    if not (c.enabled and c.token and c.chat_id and t and t.enabled and trigger and trigger.active):return
    if call.id<=max(c.cutoff,t.cutoff) or not call.started_at or call.started_at<max(c.since,t.since):return
    if s.scalar(select(Delivery.id).where(Delivery.call_id==call.id,Delivery.trigger_id==trigger.id)):return
    s.flush()
    op=s.get(Operator,call.operator_id) if call.operator_id else None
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

async def worker(*, session_factory=SessionLocal):
    factory=session_factory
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
                    c=config(s);t=s.get(TriggerConfig,row.trigger_id);trigger=s.get(Trigger,row.trigger_id)
                    call=s.get(Call,row.call_id);notification=s.get(Notification,row.notification_id)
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
        limit=triggers_limit(s);used=triggers_count(s)
        result.update({'trigger_limit':limit,'trigger_count':used,'trigger_remaining':max(0,limit-used)})
    return result
