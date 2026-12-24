from pathlib import Path
from sqlalchemy import text
from app.core.database import engine

with engine.connect() as conn:
    rows=conn.execute(text("SELECT id,audio_path FROM calls WHERE audio_path<>'' AND audio_size_bytes=0")).all()
updates=[]
for call_id,path in rows:
    try: size=Path(path).stat().st_size
    except OSError: size=0
    updates.append((call_id,size))
with engine.begin() as conn:
    for offset in range(0,len(updates),1000):
        chunk=updates[offset:offset+1000]; params={}; values=[]
        for idx,(call_id,size) in enumerate(chunk):
            values.append(f'(:id{idx},:size{idx})'); params[f'id{idx}']=call_id; params[f'size{idx}']=size
        conn.execute(text('UPDATE calls c SET audio_size_bytes=v.size FROM (VALUES '+','.join(values)+') AS v(id,size) WHERE c.id=v.id'),params)
print({'scanned':len(rows),'updated':sum(1 for _,size in updates if size>0)})
