"""Admin document uploads, local chunks and knowledge catalog."""
from pathlib import Path
from docx import Document
from pypdf import PdfReader
from fastapi import File, HTTPException, UploadFile
from . import queries
from sqlalchemy.orm import Session
from .models import LiveKnowledgeDocument, LiveKnowledgeChunk
from . import retrieval as live_assistant


def live_knowledge(u=None,s:Session=None):
    return [{'id':d.id,'name':d.name,'characters':len(d.text),'created_at':d.created_at.isoformat()}
            for d in queries.documents(s)]

async def live_knowledge_upload(file:UploadFile=File(...),u=None,s:Session=None):
    from . import http
    return await http.live_knowledge_upload(file,u=u,s=s)


def document_name(filename):
    name=Path(filename or '').name[:255]
    suffix=Path(name).suffix.lower()
    if suffix not in ('.txt','.md','.pdf','.docx'): raise HTTPException(422,'Допустимы TXT, MD, PDF и DOCX')
    return name


def add_document(name:str,content:bytes,s:Session):
    name=document_name(name)
    suffix=Path(name).suffix.lower()
    if len(content)>2*1024*1024: raise HTTPException(413,'Документ больше 2 МБ')
    try:
        if suffix in ('.txt','.md'): value=content.decode('utf-8-sig')
        elif suffix=='.pdf':
            from io import BytesIO
            value='\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(content)).pages[:100])
        else:
            from io import BytesIO
            value='\n'.join(p.text for p in Document(BytesIO(content)).paragraphs)
    except Exception: raise HTTPException(422,'Не удалось прочитать документ')
    if not value.strip(): raise HTTPException(422,'В документе нет текста')
    if len(value)>200000: raise HTTPException(413,'Документ содержит слишком много текста')
    doc=LiveKnowledgeDocument(name=name,text=value)
    queries.add_document(s,doc,live_assistant.chunks(value))
    s.commit()
    return {'id':doc.id,'name':doc.name}

def live_knowledge_delete(document_id:int,u=None,s:Session=None):
    doc=queries.document(s,document_id)
    if not doc: raise HTTPException(404)
    queries.delete_document(s,doc); s.commit()
    return {'ok':True}
