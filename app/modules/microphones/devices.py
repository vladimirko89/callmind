"""Point administration and the existing device-facing protocol."""
from datetime import datetime
from fastapi import HTTPException, Request
from sqlalchemy.orm import Session
from app.core.config import APP_VERSION
from app.core.values import msk_iso
from app.modules.settings.service import require_feature, public_base_url
from . import queries
from .models import MicrophonePoint, MicrophoneRecording, MicrophoneConversation
from .auth import microphone_device, _set_microphone_activation, _microphone_secret_hash, _issue_microphone_token, _clear_microphone_connection
from .policy import microphones_enabled, microphone_conversation_gap, microphone_speech_end_silence
from .constants import MICROPHONE_MAX_UPLOAD_BYTES
from .payloads import _microphone_recording_payload
from .retention import _microphone_data_is_busy, _delete_microphone_data


def _microphone_activation_payload(point:MicrophonePoint,code:str,s:Session):
    return {'id':point.id,'name':point.name,'active':point.active,'activation_code':code,
            'activation_expires_at':msk_iso(point.activation_expires_at),'server_url':public_base_url(s)}

def microphone_create(p:dict,u=None,s:Session=None):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    name=str(p.get('name') or '').strip()
    if not name or len(name)>160: raise HTTPException(422,'Название точки должно содержать от 1 до 160 символов')
    if queries.point_named(s,name): raise HTTPException(409,'Точка с таким названием уже существует')
    point=MicrophonePoint(name=name,active=True); code=_set_microphone_activation(point); queries.add(s,point); s.commit(); s.refresh(point)
    return _microphone_activation_payload(point,code,s)

def microphone_update(point_id:int,p:dict,u=None,s:Session=None):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    point=queries.point(s,point_id)
    if not point: raise HTTPException(404,'Точка микрофона не найдена')
    if 'name' in p:
        name=str(p.get('name') or '').strip()
        if not name or len(name)>160: raise HTTPException(422,'Название точки должно содержать от 1 до 160 символов')
        duplicate=queries.point_named(s,name,point.id)
        if duplicate: raise HTTPException(409,'Точка с таким названием уже существует')
        point.name=name
    if 'active' in p:
        point.active=bool(p['active'])
        if not point.active: point.token_id=None; point.token_hash=''; point.activation_hash=''; point.activation_expires_at=None
    point.updated_at=datetime.utcnow(); s.commit()
    return {'ok':True,'id':point.id,'name':point.name,'active':point.active}

def delete_microphone_point(point_id:int,u=None,s:Session=None):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    point=queries.point(s,point_id)
    if not point: raise HTTPException(404,'Точка микрофона не найдена')
    conversation_ids=queries.point_conversation_ids(s,point_id)
    recording_ids=queries.point_recording_ids(s,point_id)
    if _microphone_data_is_busy(s,conversation_ids,recording_ids):
        raise HTTPException(409,'Дождитесь завершения текущей обработки разговоров этой точки')
    _delete_microphone_data(s,conversation_ids,recording_ids)
    queries.delete_point(s,point); s.commit()
    return {'ok':True,'id':point_id,'conversations_deleted':len(conversation_ids),
            'recordings_deleted':len(recording_ids),'billing_history_preserved':True}


def microphone_point_delete(point_id:int,request:Request,u=None,s:Session=None):
    from . import http
    return http.microphone_point_delete(point_id,request,u=u,s=s)


def microphone_activation_code(point_id:int,u=None,s:Session=None):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    point=queries.point(s,point_id)
    if not point: raise HTTPException(404,'Точка микрофона не найдена')
    point.active=True; code=_set_microphone_activation(point); s.commit()
    return _microphone_activation_payload(point,code,s)

def microphone_activate(p:dict,s:Session=None):
    if not microphones_enabled(s): raise HTTPException(503,'Функционал микрофонов отключён администратором')
    code=str(p.get('activation_code') or '').strip().upper(); device_id=str(p.get('device_id') or '').strip(); app_version=str(p.get('app_version') or '').strip()
    if not code or not device_id or len(device_id)>160 or len(app_version)>40: raise HTTPException(422,'Укажите код подключения и идентификатор устройства')
    point=queries.activation_point(s,_microphone_secret_hash(code))
    if not point or not point.active or not point.activation_expires_at or point.activation_expires_at<datetime.utcnow(): raise HTTPException(401,'Код подключения недействителен или истёк')
    token_value=_issue_microphone_token(point); point.device_id=device_id; point.app_version=app_version; point.last_seen_at=datetime.utcnow(); point.activation_hash=''; point.activation_expires_at=None; s.commit()
    return {'ok':True,'token':token_value,'point':{'id':point.id,'name':point.name},'server_time':datetime.utcnow().isoformat()+'Z'}

async def microphone_public_status():
    return {'ok':True,'service':'CallMind','app_version':APP_VERSION}

def microphone_device_config(point:MicrophonePoint=None,s:Session=None):
    return {'point':{'id':point.id,'name':point.name},'max_upload_bytes':MICROPHONE_MAX_UPLOAD_BYTES,
            'allowed_extensions':['.wav','.mp3','.m4a','.ogg','.flac','.webm'],
            'speech_end_silence_seconds':microphone_speech_end_silence(s),
            'conversation_gap_seconds':microphone_conversation_gap(s)}

def microphone_heartbeat(p:dict,point:MicrophonePoint=None,s:Session=None):
    version=str(p.get('app_version') or '').strip()
    if version: point.app_version=version[:40]
    point.last_seen_at=datetime.utcnow(); point.updated_at=datetime.utcnow(); s.commit()
    return {'ok':True,'point_id':point.id,'server_time':datetime.utcnow().isoformat()+'Z'}

def microphone_device_disconnect(point:MicrophonePoint=None,s:Session=None):
    point_id=point.id; _clear_microphone_connection(point); s.commit()
    return {'ok':True,'point_id':point_id,'data_preserved':True}

def microphone_device_recording(external_id:str,point:MicrophonePoint=None,s:Session=None):
    recording=queries.device_recording(s,point.id,external_id)
    if not recording: raise HTTPException(404,'Запись не найдена')
    return _microphone_recording_payload(recording,point.name)
