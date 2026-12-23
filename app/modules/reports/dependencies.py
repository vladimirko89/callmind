"""Interfaces to the existing shared billing implementation."""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class ReportBillingDependencies:
    money: Callable
    decimal: Callable
    account: Callable
    today: Callable
    validate_idempotency: Callable
    validate_value: Callable
