"""Report HTTP adapters: signatures and role/session dependencies stay at this boundary."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user, manager, admin
from .service import ReportService

def create_router(service: ReportService):
    router = APIRouter()
    from .distribution_api import router as distribution_router
    router.include_router(distribution_router(service))

    @router.get('/api/reports')
    def reports(group_id:int=0,page:int=0,page_size:int=6,u=Depends(current_user),s:Session=Depends(db)):
        return service.reports(group_id=group_id, page=page, page_size=page_size, u=u, s=s)

    @router.get('/api/reports/creation-info')
    def report_creation_info(u=Depends(manager),s:Session=Depends(db)):
        return service.report_creation_info(u=u, s=s)

    @router.post('/api/reports')
    async def report_add(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return await service.report_add(p=p, u=u, s=s)

    @router.post('/api/reports/historical/quote')
    def historical_report_quote(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.historical_report_quote(p=p, u=u, s=s)

    @router.post('/api/reports/historical')
    def historical_report_create(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.historical_report_create(p=p, u=u, s=s)

    @router.get('/api/historical-report-orders')
    def historical_report_orders(page:int=1,page_size:int=20,u=Depends(manager),s:Session=Depends(db)):
        return service.historical_report_orders(page=page, page_size=page_size, u=u, s=s)

    @router.get('/api/reports/historical/statuses')
    def historical_report_statuses(report_ids:str='',u=Depends(current_user),s:Session=Depends(db)):
        return service.historical_report_statuses(report_ids=report_ids, u=u, s=s)

    @router.get('/api/historical-report-settings')
    def historical_report_settings(page:int=1,page_size:int=20,u=Depends(manager),s:Session=Depends(db)):
        return service.historical_report_settings(page=page, page_size=page_size, u=u, s=s)

    @router.post('/api/historical-report-settings')
    def historical_report_settings_save(p:dict,u=Depends(admin),s:Session=Depends(db)):
        return service.historical_report_settings_save(p=p, u=u, s=s)

    @router.post('/api/reports/{rid}/resume')
    def extra_report_resume(rid:int,u=Depends(manager),s:Session=Depends(db)):
        return service.extra_report_resume(rid=rid, u=u, s=s)

    @router.get('/api/reports/{rid}/historical-status')
    def historical_report_status(rid:int,u=Depends(current_user),s:Session=Depends(db)):
        return service.historical_report_status(rid=rid, u=u, s=s)

    @router.get('/api/reports/{rid}')
    def report_detail(rid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,metadata_only:bool=False,u=Depends(current_user),s:Session=Depends(db)):
        return service.report_detail(rid=rid, group_id=group_id, date_from=date_from, date_to=date_to, topic=topic, emotion=emotion, direction=direction, operator_ids=operator_ids, target=target, conversion=conversion, criterion=criterion, min_score=min_score, max_score=max_score, metadata_only=metadata_only, u=u, s=s)

    @router.get('/api/reports/{rid}/calls')
    def report_calls(rid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,page:int=0,page_size:int=20,u=Depends(current_user),s:Session=Depends(db)):
        return service.report_calls(rid=rid, group_id=group_id, date_from=date_from, date_to=date_to, topic=topic, emotion=emotion, direction=direction, operator_ids=operator_ids, target=target, conversion=conversion, criterion=criterion, min_score=min_score, max_score=max_score, page=page, page_size=page_size, u=u, s=s)

    @router.delete('/api/reports/{rid}')
    def report_del(rid:int,u=Depends(manager),s:Session=Depends(db)):
        return service.report_del(rid=rid, u=u, s=s)

    return router
