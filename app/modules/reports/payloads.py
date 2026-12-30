"""Report response formatting from already loaded records and billing values."""
from app.core.values import msk_iso, display_phone
from app.modules.calls.queries import normalize_topic
from app.modules.analytics.metrics import _pct
from .queries import CallsPage


def catalog_item(r,count,financials,historical_order):
    return {'id': r.id, 'name': r.name, 'description': r.description, 'system': False, 'active': r.active, 'count': count, 'kind':r.kind,'report_type': r.report_type or 'live', 'monitor_new_calls': bool(r.monitor_new_calls), 'created_at': msk_iso(r.created_at), **financials, 'historical_order': historical_order}


def report_metadata(r,financials,historical_order,order):
    result={'id':r.id,'name':r.name,'description':r.description,'system':False,'active':r.active,
            'kind':r.kind,'report_type':r.report_type or 'live','monitor_new_calls':bool(r.monitor_new_calls),'created_at':msk_iso(r.created_at),
            **financials,
            'historical_order':historical_order,
            'default_period':{'date_from':order.date_from.isoformat(),'date_to':order.date_to.isoformat()} if order else None}
    return result


def report_calls_payload(result: CallsPage, paginated: bool):
    out=[{'id':c.id,'phone':display_phone(c.phone),'topic':normalize_topic(c.topic),'summary':c.summary,'custom_score':c.custom_score,'reason':rc.reason,'started_at':msk_iso(c.started_at),'operator_id':c.operator_id,'operator':result.ops.get(c.operator_id,'—'),'direction':c.direction,'duration':c.duration} for c,rc in result.rows]
    if not paginated:return out
    return {'items':out,'page':result.page,'page_size':result.page_size,'pages':result.pages,'total':result.total}


def analytics_payload(report_total,analytics,total_all,op_counts,ops):
    analytics['share_of_all_calls_pct']=_pct(report_total,total_all); analytics['all_calls']=total_all
    analytics['operators']=[{'id':oid,'name':ops.get(oid,'—'),'count':cnt,'pct':_pct(cnt,report_total)} for oid,cnt in sorted(op_counts.items(),key=lambda x:-x[1])]
    return {'count':report_total,'analytics':analytics}


def creation_info_payload(info):
    return {**info,'price_per_minute':float(info['price_per_minute']),
            'estimated_initial_cost':float(info['estimated_initial_cost']),'balance':float(info['balance']),
            'balance_after':float(info['balance_after'])}


def historical_quote_payload(quote,idempotency_key):
    return {'date_from':quote['date_from'].isoformat(),'date_to':quote['date_to'].isoformat(),'call_count':quote['call_count'],
            'seconds':quote['seconds'],'minutes':quote['minutes'],'price_per_minute':float(quote['price_per_minute']),
            'amount':float(quote['amount']),'balance':float(quote['balance']),'balance_after':float(quote['balance_after']),'sufficient':quote['sufficient'],
            'quote_hash':quote['quote_hash'],'idempotency_key':idempotency_key}
