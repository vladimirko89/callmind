from app.modules.knowledge_base import focus, triage


def test_extracts_comparable_assertions_from_broad_context():
    a = ('Компания работает ежедневно. Возврат товара разрешен в течение 14 дней. '
         'Сотрудник регистрирует заявление покупателя.')
    b = ('Отдел принимает документы по понедельникам. Возврат товара разрешен в течение 7 дней. '
         'Архив хранится в отдельном помещении.')
    pairs = focus.focused_pairs(a, b)
    assert pairs[0] == ('Возврат товара разрешен в течение 14 дней.',
                        'Возврат товара разрешен в течение 7 дней.', True)
    assert triage.classify(*pairs[0][:2])[0] == 'likely'


def test_different_conditions_and_subjects_are_not_prioritized():
    assert not focus.affinity('Возврат товара разрешен для детей.',
                              'Возврат товара разрешен для взрослых.')[1]
    assert not focus.affinity('Оплата наличными принимается в кассе.',
                              'Оплата безналичными принимается через банк.')[1]
    assert not focus.focused_pairs('Сотрудник проверяет документы пациента.',
                                   'Архив хранится в отдельном помещении.')[0][2]


def test_short_numeric_assertions_and_paraphrase():
    assert focus.affinity('Манго стоит 140 рублей.', 'Манго стоит 190 рублей.')[1]
    assert focus.affinity('Возврат товара допускается в течение 14 дней.',
                          'Покупатель может вернуть товар за 14 дней.')[1]
    assert triage.classify('Возврат товара разрешен для покупателя.',
                           'Возврат товара запрещен для покупателя.')[0] == 'likely'
