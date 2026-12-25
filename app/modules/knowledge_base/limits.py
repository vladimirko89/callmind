"""Runtime limits shared by upload, editing and settings."""
from app.modules.settings.service import getset

DEFAULTS = {'knowledge_source_limit': 10, 'knowledge_text_limit': 2_000_000, 'knowledge_file_mb': 20}
BOUNDS = {'knowledge_source_limit': (1, 1000), 'knowledge_text_limit': (1, 2_000_000),
          'knowledge_file_mb': (1, 100)}


def limits(s):
    result = {}
    for key, default in DEFAULTS.items():
        try:
            value = int(getset(s, key, str(default)))
            low, high = BOUNDS[key]
            result[key] = value if low <= value <= high else default
        except (ValueError, TypeError):
            result[key] = default
    return result
