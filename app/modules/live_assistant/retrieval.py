"""Local document chunking and lexical retrieval."""
import re

def chunks(value, limit=850, overlap=120):
    value = re.sub(r'\s+', ' ', value or '').strip()
    result = []
    start = 0
    while start < len(value):
        end = min(len(value), start + limit)
        if end < len(value):
            boundary = value.rfind(' ', start + limit // 2, end)
            if boundary > start:
                end = boundary
        result.append(value[start:end].strip())
        if end == len(value):
            break
        start = max(start + 1, end - overlap)
    return [part for part in result if part]

def retrieve(question, candidates, limit=4):
    """Local lexical retrieval: no knowledge-base text leaves the server until selected."""
    def tokenize(value):
        stop={'клиент','клиента','оператор','звонок','разговор','можно','нужно','этого','этот','будет','есть','когда','которые'}
        return {word[:5] if len(word)>5 else word for word in re.findall(r'[а-яёa-z0-9]{3,}',(value or '').lower()) if word not in stop}
    terms = tokenize(question)
    if not terms:
        return []
    ranked = []
    for candidate in candidates:
        words = tokenize(candidate['text'])
        score = len(terms & words) / max(1, len(terms))
        if score:
            ranked.append((score, candidate))
    ranked.sort(key=lambda row: row[0], reverse=True)
    return [candidate for _, candidate in ranked[:limit]]
