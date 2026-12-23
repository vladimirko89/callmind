"""Twelve existing research HTTP contracts with canonical auth and sessions."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import manager
from .service import ResearchService
from .activity import request_activity

def create_router(service: ResearchService):
    router = APIRouter()

    @router.get('/api/research-settings')
    def research_settings(page:int=1,page_size:int=20,u=Depends(manager),s:Session=Depends(db)):
        return service.research_settings(page=page, page_size=page_size, u=u, s=s)

    @router.post('/api/research-settings')
    def research_settings_save(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.research_settings_save(p=p, u=u, s=s)

    @router.post('/api/research/preview')
    def research_preview(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.research_preview(p=p, u=u, s=s)

    @router.get('/api/research')
    def research_list(page:int=1,page_size:int=12,u=Depends(manager),s:Session=Depends(db)):
        return service.research_list(page=page, page_size=page_size, u=u, s=s)

    @router.post('/api/research')
    def research_create(request:Request,p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.create_research(p=p, u=u, s=s, activity=request_activity(request))

    @router.get('/api/research/{rid}/status')
    def research_status(rid:int,u=Depends(manager),s:Session=Depends(db)):
        return service.research_status(rid=rid, u=u, s=s)

    @router.get('/api/research/{rid}/calls')
    def research_calls(rid:int,page:int=1,page_size:int=25,category_key:str='',relevant:str='',u=Depends(manager),s:Session=Depends(db)):
        return service.research_calls(rid=rid, page=page, page_size=page_size, category_key=category_key, relevant=relevant, u=u, s=s)

    @router.get('/api/research/{rid}/results')
    def research_results(rid:int,page:int=1,page_size:int=50,u=Depends(manager),s:Session=Depends(db)):
        return service.research_results(rid=rid, page=page, page_size=page_size, u=u, s=s)

    @router.get('/api/research/{rid}')
    def research_detail(rid:int,u=Depends(manager),s:Session=Depends(db)):
        return service.research_detail(rid=rid, u=u, s=s)

    @router.post('/api/research/{rid}/categories/approve')
    def research_categories_approve(rid:int,request:Request,p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.approve_categories(rid=rid, p=p, u=u, s=s, activity=request_activity(request))

    @router.post('/api/research/{rid}/retry')
    def research_retry(rid:int,u=Depends(manager),s:Session=Depends(db)):
        return service.research_retry(rid=rid, u=u, s=s)

    @router.delete('/api/research/{rid}')
    def research_delete(rid:int,request:Request,u=Depends(manager),s:Session=Depends(db)):
        return service.delete_research(rid=rid, u=u, s=s, activity=request_activity(request))

    return router
