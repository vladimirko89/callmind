"""Settings, search/views, audio access, deletion and resume operations."""
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session
from app.core.config import CALLSPEECH_DOWNLOAD, CALLSPEECH_DOWNLOAD_OVERRIDE, CALLSPEECH_DOWNLOAD_URL
from app.core.database import db
from app.core.values import msk_iso, MSK_TZ
from app.modules.identity.auth import admin, manager
from app.modules.identity.activity import add_activity
from app.modules.settings.service import require_feature, setset
from app.modules.billing.money import _money, _billing_value
from app.modules.billing.account import _billing_account
from app.modules.billing.microphones import microphone_price, charge_microphone_conversation
from .models import MicrophonePoint, MicrophoneRecording, MicrophoneConversation
from .policy import microphones_enabled, microphone_conversation_gap, microphone_speech_end_silence, _microphone_retention_days, microphone_audio_retention_days, microphone_transcript_retention_days
from .payloads import _microphone_recording_payload, _microphone_conversation_payload, _microphone_canvas_payload
from .queue import enqueue_microphone_recording, _schedule_microphone_conversation
from .retention import _microphone_data_is_busy, _delete_microphone_data


def microphone_settings(u=Depends(manager),s:Session=Depends(db)):
    account=_billing_account(s); price=microphone_price(s); s.commit()
    return {'enabled':microphones_enabled(s),'conversation_gap_seconds':microphone_conversation_gap(s),
            'speech_end_silence_seconds':microphone_speech_end_silence(s),
            'audio_retention_days':microphone_audio_retention_days(s),
            'transcript_retention_days':microphone_transcript_retention_days(s),
            'price_per_1000_characters':float(price),'balance':float(_money(account.balance)),
            'billing_unit':'1000 обработанных символов','viewer_role':u.role}

def microphone_settings_save(p:dict,u=Depends(admin),s:Session=Depends(db)):
    price=_billing_value(p.get('price_per_1000_characters'),'Стоимость 1000 символов',1000000)
    try: gap=int(p.get('conversation_gap_seconds',microphone_conversation_gap(s)))
    except (TypeError,ValueError): raise HTTPException(422,'Пауза между разговорами должна быть целым числом секунд')
    if not 30<=gap<=600: raise HTTPException(422,'Максимальное ожидание продолжения должно быть от 30 до 600 секунд')
    try: speech_pause=float(str(p.get('speech_end_silence_seconds',microphone_speech_end_silence(s))).replace(',','.'))
    except (TypeError,ValueError): raise HTTPException(422,'Пауза окончания фрагмента должна быть числом')
    if not math.isfinite(speech_pause) or not 1<=speech_pause<=15: raise HTTPException(422,'Пауза окончания фрагмента должна быть от 1 до 15 секунд')
    audio_retention=_microphone_retention_days(p.get('audio_retention_days',microphone_audio_retention_days(s)),'Срок хранения аудиозаписей')
    transcript_retention=_microphone_retention_days(p.get('transcript_retention_days',microphone_transcript_retention_days(s)),'Срок хранения транскриптов')
    enabled=str(p.get('enabled','1')).lower() in ('1','true','on')
    setset(s,'microphones_enabled','1' if enabled else '0')
    setset(s,'microphone_conversation_gap_seconds',str(gap))
    setset(s,'microphone_speech_end_silence_seconds',f'{speech_pause:g}')
    setset(s,'microphone_audio_retention_days',str(audio_retention))
    setset(s,'microphone_transcript_retention_days',str(transcript_retention))
    setset(s,'microphone_price_per_1000_characters',format(price.normalize(),'f')); s.commit()
    return {'ok':True,'enabled':enabled,'conversation_gap_seconds':gap,'speech_end_silence_seconds':speech_pause,
            'audio_retention_days':audio_retention,'transcript_retention_days':transcript_retention,
            'price_per_1000_characters':float(price)}

def _microphone_period(date_from_value='',date_to_value=''):
    raw_from=str(date_from_value or '').strip(); raw_to=str(date_to_value or '').strip()
    if not raw_from and not raw_to: return None,None
    try:
        start=date.fromisoformat(raw_from) if raw_from else date.min
        finish=date.fromisoformat(raw_to) if raw_to else date.max
    except ValueError: raise HTTPException(422,'Укажите даты в формате ГГГГ-ММ-ДД')
    if start>finish: raise HTTPException(422,'Дата начала не может быть позже даты окончания')
    from_utc=datetime.combine(start,datetime.min.time(),tzinfo=MSK_TZ).astimezone(timezone.utc).replace(tzinfo=None) if raw_from else None
    to_utc=datetime.combine(finish+timedelta(days=1),datetime.min.time(),tzinfo=MSK_TZ).astimezone(timezone.utc).replace(tzinfo=None) if raw_to else None
    return from_utc,to_utc

def _apply_microphone_status_filter(stmt,column,status_value):
    status=str(status_value or '').strip().lower()
    groups={'ready':('processed','transcribed'),'processing':('collecting','queued','processing','transcribing'),
            'problem':('error','awaiting_balance'),'error':('error',),'awaiting_balance':('awaiting_balance',),'no_speech':('no_speech',)}
    if status and status not in groups: raise HTTPException(422,'Некорректный статус микрофона')
    return stmt.where(column.in_(groups[status])) if status else stmt

def microphones_list(page:int=1,page_size:int=25,point_id:int=0,q:str='',date_from:str='',date_to:str='',
                     status:str='',sentiment:str='',include_no_speech:bool=False,
                     min_duration:int=0,max_duration:int=0,mode:str='conversations',u=Depends(manager),s:Session=Depends(db)):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    points=s.scalars(select(MicrophonePoint).order_by(MicrophonePoint.name,MicrophonePoint.id)).all()
    conversation_counts=dict(s.execute(select(MicrophoneConversation.point_id,func.count(MicrophoneConversation.id)).group_by(MicrophoneConversation.point_id)).all())
    fragment_counts=dict(s.execute(select(MicrophoneRecording.point_id,func.count(MicrophoneRecording.id)).group_by(MicrophoneRecording.point_id)).all())
    now=datetime.utcnow(); point_rows=[]
    for point in points:
        activated=bool(point.token_hash); online=bool(point.active and activated and point.last_seen_at and point.last_seen_at>=now-timedelta(minutes=2))
        connection_status='disabled' if not point.active else ('working' if online else ('offline' if activated else 'unconfigured'))
        point_rows.append({'id':point.id,'name':point.name,'active':point.active,'online':online,'connection_status':connection_status,
            'last_seen_at':msk_iso(point.last_seen_at),'device_id':point.device_id,'app_version':point.app_version,
            'conversations':int(conversation_counts.get(point.id,0)),'fragments':int(fragment_counts.get(point.id,0)),
            'created_at':msk_iso(point.created_at),'activated':activated})
    all_total=sum(conversation_counts.values()); selected_point=None; conversations=[]; recordings=[]; total=0
    page_size=max(1,min(int(page_size or 25),100)); page=max(1,int(page or 1)); pages=1; search=str(q or '').strip()
    if len(search)>200: raise HTTPException(422,'Поисковый запрос должен быть не длиннее 200 символов')
    view_mode=str(mode or 'conversations').strip().lower()
    if view_mode not in ('conversations','canvas'): raise HTTPException(422,'Некорректный режим просмотра')
    sentiment_value=str(sentiment or '').strip().lower()
    if sentiment_value not in ('','positive','neutral','negative'): raise HTTPException(422,'Некорректная эмоциональность')
    try: min_duration=max(0,int(min_duration or 0)); max_duration=max(0,int(max_duration or 0))
    except (TypeError,ValueError): raise HTTPException(422,'Длительность должна быть целым числом секунд')
    if max_duration and min_duration>max_duration: raise HTTPException(422,'Минимальная длительность не может превышать максимальную')
    from_utc,to_utc=_microphone_period(date_from,date_to)
    if point_id:
        selected_point=next((row for row in point_rows if row['id']==point_id),None)
        if not selected_point: raise HTTPException(404,'Точка микрофона не найдена')
        if view_mode=='canvas':
            stmt=select(MicrophoneRecording,MicrophoneConversation).outerjoin(MicrophoneConversation,MicrophoneConversation.id==MicrophoneRecording.conversation_id).where(MicrophoneRecording.point_id==point_id)
            if from_utc: stmt=stmt.where(MicrophoneRecording.started_at>=from_utc)
            if to_utc: stmt=stmt.where(MicrophoneRecording.started_at<to_utc)
            if not include_no_speech and status!='no_speech': stmt=stmt.where(MicrophoneRecording.status!='no_speech')
            stmt=_apply_microphone_status_filter(stmt,MicrophoneRecording.status,status)
            if sentiment_value: stmt=stmt.where(MicrophoneConversation.sentiment==sentiment_value)
            if min_duration: stmt=stmt.where(MicrophoneRecording.duration>=min_duration)
            if max_duration: stmt=stmt.where(MicrophoneRecording.duration<=max_duration)
            if search:
                pattern=f'%{search}%'; stmt=stmt.where(or_(MicrophoneRecording.transcript.ilike(pattern),MicrophoneRecording.stage.ilike(pattern),
                    MicrophoneConversation.summary.ilike(pattern),MicrophoneConversation.analysis_json.ilike(pattern)))
            stmt=stmt.order_by(MicrophoneRecording.started_at.desc(),MicrophoneRecording.id.desc())
        else:
            stmt=select(MicrophoneConversation).where(MicrophoneConversation.point_id==point_id)
            if from_utc: stmt=stmt.where(MicrophoneConversation.started_at>=from_utc)
            if to_utc: stmt=stmt.where(MicrophoneConversation.started_at<to_utc)
            if not include_no_speech and status!='no_speech': stmt=stmt.where(MicrophoneConversation.status!='no_speech')
            stmt=_apply_microphone_status_filter(stmt,MicrophoneConversation.status,status)
            if sentiment_value: stmt=stmt.where(MicrophoneConversation.sentiment==sentiment_value)
            if min_duration: stmt=stmt.where(MicrophoneConversation.duration>=min_duration)
            if max_duration: stmt=stmt.where(MicrophoneConversation.duration<=max_duration)
            if search:
                pattern=f'%{search}%'
                fragment_matches=select(MicrophoneRecording.conversation_id).where(
                    MicrophoneRecording.point_id==point_id,MicrophoneRecording.conversation_id.is_not(None),
                    MicrophoneRecording.transcript.ilike(pattern))
                stmt=stmt.where(or_(MicrophoneConversation.transcript.ilike(pattern),MicrophoneConversation.summary.ilike(pattern),
                    MicrophoneConversation.analysis_json.ilike(pattern),
                    MicrophoneConversation.id.in_(fragment_matches)))
            stmt=stmt.order_by(MicrophoneConversation.started_at.desc(),MicrophoneConversation.id.desc())
        total=int(s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
        pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
        if view_mode=='canvas': recordings=s.execute(stmt.offset((page-1)*page_size).limit(page_size)).all()
        else: conversations=s.scalars(stmt.offset((page-1)*page_size).limit(page_size)).all()
    names={point.id:point.name for point in points}
    return {'points':point_rows,'selected_point':selected_point,
            'conversations':[_microphone_conversation_payload(row,names.get(row.point_id,'')) for row in conversations],
            'recordings':[_microphone_canvas_payload(recording,names.get(recording.point_id,''),conversation) for recording,conversation in recordings],
            'page':page,'page_size':page_size,'pages':pages,'total':total,'all_conversations_total':int(all_total),'q':search,
            'mode':view_mode,'date_from':date_from,'date_to':date_to,'status':status,'sentiment':sentiment_value,
            'include_no_speech':include_no_speech,'min_duration':min_duration,'max_duration':max_duration,
            'client_download_available':bool(CALLSPEECH_DOWNLOAD_URL) or CALLSPEECH_DOWNLOAD.is_file()}

def microphone_client_download(u=Depends(manager)):
    if CALLSPEECH_DOWNLOAD_OVERRIDE and CALLSPEECH_DOWNLOAD.is_file():
        return FileResponse(CALLSPEECH_DOWNLOAD,media_type='application/vnd.microsoft.portable-executable',filename='CallSpeech.exe')
    if CALLSPEECH_DOWNLOAD_URL: return RedirectResponse(CALLSPEECH_DOWNLOAD_URL,status_code=307)
    if CALLSPEECH_DOWNLOAD.is_file():
        return FileResponse(CALLSPEECH_DOWNLOAD,media_type='application/vnd.microsoft.portable-executable',filename='CallSpeech.exe')
    raise HTTPException(404,'Установщик CallSpeech пока не опубликован')

def microphone_recording_get(recording_id:int,u=Depends(manager),s:Session=Depends(db)):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    recording=s.get(MicrophoneRecording,recording_id)
    if not recording: raise HTTPException(404,'Запись не найдена')
    point=s.get(MicrophonePoint,recording.point_id); paid=recording.billing_status in ('paid','free')
    data=_microphone_recording_payload(recording,point.name if point else '',include_content=paid); data['content_withheld']=not paid
    return data

def microphone_recording_audio(recording_id:int,u=Depends(manager),s:Session=Depends(db)):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    recording=s.get(MicrophoneRecording,recording_id)
    if not recording or not recording.audio_path or not Path(recording.audio_path).exists(): raise HTTPException(404,'Аудиозапись недоступна')
    return FileResponse(recording.audio_path,media_type='application/octet-stream',filename=Path(recording.audio_path).name)

def microphone_recording_resume(recording_id:int,u=Depends(manager),s:Session=Depends(db)):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    recording=s.get(MicrophoneRecording,recording_id)
    if not recording: raise HTTPException(404,'Запись не найдена')
    if recording.status in ('error','no_speech') and recording.audio_path:
        enqueue_microphone_recording(s,recording); return {'ok':True,'queued':True,'recording':_microphone_recording_payload(recording)}
    return {'ok':True,'recording':_microphone_recording_payload(recording)}

def microphone_conversation_get(conversation_id:int,u=Depends(manager),s:Session=Depends(db)):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    conversation=s.get(MicrophoneConversation,conversation_id)
    if not conversation: raise HTTPException(404,'Разговор не найден')
    point=s.get(MicrophonePoint,conversation.point_id); paid=conversation.billing_status in ('paid','free')
    fragments=s.scalars(select(MicrophoneRecording).where(MicrophoneRecording.conversation_id==conversation.id).order_by(MicrophoneRecording.started_at,MicrophoneRecording.id)).all()
    data=_microphone_conversation_payload(conversation,point.name if point else '',include_content=paid,fragments=fragments)
    data['content_withheld']=not paid
    return data

def microphone_conversation_delete(conversation_id:int,request:Request,u=Depends(admin),s:Session=Depends(db)):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    conversation=s.get(MicrophoneConversation,conversation_id)
    if not conversation: raise HTTPException(404,'Разговор не найден')
    recording_ids=s.scalars(select(MicrophoneRecording.id).where(MicrophoneRecording.conversation_id==conversation_id)).all()
    if _microphone_data_is_busy(s,[conversation_id],recording_ids):
        raise HTTPException(409,'Дождитесь завершения текущей обработки разговора')
    _delete_microphone_data(s,[conversation_id],recording_ids); s.commit()
    add_activity(s,u,'delete',request,'microphones','microphone_conversation',conversation_id,request.url.path)
    return {'ok':True,'id':conversation_id,'billing_history_preserved':True}

def microphone_conversation_resume(conversation_id:int,u=Depends(manager),s:Session=Depends(db)):
    require_feature(s,'microphones_enabled','Раздел «Микрофоны»')
    conversation=s.get(MicrophoneConversation,conversation_id)
    if not conversation: raise HTTPException(404,'Разговор не найден')
    if conversation.status=='awaiting_balance':
        if not charge_microphone_conversation(s,conversation):
            s.commit(); raise HTTPException(409,conversation.error)
        conversation.status='processed'; conversation.progress=100; conversation.stage='Готово'; conversation.error=''
        conversation.processed_at=conversation.processed_at or datetime.utcnow(); s.commit()
        return {'ok':True,'charged':True,'conversation':_microphone_conversation_payload(conversation)}
    if conversation.status in ('error','no_speech'):
        _schedule_microphone_conversation(s,conversation,0); conversation.status='queued'; conversation.progress=50
        conversation.stage='Повторная попытка анализа'; conversation.error=''; s.commit()
        return {'ok':True,'queued':True,'conversation':_microphone_conversation_payload(conversation)}
    return {'ok':True,'conversation':_microphone_conversation_payload(conversation)}
