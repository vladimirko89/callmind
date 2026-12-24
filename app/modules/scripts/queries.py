"""Script SQL access; application operations own writes and transaction boundaries."""
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from .models import Script, ScriptScore


class ScriptQueries:
    def catalog(self,s:Session):
        return s.scalars(select(Script).order_by(Script.created_at.desc())).all()

    def script(self,s:Session,sid:int):
        return s.get(Script,sid)

    def call(self,s:Session,cid:int):
        return s.get(Call,cid)

    def score(self,s:Session,sid:int,cid:int):
        return s.scalar(select(ScriptScore).where(ScriptScore.script_id==sid,ScriptScore.call_id==cid))

    def delete_scores(self,s:Session,sid:int):
        s.query(ScriptScore).filter(ScriptScore.script_id==sid).delete()
