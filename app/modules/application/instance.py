"""The process-wide application assembly used by ASGI and command entry points."""
from functools import lru_cache


@lru_cache(maxsize=1)
def get_default_application():
    from .composition import build_application
    return build_application()
