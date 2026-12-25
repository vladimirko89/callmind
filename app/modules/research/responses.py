"""HTTP response shapes assembled from loaded research records, without SQL."""
from app.core.values import display_phone, msk_iso
from .constants import RESEARCH_MAX_CALLS


def preview_payload(quote,idempotency_key,max_calls=RESEARCH_MAX_CALLS):
    return {'date_from':quote['date_from'].isoformat(),'date_to':quote['date_to'].isoformat(),'call_count':quote['call_count'],
            'seconds':quote['seconds'],'minutes':quote['minutes'],'scope_hash':quote['scope_hash'],
            'quote_hash':quote['quote_hash'],'price':float(quote['price_per_minute']),'price_per_minute':float(quote['price_per_minute']),
            'amount':float(quote['amount']),'balance':float(quote['balance']),
            'balance_after':float(quote['balance_after']),'sufficient':quote['sufficient'],
            'idempotency_key':idempotency_key,'max_calls':max_calls,'too_large':quote['call_count']>max_calls}


def calls_payload(result,include_facts):
    items=[{'id':row.source_call_id,'call_id':row.call_id,'phone':display_phone(phone or ''),'started_at':msk_iso(row.source_started_at),
            'operator_id':row.operator_id,'operator':row.operator_name or '—','direction':row.direction,'duration':row.duration_seconds,
            'relevant':bool(row.relevant),'category_key':row.category_key,'category_name':row.category_name,
            'confidence':round(float(row.confidence or 0),2),'reason':row.reason,'evidence':row.evidence} for row,phone in result.rows]
    if include_facts and result.rows:
        for item in items:
            item['facts']=[{'name':fact.label,'reason':fact.reason,'evidence':fact.evidence,'confidence':fact.confidence}
                           for fact in result.related.get(item['id'],[])]
    return {'items':items,'page':result.page,'page_size':result.page_size,'total':result.total,'pages':result.pages}
