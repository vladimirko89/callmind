"""Combined analysis request, conversion history and existing provider handling."""
import os
import json
import asyncio
import httpx
from app import deepseek_budget, conversion_chain
from app.core.database import release_db_connection
from app.core.values import require_object, clean_phone
from app.modules.calls.models import Call
from app.modules.calls.queries import normalize_topic, CANONICAL_TOPICS
from app.modules.settings.service import getset
from app.modules.settings.company import company_context
from app.modules.settings.prompts import SYSTEM_PROMPT, _section
from app.modules.tasks.constants import CALLBACK_HARD_RULES
from app.modules.tasks.service import actionable_callback
from app.modules.reports.constants import REPORT_MATCH_RULES
from app.modules.reports.classification import _report_negative_action_hint
from app.modules.reports import distribution
from .constants import DEEPSEEK_REQUEST_TIMEOUT, DEEPSEEK_HARD_TIMEOUT
from .demo import fallback_analysis


class CallAnalysisEngine:
    def __init__(self, circuit):
        self.circuit = circuit

    async def deep_analysis(self,s, transcript, criteria, reports, triggers, call_started_at=None, call_id=None):
        criteria=sorted(criteria,key=lambda x:x.id);triggers=sorted(triggers,key=lambda x:x.id)
        reports=sorted([r for r in reports if r.active and not r.system],key=lambda x:x.id)
        distribution_reports=[r for r in reports if r.kind=='distribution']
        reports=[r for r in reports if r.kind!='distribution']
        laarc_enabled=getset(s,'laarc_enabled','1')!='0'
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        if not key:
            a=fallback_analysis(transcript,criteria); a['topic']=normalize_topic(a.get('topic')); a['laarc']=a.get('laarc',{}) if laarc_enabled else {}; return a
        model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
        ctx=company_context(s)
        chain=conversion_chain.history(s,s.get(Call,call_id) if call_id else None,Call,getset,clean_phone,actionable_callback,deepseek_budget.cache)
        schema={'summary':'','key_facts':'','risks':'','next_step':'','topic':'Другое','sentiment':'neutral','emotion':{'score':0,'label':'neutral','note':''},'conversion':{'success':False,'upsell_offered':False,'upsell_success':False,'upsell_initiator':'none','upsell_note':'','upsell_evidence':'','sale_amount':0,'note':''},'target':{'is_target':False,'reason':'','complete_conversation':True,'completeness_evidence':''},'callback':{'needed':False,'responsible_party':'none','kind':'none','explicit_commitment':False,'confidence':0.0,'evidence':'','reason':''},'laarc':{'listen':0,'acknowledge':0,'assess':0,'respond':0,'confirm':0,'comment':''},'custom_score':0,'custom_details':[],'trigger_matches':[],'search_tags':[]}
        if chain: schema={'conversion_review':conversion_chain.review_schema(),**schema}
        sys=f"{SYSTEM_PROMPT}\nРод деятельности компании: {ctx['type'] or 'НЕ УКАЗАН'}\nКраткое описание деятельности: {ctx['description'] or 'НЕ УКАЗАНО'}"
        schema['report_matches']=[{'id':0,'match':False,'confidence':0.0,'reason':'','evidence_for':'','evidence_against':''}] if reports else []
        if distribution_reports:schema['distribution_results']=distribution.schema()
        structure=json.dumps(schema,ensure_ascii=False,separators=(',',':'))
        topics_json=json.dumps(CANONICAL_TOPICS,ensure_ascii=False)
        laarc_instr=('выполни структурный разбор Listen/Acknowledge/Assess/Respond/Confirm по шкале 0-10' if laarc_enabled else 'функция отключена администратором: верни пустой объект laarc={}')
        # --- Редактируемые секции промпта (настройки в /app/settings) ---
        sec_fmt   = _section(s,'prompt_intro').replace('{structure}',structure)
        rules="\n".join(dict.fromkeys([_section(s,k).replace('{topics}',topics_json).replace('{laarc_instruction}',laarc_instr)
                         for k in ['prompt_antihalluc','prompt_complete_target','prompt_target_sales','prompt_conversion','prompt_upsell_offered','prompt_upsell_success','prompt_sale_amount','prompt_emotion',
                                   'prompt_callback','prompt_topic','prompt_quality','prompt_laarc','prompt_tags'] if _section(s,k).strip()]))
        prompt=f"""{sec_fmt}
КРИТИЧЕСКИЕ ПРАВИЛА:
{rules}
{CALLBACK_HARD_RULES}
Пиши кратко: summary до 60 слов, остальные пояснения по одному короткому предложению; не повторяй один факт в разных пояснениях без необходимости. Сохрани все требуемые поля и проверки. Не сокращай перечень критериев.
Триггеры: {json.dumps([{'id':t.id,'name':t.name,'description':t.description} for t in triggers],ensure_ascii=False,separators=(',',':'))}
Критерии качества: {json.dumps([{'id':c.id,'name':c.name,'description':c.description} for c in criteria],ensure_ascii=False,separators=(',',':'))}
Пользовательские отчёты: {json.dumps([{'id':r.id,'name':r.name,'condition':r.description,'negative_action':_report_negative_action_hint(r)} for r in reports],ensure_ascii=False,separators=(',',':'))}
{REPORT_MATCH_RULES if reports else 'report_matches=[]: активных пользовательских отчётов нет.'}
{distribution.instructions(distribution_reports)}
{conversion_chain.prompt(chain)}
ТЕКУЩИЙ РАЗГОВОР — результат и оценки относятся только к нему.
Дата и время начала звонка: {call_started_at.isoformat() if call_started_at else 'НЕИЗВЕСТНО'}
Транскрипт:
{transcript}"""
        release_db_connection(s)
        pause=self.circuit.deepseek_pause_remaining()
        if pause: raise RuntimeError(f'DeepSeek временно недоступен; автоматический повтор через {pause} сек.')
        request_body={'model':model,'messages':[{'role':'system','content':sys},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}
        timeout=httpx.Timeout(DEEPSEEK_REQUEST_TIMEOUT,connect=10,read=DEEPSEEK_REQUEST_TIMEOUT,write=30,pool=10)
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r=await asyncio.wait_for(
                    deepseek_budget.tracked_post(c,'deep_analysis',call_id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json=request_body),
                    timeout=DEEPSEEK_HARD_TIMEOUT,
                )
                r.raise_for_status()
                payload=require_object(r.json(),'Ответ DeepSeek API')
                try: content=payload['choices'][0]['message']['content']
                except (KeyError,IndexError,TypeError): raise RuntimeError('DeepSeek вернул ответ без choices[0].message.content')
                if not isinstance(content,str) or not content.strip(): raise RuntimeError('DeepSeek вернул пустой choices[0].message.content')
                try: a=json.loads(content)
                except (TypeError,json.JSONDecodeError) as e: raise RuntimeError(f'DeepSeek вернул некорректный JSON: {e}')
                a=require_object(a)
        except Exception:
            self.circuit.record_deepseek_failure()
            raise
        self.circuit.record_deepseek_success()
        try:
            a=conversion_chain.validate_review(a,chain,transcript)
        except ValueError as exc:
            # Do not let an unsupported, cached confirmation poison every retry.
            key=deepseek_budget.fingerprint('deep_analysis',call_id,request_body)
            s.execute(deepseek_budget.cache.delete().where(deepseek_budget.cache.c.key==key)); s.commit()
            raise RuntimeError(str(exc)) from exc
        a['topic']=normalize_topic(a.get('topic')); return a
