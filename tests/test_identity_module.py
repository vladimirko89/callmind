"""Identity API and stored account compatibility on SQLite/PostgreSQL."""
import json
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, func, delete

from app.core.database import db
from app.modules.identity import auth, access, activity, rate_limit
from app.modules.identity.api import create_router
from app.modules.identity.bootstrap import ensure_initial_admin
from app.modules.identity.models import User, ActivityLog
from app.modules.identity.profile import IdentityProfile
from app.modules.identity.sessions import WebSessions
from app.modules.live_assistant.api import create_router as create_live_router
from app.modules.live_assistant.auth import LiveAgentAuth
from app.modules.live_assistant.streaming import LiveStream
from app.modules.calls.models import ClientNote
from app.modules.billing.models import TranscriptionBillingAccount
from app.modules.settings.service import setset, feature_enabled
from test_reports_module import reports


@pytest.fixture
def identity(reports):
    with reports.sessions() as s:
        rows=s.scalars(select(User)).all()
        for row in rows: row.password_hash=auth.phash('identity-test-password')
        analyst=next(row for row in rows if row.role=='analyst');analyst.operator_id=reports.ids.anna
        s.commit();ids={row.role:row.id for row in rows}
    attempts={};web=WebSessions(login_attempts=attempts)
    profile=IdentityProfile(conversion_enabled=lambda s:feature_enabled(s,'conversion_enabled'))
    desktop=LiveAgentAuth(login_rate_key=rate_limit._login_rate_key,login_attempts=attempts)
    stream=LiveStream(generate_advice=AsyncMock(),session_factory=reports.sessions)
    app=FastAPI();app.include_router(create_router(web,profile));app.include_router(create_live_router(desktop,stream))
    def session_dependency():
        with reports.sessions() as s:yield s
    app.dependency_overrides[db]=session_dependency
    client=TestClient(app,base_url='https://example.test');client.cookies.set('session',reports.tokens['admin'])
    try:yield SimpleNamespace(client=client,sessions=reports.sessions,ids=ids,tokens=reports.tokens,
                             attempts=attempts,op=reports.ids.anna,app=app)
    finally:client.close()


def as_role(identity,role):
    identity.client.cookies.clear();identity.client.cookies.set('session',identity.tokens[role])


def login(identity,email='analyst@example.test',password='identity-test-password',path='/api/login'):
    return identity.client.post(path,json={'email':email,'password':password})


def create(identity,**values):
    return identity.client.post('/api/users',json={'email':'new@example.test','name':'New user',**values})


def test_routes_models_and_shared_login_state():
    from app import main as m, models
    routes=[r for r in m.app.routes if getattr(getattr(r,'endpoint',None),'__module__','')=='app.modules.identity.api']
    assert len(routes)==11 and len({(r.path,tuple(sorted(r.methods))) for r in routes})==11
    assert m.User is models.User is auth.User is User
    assert m.ActivityLog is models.ActivityLog is activity.ActivityLog is ActivityLog
    assert m.current_user is auth.current_user and m.user_permissions is access.user_permissions
    assert m._LOGIN_ATTEMPTS is rate_limit._LOGIN_ATTEMPTS is m.identity_sessions.login_attempts is m.live_agent_auth.login_attempts
    assert m._login_rate_key is m.identity_sessions.login_rate_key is m.live_agent_auth.login_rate_key


@pytest.mark.parametrize('secure',['1','0'])
def test_login_logout_cookie_attributes_and_activity(identity,monkeypatch,secure):
    monkeypatch.setenv('COOKIE_SECURE',secure);identity.client.cookies.clear()
    response=login(identity,email=' ADMIN@EXAMPLE.TEST ')
    assert response.status_code==200 and response.json()=={'ok':True,'user':{'id':identity.ids['admin'],'name':'admin','role':'admin'}}
    cookie=response.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'Max-Age=604800' in cookie and 'SameSite=lax' in cookie and 'Path=/' in cookie
    assert ('Secure' in cookie)==(secure=='1')
    assert identity.client.get('/api/me').json()['id']==identity.ids['admin']
    response=identity.client.post('/api/logout')
    assert response.json()=={'ok':True} and 'Max-Age=0' in response.headers['set-cookie']
    assert identity.client.get('/api/me').status_code==401
    with identity.sessions() as s:
        logs=s.scalars(select(ActivityLog).order_by(ActivityLog.id)).all()
        assert [(r.action,r.section,r.path) for r in logs]==[('login','auth','/login'),('logout','auth','/logout')]
        assert all(r.user_id==identity.ids['admin'] and r.user_email=='admin@example.test' for r in logs)


def test_web_and_desktop_share_attempts_and_success_resets_window(identity):
    for path in ['/api/login']*5+['/api/live/agent/login']*5:
        assert login(identity,email=' ANALYST@example.test ',password='wrong',path=path).status_code==401
    for path in ['/api/login','/api/live/agent/login']:
        assert login(identity,path=path).status_code==429
    key=next(iter(identity.attempts));identity.attempts[key]=[0]
    assert login(identity,path='/api/live/agent/login').status_code==200
    assert not identity.attempts
    assert login(identity,password='wrong').status_code==401
    assert login(identity).status_code==200 and not identity.attempts


def test_login_validation_inactive_and_stored_session_lookup(identity):
    for payload in [{},{'email':'admin@example.test'},{'password':'password'}]:
        assert identity.client.post('/api/login',json=payload).status_code==422
    assert login(identity,email='absent@example.test').status_code==401
    with identity.sessions() as s:s.get(User,identity.ids['analyst']).active=False;s.commit()
    assert login(identity).status_code==403
    as_role(identity,'analyst');assert identity.client.get('/api/me').status_code==401
    identity.client.cookies.clear();identity.client.cookies.set('session','invalid-session')
    assert identity.client.get('/api/me').status_code==401


def test_profile_preserves_features_permissions_and_billing_visibility(identity):
    with identity.sessions() as s:
        for key,value in {'research_enabled':'1','conversion_enabled':'0','tasks_enabled':'0','historical_reports_enabled':'1','microphones_enabled':'1'}.items():setset(s,key,value)
        account=s.get(TranscriptionBillingAccount,1);account.package_price=Decimal('100');account.balance=Decimal('14.99');s.commit()
    for role in ['admin','supervisor','analyst']:
        as_role(identity,role);response=identity.client.get('/api/me');assert response.status_code==200
        result=response.json()
        assert result['role']==role and result['app_version'].startswith('v')
        assert result['features']=={'knowledge':False,'research':role!='analyst','conversion':False,'tasks':False,'historical_reports':True,'microphones':False,'live':False}
        if role=='analyst':
            assert result['permissions']['operator_ids']==[identity.op]
            assert not any(key.startswith('billing_') for key in result)
        else:
            assert result['billing_balance']==14.99 and result['billing_package_price']==100
            assert result['billing_configured'] is True and result['billing_low_balance'] is True
    with identity.sessions() as s:s.get(TranscriptionBillingAccount,1).balance=Decimal('15');s.commit()
    as_role(identity,'admin');assert identity.client.get('/api/me').json()['billing_low_balance'] is False


def test_create_and_catalog_normalize_permissions(identity):
    response=create(identity,permissions={'operator_ids':[identity.op,str(identity.op),999999],
        'sections':{'calls':False,'unknown':True},'listen_audio':False,'manage_tasks':False})
    assert response.status_code==200;uid=response.json()['id']
    rows=identity.client.get('/api/users').json()
    assert [r['name'] for r in rows]==sorted(r['name'] for r in rows)
    row=next(r for r in rows if r['id']==uid)
    assert row['role']=='analyst' and row['active'] is True and row['operator_id'] is None
    assert row['permissions']['operator_ids']==[identity.op] and row['permissions']['sections']['calls'] is False
    assert 'unknown' not in row['permissions']['sections'] and row['permissions']['listen_audio'] is False
    with identity.sessions() as s:assert auth.pverify('ChangeMe123',s.get(User,uid).password_hash)
    assert create(identity,email='bad@example.test',role='owner').status_code==422
    assert create(identity,email='bad@example.test',permissions={'operator_ids':['bad']}).status_code==422
    assert create(identity,email='boss@example.test',role='supervisor',password='explicit-password').status_code==200


def test_supervisor_management_boundaries(identity):
    as_role(identity,'supervisor')
    assert identity.client.get('/api/users').status_code==200
    for role in ['admin','supervisor']:assert create(identity,role=role).status_code==403
    uid=create(identity).json()['id']
    assert identity.client.patch(f'/api/users/{uid}',json={'name':'Renamed','permissions':{'manage_favorites':False},'password':'changed-password'}).status_code==200
    assert identity.client.patch(f'/api/users/{uid}',json={'role':'admin'}).status_code==403
    assert identity.client.patch(f'/api/users/{uid}',json={'operator_id':None}).status_code==403
    assert identity.client.post(f'/api/users/{uid}/password',json={'password':'reset-password'}).status_code==403
    assert identity.client.patch(f'/api/users/{identity.ids["admin"]}',json={'name':'No'}).status_code==403
    assert identity.client.delete(f'/api/users/{identity.ids["admin"]}').status_code==403
    assert identity.client.delete(f'/api/users/{uid}').json()=={'ok':True}
    as_role(identity,'analyst')
    assert identity.client.get('/api/users').status_code==403 and create(identity).status_code==403
    assert identity.client.patch(f'/api/users/{identity.ids["analyst"]}',json={'name':'No'}).status_code==403
    assert identity.client.delete(f'/api/users/{identity.ids["admin"]}').status_code==403


def test_role_changes_self_guards_and_existing_cookie_revalidation(identity):
    admin=identity.ids['admin'];analyst=identity.ids['analyst']
    assert identity.client.patch(f'/api/users/{admin}',json={'role':'analyst'}).status_code==400
    assert identity.client.delete(f'/api/users/{admin}').status_code==400
    assert identity.client.patch(f'/api/users/{analyst}',json={'role':'owner'}).status_code==422
    assert identity.client.patch(f'/api/users/{analyst}',json={'role':'supervisor'}).status_code==200
    as_role(identity,'analyst')
    assert identity.client.get('/api/me').json()['role']=='supervisor'
    assert identity.client.get('/api/users').status_code==200
    as_role(identity,'admin')
    assert identity.client.patch(f'/api/users/{analyst}',json={'role':'analyst','permissions':{'sections':{'calls':False}}}).status_code==200
    as_role(identity,'analyst')
    assert identity.client.get('/api/me').json()['permissions']['sections']['calls'] is False
    assert identity.client.get('/api/users').status_code==403


def test_operator_mapping_conflict_validation_and_unlink(identity):
    uid=create(identity).json()['id']
    for operator in ['401',999999]:
        assert identity.client.patch(f'/api/users/{uid}',json={'operator_id':operator}).status_code==422
    assert identity.client.patch(f'/api/users/{uid}',json={'operator_id':identity.op}).status_code==409
    analyst=identity.ids['analyst']
    assert identity.client.patch(f'/api/users/{analyst}',json={'operator_id':identity.op}).status_code==200
    assert identity.client.patch(f'/api/users/{analyst}',json={'operator_id':None}).status_code==200
    assert identity.client.patch(f'/api/users/{uid}',json={'operator_id':identity.op}).status_code==200
    with identity.sessions() as s:
        assert s.get(User,uid).operator_id==identity.op and s.get(User,analyst).operator_id is None


def test_password_reset_and_change_preserve_session_behavior(identity):
    uid=identity.ids['analyst']
    assert identity.client.post(f'/api/users/{uid}/password',json={'password':'short'}).status_code==400
    assert identity.client.post(f'/api/users/{uid}/password',json={'password':'  reset-password  '}).json()=={'ok':True}
    assert login(identity).status_code==401
    assert login(identity,password='reset-password').status_code==200
    assert identity.client.post('/api/me/password',json={'old_password':'wrong','new_password':'new-password'}).status_code==400
    assert identity.client.post('/api/me/password',json={'old_password':'reset-password','new_password':'short'}).status_code==400
    assert identity.client.post('/api/me/password',json={'old_password':'reset-password','new_password':'  new-password  '}).json()=={'ok':True}
    as_role(identity,'analyst');assert identity.client.get('/api/me').status_code==200
    assert login(identity,password='reset-password').status_code==401
    assert login(identity,password='new-password').status_code==200


def test_delete_detaches_client_notes_preserves_audit_and_rejects_old_cookie(identity):
    uid=identity.ids['analyst']
    with identity.sessions() as s:
        s.add(ClientNote(phone='79990000001',note='Preserve note',user_id=uid))
        s.add(ActivityLog(user_id=uid,user_name='analyst',user_email='analyst@example.test',action='open_section'));s.commit()
    assert identity.client.delete(f'/api/users/{uid}').json()=={'ok':True}
    with identity.sessions() as s:
        assert s.scalar(select(ClientNote)).user_id is None
        assert s.scalar(select(ActivityLog)).user_name=='analyst'
    as_role(identity,'analyst');assert identity.client.get('/api/me').status_code==401


def test_missing_users_keep_not_found_responses(identity):
    assert identity.client.patch('/api/users/999999',json={}).status_code==404
    assert identity.client.delete('/api/users/999999').status_code==404
    assert identity.client.post('/api/users/999999/password',json={'password':'password'}).status_code==404


def test_activity_views_filters_pagination_and_roles(identity):
    as_role(identity,'analyst')
    assert identity.client.post('/api/activity/view',json={'path':'/settings'}).status_code==422
    response=identity.client.post('/api/activity/view',json={'path':'/app/analytics/operator/25?period=month'},headers={'x-forwarded-for':'192.0.2.10, 192.0.2.11'})
    assert response.json()=={'ok':True}
    assert identity.client.get('/api/activity-logs').status_code==403
    with identity.sessions() as s:
        row=s.scalar(select(ActivityLog));row.created_at=datetime(2026,1,5,10)
        s.add_all([ActivityLog(user_id=identity.ids['admin'],user_name='admin',action='login',section='auth',created_at=datetime(2026,1,6)) for _ in range(12)])
        s.commit()
    as_role(identity,'admin')
    params={'user_id':identity.ids['analyst'],'section':'operators','action':'open_operator','date_from':'2026-01-05','date_to':'2026-01-05','q':'192.0.2.10'}
    result=identity.client.get('/api/activity-logs',params=params).json()
    assert result['total']==1 and result['retention_days']==60
    row=result['items'][0];assert row['entity_type']=='operator' and row['entity_id']=='25' and row['ip_address']=='192.0.2.10'
    assert row['created_at'].startswith('2026-01-05T13:00:00')
    page=identity.client.get('/api/activity-logs?page=999&page_size=1').json()
    assert (page['page'],page['page_size'],page['pages'],page['total'])==(2,10,2,13)
    assert len(page['items'])==3 and len(page['users'])==3
    assert identity.client.get('/api/activity-logs?date_from=invalid').status_code==422
    as_role(identity,'supervisor');assert identity.client.get('/api/activity-logs').status_code==403


def test_first_admin_requires_configuration_and_is_idempotent(identity,monkeypatch):
    with identity.sessions() as s:
        s.execute(delete(User));s.commit()
        monkeypatch.setenv('INITIAL_ADMIN_PASSWORD','too-short')
        with pytest.raises(RuntimeError,match='INITIAL_ADMIN_PASSWORD'):ensure_initial_admin(s)
        assert s.scalar(select(func.count(User.id)))==0
        monkeypatch.setenv('INITIAL_ADMIN_EMAIL','initial@example.test')
        monkeypatch.setenv('INITIAL_ADMIN_PASSWORD','initial-test-password')
        ensure_initial_admin(s);first=s.scalar(select(User));saved_hash=first.password_hash
        assert first.email=='initial@example.test' and first.role=='admin' and auth.pverify('initial-test-password',saved_hash)
        monkeypatch.delenv('INITIAL_ADMIN_PASSWORD')
        ensure_initial_admin(s)
        assert s.scalar(select(func.count(User.id)))==1 and s.get(User,first.id).password_hash==saved_hash


def test_existing_non_admin_also_prevents_bootstrap_account_creation(identity,monkeypatch):
    monkeypatch.delenv('INITIAL_ADMIN_PASSWORD',raising=False)
    with identity.sessions() as s:
        s.execute(delete(User).where(User.role!='analyst'));s.commit();ensure_initial_admin(s)
        assert s.scalar(select(func.count(User.id)))==1 and s.scalar(select(User)).role=='analyst'



def test_login_application_accepts_values_and_resets_shared_attempts(identity):
    from fastapi import HTTPException
    attempts={};web=WebSessions(login_attempts=attempts)
    with identity.sessions() as s:
        with pytest.raises(HTTPException) as caught:
            web.login_credentials('analyst@example.test','wrong','application-key',s)
        assert caught.value.status_code==401 and len(attempts['application-key'])==1
        user=web.login_credentials('ANALYST@example.test','identity-test-password','application-key',s)
        assert user.id==identity.ids['analyst'] and not attempts
        assert s.scalar(select(func.count(ActivityLog.id)))==0


def test_login_cookie_survives_audit_storage_failure(identity,monkeypatch):
    from app.modules.identity import queries
    original=queries.add
    def fail_audit(s, entity):
        if isinstance(entity,ActivityLog): raise RuntimeError('audit unavailable')
        return original(s,entity)
    monkeypatch.setattr(queries,'add',fail_audit)
    response=login(identity)
    assert response.status_code==200 and 'session=' in response.headers['set-cookie']
    assert identity.client.get('/api/me').json()['id']==identity.ids['analyst']
    with identity.sessions() as s:
        assert s.scalar(select(func.count(ActivityLog.id)))==0


def test_user_delete_failure_rolls_back_note_detachment(identity,monkeypatch):
    from app.modules.identity import users
    uid=identity.ids['analyst']
    with identity.sessions() as s:
        note=ClientNote(phone='79990000002',note='Keep ownership',user_id=uid)
        s.add(note);s.commit();note_id=note.id
    with identity.sessions() as s:
        def fail(): raise RuntimeError('commit unavailable')
        monkeypatch.setattr(s,'commit',fail)
        with pytest.raises(RuntimeError,match='commit unavailable'):
            users.user_delete(uid,u=s.get(User,identity.ids['admin']),s=s)
    with identity.sessions() as s:
        assert s.get(User,uid) is not None
        assert s.get(ClientNote,note_id).user_id==uid


def test_activity_application_records_values_with_existing_limits(identity):
    with identity.sessions() as s:
        user=s.get(User,identity.ids['admin'])
        activity.record_activity(s,user,'a'*50,'192.0.2.22',section='s'*50,
                                 entity_type='e'*50,entity_id='i'*130,path='/'+'p'*600)
    with identity.sessions() as s:
        row=s.scalar(select(ActivityLog))
        assert (len(row.action),len(row.section),len(row.entity_type),len(row.entity_id),len(row.path))==(40,40,40,120,500)
        assert row.ip_address=='192.0.2.22' and row.user_email=='admin@example.test'
