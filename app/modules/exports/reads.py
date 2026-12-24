"""Read queries and projections for exports; the service owns job state."""
import json
from datetime import timedelta
from fastapi import HTTPException
from sqlalchemy import select, func, and_, case
from sqlalchemy.orm import Session
from app import conversion_chain
from app.modules.calls.models import Call
from app.modules.identity.models import User
from app.modules.operators.models import Operator, MangoGroup
from app.modules.reports.models import Report, ReportCall, HistoricalReportOrder
from app.modules.criteria.models import Criterion

def _as_int(value,default=0):
    try: return int(value)
    except (TypeError,ValueError): return default


def _as_float(value,default=-1):
    try: return float(value)
    except (TypeError,ValueError): return default


class ExportReadQueries:
    def _export_query(self,s:Session,u:User,source_type:str,filters:dict,report_id:int=0,cutoff_call_id:int=0):
        group_id=_as_int(filters.get('group_id'))
        if source_type=='calls':
            stmt=self.queries.filtered_calls_query(
                direction=str(filters.get('direction') or ''),operator=_as_int(filters.get('operator')),
                operator_ids=str(filters.get('operator_ids') or ''),topic=str(filters.get('topic') or ''),
                criterion=str(filters.get('criterion') or ''),q=str(filters.get('q') or ''),
                group_id=group_id,date_from=str(filters.get('date_from') or ''),date_to=str(filters.get('date_to') or ''),
                phone=str(filters.get('phone') or ''),min_duration=_as_int(filters.get('min_duration')),
                max_duration=_as_int(filters.get('max_duration')),min_score=_as_float(filters.get('min_score')),
                max_score=_as_float(filters.get('max_score')),conversion=str(filters.get('conversion') or ''),
                target=str(filters.get('target') or ''),upsell_offered=str(filters.get('upsell_offered') or ''),
                upsell_success=str(filters.get('upsell_success') or ''),emotion=str(filters.get('emotion') or ''),
                task_status=str(filters.get('task_status') or ''),hour=_as_int(filters.get('hour'),-1),
                hour_to=_as_int(filters.get('hour_to'),-1),weekday=_as_int(filters.get('weekday')),
                non_target_reason=str(filters.get('non_target_reason') or ''),s=s,u=u)
        elif source_type=='conversion':
            date_from,date_to=self.queries.default_analytics_period(str(filters.get('date_from') or ''),str(filters.get('date_to') or ''))
            stmt=self.queries.filtered_calls_query(
                direction=conversion_chain.direction(str(filters.get('direction') or '')),criterion='all',operator=_as_int(filters.get('operator')),operator_ids=str(filters.get('operator_ids') or ''),
                topic=str(filters.get('topic') or ''),group_id=group_id,date_from=date_from,date_to=date_to,
                conversion=str(filters.get('conversion') or ''),target=str(filters.get('target') or ''),
                upsell_offered=str(filters.get('upsell_offered') or ''),upsell_success=str(filters.get('upsell_success') or ''),s=s,u=u)
            stmt=stmt.where(Call.direction.in_(['incoming','outgoing']))
        elif source_type in ('reports','custom_report'):
            raw_date_from=str(filters.get('date_from') or ''); raw_date_to=str(filters.get('date_to') or '')
            report=None
            if source_type=='custom_report':
                report=s.get(Report,report_id)
                if not report or report.system: raise RuntimeError('Пользовательский отчёт не найден')
                if not raw_date_from and not raw_date_to and report.report_type=='historical':
                    order=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.report_id==report_id).order_by(HistoricalReportOrder.created_at.desc(),HistoricalReportOrder.id.desc()).limit(1))
                    if order:
                        raw_date_from=order.date_from.isoformat()
                        raw_date_to=(self.queries.today() if order.continue_new_calls else order.date_to).isoformat()
            date_from,date_to=self.queries.default_analytics_period(raw_date_from,raw_date_to)
            ids=self.queries.report_filtered_query(s,group_id,date_from,date_to,str(filters.get('topic') or ''),str(filters.get('emotion') or ''),
                str(filters.get('direction') or ''),str(filters.get('operator_ids') or ''),str(filters.get('target') or ''),
                str(filters.get('conversion') or ''),str(filters.get('criterion') or ''),_as_float(filters.get('min_score')),
                _as_float(filters.get('max_score')),u)
            if source_type=='custom_report':
                ids=ids.where(Call.id.in_(select(ReportCall.call_id).where(ReportCall.report_id==report_id)))
            stmt=select(Call).where(Call.id.in_(ids)).order_by(Call.started_at.desc())
        else:
            raise HTTPException(422,'Неизвестный тип выгрузки')
        if cutoff_call_id: stmt=stmt.where(Call.id<=cutoff_call_id)
        return stmt

    def _export_filter_labels(self,s:Session,filters:dict):
        labels=[]
        simple={'date_from':'Дата от','date_to':'Дата до','phone':'Телефон','q':'Поиск','topic':'Тема','min_duration':'Длительность от, сек','max_duration':'Длительность до, сек','min_score':'Оценка от','max_score':'Оценка до'}
        for key,label in simple.items():
            if filters.get(key) not in (None,''): labels.append(f'{label}: {filters[key]}')
        values={
            'direction':{'all':'Все звонки','incoming':'Входящие','outgoing':'Исходящие'},
            'target':{'true':'Целевые','false':'Нецелевые'},
            'conversion':{'true':'Успешная','false':'Нет'},
            'upsell_offered':{'true':'Да','false':'Нет'},'upsell_success':{'true':'Да','false':'Нет'},
            'emotion':{'negative':'Негативная','neutral':'Нейтральная','positive':'Позитивная'},
            'criterion':{'all':'Все статусы','processed':'Все обработанные','needs_reanalysis':'В обработке','no_speech':'Речь не распознана','excluded':'Не учитывается','scored':'С оценкой'},
        }
        names={'direction':'Направление','target':'Тип звонка','conversion':'Конверсия','upsell_offered':'Предложена допродажа','upsell_success':'Успешная допродажа','emotion':'Эмоциональность','criterion':'Статус'}
        for key,mapping in values.items():
            value=str(filters.get(key) or '')
            if value: labels.append(f'{names[key]}: {mapping.get(value,value)}')
        raw_ids=str(filters.get('operator_ids') or filters.get('operator') or '')
        if raw_ids:
            ids=[_as_int(x) for x in raw_ids.split(',') if _as_int(x)]
            op_names=list(s.scalars(select(Operator.name).where(Operator.id.in_(ids)).order_by(Operator.name)).all()) if ids else []
            if op_names: labels.append('Операторы: '+', '.join(op_names))
        group_id=_as_int(filters.get('group_id'))
        if group_id:
            group=s.get(MangoGroup,group_id)
            if group: labels.append('Группа: '+group.name)
        return labels

    def _export_metrics(self,s:Session,ids_query):
        ready=and_(Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2)
        counted=lambda condition:func.coalesce(func.sum(case((condition,1),else_=0)),0)
        row=s.execute(select(
            func.count(Call.id),func.coalesce(func.sum(Call.duration),0),func.coalesce(func.avg(Call.duration),0),
            counted(Call.direction=='incoming'),counted(Call.direction=='outgoing'),counted(ready),
            func.coalesce(func.avg(case((and_(ready,Call.quality_eligible==True),Call.custom_score))),0),
            counted(and_(ready,Call.target==True)),counted(and_(ready,Call.target==True,Call.conversion_success==True)),
            counted(and_(ready,Call.emotion_score<0)),counted(and_(ready,Call.upsell_offered==True)),
            counted(and_(ready,Call.upsell_success==True)),func.coalesce(func.sum(case((ready,Call.sale_amount),else_=0)),0)
        ).where(Call.id.in_(ids_query))).one()
        total,duration,avg_duration,incoming,outgoing,processed,avg_score,target,conversion,negative,upsell_offered,upsell_success,sale_amount=row
        return [
            ('Звонков',total),('Общая длительность, сек',duration),('Средняя длительность, сек',round(float(avg_duration or 0),1)),
            ('Входящих',incoming),('Исходящих',outgoing),('Обработанных',processed),('Средняя оценка',round(float(avg_score or 0),2)),
            ('Целевых',target),('Конверсий',conversion),('Негативных',negative),('Предложена допродажа',upsell_offered),
            ('Успешная допродажа',upsell_success),('Сумма продаж, ₽',round(float(sale_amount or 0),2))]

    def _export_criteria_rows(self,s:Session,ids_query):
        criteria=s.scalars(select(Criterion)).all()
        names={str(c.id):c.name for c in criteria}
        stmt=select(Call.id,Call.started_at,Operator.name,Call.custom_details_json).outerjoin(Operator,Operator.id==Call.operator_id).where(Call.id.in_(ids_query)).execution_options(yield_per=1000)
        for call_id,started,operator,raw in s.execute(stmt):
            try: details=json.loads(raw or '[]')
            except Exception: details=[]
            for item in details if isinstance(details,list) else []:
                if not isinstance(item,dict): continue
                name=str(item.get('criterion') or item.get('name') or names.get(str(item.get('criterion_id') or item.get('id') or ''),'Критерий'))
                score=item.get('score',item.get('value'))
                maximum=item.get('max_score',item.get('max',10))
                passed=item.get('passed')
                if passed is None and isinstance(score,(int,float)) and isinstance(maximum,(int,float)): passed=score>=maximum
                yield {'call_id':call_id,'started_at':started+timedelta(hours=3) if started else None,'operator':operator or '—','criterion':name,'score':score,'max_score':maximum,'passed':passed}

