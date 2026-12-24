"""Operator profile queue, evidence validation and generation service."""
import asyncio
import json
import os
import re
from datetime import datetime
import httpx
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.values import as_object, require_object, object_list, msk_iso
from app.modules.calls.models import Call
from app.modules.call_analysis.models import AnalysisJob
from app.modules.calls.queries import normalize_topic
from app.modules.settings.service import getset
from .models import Operator, OperatorProfile, OperatorProfileJob
from .constants import (
    OPERATOR_PROFILE_REFRESH_CALLS,
    OPERATOR_PROFILE_MIN_CALLS,
    OPERATOR_PROFILE_BATCH_MAX_CALLS,
    OPERATOR_PROFILE_BATCH_MAX_CHARS,
    OPERATOR_PROFILE_DELAY_SECONDS,
    OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT,
    OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT,
)

def operator_profile_enabled(s:Session):
    return getset(s,'operator_profile_enabled','0')=='1'

def operator_profile_selected_ids(s:Session):
    try:
        raw=json.loads(getset(s,'operator_profile_operator_ids','[]') or '[]')
        return {int(x) for x in raw if int(x)>0}
    except (TypeError,ValueError,json.JSONDecodeError):
        return set()

def operator_profile_call_limit(s:Session):
    try: value=int(getset(s,'operator_profile_call_limit','100') or 100)
    except (TypeError,ValueError): value=100
    return max(10,min(value,300))

def operator_profile_prompts(s:Session):
    return {
        'batch':getset(s,'operator_profile_batch_prompt','').strip() or OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT,
        'synthesis':getset(s,'operator_profile_synthesis_prompt','').strip() or OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT,
    }

def enqueue_operator_profile_job(s:Session,operator_id:int,requested_limit:int=None,reason='auto_refresh',force=False):
    requested_limit=max(10,min(int(requested_limit or operator_profile_call_limit(s)),300))
    profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==operator_id).with_for_update())
    if not profile:
        profile=OperatorProfile(operator_id=operator_id,requested_limit=requested_limit,status='queued')
        s.add(profile); s.flush()
    profile.requested_limit=requested_limit; profile.status='queued'; profile.last_error=''; profile.updated_at=datetime.utcnow()
    job=s.scalar(select(OperatorProfileJob).where(OperatorProfileJob.operator_id==operator_id).with_for_update())
    if job:
        if job.status in ('queued','processing') and not force:
            return job
        job.status='queued'; job.requested_limit=requested_limit; job.generation=(job.generation or 0)+1
        job.attempts=0; job.reason=reason; job.available_at=datetime.utcnow(); job.updated_at=datetime.utcnow(); job.last_error=''
    else:
        job=OperatorProfileJob(operator_id=operator_id,requested_limit=requested_limit,status='queued',reason=reason)
        s.add(job)
    return job

def maybe_enqueue_operator_profile_refresh(s:Session,call:Call):
    if not call.operator_id or not operator_profile_enabled(s) or call.operator_id not in operator_profile_selected_ids(s): return
    profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==call.operator_id))
    if not profile:
        enqueue_operator_profile_job(s,call.operator_id,reason='first_profile')
        return
    if profile.status in ('queued','processing'): return
    newer=s.scalars(select(Call.id).where(
        Call.operator_id==call.operator_id,Call.id>(profile.last_call_id or 0),
        Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2,
        func.length(func.trim(Call.transcript))>0,
    ).order_by(Call.id).limit(OPERATOR_PROFILE_REFRESH_CALLS)).all()
    if len(newer)>=OPERATOR_PROFILE_REFRESH_CALLS:
        enqueue_operator_profile_job(s,call.operator_id,reason='new_calls')

def _operator_profile_batches(calls):
    batches=[]; current=[]; chars=0
    for call in calls:
        transcript=(call.transcript or '').strip()[:OPERATOR_PROFILE_BATCH_MAX_CHARS]
        row={'call_id':call.id,'started_at':call.started_at.isoformat() if call.started_at else '',
             'direction':call.direction,'topic':normalize_topic(call.topic),'transcript':transcript}
        row_chars=len(transcript)
        if current and (len(current)>=OPERATOR_PROFILE_BATCH_MAX_CALLS or chars+row_chars>OPERATOR_PROFILE_BATCH_MAX_CHARS):
            batches.append(current); current=[]; chars=0
        current.append(row); chars+=row_chars
    if current: batches.append(current)
    return batches

def _operator_profile_job_current(s:Session,job_id:int,generation:int):
    s.expire_all(); current=s.get(OperatorProfileJob,job_id)
    return current if current and current.generation==generation and current.status=='processing' else None

def _profile_quote_supported(quote,transcript):
    norm=lambda value:re.sub(r'[^\w]+',' ',str(value or '').lower(),flags=re.UNICODE).strip()
    needle=norm(quote)
    return len(needle)>=8 and needle in norm(transcript)

def _validated_batch_observations(data,batch):
    transcript_by_id={int(row['call_id']):row['transcript'] for row in batch}; valid=set(transcript_by_id); result=[]
    for raw in object_list(as_object(data).get('observations')):
        try: ids=list(dict.fromkeys(int(x) for x in (raw.get('call_ids') or []) if int(x) in valid))
        except (TypeError,ValueError): ids=[]
        if len(ids)<2: continue
        kind=str(raw.get('kind') or '').strip().lower()
        if kind not in ('strength','risk','feature'): continue
        evidence=[]
        for item in object_list(raw.get('evidence')):
            try: cid=int(item.get('call_id'))
            except (TypeError,ValueError): continue
            quote=str(item.get('quote') or '').strip()
            if cid in valid and cid in ids and _profile_quote_supported(quote,transcript_by_id[cid]):
                evidence.append({'call_id':cid,'quote':quote[:500]})
        result.append({'kind':kind,'title':str(raw.get('title') or '').strip()[:180],
                       'description':str(raw.get('description') or '').strip()[:1200],
                       'call_ids':ids,'evidence':evidence[:4],
                       'frequency':str(raw.get('frequency') or '').strip()[:40]})
    return result

def _validated_operator_profile(data,valid_call_ids):
    root=as_object(data); valid={int(x) for x in valid_call_ids}
    def rows(key,recommendation=False):
        out=[]
        for raw in object_list(root.get(key)):
            try: ids=list(dict.fromkeys(int(x) for x in (raw.get('call_ids') or []) if int(x) in valid))
            except (TypeError,ValueError): ids=[]
            if len(ids)<3: continue
            row={'title':str(raw.get('title') or '').strip()[:180],
                 'description':str(raw.get('description') or '').strip()[:1600],
                 'call_ids':ids[:20]}
            if not recommendation:
                confidence=str(raw.get('confidence') or 'medium').lower()
                row['confidence']=confidence if confidence in ('high','medium','low') else 'medium'
            if row['title'] and row['description']: out.append(row)
        return out[:12]
    return {'summary':str(root.get('summary') or '').strip()[:3000],
            'strengths':rows('strengths'),'risks':rows('risks'),'features':rows('features'),
            'recommendations':rows('recommendations',True)}

def operator_profile_payload(s:Session,operator_id:int):
    if not operator_profile_enabled(s) or operator_id not in operator_profile_selected_ids(s): return None
    profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==operator_id))
    if not profile: return {'status':'queued','requested_limit':operator_profile_call_limit(s),'sample_size':0,'processed_batches':0,'total_batches':0,'data':{}}
    try: data=json.loads(profile.profile_json or '{}')
    except json.JSONDecodeError: data={}
    return {'status':profile.status,'requested_limit':profile.requested_limit,'sample_size':profile.sample_size,
            'processed_batches':profile.processed_batches,'total_batches':profile.total_batches,
            'source_from':msk_iso(profile.source_from),'source_to':msk_iso(profile.source_to),
            'generated_at':msk_iso(profile.generated_at),'updated_at':msk_iso(profile.updated_at),
            'error':profile.last_error if profile.status=='error' else '',
            'refresh_after_new_calls':OPERATOR_PROFILE_REFRESH_CALLS,'data':data if isinstance(data,dict) else {}}

class OperatorProfiles:
    def __init__(self, *, company_context, deepseek_pause_remaining, request_timeout, hard_timeout):
        self.company_context = company_context
        self.deepseek_pause_remaining = deepseek_pause_remaining
        self.request_timeout = request_timeout
        self.hard_timeout = hard_timeout

    async def _operator_profile_ai(self,s:Session,stage:str,system_prompt:str,user_prompt:str):
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        if not key: raise RuntimeError('Для характеристик операторов не задан DeepSeek API key')
        pause=self.deepseek_pause_remaining()
        if pause: raise RuntimeError(f'DeepSeek временно недоступен; повтор через {pause} сек.')
        model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
        # Do not keep a database transaction open while waiting for the external API.
        s.rollback()
        timeout=httpx.Timeout(self.request_timeout,connect=10,read=self.request_timeout,write=30,pool=10)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response=await asyncio.wait_for(deepseek_budget.tracked_post(
                client,stage,None,'https://api.deepseek.com/chat/completions',
                headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},
                json={'model':model,'messages':[{'role':'system','content':system_prompt},{'role':'user','content':user_prompt}],
                      'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}},
            ),timeout=self.hard_timeout)
            response.raise_for_status(); payload=require_object(response.json(),'Ответ DeepSeek API')
            try: content=payload['choices'][0]['message']['content']
            except (KeyError,IndexError,TypeError): raise RuntimeError('DeepSeek вернул ответ без результата')
            try: return require_object(json.loads(content),'Характеристика оператора')
            except (TypeError,json.JSONDecodeError) as exc: raise RuntimeError(f'DeepSeek вернул некорректный JSON: {exc}')

    async def _build_operator_profile(self,s:Session,job:OperatorProfileJob,generation:int):
        operator=s.get(Operator,job.operator_id)
        if not operator: raise RuntimeError('Оператор не найден')
        calls=s.scalars(select(Call).where(
            Call.operator_id==operator.id,Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2,
            func.length(func.trim(Call.transcript))>0,
        ).order_by(Call.started_at.desc(),Call.id.desc()).limit(job.requested_limit)).all()
        profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==operator.id))
        if not profile: raise RuntimeError('Карточка характеристики не создана')
        profile.sample_size=len(calls); profile.requested_limit=job.requested_limit; profile.last_error=''; profile.updated_at=datetime.utcnow()
        if len(calls)<OPERATOR_PROFILE_MIN_CALLS:
            profile.status='insufficient'; profile.total_batches=0; profile.processed_batches=0
            profile.source_from=min((c.started_at for c in calls if c.started_at),default=None)
            profile.source_to=max((c.started_at for c in calls if c.started_at),default=None)
            s.delete(job); s.commit(); return
        batches=_operator_profile_batches(calls); profile.status='processing'; profile.total_batches=len(batches); profile.processed_batches=0; s.commit()
        operator_name=operator.name
        prompts=operator_profile_prompts(s); ctx=self.company_context(s); observations=[]
        system_prompt=f"Ты аудитор качества работы колл-центра. Компания: {ctx['type'] or 'не указано'}. {ctx['description'] or ''}"
        for number,batch in enumerate(batches,1):
            if not _operator_profile_job_current(s,job.id,generation): return
            s.rollback()
            while True:
                regular_jobs=s.scalar(select(func.count(AnalysisJob.id)).where(AnalysisJob.status.in_(['queued','processing']),AnalysisJob.priority>=0)) or 0
                s.rollback()
                if not regular_jobs: break
                await asyncio.sleep(10)
                if not _operator_profile_job_current(s,job.id,generation): return
                s.rollback()
            batch_prompt=prompts['batch']+'\n\nОператор: '+operator_name+'\nРазговоры:\n'+json.dumps(batch,ensure_ascii=False,separators=(',',':'))
            result=await self._operator_profile_ai(s,'operator_profile_batch',system_prompt,batch_prompt)
            observations.extend(_validated_batch_observations(result,batch))
            profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==operator.id))
            profile.processed_batches=number; profile.updated_at=datetime.utcnow(); s.commit()
            await asyncio.sleep(OPERATOR_PROFILE_DELAY_SECONDS)
        if not _operator_profile_job_current(s,job.id,generation): return
        s.rollback()
        synthesis_payload={'operator':operator_name,'sample_size':len(calls),'observations':observations}
        result=await self._operator_profile_ai(s,'operator_profile_synthesis',system_prompt,prompts['synthesis']+'\n\nДанные:\n'+json.dumps(synthesis_payload,ensure_ascii=False,separators=(',',':')))
        valid_ids={c.id for c in calls}; supported_ids={cid for item in observations for cid in item.get('call_ids',[])}
        final=_validated_operator_profile(result,supported_ids)
        current=_operator_profile_job_current(s,job.id,generation)
        if not current: return
        profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==operator.id))
        profile.profile_json=json.dumps(final,ensure_ascii=False); profile.status='ready'; profile.sample_size=len(calls)
        profile.last_call_id=max(valid_ids,default=0); profile.source_from=min((c.started_at for c in calls if c.started_at),default=None)
        profile.source_to=max((c.started_at for c in calls if c.started_at),default=None); profile.generated_at=datetime.utcnow()
        profile.updated_at=datetime.utcnow(); profile.last_error=''; s.delete(current); s.commit()
