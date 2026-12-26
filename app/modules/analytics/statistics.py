"""Statistics page aggregates. Dates and hours follow the Moscow time shown in calls."""
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import and_, case, func, select, union_all, exists, or_
from sqlalchemy.orm import aliased

from app.modules.calls.models import Call, MissedCall
from app.modules.calls.queries import _chart_reason_expr, moscow_sql_timestamp, normalize_topic, sql_iso_weekday, analysis_ready
from app.modules.identity.access import apply_user_call_filter, require_section, user_operator_ids
from app.modules.operators.models import MangoGroup, Operator
from app.modules.operators.policy import apply_group_filter, group_operator_ids, selected_operator_ids

from .cache import _CHARTS_CACHE, _CHARTS_CACHE_TTL, store_charts_result
from .metrics import _chart_metrics


def charts_response(s, u, date_from='', date_to='', operator_ids='', group_id=0, direction='', topic='',target='',emotion='',conversion='',min_score=-1,max_score=-1,weekday=0,hour=-1,hour_to=-1,part='all'):
    require_section(u, 'charts')
    if part not in ('all','summary'):
        raise HTTPException(422,'Неизвестная часть статистики')
    if direction not in ('', 'incoming', 'outgoing'):
        raise HTTPException(422, 'Неизвестный тип звонка')
    if target not in ('','true','false') or conversion not in ('','true','false') or emotion not in ('','negative','neutral','positive'):
        raise HTTPException(422,'Неверный фильтр анализа')
    if not (0 <= weekday <= 7 and -1 <= hour <= 23 and -1 <= hour_to <= 23) or (hour_to >= 0 and (hour < 0 or hour_to < hour)):
        raise HTTPException(422,'Некорректный диапазон времени')
    if min_score < -1 or max_score < -1 or min_score > 100 or max_score > 100 or (min_score >= 0 and max_score >= 0 and min_score > max_score):
        raise HTTPException(422,'Некорректный диапазон оценки')
    today = datetime.now(timezone(timedelta(hours=3))).date()
    try:
        start = datetime.fromisoformat(date_from).date() if date_from else today-timedelta(days=29)
        end = datetime.fromisoformat(date_to).date() if date_to else today
    except ValueError:
        raise HTTPException(422, 'Неверный формат даты')
    if end < start:
        raise HTTPException(422, 'Дата окончания раньше даты начала')
    if (end-start).days > 366:
        raise HTTPException(422, 'Для статистики выберите период не более 367 дней')
    try:
        selected = {int(x) for x in operator_ids.split(',') if x.strip()}
    except ValueError:
        raise HTTPException(422, 'Неверный список операторов')
    selected_requested = bool(selected)
    allowed = user_operator_ids(u)
    if allowed:
        selected = selected & allowed if selected else set(allowed)
    cache_key = (u.id, start.isoformat(), end.isoformat(), tuple(sorted(selected)), selected_requested, group_id,
                 tuple(sorted(allowed)),direction,topic,target,emotion,conversion,min_score,max_score,weekday,hour,hour_to,part,'statistics-v5')
    cached = _CHARTS_CACHE.get(cache_key)
    if cached and time.monotonic()-cached[0] < _CHARTS_CACHE_TTL:
        return cached[1]

    has_groups = bool(s.scalar(select(func.count(MangoGroup.id))) or 0)
    available_ids = group_operator_ids(s, group_id) if has_groups else selected_operator_ids(s)
    if allowed:
        available_ids &= allowed
    available_operators = [{'id': o.id, 'name': o.name} for o in s.scalars(
        select(Operator).where(Operator.id.in_(available_ids)).order_by(Operator.name)).all()]

    def bounds(a, b):
        return (datetime.combine(a, datetime.min.time())-timedelta(hours=3),
                datetime.combine(b+timedelta(days=1), datetime.min.time())-timedelta(hours=3))

    def time_filtered(stmt, column):
        local = moscow_sql_timestamp(s,column)
        if weekday: stmt=stmt.where(sql_iso_weekday(s,local)==weekday)
        if hour >= 0: stmt=stmt.where(func.extract('hour',local).between(hour,hour_to if hour_to >= 0 else hour))
        return stmt

    def call_stmt(a,b,filtered=True):
        lo, hi = bounds(a, b)
        stmt = apply_user_call_filter(apply_group_filter(select(Call), s, group_id), u).where(
            Call.started_at >= lo, Call.started_at < hi)
        if selected_requested or allowed:
            stmt = stmt.where(Call.operator_id.in_(selected))
        if direction: stmt=stmt.where(Call.direction==direction)
        if not filtered: return stmt
        stmt=time_filtered(stmt,Call.started_at)
        if topic: stmt=stmt.where(Call.topic.in_(matching_topics))
        if target: stmt=stmt.where(analysis_ready(),Call.target==(target=='true'))
        if conversion: stmt=stmt.where(analysis_ready(),Call.conversion_success==(conversion=='true'))
        if emotion:
            condition={'negative':Call.emotion_score<0,'neutral':Call.emotion_score==0,'positive':Call.emotion_score>0}[emotion]
            stmt=stmt.where(analysis_ready(),condition)
        if min_score >= 0 or max_score >= 0:
            stmt=stmt.where(analysis_ready(),Call.quality_eligible==True)
            if min_score >= 0: stmt=stmt.where(Call.custom_score>=min_score)
            if max_score >= 0: stmt=stmt.where(Call.custom_score<=max_score)
        return stmt

    def missed_stmt(a, b):
        lo, hi = bounds(a, b)
        stmt = select(MissedCall).where(MissedCall.started_at >= lo, MissedCall.started_at < hi)
        stmt=time_filtered(stmt,MissedCall.started_at)
        if direction == 'outgoing' or topic or target or emotion or conversion or min_score >= 0 or max_score >= 0:
            stmt = stmt.where(False)
        visible_ids = available_ids & selected if selected_requested or allowed else available_ids
        if u.role in ('admin', 'supervisor') and not group_id and not selected_requested:
            stmt = stmt.where(or_(MissedCall.operator_id.in_(visible_ids), MissedCall.operator_id.is_(None)))
        else:
            stmt = stmt.where(MissedCall.operator_id.in_(visible_ids))
        return stmt

    def missed_metrics(stmt):
        callback = aliased(Call)
        callback_deadline = (func.datetime(MissedCall.started_at, '+1 day')
                             if s.bind.dialect.name == 'sqlite'
                             else MissedCall.started_at+timedelta(days=1))
        callback_exists = exists(select(callback.id).where(
            callback.direction == 'outgoing', callback.phone == MissedCall.phone,
            callback.duration > 0, callback.recording_id != '',
            callback.started_at > MissedCall.started_at,
            callback.started_at <= callback_deadline))
        view = stmt.with_only_columns(MissedCall.id, callback_exists.label('called_back')).subquery()
        return s.execute(select(func.count().label('missed'),
            func.coalesce(func.sum(case((view.c.called_back, 1), else_=0)), 0).label('with_callback'))
            .select_from(view)).mappings().one()

    topic_values=s.scalars(call_stmt(start,end,False).with_only_columns(Call.topic).distinct()).all()
    span=(end-start).days+1
    matching_topics=[]
    if topic:
        previous_topics=s.scalars(call_stmt(start-timedelta(days=span),start-timedelta(days=1),False)
                                    .with_only_columns(Call.topic).distinct()).all()
        matching_topics=[t for t in set(topic_values+previous_topics) if normalize_topic(t)==topic]
    available_topics=sorted({normalize_topic(t) for t in topic_values if t},key=str.casefold)
    if topic and topic not in available_topics: available_topics.append(topic)
    current = call_stmt(start, end)
    missed = missed_stmt(start, end)
    summary_key = (*cache_key[:-2], 'summary', cache_key[-1])
    summary_cached = _CHARTS_CACHE.get(summary_key) if part == 'all' else None
    if summary_cached and time.monotonic()-summary_cached[0] < _CHARTS_CACHE_TTL:
        metrics = dict(summary_cached[1]['metrics'])
    else:
        metrics = _chart_metrics(s, current)
    if part == 'summary':
        # Callback matching, distinct clients and chart breakdowns can wait.
        metrics['missed'] = s.scalar(select(func.count()).select_from(
            missed.with_only_columns(MissedCall.id).subquery())) or 0
        metrics['total_calls'] = metrics['calls']+metrics['missed']
        metrics['minutes'] = round((metrics['duration'] or 0)/60, 1)
        result = {'period': {'date_from':start.isoformat(),'date_to':end.isoformat()},
                  'metrics':metrics,'available_operators':available_operators,'available_topics':available_topics}
        store_charts_result(cache_key, result, time.monotonic())
        return result
    missed_row = missed_metrics(missed)
    metrics['missed'] = missed_row['missed']
    metrics['missed_with_callback'] = missed_row['with_callback']
    metrics['missed_without_callback'] = missed_row['missed']-missed_row['with_callback']
    metrics['total_calls'] = metrics['calls']+metrics['missed']
    metrics['minutes'] = round((metrics['duration'] or 0)/60, 1)
    phones = union_all(
        current.with_only_columns(Call.phone).where(Call.phone.is_not(None), Call.phone != ''),
        missed.with_only_columns(MissedCall.phone).where(MissedCall.phone.is_not(None), MissedCall.phone != '')
    ).subquery()
    metrics['clients'] = s.scalar(select(func.count(func.distinct(phones.c.phone)))) or 0
    emotions = [('Негативные', 'negative', metrics['negative']),
                ('Нейтральные', 'neutral', metrics['neutral']),
                ('Позитивные', 'positive', metrics['positive'])]
    emotion_total = sum(x[2] for x in emotions)
    emotion_distribution = [{'name': name, 'key': key, 'count': count,
                'pct': round(count/max(emotion_total, 1)*100, 1)} for name, key, count in emotions]

    local = moscow_sql_timestamp(s, Call.started_at)
    day = func.date(local).label('day')
    ready = and_(Call.status == 'processed', Call.analysis_progress == 100, Call.analysis_version >= 2)
    counted = lambda cond: func.coalesce(func.sum(case((cond, 1), else_=0)), 0)
    daily_rows = s.execute(current.with_only_columns(day, func.count().label('calls'),
        counted(Call.direction == 'incoming').label('incoming'),
        counted(Call.direction == 'outgoing').label('outgoing'),
        counted(and_(ready, Call.target, Call.conversion_success)).label('converted'),
        counted(and_(ready, Call.target)).label('target'),
        counted(and_(ready, Call.emotion_score < 0)).label('negative'),
        counted(ready).label('processed')).group_by(day)).mappings().all()
    raw_days = {str(r['day']): r for r in daily_rows}
    daily = []
    cursor = start
    while cursor <= end:
        r = raw_days.get(cursor.isoformat(), {})
        calls_n = int(r.get('calls', 0) or 0)
        target_n = int(r.get('target', 0) or 0)
        converted_n = int(r.get('converted', 0) or 0)
        neg_n = int(r.get('negative', 0) or 0)
        processed_n = int(r.get('processed', 0) or 0)
        daily.append({'date': cursor.isoformat(), 'calls': calls_n,
                      'incoming': int(r.get('incoming', 0) or 0),
                      'outgoing': int(r.get('outgoing', 0) or 0),
                      'converted': converted_n,
                      'conversion_rate': round(converted_n/max(target_n, 1)*100, 1),
                      'negative': neg_n,
                      'negative_rate': round(neg_n/max(processed_n, 1)*100, 1)})
        cursor += timedelta(days=1)

    weekday_expr = sql_iso_weekday(s, local).label('weekday')
    hour_expr = func.extract('hour', local).label('hour')
    heatmap = [{'weekday': int(r.weekday), 'hour': int(r.hour), 'count': r.count}
               for r in s.execute(current.with_only_columns(weekday_expr, hour_expr, func.count().label('count'))
                   .group_by(weekday_expr, hour_expr)).all()]
    op_view = current.with_only_columns(Call.operator_id, Call.direction, Call.target,
        Call.conversion_success, Call.quality_eligible, Call.custom_score,
        Call.emotion_score, Call.duration, ready.label('ready')).subquery()
    ov = op_view.c
    op_rows = s.execute(select(Operator.id, Operator.name,
        func.count(ov.operator_id).label('calls'),
        func.coalesce(func.avg(case((ov.quality_eligible == True, ov.custom_score), else_=None)), 0).label('quality'),
        counted(and_(ov.ready, ov.target == True)).label('target'),
        counted(and_(ov.ready, ov.target == True, ov.conversion_success == True)).label('converted'),
        counted(and_(ov.ready, ov.emotion_score < 0)).label('negative'),
        func.coalesce(func.sum(ov.duration), 0).label('duration'))
        .join(op_view, ov.operator_id == Operator.id).group_by(Operator.id, Operator.name)
        .order_by(func.count(ov.operator_id).desc())).mappings().all()
    operators = []
    for r in op_rows:
        x = dict(r)
        x.update(quality=round(float(x['quality'] or 0), 1),
                 conversion_rate=round(x['converted']/max(x['target'], 1)*100, 1),
                 negative_rate=round(x['negative']/max(x['calls'], 1)*100, 1),
                 avg_duration=round(x['duration']/max(x['calls'], 1), 1))
        operators.append(x)
    topic_map = {}
    for name, count in s.execute(current.with_only_columns(Call.topic, func.count())
            .group_by(Call.topic)).all():
        key = normalize_topic(name)
        topic_map[key] = topic_map.get(key, 0)+count
    topics = [{'name': name, 'count': count, 'pct': round(count/max(metrics['calls'], 1)*100, 1)}
              for name, count in sorted(topic_map.items(), key=lambda x: -x[1])]
    reason = _chart_reason_expr().label('reason')
    reasons = [{'name': r.reason, 'count': r.count,
                'pct': round(r.count/max(metrics['calls'], 1)*100, 1)}
               for r in s.execute(current.where((Call.target == False) | (Call.status == 'no_speech'))
                   .with_only_columns(reason, func.count().label('count'))
                   .group_by(reason).order_by(func.count().desc())).all()]

    span = (end-start).days+1
    prev_end = start-timedelta(days=1)
    prev_start = prev_end-timedelta(days=span-1)
    previous = _chart_metrics(s, call_stmt(prev_start, prev_end))
    previous['total_calls'] = previous['calls']+missed_metrics(missed_stmt(prev_start, prev_end))['missed']
    comparison = {}
    for key in ('total_calls', 'quality', 'conversion_rate', 'negative_rate', 'upsell_rate'):
        cur, old = float(metrics[key] or 0), float(previous[key] or 0)
        comparison[key] = {'current': round(cur, 1), 'previous': round(old, 1),
                           'change_pct': round((cur-old)/abs(old)*100, 1) if old else (100.0 if cur else 0.0)}
    result = {
        'period': {'date_from': start.isoformat(), 'date_to': end.isoformat(),
                   'previous_from': prev_start.isoformat(), 'previous_to': prev_end.isoformat()},
        'metrics': metrics, 'daily': daily, 'heatmap': heatmap, 'operators': operators,
        'available_operators': available_operators, 'available_topics': available_topics, 'topics': topics,
        'non_target_reasons': reasons, 'emotion': emotion_distribution,
        'upsell': {'total_calls': metrics['total_calls'], 'processed': metrics['processed'],
                   'target': metrics['target'], 'offered': metrics['upsell_offered'],
                   'success': metrics['upsell_success'], 'rate': metrics['upsell_rate']},
        'funnel': {'total_calls': metrics['total_calls'], 'processed': metrics['processed'],
                   'target': metrics['target'], 'success': metrics['converted'],
                   'rate': metrics['conversion_rate']},
        'load': [{'id': x['id'], 'name': x['name'], 'calls': x['calls'],
                  'duration': x['duration'], 'avg_duration': x['avg_duration']} for x in operators],
        'comparison': comparison,
    }
    store_charts_result(cache_key, result, time.monotonic())
    return result
