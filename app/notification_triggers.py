"""Semantic notification trigger routes and historical backfill."""
import asyncio
import json
import os
from datetime import datetime

import httpx
from fastapi import Depends, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import deepseek_budget, telegram_notifications


TRIGGERS_LIMIT_DEFAULT = 5
TRIGGERS_LIMIT_MAX = 1000
TRIGGERS_LIMIT_LOCK_ID = 1129332

CTX = {}


def _validated_triggers_limit(value):
    try:
        limit = int(str(value).strip())
    except (TypeError, ValueError):
        raise HTTPException(422, 'Лимит триггеров должен быть целым числом')
    if not 1 <= limit <= TRIGGERS_LIMIT_MAX:
        raise HTTPException(422, f'Лимит триггеров должен быть от 1 до {TRIGGERS_LIMIT_MAX}')
    return limit


def triggers_limit(s: Session):
    try:
        return _validated_triggers_limit(CTX['getset'](s, 'triggers_limit', str(TRIGGERS_LIMIT_DEFAULT)))
    except HTTPException:
        return TRIGGERS_LIMIT_DEFAULT


def triggers_count(s: Session):
    return int(s.scalar(select(func.count(CTX['Trigger'].id))) or 0)


def require_trigger_capacity(s: Session):
    """Serialize PostgreSQL creation so parallel requests cannot cross the limit."""
    if s.get_bind().dialect.name == 'postgresql':
        s.execute(text('SELECT pg_advisory_xact_lock(:lock_id)'), {'lock_id': TRIGGERS_LIMIT_LOCK_ID})
    limit = triggers_limit(s)
    used = triggers_count(s)
    if used >= limit:
        raise HTTPException(409, 'достигнут лимит создания триггеров - обратитесь к администратору системы')
    return {'limit': limit, 'used': used, 'remaining': limit - used}


async def trigger_check_history_job(trigger_id: int, limit: int = 50):
    """Retro-check recent calls with persisted progress visible to the UI."""
    Trigger = CTX['Trigger']
    Notification = CTX['Notification']
    Call = CTX['Call']
    s = CTX['SessionLocal']()
    try:
        trigger = s.get(Trigger, trigger_id)
        if not trigger:
            return
        trigger.backfill_status = 'processing'
        trigger.backfill_progress = 2
        trigger.backfill_stage = 'Подготавливаем последние звонки'
        trigger.backfill_matched = 0
        s.commit()
        key = CTX['getset'](s, 'deepseek_api_key', os.getenv('DEEPSEEK_API_KEY', ''))
        if not key:
            trigger.backfill_status = 'error'
            trigger.backfill_stage = 'Не задан DeepSeek API key'
            s.commit()
            return
        model = CTX['getset'](s, 'deepseek_model', os.getenv('DEEPSEEK_MODEL', 'deepseek-v4-flash'))
        company = CTX['company_context'](s)
        calls = s.scalars(
            select(Call)
            .where(Call.transcript.isnot(None), Call.transcript != '')
            .order_by(Call.started_at.desc())
            .limit(limit)
        ).all()
        total = max(len(calls), 1)
        made = 0
        if not calls:
            trigger.backfill_status = 'done'
            trigger.backfill_progress = 100
            trigger.backfill_stage = 'Нет разговоров для проверки'
            s.commit()
            return
        for index, call in enumerate(calls, 1):
            trigger.backfill_progress = max(3, min(96, round((index - 1) / total * 94) + 3))
            trigger.backfill_stage = f'Проверяем звонок {index} из {len(calls)}'
            s.commit()
            duplicate = s.scalar(
                select(Notification.id).where(
                    Notification.trigger_id == trigger.id,
                    Notification.call_id == call.id,
                )
            )
            if duplicate:
                continue
            transcript = (call.transcript or '').strip()
            if not transcript:
                continue
            transcript = transcript[:8000]
            system_prompt = (
                f"{CTX['SYSTEM_PROMPT']}. Дополнительная задача: проверить разговор по пользовательскому триггеру. "
                f"Род деятельности: {company['type'] or 'НЕ УКАЗАН'}; {company['description'] or ''}"
            )
            prompt = f"""Проверь, соответствует ли разговор смысловому УСЛОВИЮ триггера.
Триггер: {trigger.name}
Условие: {trigger.description}
Верни ТОЛЬКО JSON {{"match":true/false,"reason":"краткая фактическая причина"}}.
match=true ТОЛЬКО если разговор реально соответствует условию. Учитывай синонимы, категории, отрицания и контекст; прямое доказательство противоположного условия означает match=false. Не придумывай факты; если данных мало — match=false.
Транскрипт:
{transcript}"""
            try:
                async with httpx.AsyncClient(timeout=90) as client:
                    response = await deepseek_budget.tracked_post(
                        client,
                        'trigger_check_history_job',
                        call.id,
                        'https://api.deepseek.com/chat/completions',
                        headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
                        json={
                            'model': model,
                            'messages': [
                                {'role': 'system', 'content': system_prompt},
                                {'role': 'user', 'content': prompt},
                            ],
                            'response_format': {'type': 'json_object'},
                            'thinking': {'type': 'disabled'},
                        },
                    )
                    response.raise_for_status()
                    result = json.loads(response.json()['choices'][0]['message']['content'])
                if result.get('match'):
                    s.add(
                        Notification(
                            trigger_id=trigger.id,
                            call_id=call.id,
                            title='Сработал триггер: ' + trigger.name,
                            body=str(result.get('reason') or 'Разговор соответствует заданному условию.'),
                        )
                    )
                    made += 1
                    trigger.backfill_matched = made
                    s.commit()
            except Exception as error:
                print('trigger history warning call', call.id, ':', error)
        trigger.backfill_status = 'done'
        trigger.backfill_progress = 100
        trigger.backfill_stage = f'Готово: проверено {len(calls)}, найдено {made}'
        trigger.backfill_matched = made
        s.commit()
    except Exception as error:
        try:
            trigger = s.get(Trigger, trigger_id)
            if trigger:
                trigger.backfill_status = 'error'
                trigger.backfill_stage = 'Ошибка: ' + str(error)[:120]
                s.commit()
        except Exception:
            pass
    finally:
        s.close()


def install(app, ctx):
    """Register the existing trigger API without changing its public contract."""
    CTX.update(ctx)
    Trigger = ctx['Trigger']
    Notification = ctx['Notification']
    Call = ctx['Call']
    current_user = ctx['current_user']
    manager = ctx['manager']
    db = ctx['db']

    @app.get('/api/triggers')
    def triggers(page: int = 0, page_size: int = 20, u=Depends(current_user), s: Session = Depends(db)):
        ctx['require_section'](u, 'notifications')
        rows = s.scalars(select(Trigger).order_by(Trigger.id.desc())).all()
        items = [
            {
                'id': trigger.id,
                'name': trigger.name,
                'description': trigger.description,
                'active': trigger.active,
                'backfill_status': trigger.backfill_status,
                'backfill_progress': trigger.backfill_progress,
                'backfill_stage': trigger.backfill_stage,
                'backfill_matched': trigger.backfill_matched,
                'notification_count': s.scalar(
                    select(func.count(Notification.id)).where(Notification.trigger_id == trigger.id)
                ) or 0,
            }
            for trigger in rows
        ]
        if page <= 0:
            return items
        total = len(items)
        page_size = max(1, min(page_size, 100))
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(1, page), pages)
        limit = triggers_limit(s)
        return {
            'items': items[(page - 1) * page_size:page * page_size],
            'page': page,
            'page_size': page_size,
            'total': total,
            'pages': pages,
            'trigger_limit': limit,
            'trigger_remaining': max(0, limit - total),
        }

    @app.post('/api/triggers')
    async def trigger_add(p: dict, u=Depends(manager), s: Session = Depends(db)):
        name = (p.get('name') or '').strip()
        description = (p.get('description') or '').strip()
        if not name or not description:
            raise HTTPException(422, 'Укажите название и условие триггера')
        require_trigger_capacity(s)
        trigger = Trigger(
            name=name[:120],
            description=description,
            backfill_status='queued',
            backfill_progress=1,
            backfill_stage='Ожидает запуска',
            backfill_matched=0,
        )
        s.add(trigger)
        s.commit()
        s.refresh(trigger)
        if p.get('telegram_enabled') is True:
            s.add(
                telegram_notifications.TriggerConfig(
                    id=trigger.id,
                    enabled=True,
                    since=datetime.utcnow(),
                    cutoff=s.scalar(select(func.max(Call.id))) or 0,
                )
            )
            s.commit()
        asyncio.create_task(trigger_check_history_job(trigger.id, 3))
        return {'id': trigger.id, 'history': True, 'progress': 1}

    @app.get('/api/triggers/{tid}/status')
    def trigger_status(tid: int, u=Depends(current_user), s: Session = Depends(db)):
        trigger = s.get(Trigger, tid)
        if not trigger:
            raise HTTPException(404, 'Триггер не найден')
        return {
            'id': trigger.id,
            'status': trigger.backfill_status,
            'progress': trigger.backfill_progress,
            'stage': trigger.backfill_stage,
            'matched': trigger.backfill_matched,
        }

    @app.delete('/api/triggers/{tid}/notifications')
    def trigger_notifications_clear(tid: int, u=Depends(manager), s: Session = Depends(db)):
        trigger = s.get(Trigger, tid)
        if not trigger:
            raise HTTPException(404, 'Триггер не найден')
        count = s.query(Notification).filter(Notification.trigger_id == tid).delete(synchronize_session=False)
        s.commit()
        return {'ok': True, 'deleted': count}

    @app.delete('/api/triggers/{tid}')
    def trigger_del(tid: int, u=Depends(manager), s: Session = Depends(db)):
        trigger = s.get(Trigger, tid)
        if not trigger:
            raise HTTPException(404, 'Триггер не найден')
        s.query(Notification).filter(Notification.trigger_id == tid).delete(synchronize_session=False)
        s.delete(trigger)
        s.commit()
        return {'ok': True}
