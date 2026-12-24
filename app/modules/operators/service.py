"""Operator cards, group/employee selection and profile settings."""
import json
from datetime import datetime
from fastapi import HTTPException
from sqlalchemy import select, func, case, and_
from sqlalchemy.orm import Session
from app.modules.telephony.providers import beeline
from app.core.database import release_db_connection
from app.core.values import msk_iso
from app.modules.calls.models import Call
from app.modules.call_analysis.models import AnalysisJob
from app.modules.identity.access import require_section, user_operator_ids
from app.modules.settings.service import getset, setset
from .models import Operator, MangoGroup, OperatorGroup, OperatorProfile, OperatorProfileJob
from .catalog import _beeline_operator
from .constants import OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT, OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT, OPERATOR_PROFILE_REFRESH_CALLS, OPERATOR_PROFILE_MIN_CALLS
from .profiles import operator_profile_payload, operator_profile_enabled, operator_profile_selected_ids, operator_profile_call_limit, operator_profile_prompts, enqueue_operator_profile_job
from .dependencies import OperatorDependencies

class OperatorService:
    def __init__(self, dependencies: OperatorDependencies):
        self.dependencies = dependencies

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

    def operator_profile_settings_save(self,p:dict,u=None,s:Session=None):
        enabled=p.get('enabled') in (True,1,'1','true','on')
        try: limit=int(p.get('call_limit',100))
        except (TypeError,ValueError): raise HTTPException(422,'Количество разговоров должно быть целым числом')
        if not 10<=limit<=300: raise HTTPException(422,'Укажите от 10 до 300 разговоров')
        raw_ids=p.get('operator_ids') or []
        if not isinstance(raw_ids,list): raise HTTPException(422,'Неверный список операторов')
        try: selected=set(int(x) for x in raw_ids if int(x)>0)
        except (TypeError,ValueError): raise HTTPException(422,'Неверный список операторов')
        known=set(s.scalars(select(Operator.id).where(Operator.analysis_enabled==True)).all())
        if selected-known: raise HTTPException(422,'В списке есть неизвестный или отключённый оператор')
        if enabled and not selected: raise HTTPException(422,'Выберите хотя бы одного оператора')
        batch_prompt=str(p.get('batch_prompt') or '').strip()
        synthesis_prompt=str(p.get('synthesis_prompt') or '').strip()
        if not batch_prompt or not synthesis_prompt: raise HTTPException(422,'Оба промпта должны быть заполнены')
        if len(batch_prompt)>30000 or len(synthesis_prompt)>30000: raise HTTPException(422,'Каждый промпт должен быть короче 30 000 символов')
        setset(s,'operator_profile_enabled','1' if enabled else '0')
        setset(s,'operator_profile_operator_ids',json.dumps(sorted(selected)))
        setset(s,'operator_profile_call_limit',str(limit))
        setset(s,'operator_profile_batch_prompt',batch_prompt)
        setset(s,'operator_profile_synthesis_prompt',synthesis_prompt)
        jobs=s.scalars(select(OperatorProfileJob)).all()
        for job in jobs:
            if not enabled or job.operator_id not in selected: s.delete(job)
        queued=0
        if enabled:
            for operator_id in sorted(selected):
                enqueue_operator_profile_job(s,operator_id,limit,reason='settings_saved',force=True); queued+=1
        else:
            for profile in s.scalars(select(OperatorProfile).where(OperatorProfile.status.in_(['queued','processing']))).all():
                profile.status='ready' if (profile.profile_json or '{}')!='{}' else 'idle'; profile.updated_at=datetime.utcnow()
        s.commit(); self.dependencies.clear_api_cache()
        return {'ok':True,'queued':queued,'message':('Настройки сохранены. Характеристики поставлены в фоновую очередь.' if queued else 'Настройки сохранены. Функция отключена.')}

    def mango_groups(self,u=None,s:Session=None):
        return [{'id':g.id,'name':g.name,'extension':g.extension,'enabled':g.enabled,'operators':s.scalar(select(func.count(OperatorGroup.id)).join(Operator,Operator.id==OperatorGroup.operator_id).where(OperatorGroup.group_id==g.id,Operator.analysis_enabled==True)) or 0} for g in s.scalars(select(MangoGroup).where(MangoGroup.enabled==True).order_by(MangoGroup.name)).all()]

    async def mango_groups_sync(self,u=None,s:Session=None):
        count=await self.dependencies.sync_mango_operators(s)
        return {'ok':True,'operators':count,'groups':s.scalar(select(func.count(MangoGroup.id))) or 0}

    def mango_groups_selection(self,p:dict,u=None,s:Session=None):
        selected={int(x) for x in (p.get('group_ids') or [])}
        for g in s.scalars(select(MangoGroup)).all(): g.enabled=g.id in selected
        setset(s,'mango_include_ungrouped','1' if p.get('include_ungrouped') else '0')
        disabled=[]
        if 'operator_ids' in p:
            selected_operators={int(x) for x in (p.get('operator_ids') or [])}
            operators=s.scalars(select(Operator).where(Operator.beeline_user_id.is_(None))).all()
            known={o.id for o in operators}
            if selected_operators-known: raise HTTPException(422,'Передан неизвестный сотрудник')
            for operator in operators:
                operator.analysis_enabled=operator.id in selected_operators
                if not operator.analysis_enabled: disabled.append(operator.id)
            if disabled:
                queued=s.scalars(select(AnalysisJob).join(Call,Call.id==AnalysisJob.call_id).where(Call.operator_id.in_(disabled),AnalysisJob.status=='queued')).all()
                for job in queued:
                    call=s.get(Call,job.call_id)
                    if call:
                        call.status='operator_disabled'; call.analysis_progress=0
                        call.analysis_stage='Анализ отключён для сотрудника'
                    s.delete(job)
                s.query(Call).filter(Call.operator_id.in_(disabled),Call.status=='quota_exhausted').update({'status':'operator_disabled','analysis_progress':0,'analysis_stage':'Анализ отключён для сотрудника'},synchronize_session=False)
        s.commit()
        self.dependencies.clear_api_cache(); self.dependencies.clear_charts_cache()
        return {'ok':True,'disabled_operators':len(disabled)}

    def rostelecom_operators_selection(self,p:dict,u=None,s:Session=None):
        if self.dependencies.telephony_provider(s)!='rostelecom': raise HTTPException(409,'Активный провайдер телефонии — не Ростелеком')
        known=set(s.scalars(select(Call.operator_id).where(Call.external_id.like('rostelecom-%'),Call.operator_id.is_not(None)).distinct()).all())
        return self._save_telephony_selection(p,known,s,'Ростелекома')

    def beeline_operators_selection(self,p:dict,u=None,s:Session=None):
        if self.dependencies.telephony_provider(s)!='beeline': raise HTTPException(409,'Сначала сохраните подключение Билайна')
        known=set(s.scalars(select(Operator.id).where(Operator.beeline_user_id.is_not(None))))
        return self._save_telephony_selection(p,known,s,'Билайна')

    async def beeline_sync_operators(self,u=None, s:Session=None):
        if self.dependencies.telephony_provider(s) != 'beeline':
            raise HTTPException(409, 'Сначала сохраните подключение Билайна')
        token = getset(s, 'beeline_api_token')
        release_db_connection(s)
        try:
            async with beeline.client(token) as api:
                subscribers = await beeline.get_list(api, 'abonents')
            s.expire_all()
            if self.dependencies.telephony_provider(s) != 'beeline' or token != getset(s, 'beeline_api_token'):
                raise HTTPException(409, 'Подключение изменилось, повторите запрос')
            for row in subscribers:
                _beeline_operator(s, row)
            s.commit()
        except beeline.BeelineError as exc:
            s.rollback()
            raise HTTPException(422, str(exc)) from None
        return {'ok': True, 'operators': len(subscribers)}

    def _save_telephony_selection(self,p,known,s,label):
        raw=p.get('operator_ids')
        if not isinstance(raw,list): raise HTTPException(422,'Неверный список сотрудников')
        try: selected={int(x) for x in raw}
        except (TypeError,ValueError): raise HTTPException(422,'Неверный список сотрудников')
        if selected-known: raise HTTPException(422,f'Передан неизвестный сотрудник {label}')
        disabled=[]
        for operator in s.scalars(select(Operator).where(Operator.id.in_(known))).all():
            operator.analysis_enabled=operator.id in selected
            if not operator.analysis_enabled: disabled.append(operator.id)
        if disabled:
            queued=s.scalars(select(AnalysisJob).join(Call,Call.id==AnalysisJob.call_id).where(Call.operator_id.in_(disabled),AnalysisJob.status=='queued')).all()
            for job in queued:
                call=s.get(Call,job.call_id)
                if call:
                    call.status='operator_disabled'; call.analysis_progress=0
                    call.analysis_stage='Анализ отключён для сотрудника'
                s.delete(job)
            s.query(Call).filter(Call.operator_id.in_(disabled),Call.status=='quota_exhausted').update({'status':'operator_disabled','analysis_progress':0,'analysis_stage':'Анализ отключён для сотрудника'},synchronize_session=False)
        s.commit(); self.dependencies.clear_api_cache(); self.dependencies.clear_charts_cache()
        return {'ok':True,'disabled_operators':len(disabled)}
