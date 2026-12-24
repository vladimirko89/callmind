"""Call search reads and scope filters; no commits or provider calls."""
from sqlalchemy import select
from app.modules.calls.models import Call
from app.modules.calls.queries import analysis_ready
from app.modules.operators.models import Operator
from app.modules.operators.policy import apply_group_filter
from app.modules.identity.access import apply_user_call_filter


def _scoped(stmt,s,u,group_id,direction,operator):
    stmt=apply_user_call_filter(apply_group_filter(stmt,s,group_id),u)
    if direction: stmt=stmt.where(Call.direction==direction)
    if operator: stmt=stmt.where(Call.operator_id==operator)
    return stmt


def keyword_matches(s,ids,*,u,group_id,direction,operator):
    stmt=_scoped(select(Call).where(Call.id.in_(ids)),s,u,group_id,direction,operator)
    return {c.id:c for c in s.scalars(stmt).all()}


def candidates(s,plan,*,u,group_id,direction,operator,since,until):
    stmt=_scoped(select(Call),s,u,group_id,direction,operator).order_by(Call.started_at.desc())
    if since: stmt=stmt.where(Call.started_at>=since)
    if until: stmt=stmt.where(Call.started_at<=until)
    if plan.get('sentiment')=='negative': stmt=stmt.where(analysis_ready(),(Call.sentiment=='negative')|(Call.emotion_score<0))
    for fld in ['conversion_success','target','quality_eligible']:
        if plan.get(fld) is not None: stmt=stmt.where(getattr(Call,fld)==bool(plan[fld]),Call.analysis_version>=2)
    return s.scalars(stmt.limit(500)).all()


def operator_names(s):
    return {o.id:o.name for o in s.scalars(select(Operator)).all()}


def previous_period(s,prev_from,prev_to,plan):
    stmt=select(Call).where(Call.started_at>=prev_from,Call.started_at<prev_to)
    if plan.get('sentiment')=='negative': stmt=stmt.where(analysis_ready(),(Call.sentiment=='negative')|(Call.emotion_score<0))
    return s.scalars(stmt).all()
