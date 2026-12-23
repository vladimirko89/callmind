"""Explicit startup callbacks and the existing export worker adapter."""
from dataclasses import dataclass
from typing import Callable
from app.modules.exports.worker import run_export_worker


@dataclass
class StartupWorkers:
    _start_poll: Callable
    sync_mango_operators: Callable
    _backfill_existing_reports_once: Callable
    _analysis_worker: Callable
    _legacy_reanalysis_feeder: Callable
    _report_classification_worker: Callable
    _historical_report_worker: Callable
    _research_report_worker: Callable
    _operator_profile_worker: Callable
    _microphone_worker: Callable
    _microphone_conversation_worker: Callable
    _mango_webhook_worker: Callable
    _rostelecom_webhook_worker: Callable
    _storage_maintenance_worker: Callable
    _export_worker: Callable


async def _export_worker(exports_service):
    await run_export_worker(exports_service)

