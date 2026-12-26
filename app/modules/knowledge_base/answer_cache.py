"""Short-lived, per-process cache for standalone questions only."""
from collections import OrderedDict
from threading import Lock
from time import monotonic

_entries = OrderedDict()
_lock = Lock()
TTL = 300
MAX_ENTRIES = 256


def get(key):
    with _lock:
        entry = _entries.get(key)
        if not entry:
            return None
        expires, value = entry
        if expires <= monotonic():
            del _entries[key]
            return None
        _entries.move_to_end(key)
        return value


def put(key, value):
    with _lock:
        _entries[key] = (monotonic() + TTL, value)
        _entries.move_to_end(key)
        while len(_entries) > MAX_ENTRIES:
            _entries.popitem(last=False)
