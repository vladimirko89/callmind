"""Independent system settings API with real SQLite/PostgreSQL transactions."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from test_reports_module import reports
from app.core.database import db
from app.models import TranscriptionBillingAccount, BillingTransaction
from app.beeline_sync import STATE_KEYS
from app.modules.settings.api import create_router
from app.modules.settings.configuration import SettingsService
from app.modules.settings.models import Setting
from app.modules.settings.service import getset, setset
from app.modules.live_assistant.models import LiveSession
from app.modules.settings.company import COMPANY_TYPES, company_context
from app.modules.settings.prompts import ANALYSIS_PROMPT_DEFAULTS, LEGACY_CONVERSION_PROMPTS, _section


@pytest.fixture
def settings(reports):
    from app import main as legacy
    with reports.sessions() as s:
        setset(s,'total_minutes_limit','100')
        account=s.get(TranscriptionBillingAccount,1); account.package_price=Decimal('30')
        account.package_charged_amount=Decimal('5'); s.commit()
    storage=Mock(return_value={'used_gb':2,'limit_gb':10,'free_gb':8,'configured':True})
    rotate=Mock(return_value=0)
    service=SettingsService(replace(legacy.settings_service.dependencies,audio_storage_status=storage,rotate_audio_cache=rotate))
    def session_dependency():
        with reports.sessions() as s: yield s
    app=FastAPI(); app.include_router(create_router(service)); app.dependency_overrides[db]=session_dependency
    client=TestClient(app); client.cookies.set('session',reports.tokens['admin'])
    try: yield SimpleNamespace(client=client,sessions=reports.sessions,service=service,storage=storage,rotate=rotate,tokens=reports.tokens)
    finally: client.close()


def test_storage_helper_preserves_environment_precedence_and_callers_transaction(settings,monkeypatch):
    monkeypatch.setenv('MODULE_TEST_SETTING','environment')
    with settings.sessions() as s:
        assert getset(s,'module_test_setting','fallback')=='environment'
        setset(s,'module_test_setting',False); s.flush()
        assert getset(s,'module_test_setting')=='False'
        with settings.sessions() as other: assert getset(other,'module_test_setting')=='environment'
        s.rollback(); setset(s,'module_test_setting',''); s.commit()
        assert getset(s,'module_test_setting','fallback')==''


def test_view_preserves_role_redaction_company_catalog_and_limit_usage(settings):
    with settings.sessions() as s:
        for key,value in {'mango_api_key':'synthetic-mango','deepseek_api_key':'synthetic-ai',
                          'rostelecom_signing_key':'synthetic-signing','beeline_api_token':'synthetic-beeline',
                          'invoice_provider_name':'Synthetic provider'}.items():setset(s,key,value)
        s.commit()
    admin=settings.client.get('/api/settings').json()
    assert admin['company_types']==COMPANY_TYPES and admin['deepseek_api_key']=='synthetic-ai'
    assert admin['invoice_provider_name']=='Synthetic provider'
    assert admin['beeline_token_configured'] and 'synthetic-beeline' not in str(admin)
    assert admin['limit_usage']['storage_used_gb']==2 and admin['limit_usage']['balance']==100
    assert admin['prompt_defaults']==ANALYSIS_PROMPT_DEFAULTS and admin['mango_operators']
    settings.client.cookies.set('session',settings.tokens['supervisor'])
    supervisor=settings.client.get('/api/settings').json()
    for key in ['mango_api_key','deepseek_api_key','rostelecom_signing_key']: assert supervisor[key]==''
    assert 'invoice_provider_name' not in supervisor and supervisor['viewer_role']=='supervisor'
    settings.client.cookies.set('session',settings.tokens['analyst'])
    assert settings.client.get('/api/settings').status_code==403
    assert settings.client.post('/api/settings',json={}).status_code==403
    settings.client.cookies.clear()
    assert settings.client.get('/api/settings').status_code==401


def test_live_toggle_is_admin_only_and_closes_active_sessions(settings):
    assert settings.client.get('/api/settings').json()['live_enabled']=='1'
    with settings.sessions() as s:
        s.add(LiveSession(call_id='live-settings-test',entry_id='entry',operator_id=1,state='connected',sequence=1))
        s.commit()
    settings.client.cookies.set('session',settings.tokens['supervisor'])
    assert settings.client.post('/api/settings',json={'live_enabled':'0'}).status_code==403
    settings.client.cookies.set('session',settings.tokens['admin'])
    assert settings.client.post('/api/settings',json={'live_enabled':'0'}).status_code==200
    assert settings.client.get('/api/settings').json()['live_enabled']=='0'
    with settings.sessions() as s:
        row=s.scalar(select(LiveSession).where(LiveSession.call_id=='live-settings-test'))
        assert row.state=='disconnected'


def test_supervisor_keeps_prompt_only_writes_and_original_toggle_interpretation(settings):
    settings.client.cookies.set('session',settings.tokens['supervisor'])
    response=settings.client.post('/api/settings',json={'prompt_intro':'  Custom prompt  ','system_enabled':True})
    assert response.json()=={'ok':True}
    with settings.sessions() as s:
        assert _section(s,'prompt_intro')=='Custom prompt' and getset(s,'system_enabled')=='0'
    assert settings.client.post('/api/settings',json={'system_enabled':'1'}).status_code==200
    for payload in [{'company_type':COMPANY_TYPES[0]},{'conversion_chain_days':2},{'transcription_balance':'999'},{'research_enabled':False}]:
        assert settings.client.post('/api/settings',json=payload).status_code==403
    settings.rotate.assert_not_called()


def test_partial_admin_save_normalizes_values_and_rotates_only_after_commit(settings):
    def rotate(s):
        with settings.sessions() as other:
            assert getset(other,'public_base_url')=='https://tenant.example.test'
            assert getset(other,'tasks_enabled')=='0' and getset(other,'system_enabled')=='1'
    settings.rotate.side_effect=rotate
    response=settings.client.post('/api/settings',json={'public_base_url':'https://tenant.example.test/',
        'tasks_enabled':False,'system_enabled':True,'storage_gb_limit':'2.50','poll_interval_min':3,
        'transcription_balance':'999','unknown_setting':'ignored','historical_report_price_per_minute':'0,125'})
    assert response.status_code==200,response.text
    settings.rotate.assert_called_once()
    with settings.sessions() as s:
        assert getset(s,'storage_gb_limit')=='2.5' and getset(s,'historical_report_price_per_minute')=='0.125'
        assert s.get(Setting,'unknown_setting') is None
        assert s.get(TranscriptionBillingAccount,1).balance==100


@pytest.mark.parametrize('payload',[
    {'company_type':'Unknown','company_description':'Text'},
    {'company_type':COMPANY_TYPES[0],'company_description':''},
    {'company_type':COMPANY_TYPES[0],'company_description':'x'*501},
    {'public_base_url':'https://example.test/path'},
    {'analytics_retention_days':0},
    {'storage_gb_limit':'NaN'},
    {'poll_interval_min':1441},
    {'total_minutes_limit':'Infinity'},
    {'extra_report_price_per_minute':-1},
    {'conversion_chain_calls':3},
])
def test_invalid_update_is_rejected_without_committing_other_settings(settings,payload):
    response=settings.client.post('/api/settings',json={'tasks_enabled':False,**payload})
    assert response.status_code==422,response.text
    with settings.sessions() as s: assert s.get(Setting,'tasks_enabled') is None
    settings.rotate.assert_not_called()


def test_company_context_and_legacy_prompt_defaults_remain_shared(settings):
    response=settings.client.post('/api/settings',json={'company_type':COMPANY_TYPES[0],'company_description':'  Description  ',
        'prompt_conversion':LEGACY_CONVERSION_PROMPTS['prompt_conversion'],'prompt_intro':'   '})
    assert response.status_code==200,response.text
    view=settings.client.get('/api/settings').json()
    assert view['prompt_conversion']==ANALYSIS_PROMPT_DEFAULTS['prompt_conversion']
    with settings.sessions() as s:
        assert company_context(s)=={'type':COMPANY_TYPES[0],'description':'Description'}
        assert _section(s,'prompt_intro')==ANALYSIS_PROMPT_DEFAULTS['prompt_intro']
        assert _section(s,'prompt_conversion')==ANALYSIS_PROMPT_DEFAULTS['prompt_conversion']


def test_beeline_change_resets_cursor_only_on_success_and_keeps_repeated_token(settings):
    with settings.sessions() as s:
        setset(s,'telephony_provider','beeline'); setset(s,'beeline_api_token','old-token')
        for key in STATE_KEYS:setset(s,key,'preserved')
        s.commit()
    rejected=settings.client.post('/api/settings',json={'beeline_api_token':'new-token','storage_gb_limit':-1})
    assert rejected.status_code==422
    with settings.sessions() as s:
        assert getset(s,'beeline_api_token')=='old-token' and all(getset(s,k)=='preserved' for k in STATE_KEYS)
    assert settings.client.post('/api/settings',json={'beeline_api_token':'old-token'}).status_code==200
    with settings.sessions() as s: assert getset(s,STATE_KEYS[0])=='preserved'
    assert settings.client.post('/api/settings',json={'beeline_api_token':'new-token'}).status_code==200
    with settings.sessions() as s: assert all(getset(s,k)=='' for k in STATE_KEYS)


def test_rostelecom_configuration_keeps_url_validation_and_callback_addresses(settings):
    payload={'telephony_provider':'rostelecom','rostelecom_client_id':'test-client','rostelecom_signing_key':'test-key',
             'rostelecom_api_url':'https://api.example.test/','public_base_url':'https://tenant.example.test/'}
    assert settings.client.post('/api/settings',json={**payload,'rostelecom_api_url':'http://api.example.test'}).status_code==422
    assert settings.client.post('/api/settings',json=payload).status_code==200
    view=settings.client.get('/api/settings').json()
    assert view['rostelecom_api_url']=='https://api.example.test'
    assert view['rostelecom_callback_url']=='https://tenant.example.test/api/integrations/rostelecom/call_events'


def test_requisites_validation_rolls_back_whole_payload(settings):
    response=settings.client.post('/api/settings',json={'organization_legal_name':'New name','invoice_provider_bik':'123'})
    assert response.status_code==422
    with settings.sessions() as s: assert getset(s,'organization_legal_name')==''
    assert settings.client.post('/api/settings',json={'organization_inn':'7701234567','organization_contract_number':'КМ-0001',
        'invoice_provider_bik':'044525001'}).status_code==200
    with settings.sessions() as s: assert getset(s,'organization_contract_number')=='КМ-0001'


def tariff(settings,**overrides):
    from app import main as legacy
    return {'total_minutes_limit':'100','transcription_package_price':'60','transcription_price_over_limit':'2',
            'transcription_next_renewal_date':(legacy._msk_today()+timedelta(days=10)).isoformat(),**overrides}


def test_tariff_update_preserves_spent_package_and_balance(settings):
    response=settings.client.post('/api/settings',json=tariff(settings,transcription_balance='999'))
    assert response.status_code==200,response.text
    with settings.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1)
        assert account.package_price==60 and account.package_pricing_base_seconds==1000
        assert account.package_pricing_base_amount==5 and account.used_seconds==1000 and account.balance==100
        assert s.scalar(select(func.count(BillingTransaction.id)))==0
    assert settings.client.post('/api/settings',json=tariff(settings,total_minutes_limit='1')).status_code==422
    assert settings.client.post('/api/settings',json=tariff(settings,transcription_package_price='1')).status_code==422


def test_first_activation_clears_legacy_usage_and_fixed_renewal_is_charged_once(settings):
    from app import main as legacy
    with settings.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1); account.configured=False; account.used_seconds=98765; s.commit()
    payload=tariff(settings,transcription_fixed_monthly_payment='12.50',transcription_next_renewal_date=legacy._msk_today().isoformat())
    for _ in range(2):
        response=settings.client.post('/api/settings',json=payload)
        assert response.status_code==200,response.text
    with settings.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1)
        assert account.configured and account.used_seconds==0 and account.balance==Decimal('87.50')
        assert account.package_charged_amount==0 and account.package_pricing_base_amount==0
        assert s.scalar(select(func.count(BillingTransaction.id)).where(BillingTransaction.kind=='fixed_monthly_payment'))==1


def test_late_validation_failure_rolls_back_tariff_and_renewal_charge(settings):
    from app import main as legacy
    payload=tariff(settings,transcription_fixed_monthly_payment='12.50',
                   transcription_next_renewal_date=legacy._msk_today().isoformat(),analytics_retention_days=0)
    assert settings.client.post('/api/settings',json=payload).status_code==422
    with settings.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1)
        assert account.package_price==30 and account.balance==100 and account.used_seconds==1000
        assert s.scalar(select(func.count(BillingTransaction.id)))==0
    settings.rotate.assert_not_called()
