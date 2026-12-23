"""System settings read/write API behavior and its existing transaction order."""
import re
import math
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.modules.telephony.providers import beeline
from app import conversion_chain
from app.core.database import db
from app.modules.identity.auth import manager
from app.modules.operators.catalog import operator_settings_payload
from app.modules.reports.constants import EXTRA_REPORT_PRICE_DEFAULT
from app.modules.reports.policy import reports_limit, _validated_reports_limit
from .service import getset, setset, public_base_url, normalize_public_base_url
from .company import COMPANY_TYPES
from .prompts import ANALYSIS_PROMPT_DEFAULTS, ANALYSIS_PROMPT_META, LEGACY_CONVERSION_PROMPTS
from .integrations import telephony_provider, normalize_rostelecom_api_url
from .requisites import (
    ORGANIZATION_SETTING_KEYS, ORGANIZATION_REQUIRED_KEYS,
    INVOICE_PROVIDER_SETTING_KEYS, INVOICE_PROVIDER_REQUIRED_KEYS,
    organization_requisites, _validate_organization_requisites,
    invoice_provider_requisites, _validate_invoice_provider_requisites,
)
from .dependencies import SettingsDependencies

class SettingsService:
    def __init__(self, dependencies: SettingsDependencies):
        self.dependencies = dependencies

    def settings(self,u=Depends(manager),s:Session=Depends(db)):
        keys=['system_enabled','research_enabled','conversion_enabled','historical_reports_enabled','tasks_enabled','task_ai_creation_enabled','task_auto_close_enabled','public_base_url','company_type','company_description','telephony_provider','mango_api_key','mango_api_salt','mango_login','mango_password','rostelecom_client_id','rostelecom_signing_key','rostelecom_api_url','deepseek_api_key','deepseek_model','nexara_api_key','transcriber','daily_call_limit','total_minutes_limit','reports_limit','extra_report_price_per_minute','storage_gb_limit','analytics_retention_days','poll_interval_min','laarc_enabled',*ORGANIZATION_SETTING_KEYS]
        out={k:getset(s,k,'' if k!='system_enabled' else '1') for k in keys}; out['company_types']=COMPANY_TYPES
        out['public_base_url']=public_base_url(s)
        out['telephony_provider']=telephony_provider(s)
        out['rostelecom_api_url']=getset(s,'rostelecom_api_url','https://api.cloudpbx.rt.ru')
        out['rostelecom_external_system_url']=out['public_base_url']+'/api/integrations/rostelecom'
        out['rostelecom_callback_url']=out['rostelecom_external_system_url']+'/call_events'
        out['reports_limit']=str(reports_limit(s))
        out['extra_report_price_per_minute']=getset(s,'extra_report_price_per_minute',str(EXTRA_REPORT_PRICE_DEFAULT))
        out['historical_report_price_per_minute']=getset(s,'historical_report_price_per_minute','0.15')
        for pk in ANALYSIS_PROMPT_DEFAULTS:
            value=getset(s,pk,'')
            out[pk]=ANALYSIS_PROMPT_DEFAULTS[pk] if value and value.strip()==LEGACY_CONVERSION_PROMPTS.get(pk) else value
        out.update(conversion_chain.settings(s,getset))
        out['prompt_defaults']=dict(ANALYSIS_PROMPT_DEFAULTS)
        out['prompt_meta']=dict(ANALYSIS_PROMPT_META)
        q=self.dependencies.transcription_quota(s); st=self.dependencies.audio_storage_status(s)
        out.update({'transcription_package_price':q['package_price'],'transcription_fixed_monthly_payment':q['fixed_monthly_payment'],'transcription_price_within_limit':q['price_within_limit'],'transcription_price_over_limit':q['price_over_limit'],
                    'transcription_balance':q['balance'],'transcription_next_renewal_date':q['renewal_date'],'billing_configured':q['configured']})
        out['organization_requisites_complete']=all(out.get(key,'').strip() for key in ORGANIZATION_REQUIRED_KEYS)
        if u.role=='admin':
            provider=invoice_provider_requisites(s); out.update(provider)
            out['invoice_provider_requisites_complete']=all(provider.get(key,'').strip() for key in INVOICE_PROVIDER_REQUIRED_KEYS)
        out['limit_usage']={'month_minutes':q['used'],'month_minutes_limit':q['limit'],'remaining_minutes':q['remaining'],'renewal_date':q['renewal_date'],'period_start':q['period_start'],'exhausted':q['exhausted'],'balance_exhausted':q['balance_exhausted'],'billing_configured':q['configured'],'balance':q['balance'],'price_within_limit':q['price_within_limit'],'price_over_limit':q['price_over_limit'],'package_cost':q['package_cost'],'fixed_monthly_payment':q['fixed_monthly_payment'],'storage_used_gb':st['used_gb'],'storage_limit_gb':st['limit_gb'],'storage_free_gb':st['free_gb'],'month_label':q['period_start'][5:7]+'.'+q['period_start'][:4]}
        out.update(operator_settings_payload(s))
        out['viewer_role']=u.role
        if u.role=='supervisor':
            for k in ['mango_api_key','mango_api_salt','mango_login','mango_password','rostelecom_client_id','rostelecom_signing_key','rostelecom_api_url','deepseek_api_key','deepseek_model','nexara_api_key','transcriber','laarc_enabled']:
                out[k]=''
        s.commit(); return out

    def settings_save(self,p:dict,u=Depends(manager),s:Session=Depends(db)):
        p=conversion_chain.validate_settings(p,u)
        if u.role=='supervisor':
            allowed={'system_enabled'} | set(ANALYSIS_PROMPT_DEFAULTS)
            if set(p)-allowed: raise HTTPException(403,'Руководитель может изменять только состояние системы и промпты анализа')
            if 'system_enabled' in p: setset(s,'system_enabled','1' if str(p['system_enabled'])=='1' else '0')
            for k in ANALYSIS_PROMPT_DEFAULTS:
                if k in p: setset(s,k,str(p[k]).strip())
            s.commit(); return {'ok':True}
        if 'company_type' in p or 'company_description' in p:
            ctype=str(p.get('company_type',getset(s,'company_type','')) or '').strip()
            desc=str(p.get('company_description',getset(s,'company_description','')) or '').strip()
            if not ctype or ctype not in COMPANY_TYPES: raise HTTPException(422,'Выберите род деятельности компании')
            if not desc: raise HTTPException(422,'Заполните описание компании')
            if len(desc)>500: raise HTTPException(422,'Описание компании не должно превышать 500 символов')
            p['company_type']=ctype; p['company_description']=desc
        if 'poll_interval_min' in p and str(p.get('telephony_provider',telephony_provider(s))).lower()=='beeline':
            if not re.fullmatch(r'[0-9]{1,4}',str(p['poll_interval_min'])) or not 1<=int(p['poll_interval_min'])<=1440:
                raise HTTPException(422,'Интервал проверки должен быть от 1 до 1440 минут')
        if 'public_base_url' in p:
            p['public_base_url']=normalize_public_base_url(p['public_base_url'])
        telephony_keys={'telephony_provider','beeline_api_token','rostelecom_client_id','rostelecom_signing_key','rostelecom_api_url'}
        if set(p)&telephony_keys:
            provider=str(p.get('telephony_provider',telephony_provider(s)) or '').strip().lower()
            if provider not in ('mango','rostelecom','beeline'): raise HTTPException(422,'Выберите поддерживаемого провайдера телефонии')
            p['telephony_provider']=provider
            if 'beeline_api_token' in p:
                try: p['beeline_api_token']=beeline.validate_token(p['beeline_api_token'])
                except beeline.BeelineError as exc: raise HTTPException(422,str(exc)) from None
            if provider=='beeline' and not p.get('beeline_api_token',getset(s,'beeline_api_token')):
                raise HTTPException(422,'Для Билайна укажите API-токен')
            if provider=='beeline' and (telephony_provider(s)!='beeline' or
                    p.get('beeline_api_token',getset(s,'beeline_api_token'))!=getset(s,'beeline_api_token')):
                from app.modules.telephony.beeline_sync import STATE_KEYS
                for key in STATE_KEYS:
                    setset(s,key,'')
            if 'rostelecom_api_url' in p: p['rostelecom_api_url']=normalize_rostelecom_api_url(p['rostelecom_api_url'])
            client_id=str(p.get('rostelecom_client_id',getset(s,'rostelecom_client_id','')) or '').strip()
            signing_key=str(p.get('rostelecom_signing_key',getset(s,'rostelecom_signing_key','')) or '').strip()
            if len(client_id)>255 or len(signing_key)>500: raise HTTPException(422,'Реквизиты Ростелекома слишком длинные')
            if provider=='rostelecom' and (not client_id or not signing_key):
                raise HTTPException(422,'Для Ростелекома укажите Client ID и ключ подписи')
        if set(p)&set(ORGANIZATION_SETTING_KEYS):
            current=organization_requisites(s); current.update({key:p[key] for key in ORGANIZATION_SETTING_KEYS if key in p})
            cleaned=_validate_organization_requisites(current)
            for key in ORGANIZATION_SETTING_KEYS:
                if key in p: p[key]=cleaned[key]
        if set(p)&set(INVOICE_PROVIDER_SETTING_KEYS):
            current=invoice_provider_requisites(s); current.update({key:p[key] for key in INVOICE_PROVIDER_SETTING_KEYS if key in p})
            cleaned=_validate_invoice_provider_requisites(current)
            for key in INVOICE_PROVIDER_SETTING_KEYS:
                if key in p: p[key]=cleaned[key]
        for toggle_key in ('research_enabled','conversion_enabled','historical_reports_enabled','tasks_enabled','task_ai_creation_enabled','task_auto_close_enabled','system_enabled','laarc_enabled'):
            if toggle_key in p: p[toggle_key]='1' if str(p[toggle_key]).lower() in ('1','true','on') else '0'
        if 'total_minutes_limit' in p:
            try: minutes=Decimal(str(p['total_minutes_limit']).replace(',','.').strip())
            except (InvalidOperation,AttributeError): raise HTTPException(422,'Лимит минут должен быть числом')
            if not minutes.is_finite() or minutes<0 or minutes>Decimal('10000000'): raise HTTPException(422,'Лимит минут должен быть от 0 до 10000000')
            p['total_minutes_limit']=format(minutes.normalize(),'f')
        if 'historical_report_price_per_minute' in p:
            historical_price=self.dependencies.billing_value(p['historical_report_price_per_minute'],'Стоимость минуты исторического отчёта',1000000)
            p['historical_report_price_per_minute']=format(historical_price.normalize(),'f')
        if 'extra_report_price_per_minute' in p:
            extra_price=self.dependencies.billing_value(p['extra_report_price_per_minute'],'Стоимость минуты дополнительного отчёта',1000000)
            p['extra_report_price_per_minute']=format(extra_price.normalize(),'f')
        if 'reports_limit' in p:
            p['reports_limit']=str(_validated_reports_limit(p['reports_limit']))
        p.pop('transcription_balance',None)
        billing_keys={'transcription_package_price','transcription_fixed_monthly_payment','transcription_price_within_limit','transcription_price_over_limit','transcription_next_renewal_date'}
        if billing_keys & set(p):
            if not {'transcription_price_over_limit','transcription_next_renewal_date'} <= set(p) or not ({'transcription_package_price','transcription_price_within_limit'} & set(p)):
                raise HTTPException(422,'Переданы не все параметры тарификации')
            account=self.dependencies.billing_account(s,lock=True)
            limit=max(Decimal('0'),self.dependencies.decimal(p.get('total_minutes_limit',getset(s,'total_minutes_limit','0'))))
            if 'transcription_package_price' in p:
                package_price=self.dependencies.billing_value(p['transcription_package_price'],'Стоимость пакета',1000000000000).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
            else:
                legacy_price=self.dependencies.billing_value(p['transcription_price_within_limit'],'Стоимость минуты в рамках лимита',1000000)
                package_price=self.dependencies.money(limit*legacy_price).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
            if limit<=0 and package_price>0: raise HTTPException(422,'Для ненулевой стоимости пакета укажите лимит минут')
            over=self.dependencies.billing_value(p['transcription_price_over_limit'],'Стоимость минуты сверх лимита',1000000)
            fixed_payment=self.dependencies.billing_value(p.get('transcription_fixed_monthly_payment',getattr(account,'fixed_monthly_payment',0)),'Фиксированный платеж',1000000000000).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
            try: renewal=date.fromisoformat(str(p['transcription_next_renewal_date']).strip())
            except ValueError: raise HTTPException(422,'Укажите корректную дату обновления пакета')
            today=self.dependencies.msk_today()
            if renewal<today: raise HTTPException(422,'Дата следующего обновления не может быть в прошлом')
            first_activation=not bool(account.configured)
            current_limit=max(Decimal('0'),self.dependencies.decimal(getset(s,'total_minutes_limit','0')))
            limit_seconds=max(0,int((limit*Decimal(60)).to_integral_value(rounding=ROUND_HALF_UP)))
            limit_changed=limit!=current_limit
            package_changed=self.dependencies.money(package_price)!=self.dependencies.package_total(account,current_limit)
            charged=max(Decimal('0'),self.dependencies.money(getattr(account,'package_charged_amount',0)))
            if not first_activation and limit_changed and int(account.used_seconds or 0)>limit_seconds:
                raise HTTPException(422,'Новый лимит не может быть меньше уже использованного объёма текущего пакета')
            if not first_activation and package_price<charged:
                raise HTTPException(422,'Стоимость пакета не может быть меньше уже списанной в текущем периоде суммы')
            account.package_price=package_price; account.fixed_monthly_payment=fixed_payment; account.price_within_limit=self.dependencies.package_minute_price(package_price,limit); account.price_over_limit=over
            account.next_renewal_date=renewal; account.renewal_day=renewal.day; account.configured=True; account.updated_at=datetime.utcnow()
            if first_activation:
                account.period_start=today; account.used_seconds=0; account.package_charged_amount=Decimal('0')
                account.package_pricing_base_seconds=0; account.package_pricing_base_amount=Decimal('0')
            elif limit_changed or package_changed:
                account.package_pricing_base_seconds=min(max(0,int(account.used_seconds or 0)),limit_seconds)
                account.package_pricing_base_amount=charged
            if renewal==today:
                self.dependencies.charge_fixed_payment_for_renewal(s,account,today)
                account.period_start=today; account.used_seconds=0; account.package_charged_amount=Decimal('0')
                account.package_pricing_base_seconds=0; account.package_pricing_base_amount=Decimal('0')
                account.next_renewal_date=self.dependencies.next_renewal_date(today,account.renewal_day)
        if 'analytics_retention_days' in p:
            try: retention_days=int(float(p['analytics_retention_days']))
            except (TypeError,ValueError): raise HTTPException(422,'Срок хранения аналитики должен быть числом дней')
            if not 1<=retention_days<=3650: raise HTTPException(422,'Срок хранения аналитики должен быть от 1 до 3650 дней')
            p['analytics_retention_days']=str(retention_days)
        if 'storage_gb_limit' in p:
            try: storage_limit=float(str(p['storage_gb_limit']).strip())
            except (TypeError,ValueError): raise HTTPException(422,'Лимит локального аудио должен быть числом')
            if not math.isfinite(storage_limit) or not 0<=storage_limit<=10000:
                raise HTTPException(422,'Лимит локального аудио должен быть от 0 до 10000 ГБ')
            p['storage_gb_limit']=f'{storage_limit:g}'
        if 'poll_interval_min' in p:
            try: poll_interval=int(p['poll_interval_min'])
            except (TypeError,ValueError): raise HTTPException(422,'Интервал проверки Mango должен быть целым числом минут')
            if not 1<=poll_interval<=1440: raise HTTPException(422,'Интервал проверки Mango должен быть от 1 до 1440 минут')
            p['poll_interval_min']=str(poll_interval)
        allowed={'beeline_api_token','system_enabled','research_enabled','conversion_enabled','historical_reports_enabled','tasks_enabled','task_ai_creation_enabled','task_auto_close_enabled','public_base_url','company_type','company_description','telephony_provider','mango_api_key','mango_api_salt','mango_login','mango_password','rostelecom_client_id','rostelecom_signing_key','rostelecom_api_url','deepseek_api_key','deepseek_model','nexara_api_key','transcriber','daily_call_limit','total_minutes_limit','reports_limit','historical_report_price_per_minute','extra_report_price_per_minute','storage_gb_limit','analytics_retention_days','poll_interval_min','laarc_enabled','mango_include_ungrouped'} | set(ORGANIZATION_SETTING_KEYS) | set(INVOICE_PROVIDER_SETTING_KEYS) | set(ANALYSIS_PROMPT_DEFAULTS)
        for k,v in p.items():
            if k in allowed | conversion_chain.SETTING_KEYS: setset(s,k,v)
        s.commit(); self.dependencies.rotate_audio_cache(s); return {'ok':True,'billing':self.dependencies.transcription_quota(s)}
