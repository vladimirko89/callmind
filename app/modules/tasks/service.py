"""Task transitions, callback creation/verification and historical cleanup."""
import json
import os
import re
from datetime import datetime
import httpx
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.config import DATABASE_URL
from app.core.database import release_db_connection
from app.core.values import clean_phone, as_object, require_object
from app.modules.calls.models import Call
from app.modules.settings.service import getset, setset, feature_enabled
from .models import Task, TaskStatusHistory
from .constants import (
    TASK_LEGACY_ACTIVE_STATUSES, TASK_PRIMARY_STATUSES, TASK_ACTIVE_STATUSES,
    TASK_FINAL_STATUSES, TASK_STATE_STATUSES, TASK_STATUSES, CALLBACK_HARD_RULES,
)

def canonical_task_status(value):
    status=str(value or '')
    return 'active' if status in TASK_LEGACY_ACTIVE_STATUSES else status

def task_state(value):
    status=canonical_task_status(value)
    if status in TASK_PRIMARY_STATUSES: return 'action'
    if status in TASK_STATE_STATUSES['review']: return 'review'
    if status in TASK_FINAL_STATUSES: return 'closed'
    return 'action'

def change_task_status(s:Session,task:Task,new_status:str,actor=None,comment='',source='user',related_call_id=None,closure_reason=''):
    old=task.status or 'active'; new_status=canonical_task_status(new_status); now=datetime.utcnow()
    if old==new_status and not comment: return False
    actor_id=getattr(actor,'id',None) if actor else None
    actor_name=(getattr(actor,'name',None) or getattr(actor,'email',None) or ('Система' if not actor else getattr(actor,'role','Пользователь')))
    task.status=new_status; task.updated_at=now; task.status_changed_at=now; task.status_changed_by_user_id=actor_id
    if comment: task.analyst_comment=str(comment).strip()[:2000]
    elif new_status in TASK_FINAL_STATUSES or new_status=='active': task.analyst_comment=''
    if new_status=='done':
        related_call=s.get(Call,related_call_id) if related_call_id else None
        task.completed_at=(related_call.started_at if related_call else None) or now
        task.completed_by_call_id=related_call_id; task.completion_source=source
        task.closure_reason=str(closure_reason or ('contact_occurred' if source in ('system_call','historical_cleanup_call') else 'completed'))[:50]
        task.confirmed_by_user_id=None; task.confirmed_at=None
        if actor and getattr(actor,'role','') in ('admin','supervisor'):
            task.confirmed_by_user_id=actor_id; task.confirmed_at=now
    elif new_status=='pending_confirmation':
        task.completed_at=None; task.completed_by_call_id=None; task.completion_source='analyst_request'; task.closure_reason=''
        task.confirmed_by_user_id=None; task.confirmed_at=None
    elif new_status=='cancel_requested':
        task.completed_at=None; task.completed_by_call_id=None; task.completion_source='analyst_cancel_request'; task.closure_reason=''
        task.confirmed_by_user_id=None; task.confirmed_at=None
    elif new_status=='cancelled':
        task.completed_at=None; task.completed_by_call_id=None; task.completion_source=source
        task.closure_reason=str(closure_reason or 'cancelled')[:50]
        task.confirmed_by_user_id=None; task.confirmed_at=None
        if actor and getattr(actor,'role','') in ('admin','supervisor'):
            task.confirmed_by_user_id=actor_id; task.confirmed_at=now
    else:
        task.completed_at=None; task.completed_by_call_id=None; task.completion_source=''; task.closure_reason=''
        task.confirmed_by_user_id=None; task.confirmed_at=None; task.analyst_comment=''
    s.add(TaskStatusHistory(task_id=task.id,user_id=actor_id,actor_name=str(actor_name)[:160],from_status=old,to_status=new_status,source=source,comment=str(comment or '')[:2000],related_call_id=related_call_id))
    return True

def _automated_contact_text(value):
    text_value=str(value or '').lower().replace('ё','е')
    return any(marker in text_value for marker in ('автоответчик','абонент недоступен','голосовая почта','оставьте сообщение после','не может принять ваш звонок'))

def _client_will_call(text_value):
    """Conservative grammar check: do not confuse «клиент просит оператора перезвонить» with a client promise."""
    value=str(text_value or '').lower().replace('ё','е')
    client=r'\b(?:клиент|клиентка|пациент|пациентка)\b'
    company=r'\b(?:оператор|администратор|сотрудник|компания|клиника)\b'
    patterns=(
        client+r'(?P<middle>.{0,100}?)\b(?:перезвонит|свяжется|позвонит)\b',
        client+r'(?P<middle>.{0,100}?)\b(?:обещал(?:а)?|сказал(?:а)?(?:,?\s+что)?|сообщил(?:а)?(?:,?\s+что)?|решил(?:а)?|планирует|собирается|должен|должна)\b.{0,70}?\b(?:перезвонить|позвонить|связаться)\b',
        client+r'(?P<middle>.{0,80}?)\bсам(?:а)?\s+предложил(?:а)?\b.{0,50}?\b(?:перезвонить|позвонить|связаться)\b',
    )
    return any(not re.search(company,match.group('middle')) for pattern in patterns for match in re.finditer(pattern,value))

def successful_task_contact(call:Call):
    return bool(call and call.status=='processed' and (call.analysis_progress or 0)==100 and (call.analysis_version or 0)>=2
                and (call.duration or 0)>=20 and len((call.transcript or '').strip())>=30
                and not _automated_contact_text((call.summary or '')+' '+(call.transcript or '')[:800]))

def _task_cutoff(s:Session,task:Task):
    source_call=s.get(Call,task.call_id) if task.call_id else None
    return (source_call.started_at if source_call and source_call.started_at else task.created_at)

def _find_open_task(s:Session,normalized:str):
    stmt=select(Task).where(Task.phone_normalized==normalized,Task.status.in_(TASK_ACTIVE_STATUSES)).order_by(Task.created_at.desc(),Task.id.desc()).limit(1)
    if DATABASE_URL.startswith('postgresql'): stmt=stmt.with_for_update()
    return s.scalar(stmt)

def _ensure_task_can_reopen(s:Session,task:Task):
    normalized=task.phone_normalized or clean_phone(task.phone)
    if not normalized: return
    conflict=s.scalar(select(Task.id).where(Task.id!=task.id,Task.phone_normalized==normalized,Task.status.in_(TASK_ACTIVE_STATUSES)).limit(1))
    if conflict: raise HTTPException(409,f'У клиента уже есть открытая задача #{conflict}')

def _update_open_task_context(s:Session,task:Task,normalized:str,operator_id=None,call_id=None,description='',evidence='',source='obligation_updated',actor=None):
    old_status=task.status
    task.phone=normalized; task.phone_normalized=normalized
    if operator_id: task.operator_id=operator_id
    if call_id: task.call_id=call_id
    if description: task.description=str(description)[:10000]
    if evidence: task.evidence=str(evidence)[:4000]
    task.updated_at=datetime.utcnow()
    actor_id=getattr(actor,'id',None) if actor else None
    actor_name=(getattr(actor,'name',None) or getattr(actor,'email',None) or ('Система' if not actor else getattr(actor,'role','Пользователь')))
    history_comment=str(evidence or description or 'Обновлено обязательство связаться с клиентом')[:2000]
    if old_status in TASK_STATE_STATUSES['review']:
        change_task_status(s,task,'active',actor=actor,comment=history_comment,source=source,related_call_id=call_id)
    else:
        s.add(TaskStatusHistory(task_id=task.id,user_id=actor_id,actor_name=str(actor_name)[:160],from_status=old_status,to_status=old_status,source=source,comment=history_comment,related_call_id=call_id))
    return task

def complete_callback_tasks(s:Session,call:Call):
    """Complete active tasks only after a real processed conversation in either direction."""
    phone=clean_phone(call.phone)
    if not phone or not successful_task_contact(call): return 0
    stmt=select(Task).where(Task.status.in_(TASK_ACTIVE_STATUSES))
    if DATABASE_URL.startswith('postgresql'): stmt=stmt.where(Task.phone_normalized==phone)
    rows=s.scalars(stmt).all(); done=0
    for task in rows:
        if (task.phone_normalized or clean_phone(task.phone))!=phone or task.call_id==call.id: continue
        cutoff=_task_cutoff(s,task)
        if cutoff and call.started_at and call.started_at<=cutoff: continue
        if change_task_status(s,task,'done',comment='Закрыта автоматически: состоялся последующий контакт с клиентом.',source='system_call',related_call_id=call.id,closure_reason='contact_occurred'): done+=1
    return done

def task_false_positive_reason(task:Task):
    text_value=(task.description or '').lower().replace('ё','е')
    if _automated_contact_text(text_value): return 'Автозадача отменена: недозвон или автоответчик не является обязательством перезвонить.'
    if _client_will_call(text_value): return 'Автозадача отменена: повторно связаться обещал клиент, а не оператор.'
    routine_time=any(x in text_value for x in ('за день','накануне','за сутки','перед визитом','перед приемом','перед записью'))
    routine_purpose=any(x in text_value for x in ('подтвержден','напоминан','визит','прием','запис'))
    separate_commitment=any(x in text_value for x in ('при появлении','при освобождении','если появится','если освободится','более ранн'))
    if routine_time and routine_purpose and not separate_commitment: return 'Автозадача отменена: это регламентное подтверждение или напоминание о записи.'
    return ''

def create_verified_callback_task(s:Session,call:Call,callback:dict):
    if not actionable_callback(callback,call.transcript or ''): return None
    normalized=clean_phone(call.phone)
    if not normalized: return None
    description=str(callback.get('reason') or call.next_step or 'Перезвон по итогам разговора')
    evidence=str(callback.get('evidence') or '')
    existing=_find_open_task(s,normalized)
    if existing:
        return _update_open_task_context(s,existing,normalized,operator_id=call.operator_id,call_id=call.id,description=description,evidence=evidence,source='duplicate_updated')
    task=Task(call_id=call.id,phone=normalized,phone_normalized=normalized,operator_id=call.operator_id,title='Связаться с клиентом',description=description,evidence=evidence,due_at=None,status='active',auto_created=True)
    try:
        with s.begin_nested():
            s.add(task); s.flush()
    except IntegrityError:
        existing=_find_open_task(s,normalized)
        if not existing: raise
        return _update_open_task_context(s,existing,normalized,operator_id=call.operator_id,call_id=call.id,description=description,evidence=evidence,source='duplicate_updated')
    s.add(TaskStatusHistory(task_id=task.id,actor_name='Система',from_status='',to_status=task.status,source='ai_created',comment=str(callback.get('evidence') or callback.get('reason') or '')[:2000],related_call_id=call.id))
    return task

def complete_callback_tasks_backfill(s:Session):
    """One-time, non-destructive cleanup of the legacy task history."""
    if getset(s,'task_workflow_backfill_version','0')=='2': return {}
    tasks=s.scalars(select(Task).where(Task.status.in_(TASK_ACTIVE_STATUSES)).order_by(Task.created_at,Task.id)).all()
    stats={'normalized':0,'cancelled_false':0,'completed':0,'duplicates':0}
    source_ids={task.call_id for task in tasks if task.call_id}
    source_info={call_id:(started_at,phone) for call_id,started_at,phone in s.execute(select(Call.id,Call.started_at,Call.phone).where(Call.id.in_(source_ids))).all()} if source_ids else {}
    for task in tasks:
        normalized=task.phone_normalized or clean_phone(task.phone) or clean_phone(source_info.get(task.call_id,(None,''))[1])
        if task.phone_normalized!=normalized: task.phone_normalized=normalized; stats['normalized']+=1
        reason=task_false_positive_reason(task)
        if task.auto_created and reason:
            change_task_status(s,task,'cancelled',comment=reason,source='historical_cleanup',closure_reason='invalid_legacy_task'); stats['cancelled_false']+=1
    s.flush()
    candidate_rows=s.execute(select(Call.id,Call.phone,Call.started_at,Call.duration,Call.status,Call.analysis_progress,Call.analysis_version,Call.summary,func.substr(Call.transcript,1,800),func.length(func.trim(Call.transcript))).where(
        Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2,Call.duration>=20,func.length(func.trim(Call.transcript))>=30
    ).order_by(Call.started_at,Call.id)).all()
    calls_by_phone={}
    for call_id,phone,started_at,duration,status,progress,version,summary,transcript_head,transcript_length in candidate_rows:
        normalized=clean_phone(phone)
        if normalized and not _automated_contact_text((summary or '')+' '+(transcript_head or '')): calls_by_phone.setdefault(normalized,[]).append((call_id,started_at))
    for task in tasks:
        if task.status not in TASK_ACTIVE_STATUSES: continue
        cutoff=source_info.get(task.call_id,(None,''))[0] or task.created_at; normalized=task.phone_normalized or clean_phone(task.phone)
        for call_id,started_at in calls_by_phone.get(normalized,[]):
            if call_id!=task.call_id and (not cutoff or not started_at or started_at>cutoff):
                change_task_status(s,task,'done',comment='Закрыта при обновлении истории: найден последующий содержательный разговор.',source='historical_cleanup_call',related_call_id=call_id,closure_reason='contact_occurred'); stats['completed']+=1; break
    active_by_phone={}
    for task in tasks:
        if task.status in TASK_ACTIVE_STATUSES and task.phone_normalized: active_by_phone.setdefault(task.phone_normalized,[]).append(task)
    for same_phone in active_by_phone.values():
        if len(same_phone)<2: continue
        keep=max(same_phone,key=lambda t:(t.created_at or datetime.min,t.id))
        for duplicate in same_phone:
            if duplicate.id==keep.id: continue
            change_task_status(s,duplicate,'cancelled',comment=f'Объединено с активной задачей #{keep.id} по тому же клиенту.',source='historical_cleanup_duplicate',closure_reason='merged_duplicate'); stats['duplicates']+=1
    setset(s,'task_workflow_backfill_version','2'); s.commit(); return stats

def tasks_enabled(s:Session): return feature_enabled(s,'tasks_enabled')

def task_ai_creation_enabled(s:Session): return tasks_enabled(s) and feature_enabled(s,'task_ai_creation_enabled')

def task_auto_close_enabled(s:Session): return tasks_enabled(s) and feature_enabled(s,'task_auto_close_enabled')

def check_due_tasks(s:Session):
    # Legacy no-op: task deadlines are retained in storage only for compatibility.
    return 0

def _callback_evidence_supported(evidence,transcript):
    normalize=lambda value:re.sub(r'[^\w]+',' ',str(value or '').lower().replace('ё','е'),flags=re.UNICODE).strip()
    quote=normalize(evidence); full=normalize(transcript)
    return len(quote)>=8 and quote in full

def actionable_callback(callback:dict,transcript:str):
    data=as_object(callback); evidence=str(data.get('evidence') or '').strip(); reason=str(data.get('reason') or '').strip()
    try: confidence=float(data.get('confidence') or 0)
    except (TypeError,ValueError): confidence=0
    if not bool(data.get('needed')) or str(data.get('responsible_party') or '').lower() not in ('operator','company'): return False
    if str(data.get('kind') or '').lower()!='personal_callback' or not bool(data.get('explicit_commitment')) or confidence<0.75: return False
    if not _callback_evidence_supported(evidence,transcript): return False
    check=(evidence+' '+reason).lower().replace('ё','е')
    if _automated_contact_text(check): return False
    if _client_will_call(check): return False
    routine_time=any(x in check for x in ('за день','накануне','за сутки','перед визитом','перед приемом','перед записью'))
    routine_purpose=any(x in check for x in ('подтвержден','напоминан','визит','прием','запис'))
    return not (routine_time and routine_purpose)

async def verify_callback_candidate(s:Session,transcript:str,callback:dict,call_id=None):
    safe={'needed':False,'responsible_party':'none','kind':'none','explicit_commitment':False,'confidence':0,'evidence':'','reason':''}
    candidate=as_object(callback)
    if not bool(candidate.get('needed')): return {**safe,**candidate,'needed':False}
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key: return {**safe,'reason':'Задача не создана: контрольная проверка недоступна.'}
    model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    prompt=f'''Повторно проверь, действительно ли из разговора следует персональная задача компании перезвонить клиенту.
{CALLBACK_HARD_RULES}
Исходный кандидат: {json.dumps(candidate,ensure_ascii=False)}
Верни только JSON {json.dumps(safe,ensure_ascii=False)}.
Транскрипт:
{transcript}'''
    try:
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=45) as client:
            response=await deepseek_budget.tracked_post(client,'verify_callback_task',call_id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Ты строгий валидатор задач колл-центра. При сомнении запрещай создание задачи.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
            response.raise_for_status(); checked=require_object(json.loads(response.json()['choices'][0]['message']['content']))
        merged={**safe,**checked}
        if actionable_callback(merged,transcript): return merged
        return {**merged,'needed':False}
    except Exception as exc:
        print('Callback verification warning:',call_id,type(exc).__name__)
        return {**safe,'reason':'Задача не создана: контрольная проверка не завершена.'}
