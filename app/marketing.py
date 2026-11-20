"""Public website and persistent, administrator-only enquiries."""
import hashlib
import hmac
import re
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import DateTime, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column


class EnquiryInput(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    contact: str = Field(min_length=5, max_length=180)
    company: str = Field(default='', max_length=180)
    message: str = Field(min_length=10, max_length=4000)
    plan: str = Field(default='discuss', pattern='^(cloud|local|discuss)$')
    consent: StrictBool
    website: str = Field(default='', max_length=200)


class EnquiryUpdate(BaseModel):
    status: str = Field(pattern='^(new|in_progress|done)$')
    note: str = Field(default='', max_length=4000)


def register_marketing(app, Base, engine, db, admin, templates, secret):
    class WebsiteEnquiry(Base):
        __tablename__ = 'website_enquiries'
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
        name: Mapped[str] = mapped_column(String(120))
        contact: Mapped[str] = mapped_column(String(180))
        company: Mapped[str] = mapped_column(String(180), default='')
        message: Mapped[str] = mapped_column(Text)
        plan: Mapped[str] = mapped_column(String(20))
        status: Mapped[str] = mapped_column(String(20), default='new', index=True)
        note: Mapped[str] = mapped_column(Text, default='')
        consent_version: Mapped[str] = mapped_column(String(30), default='2026-09-27')
        ip_hash: Mapped[str] = mapped_column(String(64), index=True)

    WebsiteEnquiry.__table__.create(engine, checkfirst=True)

    @app.get('/website', response_class=HTMLResponse, include_in_schema=False)
    def website(request: Request):
        return templates.TemplateResponse('marketing.html', {'request': request})

    @app.get('/privacy', response_class=HTMLResponse, include_in_schema=False)
    def privacy(request: Request):
        return templates.TemplateResponse('marketing-privacy.html', {'request': request})

    @app.get('/robots.txt', response_class=PlainTextResponse, include_in_schema=False)
    def robots():
        return 'User-agent: *\nAllow: /\nDisallow: /app/\nDisallow: /api/\nSitemap: https://callmind.ru/sitemap.xml\n'

    @app.get('/sitemap.xml', include_in_schema=False)
    def sitemap():
        return PlainTextResponse('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://callmind.ru/</loc></url></urlset>', media_type='application/xml')

    @app.post('/api/website/enquiries', status_code=201)
    def submit_enquiry(payload: EnquiryInput, request: Request, s=Depends(db)):
        if payload.website:
            raise HTTPException(422, 'Не удалось отправить заявку')
        if not payload.consent:
            raise HTTPException(422, 'Подтвердите согласие на обработку данных для ответа на заявку')
        name, contact, message = payload.name.strip(), payload.contact.strip(), payload.message.strip()
        email_ok = re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', contact)
        phone_ok = re.fullmatch(r'[+\d()\s-]+', contact) and 10 <= len(re.sub(r'\D', '', contact)) <= 15
        if len(name) < 2 or len(message) < 10 or not (email_ok or phone_ok):
            raise HTTPException(422, 'Укажите имя, телефон или e-mail и описание задачи (от 10 символов)')
        # Nginx overwrites X-Real-IP; the upstream is bound to 127.0.0.1 only.
        ip = request.headers.get('x-real-ip') or (request.client.host if request.client else 'unknown')
        ip_hash = hmac.new(secret.encode(), ip.encode(), hashlib.sha256).hexdigest()
        recent = s.scalar(select(func.count()).select_from(WebsiteEnquiry).where(
            WebsiteEnquiry.ip_hash == ip_hash,
            WebsiteEnquiry.created_at > datetime.utcnow() - timedelta(hours=1)))
        if recent >= 5:
            raise HTTPException(429, 'Слишком много заявок. Попробуйте через час')
        row = WebsiteEnquiry(name=name, contact=contact, company=payload.company.strip(),
                             message=message, plan=payload.plan, ip_hash=ip_hash)
        s.add(row)
        s.commit()
        return {'ok': True}

    @app.get('/api/website/enquiries')
    def list_enquiries(page: int = 1, status: str = '', u=Depends(admin), s=Depends(db)):
        if page < 1 or status not in ('', 'new', 'in_progress', 'done'):
            raise HTTPException(422, 'Некорректный фильтр')
        query = select(WebsiteEnquiry)
        if status:
            query = query.where(WebsiteEnquiry.status == status)
        total = s.scalar(select(func.count()).select_from(query.subquery()))
        rows = s.scalars(query.order_by(WebsiteEnquiry.created_at.desc(), WebsiteEnquiry.id.desc()).offset((page-1)*25).limit(25)).all()
        return {'total': total, 'page': page, 'pages': max(1, (total+24)//25), 'items': [
            {k: (getattr(row, k).isoformat()+'Z' if k == 'created_at' else getattr(row, k))
             for k in ('id', 'created_at', 'name', 'contact', 'company', 'message', 'plan', 'status', 'note')}
            for row in rows]}

    @app.patch('/api/website/enquiries/{enquiry_id}')
    def update_enquiry(enquiry_id: int, payload: EnquiryUpdate, u=Depends(admin), s=Depends(db)):
        row = s.get(WebsiteEnquiry, enquiry_id)
        if not row:
            raise HTTPException(404, 'Заявка не найдена')
        row.status, row.note = payload.status, payload.note.strip()
        s.commit()
        return {'ok': True}

    return WebsiteEnquiry
