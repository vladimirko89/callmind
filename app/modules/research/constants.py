"""Existing research limits, batch sizes and retry timings."""
import os

RESEARCH_BATCH_SIZE=max(1,min(int(os.getenv('RESEARCH_BATCH_SIZE','8')),15))
RESEARCH_DELAY_SECONDS=max(1.0,min(float(os.getenv('RESEARCH_DELAY_SECONDS','3')),30.0))
RESEARCH_MAX_ATTEMPTS=max(3,min(int(os.getenv('RESEARCH_MAX_ATTEMPTS','6')),12))
RESEARCH_LEASE_SECONDS=max(300,min(int(os.getenv('RESEARCH_LEASE_SECONDS','900')),7200))
RESEARCH_DISCOVERY_SAMPLE=max(10,min(int(os.getenv('RESEARCH_DISCOVERY_SAMPLE','30')),60))
RESEARCH_MAX_CALLS=max(100,min(int(os.getenv('RESEARCH_MAX_CALLS','30000')),100000))
RESEARCH_TRANSCRIPT_MAX_CHARS=6000
