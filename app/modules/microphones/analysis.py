"""Existing microphone analysis and conservative AI boundary prompts."""
import asyncio
import json
import os
import httpx
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import release_db_connection
from app.core.values import require_object
from app.modules.settings.service import getset
from app.modules.settings.company import company_context
from .constants import MICROPHONE_MAX_ANALYSIS_CHARS


class MicrophoneAnalysis:
    def __init__(self, *, request_timeout, hard_timeout):
        self.request_timeout = request_timeout
        self.hard_timeout = hard_timeout

    async def microphone_deep_analysis(self,s:Session,transcript:str,recording_id:int):
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')).strip()
        if not key: raise RuntimeError('Анализ микрофона недоступен: DeepSeek API key не настроен')
        model=getset(s,'deepseek_model','deepseek-v4-flash')
        ctx=company_context(s); analyzed=transcript[:MICROPHONE_MAX_ANALYSIS_CHARS]
        prompt=f'''Проанализируй очный разговор, записанный микрофоном в точке обслуживания. Это не телефонный звонок.
Контекст компании: {ctx['type']}; {ctx['description']}.
Не выдумывай факты. Верни строго JSON:
{{"summary":"краткая фактическая суть","sentiment":"positive|neutral|negative","key_facts":[""],"agreements":[""],"risks":[""],"service_quality":{{"score":0,"comment":""}}}}
Транскрипт:
{analyzed}'''
        release_db_connection(s)
        timeout=httpx.Timeout(connect=10,read=self.request_timeout,write=30,pool=30)
        async with httpx.AsyncClient(timeout=timeout,trust_env=False) as client:
            response=await asyncio.wait_for(deepseek_budget.tracked_post(client,'microphone_analysis',None,'https://api.deepseek.com/chat/completions',
                headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},
                json={'model':model,'messages':[{'role':'system','content':'Ты аналитик очных разговоров в точках обслуживания.'},{'role':'user','content':prompt}],
                      'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}),timeout=self.hard_timeout)
        response.raise_for_status(); result=require_object(json.loads(response.json()['choices'][0]['message']['content']))
        return result,len(analyzed)

    async def microphone_boundary_decision(self,s:Session,previous_text:str,current_text:str,gap_seconds:int):
        """Classify a fragment boundary conservatively; elapsed time is never positive evidence."""
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')).strip()
        if not key: return False,0.0,'ИИ определения границы не настроен'
        model=getset(s,'deepseek_model','deepseek-v4-flash')
        previous=(previous_text or '').strip()[-8000:]; current=(current_text or '').strip()[:5000]
        if not previous or not current: return False,0.0,'Недостаточно текста для надёжного объединения'
        prompt=f'''Определи, продолжает ли НОВЫЙ ФРАГМЕНТ тот же самый очный разговор кассира с тем же клиентом.
Короткая пауза НИКОГДА не является доказательством продолжения: следующий клиент может заговорить через 4–5 секунд.
Одинаковая общая тема тоже недостаточна. Верни same_conversation=true только при явной смысловой зависимости: ответ на незавершённый вопрос, продолжение конкретной проверки, ссылки на ранее названные данные или иное прямое продолжение.
Новое приветствие, новый независимый запрос, повторное предложение помощи, завершение предыдущего обслуживания или сомнение означают новый разговор.
Интервал {max(0,int(gap_seconds or 0))} секунд дан только как справочная информация и не может быть основанием для объединения.
Верни строго JSON:
{{"same_conversation":true,"confidence":0.0,"reason":"краткое основание"}}

ПРЕДЫДУЩИЙ КОНТЕКСТ:
{previous}

НОВЫЙ ФРАГМЕНТ:
{current}'''
        release_db_connection(s)
        timeout=httpx.Timeout(connect=10,read=self.request_timeout,write=30,pool=30)
        async with httpx.AsyncClient(timeout=timeout,trust_env=False) as client:
            response=await asyncio.wait_for(deepseek_budget.tracked_post(client,'microphone_boundary',None,'https://api.deepseek.com/chat/completions',
                headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},
                json={'model':model,'messages':[{'role':'system','content':'Ты консервативно разделяешь очные разговоры разных клиентов. При сомнении всегда выбирай новый разговор.'},{'role':'user','content':prompt}],
                      'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}),timeout=self.hard_timeout)
        response.raise_for_status(); result=require_object(json.loads(response.json()['choices'][0]['message']['content']))
        try: confidence=max(0.0,min(1.0,float(result.get('confidence',0) or 0)))
        except (TypeError,ValueError): confidence=0.0
        same=result.get('same_conversation') is True and confidence>=0.80
        return same,confidence,str(result.get('reason') or '').strip()[:300]
