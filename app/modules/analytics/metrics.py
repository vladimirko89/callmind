"""Existing aggregation formulas and the default reporting period."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func, case, and_
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.tasks.models import Task
from app.modules.notifications.models import Notification
from app.modules.calls.queries import normalize_topic

def default_analytics_period(date_from='',date_to=''):
    if date_from or date_to: return date_from,date_to
    today=datetime.now(timezone(timedelta(hours=3))).date()
    return (today-timedelta(days=29)).isoformat(),today.isoformat()

def _pct(n,d): return round((n/max(d,1))*100,1)

def _chart_metrics(s:Session,stmt):
    ready=and_(Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2)
    view=stmt.with_only_columns(Call.id,Call.direction,Call.target,Call.conversion_success,Call.upsell_offered,Call.upsell_success,Call.quality_eligible,Call.custom_score,Call.emotion_score,Call.duration,Call.status,ready.label('ready')).subquery();v=view.c
    counted=lambda cond:func.coalesce(func.sum(case((cond,1),else_=0)),0)
    row=s.execute(select(func.count().label('calls'),counted(v.direction=='incoming').label('incoming'),counted(v.direction=='outgoing').label('outgoing'),counted(v.ready).label('processed'),counted(and_(v.ready,v.target==True)).label('target'),counted(and_(v.ready,v.target==False)).label('non_target'),counted(and_(v.ready,v.target==True,v.conversion_success==True)).label('converted'),counted(and_(v.ready,v.upsell_offered==True)).label('upsell_offered'),counted(and_(v.ready,v.upsell_success==True)).label('upsell_success'),counted(and_(v.ready,v.emotion_score<0)).label('negative'),counted(and_(v.ready,v.emotion_score==0)).label('neutral'),counted(and_(v.ready,v.emotion_score>0)).label('positive'),counted(v.status=='no_speech').label('no_speech'),func.coalesce(func.sum(v.duration),0).label('duration'),func.coalesce(func.avg(case((v.quality_eligible==True,v.custom_score),else_=None)),0).label('quality')).select_from(view)).mappings().one()
    out=dict(row); out['quality']=round(float(out['quality'] or 0),1); out['conversion_rate']=round(out['converted']/max(out['target'],1)*100,1); out['negative_rate']=round(out['negative']/max(out['processed'],1)*100,1); out['upsell_rate']=round(out['upsell_success']/max(out['upsell_offered'],1)*100,1); return out

def _report_analytics(s:Session, call_ids=None):
    call_stmt=select(Call.id,Call.topic,Call.emotion_score,Call.conversion_success,Call.target,Call.direction)
    if call_ids is not None: call_stmt=call_stmt.where(Call.id.in_(call_ids))
    view=call_stmt.subquery(); v=view.c
    counted=lambda condition:func.coalesce(func.sum(case((condition,1),else_=0)),0)
    total,neg,neutral,pos,conv,target,incoming=s.execute(select(func.count(),counted(v.emotion_score<0),counted(v.emotion_score==0),counted(v.emotion_score>0),counted(v.conversion_success),counted(v.target),counted(v.direction=='incoming')).select_from(view)).one()
    topics={}
    for topic_value,cnt in s.execute(select(v.topic,func.count()).group_by(v.topic)):
        name=normalize_topic(topic_value); topics[name]=topics.get(name,0)+cnt
    ids_query=select(v.id)
    task_rows=s.execute(select(Task.status,func.count()).where(Task.call_id.in_(ids_query)).group_by(Task.status)).all()
    task_status=dict(task_rows); task_total=sum(task_status.values())
    notif_total,notif_read=s.execute(select(func.count(),counted(Notification.read==True)).where(Notification.call_id.in_(ids_query),Notification.trigger_id.is_not(None))).one()
    return {'total_calls':total,'topics':[{'name':k,'count':v,'pct':_pct(v,total)} for k,v in sorted(topics.items(),key=lambda x:-x[1])],
            'tasks':{'total':task_total,'pct_of_calls':_pct(task_total,total),'statuses':[{'name':k,'count':v,'pct':_pct(v,task_total)} for k,v in sorted(task_status.items(),key=lambda x:-x[1])]},
            'notifications':{'total':notif_total,'pct_of_calls':_pct(notif_total,total),'read':notif_read,'unread':notif_total-notif_read},
            'conversion':{'count':conv,'pct':_pct(conv,total)},'target':{'count':target,'pct':_pct(target,total)},
            'emotion':[{'name':'Негативные','count':neg,'pct':_pct(neg,total)},{'name':'Нейтральные','count':neutral,'pct':_pct(neutral,total)},{'name':'Позитивные','count':pos,'pct':_pct(pos,total)}],
            'direction':[{'name':'Входящие','count':incoming,'pct':_pct(incoming,total)},{'name':'Исходящие','count':total-incoming,'pct':_pct(total-incoming,total)}]}
