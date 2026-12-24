"""HTTP request decoding before live assistant application operations."""
from . import knowledge, sessions


def live_agent_login(auth, request, p, s):
    email=str(p.get('email') or '').strip()
    password=str(p.get('password') or '')
    key=auth.login_rate_key(request,email)
    return auth.login_credentials(email,password,key,s)


def live_agent_active(request, s):
    return sessions.agent_active(request.headers.get('authorization',''),s)


async def live_knowledge_upload(file, u=None, s=None):
    name=knowledge.document_name(file.filename)
    content=await file.read(2*1024*1024+1)
    return knowledge.add_document(name,content,s)


def live_agent_download(u):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from app.core.config import UPLOADS
    path=UPLOADS/'callmind-live'/'CallMindLive.exe'
    if not path.is_file(): raise HTTPException(404,'Приложение CallMind Live ещё не загружено')
    return FileResponse(path,media_type='application/vnd.microsoft.portable-executable',filename='CallMindLive.exe')
