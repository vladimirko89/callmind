"""Existing HTTP contracts for operators, groups and profile configuration."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user, manager, admin
from .service import OperatorService

def create_router(service: OperatorService):
    router = APIRouter()

    @router.get('/api/operators/{oid}')
    def operator_detail(oid: int, group_id: int=0, date_from: str='', date_to: str='', direction: str='', topic: str='', q: str='', phone: str='', min_duration: int=0, max_duration: int=0, min_score: float=-1, max_score: float=-1, conversion: str='', target: str='', upsell_offered: str='', upsell_success: str='', emotion: str='', criterion: str='', favorite: bool=False, u=Depends(current_user), s: Session=Depends(db)):
        return service.operator_detail(oid=oid, group_id=group_id, date_from=date_from, date_to=date_to, direction=direction, topic=topic, q=q, phone=phone, min_duration=min_duration, max_duration=max_duration, min_score=min_score, max_score=max_score, conversion=conversion, target=target, upsell_offered=upsell_offered, upsell_success=upsell_success, emotion=emotion, criterion=criterion, favorite=favorite, u=u, s=s)

    @router.get('/api/operator-profile-settings')
    def operator_profile_settings(u=Depends(admin), s: Session=Depends(db)):
        return service.operator_profile_settings(u=u, s=s)

    @router.post('/api/operator-profile-settings')
    def operator_profile_settings_save(p: dict, u=Depends(admin), s: Session=Depends(db)):
        return service.operator_profile_settings_save(p=p, u=u, s=s)

    @router.get('/api/mango-groups')
    def mango_groups(u=Depends(current_user), s: Session=Depends(db)):
        return service.mango_groups(u=u, s=s)

    @router.post('/api/mango-groups/sync')
    async def mango_groups_sync(u=Depends(manager), s: Session=Depends(db)):
        return await service.mango_groups_sync(u=u, s=s)

    @router.post('/api/mango-groups/selection')
    def mango_groups_selection(p: dict, u=Depends(manager), s: Session=Depends(db)):
        return service.mango_groups_selection(p=p, u=u, s=s)

    @router.post('/api/rostelecom/operators/selection')
    def rostelecom_operators_selection(p: dict, u=Depends(manager), s: Session=Depends(db)):
        return service.rostelecom_operators_selection(p=p, u=u, s=s)

    @router.post('/api/beeline/operators/selection')
    def beeline_operators_selection(p: dict, u=Depends(manager), s: Session=Depends(db)):
        return service.beeline_operators_selection(p=p, u=u, s=s)

    @router.post('/api/beeline/operators/sync')
    async def beeline_sync_operators(u=Depends(admin), s: Session=Depends(db)):
        return await service.beeline_sync_operators(u=u, s=s)

    return router
