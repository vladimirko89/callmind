"""System settings HTTP boundary, shared storage and transaction ordering."""
import ast
import inspect
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.params import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from app.core.database import db
from app.modules.identity.auth import current_user
from app.modules.identity.models import User
from app.modules.billing.models import TranscriptionBillingAccount, BillingTransaction
from app.modules.settings import api, configuration, service, queries, payloads
from app.modules.settings.configuration import SettingsService
from app.modules.settings.service import getset, setset
from test_reports_module import reports
from test_settings_module import settings, tariff


@pytest.mark.parametrize('method,name,payload',[
    ('GET','settings',None),('POST','settings_save',{'tasks_enabled':False}),
])
def test_http_adapters_delegate_without_database(method,name,payload):
    application=Mock(spec=SettingsService);getattr(application,name).return_value={'handled':name}
    user=SimpleNamespace(role='admin');session=object()
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:session
    app.dependency_overrides[current_user]=lambda:user
    with TestClient(app) as client:
        response=client.request(method,'/api/settings',**({'json':payload} if payload is not None else {}))
    assert response.status_code==200 and response.json()=={'handled':name}
    expected=dict(u=user,s=session)
    if payload is not None:expected['p']=payload
    getattr(application,name).assert_called_once_with(**expected)


@pytest.mark.parametrize('method',['GET','POST'])
def test_role_dependency_rejects_before_application_call(method):
    application=Mock(spec=SettingsService)
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:object()
    app.dependency_overrides[current_user]=lambda:SimpleNamespace(role='analyst')
    with TestClient(app) as client:response=client.request(method,'/api/settings',json={})
    assert response.status_code==403 and not application.mock_calls


def test_http_sql_and_application_boundaries():
    for name in ['settings','settings_save']:
        assert all(not isinstance(p.default,Depends) for p in inspect.signature(getattr(SettingsService,name)).parameters.values())
    for module in [api,configuration,service,payloads]:
        tree=ast.parse(inspect.getsource(module))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
                       and n.func.id in {'select','insert','text'} for n in ast.walk(tree))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                       and isinstance(n.func.value,ast.Name) and n.func.value.id=='s'
                       and n.func.attr in {'scalar','scalars','query','execute','get'} for n in ast.walk(tree))
    tree=ast.parse(inspect.getsource(queries))
    assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                   and n.func.attr in {'commit','rollback','flush'} for n in ast.walk(tree))
    assert not any(isinstance(n,ast.ImportFrom) and n.module=='fastapi' for n in ast.walk(tree))


def test_shared_storage_preserves_string_conversion_and_uncommitted_update(settings,monkeypatch):
    monkeypatch.setenv('APPLICATION_SETTING','from environment')
    with settings.sessions() as s:
        assert queries.setting(s,'application_setting') is None
        assert getset(s,'application_setting','fallback')=='from environment'
        setset(s,'application_setting','');s.commit()
        original=queries.setting(s,'application_setting')
        assert getset(s,'application_setting','fallback')==''
        setset(s,'application_setting',False);s.flush()
        assert queries.setting(s,'application_setting') is original and getset(s,'application_setting')=='False'
        with settings.sessions() as observer:assert getset(observer,'application_setting')==''
        s.rollback();setset(s,'new_application_setting',None);s.flush()
        assert getset(s,'new_application_setting')=='None'
        with settings.sessions() as observer:assert queries.setting(observer,'new_application_setting') is None
        s.rollback()
    with settings.sessions() as s:
        assert getset(s,'application_setting')=='' and queries.setting(s,'new_application_setting') is None


def test_read_commits_quota_side_effects_only_after_storage_and_response(settings,monkeypatch):
    dependencies=settings.service.dependencies;events=[]
    def quota(s):
        events.append('quota');setset(s,'read_marker','pending')
        return dependencies.transcription_quota(s)
    def storage(s):
        events.append('storage')
        assert getset(s,'read_marker')=='pending'
        with settings.sessions() as observer:assert queries.setting(observer,'read_marker') is None
        return settings.storage.return_value
    application=SettingsService(replace(dependencies,transcription_quota=quota,audio_storage_status=storage))
    with settings.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'));commit=s.commit
        def commit_after_read():events.append('commit');commit()
        monkeypatch.setattr(s,'commit',commit_after_read)
        result=application.settings(u=user,s=s)
    assert events==['quota','storage','commit'] and result['viewer_role']=='admin'
    with settings.sessions() as observer:assert getset(observer,'read_marker')=='pending'
    settings.rotate.assert_not_called()


def test_read_failure_rolls_back_quota_side_effects(settings):
    dependencies=settings.service.dependencies
    def quota(s):
        setset(s,'read_marker','pending');return dependencies.transcription_quota(s)
    application=SettingsService(replace(dependencies,transcription_quota=quota,
        audio_storage_status=Mock(side_effect=RuntimeError('storage unavailable'))))
    with settings.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'))
        with pytest.raises(RuntimeError,match='storage unavailable'):application.settings(u=user,s=s)
    with settings.sessions() as observer:
        assert queries.setting(observer,'read_marker') is None
        assert observer.get(TranscriptionBillingAccount,1).balance==100


def test_direct_save_commits_then_rotates_then_reads_quota(settings,monkeypatch):
    dependencies=settings.service.dependencies;events=[]
    def rotate(s):
        events.append('rotate')
        with settings.sessions() as observer:assert getset(observer,'tasks_enabled')=='0'
    def quota(s):events.append('quota');return dependencies.transcription_quota(s)
    application=SettingsService(replace(dependencies,rotate_audio_cache=rotate,transcription_quota=quota))
    with settings.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'));commit=s.commit
        def record_commit():events.append('commit');commit()
        monkeypatch.setattr(s,'commit',record_commit)
        result=application.settings_save({'tasks_enabled':False},u=user,s=s)
    assert result['ok'] is True and events==['commit','rotate','quota']


def test_commit_failure_rolls_back_settings_tariff_and_charge_before_rotation(settings,monkeypatch):
    from app import main as legacy
    payload=tariff(settings,transcription_fixed_monthly_payment='12.50',
                   transcription_next_renewal_date=legacy._msk_today().isoformat(),tasks_enabled=False)
    with settings.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'))
        def fail_commit():
            s.flush();raise RuntimeError('commit unavailable')
        monkeypatch.setattr(s,'commit',fail_commit)
        with pytest.raises(RuntimeError,match='commit unavailable'):settings.service.settings_save(payload,u=user,s=s)
    with settings.sessions() as s:
        account=s.get(TranscriptionBillingAccount,1)
        assert account.balance==100 and account.package_price==30 and account.used_seconds==1000
        assert queries.setting(s,'tasks_enabled') is None
        assert s.scalar(select(func.count(BillingTransaction.id)))==0
    settings.rotate.assert_not_called()


def test_rotation_failure_preserves_already_committed_settings(settings):
    settings.rotate.side_effect=RuntimeError('rotation unavailable')
    with pytest.raises(RuntimeError,match='rotation unavailable'):
        settings.client.post('/api/settings',json={'tasks_enabled':False})
    with settings.sessions() as s:assert getset(s,'tasks_enabled')=='0'


def test_supervisor_direct_save_does_not_invoke_admin_side_effects(settings):
    quota=Mock(side_effect=AssertionError('unexpected quota'))
    rotate=Mock(side_effect=AssertionError('unexpected rotation'))
    application=SettingsService(replace(settings.service.dependencies,transcription_quota=quota,rotate_audio_cache=rotate))
    with settings.sessions() as s:
        user=s.scalar(select(User).where(User.role=='supervisor'))
        assert application.settings_save({'system_enabled':True,'prompt_intro':'  Greeting  '},u=user,s=s)=={'ok':True}
    with settings.sessions() as s:
        assert getset(s,'system_enabled')=='0' and getset(s,'prompt_intro')=='Greeting'
    quota.assert_not_called();rotate.assert_not_called()
