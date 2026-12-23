"""Small, local retrieval and Mango call-state helpers for the live assistant."""
import re


def client_audio_frame(frame: bytes):
    """Keep the client's PCM and discard operator frames from older desktop builds."""
    if len(frame) < 3 or len(frame) > 64001 or frame[0] not in (0, 1) or len(frame) % 2 != 1:
        raise ValueError('Expected framed PCM16 mono, max 2 seconds at 16 kHz')
    return frame[1:] if frame[0] == 1 else None


def mango_state(data):
    state = str(data.get('call_state') or '').lower()
    if state not in ('connected', 'onhold', 'disconnected'):
        return None
    call_id = str(data.get('call_id') or '').strip()
    if not call_id or len(call_id) > 128:
        return None
    try:
        seq = int(data.get('seq'))
    except (ValueError, TypeError):
        return None
    if seq < 0:
        return None
    return state, call_id, str(data.get('entry_id') or '')[:128], seq


def mango_parties(data):
    source = data.get('from') if isinstance(data.get('from'), dict) else {}
    target = data.get('to') if isinstance(data.get('to'), dict) else {}
    extension = str(source.get('extension') or target.get('extension') or '').strip()
    customer = target if source.get('extension') else source
    return extension, str(customer.get('number') or '').strip()


def mango_client_user_state(row):
    """Normalize one user from Mango's server-client /v1/users/state response."""
    if not isinstance(row, dict):
        return None
    data = row.get('state')
    if not isinstance(data, dict):
        return None
    extension = str(data.get('ext') or '').strip()
    state = str(data.get('state') or '').strip().upper().replace('_', '')
    if not extension.isdigit() or state not in ('APPEARED', 'CONNECTED', 'ONHOLD', 'FREE'):
        return None
    call_id = str(data.get('callId') or '')[:120].strip()
    entry_id = str(data.get('entryId') or '')[:128].strip()
    call_type = str(data.get('callType') or '').upper()
    phone = str((data.get('caller') if call_type == 'INBOUND' else data.get('phone')) or '').strip()
    if not phone or phone == extension:
        phone = str(data.get('phone') or data.get('caller') or '').strip()
    return {'extension': extension, 'state': state.lower(), 'call_id': call_id,
            'entry_id': entry_id, 'phone': phone}


def chunks(value, limit=850, overlap=120):
    value = re.sub(r'\s+', ' ', value or '').strip()
    result = []
    start = 0
    while start < len(value):
        end = min(len(value), start + limit)
        if end < len(value):
            boundary = value.rfind(' ', start + limit // 2, end)
            if boundary > start:
                end = boundary
        result.append(value[start:end].strip())
        if end == len(value):
            break
        start = max(start + 1, end - overlap)
    return [part for part in result if part]


def retrieve(question, candidates, limit=4):
    """Local lexical retrieval: no knowledge-base text leaves the server until selected."""
    def tokenize(value):
        stop={'клиент','клиента','оператор','звонок','разговор','можно','нужно','этого','этот','будет','есть','когда','которые'}
        return {word[:5] if len(word)>5 else word for word in re.findall(r'[а-яёa-z0-9]{3,}',(value or '').lower()) if word not in stop}
    terms = tokenize(question)
    if not terms:
        return []
    ranked = []
    for candidate in candidates:
        words = tokenize(candidate['text'])
        score = len(terms & words) / max(1, len(terms))
        if score:
            ranked.append((score, candidate))
    ranked.sort(key=lambda row: row[0], reverse=True)
    return [candidate for _, candidate in ranked[:limit]]
