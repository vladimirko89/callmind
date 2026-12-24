"""Session authentication and role dependencies."""
import os
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from app.core.config import SECRET
from app.core.database import db
from .models import User
from . import queries

def phash(p):
    salt=os.urandom(16); dk=hashlib.pbkdf2_hmac('sha256',p.encode(),salt,120000); return salt.hex()+':'+dk.hex()

def pverify(p,h):
    try:
        s,d=h.split(':'); return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(s),120000).hex(),d)
    except: return False

def token(user): return jwt.encode({'sub':str(user.id),'role':user.role,'exp':datetime.now(timezone.utc)+timedelta(days=7)},SECRET,algorithm='HS256')

def current_user(request:Request, s:Session=Depends(db)):
    return session_user(request.cookies.get('session'),s)


def session_user(t,s:Session):
    if not t: raise HTTPException(401)
    try: uid=int(jwt.decode(t,SECRET,algorithms=['HS256'])['sub'])
    except: raise HTTPException(401)
    u=queries.user(s,uid)
    if not u or not u.active: raise HTTPException(401)
    return u

def admin(u:User=Depends(current_user)):
    if u.role!='admin': raise HTTPException(403)
    return u

def manager(u:User=Depends(current_user)):
    if u.role not in ('admin','supervisor'): raise HTTPException(403)
    return u
