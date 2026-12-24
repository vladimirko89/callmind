"""Stored research progress, categories, summaries and filter snapshots."""
import json
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.values import msk_iso
from app.modules.operators.models import Operator
from .models import ResearchReport, ResearchReportCall

def _research_categories(report:ResearchReport):
    try: rows=json.loads(report.categories_json or '[]')
    except json.JSONDecodeError: rows=[]
    return rows if isinstance(rows,list) else []

def _research_summary(report:ResearchReport):
    try: value=json.loads(report.summary_json or '{}')
    except json.JSONDecodeError: value={}
    return value if isinstance(value,dict) else {}

def research_report_payload(report:ResearchReport):
    total=max(0,int(report.eligible_call_count or 0)); done=max(0,int(report.processed_count or 0)); failed=max(0,int(report.failed_count or 0))
    terminal=report.status in ('ready','ready_partial','failed','cancelled')
    progress=100 if terminal else round((done+failed)/max(total,1)*100)
    return {'id':report.id,'pipeline_version':report.pipeline_version,'name':report.name,'question':report.question,'status':report.status,'stage':report.stage,
            'progress':progress,'date_from':report.date_from.isoformat(),'date_to':report.date_to.isoformat(),
            'eligible_call_count':total,'processed_count':done,'relevant_count':int(report.relevant_count or 0),'failed_count':failed,
            'discovery_sample_size':int(report.discovery_sample_size or 0),'categories':_research_categories(report),'summary':_research_summary(report),
            'created_by_name':report.created_by_name,'created_at':msk_iso(report.created_at),'updated_at':msk_iso(report.updated_at),
            'started_at':msk_iso(report.started_at),'finished_at':msk_iso(report.finished_at),
            'error':('Не удалось завершить один из этапов. Можно повторить обработку.' if report.error else '')}

def research_filter_payload(s:Session,report:ResearchReport):
    try: value=json.loads(report.filters_json or '{}')
    except json.JSONDecodeError: value={}
    filters=value if isinstance(value,dict) else {}
    try: operator_ids=sorted(set(int(x) for x in (filters.get('operator_ids') or []) if int(x)>0))
    except (TypeError,ValueError): operator_ids=[]
    names=[str(x).strip() for x in (filters.get('operator_names') or []) if str(x).strip()]
    if operator_ids and len(names)!=len(operator_ids):
        current={int(row.id):str(row.name or '').strip() for row in s.scalars(select(Operator).where(Operator.id.in_(operator_ids))).all()}
        snapshots={int(oid):str(name or '').strip() for oid,name in s.execute(select(
            ResearchReportCall.operator_id,ResearchReportCall.operator_name
        ).where(ResearchReportCall.research_report_id==report.id,ResearchReportCall.operator_id.in_(operator_ids)).distinct()).all() if oid}
        names=[current.get(oid) or snapshots.get(oid) or f'Оператор #{oid}' for oid in operator_ids]
    direction=str(filters.get('direction') or '')
    return {'date_from':report.date_from.isoformat(),'date_to':report.date_to.isoformat(),
            'direction':direction,'direction_label':{'incoming':'Входящие','outgoing':'Исходящие'}.get(direction,'Все звонки'),
            'group_id':int(filters.get('group_id') or 0),'operator_ids':operator_ids,'operator_names':names,
            'all_operators':not operator_ids,**{key:filters.get(key,'') for key in ('target','conversion','emotion','upsell_offered','upsell_success','min_duration','max_duration','topic','q')}}
