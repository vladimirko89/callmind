"""Mango live call-state and party normalization."""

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
