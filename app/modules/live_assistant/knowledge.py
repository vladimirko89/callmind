"""Admin document uploads, local chunks and knowledge catalog."""
from pathlib import Path
from docx import Document
from pypdf import PdfReader
from fastapi import Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import admin
from .models import LiveKnowledgeDocument, LiveKnowledgeChunk
from . import retrieval as live_assistant


def live_knowledge(u=Depends(admin),s:Session=Depends(db)):
    return [{'id':d.id,'name':d.name,'characters':len(d.text),'created_at':d.created_at.isoformat()}
            for d in s.scalars(select(LiveKnowledgeDocument).order_by(LiveKnowledgeDocument.id.desc())).all()]

async def live_knowledge_upload(file:UploadFile=File(...),u=Depends(admin),s:Session=Depends(db)):
    name=Path(file.filename or '').name[:255]
    suffix=Path(name).suffix.lower()
    if suffix not in ('.txt','.md','.pdf','.docx'): raise HTTPException(422,'Допустимы TXT, MD, PDF и DOCX')
    content=await file.read(2*1024*1024+1)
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
    doc=LiveKnowledgeDocument(name=name,text=value); s.add(doc); s.flush()
    for ordinal,part in enumerate(live_assistant.chunks(value)):
        s.add(LiveKnowledgeChunk(document_id=doc.id,ordinal=ordinal,text=part))
    s.commit()
    return {'id':doc.id,'name':doc.name}

def live_knowledge_delete(document_id:int,u=Depends(admin),s:Session=Depends(db)):
    doc=s.get(LiveKnowledgeDocument,document_id)
    if not doc: raise HTTPException(404)
    s.query(LiveKnowledgeChunk).filter(LiveKnowledgeChunk.document_id==document_id).delete()
    s.delete(doc); s.commit()
    return {'ok':True}
