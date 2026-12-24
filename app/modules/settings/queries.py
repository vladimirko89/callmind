"""Setting row access and writes in the caller's session, without transaction control."""
from sqlalchemy.orm import Session
from .models import Setting


def setting(s:Session,key:str):
    return s.get(Setting,key)


def set_value(s:Session,key:str,value):
    row=s.get(Setting,key)
    if row:row.value=str(value)
    else:s.add(Setting(key=key,value=str(value)))
