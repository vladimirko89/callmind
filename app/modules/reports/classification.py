"""Existing report classification, evidence guards and backfill prompts."""
import os
import json
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import release_db_connection
from app.modules.calls.models import Call
from app.modules.settings.service import getset
from .models import Report, ReportCall, ReportClassificationJob
from . import distribution
from .queue import enqueue_report_classification
from .constants import REPORT_HISTORY_LIMIT, HISTORICAL_REPORT_REQUEST_MAX_CHARS, HISTORICAL_REPORT_TRANSCRIPT_MAX_CHARS

def _report_negative_action_hint(report:Report):
    """Detect common user report conditions about an action that must NOT have happened."""
    q=((report.name or '')+' '+(report.description or '')).lower().replace('ё','е')
    neg=any(x in q for x in ['не предлож','не предлаг','не озвуч','не рассказал','не спросил','не уточнил','не сделал','не сообщил','без предлож'])
    return neg

def complete_report_matches(value,reports):
    expected={r.id for r in reports if r.active and not r.system}
    if not isinstance(value,list):return False
    seen=set()
    for item in value:
        if not isinstance(item,dict) or type(item.get('id')) is not int or type(item.get('match')) is not bool:return False
        rid=item['id']
        if rid not in expected or rid in seen:return False
        confidence=item.get('confidence')
        if not isinstance(confidence,(int,float)) or isinstance(confidence,bool) or not 0<=confidence<=1:return False
        if not all(isinstance(item.get(k),str) for k in ('reason','evidence_for','evidence_against')):return False
        seen.add(rid)
    return seen==expected

def save_report_matches(s,call,reports,matches):
    """Replace matches only for reports evaluated in this request."""
    report_ids={int(r.id) for r in reports if r and r.id}
    if report_ids:
        s.query(ReportCall).filter(ReportCall.call_id==call.id,ReportCall.report_id.in_(report_ids)).delete(synchronize_session=False)
    for match in matches:
        if int(match.get('id') or 0) in report_ids:
            s.add(ReportCall(report_id=int(match['id']),call_id=call.id,reason=str(match.get('reason') or 'Соответствует условию отчёта')))

class ReportClassifier:
    def __init__(self, billing, *, company_context, system_prompt):
        self.billing = billing
        self.company_context = company_context
        self.system_prompt = system_prompt

    async def verify_negative_report_match(self,s:Session, report:Report, transcript:str, call_id=None):
        """Second-pass contradiction check for reports such as 'operator did not offer X'."""
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        if not key: return True, ''
        ctx=self.company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
        tr=transcript or ''
        prompt=f"""Это контрольная проверка отрицательного условия пользовательского отчёта.
Отчёт: {report.name}
Условие: {report.description}
Контекст компании: {ctx['type']}; {ctx['description']}

Определи две вещи:
1. condition_satisfied — действительно ли отрицательное условие отчёта выполнено.
2. opposite_happened — есть ли в разговоре прямой или смысловой факт противоположного действия.

Пример: для «не были предложены напитки» фраза оператора «Колу будете?», «Воду добавить?», «Могу предложить сок» означает opposite_happened=true и condition_satisfied=false, даже если клиент отказался. Учитывай категории и подкатегории, а не только одинаковые слова.
Для «не уточнил адрес» фактическое уточнение адреса означает opposite_happened=true. Для «не озвучил цену» названная цена означает opposite_happened=true.
Не делай вывод по отсутствию слова: анализируй смысл и роли участников.
Верни ТОЛЬКО JSON {{"condition_satisfied":true/false,"opposite_happened":true/false,"evidence":"короткая цитата/факт"}}.
Транскрипт:
{tr}"""
        try:
            release_db_connection(s)
            async with httpx.AsyncClient(timeout=30) as c:
                r=await deepseek_budget.tracked_post(c,'verify_negative_report_match',call_id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Ты строгий логический валидатор. Прямое доказательство противоположного действия всегда отменяет совпадение.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
                r.raise_for_status(); d=json.loads(r.json()['choices'][0]['message']['content'])
            ok=bool(d.get('condition_satisfied')) and not bool(d.get('opposite_happened'))
            return ok,str(d.get('evidence') or '')
        except Exception as e:
            print('negative report verify warning:',report.id,e)
            raise RuntimeError('Не удалось проверить противоречие отчёта') from e

    async def guard_report_matches(self,s,call,reports,matches):
        out=[]
        valid={r.id:r for r in reports}
        for m in matches:
            try: rid=int(m.get('id'))
            except Exception: continue
            if rid not in valid or not m.get('match'): continue
            # Defensive contradiction guard: model must not mark a negative-action report true while admitting opposite evidence.
            against=str(m.get('evidence_against') or '').strip()
            if _report_negative_action_hint(valid[rid]):
                if against:
                    continue
                ok,evidence=await self.verify_negative_report_match(s,valid[rid],call.transcript,call.id)
                if not ok:
                    continue
                if evidence and not m.get('reason'):
                    m['reason']=evidence
            out.append(m)
        return out

    async def apply_combined_reports(self,s,call,reports,analysis):
        distribution.save_combined(s,call,reports,analysis)
        reports=[r for r in reports if r.kind!='distribution']
        if not reports:return
        job=s.scalar(select(ReportClassificationJob).where(ReportClassificationJob.call_id==call.id))
        if job and job.status=='processing':return
        matches=analysis.get('report_matches')
        if not complete_report_matches(matches,reports):
            enqueue_report_classification(s,call);return
        try:matches=await self.guard_report_matches(s,call,reports,matches)
        except Exception:
            enqueue_report_classification(s,call);return
        charged_reports=self.billing.charge_extra_reports_for_call(s,call,reports)
        save_report_matches(s,call,charged_reports,matches)
        if job:s.delete(job)

    async def classify_reports(self,s:Session, call:Call, reports:list[Report]):
        reports=[r for r in reports if r.active and not r.system and r.kind!='distribution']
        if not reports or not call.transcript: return []
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        if not key:
            low=call.transcript.lower(); out=[]
            for r in reports:
                rd=(r.name+' '+r.description).lower()
                match=False
                if any(x in rd for x in ['недовол','не довол','жалоб','негатив','плох']) and any(x in low for x in ['ужас','невкус','безвкус','недовол','жалоб','плохо','претенз']): match=True
                if match: out.append({'id':r.id,'match':True,'confidence':0.8,'reason':'В разговоре явно выражено недовольство/негативная обратная связь клиента.'})
            return out
        ctx=self.company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
        report_defs=[{'id':r.id,'name':r.name,'condition':r.description,'negative_action':_report_negative_action_hint(r)} for r in reports]
        schema={'matches':[{'id':0,'match':False,'confidence':0.0,'reason':'','evidence_for':'','evidence_against':''}]}
        prompt=f"""Проверь ПОЛНЫЙ транскрипт звонка на соответствие КАЖДОМУ пользовательскому отчёту.
Отчёт — это логическое смысловое условие, а не поиск слов.

КРИТИЧЕСКОЕ ПРАВИЛО ПРО ОТРИЦАНИЯ И ОТСУТСТВИЕ ДЕЙСТВИЯ:
- Если условие означает «оператор НЕ предложил X», match=true ТОЛЬКО если предложение X было уместно в этом разговоре И в транскрипте НЕТ факта предложения X оператором.
- Если оператор предложил X, а клиент отказался, это ВСЕГДА match=false для отчёта «не предложили X».
- Если X назван конкретным товаром/подкатегорией, считай его частью общей категории: кола, вода, сок, лимонад, чай и кофе — напитки.
- Любое прямое доказательство ПРОТИВОПОЛОЖНОГО условия сильнее косвенных признаков. Например «Оператор предложил напитки, клиент отказался» = отчёт «не были предложены напитки» НЕ подходит.
- Для отрицательного условия не делай вывод по пустому полю аналитики или отсутствию слова. Проверяй реальный транскрипт и роли участников.

Для обычных положительных условий оценивай смысл, синонимы и перефразирование. Например «клиент не доволен» включает явную жалобу/резкую негативную обратную связь даже без дословной фразы.
Не придумывай совпадение при недостаточных данных.
Для каждого отчёта верни evidence_for и evidence_against. match=true только когда evidence_for подтверждает условие и evidence_against НЕ опровергает его.
Верни JSON {json.dumps(schema,ensure_ascii=False)}.
Контекст компании: {ctx['type']}; {ctx['description']}
Отчёты: {json.dumps(report_defs,ensure_ascii=False)}
Транскрипт:
{call.transcript}"""
        sys=f"{self.system_prompt}. Дополнительная задача: строгая логическая классификация разговора по пользовательским отчётам с проверкой противоречащих фактов."
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=60) as c:
            r=await deepseek_budget.tracked_post(c,'classify_reports',call.id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':sys},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
            r.raise_for_status(); data=json.loads(r.json()['choices'][0]['message']['content'])
        return await self.guard_report_matches(s,call,reports,data.get('matches',[]))

    async def backfill_report(self,s:Session, report:Report):
        """Reclassify prior calls with strict semantic condition matching."""
        s.query(ReportCall).filter(ReportCall.report_id==report.id).delete(); s.commit()
        rows=s.scalars(select(Call).where(Call.status=='processed',Call.transcript!='').order_by(Call.started_at.desc()).limit(REPORT_HISTORY_LIMIT)).all()
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        if not key:
            for call in rows:
                for m in await self.classify_reports(s,call,[report]):
                    if m.get('match'): s.add(ReportCall(report_id=report.id,call_id=call.id,reason=str(m.get('reason') or 'Соответствует условию отчёта')))
            s.commit(); return
        ctx=self.company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
        neg=_report_negative_action_hint(report)
        for i in range(0,len(rows),10):
            batch=rows[i:i+10]
            payload=[{'call_id':c.id,'transcript':(c.transcript or '')[:5000]} for c in batch]
            schema={'matches':[{'call_id':0,'match':False,'confidence':0.0,'reason':'','evidence_for':'','evidence_against':''}]}
            prompt=f"""Проверь каждый звонок на соответствие ОДНОМУ пользовательскому отчёту. Это строгая смысловая и логическая классификация.
Условие отчёта: {report.description}
Название: {report.name}
Отрицательное условие действия: {neg}

Если условие означает «НЕ предложили/НЕ сделали X», match=true только когда X было уместно, но оператор действительно НЕ сделал это. Если оператор предложил X, а клиент отказался — match=false. Конкретные товары учитывай как подкатегории (кола/вода/сок = напитки). Прямое доказательство противоположного результата всегда означает match=false.
Верни evidence_for и evidence_against. Если evidence_against содержит факт, опровергающий условие — match=false.
Верни JSON {json.dumps(schema,ensure_ascii=False)}.
Контекст компании: {ctx['type']}; {ctx['description']}
Звонки: {json.dumps(payload,ensure_ascii=False)}"""
            try:
                release_db_connection(s)
                async with httpx.AsyncClient(timeout=120) as c:
                    r=await deepseek_budget.tracked_post(c,'backfill_report',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':self.system_prompt+' Дополнительная задача: строгая логическая классификация звонков по пользовательскому отчёту.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
                    r.raise_for_status(); data=json.loads(r.json()['choices'][0]['message']['content'])
                valid={c.id for c in batch}
                for m in data.get('matches',[]):
                    cid=int(m.get('call_id') or 0)
                    if cid not in valid or not m.get('match'): continue
                    if neg:
                        if str(m.get('evidence_against') or '').strip(): continue
                        call_obj=next((c for c in batch if c.id==cid),None)
                        ok,_evidence=await self.verify_negative_report_match(s,report,call_obj.transcript if call_obj else '',cid)
                        if not ok: continue
                    s.add(ReportCall(report_id=report.id,call_id=cid,reason=str(m.get('reason') or 'Соответствует условию отчёта')))
                s.commit()
            except Exception as e:
                print('Report backfill batch warning:',report.id,i,e)

    async def classify_historical_report_batch(self,s:Session,report:Report,calls:list[Call]):
        if report.kind=='distribution':
            return {call.id:await distribution.infer_history(s,report,call) for call in calls}
        if not calls:return {}
        key=str(getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')) or '').strip()
        if not key: raise RuntimeError('DeepSeek API key не настроен для исторического отчёта')
        ctx=self.company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash')); neg=_report_negative_action_hint(report)
        prepared=[]
        for call in calls:
            transcript=str(call.transcript or '')
            if len(transcript)>HISTORICAL_REPORT_TRANSCRIPT_MAX_CHARS:
                transcript=transcript[:8000]+'\n… середина длинного разговора опущена …\n'+transcript[-4000:]
            prepared.append({'call_id':call.id,'transcript':transcript})
        payload_batches=[]; payload=[]; payload_chars=0
        for entry in prepared:
            size=len(entry['transcript'])
            if payload and payload_chars+size>HISTORICAL_REPORT_REQUEST_MAX_CHARS:
                payload_batches.append(payload); payload=[]; payload_chars=0
            payload.append(entry); payload_chars+=size
        if payload: payload_batches.append(payload)
        schema={'matches':[{'call_id':0,'match':False,'confidence':0.0,'reason':'','evidence_for':'','evidence_against':''}]}
        by_id={call.id:call for call in calls}; result={}
        for payload in payload_batches:
            prompt=f"""Проверь каждый звонок на соответствие ОДНОМУ пользовательскому отчёту. Это строгая смысловая и логическая классификация.
Условие отчёта: {report.description}
Название: {report.name}
Отрицательное условие действия: {neg}

Если условие означает «НЕ предложили/НЕ сделали X», match=true только когда X было уместно, но оператор действительно НЕ сделал это. Если оператор предложил X, а клиент отказался — match=false. Конкретные товары учитывай как подкатегории. Прямое доказательство противоположного результата всегда означает match=false.
Верни evidence_for и evidence_against. Если evidence_against содержит факт, опровергающий условие — match=false.
Верни JSON {json.dumps(schema,ensure_ascii=False)}.
Контекст компании: {ctx['type']}; {ctx['description']}
Звонки: {json.dumps(payload,ensure_ascii=False)}"""
            release_db_connection(s)
            async with httpx.AsyncClient(timeout=120) as client:
                response=await deepseek_budget.tracked_post(client,'historical_report',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':self.system_prompt+' Дополнительная задача: строгая классификация исторических звонков по одному пользовательскому отчёту.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
                response.raise_for_status(); data=json.loads(response.json()['choices'][0]['message']['content'])
            for match in data.get('matches',[]):
                try: call_id=int(match.get('call_id') or 0)
                except (TypeError,ValueError): continue
                if call_id not in by_id or not match.get('match'): continue
                if neg:
                    if str(match.get('evidence_against') or '').strip(): continue
                    ok,evidence=await self.verify_negative_report_match(s,report,by_id[call_id].transcript,call_id)
                    if not ok: continue
                    if evidence and not match.get('reason'): match['reason']=evidence
                result[call_id]=str(match.get('reason') or 'Соответствует условию отчёта')
        return result
