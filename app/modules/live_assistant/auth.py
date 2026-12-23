"""Desktop credentials and the shared web/desktop login attempt window."""
import time
from datetime import datetime, timedelta, timezone
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.config import SECRET
from app.core.database import db
from app.modules.identity.models import User
from app.modules.identity.auth import pverify


def _live_agent_user(auth:str,s:Session):
    if not auth.startswith('Bearer '): raise HTTPException(401)
    try:
        claims=jwt.decode(auth[7:],SECRET,algorithms=['HS256'])
        if claims.get('purpose')!='live-agent': raise ValueError()
        user=s.get(User,int(claims['sub']))
    except Exception: raise HTTPException(401)
    if not user or not user.active or not user.operator_id: raise HTTPException(403)
    return user


class LiveAgentAuth:
    def __init__(self, *, login_rate_key, login_attempts):
        self.login_rate_key = login_rate_key
        self.login_attempts = login_attempts

    def live_agent_login(self,request:Request,p:dict,s:Session=Depends(db)):
        email=str(p.get('email') or '').strip()
        password=str(p.get('password') or '')
        key=self.login_rate_key(request,email); now=time.time()
        attempts=[ts for ts in self.login_attempts.get(key,[]) if now-ts<300]
        if len(attempts)>=10: raise HTTPException(429,'Слишком много попыток входа')
        user=s.scalar(select(User).where(func.lower(User.email)==email.lower()))
        if not user or not pverify(password,user.password_hash):
            self.login_attempts[key]=attempts+[now]
            raise HTTPException(401,'Неверный логин или пароль')
        if not user.active or not user.operator_id: raise HTTPException(403,'Учётная запись не привязана к сотруднику телефонии')
        self.login_attempts.pop(key,None)
        credential=jwt.encode({'sub':str(user.id),'purpose':'live-agent',
                               'exp':datetime.now(timezone.utc)+timedelta(hours=12)},SECRET,algorithm='HS256')
        return {'token':credential,'name':user.name,'operator_id':user.operator_id}
