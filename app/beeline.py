"""Read-only API client for Beeline Cloud PBX."""
import os
import re
import tempfile
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

API = 'https://cloudpbx.beeline.ru/apis/portal/'
MAX_AUDIO_BYTES = 256 * 1024 * 1024


class BeelineError(RuntimeError):
    """Only messages safe to display in settings and the analysis queue."""


def validate_token(value):
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,2048}', value.strip()):
        raise BeelineError('Укажите корректный API-токен Билайна без пробелов')
    return value.strip()


def client(token):
    return httpx.AsyncClient(
        base_url=API, headers={'X-MPBX-API-AUTH-TOKEN': validate_token(token)},
        follow_redirects=False, trust_env=False, timeout=httpx.Timeout(60, connect=10),
    )


def check_response(response):
    if response.status_code in (401, 403):
        raise BeelineError('Билайн отклонил запрос. Проверьте токен и права на записи разговоров.')
    if response.status_code == 429:
        raise BeelineError('Превышен лимит запросов Билайна. Повторите позже.')
    if response.status_code != 200:
        raise BeelineError(f'Ошибка API Билайна (HTTP {response.status_code})')


async def get_list(api, path, params=None):
    try:
        response = await api.get(path, params=params)
        check_response(response)
        data = response.json()
    except httpx.HTTPError:
        raise BeelineError('Не удалось подключиться к API Билайна') from None
    except ValueError:
        raise BeelineError('Билайн вернул некорректный JSON') from None
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise BeelineError('Неожиданный формат ответа Билайна')
    return data


def timestamp(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='milliseconds')


async def records(api, start, end, cursor=None):
    params = {'dateFrom': timestamp(start), 'dateTo': timestamp(end)}
    if cursor:
        params['id'] = cursor
    return await get_list(api, 'records', params)


async def statistics(api, start, end, page=0):
    return await get_list(api, 'v2/statistics', {
        'dateFrom': timestamp(start), 'dateTo': timestamp(end),
        'page': page, 'pageSize': 100,
    })


def record_id(value):
    if not re.fullmatch(r'[0-9]{1,40}', str(value)):
        raise BeelineError('Некорректный идентификатор записи Билайна')
    return str(value)


def statistic_key(row):
    """Some accounts omit externalTrackingId. Match exact CDR identity only."""
    tracking = str(row.get('externalTrackingId') or '').strip()
    if tracking:
        return tracking
    caller = re.sub(r'\D', '', str(row.get('phone_from') or row.get('phone') or ''))
    dialed = re.sub(r'\D', '', str(row.get('phone_to') or ''))
    if len(caller) == 10:
        caller = '7' + caller
    if len(dialed) == 10:
        dialed = '7' + dialed
    try:
        stamp = int(row['startDate'])
        if not 10 <= len(caller) <= 15 or stamp <= 0:
            return ''
        datetime.fromtimestamp(stamp / 1000, timezone.utc)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return ''
    identity = json.dumps([stamp, caller, dialed], separators=(',', ':'))
    return 'cdr-' + hashlib.sha256(identity.encode()).hexdigest()


def parse_record(row):
    rid = record_id(row.get('id'))
    direction = {'INBOUND': 'incoming', 'OUTBOUND': 'outgoing'}.get(str(row.get('direction')).upper())
    if not direction:
        raise BeelineError('Неизвестное направление звонка Билайна')
    try:
        started = datetime.fromtimestamp(int(row['date']) / 1000, timezone.utc)
        duration = int(row['duration'])
        if duration < 0 or duration > 86400000 or started.year < 2000:
            raise ValueError
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        raise BeelineError('Некорректная дата или длительность звонка Билайна') from None
    return dict(external_id='beeline-' + rid, recording_id=rid, direction=direction,
                started_at=started.replace(tzinfo=None), duration=(duration + 999) // 1000)


async def download(token, rid, destination: Path):
    path = f'v2/records/{record_id(rid)}/download'
    tmp = None
    try:
        async with client(token) as api, api.stream('GET', path, timeout=180) as response:
            check_response(response)
            mime = response.headers.get('content-type', '').split(';')[0].lower()
            if mime and not (mime.startswith('audio/') or mime in ('application/octet-stream', 'binary/octet-stream')):
                raise BeelineError('Билайн не вернул аудиофайл')
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as audio:
                tmp = Path(audio.name)
                async for chunk in response.aiter_bytes():
                    if audio.tell() + len(chunk) > MAX_AUDIO_BYTES:
                        raise BeelineError('Запись Билайна превышает 256 МБ')
                    audio.write(chunk)
                if not audio.tell():
                    raise BeelineError('Запись Билайна пока пуста')
                audio.seek(0)
                if audio.read(64).lstrip().startswith((b'{', b'[', b'<')):
                    raise BeelineError('Вместо аудиозаписи Билайн вернул сообщение об ошибке')
        os.replace(tmp, destination)
        return str(destination)
    except httpx.HTTPError:
        raise BeelineError('Не удалось скачать запись Билайна') from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
