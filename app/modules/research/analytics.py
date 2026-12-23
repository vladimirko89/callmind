"""Versioned research aggregates and immutable-result cache."""
import json
from datetime import datetime, timedelta
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from .models import ResearchReport, ResearchReportCall, ResearchFinding, ResearchAnalysis
from .payloads import _research_categories
from . import legacy as research_reports, v2

def categories(s, report_id, page=1, page_size=100):
    grouped = select(ResearchFinding.label_key.label('key'), func.min(ResearchFinding.label).label('name'),
        func.count().label('count')).join(ResearchReportCall, ResearchReportCall.id == ResearchFinding.item_id).where(
        ResearchFinding.report_id == report_id, ResearchReportCall.status == 'done').group_by(ResearchFinding.label_key).subquery()
    total = int(s.scalar(select(func.count()).select_from(grouped)) or 0)
    pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(page, pages))
    denominator = int(s.scalar(select(func.count()).select_from(ResearchReportCall).where(
        ResearchReportCall.research_report_id == report_id, ResearchReportCall.status == 'done',
        ResearchReportCall.relevant == True)) or 0)
    rows = s.execute(select(grouped).order_by(grouped.c.count.desc(), grouped.c.name).offset((page-1)*page_size).limit(page_size)).mappings()
    return {'items': [dict(key=r['key'], name=r['name'], count=r['count'],
        pct=round(r['count']/max(denominator, 1)*100, 1), description='Число разных звонков с подтверждённым фактом') for r in rows],
        'total': total, 'pages': pages, 'page': page, 'page_size': page_size}


def v2_analytics(s, report, include_examples=True):
    C = ResearchReportCall; F = ResearchFinding; A = ResearchAnalysis
    scope = C.research_report_id == report.id
    states = dict(s.execute(select(C.status, func.count()).where(scope).group_by(C.status)).all())
    verdicts = dict(s.execute(select(A.verdict, func.count()).join(C, C.id == A.item_id).where(scope, C.status == 'done').group_by(A.verdict)).all())
    processed = int(states.get('done', 0)); relevant = int(verdicts.get('match', 0))
    cats = categories(s, report.id)
    operator_rows = s.execute(select(C.operator_id, C.operator_name, C.relevant, func.count()).where(scope, C.status == 'done').group_by(C.operator_id, C.operator_name, C.relevant)).all()
    operators = {}
    for oid, name, matched, count in operator_rows:
        op = operators.setdefault(oid, {'operator_id': oid, 'operator': name or '—', 'total': 0, 'relevant': 0, 'top_category_name': '—'})
        op['total'] += count; op['relevant'] += count if matched else 0
    grouped = select(C.operator_id.label('oid'), F.label_key.label('key'), func.min(F.label).label('name'), func.count().label('n')).join(
        C, C.id == F.item_id).where(scope, C.status == 'done').group_by(C.operator_id, F.label_key).subquery()
    ranked = select(grouped, func.row_number().over(partition_by=grouped.c.oid, order_by=(grouped.c.n.desc(), grouped.c.name)).label('rn')).subquery()
    for row in s.execute(select(ranked).where(ranked.c.rn == 1)).mappings():
        if row['oid'] in operators: operators[row['oid']]['top_category_name'] = row['name']
    for op in operators.values(): op['relevant_pct'] = round(op['relevant']/max(op['total'], 1)*100, 1)
    dt = func.date(C.source_started_at + timedelta(hours=3)) if s.bind.dialect.name == 'postgresql' else func.date(C.source_started_at, '+3 hours')
    daily = s.execute(select(dt, C.relevant, func.count()).where(scope, C.status == 'done').group_by(dt, C.relevant)).all()
    weekly = {}
    for day, matched, count in daily:
        if not day: continue
        value = datetime.fromisoformat(str(day)); monday = (value.date() - timedelta(days=value.weekday())).isoformat()
        point = weekly.setdefault(monday, {'week': monday, 'total': 0, 'relevant': 0})
        point['total'] += count; point['relevant'] += count if matched else 0
    examples = []
    if include_examples and cats['items']:
        keys = [x['key'] for x in cats['items'][:20]]
        ranked_examples = select(F.id.label('fid'), func.row_number().over(partition_by=F.label_key,
            order_by=(F.confidence.desc(), F.id)).label('rn')).join(C, C.id == F.item_id).where(scope, C.status == 'done', F.label_key.in_(keys)).subquery()
        for finding, call_id in s.execute(select(F, C.source_call_id).join(C, C.id == F.item_id).where(
            F.id.in_(select(ranked_examples.c.fid).where(ranked_examples.c.rn == 1))).order_by(F.label_key)).all():
            examples.append({'call_id': call_id, 'category': finding.label, 'reason': finding.reason, 'evidence': finding.evidence})
    return {'version': 2, 'processed': processed, 'relevant': relevant, 'irrelevant': int(verdicts.get('irrelevant', 0)),
        'insufficient': int(verdicts.get('insufficient', 0)), 'undetermined': int(verdicts.get('insufficient', 0)),
        'failed': int(states.get('failed', 0)), 'relevant_pct': round(relevant/max(processed, 1)*100, 1),
        'categories': cats['items'], 'category_count': cats['total'], 'top_limit': v2.top_limit(report.question),
        'operators': sorted(operators.values(), key=lambda x: (-x['total'], x['operator'])),
        'weekly': [weekly[k] for k in sorted(weekly)], 'examples': examples}


def _research_analytics_data(s:Session,report:ResearchReport,include_examples=True):
    if report.pipeline_version==2:
        return v2_analytics(s,report,include_examples)
    rows=s.execute(select(ResearchReportCall.category_key,ResearchReportCall.category_name,ResearchReportCall.relevant,
        ResearchReportCall.operator_id,ResearchReportCall.operator_name,ResearchReportCall.source_started_at,
        ResearchReportCall.reason,ResearchReportCall.evidence,ResearchReportCall.call_id).where(
        ResearchReportCall.research_report_id==report.id,ResearchReportCall.status=='done')).all()
    processed=len(rows); relevant=sum(1 for row in rows if row.relevant); undetermined=processed-relevant
    category_map={x.get('key'):x for x in _research_categories(report) if isinstance(x,dict)}
    counts={key:0 for key in category_map}; operator_map={}; weekly={}; examples=[]
    for row in rows:
        key=row.category_key if row.relevant and row.category_key in category_map else research_reports.UNDETERMINED_KEY
        if key in counts: counts[key]+=1
        op_key=str(row.operator_id or 0); op=operator_map.setdefault(op_key,{'operator_id':row.operator_id,'operator':row.operator_name or '—','total':0,'relevant':0,'categories':{}})
        op['total']+=1
        if row.relevant:
            op['relevant']+=1; op['categories'][key]=op['categories'].get(key,0)+1
        dt=row.source_started_at
        if dt:
            monday=(dt.date()-timedelta(days=dt.weekday())).isoformat(); point=weekly.setdefault(monday,{'week':monday,'total':0,'relevant':0})
            point['total']+=1; point['relevant']+=1 if row.relevant else 0
        if include_examples and row.relevant and row.evidence and len(examples)<16:
            examples.append({'call_id':row.call_id,'category':row.category_name,'reason':row.reason,'evidence':row.evidence})
    categories=[]
    for key,item in category_map.items():
        count=counts.get(key,0); categories.append({'key':key,'name':item.get('name',''),'description':item.get('description',''),'count':count,'pct':round(count/max(relevant,1)*100,1)})
    categories.sort(key=lambda x:(-x['count'],x['name']))
    operators=[]
    for op in operator_map.values():
        op['relevant_pct']=round(op['relevant']/max(op['total'],1)*100,1)
        op['top_category']=max(op['categories'],key=op['categories'].get) if op['categories'] else ''
        op['top_category_name']=category_map.get(op['top_category'],{}).get('name','—'); operators.append(op)
    operators.sort(key=lambda x:(-x['total'],x['operator']))
    return {'processed':processed,'relevant':relevant,'undetermined':undetermined,
            'relevant_pct':round(relevant/max(processed,1)*100,1),'categories':categories,'operators':operators,
            'weekly':[weekly[key] for key in sorted(weekly)],'examples':examples}

def _research_analytics_cached(s:Session,report:ResearchReport):
    """Ready research is immutable: aggregate it once instead of on every tab."""
    if report.status in ('ready','ready_partial'):
        try:
            cached=json.loads(report.analytics_json or '{}')
            if isinstance(cached,dict) and all(key in cached for key in ('processed','categories','operators','weekly','examples')):
                return cached
        except (TypeError,json.JSONDecodeError):
            pass
    result=_research_analytics_data(s,report,True)
    if report.status in ('ready','ready_partial'):
        report.analytics_json=json.dumps(result,ensure_ascii=False,separators=(',',':'))
        s.commit()
    return result
