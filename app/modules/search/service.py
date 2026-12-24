"""Search modes, unchanged scope filters, result ordering and pagination."""
import re
from datetime import datetime
from . import queries
from sqlalchemy.orm import Session
from app.core.values import display_phone, msk_iso
from app.modules.calls.models import Call
from app.modules.calls.queries import normalize_topic, analysis_ready
from app.modules.operators.models import Operator
from app.modules.operators.policy import apply_group_filter
from app.modules.identity.auth import current_user
from app.modules.identity.access import require_section, apply_user_call_filter
from .index import keyword_call_ids
from .planning import search_plan
from .ranking import local_context_pool, make_search_snippet
from .semantic import semantic_filter_candidates
from .answers import explain_search_results


async def search_calls(q:str, direction:str='', operator:int=0, group_id:int=0, mode:str='keyword', page:int=0, page_size:int=20, u=None,s:Session=None):
    require_section(u,'calls')
    q=(q or '').strip()
    if len(q)<2: return {'query':q,'terms':[],'results':[],'count':0,'answer':'','page':0,'page_size':page_size,'pages':0,'total':0}
    if mode=='keyword':
        terms=list(dict.fromkeys(re.findall(r'[0-9A-Za-zА-Яа-яЁё-]{2,}',q)))[:12]
        ids=keyword_call_ids(s,terms,500)
        found=queries.keyword_matches(s,ids,u=u,group_id=group_id,direction=direction,operator=operator)
        rows=[found[i] for i in ids if i in found]
        ops=queries.operator_names(s)
        results=[{'id':c.id,'phone':display_phone(c.phone),'direction':c.direction,'operator':ops.get(c.operator_id,'—'),'operator_id':c.operator_id,'started_at':msk_iso(c.started_at),'duration':c.duration,'topic':normalize_topic(c.topic),'summary':c.summary,'snippet':make_search_snippet(c,terms),'matches':terms,'semantic_score':0,'semantic_reason':''} for c in rows]
        if page<=0:
            return {'query':q,'mode':'keyword','terms':terms,'results':results,'count':len(results),'answer':'','page':0,'page_size':page_size,'pages':0,'total':len(results)}
        total=len(results); ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
        return {'query':q,'mode':'keyword','terms':terms,'results':results[(p-1)*ps:p*ps],'count':total,'answer':'','page':p,'page_size':ps,'pages':pages,'total':total}
    plan=await search_plan(s,q); terms=plan.get('terms') or []; retrieval_query=(plan.get('retrieval_query') or q).strip()
    since,until=_plan_dates(plan)
    candidates=queries.candidates(s,plan,u=u,group_id=group_id,direction=direction,operator=operator,since=since,until=until)
    rows=list(candidates); semantic_meta={}
    semantic_pool=local_context_pool(candidates,terms,plan.get('concepts'),30)
    low=' '+q.lower()+' '
    complex_semantics=any(x in low for x in [' не ','не предлож','не сказал','не сделал',' без ','почему','зачем','хотел','просил','недовол','жалоб','отказ','передум','сравни','стало больше','стало меньше'])
    structured_search=any(plan.get(x) is not None for x in ['upsell_offered','upsell_success','conversion_success','target','quality_eligible'])
    lexical=[]
    if terms and plan.get('intent')!='analysis':
        ids=keyword_call_ids(s,terms,500)
        if ids:
            iset=set(ids); lexical=[c for c in candidates if c.id in iset]
        else:
            lexical=[c for c in candidates if any(t.lower() in (' '.join([c.phone or '',c.transcript or '',c.summary or '',c.topic or '',c.search_tags or '']).lower()) for t in terms if t)]
        source_pool=semantic_pool if (complex_semantics or structured_search or len(lexical)<12) else local_context_pool(lexical,terms,plan.get('concepts'),30)
        sem,semantic_meta=await semantic_filter_candidates(s,retrieval_query,source_pool,30,30,negated=plan.get('negated',False))
        rows=sem if sem else lexical
    elif plan.get('intent')=='calls':
        sem,semantic_meta=await semantic_filter_candidates(s,retrieval_query,semantic_pool,30,30,negated=plan.get('negated',False))
        if sem: rows=sem
    elif plan.get('intent')=='analysis' and plan.get('semantic_scan',True):
        # Analytical questions still need a meaningful call-level sample before explaining causes/trends.
        sem,semantic_meta=await semantic_filter_candidates(s,retrieval_query,semantic_pool,30,30)
        if sem: rows=sem
    ops=queries.operator_names(s); results=[]
    for c in rows[:200]:
        hay=' '.join([c.phone or '',c.transcript or '',c.summary or '',c.topic or '',c.search_tags or '']).lower(); matched=[t for t in terms if t and t.lower() in hay]
        sm=semantic_meta.get(c.id,{}); score=float(sm.get('semantic_score',0))*100 + len(matched)
        results.append({'id':c.id,'phone':display_phone(c.phone),'direction':c.direction,'operator':ops.get(c.operator_id,'—'),'operator_id':c.operator_id,'started_at':msk_iso(c.started_at),'duration':c.duration,'topic':normalize_topic(c.topic),'summary':c.summary,'custom_score':c.custom_score,'snippet':make_search_snippet(c,matched or terms),'matches':matched,'score':score,'semantic_score':sm.get('semantic_score',0),'semantic_reason':sm.get('semantic_reason',''),'target':c.target,'quality_eligible':c.quality_eligible,'conversion_success':c.conversion_success,'upsell_offered':c.upsell_offered,'emotion_score':c.emotion_score})
    results.sort(key=lambda x:(x['score'],x['started_at']),reverse=True)
    answer=await explain_search_results(s,q,rows,plan)
    total=len(results)
    if page<=0:
        return {'query':q,'terms':terms,'plan':plan,'results':results,'count':total,'answer':answer,'semantic':bool(semantic_meta),'page':0,'page_size':page_size,'pages':0,'total':total}
    ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
    return {'query':q,'terms':terms,'plan':plan,'results':results[(p-1)*ps:p*ps],'count':total,'answer':answer,'semantic':bool(semantic_meta),'page':p,'page_size':ps,'pages':pages,'total':total}


def _plan_dates(plan):
    # Keep partial date application: an invalid end does not discard a valid start.
    since=until=None
    try:
        if plan.get('date_from'): since=datetime.fromisoformat(str(plan['date_from']).replace('Z','+00:00')).replace(tzinfo=None)
        if plan.get('date_to'): until=datetime.fromisoformat(str(plan['date_to']).replace('Z','+00:00')).replace(tzinfo=None)
    except Exception: pass
    return since,until
