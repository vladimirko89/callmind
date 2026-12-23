"""Explicit domain interfaces and shared cache invalidation callbacks."""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class OperatorDependencies:
    sync_mango_operators: Callable
    telephony_provider: Callable
    default_analytics_period: Callable
    filtered_calls_query: Callable
    clear_api_cache: Callable
    clear_charts_cache: Callable
