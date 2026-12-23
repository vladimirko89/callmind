"""Unchanged report limits, timings and classification rules."""
import os
from decimal import Decimal

REPORT_HISTORY_LIMIT=100
REPORTS_LIMIT_DEFAULT=5
REPORTS_LIMIT_MAX=1000
REPORTS_LIMIT_LOCK_ID=1129331
EXTRA_REPORT_PRICE_DEFAULT=Decimal('0.05')
REPORT_CLASSIFICATION_DELAY_SECONDS=max(0.5,min(float(os.getenv('REPORT_CLASSIFICATION_DELAY_SECONDS','2')),30.0))
HISTORICAL_REPORT_BATCH_SIZE=max(1,min(int(os.getenv('HISTORICAL_REPORT_BATCH_SIZE','10')),20))
HISTORICAL_REPORT_DELAY_SECONDS=max(1.0,min(float(os.getenv('HISTORICAL_REPORT_DELAY_SECONDS','3')),30.0))
HISTORICAL_REPORT_MAX_ATTEMPTS=max(3,min(int(os.getenv('HISTORICAL_REPORT_MAX_ATTEMPTS','8')),20))
HISTORICAL_REPORT_LEASE_SECONDS=max(300,min(int(os.getenv('HISTORICAL_REPORT_LEASE_SECONDS','900')),7200))
HISTORICAL_REPORT_REQUEST_MAX_CHARS=50000
HISTORICAL_REPORT_TRANSCRIPT_MAX_CHARS=12000
REPORT_MATCH_RULES="""Верни report_matches для КАЖДОГО отчёта: id, match (boolean), confidence (0..1), короткие reason, evidence_for и evidence_against. Проверяй полный разговор по смыслу, ролям, синонимам и контексту, а не по наличию слова. Отрицательное условие «не предложил X» истинно только когда предложение уместно и отсутствует. Предложение с отказом клиента опровергает такое условие. Кола, вода и сок считаются напитками. Прямой противоположный факт сильнее косвенных признаков; отсутствие слова или пустое поле не доказательство. При недостатке фактов match=false. Приводи короткую цитату/факт за и против; не выдумывай доказательства."""
