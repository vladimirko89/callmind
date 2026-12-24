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
from .views import OperatorViews

class OperatorService(OperatorViews):
    def __init__(self, dependencies: OperatorDependencies):
        self.dependencies = dependencies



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
