"""Criterion HTTP adapters: role/session dependencies and parameter forwarding."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user, manager
from . import service

def create_router():
    router = APIRouter()

    @router.get('/api/criteria')
    def criteria(u=Depends(current_user),s:Session=Depends(db)):
        return service.criteria(u=u, s=s)

    @router.post('/api/criteria')
    def criterion_add(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return service.criterion_add(p=p, u=u, s=s)

    @router.delete('/api/criteria/{cid}')
    def criterion_del(cid:int,u=Depends(manager),s:Session=Depends(db)):
        return service.criterion_del(cid=cid, u=u, s=s)

    return router
