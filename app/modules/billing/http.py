"""HTTP representation of an already generated invoice document."""
from fastapi.responses import Response


def invoice_response(document,invoice_id):
    return Response(document,media_type='application/pdf',headers={
        'Content-Disposition':f'attachment; filename="invoice-{invoice_id}.pdf"','Cache-Control':'private, no-store'})
