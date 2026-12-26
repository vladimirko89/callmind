from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.settings.service import getset
from app.modules.identity.auth import current_user
from app.modules.identity.access import require_section


def knowledge_enabled(s):
    return getset(s, 'knowledge_enabled', '0') == '1'


def require_knowledge(s: Session = Depends(db), u=Depends(current_user)):
    if not knowledge_enabled(s):
        raise HTTPException(404, 'База знаний отключена администратором')
    require_section(u, 'knowledge')
