"""The seven existing analytics routes and their original HTTP contracts."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user, manager
from .service import AnalyticsService

def create_router(service: AnalyticsService):
    router = APIRouter()

    @router.get('/api/dashboard')
    def dashboard(group_id:int=0,date_from:str='',date_to:str='',direction:str='',operator:int=0,topic:str='',target:str='',conversion:str='',upsell_offered:str='',upsell_success:str='',u=Depends(current_user),s:Session=Depends(db)):
        return service.dashboard(group_id=group_id, date_from=date_from, date_to=date_to, direction=direction, operator=operator, topic=topic, target=target, conversion=conversion, upsell_offered=upsell_offered, upsell_success=upsell_success, u=u, s=s)

    @router.get('/api/charts')
    def charts(date_from:str='',date_to:str='',operator_ids:str='',group_id:int=0,direction:str='',topic:str='',target:str='',emotion:str='',conversion:str='',min_score:float=-1,max_score:float=-1,weekday:int=0,hour:int=-1,hour_to:int=-1,part:str='all',u=Depends(current_user),s:Session=Depends(db)):
        return service.charts(date_from=date_from,date_to=date_to,operator_ids=operator_ids,group_id=group_id,direction=direction,topic=topic,target=target,emotion=emotion,conversion=conversion,min_score=min_score,max_score=max_score,weekday=weekday,hour=hour,hour_to=hour_to,part=part,u=u,s=s)

    @router.get('/api/conversion')
    def conversion_dashboard(direction:str='',group_id:int=0,date_from:str='',date_to:str='',operator:int=0,operator_ids:str='',topic:str='',target:str='',conversion:str='',upsell_offered:str='',upsell_success:str='',appeal_page:int=1,appeal_state:str='',include_appeals:bool=True,u=Depends(current_user),s:Session=Depends(db)):
        return service.conversion_dashboard(direction=direction, group_id=group_id, date_from=date_from, date_to=date_to, operator=operator, operator_ids=operator_ids, topic=topic, target=target, conversion=conversion, upsell_offered=upsell_offered, upsell_success=upsell_success, appeal_page=appeal_page, appeal_state=appeal_state, include_appeals=include_appeals, u=u, s=s)

    @router.get('/api/conversion/prompts')
    def conversion_prompts(u=Depends(manager),s:Session=Depends(db)):
        'Prompt settings without running call-history conversion aggregates.'
        return service.conversion_prompts(u=u, s=s)

    @router.post('/api/conversion/prompts')
    def conversion_prompts_save(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.conversion_prompts_save(p=p, u=u, s=s)

    @router.get('/api/reports/analytics')
    def reports_analytics(group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,u=Depends(current_user),s:Session=Depends(db)):
        return service.reports_analytics(group_id=group_id, date_from=date_from, date_to=date_to, topic=topic, emotion=emotion, direction=direction, operator_ids=operator_ids, target=target, conversion=conversion, criterion=criterion, min_score=min_score, max_score=max_score, u=u, s=s)

    @router.get('/api/scripts/{sid}/abc')
    def script_abc(sid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,u=Depends(current_user),s:Session=Depends(db)):
        return service.script_abc(sid=sid, group_id=group_id, date_from=date_from, date_to=date_to, topic=topic, emotion=emotion, direction=direction, operator_ids=operator_ids, target=target, conversion=conversion, criterion=criterion, min_score=min_score, max_score=max_score, u=u, s=s)

    return router
