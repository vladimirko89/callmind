"""Existing duration probe shared by call and microphone uploads."""
import subprocess
from pathlib import Path

def probe_audio_duration(path:Path):
    try:
        p=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,timeout=30)
        return max(0,int(round(float((p.stdout or '0').strip())))) if p.returncode==0 else 0
    except Exception: return 0

