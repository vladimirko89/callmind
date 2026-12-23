"""Explicit interfaces to domains that have not yet been extracted from main."""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class CallDependencies:
    normalize_criterion_details: Callable
    index_call: Callable
    download_telephony_recording: Callable
    telephony_provider: Callable
    enqueue_analysis: Callable
    quota_allows: Callable
    quota_block_message: Callable
    reserve_transcription_usage: Callable
    probe_audio_duration: Callable
    transcription_funds_error: type[Exception]
