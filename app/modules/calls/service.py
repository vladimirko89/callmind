"""Call reading/editing, recording access, manual import and client workspaces."""
import json
import re
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session, load_only
from app.modules.telephony.providers import beeline
from app.core.config import DATABASE_URL, UPLOADS
from app.core.values import clean_phone, display_phone, msk_iso
from app.modules.calls.models import Call, MissedCall, Folder, ClientNote
from app.modules.operators.models import Operator
from app.modules.reports.models import Report, ReportCall
from app.modules.scripts.models import Script, ScriptScore
from app.modules.criteria.models import Criterion
from app.modules.call_analysis.models import AnalysisJob
from app.modules.identity.access import require_section, user_permissions, user_operator_ids, apply_user_call_filter, ensure_call_access
from app.modules.settings.service import getset
from .dependencies import CallDependencies
from .queries import CallQueries, normalize_topic
from .storage import _call_audio_bytes

def store_missed_call(s:Session,provider:str,key:str,phone:str,started_at:datetime,dialed_number:str='',operator_id:int|None=None):
    phone=clean_phone(phone or '')
    if not key or not 10<=len(phone)<=15 or not started_at:
        return False
    external_key=f'{provider}-{key}'[:255]
    if s.scalar(select(MissedCall.id).where(MissedCall.external_key==external_key)):
        return False
    s.add(MissedCall(provider=provider,external_key=external_key,phone=phone,
        dialed_number=clean_phone(dialed_number or ''),operator_id=operator_id,started_at=started_at))
    s.flush()
    return True

def call_recording_exists(s:Session,recording_id:str):
    """Check Mango deduplication without loading the call's large text columns."""
    return s.scalar(select(Call.id).where(Call.recording_id==recording_id,~Call.external_id.like('beeline-%'))) is not None

class CallService:
    def __init__(self, queries: CallQueries, dependencies: CallDependencies, *, upload_dir=UPLOADS, database_url=DATABASE_URL):
        self.queries = queries
        self.dependencies = dependencies
        self.upload_dir = Path(upload_dir)
        self.database_url = database_url

    def calls(self,direction:str='',operator:int=0,operator_ids:str='',topic:str='',criterion:str='',q:str='',favorite:bool=False,page:int=0,page_size:int=100,group_id:int=0,date_from:str='',date_to:str='',phone:str='',min_duration:int=0,max_duration:int=0,min_score:float=-1,max_score:float=-1,conversion:str='',target:str='',upsell_offered:str='',upsell_success:str='',emotion:str='',task_status:str='',hour:int=-1,hour_to:int=-1,weekday:int=0,non_target_reason:str='',u=None,s:Session=None):
        require_section(u,'favorites' if favorite else 'calls')
        stmt=self.queries.filtered_calls_query(direction=direction,operator=operator,operator_ids=operator_ids,topic=topic,criterion=criterion,q=q,favorite=favorite,page=page,page_size=page_size,group_id=group_id,date_from=date_from,date_to=date_to,phone=phone,min_duration=min_duration,max_duration=max_duration,max_score=max_score,min_score=min_score,conversion=conversion,target=target,upsell_offered=upsell_offered,upsell_success=upsell_success,emotion=emotion,task_status=task_status,hour=hour,hour_to=hour_to,weekday=weekday,non_target_reason=non_target_reason,s=s,u=u)
        stmt=stmt.options(load_only(Call.id,Call.phone,Call.direction,Call.operator_id,Call.started_at,Call.duration,Call.topic,Call.custom_score,Call.favorite,Call.folder_id,Call.status,Call.target,Call.non_target_reason,Call.quality_eligible,Call.conversion_success,Call.upsell_offered,Call.upsell_success,Call.emotion_score,Call.emotion_label,Call.analysis_version,Call.analysis_progress,Call.analysis_stage))
        if page>0:
            page_size=max(1,min(page_size,100))
            total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
            pages=max(1,(total+page_size-1)//page_size)
            page=min(max(1,page),pages)
            rows=s.scalars(stmt.offset((page-1)*page_size).limit(page_size)).all()
        else:
            rows=s.scalars(stmt.limit(500)).all()
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        laarc_enabled=getset(s,'laarc_enabled','1')=='1'
        items=[{'id':c.id,'phone':display_phone(c.phone),'direction':c.direction,'operator':ops.get(c.operator_id,'—'),'operator_id':c.operator_id,'started_at':msk_iso(c.started_at),'duration':c.duration,'topic':normalize_topic(c.topic),'custom_score':c.custom_score,'favorite':c.favorite,'folder_id':c.folder_id,'status':c.status,'target':c.target,'non_target_reason':c.non_target_reason,'quality_eligible':c.quality_eligible,'conversion_success':c.conversion_success,'upsell_offered':c.upsell_offered,'upsell_success':c.upsell_success,'emotion_score':c.emotion_score,'emotion_label':c.emotion_label,'analysis_version':c.analysis_version,'analysis_progress':c.analysis_progress,'analysis_stage':c.analysis_stage,'status':c.status,'laarc_enabled':laarc_enabled} for c in rows]
        if page>0:
            return {'items':items,'page':page,'page_size':page_size,'total':total,'pages':pages}
        return items

    def missed_calls(self,page:int=1,page_size:int=50,date_from:str='',date_to:str='',provider:str='',phone:str='',q:str='',direction:str='',operator_ids:str='',
                     u=None,s:Session=None):
        if provider and provider not in ('mango','rostelecom','beeline'):
            raise HTTPException(422,'Неизвестная телефония')
        if not date_from and not date_to:
            date_from=(datetime.utcnow()+timedelta(hours=3)-timedelta(days=29)).date().isoformat()
        stmt=select(MissedCall)
        try:
            if date_from: stmt=stmt.where(MissedCall.started_at>=datetime.fromisoformat(date_from)-timedelta(hours=3))
            if date_to: stmt=stmt.where(MissedCall.started_at<datetime.fromisoformat(date_to)+timedelta(days=1,hours=-3))
        except ValueError:
            raise HTTPException(422,'Неверный формат даты')
        if provider: stmt=stmt.where(MissedCall.provider==provider)
        if direction and direction!='incoming': stmt=stmt.where(text('0=1'))
        if operator_ids:
            try: selected_ops={int(x) for x in operator_ids.split(',') if x.strip()}
            except ValueError: raise HTTPException(422,'Неверный список операторов')
            if selected_ops: stmt=stmt.where(MissedCall.operator_id.in_(selected_ops))
        for value in (phone,q):
            if value:
                digits=re.sub(r'\D','',value)
                if len(digits)==11 and digits.startswith('8'): digits='7'+digits[1:]
                stmt=stmt.where(MissedCall.phone.contains(digits)) if digits else stmt.where(text('0=1'))
        total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        page_size=max(1,min(page_size,100)); pages=max(1,(total+page_size-1)//page_size); page=max(1,min(page,pages))
        rows=s.scalars(stmt.order_by(MissedCall.started_at.desc(),MissedCall.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        phones={r.phone for r in rows}
        callbacks=[]
        if rows and phones:
            callbacks=s.execute(select(Call.id,Call.phone,Call.started_at,Call.operator_id).where(
                Call.direction=='outgoing',Call.phone.in_(phones),
                Call.duration>0,Call.recording_id!='',Call.started_at>min(r.started_at for r in rows),
                Call.started_at<=max(r.started_at for r in rows)+timedelta(days=1)).order_by(Call.started_at)).all()
        ops=dict(s.execute(select(Operator.id,Operator.name)).all())
        items=[]
        for r in rows:
            callback=next((c for c in callbacks if c.phone==r.phone and
                r.started_at<c.started_at<=r.started_at+timedelta(days=1)),None)
            items.append({'id':r.id,'provider':r.provider,'phone':display_phone(r.phone),
                'dialed_number':display_phone(r.dialed_number) if r.dialed_number else '',
                'started_at':msk_iso(r.started_at),'operator':ops.get(r.operator_id,'—'),
                'callback_call_id':callback.id if callback else None,
                'callback_at':msk_iso(callback.started_at) if callback else None,
                'callback_operator':ops.get(callback.operator_id,'—') if callback else '',
                'callback_minutes':round((callback.started_at-r.started_at).total_seconds()/60) if callback else None})
        return {'items':items,'page':page,'page_size':page_size,'pages':pages,'total':total,
            'period':{'date_from':date_from,'date_to':date_to},'callback_window_hours':24,
            'sync_error':getset(s,'beeline_missed_sync_error') if self.dependencies.telephony_provider(s)=='beeline' else ''}

    def call_get(self,cid:int,u=None,s:Session=None):
        require_section(u,'calls')
        c=s.get(Call,cid)
        if not c: raise HTTPException(404)
        ensure_call_access(s,u,c)
        op=s.get(Operator,c.operator_id) if c.operator_id else None
        can_view_reports=u.role!='analyst' or user_permissions(u)['sections'].get('reports',False)
        rrows=s.execute(select(Report,ReportCall).join(ReportCall,Report.id==ReportCall.report_id).where(ReportCall.call_id==cid)).all() if can_view_reports else []
        scripts=s.execute(select(Script,ScriptScore).join(ScriptScore,Script.id==ScriptScore.script_id).where(ScriptScore.call_id==cid)).all()
        return {'id':c.id,'phone':display_phone(c.phone),'direction':c.direction,'operator':op.name if op else '—','operator_id':c.operator_id,'started_at':msk_iso(c.started_at),'duration':c.duration,'transcript':c.transcript,'segments':json.loads(c.segments_json or '[]'),'summary':c.summary,'key_facts':c.key_facts,'risks':c.risks,'next_step':c.next_step,'topic':normalize_topic(c.topic),'sentiment':c.sentiment,'emotion_score':c.emotion_score,'emotion_label':c.emotion_label,'emotion_note':c.emotion_note,'conversion_success':c.conversion_success,'upsell_offered':c.upsell_offered,'upsell_success':c.upsell_success,'conversion_note':c.conversion_note,'upsell_note':c.upsell_note,'upsell_evidence':c.upsell_evidence,'upsell_initiator':c.upsell_initiator,'target':c.target,'non_target_reason':c.non_target_reason,'complete_conversation':c.complete_conversation,'quality_eligible':c.quality_eligible,'laarc':json.loads(c.laarc_json or '{}'),'custom_score':c.custom_score,'custom_details':self.dependencies.normalize_criterion_details(json.loads(c.custom_details_json or '[]'),s.scalars(select(Criterion)).all()),'admin_note':c.admin_note,'favorite':c.favorite,'folder_id':c.folder_id,'audio_url':f'/api/calls/{c.id}/audio' if (c.audio_path or c.recording_id) and user_permissions(u)['listen_audio'] else '','reports':[{'id':r.id,'name':r.name,'reason':rc.reason} for r,rc in rrows],'scripts':[{'id':x.id,'name':x.name,'score':sc.score,'conversion_success':sc.conversion_success,'details':json.loads(sc.details_json or '[]')} for x,sc in scripts],'analysis_version':c.analysis_version,'analysis_progress':c.analysis_progress,'analysis_stage':c.analysis_stage,'laarc_enabled':getset(s,'laarc_enabled','1')!='0'}

    async def audio(self,cid:int,u=None,s:Session=None):
        require_section(u,'calls')
        if not user_permissions(u)['listen_audio']: raise HTTPException(403,'Прослушивание записей отключено')
        c=s.get(Call,cid)
        if not c: raise HTTPException(404)
        ensure_call_access(s,u,c)
        if c.audio_path and Path(c.audio_path).exists(): return FileResponse(c.audio_path,media_type='audio/mpeg')
        if c.recording_id:
            try: path=await self.dependencies.download_telephony_recording(s,c)
            except beeline.BeelineError as exc: raise HTTPException(502,str(exc)) from None
            if path:
                c.audio_path=path; c.audio_size_bytes=_call_audio_bytes(c); s.commit(); return FileResponse(path,media_type='audio/mpeg')
        raise HTTPException(404,'Запись недоступна в телефонии')

    def call_patch(self,cid:int,p:dict,u=None,s:Session=None):
        c=s.get(Call,cid)
        if not c: raise HTTPException(404)
        ensure_call_access(s,u,c)
        if u.role=='analyst' and any(k in p for k in ('favorite','folder_id')):
            permissions=user_permissions(u)
            if not permissions['sections'].get('favorites',False) or not permissions['manage_favorites']:
                raise HTTPException(403,'Изменение избранного отключено')
        for k in ['admin_note','favorite','folder_id']:
            if k in p: setattr(c,k,p[k])
        if 'folder_id' in p and p.get('folder_id') is not None: c.favorite=True
        if 'report_ids' in p:
            require_section(u,'reports')
            s.query(ReportCall).filter(ReportCall.call_id==cid).delete()
            for rid in p['report_ids']: s.add(ReportCall(report_id=int(rid),call_id=cid,reason='Назначено администратором'))
        self.dependencies.index_call(s,c)
        s.commit(); return {'ok':True}

    async def reanalyze(self,cid:int,u=None,s:Session=None):
        c=s.get(Call,cid)
        if not c: raise HTTPException(404,'Звонок не найден')
        job=s.scalar(select(AnalysisJob).where(AnalysisJob.call_id==cid))
        if job and job.status=='processing':
            job.priority=100; s.commit(); return {'ok':True,'already_running':True,'progress':c.analysis_progress,'stage':c.analysis_stage}
        if not c.transcript and not c.audio_path and not c.recording_id:
            raise HTTPException(400,'Нет ни транскрипта, ни аудио/recording_id для повторного анализа')
        self.dependencies.enqueue_analysis(s,c,priority=100,manual=True)
        return {'ok':True,'started':True,'progress':3,'stage':'В приоритетной очереди'}

    def analysis_status(self,cid:int,u=None,s:Session=None):
        c=s.get(Call,cid)
        if not c: raise HTTPException(404)
        ensure_call_access(s,u,c)
        return {'status':c.status,'progress':c.analysis_progress or 0,'stage':c.analysis_stage or ''}

    async def import_call(self,audio:UploadFile,phone:str='',direction:str='incoming',operator_id:int=0,u=None,s:Session=None):
        allowed,q=self.dependencies.quota_allows(s,0)
        if not allowed: raise HTTPException(429,self.dependencies.quota_block_message(q))
        ext='manual-'+uuid.uuid4().hex; path=self.upload_dir/f'{ext}{Path(audio.filename or ".mp3").suffix or ".mp3"}'
        with path.open('wb') as f: shutil.copyfileobj(audio.file,f)
        duration=self.dependencies.probe_audio_duration(path); allowed,q=self.dependencies.quota_allows(s,duration)
        if not allowed: path.unlink(missing_ok=True); raise HTTPException(429,self.dependencies.quota_block_message(q))
        c=Call(external_id=ext,phone=phone,direction=direction,operator_id=operator_id or None,audio_path=str(path),audio_size_bytes=path.stat().st_size,duration=duration,status='queued'); s.add(c); s.flush()
        try: self.dependencies.reserve_transcription_usage(s,c); s.commit()
        except self.dependencies.transcription_funds_error as exc:
            s.rollback(); path.unlink(missing_ok=True); raise HTTPException(429,self.dependencies.quota_block_message(exc.quota))
        s.refresh(c); self.dependencies.enqueue_analysis(s,c,priority=100,manual=True)
        return {'ok':True,'id':c.id}

    def folders(self,u=None,s:Session=None):
        require_section(u,'favorites')
        rows=s.scalars(select(Folder).order_by(Folder.parent_id,Folder.name)).all()
        allowed=user_operator_ids(u)
        return [{'id':x.id,'name':x.name,'parent_id':x.parent_id,'count':s.scalar(select(func.count(Call.id)).where(Call.folder_id==x.id,*(([Call.operator_id.in_(allowed)]) if allowed else []))) or 0} for x in rows]

    def folder_add(self,p:dict,u=None,s:Session=None):
        name=(p.get('name') or '').strip()
        if not name: raise HTTPException(422,'Укажите название папки')
        x=Folder(name=name,parent_id=p.get('parent_id') or None); s.add(x); s.commit(); return {'id':x.id}

    def folder_delete(self,fid:int,u=None,s:Session=None):
        x=s.get(Folder,fid)
        if not x: raise HTTPException(404,'Папка не найдена')
        child_ids=[r.id for r in s.scalars(select(Folder).where(Folder.parent_id==fid)).all()]
        if child_ids: raise HTTPException(400,'Сначала удалите вложенные папки')
        s.query(Call).filter(Call.folder_id==fid).update({'folder_id':None,'favorite':False})
        s.delete(x); s.commit(); return {'ok':True}

    def client_detail(self,phone:str,group_id:int=0,u=None,s:Session=None):
        require_section(u,'calls')
        normalized=clean_phone(phone)
        if not normalized: raise HTTPException(404,'Номер не определён')
        phone_variants={normalized}
        if len(normalized)==11 and normalized.startswith('7'): phone_variants.add('8'+normalized[1:])
        stmt=apply_user_call_filter(self.queries.apply_group_filter(select(Call),s,group_id),u).order_by(Call.started_at.desc())
        if self.database_url.startswith('postgresql'):
            stmt=stmt.where(func.regexp_replace(Call.phone,r'\D','','g').in_(phone_variants))
            rows=s.scalars(stmt).all()
        else:
            rows=[c for c in s.scalars(stmt).all() if clean_phone(c.phone)==normalized]
        notes=s.scalars(select(ClientNote).where(ClientNote.phone.in_(phone_variants)).order_by(ClientNote.created_at.desc())).all()
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        return {'phone':normalized,'calls':[{'id':c.id,'started_at':msk_iso(c.started_at),'direction':c.direction,'operator':ops.get(c.operator_id,'—'),'operator_id':c.operator_id,'topic':normalize_topic(c.topic),'summary':c.summary,'duration':c.duration,'custom_score':c.custom_score,'target':c.target,'quality_eligible':c.quality_eligible,'conversion_success':c.conversion_success,'emotion_score':c.emotion_score,'status':c.status,'analysis_progress':c.analysis_progress,'analysis_version':c.analysis_version} for c in rows],'notes':[{'id':n.id,'note':n.note,'created_at':msk_iso(n.created_at)} for n in notes]}

    def client_note_add(self,phone:str,p:dict,u=None,s:Session=None):
        normalized=clean_phone(phone); note=(p.get('note') or '').strip()
        if not normalized or not note: raise HTTPException(422,'Укажите номер и текст заметки')
        n=ClientNote(phone=normalized,note=note,user_id=u.id); s.add(n); s.commit(); return {'id':n.id}

    def client_note_delete(self,phone:str,nid:int,u=None,s:Session=None):
        n=s.get(ClientNote,nid)
        if not n: raise HTTPException(404)
        s.delete(n); s.commit(); return {'ok':True}
