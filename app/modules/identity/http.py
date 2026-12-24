"""Identity request/cookie adapters; authorization dependencies stay in auth.py."""
import os
from fastapi.responses import JSONResponse
from . import activity
from .auth import token
from .sessions import login_values


def login(web_sessions,request,payload,s):
    email,password=login_values(payload)
    key=web_sessions.login_rate_key(request,email)
    u=web_sessions.login_credentials(email,password,key,s)
    activity.add_activity(s,u,'login',request,section='auth',path='/login')
    secure=os.getenv('COOKIE_SECURE','1')!='0'
    r=JSONResponse({'ok':True,'user':{'id':u.id,'name':u.name,'role':u.role}})
    r.set_cookie('session',token(u),httponly=True,secure=secure,samesite='lax',max_age=604800)
    return r


def logout(request,u,s):
    activity.add_activity(s,u,'logout',request,section='auth',path='/logout')
    r=JSONResponse({'ok':True})
    r.delete_cookie('session',secure=os.getenv('COOKIE_SECURE','1')!='0',samesite='lax')
    return r


def activity_view(request,p,u,s):
    path,action,section,entity_type,entity_id=activity.view_details(p)
    activity.add_activity(s,u,action,request,section,entity_type,entity_id,path)
    return {'ok':True}
