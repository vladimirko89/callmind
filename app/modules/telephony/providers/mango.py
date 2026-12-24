"""Mango statistics and audio transport; wire formats and timeouts unchanged."""
import asyncio
import hashlib
import json
import os
import tempfile
from pathlib import Path
import httpx
from sqlalchemy.orm import Session
from app.core.config import UPLOADS
from app.core.database import release_db_connection
from app.modules.settings.service import getset

MANGO_FIELDS='records,start,finish,answer,from_extension,from_number,to_extension,to_number,disconnect_reason,line_number,location,entry_id'


def mango_sign(api_key,salt,payload): return hashlib.sha256((api_key+payload+salt).encode()).hexdigest()

async def _mango_api(s, url, params):
    key=getset(s,'mango_api_key',os.getenv('MANGO_API_KEY','')); salt=getset(s,'mango_api_salt',os.getenv('MANGO_API_SALT',''))
    payload=json.dumps(params,ensure_ascii=False,separators=(',',':'))
    form={'vpbx_api_key':key,'sign':mango_sign(key,salt,payload),'json':payload}
    async with httpx.AsyncClient(timeout=45) as c:
        r=await c.post(url,data=form)
        r.raise_for_status()
        ct=r.headers.get('content-type','')
        if 'application/json' in ct or 'json' in ct:
            return r.json()
        return r.text

async def fetch_mango_stats(s, date_from, date_to):
    """Возвращает список dict звонков за период (через stats/request + stats/result)."""
    key=getset(s,'mango_api_key',os.getenv('MANGO_API_KEY',''))
    if not key: return []
    req=await _mango_api(s,'https://app.mango-office.ru/vpbx/stats/request',{
        'date_from':int(date_from.timestamp()),'date_to':int(date_to.timestamp()),
        'from':{'extension':'','number':''},'to':{'extension':'','number':''},
        'fields':MANGO_FIELDS})
    if isinstance(req,dict) and req.get('key'):
        await asyncio.sleep(3)
        txt=await _mango_api(s,'https://app.mango-office.ru/vpbx/stats/result',{'key':req['key']})
    else:
        return []
    if isinstance(txt,list): txt=str(txt)
    if not isinstance(txt,str): return []
    calls=[]
    for line in txt.splitlines():
        line=line.strip()
        if not line or not line.startswith('['): continue
        parts=line.split(';')
        if len(parts)<12: continue
        rec=parts[0]
        rec_id=rec.strip('[]') or ''
        # A missed call has no recording but is still present in call statistics.
        def pnum(x):
            try: return int(float(x))
            except: return 0
        calls.append({
            'recording_id':rec_id,
            'start':pnum(parts[1]),
            'finish':pnum(parts[2]),
            'answer':pnum(parts[3]),
            'from_ext':parts[4],'from_num':parts[5],
            'to_ext':parts[6],'to_num':parts[7],
            'disconnect':parts[8],'line':parts[9],'location':parts[10],'entry_id':parts[11],
        })
    return calls

async def _mango_seg_url(s:Session, seg_id:str):
    """Запросить у Mango ссылку на ОДИН сегмент записи. Возвращает URL файла или None."""
    key=getset(s,'mango_api_key'); salt=getset(s,'mango_api_salt')
    if not key or not salt: return None
    payload=json.dumps({'recording_id':seg_id,'action':'play'},ensure_ascii=False,separators=(',',':'))
    form={'vpbx_api_key':key,'sign':mango_sign(key,salt,payload),'json':payload}
    release_db_connection(s)
    async with httpx.AsyncClient(follow_redirects=False,timeout=45) as c:
        r=await c.post('https://app.mango-office.ru/vpbx/queries/recording/post',data=form)
        if r.status_code in (301,302,303,307,308):
            return r.headers.get('location')
        return None

async def _download_one(url:str):
    async with httpx.AsyncClient(follow_redirects=True,timeout=180) as c:
        r=await c.get(url)
        if r.status_code!=200 or not r.content: return b''
        return r.content

async def download_mango(s,recording_id,call_id):
    """Скачать запись. recording_id бывает составным (неск. сегментов через ','):
    каждый запрашивается отдельно, аудио склеиваются в один файл."""
    segs=[x.strip() for x in str(recording_id).split(',') if x and x.strip()]
    if not segs: return ''
    blobs=[]
    for seg in segs:
        try:
            url=await _mango_seg_url(s, seg)
        except Exception:
            url=None
        if not url: continue
        try:
            b=await _download_one(url)
            if b: blobs.append(b)
        except Exception:
            continue
    if not blobs: return ''
    path=UPLOADS/f'{call_id}.mp3'
    if len(blobs)==1:
        path.write_bytes(blobs[0]); return str(path)
    try:
        with tempfile.TemporaryDirectory(prefix='mango_segments_') as tmp:
            tmp_path=Path(tmp); segment_paths=[]
            for idx,blob in enumerate(blobs):
                segment=tmp_path/f'{idx:04d}.mp3'; segment.write_bytes(blob); segment_paths.append(segment)
            manifest=tmp_path/'segments.txt'
            manifest.write_text('\n'.join(f"file '{p.as_posix()}'" for p in segment_paths),encoding='utf-8')
            proc=await asyncio.create_subprocess_exec(
                'ffmpeg','-hide_banner','-loglevel','error','-f','concat','-safe','0',
                '-i',str(manifest),'-c','copy','-y',str(path),
                stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.PIPE)
            _,err=await proc.communicate()
            if proc.returncode!=0 or not path.exists() or path.stat().st_size==0:
                raise RuntimeError((err or b'ffmpeg error').decode('utf-8','replace')[-500:])
        return str(path)
    except FileNotFoundError:
        raise RuntimeError('FFmpeg не установлен: невозможно корректно объединить сегменты Mango')
