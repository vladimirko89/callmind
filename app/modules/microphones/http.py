"""HTTP responses and request audit around microphone application operations."""
from pathlib import Path
from fastapi.responses import FileResponse, RedirectResponse
from app.modules.identity.activity import add_activity
from . import service, devices


def microphone_client_download(u=None):
    kind, target = service.microphone_client_target()
    if kind == 'redirect':
        return RedirectResponse(target,status_code=307)
    return FileResponse(target,media_type='application/vnd.microsoft.portable-executable',filename='CallSpeech.exe')


def microphone_recording_audio(recording_id, u=None, s=None):
    path = service.microphone_recording_path(recording_id,s=s)
    return FileResponse(path,media_type='application/octet-stream',filename=Path(path).name)


def microphone_point_delete(point_id, request, u=None, s=None):
    result = devices.delete_microphone_point(point_id,u=u,s=s)
    add_activity(s,u,'delete',request,'microphones','microphone_point',point_id,request.url.path)
    return result


def microphone_conversation_delete(conversation_id, request, u=None, s=None):
    result = service.delete_microphone_conversation(conversation_id,u=u,s=s)
    add_activity(s,u,'delete',request,'microphones','microphone_conversation',conversation_id,request.url.path)
    return result


