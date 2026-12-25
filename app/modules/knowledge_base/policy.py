from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.settings.service import getset


def knowledge_enabled(s):
    return getset(s, 'knowledge_enabled', '0') == '1'


def require_knowledge(s: Session = Depends(db)):
    if not knowledge_enabled(s):
        raise HTTPException(404, 'База знаний отключена администратором')
