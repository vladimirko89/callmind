"""Dispatch audio downloads by the persisted call provider, as before."""
from sqlalchemy.orm import Session
from app.core.config import UPLOADS
from app.core.database import release_db_connection
from app.modules.calls.models import Call
from app.modules.settings.service import getset
from .providers import beeline
from .providers.mango import download_mango
from .providers.rostelecom import download_rostelecom


async def download_telephony_recording(s:Session,call:Call):
    if str(call.external_id or '').startswith('beeline-'):
        token=getset(s,'beeline_api_token')
        rid=call.recording_id
        path=UPLOADS/f'{call.id}.mp3'
        release_db_connection(s)
        return await beeline.download(token,rid,path)
    if str(call.external_id or '').startswith('rostelecom-'):
        return await download_rostelecom(s,call.recording_id,str(call.id))
    return await download_mango(s,call.recording_id,str(call.id))
