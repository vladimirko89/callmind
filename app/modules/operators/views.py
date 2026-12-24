"""Read views for operator cards, groups and profile settings."""
from fastapi import HTTPException
from sqlalchemy import select, func, case, and_
from sqlalchemy.orm import Session
from app.core.values import msk_iso
from app.modules.calls.models import Call
from app.modules.identity.access import require_section, user_operator_ids
from .models import Operator, MangoGroup, OperatorGroup, OperatorProfile
from .constants import OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT, OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT, OPERATOR_PROFILE_REFRESH_CALLS, OPERATOR_PROFILE_MIN_CALLS
from .profiles import operator_profile_payload, operator_profile_enabled, operator_profile_selected_ids, operator_profile_call_limit, operator_profile_prompts

class OperatorViews:
    def operator_detail(self,oid:int,group_id:int=0,date_from:str='',date_to:str='',direction:str='',topic:str='',q:str='',phone:str='',min_duration:int=0,max_duration:int=0,min_score:float=-1,max_score:float=-1,conversion:str='',target:str='',upsell_offered:str='',upsell_success:str='',emotion:str='',criterion:str='',favorite:bool=False,u=None,s:Session=None):
        require_section(u,'operators')
        date_from,date_to=self.dependencies.default_analytics_period(date_from,date_to)
        if user_operator_ids(u) and oid not in user_operator_ids(u): raise HTTPException(403,'Нет доступа к этому оператору')
        o=s.get(Operator,oid)
        if not o or not o.analysis_enabled: raise HTTPException(404,'Сотрудник не найден или отключён в настройках')
        stmt=self.dependencies.filtered_calls_query(operator=oid,group_id=group_id,date_from=date_from,date_to=date_to,direction=direction,topic=topic,criterion=criterion,q=q,phone=phone,min_duration=min_duration,max_duration=max_duration,min_score=min_score,max_score=max_score,conversion=conversion,target=target,upsell_offered=upsell_offered,upsell_success=upsell_success,emotion=emotion,favorite=favorite,s=s,u=u)
        view=stmt.with_only_columns(Call.direction,Call.target,Call.conversion_success,Call.quality_eligible,Call.custom_score,Call.duration,Call.upsell_success,Call.emotion_score,Call.status,Call.analysis_progress,Call.analysis_version).subquery();v=view.c
        counted=lambda cond:func.coalesce(func.sum(case((cond,1),else_=0)),0)
        r=s.execute(select(func.count().label('calls'),counted(v.quality_eligible).label('eligible'),func.coalesce(func.sum(case((v.quality_eligible,v.custom_score),else_=0)),0).label('score'),func.coalesce(func.sum(v.duration),0).label('duration'),counted(and_(v.direction.in_(['incoming','outgoing']),v.status=='processed',v.analysis_progress==100,v.analysis_version>=2,v.target)).label('target'),counted(and_(v.direction.in_(['incoming','outgoing']),v.status=='processed',v.analysis_progress==100,v.analysis_version>=2,v.target,v.conversion_success)).label('converted'),counted(and_(v.quality_eligible,v.upsell_success)).label('upsells'),counted(and_(v.status=='processed',v.analysis_progress==100,v.analysis_version>=2,v.emotion_score<0)).label('negative')).select_from(view)).mappings().one()
        n=r['calls']; eligible=r['eligible']; target_n=r['target']
        return {'id':o.id,'name':o.name,'extension':o.extension,'count':n,'eligible_count':eligible,'avg_custom':round(float(r['score'])/max(eligible,1),1),'avg_duration':round(float(r['duration'])/max(n,1),1),'conversion_rate':round(r['converted']/max(target_n,1)*100,1),'upsell_rate':round(r['upsells']/max(eligible,1)*100,1),'target_rate':round(target_n/max(n,1)*100,1),'negative_rate':round(r['negative']/max(n,1)*100,1),'period':{'date_from':date_from,'date_to':date_to},'operator_profile':operator_profile_payload(s,o.id)}

    def operator_profile_settings(self,u=None,s:Session=None):
        selected=operator_profile_selected_ids(s); prompts=operator_profile_prompts(s)
        profiles={x.operator_id:x for x in s.scalars(select(OperatorProfile)).all()}
        operators=[]
        for operator in s.scalars(select(Operator).where(Operator.analysis_enabled==True).order_by(Operator.name,Operator.id)).all():
            profile=profiles.get(operator.id)
            operators.append({'id':operator.id,'name':operator.name,'extension':operator.extension,
                              'selected':operator.id in selected,
                              'status':profile.status if profile else 'idle',
                              'sample_size':profile.sample_size if profile else 0,
                              'processed_batches':profile.processed_batches if profile else 0,
                              'total_batches':profile.total_batches if profile else 0,
                              'generated_at':msk_iso(profile.generated_at) if profile else None,
                              'error':profile.last_error if profile and profile.status=='error' else ''})
        return {'enabled':operator_profile_enabled(s),'call_limit':operator_profile_call_limit(s),
                'operator_ids':sorted(selected),'operators':operators,'batch_prompt':prompts['batch'],
                'synthesis_prompt':prompts['synthesis'],
                'prompt_defaults':{'batch':OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT,'synthesis':OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT},
                'refresh_after_new_calls':OPERATOR_PROFILE_REFRESH_CALLS,'minimum_calls':OPERATOR_PROFILE_MIN_CALLS}

    def mango_groups(self,u=None,s:Session=None):
        return [{'id':g.id,'name':g.name,'extension':g.extension,'enabled':g.enabled,'operators':s.scalar(select(func.count(OperatorGroup.id)).join(Operator,Operator.id==OperatorGroup.operator_id).where(OperatorGroup.group_id==g.id,Operator.analysis_enabled==True)) or 0} for g in s.scalars(select(MangoGroup).where(MangoGroup.enabled==True).order_by(MangoGroup.name)).all()]

