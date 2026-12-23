"""Script HTTP adapters: multipart parsing, role/session dependencies and delegation."""
from fastapi import APIRouter, Depends, UploadFile, File, Form
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user, manager, admin
from .service import ScriptService

def create_router(service: ScriptService):
    router = APIRouter()

    @router.get('/api/scripts')
    def scripts(u=Depends(current_user),s:Session=Depends(db)):
        return service.scripts(u=u, s=s)

    @router.post('/api/scripts')
    async def script_add(file:UploadFile=File(...),name:str=Form(''),u=Depends(manager),s:Session=Depends(db)):
        return await service.add_script(filename=file.filename, read_content=file.read, name=name, u=u, s=s)

    @router.delete('/api/scripts/{sid}')
    def script_delete(sid:int,u=Depends(admin),s:Session=Depends(db)):
        return service.script_delete(sid=sid, u=u, s=s)

    @router.post('/api/scripts/{sid}/evaluate/{cid}')
    async def script_eval(sid:int,cid:int,u=Depends(admin),s:Session=Depends(db)):
        return await service.script_eval(sid=sid, cid=cid, u=u, s=s)

    return router
