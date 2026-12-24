"""Existing task response shapes, without database access or HTTP dependencies."""
from app.core.values import display_phone, msk_iso
from .service import canonical_task_status, task_state
from .queries import TaskPage


def auto_task_payload(task, cid, operator, source_call, completed_call, changed_by, confirmed_by, now_utc):
    age_seconds=max(0,int((now_utc-(task.created_at or now_utc)).total_seconds()))
    grouped_state=task_state(task.status); grouped_view='active' if grouped_state=='action' else grouped_state
    closure_labels={'contact_occurred':'Состоялся последующий контакт','analyst_completed':'Закрыта аналитиком','manager_completed':'Закрыта руководителем','cancelled':'Неактуальна','merged_duplicate':'Объединена с другой задачей','completed':'Выполнена'}
    return {'id':task.id,'call_id':task.call_id,'origin_call_id':cid,'call_started_at':msk_iso(source_call.started_at) if source_call else None,
            'phone':display_phone(task.phone_normalized or task.phone),'operator':operator.name if operator else '—','operator_id':task.operator_id,
            'title':task.title,'description':task.description,'evidence':task.evidence or '','due_at':None,'status':canonical_task_status(task.status),
            'view':grouped_view,'state':grouped_state,'auto_created':True,'created_at':msk_iso(task.created_at),'updated_at':msk_iso(task.updated_at),
            'age_seconds':age_seconds,'age_days':age_seconds//86400,'overdue':False,'analyst_comment':task.analyst_comment,
            'status_changed_by':changed_by.name if changed_by else '','confirmed_by':confirmed_by.name if confirmed_by else '',
            'confirmed_at':msk_iso(task.confirmed_at),'completed_at':msk_iso(task.completed_at),'completed_by_call_id':task.completed_by_call_id,
            'completed_by_call_started_at':msk_iso(completed_call.started_at) if completed_call else None,'completion_source':task.completion_source,
            'closure_reason':task.closure_reason or '','closure_label':closure_labels.get(task.closure_reason or '','')}


def task_list_payload(result: TaskPage):
    rows=result.rows
    now_utc=result.now_utc
    page=result.page
    page_size=result.page_size
    total=result.total
    pages=result.pages
    state_counts=result.state_counts
    ops=result.ops
    call_dates=result.call_dates
    user_names=result.user_names
    closure_labels={'contact_occurred':'Состоялся последующий контакт','analyst_completed':'Закрыта аналитиком','manager_completed':'Закрыта руководителем','cancelled':'Неактуальна','merged_duplicate':'Объединена с другой задачей','completed':'Выполнена'}
    items=[]
    for t in rows:
        age_seconds=max(0,int((now_utc-(t.created_at or now_utc)).total_seconds()))
        grouped_state=task_state(t.status); grouped_view='active' if grouped_state=='action' else grouped_state
        items.append({'id':t.id,'call_id':t.call_id,'call_started_at':msk_iso(call_dates.get(t.call_id)),'phone':display_phone(t.phone_normalized or t.phone),'operator':ops.get(t.operator_id,'—'),'operator_id':t.operator_id,'title':t.title,'description':t.description,'evidence':t.evidence or '','due_at':None,'status':canonical_task_status(t.status),'view':grouped_view,'state':grouped_state,'auto_created':t.auto_created,'created_at':msk_iso(t.created_at),'updated_at':msk_iso(t.updated_at),'age_seconds':age_seconds,'age_days':age_seconds//86400,'overdue':False,'analyst_comment':t.analyst_comment,'status_changed_by':user_names.get(t.status_changed_by_user_id,''),'confirmed_by':user_names.get(t.confirmed_by_user_id,''),'confirmed_at':msk_iso(t.confirmed_at),'completed_at':msk_iso(t.completed_at),'completed_by_call_id':t.completed_by_call_id,'completed_by_call_started_at':msk_iso(call_dates.get(t.completed_by_call_id)),'completion_source':t.completion_source,'closure_reason':t.closure_reason or '','closure_label':closure_labels.get(t.closure_reason or '','')})
    if page<=0: return items
    view_counts={'active':state_counts['action'],'review':state_counts['review'],'closed':state_counts['closed']}
    return {'items':items,'page':page,'page_size':page_size,'total':total,'pages':pages,'view_counts':view_counts,'state_counts':state_counts,'pending_confirmation_count':state_counts['review']}


def task_history_payload(rows):
    return [{'id':row.id,'actor':row.actor_name,'from_status':row.from_status,'to_status':row.to_status,'source':row.source,'comment':row.comment,'related_call_id':row.related_call_id,'created_at':msk_iso(row.created_at)} for row in rows]
