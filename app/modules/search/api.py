"""The unchanged call-search HTTP signature and shared dependencies."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user
from . import service

def create_router():
    router = APIRouter()

    @router.get('/api/search')
    async def search_calls(q:str, direction:str='', operator:int=0, group_id:int=0, mode:str='keyword', page:int=0, page_size:int=20, u=Depends(current_user),s:Session=Depends(db)):
        return await service.search_calls(q=q, direction=direction, operator=operator, group_id=group_id, mode=mode, page=page, page_size=page_size, u=u, s=s)

    return router
