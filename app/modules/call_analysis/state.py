"""Shared in-process slots and active-job bookkeeping."""
import asyncio
import os

class AnalysisState:
    def __init__(self, *, concurrency=None):
        if concurrency is None:
            concurrency = int(os.getenv('ANALYSIS_CONCURRENCY','2'))
        self.lock = asyncio.Semaphore(max(1,min(concurrency,2)))
        self.active_jobs = set()
        self.tasks = {}
