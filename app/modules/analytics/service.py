"""Dashboard, chart, conversion and report endpoints with unchanged formulas."""
import time
from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException
from sqlalchemy import select, func, case, and_, text
from sqlalchemy.orm import Session
from app import conversion_chain
from app.core.database import db
from app.modules.calls.models import Call
from app.modules.operators.models import Operator, MangoGroup
from app.modules.reports.models import Report, ReportCall
from app.modules.notifications.models import Notification
from app.modules.scripts.models import Script, ScriptScore
from app.modules.identity.auth import current_user, manager
from app.modules.identity.access import require_section, user_operator_ids, apply_user_call_filter
from app.modules.settings.service import setset, require_feature
from app.modules.operators.policy import apply_group_filter, group_operator_ids, selected_operator_ids
from app.modules.operators.profiles import operator_profile_enabled, operator_profile_selected_ids
from app.modules.calls.queries import apply_basic_call_filters, normalize_topic, _chart_reason_expr
from . import appeals as conversion_appeals
from .models import DailyCallStat
from .cache import _API_CACHE, _API_CACHE_TTL, _CHARTS_CACHE, _CHARTS_CACHE_TTL
from .metrics import default_analytics_period, _pct, _chart_metrics, _report_analytics
from .queries import report_filtered_query, report_filtered_ids
from .dependencies import AnalyticsDependencies

CONVERSION_PROMPT_KEYS=['prompt_target_sales','prompt_conversion','prompt_upsell_offered','prompt_upsell_success','prompt_sale_amount']

class AnalyticsService:
    def __init__(self, dependencies: AnalyticsDependencies):
        self.dependencies = dependencies

    def dashboard(self,group_id:int=0,date_from:str='',date_to:str='',direction:str='',operator:int=0,topic:str='',target:str='',conversion:str='',upsell_offered:str='',upsell_success:str='',u=Depends(current_user),s:Session=Depends(db)):
        date_from,date_to=default_analytics_period(date_from,date_to)
        cache_key=('dashboard',u.id,group_id,date_from,date_to,direction,operator,topic,target,conversion,upsell_offered,upsell_success)
        cached=_API_CACHE.get(cache_key)
        if cached and time.monotonic()-cached[0]<_API_CACHE_TTL: return cached[1]
        call_stmt=apply_basic_call_filters(apply_user_call_filter(apply_group_filter(select(Call),s,group_id),u),date_from,date_to,direction,operator,topic,target,conversion,upsell_offered,upsell_success)
        # Dashboard aggregation must not detoast every transcript. Processing state is
        # sufficient here; a completed analysis always has its transcript persisted.
        ready_state=and_(Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2)
        view=call_stmt.with_only_columns(Call.id,Call.operator_id,Call.direction,Call.custom_score,Call.quality_eligible,Call.duration,Call.target,Call.conversion_success,Call.upsell_success,Call.emotion_score,Call.topic,ready_state.label('ready')).subquery()
        v=view.c
        counted=lambda condition:func.sum(case((condition,1),else_=0))
        total,score,eligible=s.execute(select(func.count(),func.sum(case((v.quality_eligible,v.custom_score),else_=0)),counted(v.quality_eligible)).select_from(view)).one()
        avg=(score or 0)/max(eligible or 0,1)
        allowed_ops=group_operator_ids(s,group_id) if (s.scalar(select(func.count(MangoGroup.id))) or 0) else selected_operator_ids(s)
        if user_operator_ids(u): allowed_ops &= user_operator_ids(u)
        if operator: allowed_ops={operator} if operator in allowed_ops else set()
        ops=s.scalars(select(Operator).where(Operator.id.in_(allowed_ops))).all()
        profile_operator_ids=operator_profile_selected_ids(s) if operator_profile_enabled(s) else set()
        reps=s.execute(select(Report.id,Report.name,func.count(ReportCall.id)).join(ReportCall,Report.id==ReportCall.report_id).where(ReportCall.call_id.in_(select(v.id))).group_by(Report.id)).all()
        topic_counts={}
        for topic_value,cnt in s.execute(select(v.topic,func.count()).group_by(v.topic)):
            t=normalize_topic(topic_value);topic_counts[t]=topic_counts.get(t,0)+cnt
        grouped={r.operator_id:r for r in s.execute(select(v.operator_id,func.count().label('cnt'),counted(v.quality_eligible).label('eligible'),counted(and_(v.direction.in_(['incoming','outgoing']),v.ready,v.target)).label('target_calls'),func.sum(v.duration).label('duration'),func.sum(case((v.quality_eligible,v.custom_score),else_=0)).label('score'),counted(and_(v.direction.in_(['incoming','outgoing']),v.ready,v.target,v.conversion_success)).label('conversions'),counted(v.upsell_success).label('upsells'),counted(and_(v.ready,v.emotion_score<0)).label('negatives')).group_by(v.operator_id))}
        operator_rows=[]
        for o in ops:
            r=grouped.get(o.id); cnt=r.cnt if r else 0; eligible=(r.eligible or 0) if r else 0; target_calls=(r.target_calls or 0) if r else 0
            operator_rows.append({'id':o.id,'name':o.name,'extension':o.extension,'operator_profile_enabled':o.id in profile_operator_ids,'custom_score':round((r.score or 0)/max(eligible,1),1) if r else 0.0,'count':cnt,'eligible_count':eligible,'avg_duration':round((r.duration or 0)/max(cnt,1),1) if r else 0.0,'conversion_rate':round((r.conversions or 0)/max(target_calls,1)*100,1) if r else 0.0,'upsell_rate':round((r.upsells or 0)/max(eligible,1)*100,1) if r else 0.0,'negative_rate':round((r.negatives or 0)/max(cnt,1)*100,1) if r else 0.0})
        unread=s.scalar(select(func.count(Notification.id)).where(Notification.read==False,Notification.trigger_id.is_not(None),Notification.call_id.in_(select(v.id)))) or 0
        result={'total':total,'avg':round(avg,1),'notifications':unread,'operators':operator_rows,'topics':[{'name':k,'count':v} for k,v in sorted(topic_counts.items(),key=lambda x:-x[1])],'reports':[{'id':x[0],'name':x[1],'count':x[2]} for x in reps],'period':{'date_from':date_from,'date_to':date_to}}
        _API_CACHE[cache_key]=(time.monotonic(),result); return result

    def charts(self,date_from:str='',date_to:str='',operator_ids:str='',group_id:int=0,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'charts')
        today=datetime.now(timezone(timedelta(hours=3))).date()
        try:
            start=datetime.fromisoformat(date_from).date() if date_from else today-timedelta(days=29)
            end=datetime.fromisoformat(date_to).date() if date_to else today
        except ValueError: raise HTTPException(422,'Неверный формат даты')
        if end<start: raise HTTPException(422,'Дата окончания раньше даты начала')
        if (end-start).days>366: raise HTTPException(422,'Для графиков выберите период не более 367 дней')
        selected=[]
        if operator_ids:
            try: selected=list(dict.fromkeys(int(x) for x in operator_ids.split(',') if x))
            except ValueError: raise HTTPException(422,'Неверный список операторов')
        allowed=user_operator_ids(u)
        if allowed: selected=[x for x in selected if x in allowed] if selected else sorted(allowed)
        cache_key=(u.id,start.isoformat(),end.isoformat(),tuple(selected),group_id,tuple(sorted(allowed)))
        cached=_CHARTS_CACHE.get(cache_key)
        if cached and time.monotonic()-cached[0]<_CHARTS_CACHE_TTL: return cached[1]
        def period_stmt(a,b):
            stmt=apply_user_call_filter(apply_group_filter(select(Call),s,group_id),u).where(Call.started_at>=datetime.combine(a,datetime.min.time()),Call.started_at<datetime.combine(b+timedelta(days=1),datetime.min.time()))
            return stmt.where(Call.operator_id.in_(selected)) if selected else stmt
        current=period_stmt(start,end); metrics=_chart_metrics(s,current)
        counted=lambda cond:func.coalesce(func.sum(case((cond,1),else_=0)),0)
        daily_stmt=select(DailyCallStat.day.label('day'),func.sum(DailyCallStat.calls).label('calls'),func.sum(case((DailyCallStat.direction=='incoming',DailyCallStat.calls),else_=0)).label('incoming'),func.sum(case((DailyCallStat.direction=='outgoing',DailyCallStat.calls),else_=0)).label('outgoing'),func.sum(DailyCallStat.converted).label('converted'),func.sum(DailyCallStat.target_calls).label('target'),func.sum(DailyCallStat.negative).label('negative')).where(DailyCallStat.day>=start,DailyCallStat.day<=end)
        stat_ops=selected_operator_ids(s)
        if selected: stat_ops &= set(selected)
        if allowed: stat_ops &= allowed
        if group_id:
            stat_ops &= group_operator_ids(s,group_id)
        daily_stmt=daily_stmt.where(DailyCallStat.operator_id.in_(stat_ops)) if stat_ops else daily_stmt.where(text('0=1'))
        daily_stmt=daily_stmt.group_by(DailyCallStat.day).order_by(DailyCallStat.day)
        raw_days={str(r.day):dict(r) for r in s.execute(daily_stmt).mappings()}; daily=[]
        cursor=start
        while cursor<=end:
            r=raw_days.get(cursor.isoformat(),{}); calls_n=int(r.get('calls',0) or 0); target_n=int(r.get('target',0) or 0); converted_n=int(r.get('converted',0) or 0); neg_n=int(r.get('negative',0) or 0)
            daily.append({'date':cursor.isoformat(),'calls':calls_n,'incoming':int(r.get('incoming',0) or 0),'outgoing':int(r.get('outgoing',0) or 0),'converted':converted_n,'conversion_rate':round(converted_n/max(target_n,1)*100,1),'negative':neg_n,'negative_rate':round(neg_n/max(calls_n,1)*100,1)}); cursor+=timedelta(days=1)
        dow=func.extract('isodow',Call.started_at).label('weekday'); hour=func.extract('hour',Call.started_at).label('hour')
        heat=[{'weekday':int(r.weekday),'hour':int(r.hour),'count':r.count} for r in s.execute(current.with_only_columns(dow,hour,func.count().label('count')).group_by(dow,hour)).all()]
        op_view=current.with_only_columns(Call.operator_id,Call.direction,Call.target,Call.conversion_success,Call.quality_eligible,Call.custom_score,Call.emotion_score,Call.duration).subquery();ov=op_view.c
        op_rows=s.execute(select(Operator.id,Operator.name,func.count(ov.operator_id).label('calls'),func.coalesce(func.avg(case((ov.quality_eligible==True,ov.custom_score),else_=None)),0).label('quality'),counted(and_(ov.direction=='incoming',ov.target==True)).label('target'),counted(and_(ov.direction=='incoming',ov.target==True,ov.conversion_success==True)).label('converted'),counted(ov.emotion_score<0).label('negative'),func.coalesce(func.sum(ov.duration),0).label('duration')).join(op_view,ov.operator_id==Operator.id).group_by(Operator.id,Operator.name).order_by(func.count(ov.operator_id).desc())).mappings().all()
        operators=[]
        for r in op_rows:
            x=dict(r); x.update(quality=round(float(x['quality'] or 0),1),conversion_rate=round(x['converted']/max(x['target'],1)*100,1),negative_rate=round(x['negative']/max(x['calls'],1)*100,1),avg_duration=round(x['duration']/max(x['calls'],1),1)); operators.append(x)
        topic_rows=s.execute(current.with_only_columns(Call.topic,func.count().label('count')).group_by(Call.topic).order_by(func.count().desc()).limit(15)).all(); topics=[]
        topic_map={}
        for name,n in topic_rows:
            key=normalize_topic(name); topic_map[key]=topic_map.get(key,0)+n
        topics=[{'name':k,'count':v,'pct':round(v/max(metrics['calls'],1)*100,1)} for k,v in sorted(topic_map.items(),key=lambda x:-x[1])]
        reason_expr=_chart_reason_expr().label('reason')
        reasons=[{'name':r.reason,'count':r.count,'pct':round(r.count/max(metrics['calls'],1)*100,1)} for r in s.execute(current.where((Call.target==False)|(Call.status=='no_speech')).with_only_columns(reason_expr,func.count().label('count')).group_by(reason_expr).order_by(func.count().desc())).all()]
        span=(end-start).days+1; prev_end=start-timedelta(days=1); prev_start=prev_end-timedelta(days=span-1); previous=_chart_metrics(s,period_stmt(prev_start,prev_end))
        comparison={}
        for key in ('calls','quality','conversion_rate','negative_rate','upsell_rate'):
            cur=float(metrics[key] or 0); old=float(previous[key] or 0); comparison[key]={'current':round(cur,1),'previous':round(old,1),'change_pct':round((cur-old)/abs(old)*100,1) if old else (100.0 if cur else 0.0)}
        anomalies=[]
        if comparison['conversion_rate']['change_pct']<=-15: anomalies.append({'level':'bad','title':'Снижение конверсии','text':f"Конверсия снизилась на {abs(comparison['conversion_rate']['change_pct'])}% относительно прошлого периода.",'filter':{'conversion':'false','target':'true'}})
        if comparison['negative_rate']['change_pct']>=20: anomalies.append({'level':'bad','title':'Рост негатива','text':f"Доля негативных звонков выросла на {comparison['negative_rate']['change_pct']}%.",'filter':{'emotion':'negative'}})
        if metrics['no_speech']>0: anomalies.append({'level':'warn','title':'Речь не распознана','text':f"Звонков после трёх неудачных попыток: {metrics['no_speech']}.",'filter':{'criterion':'no_speech'}})
        low_ops=[x for x in operators if x['target']>=10 and x['conversion_rate']<max(metrics['conversion_rate']*.6,5)]
        for x in low_ops[:3]: anomalies.append({'level':'warn','title':f"Низкая конверсия: {x['name']}",'text':f"{x['conversion_rate']}% при {x['target']} целевых звонках.",'filter':{'operator_ids':str(x['id']),'target':'true'}})
        if not anomalies: anomalies.append({'level':'good','title':'Критичных отклонений нет','text':'По заданным правилам заметных аномалий за период не найдено.','filter':{}})
        available_ids=group_operator_ids(s,group_id) if (s.scalar(select(func.count(MangoGroup.id))) or 0) else selected_operator_ids(s)
        if allowed: available_ids &= allowed
        available_operators=[{'id':o.id,'name':o.name} for o in s.scalars(select(Operator).where(Operator.id.in_(available_ids)).order_by(Operator.name)).all()]
        result={'period':{'date_from':start.isoformat(),'date_to':end.isoformat(),'previous_from':prev_start.isoformat(),'previous_to':prev_end.isoformat()},'metrics':metrics,'daily':daily,'heatmap':heat,'operators':operators,'available_operators':available_operators,'topics':topics,'non_target_reasons':reasons,'upsell':{'offered':metrics['upsell_offered'],'success':metrics['upsell_success'],'rate':metrics['upsell_rate']},'load':[{'id':x['id'],'name':x['name'],'calls':x['calls'],'duration':x['duration'],'avg_duration':x['avg_duration']} for x in operators],'comparison':comparison,'anomalies':anomalies}
        _CHARTS_CACHE[cache_key]=(time.monotonic(),result)
        if len(_CHARTS_CACHE)>128:
            cutoff=time.monotonic()-_CHARTS_CACHE_TTL
            for k,v in list(_CHARTS_CACHE.items()):
                if v[0]<cutoff: _CHARTS_CACHE.pop(k,None)
        return result

    def conversion_dashboard(self,direction:str='',group_id:int=0,date_from:str='',date_to:str='',operator:int=0,operator_ids:str='',topic:str='',target:str='',conversion:str='',upsell_offered:str='',upsell_success:str='',appeal_page:int=1,appeal_state:str='',include_appeals:bool=True,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'conversion_enabled','Раздел «Конверсия»')
        require_section(u,'conversion')
        date_from,date_to=default_analytics_period(date_from,date_to)
        direction=conversion_chain.direction(direction)
        cache_key=('conversion',direction,u.id,group_id,date_from,date_to,operator,operator_ids,topic,target,conversion,upsell_offered,upsell_success,appeal_page,appeal_state,include_appeals)
        cached=_API_CACHE.get(cache_key)
        if cached and time.monotonic()-cached[0]<_API_CACHE_TTL: return cached[1]
        stmt=apply_basic_call_filters(apply_user_call_filter(apply_group_filter(select(Call).where(Call.direction.in_(['incoming','outgoing'])),s,group_id),u),date_from,date_to,direction,operator,topic,target,conversion,upsell_offered,upsell_success)
        try: selected_ids={int(x) for x in operator_ids.split(',') if x.strip()}
        except ValueError: raise HTTPException(422,'Неверный список операторов')
        if selected_ids: stmt=stmt.where(Call.operator_id.in_(selected_ids))
        # A processed v2+ analysis always has a transcript (enforced by the worker).
        # Do not detoast tens of thousands of transcript bodies merely to count rows.
        ready_state=and_(Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2)
        view=stmt.with_only_columns(Call.id,Call.operator_id,Call.target,Call.conversion_success,Call.upsell_offered,Call.upsell_success,Call.sale_amount,ready_state.label('ready')).subquery();v=view.c
        counted=lambda condition:func.coalesce(func.sum(case((condition,1),else_=0)),0)
        metrics=[func.count().label('total_calls'),counted(and_(v.ready,v.target)).label('target_calls'),counted(and_(v.ready,v.target,v.conversion_success)).label('converted_calls'),counted(and_(v.ready,v.upsell_offered)).label('upsell_offered'),counted(and_(v.ready,v.upsell_success)).label('upsell_success'),func.coalesce(func.sum(case((v.ready,v.sale_amount),else_=0)),0).label('sale_amount')]
        totals=dict(s.execute(select(*metrics).select_from(view)).mappings().one());totals['sale_amount']=round(totals['sale_amount'],2);totals['conversion_rate']=round(totals['converted_calls']/max(totals['target_calls'],1)*100,1)
        grouped={r['operator_id']:dict(r) for r in s.execute(select(v.operator_id,*metrics).group_by(v.operator_id)).mappings()}
        allowed=group_operator_ids(s,group_id) if (s.scalar(select(func.count(MangoGroup.id))) or 0) else selected_operator_ids(s)
        if user_operator_ids(u): allowed &= user_operator_ids(u)
        available_ops=s.scalars(select(Operator).where(Operator.id.in_(allowed)).order_by(Operator.name)).all()
        if operator: allowed={operator} if operator in allowed else set()
        if selected_ids: allowed &= selected_ids
        ops=s.scalars(select(Operator).where(Operator.id.in_(allowed)).order_by(Operator.name)).all()
        rows=[]
        for o in ops:
            r=grouped.get(o.id,{k:0 for k in totals});r={k:r.get(k,0) for k in totals}
            r.update(operator_id=o.id,operator=o.name,conversion_rate=round(r['converted_calls']/max(r['target_calls'],1)*100,1));r['sale_amount']=round(r['sale_amount'],2);rows.append(r)
        prompts={k:self.dependencies.prompt_section(s,k) for k in CONVERSION_PROMPT_KEYS}
        result={'rows':rows,'totals':totals,'direction':direction or 'all','available_operators':[{'id':o.id,'name':o.name} for o in available_ops],'prompts':prompts,'prompt_meta':{k:self.dependencies.prompt_meta[k] for k in CONVERSION_PROMPT_KEYS},'period':{'date_from':date_from,'date_to':date_to}}
        if appeal_state not in ('','converted','not_converted','pending','context_missing'):
            raise HTTPException(422,'Неизвестный статус обращения')
        if include_appeals:
            appeals=conversion_appeals.response(s,u,dict(direction=direction,group_id=group_id,date_from=date_from,date_to=date_to,
                operator=operator,operator_ids=operator_ids,topic=topic,target=target,conversion=conversion,upsell_offered=upsell_offered,upsell_success=upsell_success))
            items=appeals.pop('items')
            if appeal_state:
                items=[a for a in items if a['status']==appeal_state or (appeal_state=='pending' and a['status']=='awaiting_analysis')]
            total=len(items); pages=max(1,(total+24)//25); page=max(1,min(appeal_page,pages))
            appeals.update(items=items[(page-1)*25:page*25],total=total,page=page,pages=pages,state=appeal_state)
            result['appeals']=appeals
        _API_CACHE[cache_key]=(time.monotonic(),result); return result

    def conversion_prompts(self,u=Depends(manager),s:Session=Depends(db)):
        """Prompt settings without running call-history conversion aggregates."""
        return {'prompts':{k:self.dependencies.prompt_section(s,k) for k in CONVERSION_PROMPT_KEYS},'prompt_meta':{k:self.dependencies.prompt_meta[k] for k in CONVERSION_PROMPT_KEYS}}

    def conversion_prompts_save(self,p:dict,u=Depends(manager),s:Session=Depends(db)):
        p=conversion_chain.validate_settings(p,u)
        if 'conversion_enabled' in p:
            if u.role!='admin': raise HTTPException(403,'Раздел конверсии изменяет только администратор')
            if str(p['conversion_enabled']) not in ('0','1'): raise HTTPException(422,'Некорректное состояние раздела конверсии')
        if any(not isinstance(p[k],str) or len(p[k])>30000 for k in CONVERSION_PROMPT_KEYS if k in p):
            raise HTTPException(422,'Промпт должен быть текстом не длиннее 30000 символов')
        for k in CONVERSION_PROMPT_KEYS:
            if k in p: setset(s,k,str(p[k]).strip())
        for k in conversion_chain.SETTING_KEYS | {'conversion_enabled'}:
            if k in p: setset(s,k,p[k])
        s.commit(); return {'ok':True}

    def reports_analytics(self,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'reports')
        date_from,date_to=default_analytics_period(date_from,date_to)
        cache_key=('reports_analytics',u.id,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score)
        cached=_API_CACHE.get(cache_key)
        if cached and time.monotonic()-cached[0]<_API_CACHE_TTL: return cached[1]
        visible_ids=report_filtered_query(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,u); all_calls=s.scalar(select(func.count()).select_from(visible_ids.subquery())) or 0
        rs=s.scalars(select(Report).where(Report.system==False).order_by(Report.id.desc())).all()
        counts=dict(s.execute(select(ReportCall.report_id,func.count(ReportCall.id)).where(ReportCall.call_id.in_(visible_ids)).group_by(ReportCall.report_id)).all())
        dist=[{'id':r.id,'name':r.name,'count':counts.get(r.id,0),'pct':_pct(counts.get(r.id,0),all_calls)} for r in rs]
        a=_report_analytics(s,visible_ids); a['reports']=dist; a['all_calls']=all_calls; a['period']={'date_from':date_from,'date_to':date_to}
        _API_CACHE[cache_key]=(time.monotonic(),a); return a

    def script_abc(self,sid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,u=Depends(current_user),s:Session=Depends(db)):
        sc=s.get(Script,sid)
        if not sc: raise HTTPException(404,'Скрипт не найден')
        visible_ids=report_filtered_ids(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score)
        rows=s.scalars(select(ScriptScore).where(ScriptScore.script_id==sid,ScriptScore.call_id.in_(visible_ids))).all() if visible_ids else []; total=len(rows); converted=sum(1 for x in rows if x.conversion_success); rate=round(converted/max(total,1)*100,1)
        grade='A' if rate>=60 else ('B' if rate>=30 else 'C')
        by_op=[]
        for o in s.scalars(select(Operator).where(Operator.id.in_(group_operator_ids(s,group_id)))).all():
            q=s.execute(select(ScriptScore,Call).join(Call,Call.id==ScriptScore.call_id).where(ScriptScore.script_id==sid,Call.operator_id==o.id,Call.id.in_(visible_ids))).all()
            if not q: continue
            cv=sum(1 for ss,c in q if ss.conversion_success); rr=round(cv/len(q)*100,1); gg='A' if rr>=60 else ('B' if rr>=30 else 'C')
            by_op.append({'operator_id':o.id,'operator':o.name,'calls':len(q),'converted':cv,'conversion_rate':rr,'grade':gg,'avg_script_score':round(sum(ss.score for ss,c in q)/len(q),1)})
        return {'id':sc.id,'name':sc.name,'calls':total,'converted':converted,'conversion_rate':rate,'grade':grade,'operators':sorted(by_op,key=lambda x:x['conversion_rate'],reverse=True)}
