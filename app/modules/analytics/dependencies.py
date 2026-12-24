"""Explicit access to prompt configuration owned by the settings module."""
from dataclasses import dataclass
from typing import Callable, Mapping

@dataclass(frozen=True)
class AnalyticsDependencies:
    prompt_section: Callable
    prompt_meta: Mapping
