"""Existing web login/logout and session cookie behavior."""
import os
import time
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import db
from .models import User
from .auth import current_user, pverify, token
from .activity import add_activity
from .rate_limit import _login_rate_key, _LOGIN_ATTEMPTS


def logout(request:Request,u:User=Depends(current_user),s:Session=Depends(db)):
    add_activity(s,u,'logout',request,section='auth',path='/logout')
    r=JSONResponse({'ok':True}); r.delete_cookie('session',secure=os.getenv('COOKIE_SECURE','1')!='0',samesite='lax'); return r


class WebSessions:
    def __init__(self, *, login_rate_key=_login_rate_key, login_attempts=_LOGIN_ATTEMPTS):
        self.login_rate_key = login_rate_key
        self.login_attempts = login_attempts

    def login(self,request:Request,payload:dict,s:Session=Depends(db)):
        email=(payload.get('email') or '').strip()
        password=payload.get('password') or ''
        if not email or not password: raise HTTPException(422,'Введите e-mail и пароль')
        key=self.login_rate_key(request,email); now=time.time(); window=300; limit=10
        attempts=[ts for ts in self.login_attempts.get(key,[]) if now-ts<window]
        if len(attempts)>=limit: raise HTTPException(429,'Слишком много попыток входа. Повторите через несколько минут')
        u=s.scalar(select(User).where(func.lower(User.email)==email.lower()))
        if not u or not pverify(payload.get('password',''),u.password_hash):
            attempts.append(now); self.login_attempts[key]=attempts
            raise HTTPException(401,'Неверный логин или пароль')
        if not u.active: raise HTTPException(403,'Учётная запись отключена. Обратитесь к администратору')
        self.login_attempts.pop(key,None)
        add_activity(s,u,'login',request,section='auth',path='/login')
        secure=os.getenv('COOKIE_SECURE','1')!='0'
        r=JSONResponse({'ok':True,'user':{'id':u.id,'name':u.name,'role':u.role}}); r.set_cookie('session',token(u),httponly=True,secure=secure,samesite='lax',max_age=604800); return r
