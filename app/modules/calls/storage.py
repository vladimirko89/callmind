"""Local recording metadata and removal; no global storage rotation state."""
from pathlib import Path
from .models import Call

def _call_audio_bytes(c:Call):
    if not c.audio_path: return 0
    if c.audio_size_bytes: return int(c.audio_size_bytes)
    try:
        pp=Path(c.audio_path)
        return pp.stat().st_size if pp.exists() else 0
    except OSError: return 0

def _purge_call_audio(c:Call):
    """Удаляет только локальную копию аудио. Аналитика и карточка сохраняются."""
    if c.audio_path:
        try: Path(c.audio_path).unlink(missing_ok=True)
        except OSError as e:
            print(f'Audio purge failed for call {c.id}: {type(e).__name__}')
            return False
    c.audio_path=''
    c.audio_size_bytes=0
    return True
