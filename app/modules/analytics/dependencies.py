"""Prompt configuration remains owned by the call analysis pipeline."""
from dataclasses import dataclass
from typing import Callable, Mapping

@dataclass(frozen=True)
class AnalyticsDependencies:
    prompt_section: Callable
    prompt_meta: Mapping
