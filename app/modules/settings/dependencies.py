"""Explicit billing and audio-storage operations used by system settings."""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class SettingsDependencies:
    transcription_quota: Callable
    audio_storage_status: Callable
    rotate_audio_cache: Callable
    billing_value: Callable
    billing_account: Callable
    decimal: Callable
    money: Callable
    msk_today: Callable
    package_total: Callable
    package_minute_price: Callable
    charge_fixed_payment_for_renewal: Callable
    next_renewal_date: Callable
