"""Notification list policy and deletion use cases."""
from fastapi import HTTPException

from app.core.values import msk_iso
from app.modules.identity.access import require_section
from .models import Notification
from .queries import NotificationQueries


class NotificationService:
    def __init__(self, *, apply_group_filter, queries: NotificationQueries | None = None):
        self.queries = queries or NotificationQueries(apply_group_filter=apply_group_filter)

    def list_notifications(self, *, s, u, group_id=0, page=0, page_size=10, trigger_id=0,
                           date_from='', date_to='', q='', operator=0, read=''):
        require_section(u, 'notifications')
        base = self.queries.filtered(s, u, group_id=group_id, trigger_id=trigger_id,
            date_from=date_from, date_to=date_to, q=q, operator=operator, read=read)
        total, call_count = self.queries.counts(s, base)
        if page > 0:
            page_size = max(1, min(page_size, 100))
            pages = max(1, (total + page_size - 1) // page_size)
            page = min(max(1, page), pages)
        else:
            pages = 1
        items = [{'id': n.id, 'trigger_id': n.trigger_id, 'title': n.title, 'body': n.body,
                  'call_id': n.call_id, 'created_at': msk_iso(n.created_at), 'read': n.read}
                 for n in self.queries.rows(s, base, page=page, page_size=page_size)]
        return {'items': items, 'page': page, 'page_size': page_size, 'total': total,
                'pages': pages, 'call_count': call_count} if page > 0 else items

    def delete_notification(self, *, s, nid):
        notification = s.get(Notification, nid)
        if not notification: raise HTTPException(404, 'Уведомление не найдено')
        s.delete(notification)
        s.commit()
        return {'ok': True}
