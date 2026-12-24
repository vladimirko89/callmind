"""Source-grounded operator advice using the existing metered provider client."""
import json
import os
import httpx
from sqlalchemy import select
from app import deepseek_budget
from app.core.database import SessionLocal, release_db_connection
from app.modules.settings.service import getset
from .models import LiveSession, LiveKnowledgeDocument, LiveKnowledgeChunk
from .policy import live_enabled
from . import retrieval as live_assistant


class LiveAdvice:
    def __init__(self, *, session_factory=SessionLocal):
        self.session_factory = session_factory

    async def _live_generate_advice(self,session_id:int):
        s=self.session_factory()
        try:
            if not live_enabled(s): return
            row=s.get(LiveSession,session_id)
            if not row or row.state!='connected' or not row.transcript.strip(): return
            key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')).strip()
            if not key: return
            model=getset(s,'deepseek_model','deepseek-v4-flash')
            recent=row.transcript[-2000:]
            candidates=[{'document_id':chunk.document_id,'name':name,'text':chunk.text}
                        for chunk,name in s.execute(select(LiveKnowledgeChunk,LiveKnowledgeDocument.name)
                            .join(LiveKnowledgeDocument,LiveKnowledgeChunk.document_id==LiveKnowledgeDocument.id)
                            .order_by(LiveKnowledgeChunk.id.desc()).limit(5000)).all()]
            sources=live_assistant.retrieve(recent[-700:],candidates)
            if not sources: return
            context='\n\n'.join(f'[{i+1}] {x["name"]}: {x["text"]}' for i,x in enumerate(sources))
            release_db_connection(s)
            async with httpx.AsyncClient(timeout=25,trust_env=False) as client:
                response=await deepseek_budget.tracked_post(client,'live_assistant',None,
                    'https://api.deepseek.com/chat/completions',
                    headers={'Authorization':f'Bearer {key}'},
                    json={'model':model,'thinking':{'type':'disabled'},
                          'messages':[{'role':'system','content':'Ты помощник оператора. Используй только приведённые фрагменты базы знаний. Не выдумывай цены, условия или обещания. Если полезного совета нет, ответь пустой строкой. Дай одну короткую практическую подсказку на русском и номера источников в квадратных скобках.'},
                                      {'role':'user','content':f'Фрагменты базы:\n{context}\n\nПоследний разговор:\n{recent}'}]})
            response.raise_for_status()
            advice=str(response.json()['choices'][0]['message']['content'] or '').strip()[:1000]
            current=s.get(LiveSession,session_id)
            if current and current.state=='connected':
                current.advice=advice
                current.sources_json=json.dumps([{'name':x['name'],'document_id':x['document_id']} for x in sources],ensure_ascii=False)
                s.commit()
        except Exception as exc:
            print('Live assistant advice warning:',type(exc).__name__)
        finally:
            s.close()
