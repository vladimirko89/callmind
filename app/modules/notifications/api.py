"""HTTP contract for notification listing and deletion."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import db
from app.modules.identity.auth import current_user, manager
from .service import NotificationService


def create_router(*, apply_group_filter, service: NotificationService | None = None):
    service = service or NotificationService(apply_group_filter=apply_group_filter)
    router = APIRouter()

    @router.get('/api/notifications')
    def notifications(group_id:int=0,page:int=0,page_size:int=10,trigger_id:int=0,date_from:str='',date_to:str='',q:str='',operator:int=0,read:str='',u=Depends(current_user),s:Session=Depends(db)):
        return service.list_notifications(s=s, u=u, group_id=group_id, page=page, page_size=page_size,
            trigger_id=trigger_id, date_from=date_from, date_to=date_to, q=q, operator=operator, read=read)

    @router.delete('/api/notifications/{nid}')
    def notification_del(nid:int,u=Depends(manager),s:Session=Depends(db)):
        return service.delete_notification(s=s, nid=nid)

    return router
