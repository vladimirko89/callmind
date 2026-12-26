"""Extract short, comparable assertions before storing a retrieval result."""
import re

STOP = set('и в во на по к ко с со из за от до для при или а но о об это этот эта эти того '
           'что как если то не ни он она они их его ее её быть был будет должны должен должна '
           'может могут необходимо следует осуществляется производится является компания компании '
           'порядок правило правила согласно случае случаев указанный соответствующий '
           'день дня дней сутки суток час часа часов срок сроки сроков дата даты '
           'разрешен разрешена разрешается запрещен запрещена запрещается '
           'руб рублей рубля рубль цена цены стоимость процент процентов'.split())
ENDING = re.compile(r'(иями|ями|ами|ого|ему|ому|ыми|ими|иях|ах|ях|ов|ев|ей|ом|ем|ой|ый|ий|ая|яя|ое|ее|ые|ие|'
                    r'ую|юю|ых|их|ам|ям|ом|ем|а|я|ы|и|у|ю|е|о)$')
TOKEN = re.compile(r'[a-zа-яё]+', re.I)
SYNONYMS = ((re.compile(r'^возврат|^возвращ|^верну'), 'возврат'),
            (re.compile(r'^оплат|^платеж|^платёж'), 'оплат'))
CONDITIONS = (
    (r'\b(?:детск\w*|детей|детям|дети|ребен\w*)', r'\bвзросл\w*'),
    (r'\bфизическ\w*\s+лиц\w*', r'\bюридическ\w*\s+лиц\w*'),
    (r'\bналичн\w*', r'\bбезналичн\w*'),
    (r'\bрабоч\w*\s+дн\w*', r'\bкалендарн\w*\s+дн\w*'),
)


def terms(text):
    result = set()
    for word in TOKEN.findall(text.casefold().replace('ё', 'е')):
        if word in STOP or len(word) < 3:
            continue
        word = next((value for pattern, value in SYNONYMS if pattern.search(word)), word)
        stem = ENDING.sub('', word) if len(word) > 5 else word
        if len(stem) >= 3:
            result.add(stem)
    return result


def rule_tokens(text):
    # Preserve order, negation, values and dates when grouping rules.
    tokens = re.findall(r'\d{1,2}:\d{2}|\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4}|\w+',
                        text.casefold().replace('ё', 'е'))
    result = []
    for token in tokens:
        if re.fullmatch(r'\d{1,2}:\d{2}', token):
            token = token.zfill(5)
        elif token.isalpha():
            token = next((value for pattern, value in SYNONYMS if pattern.search(token)), token)
            if len(token) > 5:
                token = ENDING.sub('', token)
        result.append(token)
    return tuple(result)


def assertions(text):
    # Keep exact source wording and punctuation for evidence.
    from .hygiene import substantive_parts
    parts = [part for clean in substantive_parts(text)
             for part in re.split(r'(?<=[.!?;])\s+|\n+', clean.strip())]
    return [p.strip()[:700] for p in parts[:40] if len(TOKEN.findall(p)) >= 2]


def affinity(a, b, x=None, y=None):
    from .hygiene import incompatible
    if incompatible(a, b):
        return 0, False
    for alternatives in CONDITIONS:
        left = {i for i, pattern in enumerate(alternatives) if re.search(pattern, a, re.I)}
        right = {i for i, pattern in enumerate(alternatives) if re.search(pattern, b, re.I)}
        if left and right and not left & right:
            return 0, False
    x, y = terms(a) if x is None else x, terms(b) if y is None else y
    common = x & y
    ratio = len(common) / max(1, min(len(x), len(y)))
    shared = len(common) >= 2 and ratio >= .30
    if len(common) == 1 and len(next(iter(common))) >= 7 and ratio >= .45:
        shared = True
    if len(common) == 1 and len(next(iter(common))) >= 4 and re.search(r'\d', a) and re.search(r'\d', b) and ratio >= .5:
        shared = True
    return (ratio + min(len(common), 5) * .1 if shared else 0), shared


def focused_pairs(a, b, limit=2):
    left, right = assertions(a), assertions(b)
    if not left or not right:
        return []
    ranked = []
    left_terms = {x: terms(x) for x in left}
    right_terms = {y: terms(y) for y in right}
    for x in left:
        for y in right:
            score, shared = affinity(x, y, left_terms[x], right_terms[y])
            # A weak fallback stays available for manual review.
            lexical = len(left_terms[x] & right_terms[y]) if not shared else 0
            ranked.append((shared, score if shared else lexical, x, y))
    ranked.sort(key=lambda r: (r[0], r[1]), reverse=True)
    selected, used_left, used_right = [], set(), set()
    for shared, score, x, y in ranked:
        if selected and not shared:
            break
        if x in used_left or y in used_right:
            continue
        selected.append((x, y, shared))
        used_left.add(x)
        used_right.add(y)
        if len(selected) >= limit or not shared:
            break
    return selected
