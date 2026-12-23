"""Existing low-priority worker, lease recovery and retries for v1/v2."""
import asyncio
from datetime import datetime, timedelta
from sqlalchemy import select, func, or_, case
from app.core.database import SessionLocal
from app.modules.calls.models import Call
from .models import ResearchReport, ResearchReportCall
from .policy import research_enabled
from .queue import recover_stale_research_leases, _research_worker_busy, _research_update_counters
from .constants import RESEARCH_BATCH_SIZE, RESEARCH_DELAY_SECONDS, RESEARCH_MAX_ATTEMPTS

async def run_research_worker(engine, pipeline, billing, *, pause_remaining, session_factory=SessionLocal):
    while True:
        if pause_remaining(): await asyncio.sleep(5); continue
        s=session_factory(); report_id=None; item_ids=[]; generation=0
        try:
            if not research_enabled(s): s.rollback(); await asyncio.sleep(5); continue
            recovered=recover_stale_research_leases(s,datetime.utcnow())
            if any(recovered): print('Research stale lease recovery:',recovered)
            if _research_worker_busy(s): s.rollback(); await asyncio.sleep(10); continue
            now=datetime.utcnow()
            report=s.scalar(select(ResearchReport).where(
                ResearchReport.status.in_(['summarizing','discovery_queued','classification_queued','classifying']),ResearchReport.available_at<=now,
                or_(ResearchReport.pipeline_version!=2,ResearchReport.status!='classifying')
            ).order_by(case((ResearchReport.status=='summarizing',0),(ResearchReport.status=='discovery_queued',1),else_=2),ResearchReport.updated_at,ResearchReport.id).with_for_update(skip_locked=True).limit(1))
            if not report: s.rollback(); await asyncio.sleep(5); continue
            report_id=report.id; generation=report.generation
            if report.pipeline_version==2:
                await pipeline.step(s,report); await asyncio.sleep(RESEARCH_DELAY_SECONDS); continue
            if report.status=='summarizing':
                report.status='summarizing_processing'; report.attempts=(report.attempts or 0)+1; report.stage='Формируем управленческое резюме'; report.updated_at=now; s.commit()
                await engine._research_summarize(s,report_id,generation); await asyncio.sleep(RESEARCH_DELAY_SECONDS); continue
            if report.status=='discovery_queued':
                report.status='discovering'; report.attempts=(report.attempts or 0)+1; report.started_at=report.started_at or now
                report.stage='ИИ изучает выборку и предлагает категории'; report.error=''; report.updated_at=now; s.commit()
                await engine._research_discover(s,report_id,generation); await asyncio.sleep(RESEARCH_DELAY_SECONDS); continue
            items=s.scalars(select(ResearchReportCall).where(ResearchReportCall.research_report_id==report.id,
                ResearchReportCall.status=='queued',ResearchReportCall.available_at<=now).order_by(ResearchReportCall.id).with_for_update(skip_locked=True).limit(RESEARCH_BATCH_SIZE)).all()
            if not items:
                queued=s.scalar(select(func.count(ResearchReportCall.id)).where(ResearchReportCall.research_report_id==report.id,ResearchReportCall.status=='queued')) or 0
                processing=s.scalar(select(func.count(ResearchReportCall.id)).where(ResearchReportCall.research_report_id==report.id,ResearchReportCall.status=='processing')) or 0
                _research_update_counters(s,report)
                if not queued and not processing and report.processed_count+report.failed_count>=report.eligible_call_count:
                    report.status='summarizing'; report.stage='Готовим итоговое резюме'; report.available_at=now
                else:
                    report.status='classification_queued'; report.stage='Ожидаем следующую попытку обработки'; report.available_at=now+timedelta(seconds=10)
                s.commit(); await asyncio.sleep(5); continue
            report.status='classifying'; report.started_at=report.started_at or now; report.error=''
            report.stage=f'Классифицируем разговоры {report.processed_count+1}–{min(report.processed_count+len(items),report.eligible_call_count)} из {report.eligible_call_count}'; report.updated_at=now
            for item in items: item.status='processing'; item.attempts=(item.attempts or 0)+1; item.updated_at=now
            item_ids=[x.id for x in items]; call_ids=[x.call_id for x in items if x.call_id]; s.commit()
            calls=s.scalars(select(Call).where(Call.id.in_(call_ids))).all() if call_ids else []
            parsed,_=await engine._research_classify_batch(s,report,calls); found=set(parsed)
            s.expire_all(); current=s.get(ResearchReport,report_id,populate_existing=True)
            if not current or current.generation!=generation or current.status!='classifying':
                s.rollback(); await asyncio.sleep(RESEARCH_DELAY_SECONDS); continue
            report=current
            for item in s.scalars(select(ResearchReportCall).where(ResearchReportCall.id.in_(item_ids)).with_for_update()).all():
                if not item.call_id or item.call_id not in found:
                    item.status='failed'; item.last_error='Разговор удалён или его транскрипт пуст'; item.finished_at=datetime.utcnow(); item.updated_at=datetime.utcnow(); continue
                value=parsed[item.call_id]; item.relevant=value['relevant']; item.category_key=value['category_key']; item.category_name=value['category_name']
                item.confidence=value['confidence']; item.reason=value['reason']; item.evidence=value['evidence']; item.status='done'; item.last_error=''
                item.finished_at=datetime.utcnow(); item.updated_at=datetime.utcnow()
            report=s.get(ResearchReport,report_id,populate_existing=True); _research_update_counters(s,report)
            completed=report.processed_count+report.failed_count
            if completed>=report.eligible_call_count:
                report.status='summarizing'; report.stage='Готовим итоговое резюме'; report.available_at=datetime.utcnow()
            else:
                report.status='classification_queued'; report.stage=f'Обработано {report.processed_count} из {report.eligible_call_count}'; report.available_at=datetime.utcnow()
            s.commit(); await asyncio.sleep(RESEARCH_DELAY_SECONDS)
        except asyncio.CancelledError: s.rollback(); raise
        except Exception as exc:
            s.rollback(); details=f'{type(exc).__name__}: {exc}'[:2000]
            try:
                now=datetime.utcnow(); report=s.get(ResearchReport,report_id) if report_id else None
                rows=s.scalars(select(ResearchReportCall).where(ResearchReportCall.id.in_(item_ids)).with_for_update()).all() if item_ids else []
                for item in rows:
                    item.last_error=details; item.updated_at=now
                    if item.attempts>=RESEARCH_MAX_ATTEMPTS: item.status='failed'; item.finished_at=now
                    else: item.status='queued'; item.available_at=now+timedelta(seconds=min(1800,30*2**min(item.attempts,5)))
                if report:
                    report.error=details; report.updated_at=now
                    if report.status in ('discovering','discovery_queued'):
                        if report.attempts>=RESEARCH_MAX_ATTEMPTS:
                            report.status='failed'; report.stage='Не удалось подготовить категории'; report.finished_at=now
                        else:
                            report.status='discovery_queued'; report.stage='Временная ошибка, повторим подготовку категорий'; report.available_at=now+timedelta(seconds=min(1800,30*2**min(report.attempts,5)))
                    elif report.status in ('summarizing','summarizing_processing'):
                        report.status='ready_partial'; report.stage='Классификация готова, резюме недоступно'; report.finished_at=now
                    else:
                        _research_update_counters(s,report); completed=report.processed_count+report.failed_count
                        if completed>=report.eligible_call_count:
                            report.status='summarizing'; report.stage='Готовим итоговое резюме'; report.available_at=now
                        else:
                            report.status='classification_queued'; report.stage='Временная ошибка, продолжим обработку'; report.available_at=now+timedelta(seconds=30)
                    if report.status in ('ready','ready_partial','failed','cancelled'):
                        billing._settle_research_order(s,report)
                s.commit()
            except Exception: s.rollback()
            print('Research worker warning:',report_id,type(exc).__name__); await asyncio.sleep(5)
        finally: s.close()
