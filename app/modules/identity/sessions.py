"""Existing web login/logout and session cookie behavior."""
import time
from fastapi import Depends, HTTPException, Request
from . import queries
from sqlalchemy.orm import Session
from app.core.database import db
from .models import User
from .auth import current_user, pverify, token
from .activity import add_activity
from .rate_limit import _login_rate_key, _LOGIN_ATTEMPTS


def logout(request:Request,u:User=Depends(current_user),s:Session=Depends(db)):
    from . import http
    return http.logout(request,u,s)


def login_values(payload):
    email=(payload.get('email') or '').strip()
    password=payload.get('password') or ''
    if not email or not password: raise HTTPException(422,'Введите e-mail и пароль')
    return email,password



class WebSessions:
    def __init__(self, *, login_rate_key=_login_rate_key, login_attempts=_LOGIN_ATTEMPTS):
        self.login_rate_key = login_rate_key
        self.login_attempts = login_attempts

    def login(self,request:Request,payload:dict,s:Session=Depends(db)):
        from . import http
        return http.login(self,request,payload,s)

    def login_credentials(self,email,password,key,s:Session):
        now=time.time(); window=300; limit=10
        attempts=[ts for ts in self.login_attempts.get(key,[]) if now-ts<window]
        if len(attempts)>=limit: raise HTTPException(429,'Слишком много попыток входа. Повторите через несколько минут')
        u=queries.user_by_email(s,email)
        if not u or not pverify(password,u.password_hash):
            attempts.append(now); self.login_attempts[key]=attempts
            raise HTTPException(401,'Неверный логин или пароль')
        if not u.active: raise HTTPException(403,'Учётная запись отключена. Обратитесь к администратору')
        self.login_attempts.pop(key,None)
        return u
