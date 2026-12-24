"""Export application service: queries, job lifecycle and workbook generation."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select, func, and_, case
from sqlalchemy.orm import Session
from app import conversion_chain
from app.core.config import DATABASE_URL, EXPORTS
from app.core.database import SessionLocal
from app.modules.calls.models import Call
from app.modules.identity.models import User
from app.modules.operators.models import Operator, MangoGroup
from app.modules.reports.models import Report, ReportCall, HistoricalReportOrder
from app.modules.criteria.models import Criterion
from app.modules.identity.access import require_section
from app.modules.identity.activity import add_activity
from app.modules.settings.service import public_base_url
from .dependencies import ExportQueries
from .reads import ExportReadQueries, _as_int, _as_float
from .models import ExportJob
from .workbook import build_export_workbook

EXPORT_SOURCE_SECTIONS={'calls':'calls','conversion':'conversion','reports':'reports','custom_report':'reports'}
EXPORT_SOURCE_TITLES={'calls':'Звонки','conversion':'Конверсия','reports':'Отчёты','custom_report':'Пользовательский отчёт'}
EXPORT_LARGE_LIMIT=30000



class ExportService(ExportReadQueries):
    def __init__(self, queries: ExportQueries, *, session_factory=SessionLocal,
                 export_dir=EXPORTS, database_url=DATABASE_URL):
        self.queries = queries
        self.session_factory = session_factory
        self.export_dir = Path(export_dir)
        self.database_url = database_url




    def _export_call_rows(self,s:Session,ids_query,source_type:str,report_id:int,row_count:int,job_id:int):
        reasons={}
        if source_type=='custom_report':
            reasons=dict(s.execute(select(ReportCall.call_id,ReportCall.reason).where(ReportCall.report_id==report_id,ReportCall.call_id.in_(ids_query))).all())
        stmt=select(Call.id,Call.started_at,Call.direction,Call.phone,Call.duration,Call.topic,Call.status,Call.custom_score,
            Call.target,Call.non_target_reason,Call.conversion_success,Call.emotion_score,Call.emotion_label,Call.upsell_offered,
            Call.upsell_success,Call.sale_amount,Call.quality_eligible,Call.analysis_progress,Call.analysis_version,Operator.name
        ).outerjoin(Operator,Operator.id==Call.operator_id).where(Call.id.in_(ids_query)).order_by(Call.started_at.desc()).execution_options(yield_per=1000)
        status_labels={'processed':'Обработан','no_speech':'Речь не распознана','operator_disabled':'Не учитывается','error':'Ошибка','queued':'В обработке','processing':'В обработке','reanalyzing':'В обработке'}
        emotion_labels={'negative':'Негативная','neutral':'Нейтральная','positive':'Позитивная'}
        base_url=public_base_url(s)
        for index,row in enumerate(s.execute(stmt),start=1):
            cid,started,direction,phone,duration,topic,status,score,target,reason,conversion,emotion_score,emotion_label,upsell_offered,upsell_success,sale_amount,eligible,progress,version,operator=row
            ready=status=='processed' and progress==100 and version>=2
            emotion='Негативная' if ready and emotion_score<0 else ('Позитивная' if ready and emotion_score>0 else ('Нейтральная' if ready else ''))
            if emotion_label in emotion_labels and ready: emotion=emotion_labels[emotion_label]
            yield {'id':cid,'link':f'{base_url}/app/calls/{cid}','started_at':started+timedelta(hours=3) if started else None,
                'direction':'Входящий' if direction=='incoming' else 'Исходящий','phone':self.queries.display_phone(phone),'operator':operator or '—',
                'duration':duration or 0,'topic':self.queries.normalize_topic(topic),'status':status_labels.get(status,status),
                'score':round(float(score or 0),2) if ready and eligible else None,'target':target if ready else None,
                'non_target_reason':reason if ready and not target else '','conversion':conversion if ready else None,'emotion':emotion,
                'upsell_offered':upsell_offered if ready else None,'upsell_success':upsell_success if ready else None,
                'sale_amount':round(float(sale_amount or 0),2) if ready else None,'report_reason':reasons.get(cid,'')}
            if index%1000==0: self._set_export_progress(job_id,min(88,18+int(index/max(row_count,1)*70)),'Формируем строки Excel')


    def _set_export_progress(self,job_id:int,progress:int,stage:str,status:str='processing'):
        s=self.session_factory()
        try:
            job=s.get(ExportJob,job_id)
            if job and job.status not in ('ready','failed'):
                job.status=status; job.progress=max(0,min(progress,100)); job.stage=stage[:180]; s.commit()
        finally: s.close()

    def _run_export_job(self,job_id:int):
        s=self.session_factory()
        try:
            job=s.get(ExportJob,job_id); user=s.get(User,job.user_id) if job else None
            if not job or not user: raise RuntimeError('Пользователь выгрузки не найден')
            filters=json.loads(job.filters_json or '{}'); options=json.loads(job.options_json or '{}')
            stmt=self._export_query(s,user,job.source_type,filters,job.report_id or 0,job.cutoff_call_id)
            ids=stmt.with_only_columns(Call.id).order_by(None)
            self._set_export_progress(job.id,8,'Собираем показатели')
            metrics=self._export_metrics(s,ids)
            filter_labels=self._export_filter_labels(s,filters)
            title=EXPORT_SOURCE_TITLES[job.source_type]
            subtitle='Выгрузка CallMind'
            report_rows=None; operator_rows=None; appeal_rows=None; appeal_operator_rows=None
            if job.source_type=='custom_report':
                report=s.get(Report,job.report_id); title=report.name if report else title; subtitle='Пользовательский отчёт CallMind'
            elif job.source_type=='conversion':
                subtitle='Конверсия · '+{'incoming':'входящие звонки','outgoing':'исходящие звонки'}.get(str(filters.get('direction') or ''),'все звонки')
                ready=and_(Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2)
                counted=lambda condition:func.coalesce(func.sum(case((condition,1),else_=0)),0)
                rows=s.execute(select(Operator.name,func.count(Call.id),counted(and_(ready,Call.target==True)),counted(and_(ready,Call.target==True,Call.conversion_success==True)),
                    counted(and_(ready,Call.upsell_offered==True)),counted(and_(ready,Call.upsell_success==True)),func.coalesce(func.sum(case((ready,Call.sale_amount),else_=0)),0))
                    .join(Call,Call.operator_id==Operator.id).where(Call.id.in_(ids)).group_by(Operator.id,Operator.name).order_by(Operator.name)).all()
                operator_rows=[{'operator':r[0],'total_calls':r[1],'target_calls':r[2],'converted_calls':r[3],'conversion_rate':round(r[3]/max(r[2],1)*100,1),'upsell_offered':r[4],'upsell_success':r[5],'sale_amount':round(float(r[6] or 0),2)} for r in rows]
                appeal_filters={**filters,'date_from':self.queries.default_analytics_period(str(filters.get('date_from') or ''),str(filters.get('date_to') or ''))[0],'date_to':self.queries.default_analytics_period(str(filters.get('date_from') or ''),str(filters.get('date_to') or ''))[1]}
                appeal_data=self.queries.appeal_response(s,user,appeal_filters,cutoff_call_id=job.cutoff_call_id)
                appeal_rows=appeal_data['items']; appeal_operator_rows=appeal_data['operators']; at=appeal_data['totals']
                metrics=[('Конверсия обращений, %',at['appeal_conversion_rate']),('Обращений',at['total_appeals']),
                    ('Завершённых обращений',at['closed_appeals']),('Успешных обращений',at['converted_appeals']),
                    ('Обращений в работе',at['pending_appeals']),('Без доступного контекста',at['incomplete_appeals'])]+metrics
                filter_labels += ['Обращения: фильтры по первому звонку; в проценте только завершённые. Успех принадлежит завершающему звонку.', 'Время расчёта обращений (UTC): '+appeal_data['as_of'].isoformat()]
            elif job.source_type=='reports':
                subtitle='Сводная аналитика раздела «Отчёты»'
                reports=s.scalars(select(Report).where(Report.system==False).order_by(Report.name)).all()
                counts=dict(s.execute(select(ReportCall.report_id,func.count(ReportCall.id)).where(ReportCall.call_id.in_(ids)).group_by(ReportCall.report_id)).all())
                report_rows=[{'name':r.name,'description':r.description,'count':counts.get(r.id,0),'pct':round(counts.get(r.id,0)/max(job.row_count,1)*100,1)} for r in reports]
            self._set_export_progress(job.id,15,'Создаём книгу Excel')
            stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
            file_name=f'callmind-{job.source_type}-{stamp}-{job.id}.xlsx'
            path=self.export_dir/file_name
            build_export_workbook(path,title=title,subtitle=subtitle,filters=filter_labels,metrics=metrics,
                call_rows=self._export_call_rows(s,ids,job.source_type,job.report_id or 0,job.row_count,job.id),operator_rows=operator_rows,
                report_rows=report_rows,appeal_rows=appeal_rows,appeal_operator_rows=appeal_operator_rows,criteria_rows=self._export_criteria_rows(s,ids) if options.get('include_criteria') else None)
            job=s.get(ExportJob,job.id); job.status='ready'; job.progress=100; job.stage='Файл готов'; job.file_path=str(path); job.file_name=file_name
            job.file_size=path.stat().st_size; job.finished_at=datetime.utcnow(); job.expires_at=datetime.utcnow()+timedelta(hours=24); s.commit()
        except Exception as exc:
            s.rollback(); job=s.get(ExportJob,job_id)
            if job: job.status='failed'; job.progress=0; job.stage='Не удалось сформировать файл'; job.error=str(exc)[:1000]; job.finished_at=datetime.utcnow(); s.commit()
            print('Export job error:',job_id,type(exc).__name__,str(exc)[:300])
        finally: s.close()

    def _cleanup_expired_exports(self):
        s=self.session_factory()
        try:
            rows=s.scalars(select(ExportJob).where(ExportJob.expires_at<datetime.utcnow())).all()
            for job in rows:
                if job.file_path:
                    try: Path(job.file_path).unlink(missing_ok=True)
                    except Exception: pass
                s.delete(job)
            s.commit()
        finally: s.close()

    def _export_job_json(self,job:ExportJob):
        return {'id':job.id,'source_type':job.source_type,'report_id':job.report_id,'title':EXPORT_SOURCE_TITLES.get(job.source_type,'Выгрузка'),
            'status':job.status,'progress':job.progress,'stage':job.stage,'row_count':job.row_count,'file_name':job.file_name,
            'file_size':job.file_size,'error':job.error if job.status=='failed' else '',
            'created_at':job.created_at.isoformat()+'Z','finished_at':job.finished_at.isoformat()+'Z' if job.finished_at else None,
            'expires_at':job.expires_at.isoformat()+'Z','download_url':f'/api/exports/{job.id}/download' if job.status=='ready' else ''}

    def _require_export_access(self,u:User):
        if u.role=='analyst': raise HTTPException(403,'Выгрузки недоступны для роли «Аналитик»')

    def _validate_export_request(self,p:dict,u:User):
        self._require_export_access(u)
        source_type=str(p.get('source_type') or '')
        if source_type not in EXPORT_SOURCE_SECTIONS: raise HTTPException(422,'Неизвестный тип выгрузки')
        require_section(u,EXPORT_SOURCE_SECTIONS[source_type])
        report_id=_as_int(p.get('report_id'))
        if source_type=='custom_report' and not report_id: raise HTTPException(422,'Не выбран пользовательский отчёт')
        return source_type,report_id

    def export_preview(self,p:dict,group_id:int=0,u:User=None,s:Session=None):
        source_type,report_id=self._validate_export_request(p,u); filters=dict(p.get('filters') or {})
        if group_id: filters['group_id']=group_id
        cutoff=s.scalar(select(func.max(Call.id))) or 0
        stmt=self._export_query(s,u,source_type,filters,report_id,cutoff)
        count=s.scalar(select(func.count()).select_from(stmt.with_only_columns(Call.id).order_by(None).subquery())) or 0
        title=EXPORT_SOURCE_TITLES[source_type]
        if source_type=='custom_report':
            report=s.get(Report,report_id)
            if not report or report.system: raise HTTPException(404,'Отчёт не найден')
            title=report.name
        return {'source_type':source_type,'title':title,'row_count':count,'large':count>EXPORT_LARGE_LIMIT,'large_limit':EXPORT_LARGE_LIMIT,'filters':self._export_filter_labels(s,filters)}

    def export_create(self,request:Request,p:dict,group_id:int=0,u:User=None,s:Session=None):
        source_type,report_id=self._validate_export_request(p,u); filters=dict(p.get('filters') or {}); options=dict(p.get('options') or {})
        if group_id: filters['group_id']=group_id
        cutoff=s.scalar(select(func.max(Call.id))) or 0
        stmt=self._export_query(s,u,source_type,filters,report_id,cutoff)
        count=s.scalar(select(func.count()).select_from(stmt.with_only_columns(Call.id).order_by(None).subquery())) or 0
        if count>EXPORT_LARGE_LIMIT and not p.get('confirmed_large'):
            raise HTTPException(409,detail={'code':'large_export_confirmation','row_count':count,'limit':EXPORT_LARGE_LIMIT})
        filters_json=json.dumps(filters,ensure_ascii=False,sort_keys=True); options_json=json.dumps({'include_criteria':bool(options.get('include_criteria'))},sort_keys=True)
        existing=s.scalar(select(ExportJob).where(ExportJob.user_id==u.id,ExportJob.source_type==source_type,ExportJob.report_id==(report_id or None),
            ExportJob.filters_json==filters_json,ExportJob.options_json==options_json,ExportJob.status.in_(['queued','processing'])).order_by(ExportJob.id.desc()))
        if existing: return self._export_job_json(existing)
        job=ExportJob(user_id=u.id,source_type=source_type,report_id=report_id or None,status='queued',progress=0,stage='В очереди',
            filters_json=filters_json,options_json=options_json,row_count=count,cutoff_call_id=cutoff,expires_at=datetime.utcnow()+timedelta(hours=24))
        s.add(job); s.commit(); s.refresh(job)
        add_activity(s,u,'create_export',request,EXPORT_SOURCE_SECTIONS[source_type],'export',job.id,request.url.path)
        return self._export_job_json(job)

    def export_recent(self,u:User=None,s:Session=None):
        self._require_export_access(u)
        rows=s.scalars(select(ExportJob).where(ExportJob.user_id==u.id,ExportJob.expires_at>=datetime.utcnow()).order_by(ExportJob.id.desc()).limit(20)).all()
        return [self._export_job_json(x) for x in rows]

    def export_status(self,job_id:int,u:User=None,s:Session=None):
        self._require_export_access(u)
        job=s.get(ExportJob,job_id)
        if not job or job.user_id!=u.id: raise HTTPException(404,'Выгрузка не найдена')
        return self._export_job_json(job)

    def export_download(self,job_id:int,request:Request,u:User=None,s:Session=None):
        self._require_export_access(u)
        job=s.get(ExportJob,job_id)
        if not job or job.user_id!=u.id: raise HTTPException(404,'Выгрузка не найдена')
        if job.expires_at<datetime.utcnow(): raise HTTPException(410,'Срок хранения файла истёк')
        if job.status!='ready' or not job.file_path or not Path(job.file_path).is_file(): raise HTTPException(409,'Файл ещё не готов')
        add_activity(s,u,'download_export',request,EXPORT_SOURCE_SECTIONS.get(job.source_type,''),'export',job.id,request.url.path)
        return FileResponse(job.file_path,filename=job.file_name,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
