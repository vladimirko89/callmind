"""Shared environment configuration and runtime paths."""
import os
import re
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
DATA = BASE / 'data'; UPLOADS = BASE / 'uploads'; EXPORTS = DATA / 'exports'; MICROPHONE_UPLOADS = UPLOADS / 'microphones'
CALLSPEECH_DOWNLOAD_OVERRIDE=os.getenv('CALLSPEECH_DOWNLOAD_PATH','').strip()
CALLSPEECH_DOWNLOAD = Path(CALLSPEECH_DOWNLOAD_OVERRIDE or str(DATA/'downloads'/'CallSpeech.exe'))

def _load_app_version():
    values=[os.getenv('APP_VERSION','').strip()]
    try: values.append((BASE/'VERSION').read_text(encoding='utf-8').strip())
    except OSError: pass
    for value in values:
        if re.fullmatch(r'v?\d+\.\d+\.\d+',value):
            return 'v'+value.removeprefix('v')
    return 'v0.0.0'


APP_VERSION=_load_app_version()
CALLSPEECH_DOWNLOAD_URL=os.getenv('CALLSPEECH_DOWNLOAD_URL',
    'https://github.com/vladimirko89/CallSpeech/releases/latest/download/CallSpeech.exe').strip()

DATABASE_URL = os.getenv('DATABASE_URL','postgresql+psycopg://call_analytics:change-me@postgres:5432/call_analytics')
DEFAULT_PUBLIC_BASE_URL = (os.getenv('PUBLIC_BASE_URL','https://example.com').strip().rstrip('/') or 'https://example.com')

SECRET = os.getenv('APP_SECRET','dev-secret-change-me')
