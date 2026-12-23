"""Unchanged telephony HTTP routes and shared database/auth dependencies."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import admin
from . import mango, rostelecom, beeline

def create_router():
    router = APIRouter()

    @router.api_route('/api/integrations/mango', methods=['GET', 'HEAD'])
    @router.api_route('/api/integrations/mango/', methods=['GET', 'HEAD'])
    async def mango_connection_check():
        return await mango.mango_connection_check()

    @router.post('/api/integrations/mango')
    @router.post('/api/integrations/mango/')
    @router.post('/api/integrations/mango/record-event')
    @router.post('/api/integrations/mango/events/{event_path:path}')
    async def mango_event(request:Request,event_path:str='',s:Session=Depends(db)):
        return await mango.mango_event(request=request, event_path=event_path, s=s)

    @router.get('/api/integrations/mango/webhook-status')
    def mango_webhook_status(u=Depends(admin),s:Session=Depends(db)):
        return mango.mango_webhook_status(u=u, s=s)

    @router.post('/api/integrations/mango/result/{result_path:path}')
    async def mango_service_result(request:Request,result_path:str,s:Session=Depends(db)):
        return await mango.mango_service_result(request=request, result_path=result_path, s=s)

    @router.api_route('/api/integrations/rostelecom', methods=['GET', 'HEAD'])
    @router.api_route('/api/integrations/rostelecom/call_events', methods=['GET', 'HEAD'])
    async def rostelecom_connection_check():
        return await rostelecom.rostelecom_connection_check()

    @router.post('/api/integrations/rostelecom/call_events')
    async def rostelecom_call_event(request:Request,s:Session=Depends(db)):
        return await rostelecom.rostelecom_call_event(request=request, s=s)

    @router.post('/api/beeline/check')
    async def beeline_check(p:dict, u=Depends(admin), s:Session=Depends(db)):
        return await beeline.beeline_check(p=p, u=u, s=s)

    return router
