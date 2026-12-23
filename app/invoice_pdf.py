"""Compatibility imports; PDF generation and font state belong to billing."""
from app.modules.billing.invoice_pdf import (
    _font_candidates, _register_fonts, _plural, _triplet_words, _integer_words, amount_in_words, _money, _issue_date_text, _p, _customer_summary, _customer_details, build_invoice_pdf, DEFAULT_PROVIDER
)
