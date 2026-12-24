"""Bind HTTP request metadata to the existing, best-effort activity recorder."""
from functools import partial
from app.modules.identity.activity import add_activity


def request_activity(request):
    return partial(add_activity, request=request)
