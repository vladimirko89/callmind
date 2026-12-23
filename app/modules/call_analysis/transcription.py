"""Local ASR and Nexara requests, preserving diarization and fallback policy."""
import os
from pathlib import Path
import httpx
from sqlalchemy.orm import Session
from app.core.database import release_db_connection
from app.modules.settings.service import getset
from .demo import demo_transcript, demo_segments


async def transcribe(s:Session,path:str):
    provider=getset(s,'transcriber',os.getenv('TRANSCRIBER','nexara')).lower()
    nexara_key=getset(s,'nexara_api_key',os.getenv('NEXARA_API_KEY','')) if provider=='nexara' else ''
    release_db_connection(s)
    if provider in ('local_whisper','local_tone'):
        url=os.getenv('LOCAL_ASR_URL','http://local-asr:8080').rstrip('/')
        timeout=httpx.Timeout(connect=10,read=7200,write=600,pool=30)
        async with httpx.AsyncClient(timeout=timeout,trust_env=False) as client:
            with open(path,'rb') as audio:
                response=await client.post(url+'/v1/transcribe',files={'file':(Path(path).name,audio,'application/octet-stream')})
            if response.status_code!=200:
                raise RuntimeError(f'Локальная транскрибация недоступна (HTTP {response.status_code}); звонок будет повторён из очереди')
            data=response.json()
            segments=data.get('segments',[])
            if not isinstance(data.get('text'),str) or not isinstance(segments,list):
                raise RuntimeError('Некорректный ответ локального распознавания')
            for segment in segments:
                if not isinstance(segment,dict) or not all(k in segment for k in ['start','end','speaker','text']):
                    raise RuntimeError('Некорректный результат локального разделения реплик')
            return data['text'],segments
    if provider=='nexara' and nexara_key:
        key=nexara_key
        async with httpx.AsyncClient(timeout=300) as c:
            with open(path,'rb') as f:
                r=await c.post('https://api.nexara.ru/v1/audio/transcriptions',headers={'Authorization':f'Bearer {key}'},files={'file':(Path(path).name,f,'audio/mpeg')},data={'model':'whisper-1','task':'diarize','response_format':'verbose_json'})
            r.raise_for_status(); data=r.json(); return data.get('text',''), data.get('segments',[]) or data.get('utterances',[])
    if os.getenv('ALLOW_DEMO_TRANSCRIPT','0')=='1':
        return demo_transcript(), demo_segments()
    raise RuntimeError('Транскрибация недоступна: проверьте выбранный сервис распознавания')
