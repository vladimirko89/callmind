"""Existing administrative DeepSeek usage view."""
from datetime import datetime, timedelta
from fastapi import Depends
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import db
from app.modules.identity.auth import admin


def deepseek_usage(days:int=7,call_id:int=0,u=Depends(admin),s:Session=Depends(db)):
    days=max(1,min(days,366))
    return deepseek_budget.usage_summary(s,datetime.utcnow()-timedelta(days=days),call_id or None)
