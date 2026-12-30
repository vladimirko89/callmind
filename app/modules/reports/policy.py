"""Report availability, capacity and source cohorts."""
from datetime import datetime
from fastapi import HTTPException
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.settings.service import getset, feature_enabled
from app.modules.calls.queries import analysis_ready
from .models import Report
from .constants import REPORT_HISTORY_LIMIT, REPORTS_LIMIT_DEFAULT, REPORTS_LIMIT_MAX, REPORTS_LIMIT_LOCK_ID

def historical_reports_enabled(s:Session): return feature_enabled(s,'historical_reports_enabled')

def _validated_reports_limit(value):
    try: limit=int(str(value).strip())
    except (TypeError,ValueError): raise HTTPException(422,'Лимит отчётов должен быть целым числом')
    if not 1<=limit<=REPORTS_LIMIT_MAX:
        raise HTTPException(422,f'Лимит отчётов должен быть от 1 до {REPORTS_LIMIT_MAX}')
    return limit

def reports_limit(s:Session):
    try: return _validated_reports_limit(getset(s,'reports_limit',str(REPORTS_LIMIT_DEFAULT)))
    except HTTPException: return REPORTS_LIMIT_DEFAULT

def reports_count(s:Session):
    return int(s.scalar(select(func.count(Report.id)).where(Report.system==False,Report.kind!='distribution')) or 0)

def initial_report_calls(s:Session):
    return s.scalars(select(Call).where(Call.status=='processed',Call.transcript!='').order_by(Call.started_at.desc(),Call.id.desc()).limit(REPORT_HISTORY_LIMIT)).all()

def require_report_capacity(s:Session):
    # Serialize report creation on PostgreSQL so parallel requests cannot cross the limit.
    if s.get_bind().dialect.name=='postgresql':
        s.execute(text('SELECT pg_advisory_xact_lock(:lock_id)'),{'lock_id':REPORTS_LIMIT_LOCK_ID})
    limit=reports_limit(s); used=reports_count(s)
    if used>=limit:
        raise HTTPException(409,f'Достигнут лимит отчётов: {limit}. Удалите ненужный отчёт или увеличьте лимит в настройках.')
    return {'limit':limit,'used':used,'remaining':limit-used}

def _historical_source_stmt(from_utc:datetime,to_utc:datetime,cutoff_call_id=0):
    stmt=select(Call.id,Call.started_at,Call.duration).where(analysis_ready(),Call.duration>0,Call.started_at>=from_utc,Call.started_at<to_utc)
    if cutoff_call_id: stmt=stmt.where(Call.id<=cutoff_call_id)
    return stmt.order_by(Call.started_at,Call.id)
