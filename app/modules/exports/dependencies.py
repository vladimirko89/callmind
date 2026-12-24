"""Explicit inputs from call/report/conversion domains during their migration."""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class ExportQueries:
    filtered_calls_query: Callable
    default_analytics_period: Callable
    report_filtered_query: Callable
    today: Callable
    display_phone: Callable
    normalize_topic: Callable
    appeal_response: Callable
