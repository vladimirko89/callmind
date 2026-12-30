"""Original worker loops with explicit sessions and report services."""
import asyncio
from datetime import datetime, timedelta
from sqlalchemy import select, func
from app.core.database import SessionLocal
from app.modules.calls.models import Call
from app.modules.settings.service import getset, setset
from .models import Report, ReportCall, ReportClassificationJob, HistoricalReportOrder, HistoricalReportOrderCall
from .queue import monitored_reports_for_call, recover_stale_historical_report_leases, _historical_live_queue_busy
from .classification import save_report_matches
from . import distribution
from .constants import HISTORICAL_REPORT_BATCH_SIZE, HISTORICAL_REPORT_DELAY_SECONDS, HISTORICAL_REPORT_MAX_ATTEMPTS, REPORT_CLASSIFICATION_DELAY_SECONDS

async def run_historical_worker(billing, classifier, *, pause_remaining, session_factory=SessionLocal):
    while True:
        if pause_remaining(): await asyncio.sleep(5); continue
        s=session_factory(); order_id=None; item_ids=[]
        try:
            recovered=recover_stale_historical_report_leases(s,datetime.utcnow())
            if any(recovered): print('Historical report stale lease recovery:',recovered)
            if _historical_live_queue_busy(s): s.rollback(); await asyncio.sleep(10); continue
            now=datetime.utcnow()
            order=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.status=='queued').order_by(HistoricalReportOrder.updated_at,HistoricalReportOrder.id).with_for_update(skip_locked=True).limit(1))
            if not order: s.rollback(); await asyncio.sleep(5); continue
            order_id=order.id; report=s.get(Report,order.report_id) if order.report_id else None
            if not report:
                billing._refund_historical_order(s,order,'Карточка отчёта не найдена'); s.commit(); continue
            items=s.scalars(select(HistoricalReportOrderCall).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='queued',HistoricalReportOrderCall.available_at<=now).order_by(HistoricalReportOrderCall.id).with_for_update(skip_locked=True).limit(1 if report.kind=='distribution' else HISTORICAL_REPORT_BATCH_SIZE)).all()
            if not items:
                queued=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='queued')) or 0
                failed=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='failed')) or 0
                done=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='done')) or 0
                if failed and not queued:
                    billing._refund_historical_order(s,order,'Не удалось обработать часть исторических звонков после повторных попыток')
                elif not queued and done>=order.eligible_call_count:
                    order.status='ready'; order.captured_amount=billing.dependencies.money(order.reserved_amount); order.processed_count=done
                    order.matched_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='done',HistoricalReportOrderCall.matched==True)) or 0
                    order.stage=f'Готово: проверено {done}, найдено {order.matched_count}'; order.finished_at=now; order.updated_at=now
                else:
                    order.status='queued'; order.stage='Ожидает следующей попытки'; order.updated_at=now
                s.commit(); await asyncio.sleep(5); continue
            order.status='processing'; order.started_at=order.started_at or now; order.stage=f'Проверяем звонки {order.processed_count+1}–{min(order.processed_count+len(items),order.eligible_call_count)} из {order.eligible_call_count}'; order.error=''; order.updated_at=now
            for item in items: item.status='processing'; item.attempts=(item.attempts or 0)+1; item.updated_at=now
            item_ids=[item.id for item in items]; call_ids=[item.call_id for item in items if item.call_id]
            s.commit()
            calls=s.scalars(select(Call).where(Call.id.in_(call_ids))).all() if call_ids else []
            matches=await classifier.classify_historical_report_batch(s,report,calls)
            # A user may cancel and delete the report while this batch awaits the AI.
            # Re-read the order under a lock before applying any result so a stale
            # worker can never resurrect a cancelled queue or recreate ReportCall rows.
            s.expire_all()
            current_order=s.scalar(select(HistoricalReportOrder).where(
                HistoricalReportOrder.id==order_id).execution_options(populate_existing=True).with_for_update())
            if not current_order or current_order.status!='processing' or not current_order.report_id:
                s.rollback(); await asyncio.sleep(HISTORICAL_REPORT_DELAY_SECONDS); continue
            current_report=s.get(Report,current_order.report_id)
            if not current_report:
                s.rollback(); await asyncio.sleep(HISTORICAL_REPORT_DELAY_SECONDS); continue
            found_call_ids={call.id for call in calls}
            for item in s.scalars(select(HistoricalReportOrderCall).where(
                HistoricalReportOrderCall.id.in_(item_ids),HistoricalReportOrderCall.status=='processing').with_for_update()).all():
                if not item.call_id or item.call_id not in found_call_ids:
                    item.matched=False; item.reason=''; item.status='failed'; item.last_error='Звонок был удалён до исторической обработки'; item.finished_at=datetime.utcnow(); item.updated_at=datetime.utcnow()
                    continue
                decision=matches.get(item.call_id) if current_report.kind=='distribution' else None
                if current_report.kind=='distribution':
                    if not decision:raise ValueError('Нет результата распределения')
                    distribution.persist(s,current_report,s.get(Call,item.call_id),decision)
                reason=distribution.STATUS_LABELS[decision['status']] if decision else matches.get(item.call_id,''); item.matched=(decision['status']=='assigned') if decision else bool(reason); item.reason=reason; item.status='done'; item.last_error=''; item.finished_at=datetime.utcnow(); item.updated_at=datetime.utcnow()
                existing=s.scalar(select(ReportCall).where(ReportCall.report_id==current_report.id,ReportCall.call_id==item.call_id))
                if reason:
                    if existing: existing.reason=reason
                    else: s.add(ReportCall(report_id=current_report.id,call_id=item.call_id,reason=reason))
                elif existing: s.delete(existing)
            order=current_order
            order.processed_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order_id,HistoricalReportOrderCall.status=='done')) or 0
            order.matched_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order_id,HistoricalReportOrderCall.status=='done',HistoricalReportOrderCall.matched==True)) or 0
            order.failed_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order_id,HistoricalReportOrderCall.status=='failed')) or 0
            order.stage=f'Обработано {order.processed_count} из {order.eligible_call_count}'; order.updated_at=datetime.utcnow()
            completed_count=order.processed_count+order.failed_count
            if order.failed_count and completed_count>=order.eligible_call_count:
                billing._refund_historical_order(s,order,'Часть оплаченных звонков была удалена до исторической обработки')
            elif order.processed_count>=order.eligible_call_count:
                order.status='ready'; order.captured_amount=billing.dependencies.money(order.reserved_amount); order.stage=f'Готово: проверено {order.processed_count}, найдено {order.matched_count}'; order.finished_at=datetime.utcnow()
            else: order.status='queued'
            s.commit(); await asyncio.sleep(HISTORICAL_REPORT_DELAY_SECONDS)
        except asyncio.CancelledError: s.rollback(); raise
        except Exception as exc:
            s.rollback(); details=f'{type(exc).__name__}: {exc}'[:2000]
            try:
                order=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.id==order_id).with_for_update()) if order_id else None
                if not order or order.status not in ('queued','processing') or not order.report_id:
                    s.rollback(); print('Historical report worker ignored terminal order:',order_id,details); await asyncio.sleep(5); continue
                rows=s.scalars(select(HistoricalReportOrderCall).where(
                    HistoricalReportOrderCall.id.in_(item_ids),HistoricalReportOrderCall.status=='processing').with_for_update()).all() if item_ids else []
                terminal=False; now=datetime.utcnow()
                for item in rows:
                    item.last_error=details; item.updated_at=now
                    if item.attempts>=HISTORICAL_REPORT_MAX_ATTEMPTS: item.status='failed'; item.finished_at=now; terminal=True
                    else: item.status='queued'; item.available_at=now+timedelta(seconds=min(3600,30*2**min(item.attempts,6)))
                if order:
                    order.failed_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='failed')) or 0
                    queued=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='queued')) or 0
                    if terminal and not queued: billing._refund_historical_order(s,order,details)
                    else:
                        order.status='queued'; order.error=details
                        order.stage='Продолжаем обработку; ошибочные звонки будут повторены' if queued else 'Временная ошибка, повторим обработку'
                        order.updated_at=now
                s.commit()
            except Exception: s.rollback()
            print('Historical report worker warning:',order_id,details); await asyncio.sleep(5)
        finally: s.close()

async def run_classification_worker(billing, classifier, *, session_factory=SessionLocal):
    """Classify completed calls separately so report API delays never block call analysis."""
    while True:
        s=session_factory()
        try:
            job=s.scalar(select(ReportClassificationJob).where(ReportClassificationJob.status=='queued',ReportClassificationJob.available_at<=datetime.utcnow()).order_by(ReportClassificationJob.created_at,ReportClassificationJob.id).with_for_update(skip_locked=True).limit(1))
            if not job:
                s.rollback(); await asyncio.sleep(2); continue
            job.status='processing'; job.attempts=(job.attempts or 0)+1; job.updated_at=datetime.utcnow(); s.commit()
            call=s.get(Call,job.call_id)
            if not call:
                s.delete(job); s.commit(); continue
            reports=[r for r in monitored_reports_for_call(s,call) if r.kind!='distribution']
            for offset in range(0,len(reports),5):
                batch=reports[offset:offset+5]
                matches=await classifier.classify_reports(s,call,batch)
                charged_reports=billing.charge_extra_reports_for_call(s,call,batch)
                save_report_matches(s,call,charged_reports,matches)
            s.delete(job); s.commit()
            # Process durable report jobs gently and strictly in queue order.
            await asyncio.sleep(REPORT_CLASSIFICATION_DELAY_SECONDS)
        except asyncio.CancelledError:
            s.rollback(); raise
        except Exception as exc:
            s.rollback()
            details=f'{type(exc).__name__}: {exc!r}'[:1000]
            try:
                retry=s.get(ReportClassificationJob,job.id) if 'job' in locals() and job else None
                if retry:
                    retry.last_error=details; retry.updated_at=datetime.utcnow()
                    if retry.attempts<3:
                        retry.status='queued'; retry.available_at=datetime.utcnow()+timedelta(seconds=30*retry.attempts)
                    else:
                        retry.status='failed'
                    s.commit()
            except Exception:
                s.rollback()
            print('Report classification job warning:',getattr(job,'call_id','?'),details)
            await asyncio.sleep(2)
        finally:
            s.close()

async def backfill_existing_reports_once(classifier, *, session_factory=SessionLocal):
    s=session_factory()
    try:
        if getset(s,'report_classifier_version','0')=='4': return
        for r in s.scalars(select(Report).where(Report.system==False,Report.active==True,Report.monitor_new_calls==True,Report.report_type=='live',Report.kind!='distribution')).all():
            try: await classifier.backfill_report(s,r)
            except Exception as e: print('Existing report backfill warning:',r.id,e)
        setset(s,'report_classifier_version','4'); s.commit()
    finally:
        s.close()
