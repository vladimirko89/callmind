"""One shared provider pause state, explicitly constructed by the application."""
import time
from .constants import DEEPSEEK_CIRCUIT_BASE, DEEPSEEK_CIRCUIT_MAX

class DeepSeekCircuit:
    def __init__(self):
        self.failures = 0
        self.pause_until = 0.0

    def deepseek_pause_remaining(self):
        return max(0,int(self.pause_until-time.monotonic()+0.999))

    def record_deepseek_success(self):
        self.failures=0; self.pause_until=0.0

    def record_deepseek_failure(self):
        self.failures+=1
        delay=min(DEEPSEEK_CIRCUIT_MAX,DEEPSEEK_CIRCUIT_BASE*2**min(self.failures-1,4))
        self.pause_until=max(self.pause_until,time.monotonic()+delay)
        return delay
