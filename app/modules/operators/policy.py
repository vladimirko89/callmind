"""Canonical operator selection and Mango-group visibility policy."""
from fastapi import HTTPException
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.settings.service import getset
from .models import Operator, MangoGroup, OperatorGroup

def selected_operator_ids(s:Session):
    """Employees explicitly enabled for ingestion and all product analytics."""
    return set(s.scalars(select(Operator.id).where(Operator.analysis_enabled==True)).all())

def group_operator_ids(s:Session, group_id:int=0):
    """Operators visible under the global Mango-group policy and optional UI filter."""
    if group_id:
        selected=s.get(MangoGroup,group_id)
        if not selected or not selected.enabled:
            raise HTTPException(422,'Выбранная группа Mango больше не существует или отключена')
    stmt=select(OperatorGroup.operator_id).join(MangoGroup,MangoGroup.id==OperatorGroup.group_id).join(Operator,Operator.id==OperatorGroup.operator_id).where(Operator.analysis_enabled==True)
    if group_id:
        stmt=stmt.where(MangoGroup.id==group_id,MangoGroup.enabled==True)
    else:
        stmt=stmt.where(MangoGroup.enabled==True)
    ids=set(s.scalars(stmt).all())
    if not group_id:
        ids.update(s.scalars(select(Operator.id).where(Operator.beeline_user_id.is_not(None),Operator.analysis_enabled==True)))
    if not group_id and getset(s,'mango_include_ungrouped','1')=='1':
        assigned=set(s.scalars(select(OperatorGroup.operator_id)).all())
        ids.update(o.id for o in s.scalars(select(Operator).where(Operator.analysis_enabled==True)).all() if o.id not in assigned)
    return ids

def apply_group_filter(stmt,s:Session,group_id:int=0,call_model=Call):
    groups=s.scalar(select(func.count(MangoGroup.id))) or 0
    ids=group_operator_ids(s,group_id) if groups else selected_operator_ids(s)
    return stmt.where(call_model.operator_id.in_(ids)) if ids else stmt.where(text('0=1'))

def operator_analysis_enabled(s:Session,operator_id):
    if not operator_id: return True
    operator=s.get(Operator,operator_id)
    return bool(operator and operator.analysis_enabled)

def operator_is_enabled(s:Session,operator_id):
    if not operator_id: return getset(s,'mango_include_ungrouped','1')=='1'
    return operator_analysis_enabled(s,operator_id) and operator_id in group_operator_ids(s)
