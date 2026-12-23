"""Existing provider timeouts, pause bounds and automatic queue cycle."""
import os

DEEPSEEK_REQUEST_TIMEOUT=int(os.getenv('DEEPSEEK_REQUEST_TIMEOUT','90'))
DEEPSEEK_HARD_TIMEOUT=int(os.getenv('DEEPSEEK_HARD_TIMEOUT','105'))
DEEPSEEK_CIRCUIT_BASE=int(os.getenv('DEEPSEEK_CIRCUIT_BASE','60'))
DEEPSEEK_CIRCUIT_MAX=int(os.getenv('DEEPSEEK_CIRCUIT_MAX','600'))
ANALYSIS_QUEUE_CYCLE=('live','live','fresh','live','live','backlog','live','live','retry')
