"""Provider identities and roster presentation; network sync uses an explicit client."""
import os
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.telephony.providers import beeline
from app.modules.calls.models import Call
from app.modules.tasks.models import Task
from app.modules.settings.service import getset
from .models import Operator, MangoGroup, OperatorGroup

def _operator_lookup(s):
    """Карта соответствий для резолва оператора: {sip_login: op, numeric: op}"""
    m={}
    for op in s.scalars(select(Operator).where(Operator.beeline_user_id.is_(None))).all():
        if op.extension: m[op.extension]=op
    return m

def _resolve_operator_id(s, phone_num, phones):
    """Определить оператора по SIP-логину, внутреннему номеру или телефону звонка."""
    if not phones: return None
    phones=[str(p) for p in phones if p]
    keys=set()
    for p in phones:
        p=p.strip()
        keys.add(p)
        if p.startswith('sip:'):
            keys.add(p[4:])
            if '@' in p: keys.add(p[4:].split('@')[0])
    ops=s.scalars(select(Operator).where(Operator.beeline_user_id.is_(None))).all()
    for op in ops:
        if op.extension and op.extension in keys: return op.id
        if op.sip and op.sip in keys: return op.id
    # матч по телефону (из поля phone), если расширение не нашлось
    if phone_num:
        pn=str(phone_num)
        for op in ops:
            if op.sip and (op.sip in pn or pn in op.sip): return op.id
    return None

def _beeline_operator(s, subscriber):
    if not isinstance(subscriber, dict):
        raise beeline.BeelineError('В записи отсутствует абонент Билайна')
    uid = str(subscriber.get('userId') or '').strip()
    if not uid or len(uid) > 255:
        raise beeline.BeelineError('Некорректный идентификатор абонента Билайна')
    operator = s.scalar(select(Operator).where(Operator.beeline_user_id == uid))
    if not operator:
        operator = Operator(beeline_user_id=uid, analysis_enabled=True)
        s.add(operator)
    ext = str(subscriber.get('extension') or subscriber.get('phone') or '').strip()
    name = ' '.join(str(subscriber.get(k) or '').strip() for k in ('firstName','lastName')).strip()
    operator.extension = ext[:50] or operator.extension or ''
    operator.name = (name or operator.name or f'Билайн {ext or uid.split("@")[0]}')[:120]
    s.flush()
    return operator

def _rostelecom_operator(s:Session,pin):
    extension=str(pin or '').strip()[:50]
    if not extension: return None
    operator=s.scalar(select(Operator).where(Operator.beeline_user_id.is_(None),Operator.extension==extension).order_by(Operator.id))
    if operator: return operator.id
    operator=Operator(name=f'Сотрудник {extension}',extension=extension,analysis_enabled=True)
    s.add(operator); s.flush(); return operator.id

def operator_settings_payload(s:Session):
    out={}
    out['mango_groups']=[{'id':g.id,'mango_id':g.mango_id,'name':g.name,'extension':g.extension,'enabled':g.enabled,'operators':s.scalar(select(func.count(OperatorGroup.id)).where(OperatorGroup.group_id==g.id)) or 0} for g in s.scalars(select(MangoGroup).order_by(MangoGroup.name)).all()]
    memberships={}
    for operator_id,group_id in s.execute(select(OperatorGroup.operator_id,OperatorGroup.group_id)).all():
        memberships.setdefault(operator_id,[]).append(group_id)
    group_names={g['id']:g['name'] for g in out['mango_groups']}
    out['mango_operators']=[{'id':o.id,'name':o.name,'extension':o.extension,'analysis_enabled':o.analysis_enabled,'group_ids':sorted(memberships.get(o.id,[])),'group_names':[group_names[x] for x in sorted(memberships.get(o.id,[])) if x in group_names]} for o in s.scalars(select(Operator).where(Operator.beeline_user_id.is_(None)).order_by(Operator.name,Operator.id)).all()]
    out['beeline_operators']=[{'id':o.id,'name':o.name,'extension':o.extension,'analysis_enabled':o.analysis_enabled}
        for o in s.scalars(select(Operator).where(Operator.beeline_user_id.is_not(None)).order_by(Operator.name,Operator.id))]
    out['beeline_token_configured']=bool(getset(s,'beeline_api_token'))
    out['beeline_last_sync']=getset(s,'beeline_last_sync')
    out['beeline_sync_error']=getset(s,'beeline_sync_error')
    out['beeline_reconcile_error']=getset(s,'beeline_reconcile_error')
    out['beeline_reconcile_at']=getset(s,'beeline_reconcile_at')
    rostelecom_operator_ids=select(Call.operator_id).where(Call.external_id.like('rostelecom-%'),Call.operator_id.is_not(None)).distinct()
    out['rostelecom_operators']=[{'id':o.id,'name':o.name,'extension':o.extension,'analysis_enabled':o.analysis_enabled} for o in s.scalars(select(Operator).where(Operator.id.in_(rostelecom_operator_ids)).order_by(Operator.name,Operator.id)).all()]
    out['mango_include_ungrouped']=getset(s,'mango_include_ungrouped','1')
    return out

class OperatorCatalog:
    def __init__(self, *, mango_api):
        self.mango_api = mango_api

    async def sync_mango_operators(self,s):
        """Synchronize Mango employees, groups and their many-to-many membership."""
        key=getset(s,'mango_api_key',os.getenv('MANGO_API_KEY',''))
        salt=getset(s,'mango_api_salt',os.getenv('MANGO_API_SALT',''))
        if not key or not salt: return 0
        data=await self.mango_api(s,'https://app.mango-office.ru/vpbx/config/users/request',{'ext_fields':['general.user_id','general.sips','groups']})
        group_data=await self.mango_api(s,'https://app.mango-office.ru/vpbx/groups',{'show_users':1})
        users=data.get('users',[])
        if isinstance(users,dict): users=[users]
        raw_groups=(group_data or {}).get('groups',[]) if isinstance(group_data,dict) else []
        if isinstance(raw_groups,dict): raw_groups=[raw_groups]
        mango_groups={}
        for rg in raw_groups:
            mid=str(rg.get('group_id') or rg.get('id') or '').strip()
            if not mid: continue
            mg=s.scalar(select(MangoGroup).where(MangoGroup.mango_id==mid))
            if not mg:
                mg=MangoGroup(mango_id=mid,name=str(rg.get('name') or f'Группа {mid}'),enabled=True); s.add(mg); s.flush()
            mg.name=str(rg.get('name') or mg.name); mg.extension=str(rg.get('extension') or '')
            mango_groups[mid]=mg
        s.flush()
        active_extensions=set(); memberships=[]; synced_ops=[]; uid_by_ext={}
        for u in users:
            g=u.get('general',{}) or {}; t=u.get('telephony',{}) or {}
            name=g.get('name') or 'Без имени'
            ext=str(t.get('extension') or '').strip()
            if not ext: continue
            sip=''
            for n in (t.get('numbers') or []):
                nn=str(n.get('number') or n if isinstance(n,dict) else n)
                if isinstance(nn,str) and nn.startswith('sip:'):
                    sip=nn[4:].split('@')[0]; break
            if not sip:
                sip=ext
            active_extensions.add(ext)
            uid_by_ext[ext]=str(g.get('user_id') or '')
            # Existing operator is matched by extension AND Mango user_id, so that an
            # extension reused by another organisation/employee never inherits history.
            op=None
            uid=str(g.get('user_id') or '')
            if uid:
                op=s.scalar(select(Operator).where(Operator.beeline_user_id.is_(None),Operator.extension==ext,Operator.mango_user_id==uid))
            if not op:
                op=s.scalar(select(Operator).where(Operator.beeline_user_id.is_(None),Operator.extension==ext,Operator.mango_user_id.in_(['','None'])))
            if not op:
                op=s.scalar(select(Operator).where(Operator.beeline_user_id.is_(None),Operator.extension==ext))
                if op and str(op.mango_user_id or '') and str(op.mango_user_id)!=uid:
                    # extension belongs to a different employee -> detach history, start fresh
                    s.query(Call).filter(Call.operator_id==op.id).update({'operator_id':None})
                    op.mango_user_id=''
            if not op:
                op=Operator(name=name,extension=ext,sip=sip,mango_user_id=uid); s.add(op); s.flush()
            else:
                op.name=name; op.sip=sip; op.mango_user_id=uid
            synced_ops.append(op)
            # Mango puts group ids inside general.groups; fall back to top-level groups.
            gids=g.get('groups') or u.get('groups') or []
            if isinstance(gids,dict): gids=[gids]
            if not isinstance(gids,list): gids=[gids]
            for gid in gids:
                if isinstance(gid,dict): gid=gid.get('id') or gid.get('group_id') or ''
                gid=str(gid).strip()
                if gid: memberships.append((op,gid))
        # --- full replace: drop everything that no longer exists in this organisation ---
        keep_ids={op.id for op in synced_ops}
        stale=[]
        for op in s.scalars(select(Operator).where(Operator.beeline_user_id.is_(None))).all():
            if op.id not in keep_ids:
                stale.append(op)
        stale_ids={op.id for op in stale}
        if stale_ids:
            # detach historic calls so the UI never shows employees from another organisation
            s.query(Call).filter(Call.operator_id.in_(stale_ids)).update({'operator_id':None},synchronize_session=False)
            s.query(Task).filter(Task.operator_id.in_(stale_ids)).update({'operator_id':None},synchronize_session=False)
            s.query(OperatorGroup).filter(OperatorGroup.operator_id.in_(stale_ids)).delete(synchronize_session=False)
            for op in stale:
                s.delete(op)
        s.flush()
        # groups: full replace too, so groups from a previous organisation disappear
        active_gids=set(mango_groups.keys())
        for mg in s.scalars(select(MangoGroup)).all():
            if mg.mango_id not in active_gids:
                s.query(OperatorGroup).filter(OperatorGroup.group_id==mg.id).delete(synchronize_session=False)
                s.delete(mg)
        s.flush()
        s.query(OperatorGroup).delete()
        for op,gid in memberships:
            mg=mango_groups.get(gid)
            if mg: s.add(OperatorGroup(operator_id=op.id,group_id=mg.id))
        s.commit()
        return len(active_extensions)
