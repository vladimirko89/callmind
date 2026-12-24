"""Local candidate ranking and result snippets."""
from app.modules.calls.models import Call


def local_context_pool(candidates:list[Call],terms,concepts=None,limit:int=30):
    """Select a small, locally ranked pool before the external semantic check."""
    needles=list(dict.fromkeys(str(x).lower().strip() for x in [*(terms or []),*(concepts or [])] if len(str(x).strip())>=2))[:30]
    ranked=[]
    for position,call in enumerate(candidates):
        hay=' '.join([call.topic or '',call.summary or '',call.key_facts or '',call.risks or '',call.next_step or '',call.conversion_note or '',call.search_tags or '',call.transcript or '']).lower()
        score=sum(3 if needle in (call.search_tags or '').lower() else 1 for needle in needles if needle in hay)
        if score: ranked.append((score,-position,call))
    ranked.sort(key=lambda item:(item[0],item[1]),reverse=True)
    selected=[item[2] for item in ranked[:limit]]
    if len(selected)<limit:
        selected_ids={call.id for call in selected}
        selected.extend(call for call in candidates if call.id not in selected_ids and len(selected)<limit)
    return selected

def make_search_snippet(c:Call,terms):
    source=' '.join([c.transcript or '',c.summary or '',c.key_facts or '',c.risks or '',c.next_step or '',c.conversion_note or '']).strip()
    if not source: return ''
    low=source.lower(); positions=[]
    for t in terms:
        i=low.find(t.lower())
        if i>=0: positions.append((i,t))
    pos=min([x[0] for x in positions],default=0); start=max(0,pos-110); end=min(len(source),pos+340)
    return ('…' if start else '')+source[start:end]+('…' if end<len(source) else '')
