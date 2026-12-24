"""Six existing payment/invoice routes with canonical auth and sessions."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import admin, manager
from . import ledger, invoices
from .http import invoice_response

def create_router():
    router = APIRouter()

    @router.get('/api/billing/history')
    def billing_history(page:int=1,page_size:int=25,date_from:str='',date_to:str='',u=Depends(manager),s:Session=Depends(db)):
        return ledger.billing_history(page=page, page_size=page_size, date_from=date_from, date_to=date_to, u=u, s=s)

    @router.post('/api/billing/credit')
    def billing_credit(p:dict,u=Depends(admin),s:Session=Depends(db)):
        return ledger.billing_credit(p=p, u=u, s=s)

    @router.post('/api/billing/debit')
    def billing_debit(p:dict,u=Depends(admin),s:Session=Depends(db)):
        return ledger.billing_debit(p=p, u=u, s=s)

    @router.post('/api/billing/history/reverse')
    def billing_history_reverse(p:dict,u=Depends(admin),s:Session=Depends(db)):
        return ledger.billing_history_reverse(p=p, u=u, s=s)

    @router.post('/api/billing/invoices')
    def billing_invoice_create(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return invoices.billing_invoice_create(p=p, u=u, s=s)

    @router.get('/api/billing/invoices/{invoice_id}/pdf')
    def billing_invoice_pdf(invoice_id:int,u=Depends(manager),s:Session=Depends(db)):
        return invoice_response(*invoices.invoice_document(invoice_id=invoice_id, u=u, s=s))

    return router
