"""Existing rotation settings and cross-process lock key."""
import os

_AUDIO_ROTATION_BATCH_SIZE=max(1,min(1000,int(os.getenv('AUDIO_ROTATION_BATCH_SIZE','250'))))
_AUDIO_ROTATION_RECHECK_EVERY=max(1,min(100,int(os.getenv('AUDIO_ROTATION_RECHECK_EVERY','25'))))
_AUDIO_ROTATION_ADVISORY_LOCK=0x43414C4C4D494E44
