"""Stable administrative usage route; call routes remain in the calls module."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import admin
from . import usage

def create_router():
    router = APIRouter()

    @router.get('/api/deepseek/usage')
    def deepseek_usage(days:int=7,call_id:int=0,u=Depends(admin),s:Session=Depends(db)):
        return usage.deepseek_usage(days=days, call_id=call_id, u=u, s=s)

    return router
