"""Shared calendar-month arithmetic."""
import calendar
from datetime import date

def _shift_calendar_months(value:date,months:int):
    index=value.year*12+(value.month-1)+months
    year,month=divmod(index,12); month+=1
    return date(year,month,min(value.day,calendar.monthrange(year,month)[1]))
