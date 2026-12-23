"""Bounded rebuild of daily aggregates; scheduling remains with storage maintenance."""
from datetime import datetime, timedelta
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.core.config import DATABASE_URL

def refresh_daily_call_stats(s:Session,days=None):
    """Rebuild small, bounded day slices; dashboards never need to regroup old transcripts."""
    if not DATABASE_URL.startswith('postgresql'): return 0
    days=days or [datetime.utcnow().date(),(datetime.utcnow()-timedelta(days=1)).date()]
    for day in days:
        s.execute(text('DELETE FROM daily_call_stats WHERE day=:day'),{'day':day})
        s.execute(text("""INSERT INTO daily_call_stats
          (day,operator_id,direction,topic,calls,duration,eligible,score_sum,target_calls,converted,upsell_offered,upsell_success,negative,no_speech)
          SELECT date(started_at),operator_id,direction,topic,count(*),coalesce(sum(duration),0),
            count(*) FILTER (WHERE quality_eligible),coalesce(sum(custom_score) FILTER (WHERE quality_eligible),0),
            count(*) FILTER (WHERE target),count(*) FILTER (WHERE direction='incoming' AND target AND conversion_success),
            count(*) FILTER (WHERE upsell_offered),count(*) FILTER (WHERE upsell_success),
            count(*) FILTER (WHERE emotion_score<0),count(*) FILTER (WHERE status='no_speech')
          FROM calls WHERE started_at>=:start AND started_at<:finish
          GROUP BY date(started_at),operator_id,direction,topic"""),{'day':day,'start':datetime.combine(day,datetime.min.time()),'finish':datetime.combine(day+timedelta(days=1),datetime.min.time())})
    s.commit(); return len(days)
