"""Durable per-call DeepSeek response cache and actual API usage accounting."""
import asyncio,hashlib,json,time,weakref
from datetime import datetime
import httpx
from sqlalchemy import MetaData,Table,Column,Integer,String,Text,DateTime,select,func

metadata=MetaData()
usage=Table('deepseek_usage',metadata,
 Column('id',Integer,primary_key=True),Column('created_at',DateTime,default=datetime.utcnow,index=True),
 Column('call_id',Integer,index=True),Column('stage',String(80),index=True),Column('model',String(100)),
 Column('request_hash',String(64)),Column('source',String(20)),Column('status',String(40)),
 Column('input_tokens',Integer),Column('output_tokens',Integer),Column('cache_hit_tokens',Integer),
 Column('cache_miss_tokens',Integer),Column('saved_tokens',Integer,default=0),Column('latency_ms',Integer))
cache=Table('deepseek_response_cache',metadata,
 Column('key',String(64),primary_key=True),Column('call_id',Integer,index=True),Column('stage',String(80)),
 Column('created_at',DateTime,default=datetime.utcnow),Column('payload',Text))
_engine=None
_locks=weakref.WeakValueDictionary()
CACHE_STAGES={'deep_analysis','classify_reports','verify_negative_report_match','verify_callback_task','evaluate_script_internal','backfill_report','trigger_check_history_job','script_eval'}

def configure(engine):
 global _engine
 _engine=engine;metadata.create_all(engine)

def fingerprint(stage,call_id,body):
 return hashlib.sha256(json.dumps({'version':1,'stage':stage,'call_id':call_id,'body':body},sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def _read(key):
 with _engine.connect() as c:return c.execute(select(cache.c.payload).where(cache.c.key==key)).scalar()

def _valid_cache_payload(payload,stage):
 try:
  choice=payload['choices'][0]
  if choice.get('finish_reason') not in (None,'stop'):return False
  result=json.loads(choice['message']['content'])
  if not isinstance(result,dict):return False
  if stage=='deep_analysis':
   return all(k in result for k in ('summary','target','conversion','emotion','custom_details','trigger_matches')) and all(isinstance(result[k],dict) for k in ('target','conversion','emotion')) and isinstance(result['custom_details'],list) and isinstance(result['trigger_matches'],list)
  if stage=='classify_reports':return isinstance(result.get('matches'),list)
  if stage=='verify_negative_report_match':return isinstance(result.get('condition_satisfied'),bool) and isinstance(result.get('opposite_happened'),bool)
  if stage=='verify_callback_task':return isinstance(result.get('needed'),bool) and isinstance(result.get('responsible_party'),str) and isinstance(result.get('kind'),str)
  if stage in ('evaluate_script_internal','script_eval'):return isinstance(result.get('details'),list) and 'score' in result
  return bool(result)
 except (KeyError,IndexError,TypeError,ValueError):return False

def _persist(row,payload=None):
 with _engine.begin() as c:
  c.execute(usage.insert().values(**row))
  if payload is not None:
   values=dict(key=row['request_hash'],call_id=row['call_id'],stage=row['stage'],payload=json.dumps(payload,ensure_ascii=False))
   if c.dialect.name=='postgresql':
    from sqlalchemy.dialects.postgresql import insert
   else:
    from sqlalchemy.dialects.sqlite import insert
   c.execute(insert(cache).values(**values).on_conflict_do_nothing(index_elements=['key']))

def _number(value):
 return value if isinstance(value,int) and not isinstance(value,bool) and value>=0 else None

async def tracked_post(client,stage,call_id,url,**kwargs):
 body=kwargs.get('json',{});key=fingerprint(stage,call_id,body)
 can_cache=(call_id is not None or stage=='backfill_report') and stage in CACHE_STAGES
 lock=_locks.get(key)
 if lock is None:lock=asyncio.Lock();_locks[key]=lock
 async with lock:
  start=time.monotonic();row=dict(call_id=call_id,stage=stage,model=str(body.get('model','')),request_hash=key,source='api',status='error',saved_tokens=0)
  if can_cache:
   try: cached=await asyncio.to_thread(_read,key)
   except Exception as exc:cached=None;print('DeepSeek cache read:',type(exc).__name__)
   if cached:
    payload=json.loads(cached);u=payload.get('usage') or {}
    row.update(source='local_cache',status='ok',input_tokens=0,output_tokens=0,cache_hit_tokens=0,cache_miss_tokens=0,saved_tokens=(_number(u.get('prompt_tokens')) or 0)+(_number(u.get('completion_tokens')) or 0),latency_ms=round((time.monotonic()-start)*1000))
    try:await asyncio.to_thread(_persist,row)
    except Exception as exc:print('DeepSeek usage write:',type(exc).__name__)
    return httpx.Response(200,json=payload,request=httpx.Request('POST',url))
  payload=None;save=None
  try:
   response=await client.post(url,**kwargs)
   try:payload=response.json()
   except (ValueError,TypeError):pass
   u=payload.get('usage',{}) if isinstance(payload,dict) else {}
   u=u if isinstance(u,dict) else {}
   hit=_number(u.get('prompt_cache_hit_tokens'))
   if hit is None:hit=_number((u.get('prompt_tokens_details') or {}).get('cached_tokens'))
   prompt=_number(u.get('prompt_tokens'));miss=_number(u.get('prompt_cache_miss_tokens'))
   if miss is None and prompt is not None and hit is not None:miss=max(0,prompt-hit)
   row.update(input_tokens=prompt,output_tokens=_number(u.get('completion_tokens')),cache_hit_tokens=hit,cache_miss_tokens=miss,status='ok' if response.is_success else 'http_'+str(response.status_code))
   if response.is_success and can_cache:
    if _valid_cache_payload(payload,stage):save=payload
    else:row['status']='invalid_result'
   return response
  except Exception as exc:
   row['status']=type(exc).__name__[:40];raise
  finally:
   row['latency_ms']=round((time.monotonic()-start)*1000)
   try:await asyncio.to_thread(_persist,row,save)
   except Exception as exc:print('DeepSeek usage write:',type(exc).__name__)

def usage_summary(session,since,call_id=None):
 conditions=[usage.c.created_at>=since]
 if call_id is not None:conditions.append(usage.c.call_id==call_id)
 columns=[func.count().label('requests')]+[func.coalesce(func.sum(usage.c[k]),0).label(k) for k in ('input_tokens','output_tokens','cache_hit_tokens','cache_miss_tokens','saved_tokens')]
 rows=[dict(r) for r in session.execute(select(usage.c.stage,usage.c.source,usage.c.status,*columns).where(*conditions).group_by(usage.c.stage,usage.c.source,usage.c.status)).mappings()]
 return {'since':since.isoformat(),'rows':rows,'note':'Учитываются запросы после установки учёта. Денежная стоимость не рассчитывается; saved_tokens — объём повторно использованного локального ответа.'}
