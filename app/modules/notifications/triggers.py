"""Semantic trigger capacity and historical backfill service."""
import json
import os

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import deepseek_budget
from app.core.database import SessionLocal
from app.modules.calls.models import Call
from app.modules.settings.service import getset
from .models import Trigger, Notification


TRIGGERS_LIMIT_DEFAULT = 5
TRIGGERS_LIMIT_MAX = 1000
TRIGGERS_LIMIT_LOCK_ID = 1129332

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
        return _validated_triggers_limit(getset(s, 'triggers_limit', str(TRIGGERS_LIMIT_DEFAULT)))
    except HTTPException:
        return TRIGGERS_LIMIT_DEFAULT


def triggers_count(s: Session):
    return int(s.scalar(select(func.count(Trigger.id))) or 0)


def require_trigger_capacity(s: Session):
    """Serialize PostgreSQL creation so parallel requests cannot cross the limit."""
    if s.get_bind().dialect.name == 'postgresql':
        s.execute(text('SELECT pg_advisory_xact_lock(:lock_id)'), {'lock_id': TRIGGERS_LIMIT_LOCK_ID})
    limit = triggers_limit(s)
    used = triggers_count(s)
    if used >= limit:
        raise HTTPException(409, 'достигнут лимит создания триггеров - обратитесь к администратору системы')
    return {'limit': limit, 'used': used, 'remaining': limit - used}


async def trigger_check_history_job(trigger_id: int, limit: int = 50, *, company_context, system_prompt, session_factory=SessionLocal):
    """Retro-check recent calls with persisted progress visible to the UI."""
    s = session_factory()
    try:
        trigger = s.get(Trigger, trigger_id)
        if not trigger:
            return
        trigger.backfill_status = 'processing'
        trigger.backfill_progress = 2
        trigger.backfill_stage = 'Подготавливаем последние звонки'
        trigger.backfill_matched = 0
        s.commit()
        key = getset(s, 'deepseek_api_key', os.getenv('DEEPSEEK_API_KEY', ''))
        if not key:
            trigger.backfill_status = 'error'
            trigger.backfill_stage = 'Не задан DeepSeek API key'
            s.commit()
            return
        model = getset(s, 'deepseek_model', os.getenv('DEEPSEEK_MODEL', 'deepseek-v4-flash'))
        company = company_context(s)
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
                f"{system_prompt}. Дополнительная задача: проверить разговор по пользовательскому триггеру. "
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
