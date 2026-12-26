"""Separate document administration from operational rules."""
import hashlib
import re
from datetime import date

DATE = r'(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4})'
IDENTIFIER = r'[A-ZА-ЯЁ0-9][A-ZА-ЯЁа-яё0-9./-]{3,}'
FIELDS = (
    re.compile(r'\b(?:дата\s+(?:последнего\s+)?(?:изменения|обновления|редактирования)|'
               r'последнее\s+обновление|последнее\s+изменение|last\s+modified)'
               r'(?:\s+(?:документа|файла|записи))?\s*[:=—-]?\s*'
               + DATE + r'(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?', re.I),
    re.compile(r'\b(?:ИНН|КПП|ОГРН|БИК)(?:\s+организации)?\s*[:=№#—-]?\s*\d{6,15}\b', re.I),
    re.compile(r'\b(?:номер\s+лицензии|№\s*лицензии|лицензия\s*(?:№|номер|#))\s*[:=№#—-]?\s*'
               + IDENTIFIER, re.I),
    re.compile(r'\bлицензия\s+(?=[a-zа-яё0-9./-]*\d)' + IDENTIFIER, re.I),
)


def substantive_parts(text):
    """Return exact source spans outside explicitly labelled administrative fields."""
    spans = sorted((m.start(), m.end()) for pattern in FIELDS for m in pattern.finditer(text))
    if not spans:
        return [text]
    parts, cursor = [], 0
    for start, end in spans:
        if start > cursor:
            parts.append(text[cursor:start].strip(' \t\r\n,;:.—-'))
        cursor = max(cursor, end)
    if cursor < len(text):
        parts.append(text[cursor:].strip(' \t\r\n,;:.—-'))
    return [p for p in parts if p and re.search(r'[a-zа-яё]{3,}', p, re.I)]


def parse_date(value):
    try:
        if '-' in value:
            return date.fromisoformat(value)
        day, month, year = re.split(r'[./]', value)
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def period(text):
    match = re.search(r'\bс\s+(' + DATE + r')\s+(?:по|до)\s+(' + DATE + r')', text, re.I)
    if not match:
        return None
    start, end = parse_date(match[1]), parse_date(match[2])
    return (start, end) if start and end and start <= end else None


def disjoint_periods(a, b):
    x, y = period(a), period(b)
    return bool(x and y and (x[1] < y[0] or y[1] < x[0]))


def service_name(text):
    match = re.search(r'(?:услуга|процедура)\s*[«"“]([^»"”]{3,80})[»"”]', text, re.I)
    if not match:
        match = re.search(r'(?:^|\n)(?:услуга|процедура)\s*:\s*([^\n.;]{3,80})', text, re.I)
    if not match:
        match = re.search(r'\bпри[её]м\s+(?:врача\s+)?([а-яё-]+)', text, re.I)
        if match and (match[1].casefold() in ('по', 'с', 'в', 'для') or
                      match[1].casefold().startswith(('начина', 'заканч', 'провод', 'осуществ', 'будет'))):
            return None
    if not match:
        return None
    from .focus import rule_tokens
    name = re.sub(r'^(?:при[её]м|консультация)\s+(?:врача\s+)?', '', match[1], flags=re.I)
    return rule_tokens(name)


def incompatible(a, b):
    from .focus import CONDITIONS
    x, y = service_name(a), service_name(b)
    if disjoint_periods(a, b) or (x and y and x != y):
        return True
    for alternatives in CONDITIONS:
        left = {i for i, pattern in enumerate(alternatives) if re.search(pattern, a, re.I)}
        right = {i for i, pattern in enumerate(alternatives) if re.search(pattern, b, re.I)}
        if left and right and not left & right:
            return True
    return False


def time_context_known(a, b):
    return bool(service_name(a) and service_name(a) == service_name(b)
                and period(a) and period(b) and not incompatible(a, b))


def context_for(body, quote, near=0):
    """Keep explicit nearby service/period headings as separate evidence context."""
    pos = body.find(quote, max(0, near - 500)) if near else body.find(quote)
    if pos < 0:
        pos = body.find(quote)
    if pos < 0:
        return ''
    preceding = body[max(0, pos - 400):pos]
    lines = [line.strip() for line in preceding.splitlines() if line.strip()]
    found = []
    for line in reversed(lines[-4:]):
        if len(line) > 160:
            continue
        if not re.search(r'[.!?;]$', line) and re.search(
                r'^(?:услуга|процедура|при[её]м|период\s+действия|срок\s+действия)\b', line, re.I):
            found.append(line)
    return '\n'.join(reversed(found[:2]))


def rule_key(a, b, context_a='', context_b=''):
    # Keep word order, numbers, negation, conditions and dates in the signature.
    # Normalise spelling and a small set of common inflections only.
    from .focus import rule_tokens
    pair = sorted((rule_tokens(context_a + '\n' + a), rule_tokens(context_b + '\n' + b)))
    return hashlib.sha256(repr(pair).encode('utf-8')).hexdigest()
