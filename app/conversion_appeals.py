"""Read-only appeal projection over verified call-chain decisions.

No additional AI requests, no changes to per-call success or operator credit.
Filters select the originating call; all permitted follow-ups supply outcomes.
"""
import json
from collections import defaultdict
from datetime import datetime, timedelta
from sqlalchemy import select
from . import conversion_chain


def context(call):
    try:
        value = json.loads(call.get('conversion_context_json') or '{}')
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def ready(call):
    return call['status'] == 'processed' and call['analysis_progress'] == 100 and call['analysis_version'] >= 2


def limits(call, defaults):
    state = context(call)
    def bounded(key, maximum):
        try:
            return max(1, min(maximum, int(state.get(key, defaults[key]))))
        except (ValueError, TypeError):
            return defaults[key]
    return bounded('conversion_chain_days', 30), bounded('conversion_chain_calls', 2)


def build(calls, config, normalize, now):
    """One appeal per independent target request, never just per telephone."""
    calls = sorted((c for c in calls if c['started_at'] and c['started_at'] <= now), key=lambda c: (c['started_at'], c['id']))
    by_id = {c['id']: c for c in calls}
    positions, phone_calls = {}, defaultdict(list)
    for call in calls:
        phone = normalize(call.get('phone') or '')
        if call['status'] != 'no_speech' and 10 <= len(phone) <= 15:
            positions[call['id']] = (phone, len(phone_calls[phone]))
            phone_calls[phone].append(call)
    appeals, membership = {}, {}
    for call in calls:
        if not ready(call):
            continue
        state = context(call)
        source_id = state.get('source_call_id')
        linked_decision = (type(source_id) is int and state.get('same_request') is True
                           and state.get('action') in ('new_order', 'order_completion', 'pending', 'existing_order_service'))
        source = by_id.get(source_id) if linked_decision else None
        root_id = membership.get(source_id)
        parent = appeals.get(root_id)
        if state.get('action') == 'new_order' and parent and parent['closing_call_id'] is not None:
            linked_decision = False
            parent = None
        valid = False
        if source and parent and source.get('callback_promised') and parent['status'] != 'context_missing':
            root = by_id[root_id]
            days, count = limits(root, config)
            a, b = positions.get(root_id), positions.get(call['id'])
            valid = bool(a and b and a[0] == b[0] and 0 < b[1]-a[1] <= count
                         and root['started_at'] < call['started_at'] <= root['started_at'] + timedelta(days=days)
                         and source['started_at'] + timedelta(seconds=max(source.get('duration') or 0, 0)) <= call['started_at'])
        if valid:
            parent['call_ids'].append(call['id'])
            membership[call['id']] = root_id
            if call['target'] and call['conversion_success'] and parent['closing_call_id'] is None:
                parent.update(closing_call_id=call['id'], closing_operator_id=call['operator_id'], closed_at=call['started_at'])
            continue
        if not call['target']:
            continue
        days, count = limits(call, config)
        missing = linked_decision  # Never turn an inaccessible/invalid continuation into a new independent request.
        appeals[call['id']] = dict(id=call['id'], source_call_id=call['id'], started_at=call['started_at'],
            direction=call['direction'], source_operator_id=call['operator_id'],
            closing_call_id=None if missing or not call['conversion_success'] else call['id'],
            closing_operator_id=None if missing or not call['conversion_success'] else call['operator_id'],
            closed_at=call['started_at'] if call['conversion_success'] and not missing else None,
            expires_at=call['started_at'] + timedelta(days=days), call_ids=[call['id']],
            status='context_missing' if missing else 'pending', window_days=days, max_followups=count,
            legacy_window='conversion_chain_days' not in state)
        membership[call['id']] = call['id']
    for root_id, appeal in appeals.items():
        if appeal['status'] == 'context_missing':
            continue
        root = by_id[root_id]
        if appeal['closing_call_id'] is not None:
            appeal['status'] = 'converted'
        elif root.get('callback_promised'):
            pos = positions.get(root_id)
            subsequent = phone_calls[pos[0]][pos[1]+1:pos[1]+1+appeal['max_followups']] if pos else []
            waiting = any(c['started_at'] <= appeal['expires_at'] and not ready(c)
                          and c['status'] not in ('no_speech', 'operator_disabled', 'storage_purged', 'analytics_expired') for c in subsequent)
            appeal['status'] = 'awaiting_analysis' if waiting else ('pending' if now < appeal['expires_at'] else 'not_converted')
        else:
            appeal['status'] = 'not_converted'
    return list(appeals.values()), membership


def summarize(appeals):
    converted = sum(a['status'] == 'converted' for a in appeals)
    unsuccessful = sum(a['status'] == 'not_converted' for a in appeals)
    pending = sum(a['status'] in ('pending', 'awaiting_analysis') for a in appeals)
    incomplete = sum(a['status'] == 'context_missing' for a in appeals)
    closed = converted + unsuccessful
    return dict(total_appeals=len(appeals), converted_appeals=converted, not_converted_appeals=unsuccessful,
                pending_appeals=pending, incomplete_appeals=incomplete, closed_appeals=closed,
                appeal_conversion_rate=round(100*converted/closed, 1) if closed else None)


def load(s, user, filters, now=None, seed_ids=None, cutoff_call_id=None, snapshot=None):
    from . import main as m
    now = now or datetime.utcnow()
    C = m.Call
    selected = m.apply_user_call_filter(m.apply_group_filter(select(C.id).where(C.direction.in_(('incoming', 'outgoing'))), s, int(filters.get('group_id') or 0)), user)
    selected = m.apply_basic_call_filters(selected, filters.get('date_from', ''), filters.get('date_to', ''),
        conversion_chain.direction(filters.get('direction', '')), int(filters.get('operator') or 0),
        filters.get('topic', ''), filters.get('target', ''), filters.get('conversion', ''),
        filters.get('upsell_offered', ''), filters.get('upsell_success', ''))
    ids = {int(x) for x in str(filters.get('operator_ids') or '').split(',') if x.strip()}
    if ids:
        selected = selected.where(C.operator_id.in_(ids))
    selected = selected.where(C.started_at <= now)
    if cutoff_call_id:
        selected = selected.where(C.id <= cutoff_call_id)
    if seed_ids is not None:
        selected = selected.where(C.id.in_(seed_ids))
    selected_ids = set(s.scalars(selected))
    if not selected_ids:
        return [], []
    dates = s.execute(select(m.func.min(C.started_at), m.func.max(C.started_at)).where(C.id.in_(selected))).one()
    columns = ('id', 'started_at', 'phone', 'operator_id', 'direction', 'duration', 'status', 'analysis_progress',
               'analysis_version', 'target', 'conversion_success', 'callback_promised', 'conversion_context_json')
    stmt = m.apply_user_call_filter(select(*(getattr(C, name) for name in columns)).where(
        C.direction.in_(('incoming', 'outgoing')), C.started_at >= dates[0]-timedelta(days=30),
        C.started_at <= min(now, dates[1]+timedelta(days=30))), user)
    # Export cutoff limits its source cohort, not later calls resolving it.
    # A comparison snapshot has a global cutoff and freezes both.
    if cutoff_call_id and seed_ids is not None:
        stmt = stmt.where(C.id <= cutoff_call_id)
    calls = [dict(row) for row in s.execute(stmt).mappings()]
    if snapshot is not None:
        phone_keys = {}
        for call in calls:
            row = dict(call)
            row['conversion_context_json'] = json.dumps({key: value for key, value in context(call).items()
                if key in ('source_call_id', 'same_request', 'action', 'conversion_chain_days', 'conversion_chain_calls')})
            phone = m.clean_phone(row.get('phone') or '')
            row['phone'] = str(phone_keys.setdefault(phone, len(phone_keys)+1)).zfill(10) if 10 <= len(phone) <= 15 else ''
            snapshot.append(row)
    config = conversion_chain.settings(s, m.getset)
    appeals, membership = build(calls, config, m.clean_phone, now)
    cohort = {membership[cid] for cid in selected_ids if cid in membership} if seed_ids is not None else selected_ids
    return [a for a in appeals if a['id'] in cohort], [c for c in calls if c['id'] in selected_ids]


def response(s, user, filters, now=None, seed_ids=None, cutoff_call_id=None):
    from . import main as m
    now = now or datetime.utcnow()
    appeals, calls = load(s, user, filters, now, seed_ids, cutoff_call_id)
    names = dict(s.execute(select(m.Operator.id, m.Operator.name)).all())
    operators = {}
    for a in appeals:
        oid = a['source_operator_id']
        operators.setdefault(oid, {'operator_id': oid, 'operator': names.get(oid, 'Без сотрудника'), 'appeals': [], 'closed_by_operator': 0})['appeals'].append(a)
        if a['closing_call_id']:
            closer = a['closing_operator_id']
            operators.setdefault(closer, {'operator_id': closer, 'operator': names.get(closer, 'Без сотрудника'), 'appeals': [], 'closed_by_operator': 0})['closed_by_operator'] += 1
    rows = []
    for item in operators.values():
        values = item.pop('appeals')
        rows.append({**item, **summarize(values)})
    target = [c for c in calls if ready(c) and c['target']]
    successes = sum(bool(c['conversion_success']) for c in target)
    for a in appeals:
        a['source_operator'] = names.get(a['source_operator_id'], 'Без сотрудника')
        a['closing_operator'] = names.get(a['closing_operator_id'], 'Без сотрудника') if a['closing_call_id'] else ''
    return dict(totals=summarize(appeals), operators=sorted(rows, key=lambda x: (x['operator'], x['operator_id'] or 0)),
        items=sorted(appeals, key=lambda a: (a['started_at'], a['id']), reverse=True), as_of=now,
        call_metrics=dict(target_calls=len(target), converted_calls=successes,
            conversion_rate=round(100*successes/len(target), 1) if target else None),
        policy='source_cohort_closed_only', legacy_window_count=sum(a['legacy_window'] for a in appeals))


def comparison(s, user, limit=500):
    from . import main as m
    now = datetime.utcnow()
    C = m.Call
    stmt = m.apply_group_filter(select(C.id).where(m.analysis_ready(), C.target == True,
        C.direction.in_(('incoming', 'outgoing')), C.started_at <= now), s, 0)
    stmt = m.apply_user_call_filter(stmt, user).order_by(C.started_at.desc(), C.id.desc()).limit(limit)
    ids = list(s.scalars(stmt))
    cutoff = s.scalar(select(m.func.max(C.id))) or 0
    snapshot = []
    appeals, calls = load(s, user, {}, now, ids, cutoff, snapshot)
    successes = sum(c['conversion_success'] for c in calls if ready(c) and c['target'])
    return dict(schema_version=1, app_version=m.APP_VERSION, as_of=now, selected_call_ids=ids,
        cutoff_call_id=cutoff, selected_count=len(ids), context_count=len(snapshot),
        config=conversion_chain.settings(s, m.getset), snapshot_calls=snapshot,
        call_metrics=dict(target_calls=len(ids), converted_calls=successes,
            conversion_rate=round(100*successes/len(ids), 1) if ids else None),
        appeal_metrics=summarize(appeals), appeals=appeals,
        note='Фиксированные целевые звонки и контекст на момент выгрузки. Телефоны заменены локальными номерами; текста и аудио нет. Связанные обращения учитываются один раз, включая начало вне последних звонков.')
