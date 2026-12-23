"""Existing opt-in demo transcript and deterministic analysis fallback."""
import re

def demo_transcript(): return 'Оператор: Добрый день! Компания Альфа, Анна. Чем могу помочь?\nКлиент: Здравствуйте. Я уже третий день жду обратного звонка по доставке. Мне никто не перезвонил.\nОператор: Понимаю вас. Уточню номер заказа.\nКлиент: 45821.\nОператор: Вижу заказ. Я передам информацию менеджеру.\nКлиент: И когда мне перезвонят?\nОператор: Точное время сказать не могу, ожидайте.\nКлиент: Хорошо, буду ждать.'

def demo_segments(): return [
 {'start':0,'end':4,'speaker':'Оператор','text':'Добрый день! Компания Альфа, Анна. Чем могу помочь?'},
 {'start':4,'end':11,'speaker':'Клиент','text':'Здравствуйте. Я уже третий день жду обратного звонка по доставке. Мне никто не перезвонил.'},
 {'start':11,'end':15,'speaker':'Оператор','text':'Понимаю вас. Уточню номер заказа.'},
 {'start':15,'end':17,'speaker':'Клиент','text':'45821.'},
 {'start':17,'end':22,'speaker':'Оператор','text':'Вижу заказ. Я передам информацию менеджеру.'},
 {'start':22,'end':25,'speaker':'Клиент','text':'И когда мне перезвонят?'},
 {'start':25,'end':31,'speaker':'Оператор','text':'Точное время сказать не могу, ожидайте.'},
 {'start':31,'end':34,'speaker':'Клиент','text':'Хорошо, буду ждать.'}]

def fallback_analysis(transcript,criteria):
    low=(transcript or '').lower()
    complained=any(x in low for x in ['жал','никто не','плох','недоволен'])
    waiting=any(x in low for x in ['я перезвоню','мы перезвоним','вам перезвонят','свяжемся с вами','свяжусь с вами','наберу вас','наберём вас'])
    clean=(transcript or '').strip()
    words=re.findall(r'[0-9A-Za-zА-Яа-яЁё]+',clean)
    explicit_quality_issue=any(x in low for x in ['не слышно','плохо слышно','вас не слышно','я вас не слышу','связь прерывается','пропадаете','обрыв связи','[неразборчиво]','(неразборчиво)'])
    # Короткий разговор сам по себе НЕ является фрагментарным.
    fragmented=(len(words)<6) or explicit_quality_issue
    non_target_reason='разговор технически неполноценен / транскрипт фрагментарен' if fragmented else ''
    details=[{'criterion':c.name,'score':7-i%2,'comment':'Критерий выполнен частично.'} for i,c in enumerate(criteria)]
    return {'summary':'Краткая фактическая суть разговора без предположений.','key_facts':'Ключевые факты извлечены из доступного транскрипта.','risks':'Недостаточно данных для подробной оценки.' if fragmented else '', 'next_step':'Перезвонить клиенту.' if waiting else '', 'topic':'Другое','sentiment':'negative' if complained else 'neutral','emotion':{'score':-2 if complained else 0,'label':'negative' if complained else 'neutral','note':'Оценка по доступному тексту.'},'conversion':{'success':False,'upsell_offered':False,'upsell_success':False,'upsell_initiator':'none','upsell_note':'Допродажа не подтверждена.','upsell_evidence':'','sale_amount':0,'note':'Нет подтверждённых данных о конверсии.'},'target':{'is_target':False,'reason':non_target_reason or 'Нет подтверждения нового коммерческого интереса.','complete_conversation':not fragmented},'callback':{'needed':False,'responsible_party':'none','kind':'none','explicit_commitment':False,'confidence':0,'evidence':'','reason':'Без ИИ безопасно подтвердить персональное обязательство перезвонить невозможно.'},'laarc':{'listen':8,'acknowledge':8,'assess':6,'respond':6,'confirm':3,'comment':'Демо-оценка.'},'custom_score':0 if fragmented else (sum(d['score'] for d in details)/len(details) if details else 0),'custom_details':details,'flags':{'waiting':waiting,'complaint':complained},'search_tags':[]}
