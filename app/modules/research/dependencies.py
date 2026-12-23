"""Explicit interfaces to shared billing arithmetic and validation."""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class ResearchBillingDependencies:
    money: Callable
    decimal: Callable
    today: Callable
    validate_value: Callable
