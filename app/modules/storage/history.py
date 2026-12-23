"""Bound completed transport history while preserving business records."""
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.telephony.models import MangoWebhookEvent, TelephonyWebhookEvent

def purge_service_history(s:Session):
    """Bound internal transport history without touching calls or billing journals."""
    cutoff=datetime.utcnow()-timedelta(days=90)
    ids=s.scalars(select(MangoWebhookEvent.id).where(
        MangoWebhookEvent.status=='done',MangoWebhookEvent.received_at<cutoff
    ).order_by(MangoWebhookEvent.received_at,MangoWebhookEvent.id).limit(5000)).all()
    removed=len(ids)
    if ids:
        s.query(MangoWebhookEvent).filter(MangoWebhookEvent.id.in_(ids)).delete(synchronize_session=False)
    telephony_ids=s.scalars(select(TelephonyWebhookEvent.id).where(
        TelephonyWebhookEvent.status=='done',TelephonyWebhookEvent.received_at<cutoff
    ).order_by(TelephonyWebhookEvent.received_at,TelephonyWebhookEvent.id).limit(5000)).all()
    if telephony_ids:
        s.query(TelephonyWebhookEvent).filter(TelephonyWebhookEvent.id.in_(telephony_ids)).delete(synchronize_session=False)
    if ids or telephony_ids: s.commit()
    return removed+len(telephony_ids)

