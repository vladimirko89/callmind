from app.modules.knowledge_base import hygiene, focus, triage
from tests.test_knowledge_base import knowledge


def test_administrative_fields_are_removed_without_losing_rule():
    text = ('Дата последнего изменения документа: 12.02.2026\n'
            'ИНН: 7701234567; Лицензия № ЛО-77-12345\n'
            'Прием терапевта начинается в 9:00.')
    cleaned = ' '.join(hygiene.substantive_parts(text))
    assert '7701234567' not in cleaned and 'ЛО-77' not in cleaned and '12.02.2026' not in cleaned
    assert '9:00' in cleaned
    assert '12.02.2026' in ' '.join(hygiene.substantive_parts('Прием проводится 12.02.2026.'))
    assert not focus.assertions('ИНН: 7701234567; Лицензия № ЛО-77-12345')


def test_service_period_and_time_context():
    a = 'Услуга: Прием терапевта\nПериод действия: с 01.01.2026 по 31.12.2026'
    b = 'Прием терапевта\nПериод действия: с 01.01.2026 по 31.12.2026'
    assert hygiene.time_context_known(a, b)
    assert hygiene.incompatible('Прием кардиолога в 9:00', 'Прием терапевта в 9:30')
    assert hygiene.incompatible(a, 'Прием терапевта с 01.01.2027 по 31.12.2027')
    assert not hygiene.time_context_known('Прием начинается в 9:00', 'Прием начинается в 9:30')
    assert triage.classify('Прием терапевта начинается в 9:00.',
                           'Прием терапевта начинается в 9:30.')[0] == 'likely'


def test_rule_keys_group_reversed_sources_but_keep_values_and_conditions():
    a, b = 'Прием терапевта начинается в 9:00.', 'Прием терапевта начинается в 9:30.'
    key = hygiene.rule_key(a, b)
    assert key == hygiene.rule_key(b, a)
    assert key != hygiene.rule_key(a, b.replace('9:30', '10:30'))
    assert key != hygiene.rule_key(a, b, 'Для детей', 'Для детей')


def test_grouped_rules_keep_all_sources_and_only_queue_once(knowledge):
    from app.modules.knowledge_base import service
    from app.modules.knowledge_base.models import KnowledgeCandidate as Candidate
    from app.modules.identity.models import User
    from app.modules.settings.service import setset
    client, _, sessions = knowledge
    a, b = 'Возврат товара разрешен в течение 14 дней.', 'Возврат товара разрешен в течение 7 дней.'
    key = hygiene.rule_key(a, b)
    with sessions() as s:
        user = s.get(User, 1)
        ids = [service.create(s, user, str(i), text, 'text')['id'] for i, text in enumerate((a, b, b))]
        while service.process_one(s):
            pass
        for i in (1, 2):
            s.add(Candidate(fingerprint=str(i)*64, source_a=ids[0], revision_a=1,
                source_b=ids[i], revision_b=1, quote_a=a, quote_b=b, rule_key=key,
                triage_state='done', category='likely'))
        setset(s, 'knowledge_check_mode', 'cloud')
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
    grouped = client.get('/api/knowledge/conflicts/candidates?category=likely&grouped=true').json()
    assert len(grouped) == 1 and grouped[0]['members'] == 2
    details = client.get('/api/knowledge/conflicts/candidates?rule_key=' + key).json()
    assert len(details) == 2
    assert client.post('/api/knowledge/conflicts/candidates/confirm-remaining?category=likely').json()['queued'] == 1
