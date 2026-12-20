from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable

import xlsxwriter


CALL_COLUMNS = [
    ('id', 'ID', 10),
    ('link', 'Ссылка', 16),
    ('started_at', 'Дата и время', 19),
    ('direction', 'Направление', 14),
    ('phone', 'Телефон', 18),
    ('operator', 'Оператор', 28),
    ('duration', 'Длительность, сек', 17),
    ('topic', 'Тема', 28),
    ('status', 'Статус', 20),
    ('score', 'Оценка', 11),
    ('target', 'Целевой', 12),
    ('non_target_reason', 'Причина нецелевого', 30),
    ('conversion', 'Конверсия', 13),
    ('emotion', 'Эмоциональность', 18),
    ('upsell_offered', 'Предложена допродажа', 22),
    ('upsell_success', 'Успешная допродажа', 21),
    ('sale_amount', 'Сумма продажи', 17),
    ('report_reason', 'Причина попадания в отчёт', 38),
]


def _safe_text(value):
    value = '' if value is None else str(value)
    if value[:1] in ('=', '+', '-', '@'):
        value = "'" + value
    return value


def _write_value(ws, row, col, value, formats, key=''):
    if value is None or value == '':
        ws.write_blank(row, col, None, formats['body'])
    elif isinstance(value, bool):
        ws.write_string(row, col, 'Да' if value else 'Нет', formats['body'])
    elif isinstance(value, datetime):
        ws.write_datetime(row, col, value, formats['datetime'])
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        fmt = formats['money'] if key == 'sale_amount' else formats['number']
        ws.write_number(row, col, value, fmt)
    else:
        ws.write_string(row, col, _safe_text(value), formats['body'])


def _sheet_title(workbook, ws, title, subtitle, formats, last_col=6):
    ws.set_row(0, 28)
    ws.merge_range(0, 0, 0, last_col, title, formats['title'])
    ws.merge_range(1, 0, 1, last_col, subtitle, formats['subtitle'])


def build_export_workbook(
    path: Path,
    *,
    title: str,
    subtitle: str,
    filters: list[str],
    metrics: list[tuple[str, object]],
    call_rows: Iterable[dict],
    operator_rows: Iterable[dict] | None = None,
    report_rows: Iterable[dict] | None = None,
    criteria_rows: Iterable[dict] | None = None,
    appeal_rows: Iterable[dict] | None = None,
    appeal_operator_rows: Iterable[dict] | None = None,
):
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = xlsxwriter.Workbook(str(path), {'constant_memory': True})
    workbook.set_properties({'title': title, 'company': 'CallMind', 'comments': 'Без транскриптов, пересказов и аудиозаписей'})
    formats = {
        'title': workbook.add_format({'bold': True, 'font_size': 18, 'font_color': '#312E81', 'bg_color': '#EEF2FF', 'align': 'left', 'valign': 'vcenter'}),
        'subtitle': workbook.add_format({'font_size': 10, 'font_color': '#64748B', 'bg_color': '#F8FAFC', 'align': 'left', 'valign': 'vcenter'}),
        'section': workbook.add_format({'bold': True, 'font_size': 12, 'font_color': '#312E81', 'bottom': 2, 'bottom_color': '#A5B4FC'}),
        'label': workbook.add_format({'bold': True, 'font_color': '#475569', 'bg_color': '#F8FAFC', 'border': 1, 'border_color': '#E2E8F0'}),
        'metric': workbook.add_format({'bold': True, 'font_size': 13, 'font_color': '#111827', 'border': 1, 'border_color': '#E2E8F0', 'num_format': '#,##0.00'}),
        'header': workbook.add_format({'bold': True, 'font_color': '#FFFFFF', 'bg_color': '#4F46E5', 'border': 1, 'border_color': '#4338CA', 'text_wrap': True, 'valign': 'vcenter'}),
        'body': workbook.add_format({'font_color': '#1F2937', 'border': 1, 'border_color': '#E5E7EB', 'valign': 'top'}),
        'number': workbook.add_format({'border': 1, 'border_color': '#E5E7EB', 'num_format': '#,##0.00', 'valign': 'top'}),
        'money': workbook.add_format({'border': 1, 'border_color': '#E5E7EB', 'num_format': '#,##0.00 [$₽-ru-RU]', 'valign': 'top'}),
        'datetime': workbook.add_format({'border': 1, 'border_color': '#E5E7EB', 'num_format': 'dd.mm.yyyy hh:mm:ss', 'valign': 'top'}),
        'link': workbook.add_format({'font_color': '#2563EB', 'underline': True, 'border': 1, 'border_color': '#E5E7EB'}),
        'note': workbook.add_format({'font_color': '#64748B', 'italic': True, 'text_wrap': True}),
    }

    summary = workbook.add_worksheet('Сводка')
    summary.hide_gridlines(2)
    summary.set_column(0, 0, 31)
    summary.set_column(1, 1, 22)
    summary.set_column(2, 6, 14)
    _sheet_title(workbook, summary, title, subtitle, formats)
    row = 3
    summary.write(row, 0, 'Общие показатели', formats['section'])
    row += 1
    for label, value in metrics:
        summary.write(row, 0, label, formats['label'])
        _write_value(summary, row, 1, value, formats)
        row += 1
    row += 1
    summary.write(row, 0, 'Применённые фильтры', formats['section'])
    row += 1
    for item in filters or ['Без дополнительных фильтров']:
        summary.merge_range(row, 0, row, 6, _safe_text(item), formats['note'])
        row += 1
    row += 1
    summary.merge_range(row, 0, row, 6, 'В файл намеренно не включены транскрипты, краткие пересказы и аудиозаписи.', formats['note'])
    summary.freeze_panes(3, 0)

    calls = workbook.add_worksheet('Звонки')
    calls.freeze_panes(1, 0)
    calls.hide_gridlines(2)
    visible_columns = [c for c in CALL_COLUMNS if c[0] != 'report_reason' or 'отчёт' in subtitle.lower()]
    calls.set_row(0, 34)
    for col, (_, label, width) in enumerate(visible_columns):
        calls.write(0, col, label, formats['header'])
        calls.set_column(col, col, width)
    row_count = 0
    for row_count, item in enumerate(call_rows, start=1):
        for col, (key, _, _) in enumerate(visible_columns):
            if key == 'link':
                url = item.get('link') or ''
                if url:
                    calls.write_url(row_count, col, url, formats['link'], 'Открыть звонок')
                else:
                    calls.write_blank(row_count, col, None, formats['body'])
            else:
                _write_value(calls, row_count, col, item.get(key), formats, key)
    last_row = max(row_count, 1)
    calls.autofilter(0, 0, last_row, len(visible_columns) - 1)

    if operator_rows is not None:
        ws = workbook.add_worksheet('Операторы')
        headers = ['Оператор', 'Принято звонков', 'Целевых', 'Конверсий', 'Конверсия звонков, %', 'Предложена допродажа', 'Успешная допродажа', 'Сумма продаж']
        widths = [30, 18, 14, 14, 16, 23, 22, 18]
        for col, (label, width) in enumerate(zip(headers, widths)):
            ws.write(0, col, label, formats['header']); ws.set_column(col, col, width)
        ws.freeze_panes(1, 0); ws.hide_gridlines(2)
        last = 0
        keys = ['operator', 'total_calls', 'target_calls', 'converted_calls', 'conversion_rate', 'upsell_offered', 'upsell_success', 'sale_amount']
        for last, item in enumerate(operator_rows, start=1):
            for col, key in enumerate(keys): _write_value(ws, last, col, item.get(key), formats, key)
        ws.autofilter(0, 0, max(last, 1), len(headers) - 1)

    if report_rows is not None:
        ws = workbook.add_worksheet('Пользовательские отчёты')
        headers = ['Отчёт', 'Описание', 'Звонков', 'Доля выборки, %']
        for col, (label, width) in enumerate(zip(headers, [30, 55, 14, 18])):
            ws.write(0, col, label, formats['header']); ws.set_column(col, col, width)
        ws.freeze_panes(1, 0); ws.hide_gridlines(2)
        last = 0
        for last, item in enumerate(report_rows, start=1):
            for col, key in enumerate(['name', 'description', 'count', 'pct']): _write_value(ws, last, col, item.get(key), formats, key)
        ws.autofilter(0, 0, max(last, 1), len(headers) - 1)

    for sheet_name, data, columns in [
        ('Обращения', appeal_rows, [('source_call_id','Первый звонок'),('started_at','Начало (UTC)'),('direction','Направление'),
            ('source_operator','Начал'),('call_ids','Звонки'),('status','Результат'),('closing_call_id','Завершающий звонок'),('closing_operator','Завершил')]),
        ('Обращения по сотрудникам', appeal_operator_rows, [('operator','Сотрудник'),('total_appeals','Начал обращений'),
            ('pending_appeals','В работе'),('converted_appeals','Успешных из начатых'),('closed_appeals','Завершённых из начатых'),
            ('appeal_conversion_rate','Конверсия начатых, %'),('closed_by_operator','Лично завершил успешно')]),
    ]:
        if data is None: continue
        ws=workbook.add_worksheet(sheet_name); ws.freeze_panes(1,0); ws.hide_gridlines(2)
        for col, (_, label) in enumerate(columns):
            ws.write(0,col,label,formats['header']); ws.set_column(col,col,25)
        last=0
        for last,item in enumerate(data,1):
            for col,(key,_) in enumerate(columns):
                value=item.get(key)
                if key=='call_ids': value=', '.join(str(x) for x in value)
                if key=='status': value={'converted':'Оформлено','pending':'В работе','awaiting_analysis':'Ожидает анализа','not_converted':'Конверсия не зафиксирована','context_missing':'Недостаточно контекста'}.get(value,value)
                if key=='direction': value={'incoming':'Входящее','outgoing':'Исходящее'}.get(value,value)
                _write_value(ws,last,col,value,formats,key)
        ws.autofilter(0,0,max(last,1),len(columns)-1)

    if criteria_rows is not None:
        ws = workbook.add_worksheet('Критерии')
        headers = ['ID звонка', 'Дата и время', 'Оператор', 'Критерий', 'Оценка', 'Максимум', 'Выполнен']
        for col, (label, width) in enumerate(zip(headers, [12, 19, 28, 35, 12, 12, 13])):
            ws.write(0, col, label, formats['header']); ws.set_column(col, col, width)
        ws.freeze_panes(1, 0); ws.hide_gridlines(2)
        last = 0
        for last, item in enumerate(criteria_rows, start=1):
            for col, key in enumerate(['call_id', 'started_at', 'operator', 'criterion', 'score', 'max_score', 'passed']): _write_value(ws, last, col, item.get(key), formats, key)
        ws.autofilter(0, 0, max(last, 1), len(headers) - 1)

    workbook.close()
