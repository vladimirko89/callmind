"""Unchanged microphone HTTP signatures and shared role/device dependencies."""
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import admin, manager
from .models import MicrophonePoint
from .auth import microphone_device
from . import devices, service

def create_router(uploads):
    router = APIRouter()

    @router.get('/api/microphones/settings')
    def microphone_settings(u=Depends(manager),s:Session=Depends(db)):
        return service.microphone_settings(u=u, s=s)

    @router.post('/api/microphones/settings')
    def microphone_settings_save(p:dict,u=Depends(admin),s:Session=Depends(db)):
        return service.microphone_settings_save(p=p, u=u, s=s)

    @router.get('/api/microphones')
    def microphones_list(page:int=1,page_size:int=25,point_id:int=0,q:str='',date_from:str='',date_to:str='',
                     status:str='',sentiment:str='',include_no_speech:bool=False,
                     min_duration:int=0,max_duration:int=0,mode:str='conversations',u=Depends(manager),s:Session=Depends(db)):
        return service.microphones_list(page=page, page_size=page_size, point_id=point_id, q=q, date_from=date_from, date_to=date_to, status=status, sentiment=sentiment, include_no_speech=include_no_speech, min_duration=min_duration, max_duration=max_duration, mode=mode, u=u, s=s)

    @router.get('/api/microphones/client/download')
    def microphone_client_download(u=Depends(manager)):
        return service.microphone_client_download(u=u)

    @router.post('/api/microphones')
    def microphone_create(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return devices.microphone_create(p=p, u=u, s=s)

    @router.patch('/api/microphones/{point_id}')
    def microphone_update(point_id:int,p:dict,u=Depends(manager),s:Session=Depends(db)):
        return devices.microphone_update(point_id=point_id, p=p, u=u, s=s)

    @router.delete('/api/microphones/{point_id}')
    def microphone_point_delete(point_id:int,request:Request,u=Depends(admin),s:Session=Depends(db)):
        return devices.microphone_point_delete(point_id=point_id, request=request, u=u, s=s)

    @router.post('/api/microphones/{point_id}/activation-code')
    def microphone_activation_code(point_id:int,u=Depends(manager),s:Session=Depends(db)):
        return devices.microphone_activation_code(point_id=point_id, u=u, s=s)

    @router.post('/api/microphones/v1/activate')
    def microphone_activate(p:dict,s:Session=Depends(db)):
        return devices.microphone_activate(p=p, s=s)

    @router.get('/api/microphones/v1/status')
    async def microphone_public_status():
        return await devices.microphone_public_status()

    @router.get('/api/microphones/v1/config')
    def microphone_device_config(point:MicrophonePoint=Depends(microphone_device),s:Session=Depends(db)):
        return devices.microphone_device_config(point=point, s=s)

    @router.post('/api/microphones/v1/heartbeat')
    def microphone_heartbeat(p:dict,point:MicrophonePoint=Depends(microphone_device),s:Session=Depends(db)):
        return devices.microphone_heartbeat(p=p, point=point, s=s)

    @router.delete('/api/microphones/v1/connection')
    def microphone_device_disconnect(point:MicrophonePoint=Depends(microphone_device),s:Session=Depends(db)):
        return devices.microphone_device_disconnect(point=point, s=s)

    @router.post('/api/microphones/v1/recordings')
    async def microphone_upload(audio:UploadFile=File(...),external_id:str=Form(...),started_at:str=Form(''),duration:int=Form(0),
                            point:MicrophonePoint=Depends(microphone_device),s:Session=Depends(db)):
        return await uploads.microphone_upload(audio=audio, external_id=external_id, started_at=started_at, duration=duration, point=point, s=s)

    @router.get('/api/microphones/v1/recordings/{external_id}')
    def microphone_device_recording(external_id:str,point:MicrophonePoint=Depends(microphone_device),s:Session=Depends(db)):
        return devices.microphone_device_recording(external_id=external_id, point=point, s=s)

    @router.get('/api/microphones/recordings/{recording_id}')
    def microphone_recording_get(recording_id:int,u=Depends(manager),s:Session=Depends(db)):
        return service.microphone_recording_get(recording_id=recording_id, u=u, s=s)

    @router.get('/api/microphones/recordings/{recording_id}/audio')
    def microphone_recording_audio(recording_id:int,u=Depends(manager),s:Session=Depends(db)):
        return service.microphone_recording_audio(recording_id=recording_id, u=u, s=s)

    @router.post('/api/microphones/recordings/{recording_id}/resume')
    def microphone_recording_resume(recording_id:int,u=Depends(manager),s:Session=Depends(db)):
        return service.microphone_recording_resume(recording_id=recording_id, u=u, s=s)

    @router.get('/api/microphones/conversations/{conversation_id}')
    def microphone_conversation_get(conversation_id:int,u=Depends(manager),s:Session=Depends(db)):
        return service.microphone_conversation_get(conversation_id=conversation_id, u=u, s=s)

    @router.delete('/api/microphones/conversations/{conversation_id}')
    def microphone_conversation_delete(conversation_id:int,request:Request,u=Depends(admin),s:Session=Depends(db)):
        return service.microphone_conversation_delete(conversation_id=conversation_id, request=request, u=u, s=s)

    @router.post('/api/microphones/conversations/{conversation_id}/resume')
    def microphone_conversation_resume(conversation_id:int,u=Depends(manager),s:Session=Depends(db)):
        return service.microphone_conversation_resume(conversation_id=conversation_id, u=u, s=s)

    return router
