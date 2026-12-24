"""Shared call predicates and the list query used by UI, reports and exports."""
import re
from datetime import datetime, timedelta
from fastapi import HTTPException
from sqlalchemy import select, func, text, and_, case, cast, Integer
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.identity.models import User
from app.modules.tasks.models import Task
from app.modules.identity.access import apply_user_call_filter
from app.modules.tasks.constants import TASK_STATE_STATUSES, TASK_STATUSES, TASK_PRIMARY_STATUSES
from app.modules.tasks.service import canonical_task_status

CANONICAL_TOPICS = [
    'Заказ / заявка','Подтверждение заказа / записи','Продажа / консультация','Дополнительная продажа','Доставка / логистика',
    'Запись / бронирование','Перенос / отмена','Оплата / возврат','Наличие / ассортимент','Цена / условия',
    'Поддержка / проблема','Жалоба / претензия','Обратный звонок / ожидание','Документы / договор','Обратная связь','Другое'
]

def moscow_sql_timestamp(s:Session, column):
    """SQL expression matching the UTC to Moscow conversion used by call views."""
    if s.bind.dialect.name=='sqlite':
        return func.datetime(column, '+3 hours')
    return column + text("interval '3 hours'")


def sql_iso_weekday(s:Session, column):
    if s.bind.dialect.name=='sqlite':
        return (cast(func.strftime('%w', column), Integer)+6) % 7+1
    return func.extract('isodow', column)


def normalize_topic(value:str):
    raw=(value or '').strip(); q=raw.lower().replace('ё','е')
    rules=[
      ('Жалоба / претензия',['жалоб','претенз','недовол','качество обслуживания']),
      ('Подтверждение заказа / записи',['подтвержден','подтверждение заказа','подтверждение записи','подтвердить заказ','подтвердить запись']),
      ('Перенос / отмена',['отмен','перенос','перенести']),
      ('Оплата / возврат',['оплат','возврат','чек','эквайр']),
      ('Доставка / логистика',['достав','курьер','логист','самовывоз']),
      ('Запись / бронирование',['запис','брон','бронир']),
      ('Дополнительная продажа',['допрод','дополнительн','апсел','upsell']),
      ('Наличие / ассортимент',['налич','ассортимент','меню','состав товара','состав блюда']),
      ('Цена / условия',['цен','стоимост','тариф','услов']),
      ('Обратный звонок / ожидание',['перезвон','обратн','ожидан','ждать']),
      ('Документы / договор',['договор','документ','акт','счет']),
      ('Поддержка / проблема',['не работает','проблем','неисправ','ошибк','техническ']),
      ('Продажа / консультация',['консультац','продаж','предложен','подбор']),
      ('Заказ / заявка',['заказ','заявк']),
      ('Обратная связь',['отзыв','благодар','обратная связь']),
    ]
    for canonical, words in rules:
        if any(w in q for w in words): return canonical
    if raw in CANONICAL_TOPICS: return raw
    return 'Другое'

def analysis_ready():
    # The worker only marks a call processed after a non-empty transcript and a
    # completed analysis. Do not detoast transcript bodies in every list/count.
    return and_(Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2)

def is_analysis_ready(call):
    return call.status=='processed' and call.analysis_progress==100 and call.analysis_version>=2

def apply_basic_call_filters(stmt,date_from='',date_to='',direction='',operator=0,topic='',target='',conversion='',upsell_offered='',upsell_success=''):
    if direction: stmt=stmt.where(Call.direction==direction)
    if operator: stmt=stmt.where(Call.operator_id==operator)
    if topic: stmt=stmt.where(Call.topic==normalize_topic(topic))
    if target in ('true','false'): stmt=stmt.where(analysis_ready(),Call.target==(target=='true'))
    if conversion in ('true','false'): stmt=stmt.where(analysis_ready(),Call.conversion_success==(conversion=='true'))
    if upsell_offered in ('true','false'): stmt=stmt.where(analysis_ready(),Call.upsell_offered==(upsell_offered=='true'))
    if upsell_success in ('true','false'): stmt=stmt.where(analysis_ready(),Call.upsell_success==(upsell_success=='true'))
    try:
        if date_from: stmt=stmt.where(Call.started_at>=datetime.fromisoformat(date_from))
        if date_to: stmt=stmt.where(Call.started_at<datetime.fromisoformat(date_to)+timedelta(days=1))
    except ValueError: raise HTTPException(422,'Неверный формат даты')
    return stmt

def _chart_reason_expr():
    reason=func.lower(func.coalesce(Call.non_target_reason,''))
    return case(
        (Call.status=='no_speech','Речь не распознана'),
        (reason.ilike('%ошиб%номер%'),'Ошибочный номер'),
        (reason.ilike('%спам%'),'Спам / реклама'),
        ((reason.ilike('%корот%'))|(reason.ilike('%обрыв%'))|(reason.ilike('%тишин%'))|(reason.ilike('%нет реч%')),'Короткий звонок / обрыв'),
        ((reason.ilike('%служеб%'))|(reason.ilike('%внутрен%')),'Служебный разговор'),
        ((reason.ilike('%не по%'))|(reason.ilike('%нецел%')),'Обращение не по деятельности'),
        else_='Другая причина')

class CallQueries:
    def __init__(self, *, apply_group_filter, keyword_call_ids):
        self.apply_group_filter = apply_group_filter
        self.keyword_call_ids = keyword_call_ids

    def filtered_calls_query(self,direction:str='',operator:int=0,operator_ids:str='',topic:str='',criterion:str='',q:str='',favorite:bool=False,page:int=0,page_size:int=100,group_id:int=0,date_from:str='',date_to:str='',phone:str='',min_duration:int=0,max_duration:int=0,min_score:float=-1,max_score:float=-1,conversion:str='',target:str='',upsell_offered:str='',upsell_success:str='',emotion:str='',task_status:str='',hour:int=-1,hour_to:int=-1,weekday:int=0,non_target_reason:str='',tz:str='',s:Session=None,u:User=None):
        stmt=self.apply_group_filter(select(Call),s,group_id).order_by(Call.started_at.desc())
        if u: stmt=apply_user_call_filter(stmt,u)
        if direction: stmt=stmt.where(Call.direction==direction)
        if operator: stmt=stmt.where(Call.operator_id==operator)
        if operator_ids:
            try: selected_ops={int(x) for x in operator_ids.split(',') if x.strip()}
            except ValueError: raise HTTPException(422,'Неверный список операторов')
            if selected_ops: stmt=stmt.where(Call.operator_id.in_(selected_ops))
        if phone: stmt=stmt.where(Call.phone.contains(phone))
        if min_duration: stmt=stmt.where(Call.duration>=min_duration)
        if max_duration: stmt=stmt.where(Call.duration<=max_duration)
        if min_score>=0: stmt=stmt.where(Call.custom_score>=min_score)
        if max_score>=0: stmt=stmt.where(Call.custom_score<=max_score)
        if conversion in ('true','false'): stmt=stmt.where(analysis_ready(),Call.conversion_success==(conversion=='true'))
        if target in ('true','false'): stmt=stmt.where(analysis_ready(),Call.target==(target=='true'))
        if upsell_offered in ('true','false'): stmt=stmt.where(analysis_ready(),Call.upsell_offered==(upsell_offered=='true'))
        if upsell_success in ('true','false'): stmt=stmt.where(analysis_ready(),Call.upsell_success==(upsell_success=='true'))
        if emotion=='negative': stmt=stmt.where(analysis_ready(),Call.emotion_score<0)
        elif emotion=='neutral': stmt=stmt.where(analysis_ready(),Call.emotion_score==0)
        elif emotion=='positive': stmt=stmt.where(analysis_ready(),Call.emotion_score>0)
        if task_status:
            task_status=str(task_status).strip().lower()
            if task_status in TASK_STATE_STATUSES: task_condition=Task.status.in_(TASK_STATE_STATUSES[task_status])
            else:
                task_status=canonical_task_status(task_status)
                if task_status not in TASK_STATUSES: raise HTTPException(422,'Неверный статус задачи')
                task_condition=Task.status.in_(TASK_PRIMARY_STATUSES) if task_status=='active' else Task.status==task_status
            stmt=stmt.where(Call.id.in_(select(Task.call_id).where(task_condition,Task.call_id.is_not(None))))
        if tz not in ('','msk'): raise HTTPException(422,'Неизвестный часовой пояс')
        local_time=moscow_sql_timestamp(s,Call.started_at) if tz=='msk' else Call.started_at
        if 0<=hour<=23:
            hour_value=func.extract('hour',local_time)
            stmt=stmt.where(hour_value.between(hour,min(hour_to,23))) if hour_to>=hour else stmt.where(hour_value==hour)
        if 1<=weekday<=7: stmt=stmt.where(sql_iso_weekday(s,local_time)==weekday)
        if non_target_reason:
            allowed_reasons={'Ошибочный номер','Спам / реклама','Короткий звонок / обрыв','Служебный разговор','Обращение не по деятельности','Речь не распознана','Другая причина'}
            if non_target_reason not in allowed_reasons: raise HTTPException(422,'Неверная причина нецелевого звонка')
            stmt=stmt.where(_chart_reason_expr()==non_target_reason,(Call.target==False)|(Call.status=='no_speech'))
        if criterion=='processed': stmt=stmt.where(analysis_ready())
        elif criterion=='needs_reanalysis': stmt=stmt.where(Call.analysis_version<2,Call.status!='no_speech')
        elif criterion=='no_speech': stmt=stmt.where(Call.status=='no_speech')
        elif criterion=='excluded': stmt=stmt.where(Call.analysis_version>=2,Call.quality_eligible==False)
        elif criterion=='scored': stmt=stmt.where(Call.analysis_version>=2,Call.quality_eligible==True)
        elif criterion and criterion!='all': stmt=stmt.where(Call.custom_details_json.ilike(f'%{criterion}%'))
        try:
            offset=timedelta(hours=3) if tz=='msk' else timedelta()
            if date_from: stmt=stmt.where(Call.started_at>=datetime.fromisoformat(date_from)-offset)
            if date_to: stmt=stmt.where(Call.started_at<datetime.fromisoformat(date_to)+timedelta(days=1)-offset)
        except ValueError: raise HTTPException(422,'Неверный формат даты')
        if favorite: stmt=stmt.where(Call.favorite==True)
        if q:
            terms=re.findall(r'[0-9A-Za-zА-Яа-яЁё-]+',q)
            matched_ids=self.keyword_call_ids(s,terms,limit=10000)
            stmt=stmt.where(Call.id.in_(matched_ids)) if matched_ids else stmt.where(text('0=1'))
        # page=0 keeps the legacy array response used by analytics and favorites.
        # The main calls screen requests page>=1 and receives full pagination metadata.
        if topic: stmt=stmt.where(Call.topic==normalize_topic(topic))
        return stmt
