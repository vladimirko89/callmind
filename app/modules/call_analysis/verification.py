"""Existing upsell verification and transcript completeness guard."""
import os
import json
import re
import httpx
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import release_db_connection
from app.core.values import require_object
from app.modules.settings.service import getset


async def verify_upsell_claim(s:Session,transcript:str,conversion:dict,call_id=None):
    """Second pass for positive upsell claims; a prior client need cancels upsell."""
    if not bool(conversion.get('upsell_offered')): return conversion
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key:
        conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='none',upsell_note='Допродажа не подтверждена контрольной проверкой.',upsell_evidence='')
        return conversion
    candidate={'note':conversion.get('upsell_note',''),'evidence':conversion.get('upsell_evidence','')}
    schema={'client_requested_before':False,'client_evidence':'','operator_evidence':'','explanation':''}
    prompt=f"""Проверь заявленную допродажу по ПОЛНОМУ разговору строго в хронологическом порядке.
Кандидат: {json.dumps(candidate,ensure_ascii=False)}

Сначала найди дополнительную услугу кандидата. Затем просмотри ВСЕ более ранние реплики клиента.
client_requested_before=true, если до предложения оператора клиент прямо или косвенно:
- назвал эту услугу, товар, врача или категорию специалиста;
- спросил, к кому обратиться, что выбрать, сколько стоит или можно ли записаться;
- описал потребность, для которой оператор затем лишь подобрал услугу или специалиста.
Например вопрос клиента «мне лучше проконсультироваться с гинекологом-эндокринологом или гинекологом?» означает, что последующее «можно записать вас к гинекологу-эндокринологу» НЕ является допродажей.
Рекомендация конкретного врача, времени или варианта в ответ на потребность клиента не меняет инициатора.
Верни короткую точную цитату клиента в client_evidence. Если более раннего запроса нет, верни точную самостоятельную реплику оператора в operator_evidence.
Не доверяй выводу кандидата — проверь его на противоречие с транскриптом.
Верни только JSON {json.dumps(schema,ensure_ascii=False)}.
Транскрипт:
{transcript}"""
    try:
        model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=60) as c:
            r=await deepseek_budget.tracked_post(c,'verify_upsell',call_id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Ты строгий аудитор допродаж. Более ранняя потребность клиента всегда отменяет допродажу оператора.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
            r.raise_for_status(); checked=require_object(json.loads(r.json()['choices'][0]['message']['content']))
        client_evidence=str(checked.get('client_evidence') or '').strip(); operator_evidence=str(checked.get('operator_evidence') or '').strip()
        if bool(checked.get('client_requested_before')) or client_evidence:
            conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='client',upsell_note=str(checked.get('explanation') or 'Дополнительную услугу ранее запросил клиент.'),upsell_evidence=client_evidence)
        elif operator_evidence:
            conversion.update(upsell_initiator='operator',upsell_evidence=operator_evidence,upsell_note=str(checked.get('explanation') or conversion.get('upsell_note') or 'Оператор самостоятельно предложил дополнительную услугу.'))
        else:
            conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='none',upsell_note='Контрольная проверка не нашла достаточного доказательства допродажи.',upsell_evidence='')
    except Exception as e:
        print('Upsell verification warning:',call_id,e)
        conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='none',upsell_note='Допродажа не засчитана: контрольная проверка не завершена.',upsell_evidence='')
    return conversion

def apply_completeness_guard(transcript:str, target_data:dict):
    """Conservative guard against false 'fragmentary call' classifications."""
    txt=(transcript or '').strip(); low=txt.lower(); words=re.findall(r'[0-9A-Za-zА-Яа-яЁё]+',txt)
    explicit_patterns=[
        'не слышно','плохо слышно','вас не слышно','я вас не слышу','не слышу вас',
        'связь прерывается','пропадаете','пропадаю','обрыв связи','[неразборчиво]',
        '(неразборчиво)','звук пропадает','ничего не слышно'
    ]
    explicit=any(x in low for x in explicit_patterns)
    very_tiny=len(words)<6
    requested_complete=bool(target_data.get('complete_conversation',True))
    evidence=str(target_data.get('completeness_evidence') or target_data.get('reason') or '').strip()
    if not requested_complete and not (explicit or very_tiny):
        requested_complete=True
        reason=str(target_data.get('reason') or '').lower()
        if 'фрагмент' in reason or 'обрез' in reason or 'неполноцен' in reason:
            target_data['reason']=''
    target_data['complete_conversation']=requested_complete
    if not requested_complete and not evidence:
        target_data['completeness_evidence']='Недостаточно связного речевого материала для достоверной оценки.'
    return target_data
