"""Existing numeric and text normalization for analysis results."""
import re

def parse_number(value, default=0.0):
    if value is None or isinstance(value,bool): return default
    if isinstance(value,(int,float)): return float(value)
    raw=str(value).strip().replace('\u00a0',' ').replace(',','.')
    match=re.search(r'-?\d[\d ]*(?:\.\d+)?',raw)
    if not match: return default
    try: return float(match.group(0).replace(' ',''))
    except ValueError: return default

def parse_money(value): return max(0.0,parse_number(value))

def _text(v):
    if v is None: return ''
    if isinstance(v, list): return '; '.join(str(x) for x in v)
    return str(v) if not isinstance(v, str) else v
