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
from .views import CallViews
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

class CallService(CallViews):
    def __init__(self, queries: CallQueries, dependencies: CallDependencies, *, upload_dir=UPLOADS, database_url=DATABASE_URL):
        self.queries = queries
        self.dependencies = dependencies
        self.upload_dir = Path(upload_dir)
        self.database_url = database_url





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
            collections=select(Report.id).where(Report.kind!='distribution')
            allowed=set(s.scalars(collections))
            s.query(ReportCall).filter(ReportCall.call_id==cid,ReportCall.report_id.in_(collections)).delete(synchronize_session=False)
            for rid in set(int(x) for x in p['report_ids']):
                if rid in allowed:s.add(ReportCall(report_id=rid,call_id=cid,reason='Назначено администратором'))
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


    def client_note_add(self,phone:str,p:dict,u=None,s:Session=None):
        normalized=clean_phone(phone); note=(p.get('note') or '').strip()
        if not normalized or not note: raise HTTPException(422,'Укажите номер и текст заметки')
        n=ClientNote(phone=normalized,note=note,user_id=u.id); s.add(n); s.commit(); return {'id':n.id}

    def client_note_delete(self,phone:str,nid:int,u=None,s:Session=None):
        n=s.get(ClientNote,nid)
        if not n: raise HTTPException(404)
        s.delete(n); s.commit(); return {'ok':True}
