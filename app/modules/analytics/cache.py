"""Shared process-local caches; existing invalidation sites use these same objects."""
import time
_API_CACHE = {}
_API_CACHE_TTL = 60
_CHARTS_CACHE = {}
_CHARTS_CACHE_TTL = 180


def store_charts_result(key, result, now=None):
    _CHARTS_CACHE[key] = (time.monotonic() if now is None else now, result)
    if len(_CHARTS_CACHE) > 128:
        entries = list(_CHARTS_CACHE.items())
        if entries:
            oldest = min(entries, key=lambda item: item[1][0])[0]
            _CHARTS_CACHE.pop(oldest, None)
