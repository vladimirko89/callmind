"""Existing device credentials and activation lifecycle."""
import hashlib
import hmac
import re
import uuid
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException, Request
from . import queries
from sqlalchemy.orm import Session
from app.core.config import SECRET
from app.core.database import db
from .models import MicrophonePoint
from .policy import microphones_enabled
from .constants import MICROPHONE_ACTIVATION_TTL_HOURS


def _microphone_secret_hash(value:str):
    return hmac.new(SECRET.encode('utf-8'),str(value).encode('utf-8'),hashlib.sha256).hexdigest()

def _new_microphone_activation():
    raw=uuid.uuid4().hex[:12].upper()
    return '-'.join(raw[i:i+4] for i in range(0,12,4))

def _issue_microphone_token(point:MicrophonePoint):
    token_id=uuid.uuid4().hex[:16]; secret=uuid.uuid4().hex+uuid.uuid4().hex
    token=f'cmic.{token_id}.{secret}'
    point.token_id=token_id; point.token_hash=_microphone_secret_hash(token); point.updated_at=datetime.utcnow()
    return token

def _clear_microphone_connection(point:MicrophonePoint):
    point.token_id=None; point.token_hash=''; point.device_id=''; point.app_version=''; point.last_seen_at=None
    point.updated_at=datetime.utcnow()

def microphone_device(request:Request,s:Session=Depends(db)):
    return authenticate_device(request.headers.get('authorization'),s)


def authenticate_device(authorization, s):
    if not microphones_enabled(s): raise HTTPException(503,'Функционал микрофонов отключён администратором')
    header=(authorization or '').strip()
    if not header.lower().startswith('bearer '): raise HTTPException(401,'Требуется токен микрофона')
    token=header[7:].strip(); parts=token.split('.',2)
    if len(parts)!=3 or parts[0]!='cmic' or not re.fullmatch(r'[a-f0-9]{16}',parts[1]): raise HTTPException(401,'Некорректный токен микрофона')
    point=queries.token_point(s,parts[1])
    if not point or not point.active or not point.token_hash or not hmac.compare_digest(point.token_hash,_microphone_secret_hash(token)):
        raise HTTPException(401,'Токен микрофона недействителен')
    point.last_seen_at=datetime.utcnow(); point.updated_at=datetime.utcnow(); s.commit()
    return point

def _set_microphone_activation(point:MicrophonePoint):
    code=_new_microphone_activation(); point.activation_hash=_microphone_secret_hash(code)
    point.activation_expires_at=datetime.utcnow()+timedelta(hours=MICROPHONE_ACTIVATION_TTL_HOURS)
    point.token_id=None; point.token_hash=''; point.device_id=''; point.app_version=''; point.last_seen_at=None; point.updated_at=datetime.utcnow()
    return code
