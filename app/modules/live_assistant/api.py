"""Stable HTTP and WebSocket entry points for the live assistant."""
from fastapi import APIRouter, Depends, File, Request, UploadFile, WebSocket
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.models import User
from app.modules.identity.auth import admin, current_user
from . import sessions, knowledge, http
from .policy import require_live


def live_request_guard(s:Session=Depends(db)):
    require_live(s)

def create_router(auth, streaming):
    router = APIRouter(dependencies=[Depends(live_request_guard)])

    @router.post('/api/live/agent/login')
    def live_agent_login(request:Request,p:dict,s:Session=Depends(db)):
        return http.live_agent_login(auth,request=request, p=p, s=s)

    @router.get('/api/live/agent/active')
    def live_agent_active(request:Request,s:Session=Depends(db)):
        return http.live_agent_active(request=request, s=s)

    @router.get('/api/live/active')
    def live_active(u:User=Depends(current_user),s:Session=Depends(db)):
        return sessions.live_active(u=u, s=s)

    @router.get('/api/live/knowledge')
    def live_knowledge(u=Depends(admin),s:Session=Depends(db)):
        return knowledge.live_knowledge(u=u, s=s)

    @router.post('/api/live/knowledge')
    async def live_knowledge_upload(file:UploadFile=File(...),u=Depends(admin),s:Session=Depends(db)):
        return await http.live_knowledge_upload(file=file, u=u, s=s)

    @router.delete('/api/live/knowledge/{document_id}')
    def live_knowledge_delete(document_id:int,u=Depends(admin),s:Session=Depends(db)):
        return knowledge.live_knowledge_delete(document_id=document_id, u=u, s=s)

    @router.get('/api/live/agent/download')
    def live_agent_download(u:User=Depends(current_user)):
        from .http import live_agent_download as download
        return download(u)

    @router.post('/api/live/agent/audio-activity')
    def live_agent_audio_activity(request:Request,p:dict,s:Session=Depends(db)):
        return sessions.live_agent_audio_activity(request,p,s)

    @router.get('/api/live/mango-state-source')
    def live_mango_state_source(u=Depends(admin),s:Session=Depends(db)):
        return sessions.live_mango_state_source(u,s)

    @router.post('/api/live/mango-state-source')
    def live_mango_state_source_update(p:dict,u=Depends(admin),s:Session=Depends(db)):
        return sessions.live_mango_state_source_update(p,u,s)

    @router.websocket('/api/live/stream/{session_id}')
    async def live_stream(ws:WebSocket,session_id:int):
        return await streaming.live_stream(ws=ws, session_id=session_id)

    return router
