"""Existing call-analysis stages and downstream side effects."""
import json
from datetime import timedelta
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app import conversion_chain
from app.core.database import SessionLocal
from app.core.values import require_object, as_object, object_list
from app.modules.calls.models import Call
from app.modules.calls.queries import normalize_topic
from app.modules.calls.storage import _call_audio_bytes
from app.modules.criteria.models import Criterion
from app.modules.criteria.results import normalize_criterion_details
from app.modules.notifications.models import Trigger, Notification
from app.modules.notifications import telegram as telegram_notifications
from app.modules.operators.models import Operator
from app.modules.operators.profiles import maybe_enqueue_operator_profile_refresh
from app.modules.reports.queue import monitored_reports_for_call
from app.modules.scripts.models import Script
from app.modules.settings.service import getset
from app.modules.tasks.service import verify_callback_candidate, actionable_callback, task_auto_close_enabled, complete_callback_tasks, task_ai_creation_enabled, create_verified_callback_task
from app.modules.billing.transcription import consume_transcription_usage
from app.modules.search.index import index_call
from .transcription import transcribe
from .verification import verify_upsell_claim, apply_completeness_guard
from .values import parse_number, parse_money, _text


class CallProcessor:
    def __init__(self, *, state, deep_analysis, apply_combined_reports, evaluate_script_internal,
                 download_telephony_recording, transcribe=transcribe, session_factory=SessionLocal):
        self.state = state
        self.deep_analysis = deep_analysis
        self.apply_combined_reports = apply_combined_reports
        self.evaluate_script_internal = evaluate_script_internal
        self.download_telephony_recording = download_telephony_recording
        self.transcribe = transcribe
        self.session_factory = session_factory

    async def analyze_call(self,s:Session, call:Call):
        async with self.state.lock:
            await self._analyze_unlocked_impl(s,call)

    async def _analyze_unlocked_impl(self,s:Session, call:Call):
        telegram_eligible=telegram_notifications.begin_analysis(s,call)
        call.status='processing'; call.analysis_progress=8; call.analysis_stage='Подготовка звонка'; s.commit()
        if call.audio_path and not call.transcript:
            call.analysis_progress=18; call.analysis_stage='Транскрибация аудио'; s.commit()
            call.transcript, segs=await self.transcribe(s,call.audio_path); call.segments_json=json.dumps(segs,ensure_ascii=False)
            consume_transcription_usage(s,call); s.commit()
        call.analysis_progress=40; call.analysis_stage='Классификация и анализ разговора'; s.commit()
        criteria=s.scalars(select(Criterion).where(Criterion.active==True)).all(); reports=monitored_reports_for_call(s,call); triggers=s.scalars(select(Trigger).where(Trigger.active==True)).all()
        if not (call.transcript or '').strip(): raise RuntimeError('Транскрипт пуст: анализ невозможен')
        a=require_object(await self.deep_analysis(s,call.transcript,criteria,reports,triggers,(call.started_at+timedelta(hours=3)) if call.started_at else None,call_id=call.id))
        emo=as_object(a.get('emotion')); conv=await verify_upsell_claim(s,call.transcript,as_object(a.get('conversion')),call.id); cb=await verify_callback_candidate(s,call.transcript,as_object(a.get('callback')),call.id)
        tgt=apply_completeness_guard(call.transcript,as_object(a.get('target')))
        initiator=str(conv.get('upsell_initiator') or 'none').strip().lower(); initiator=initiator if initiator in ('operator','client','none') else 'none'
        offered=bool(conv.get('upsell_offered')) and initiator=='operator' and bool(str(conv.get('upsell_evidence') or '').strip())
        call.summary=str(a.get('summary') or ''); call.agreements=''; call.key_facts=_text(a.get('key_facts')); call.risks=_text(a.get('risks')); call.next_step=_text(a.get('next_step')); call.topic=normalize_topic(a.get('topic','Другое')); call.sentiment=str(a.get('sentiment') or 'neutral'); call.emotion_score=parse_number(emo.get('score')); call.emotion_label=str(emo.get('label') or call.sentiment or 'neutral'); call.emotion_note=str(emo.get('note') or ''); call.conversion_success=bool(conv.get('success')); call.upsell_offered=offered; call.upsell_success=bool(conv.get('upsell_success')) and offered; call.upsell_initiator=initiator; call.upsell_note=str(conv.get('upsell_note') or ''); call.upsell_evidence=str(conv.get('upsell_evidence') or ''); call.sale_amount=parse_money(conv.get('sale_amount')); call.conversion_note=str(conv.get('note') or ''); call.target=bool(tgt.get('is_target',False)); call.non_target_reason=str(tgt.get('reason') or ''); call.complete_conversation=bool(tgt.get('complete_conversation',True)); call.quality_eligible=bool(call.target and call.complete_conversation); call.ai_score=0; call.laarc_json=json.dumps(as_object(a.get('laarc')),ensure_ascii=False); call.custom_score=parse_money(a.get('custom_score')) if call.quality_eligible else 0; call.custom_details_json=json.dumps(normalize_criterion_details(object_list(a.get('custom_details')),criteria),ensure_ascii=False); call.search_tags=json.dumps([str(x) for x in a.get('search_tags',[]) if isinstance(x,(str,int,float))] if isinstance(a.get('search_tags'),list) else [],ensure_ascii=False); call.analysis_version=4; call.status='processing'
        call.callback_promised=actionable_callback(cb,call.transcript or '')
        call.callback_evidence=str(cb.get('evidence') or '') if call.callback_promised else ''
        call.conversion_context_json=json.dumps({**(a.get('_conversion_chain') or {}), **conversion_chain.settings(s,getset)},ensure_ascii=False)
        call.analysis_progress=65; call.analysis_stage='Сохранение результатов анализа'; s.commit()
        # Reuse the combined result; only incomplete/failed report validation needs a separate job.
        await self.apply_combined_reports(s,call,reports,a)
        for m in object_list(a.get('trigger_matches')):
            if m.get('match') and not s.scalar(select(Notification.id).where(Notification.call_id==call.id,Notification.trigger_id==m.get('id'))):
                notification=Notification(trigger_id=m.get('id'),call_id=call.id,title=m.get('title','Сработал триггер'),body=m.get('reason','Разговор соответствует заданному условию.'))
                s.add(notification)
                telegram_notifications.enqueue(s,call,notification,telegram_eligible)
        call.analysis_progress=82; call.analysis_stage='Проверка критериев и скриптов'; s.commit()
        # оценка по всем загруженным скриптам — нужна для конверсии и ABC-анализа
        for sc in s.scalars(select(Script)).all():
            await self.evaluate_script_internal(s,sc,call)
        call.status='processed'
        # recalc operator — только полноценные целевые разговоры
        if call.operator_id:
            op=s.get(Operator,call.operator_id); avg_custom=s.scalar(select(func.avg(Call.custom_score)).where(Call.operator_id==op.id,Call.status=='processed',Call.quality_eligible==True)) or 0; op.ai_score=0; op.custom_score=round(avg_custom,1)
        call.analysis_progress=100; call.analysis_stage='Готово'; call.status='processed'
        index_call(s,call)
        if task_auto_close_enabled(s): complete_callback_tasks(s,call)
        if task_ai_creation_enabled(s): create_verified_callback_task(s,call,cb)
        maybe_enqueue_operator_profile_refresh(s,call)
        s.commit()

    async def _reanalyze_unlocked(self,s, c):
        """Тело повторного анализа без захвата глобального лока (вызывается под локом)."""
        try:
            c.status='reanalyzing'; c.analysis_progress=5; c.analysis_stage='Подготовка повторного анализа'; s.commit()
            if not c.transcript and not c.audio_path and c.recording_id:
                c.analysis_stage='Получение записи из телефонии'; c.analysis_progress=10; s.commit()
                c.audio_path=await self.download_telephony_recording(s,c)
                c.audio_size_bytes=_call_audio_bytes(c); s.commit()
                if not c.audio_path: raise RuntimeError('Не удалось получить запись из телефонии')
            await self._analyze_unlocked_impl(s,c)
        except Exception as e:
            s.rollback()
            c2=s.get(Call,c.id)
            if c2:
                detail=str(e).strip() or type(e).__name__
                c2.status='error'; c2.analysis_stage=f'Ошибка: {detail}'; c2.analysis_progress=0; s.commit()

    async def _reanalyze_background(self,cid:int):
        s=self.session_factory()
        try:
            c=s.get(Call,cid)
            if not c: return
            async with self.state.lock:
                await self._reanalyze_unlocked(s,c)
        finally:
            self.state.tasks.pop(cid,None)
            s.close()
