"""Settings HTTP adapters: role/session dependencies and parameter forwarding."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import manager
from .configuration import SettingsService

def create_router(service: SettingsService):
    router = APIRouter()

    @router.get('/api/settings')
    def settings(u=Depends(manager),s:Session=Depends(db)):
        return service.settings(u=u, s=s)

    @router.post('/api/settings')
    def settings_save(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.settings_save(p=p, u=u, s=s)

    return router
