"""Webhook receipt queries; application operations own durable commits."""
from sqlalchemy import select, func
from .models import MangoWebhookEvent, TelephonyWebhookEvent


def mango_event_id(s,digest):
    return s.scalar(select(MangoWebhookEvent.id).where(MangoWebhookEvent.dedup_key==digest))


def rostelecom_event_id(s,digest):
    return s.scalar(select(TelephonyWebhookEvent.id).where(TelephonyWebhookEvent.dedup_key==digest))


def mango_status(s):
    last=s.scalar(select(func.max(MangoWebhookEvent.received_at)))
    counts=dict(s.execute(select(MangoWebhookEvent.status,func.count(MangoWebhookEvent.id)).group_by(MangoWebhookEvent.status)).all())
    return last,counts


def add_mango_event(s, **values):
    s.add(MangoWebhookEvent(**values))


def add_rostelecom_event(s, **values):
    s.add(TelephonyWebhookEvent(**values))
