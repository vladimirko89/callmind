"""HTTP contract for exports. Registered once by the application composition root."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user
from .service import ExportService

def create_router(service: ExportService):
    router = APIRouter()

    @router.post('/api/exports/preview')
    def export_preview(p:dict,group_id:int=0,u=Depends(current_user),s:Session=Depends(db)):
        return service.export_preview(p=p,group_id=group_id,u=u,s=s)

    @router.post('/api/exports')
    def export_create(request:Request,p:dict,group_id:int=0,u=Depends(current_user),s:Session=Depends(db)):
        return service.export_create(request=request,p=p,group_id=group_id,u=u,s=s)

    @router.get('/api/exports/recent')
    def export_recent(u=Depends(current_user),s:Session=Depends(db)):
        return service.export_recent(u=u,s=s)

    @router.get('/api/exports/{job_id}')
    def export_status(job_id:int,u=Depends(current_user),s:Session=Depends(db)):
        return service.export_status(job_id=job_id,u=u,s=s)

    @router.get('/api/exports/{job_id}/download')
    def export_download(job_id:int,request:Request,u=Depends(current_user),s:Session=Depends(db)):
        return service.export_download(job_id=job_id,request=request,u=u,s=s)

    return router
