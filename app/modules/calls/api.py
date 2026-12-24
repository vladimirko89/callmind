"""Existing HTTP contracts for the calls module."""
from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user, manager, admin
from .service import CallService

def create_router(service: CallService):
    router = APIRouter()

    @router.get('/api/calls')
    def calls(direction: str='', operator: int=0, operator_ids: str='', topic: str='', criterion: str='', q: str='', favorite: bool=False, page: int=0, page_size: int=100, group_id: int=0, date_from: str='', date_to: str='', phone: str='', min_duration: int=0, max_duration: int=0, min_score: float=-1, max_score: float=-1, conversion: str='', target: str='', upsell_offered: str='', upsell_success: str='', emotion: str='', task_status: str='', hour: int=-1, hour_to: int=-1, weekday: int=0, non_target_reason: str='', tz: str='', u=Depends(current_user), s: Session=Depends(db)):
        return service.calls(direction=direction, operator=operator, operator_ids=operator_ids, topic=topic, criterion=criterion, q=q, favorite=favorite, page=page, page_size=page_size, group_id=group_id, date_from=date_from, date_to=date_to, phone=phone, min_duration=min_duration, max_duration=max_duration, min_score=min_score, max_score=max_score, conversion=conversion, target=target, upsell_offered=upsell_offered, upsell_success=upsell_success, emotion=emotion, task_status=task_status, hour=hour, hour_to=hour_to, weekday=weekday, non_target_reason=non_target_reason, tz=tz, u=u, s=s)

    @router.get('/api/missed-calls')
    def missed_calls(page: int=1, page_size: int=50, date_from: str='', date_to: str='', provider: str='', phone: str='', q: str='', direction: str='', operator_ids: str='', u=Depends(manager), s: Session=Depends(db)):
        return service.missed_calls(page=page, page_size=page_size, date_from=date_from, date_to=date_to, provider=provider, phone=phone, q=q, direction=direction, operator_ids=operator_ids, u=u, s=s)

    @router.get('/api/calls/{cid}')
    def call_get(cid: int, u=Depends(current_user), s: Session=Depends(db)):
        return service.call_get(cid=cid, u=u, s=s)

    @router.get('/api/calls/{cid}/audio')
    async def audio(cid: int, u=Depends(current_user), s: Session=Depends(db)):
        return await service.audio(cid=cid, u=u, s=s)

    @router.patch('/api/calls/{cid}')
    def call_patch(cid: int, p: dict, u=Depends(current_user), s: Session=Depends(db)):
        return service.call_patch(cid=cid, p=p, u=u, s=s)

    @router.post('/api/calls/{cid}/reanalyze')
    async def reanalyze(cid: int, u=Depends(manager), s: Session=Depends(db)):
        return await service.reanalyze(cid=cid, u=u, s=s)

    @router.get('/api/calls/{cid}/analysis-status')
    def analysis_status(cid: int, u=Depends(current_user), s: Session=Depends(db)):
        return service.analysis_status(cid=cid, u=u, s=s)

    @router.post('/api/calls/import')
    async def import_call(audio: UploadFile=File(...), phone: str=Form(''), direction: str=Form('incoming'), operator_id: int=Form(0), u=Depends(admin), s: Session=Depends(db)):
        return await service.import_call(audio=audio, phone=phone, direction=direction, operator_id=operator_id, u=u, s=s)

    @router.get('/api/folders')
    def folders(u=Depends(current_user), s: Session=Depends(db)):
        return service.folders(u=u, s=s)

    @router.post('/api/folders')
    def folder_add(p: dict, u=Depends(manager), s: Session=Depends(db)):
        return service.folder_add(p=p, u=u, s=s)

    @router.delete('/api/folders/{fid}')
    def folder_delete(fid: int, u=Depends(manager), s: Session=Depends(db)):
        return service.folder_delete(fid=fid, u=u, s=s)

    @router.get('/api/clients/{phone}')
    def client_detail(phone: str, group_id: int=0, u=Depends(current_user), s: Session=Depends(db)):
        return service.client_detail(phone=phone, group_id=group_id, u=u, s=s)

    @router.post('/api/clients/{phone}/notes')
    def client_note_add(phone: str, p: dict, u=Depends(current_user), s: Session=Depends(db)):
        return service.client_note_add(phone=phone, p=p, u=u, s=s)

    @router.delete('/api/clients/{phone}/notes/{nid}')
    def client_note_delete(phone: str, nid: int, u=Depends(admin), s: Session=Depends(db)):
        return service.client_note_delete(phone=phone, nid=nid, u=u, s=s)

    return router
