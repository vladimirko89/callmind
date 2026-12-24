"""Resolve existing result labels by stable criterion ID."""

def normalize_criterion_details(details, criteria):
    """Resolve omitted labels by stable ID, never by order or score."""
    by_id={str(c.id):c.name for c in criteria}
    result=[]
    for item in details if isinstance(details,list) else []:
        if not isinstance(item,dict): continue
        row=dict(item)
        label=str(row.get('criterion') or row.get('name') or '').strip()
        if not label or label.casefold() in ('критерий','criterion'):
            key=str(row.get('criterion_id') or row.get('id') or '')
            if key in by_id: row['criterion']=by_id[key]
        result.append(row)
    return result
