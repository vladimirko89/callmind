"""Dashboard, chart, conversion and report endpoints with unchanged formulas."""
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app import conversion_chain
from app.modules.settings.service import setset
from .dependencies import AnalyticsDependencies
from .views import AnalyticsViews, CONVERSION_PROMPT_KEYS
from .models import DailyCallStat
from .metrics import default_analytics_period
from app.modules.scripts.models import Script, ScriptScore

class AnalyticsService(AnalyticsViews):
    def __init__(self, dependencies: AnalyticsDependencies):
        self.dependencies = dependencies

    def conversion_prompts(self,u=None,s:Session=None):
        """Prompt settings without running call-history conversion aggregates."""
        return {'prompts':{k:self.dependencies.prompt_section(s,k) for k in CONVERSION_PROMPT_KEYS},'prompt_meta':{k:self.dependencies.prompt_meta[k] for k in CONVERSION_PROMPT_KEYS}}

    def conversion_prompts_save(self,p:dict,u=None,s:Session=None):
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
