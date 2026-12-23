"""Compatibility imports; the Beeline client belongs to telephony."""
from app.modules.telephony.providers.beeline import (
    BeelineError, validate_token, client, check_response, get_list, timestamp, records, statistics, record_id, statistic_key, parse_record, download, API, MAX_AUDIO_BYTES
)
