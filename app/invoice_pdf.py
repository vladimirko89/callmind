import html
import os
import re
import threading
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


DEFAULT_PROVIDER = {
    'name': os.getenv('INVOICE_PROVIDER_NAME','Исполнитель'),
    'short_name': os.getenv('INVOICE_PROVIDER_SHORT_NAME','Исполнитель'),
    'inn': os.getenv('INVOICE_PROVIDER_INN',''),
    'kpp': os.getenv('INVOICE_PROVIDER_KPP',''),
    'ogrn': os.getenv('INVOICE_PROVIDER_OGRN',''),
    'legal_address': os.getenv('INVOICE_PROVIDER_LEGAL_ADDRESS',''),
    'settlement_account': os.getenv('INVOICE_PROVIDER_SETTLEMENT_ACCOUNT',''),
    'bank_name': os.getenv('INVOICE_PROVIDER_BANK_NAME',''),
    'correspondent_account': os.getenv('INVOICE_PROVIDER_CORRESPONDENT_ACCOUNT',''),
    'bik': os.getenv('INVOICE_PROVIDER_BIK',''),
}

_FONT_LOCK = threading.Lock()
_FONTS_READY = False


def _font_candidates(bold=False):
    filename = 'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
    windows = 'arialbd.ttf' if bold else 'arial.ttf'
    return [
        Path('/usr/share/fonts/truetype/dejavu') / filename,
        Path('/usr/share/fonts/truetype/dejavu') / filename,
        Path('/usr/local/share/fonts') / filename,
        Path('C:/Windows/Fonts') / windows,
    ]


def _register_fonts():
    global _FONTS_READY
    if _FONTS_READY:
        return
    with _FONT_LOCK:
        if _FONTS_READY:
            return
        regular = next((path for path in _font_candidates(False) if path.exists()), None)
        bold = next((path for path in _font_candidates(True) if path.exists()), None)
        if not regular or not bold:
            raise RuntimeError('Не найден шрифт с поддержкой кириллицы для формирования счёта')
        pdfmetrics.registerFont(TTFont('InvoiceSans', str(regular)))
        pdfmetrics.registerFont(TTFont('InvoiceSans-Bold', str(bold)))
        _FONTS_READY = True


def _plural(value, forms):
    value = abs(int(value)) % 100
    if 11 <= value <= 19:
        return forms[2]
    tail = value % 10
    if tail == 1:
        return forms[0]
    if 2 <= tail <= 4:
        return forms[1]
    return forms[2]


def _triplet_words(value, feminine=False):
    hundreds = ('', 'сто', 'двести', 'триста', 'четыреста', 'пятьсот', 'шестьсот', 'семьсот', 'восемьсот', 'девятьсот')
    tens = ('', '', 'двадцать', 'тридцать', 'сорок', 'пятьдесят', 'шестьдесят', 'семьдесят', 'восемьдесят', 'девяносто')
    teens = ('десять', 'одиннадцать', 'двенадцать', 'тринадцать', 'четырнадцать', 'пятнадцать', 'шестнадцать', 'семнадцать', 'восемнадцать', 'девятнадцать')
    ones = ('', 'одна' if feminine else 'один', 'две' if feminine else 'два', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять')
    result = []
    if value >= 100:
        result.append(hundreds[value // 100])
    rest = value % 100
    if 10 <= rest <= 19:
        result.append(teens[rest - 10])
    else:
        if rest >= 20:
            result.append(tens[rest // 10])
        if rest % 10:
            result.append(ones[rest % 10])
    return result


def _integer_words(value):
    value = int(value)
    if value == 0:
        return 'ноль'
    if value < 0 or value >= 1_000_000_000_000:
        raise ValueError('Сумма должна быть от 0 до 999 999 999 999 рублей')
    orders = (
        ('', ('', '', ''), False),
        ('тысяча', ('тысяча', 'тысячи', 'тысяч'), True),
        ('миллион', ('миллион', 'миллиона', 'миллионов'), False),
        ('миллиард', ('миллиард', 'миллиарда', 'миллиардов'), False),
    )
    chunks = []
    order = 0
    while value:
        chunk = value % 1000
        if chunk:
            _, forms, feminine = orders[order]
            words = _triplet_words(chunk, feminine)
            if order:
                words.append(_plural(chunk, forms))
            chunks.insert(0, ' '.join(words))
        value //= 1000
        order += 1
    return ' '.join(chunks)


def amount_in_words(amount):
    value = Decimal(str(amount)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    rubles = int(value)
    kopecks = int((value - Decimal(rubles)) * 100)
    words = _integer_words(rubles)
    result = f'{words} {_plural(rubles, ("рубль", "рубля", "рублей"))} {kopecks:02d} {_plural(kopecks, ("копейка", "копейки", "копеек"))}'
    return result[:1].upper() + result[1:]


def _money(amount):
    value = Decimal(str(amount)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    whole, fraction = f'{value:.2f}'.split('.')
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f'{" ".join(groups)},{fraction}'


def _issue_date_text(value):
    months = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря')
    return f'{value.day} {months[value.month - 1]} {value.year} г.'


def _p(value, style, markup=False):
    text = str(value or '') if markup else html.escape(str(value or ''))
    return Paragraph(text.replace('\n', '<br/>'), style)


def _customer_summary(customer):
    parts = [customer['legal_name'], f'ИНН {customer["inn"]}']
    if customer.get('kpp'):
        parts.append(f'КПП {customer["kpp"]}')
    parts.append(customer['legal_address'])
    return ', '.join(parts)


def _customer_details(customer):
    ogrn_label = 'ОГРНИП' if len(re.sub(r'\D', '', customer['ogrn'])) == 15 else 'ОГРН'
    parts = [
        f'Юр. адрес: {customer["legal_address"]}',
        f'{ogrn_label}: {customer["ogrn"]}',
        f'ИНН: {customer["inn"]}',
    ]
    if customer.get('kpp'):
        parts.append(f'КПП: {customer["kpp"]}')
    parts.extend([
        f'Расчётный счёт: {customer["settlement_account"]}',
        f'Корр. счёт: {customer["correspondent_account"]}',
        f'БИК: {customer["bik"]}',
        f'Банк: {customer["bank_name"]}',
    ])
    return '\n'.join(parts)


def build_invoice_pdf(number, amount, customer, issue_date=None, provider=None):
    _register_fonts()
    provider = {**DEFAULT_PROVIDER, **(provider or {})}
    issue_date = issue_date or date.today()
    amount = Decimal(str(amount)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise ValueError('Сумма счёта должна быть больше нуля')
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=13 * mm,
        rightMargin=13 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title=f'Счёт-договор №{number}',
        author=provider['name'],
    )
    styles = getSampleStyleSheet()
    normal = ParagraphStyle('InvoiceNormal', parent=styles['Normal'], fontName='InvoiceSans', fontSize=8.2, leading=10.5, textColor=colors.black)
    small = ParagraphStyle('InvoiceSmall', parent=normal, fontSize=7.2, leading=9)
    bold = ParagraphStyle('InvoiceBold', parent=normal, fontName='InvoiceSans-Bold')
    title = ParagraphStyle('InvoiceTitle', parent=bold, fontSize=13, leading=16, alignment=TA_CENTER, spaceAfter=5 * mm)
    right = ParagraphStyle('InvoiceRight', parent=normal, alignment=TA_RIGHT)
    story = []

    bank = Table([
        [
            _p(f'ИНН {provider["inn"]}', normal),
            _p(f'КПП {provider["kpp"] or "—"}', normal),
            _p('Сч. №', normal),
            _p(provider['settlement_account'], normal),
        ],
        [
            _p(f'Получатель<br/><b>{html.escape(provider["name"])}</b>', normal, True),
            '',
            '',
            '',
        ],
        [
            _p(f'Банк получателя<br/><b>{html.escape(provider["bank_name"])}</b>', normal, True),
            '',
            _p('БИК', normal),
            _p(provider['bik'], normal),
        ],
        [
            '',
            '',
            _p('Сч. №', normal),
            _p(provider['correspondent_account'], normal),
        ],
    ], colWidths=[48 * mm, 38 * mm, 18 * mm, 77 * mm])
    bank.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.65, colors.black),
        ('INNERGRID', (0, 0), (-1, -1), 0.45, colors.black),
        ('SPAN', (2, 0), (2, 1)),
        ('SPAN', (3, 0), (3, 1)),
        ('SPAN', (0, 1), (1, 1)),
        ('SPAN', (0, 2), (1, 3)),
        ('LINEABOVE', (0, 2), (-1, 2), 1.35, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('VALIGN', (2, 0), (3, 1), 'MIDDLE'),
        ('VALIGN', (0, 2), (1, 3), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4), ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 1), (1, 1), 4), ('BOTTOMPADDING', (0, 1), (1, 1), 5),
        ('TOPPADDING', (0, 2), (1, 3), 5), ('BOTTOMPADDING', (0, 2), (1, 3), 5),
    ]))
    story.extend([bank, Spacer(1, 4 * mm)])

    parties = Table([
        [_p('Исполнитель:', bold), _p(f'{provider["name"]}, ИНН {provider["inn"]}, {provider["legal_address"]}', normal)],
        [_p('Заказчик:', bold), _p(_customer_summary(customer), normal)],
    ], colWidths=[28 * mm, 153 * mm])
    parties.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, -1), 0.35, colors.HexColor('#777777')),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.extend([parties, Spacer(1, 4 * mm), _p(f'Счёт-договор №{number} от {_issue_date_text(issue_date)}', title)])

    terms = [
        '1. Предметом настоящего договора является оказание Исполнителем услуг Заказчику по предоставлению доступа к Системе речевого анализа.',
        '2. Договор вступает в силу с момента оплаты Заказчиком Счёта-договора и действует до исполнения сторонами своих обязательств.',
        '3. Оплата настоящего Счёта-договора означает согласие Заказчика на заключение договора.',
        '4. Любые споры, которые могут возникнуть между Исполнителем и Заказчиком в связи с настоящим Договором, подлежат рассмотрению по месту нахождения Исполнителя.',
        f'5. Счёт-договор №{number} от {_issue_date_text(issue_date)} является письменной формой договора на оказание услуг согласно статье 434 ГК РФ.',
    ]
    story.extend([_p('\n'.join(terms), small), Spacer(1, 3 * mm)])

    amount_text = _money(amount)
    items = Table([
        [_p('№', bold), _p('Товары (работы, услуги)', bold), _p('Кол-во', bold), _p('Ед. изм.', bold), _p('Цена', bold), _p('Сумма', bold)],
        [_p('1', normal), _p('Оказание услуг по предоставлению доступа к Системе речевого анализа', normal), _p('1', normal), _p('усл.', normal), _p(amount_text, right), _p(amount_text, right)],
    ], colWidths=[9 * mm, 94 * mm, 15 * mm, 18 * mm, 22 * mm, 23 * mm])
    items.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.45, colors.black),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f2f2f2')),
        ('ALIGN', (0, 0), (0, -1), 'CENTER'), ('ALIGN', (2, 0), (3, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(items)
    totals = Table([
        [_p('Итого:', bold), _p(amount_text, right)],
        [_p('Без налога (НДС)', normal), _p('-', right)],
    ], colWidths=[158 * mm, 23 * mm])
    totals.setStyle(TableStyle([
        ('LINEBELOW', (0, 0), (-1, -1), 0.35, colors.HexColor('#888888')),
        ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.extend([
        totals,
        Spacer(1, 3 * mm),
        _p(f'Всего наименований 1, на сумму {amount_text} руб.', bold),
        _p(f'{amount_in_words(amount)}. Без НДС.', bold),
        Spacer(1, 5 * mm),
    ])

    provider_details = '\n'.join([
        f'Юр. адрес: {provider["legal_address"]}',
        f'ОГРН/ОГРНИП: {provider["ogrn"]}',
        f'ИНН: {provider["inn"]}',
        f'КПП: {provider["kpp"] or "—"}',
        f'Расчётный счёт: {provider["settlement_account"]}',
        f'Корр. счёт: {provider["correspondent_account"]}',
        f'БИК: {provider["bik"]}',
        f'Банк: {provider["bank_name"]}',
    ])
    signatures = Table([
        [_p(f'Исполнитель:<br/><b>{html.escape(provider["name"])}</b>', normal, True), _p(f'Заказчик:<br/><b>{html.escape(customer["legal_name"])}</b>', normal, True)],
        [_p(provider_details, small), _p(_customer_details(customer), small)],
        [_p(f'{provider["short_name"]}\n\n_______________', normal), _p(f'{customer["director_name"]}\n\n_______________', normal)],
    ], colWidths=[90.5 * mm, 90.5 * mm])
    signatures.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEABOVE', (0, 0), (-1, 0), 0.6, colors.black),
        ('LEFTPADDING', (0, 0), (-1, -1), 4), ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(KeepTogether(signatures))
    document.build(story)
    return buffer.getvalue()
