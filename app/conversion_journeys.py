"""Cross-call attribution. Never changes an AI result or invokes an AI service.

Only small call metadata columns are read. Derived links always reflect reanalysis,
deletion and window changes; manual decisions alone need durable storage.
"""
from collections import defaultdict, namedtuple
from datetime import datetime, timedelta
import csv
import io
import json

from fastapi import Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select, text, and_, or_, func
from sqlalchemy.exc import IntegrityError

CTX = {}
CallMetadata = namedtuple('CallMetadata', 'id phone direction operator_id started_at target conversion_success callback_promised')


def window_days(s):
    try:
        return max(1, min(90, int(CTX['getset'](s, 'conversion_window_days', '2'))))
    except ValueError:
        return 2


def attribute(calls, days, normalize, task_links=(), overrides=None, now=None):
    """One closing call -> one source. Multiple candidates require a decision."""
    now = now or datetime.utcnow()
    overrides = overrides or {}
    task_sources = defaultdict(set)
    for source, closing in task_links:
        task_sources[closing].add(source)
    call_index = {c.id: c for c in calls}
    reserved = {}
    for closing_id, source_id in overrides.items():
        source, closing = call_index.get(source_id), call_index.get(closing_id)
        if (source and closing and source.target and getattr(source, 'callback_promised', False) and source.direction == 'incoming' and
            not source.conversion_success and closing.conversion_success and
            timedelta(0) < closing.started_at-source.started_at <= timedelta(days=days)):
            reserved[source_id] = closing_id
    pending = defaultdict(list)
    journeys, by_source, ambiguous = [], {}, {}
    window = timedelta(days=days)
    for call in sorted(calls, key=lambda c: (c.started_at, c.id)):
        phone = normalize(call.phone) if pending or getattr(call, 'callback_promised', False) else ''
        # Extension numbers and hidden numbers must not accidentally join customers.
        phone = phone if 10 <= len(phone) <= 15 else ''
        # Calls are chronological: expired candidates cannot ever match again.
        # Keep equal-time candidates for the next call (zero delta is not a match).
        if phone in pending:
            pending[phone] = [j for j in pending[phone]
                              if call.started_at-j['source'].started_at <= window]
        candidates = [j for j in pending.get(phone, ()) if phone and
                      call.started_at > j['source'].started_at and
                      j['source'].id not in reserved]
        selected, method = None, ''
        if not call.conversion_success and len(candidates) == 1:
            candidates[0]['last_contact'] = call
        if call.conversion_success:
            if call.id in overrides:
                source = overrides[call.id]
                j = by_source.get(source)
                if j and getattr(j['source'], 'callback_promised', False) and not j['closing'] and timedelta(0) < call.started_at-j['source'].started_at <= window:
                    selected, method = j, 'manual'
            else:
                linked = [j for j in candidates if j['source'].id in task_sources[call.id]]
                if len(linked) == 1:
                    selected, method = linked[0], 'callback'
                elif len(candidates) == 1:
                    selected, method = candidates[0], 'phone'
                elif len(candidates) > 1:
                    ambiguous[call.id] = [j['source'].id for j in candidates]
            if selected:
                selected.update(closing=call, method=method, status='delayed')
                source_phone = normalize(selected['source'].phone)
                if selected in pending[source_phone]:
                    pending[source_phone].remove(selected)
                continue
        if call.direction == 'incoming' and call.target:
            j = dict(source=call, last_contact=call, closing=call if call.conversion_success else None,
                     method='same_call' if call.conversion_success else '',
                     status='immediate' if call.conversion_success else
                     ('open' if now <= call.started_at+window else 'expired')
                     if getattr(call, 'callback_promised', False) else 'unsuccessful')
            journeys.append(j)
            by_source[call.id] = j
            if not call.conversion_success and phone and getattr(call, 'callback_promised', False):
                pending[phone].append(j)
    unresolved = {source for sources in ambiguous.values() for source in sources}
    for j in journeys:
        if not j['closing'] and j['source'].id in unresolved:
            j['status'] = 'review'
    return journeys, ambiguous


def dataset(s, *, links_only=False):
    """Fresh metadata, never cached across requests or database changes.

    Counts and badges only need delayed links. Without an explicit unsuccessful
    incoming promise there can be no such link. Otherwise retain all promises
    and successful calls in their complete time span, including cross-phone
    manual links. Non-successful contacts only affect evidence in the full view.
    """
    c, t, override = CTX['Call'], CTX['Task'], CTX['ConversionOverride']
    ready = and_(
        c.status == 'processed', c.analysis_progress == 100, c.analysis_version >= 2,
        c.direction.in_(['incoming', 'outgoing']))
    stmt = select(c.id, c.phone, c.direction, c.operator_id, c.started_at,
                  c.target, c.conversion_success, c.callback_promised).where(ready)
    days = window_days(s)
    if links_only:
        promise = and_(c.direction == 'incoming', c.target.is_(True),
                       c.callback_promised.is_(True), c.conversion_success.is_not(True))
        first, last = s.execute(select(func.min(c.started_at), func.max(c.started_at))
                                .where(ready, promise)).one()
        if first is None:
            return [], {}
        stmt = stmt.where(c.started_at >= first, c.started_at <= last+timedelta(days=days),
                          or_(promise, c.conversion_success.is_(True)))
    # Attribute access on SQLAlchemy Row is costly in the inner matching loop.
    rows = [CallMetadata(*row) for row in s.execute(stmt)]
    tasks = s.execute(select(t.call_id, t.completed_by_call_id).where(
        t.call_id.is_not(None), t.completed_by_call_id.is_not(None))).all()
    overrides = dict(s.execute(select(override.closing_call_id, override.source_call_id)).all())
    return attribute(rows, days, CTX['clean_phone'], tasks, overrides)


def backfill_callback_promises(s):
    """Restore only existing verified AI evidence; never invoke an AI service."""
    c = CTX['Call']
    cache = CTX['deepseek_budget'].cache
    rows = s.execute(select(cache.c.call_id, cache.c.stage, cache.c.payload)
        .join(c, c.id == cache.c.call_id)
        .where(c.callback_promised.is_(None), cache.c.stage.in_(['deep_analysis', 'verify_callback_task']))
        .order_by(cache.c.created_at.desc(), cache.c.key)).all()
    seen, confirmed, negative = set(), 0, 0
    for call_id, stage, payload in rows:
        if call_id in seen: continue
        seen.add(call_id)
        try:
            data = json.loads(json.loads(payload)['choices'][0]['message']['content'])
            callback = data if stage == 'verify_callback_task' else data.get('callback', {})
            if not isinstance(callback, dict): continue
            if stage != 'verify_callback_task' and callback.get('needed', True): continue
            call = s.get(c, call_id)
            promised = CTX['actionable_callback'](callback, call.transcript or '') if stage == 'verify_callback_task' else False
            call.callback_promised = promised
            call.callback_evidence = str(callback.get('evidence') or '') if promised else ''
            confirmed += int(promised)
            negative += int(not promised)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
    s.commit()
    return {'confirmed': confirmed, 'not_promised': negative}


def visible(u, call):
    ids = CTX['user_operator_ids'](u)
    return not ids or call.operator_id in ids


def cohort_query(s, stmt, outcome='all', links=None):
    """Filter original incoming appeals, before period/operator filters are applied.

    Resolve links globally so a closing call outside a reporting period or handled
    by another operator never creates a second conversion in that cohort.
    """
    if outcome not in ('all', 'true', 'false', 'immediate', 'delayed', 'target'):
        raise HTTPException(422, 'Неверный результат конверсии обращения')
    if links is None:
        journeys, _ = dataset(s, links_only=True)
        links = {j['source'].id: j['closing'].id for j in journeys if j['status'] == 'delayed'}
    c = CTX['Call']
    stmt = stmt.where(c.direction == 'incoming', c.id.not_in(list(links.values())))
    ready = and_(c.status == 'processed', c.analysis_progress == 100, c.analysis_version >= 2)
    immediate = and_(ready, c.target, c.conversion_success)
    delayed = and_(ready, c.target, c.id.in_(list(links)))
    successful = or_(immediate, delayed)
    if outcome == 'target': stmt = stmt.where(ready, c.target)
    elif outcome == 'immediate': stmt = stmt.where(immediate)
    elif outcome == 'delayed': stmt = stmt.where(delayed)
    elif outcome == 'true': stmt = stmt.where(successful)
    elif outcome == 'false': stmt = stmt.where(ready, ~successful)
    return stmt, links


def table_stats(s, stmt, links=None):
    """Shared counts for the main table and Excel, attributed to source operators."""
    stmt, links = cohort_query(s, stmt, links=links)
    c = CTX['Call']
    stat_row = namedtuple('StatRow', 'id operator_id target conversion_success upsell_offered upsell_success sale_amount status analysis_progress analysis_version')
    rows = (stat_row(*row) for row in s.execute(stmt.with_only_columns(c.id, c.operator_id, c.target,
        c.conversion_success, c.upsell_offered, c.upsell_success, c.sale_amount,
        c.status, c.analysis_progress, c.analysis_version).order_by(None)))
    amounts = dict(s.execute(select(c.id, c.sale_amount).where(c.id.in_(list(links.values())))).all()) if links else {}
    def empty():
        return dict(total_calls=0, target_calls=0, immediate_calls=0, delayed_calls=0,
                    converted_calls=0, upsell_offered=0, upsell_success=0, sale_amount=0.0)
    totals, grouped = empty(), {}
    for row in rows:
        ready = row.status == 'processed' and row.analysis_progress == 100 and (row.analysis_version or 0) >= 2
        immediate = bool(ready and row.target and row.conversion_success)
        delayed = bool(ready and row.target and row.id in links)
        amount = amounts.get(links[row.id], 0) if delayed else row.sale_amount
        values = dict(total_calls=1, target_calls=int(bool(ready and row.target)),
                      immediate_calls=int(immediate), delayed_calls=int(delayed),
                      converted_calls=int(immediate or delayed), upsell_offered=int(bool(ready and row.upsell_offered)),
                      upsell_success=int(bool(ready and row.upsell_success)), sale_amount=float(amount or 0) if ready else 0)
        group = grouped.setdefault(row.operator_id, empty())
        for key, value in values.items():
            totals[key] += value
            group[key] += value
    for result in [totals, *grouped.values()]:
        result['sale_amount'] = round(result['sale_amount'], 2)
        result['conversion_rate'] = round(100*result['converted_calls']/max(result['target_calls'], 1), 1)
    return totals, grouped


def badges(s, u, ids):
    wanted = set(ids)
    if not wanted:
        return {}
    journeys, _ = dataset(s, links_only=True)
    result = {}
    for j in journeys:
        source, closing = j['source'], j['closing']
        if j['status'] != 'delayed': continue
        if source.id in wanted:
            result[source.id] = {'status': 'delayed', 'related_call_id': closing.id if visible(u, closing) else None}
        if closing.id in wanted and visible(u, source):
            result[closing.id] = {'status': 'closing', 'related_call_id': source.id}
    return result


def serialize(j, u, operators):
    source, closing = j['source'], j['closing']
    allowed = closing is not None and visible(u, closing)
    evidence = closing or j.get('last_contact') or source
    return dict(source_call_id=source.id, closing_call_id=closing.id if allowed else None,
                confirmation_call_id=evidence.id if visible(u, evidence) else None,
                phone=CTX['display_phone'](source.phone), status=j['status'], method=j['method'],
                source_at=CTX['msk_iso'](source.started_at),
                converted_at=CTX['msk_iso'](closing.started_at) if closing else None,
                source_operator_id=source.operator_id,
                source_operator=operators.get(source.operator_id, '—'),
                closing_operator_id=closing.operator_id if allowed else None,
                closing_operator=operators.get(closing.operator_id, '—') if allowed else '—',
                hours_to_conversion=round((closing.started_at-source.started_at).total_seconds()/3600, 2) if closing else None)


def install(app, ctx):
    CTX.update(ctx)
    db, current_user, admin, manager = (ctx[k] for k in ('db', 'current_user', 'admin', 'manager'))

    @app.get('/api/conversion/window')
    def get_window(u=Depends(current_user), s=Depends(db)):
        ctx['require_section'](u, 'conversion')
        return {'days': window_days(s)}

    @app.put('/api/conversion/window')
    def save_window(p: dict, u=Depends(admin), s=Depends(db)):
        days = p.get('days')
        if type(days) is not int or not 1 <= days <= 90:
            raise HTTPException(422, 'Укажите целое число дней от 1 до 90')
        ctx['setset'](s, 'conversion_window_days', str(days))
        s.commit()
        return {'days': days}

    @app.get('/api/conversion/journeys')
    def list_journeys(date_from: str = '', date_to: str = '', date_basis: str = 'source',
                      operator: int = 0, operator_ids: str = '', group_id: int = 0, operator_role: str = 'source',
                      page: int = 1, status: str = '', export: bool = False,
                      u=Depends(current_user), s=Depends(db)):
        ctx['require_feature'](s, 'conversion_enabled', 'Раздел «Конверсия»')
        ctx['require_section'](u, 'conversion')
        if date_basis not in ('source', 'conversion'):
            raise HTTPException(422, 'Неверный вид периода')
        if operator_role not in ('source', 'closing', 'either'):
            raise HTTPException(422, 'Неверная роль оператора')
        if status != 'pending':
            date_from, date_to = ctx['default_analytics_period'](date_from, date_to)
        try:
            start = datetime.fromisoformat(date_from) if date_from else datetime.min
            end = datetime.fromisoformat(date_to)+timedelta(days=1) if date_to else datetime.max
            selected = {int(x) for x in operator_ids.split(',') if x.strip()}
            if start.tzinfo or end.tzinfo or end <= start:
                raise ValueError()
        except ValueError:
            raise HTTPException(422, 'Неверный период или список операторов')
        group = ctx['group_operator_ids'](s, group_id) if group_id else None
        journeys, ambiguous = dataset(s)
        names = dict(s.execute(select(ctx['Operator'].id, ctx['Operator'].name)).all())
        days = window_days(s)
        allowed_operators = ctx['user_operator_ids'](u)
        rows = []
        for j in journeys:
            source, closing = j['source'], j['closing']
            dated = source if date_basis == 'source' else closing
            if (allowed_operators and source.operator_id not in allowed_operators) or not dated or not start <= dated.started_at < end:
                continue
            involved = {source.operator_id} if operator_role == 'source' else ({closing.operator_id} if closing else set())
            if operator_role == 'either': involved.add(source.operator_id)
            if operator and operator not in involved: continue
            if selected and source.operator_id not in selected: continue
            if group is not None and source.operator_id not in group: continue
            if status == 'pending':
                if j['status'] not in ('open', 'review'): continue
            elif status and status != j['status']: continue
            rows.append(j)
        rows.sort(key=lambda j: (j['source'].started_at, j['source'].id), reverse=True)
        immediate = sum(r['status'] == 'immediate' for r in rows)
        delayed = sum(r['status'] == 'delayed' for r in rows)
        elapsed = [round((r['closing'].started_at-r['source'].started_at).total_seconds()/3600, 2)
                   for r in rows if r['closing'] is not None]
        totals = dict(appeals=len(rows), immediate=immediate, delayed=delayed,
                      converted=immediate+delayed, rate=round(100*(immediate+delayed)/max(len(rows), 1), 1) if date_basis == 'source' else None,
                      mean_hours=round(sum(elapsed)/max(len(elapsed), 1), 1))
        operator_totals = {}
        for r in rows:
            oid = r['source'].operator_id
            op = operator_totals.setdefault(oid, dict(name=names.get(oid, '—'), received=0, converted=0, closed=0))
            op['received'] += 1
            op['converted'] += r['status'] in ('immediate', 'delayed')
            closing = r['closing']
            if closing is not None and closing.operator_id is not None and (not allowed_operators or closing.operator_id in allowed_operators):
                closer = operator_totals.setdefault(closing.operator_id, dict(name=names.get(closing.operator_id, '—'), received=0, converted=0, closed=0))
                closer['closed'] += 1
        if export:
            output = io.StringIO()
            writer = csv.writer(output, delimiter=';')
            writer.writerow(['Исходный звонок', 'Закрывающий звонок', 'Телефон', 'Результат', 'Принял', 'Закрыл', 'Дата обращения', 'Дата конверсии'])
            for journey in rows:
                r = serialize(journey, u, names)
                values = [r[k] or '' for k in ('source_call_id', 'closing_call_id', 'phone', 'status', 'source_operator', 'closing_operator', 'source_at', 'converted_at')]
                writer.writerow(["'"+v if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else v for v in values])
            return Response('\ufeff'+output.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="conversion-journeys.csv"'})
        pages = max(1, (len(rows)+24)//25)
        page = min(max(page, 1), pages)
        page_rows = rows[(page-1)*25:page*25]
        wanted = {j['source'].id for j in page_rows}
        candidates = defaultdict(list)
        candidate_ids = {cid for cid, sources in ambiguous.items() if wanted.intersection(sources)}
        if candidate_ids:
            c = ctx['Call']
            allowed_candidates = {cid for cid, oid in s.execute(select(c.id, c.operator_id).where(c.id.in_(candidate_ids)))
                                  if not allowed_operators or oid in allowed_operators}
            for cid, sources in ambiguous.items():
                if cid in allowed_candidates:
                    for sid in sources:
                        if sid in wanted: candidates[sid].append(cid)
        items = []
        for j in page_rows:
            item = serialize(j, u, names)
            item['deadline_at'] = ctx['msk_iso'](j['source'].started_at+timedelta(days=days))
            item['candidate_call_ids'] = candidates[j['source'].id]
            items.append(item)
        return dict(items=items, totals=totals, operators=list(operator_totals.values()),
                    page=page, pages=pages, window_days=days, date_basis=date_basis)

    @app.get('/api/calls/{cid}/journey')
    def call_journey(cid: int, u=Depends(current_user), s=Depends(db)):
        ctx['require_section'](u, 'calls')
        c = s.get(ctx['Call'], cid)
        if not c: raise HTTPException(404)
        ctx['ensure_call_access'](s, u, c)
        journeys, ambiguous = dataset(s)
        names = dict(s.execute(select(ctx['Operator'].id, ctx['Operator'].name)).all())
        related = [serialize(j, u, names) for j in journeys if visible(u, j['source']) and
                   (j['source'].id == cid or j['closing'] is not None and j['closing'].id == cid)]
        sources = {j['source'].id: j['source'] for j in journeys}
        candidates = [i for i in ambiguous.get(cid, []) if i in sources and visible(u, sources[i])]
        ready = c.status == 'processed' and c.analysis_progress == 100 and c.analysis_version >= 2
        return dict(items=related, candidates=candidates, window_days=window_days(s),
                    current_result=bool(c.conversion_success) if ready else None,
                    can_link=bool(c.conversion_success and ready))

    @app.put('/api/calls/{cid}/journey')
    def set_link(cid: int, p: dict, u=Depends(manager), s=Depends(db)):
        # NULL suppresses automatic attribution; DELETE restores it.
        ctx['require_section'](u, 'calls')
        if s.get_bind().dialect.name == 'postgresql':
            s.execute(text('SELECT pg_advisory_xact_lock(212100)'))
        closing = s.get(ctx['Call'], cid)
        if not closing: raise HTTPException(404)
        ctx['ensure_call_access'](s, u, closing)
        source_id = p.get('source_call_id')
        if source_id is not None and type(source_id) is not int:
            raise HTTPException(422, 'Укажите номер исходного звонка')
        if source_id is not None:
            source = s.get(ctx['Call'], source_id)
            if not source: raise HTTPException(404, 'Исходный звонок не найден')
            ctx['ensure_call_access'](s, u, source)
            if (source.direction != 'incoming' or not source.target or not source.callback_promised or source.conversion_success or
                not closing.conversion_success or
                any(c.status != 'processed' or c.analysis_progress != 100 or c.analysis_version < 2 for c in (source, closing)) or
                not timedelta(0) < closing.started_at-source.started_at <= timedelta(days=window_days(s))):
                raise HTTPException(422, 'Нужны целевой входящий без конверсии и успешный последующий звонок в пределах периода')
            journeys, _ = dataset(s)
            if any(j['source'].id == source_id and j['closing'] is not None and j['closing'].id != cid for j in journeys):
                raise HTTPException(409, 'Обращение уже связано с другим успешным звонком')
        model = ctx['ConversionOverride']
        obj = s.get(model, cid)
        if obj is None:
            obj = model(closing_call_id=cid)
            s.add(obj)
        obj.source_call_id, obj.updated_at, obj.user_id = source_id, datetime.utcnow(), u.id
        try: s.commit()
        except IntegrityError:
            s.rollback()
            raise HTTPException(409, 'Обращение уже связано с другим звонком')
        return {'ok': True}

    @app.delete('/api/calls/{cid}/journey')
    def reset_link(cid: int, u=Depends(manager), s=Depends(db)):
        ctx['require_section'](u, 'calls')
        c = s.get(ctx['Call'], cid)
        if not c: raise HTTPException(404)
        ctx['ensure_call_access'](s, u, c)
        row = s.get(ctx['ConversionOverride'], cid)
        if row: s.delete(row)
        s.commit()
        return {'ok': True}
