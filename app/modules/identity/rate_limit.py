"""One process-local attempt window shared by web and desktop login."""
from fastapi import Request

_LOGIN_ATTEMPTS = {}


def _login_rate_key(request:Request,email:str):
    ip=request.client.host if request.client else 'unknown'
    return f'{ip}:{(email or "").strip().lower()}'
