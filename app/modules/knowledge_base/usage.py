"""Estimated DeepSeek scan costs using operator-configured USD rates per million tokens."""
import os
from decimal import Decimal, InvalidOperation


def estimate_cost(prompt, cached, completion):
    names = ('KNOWLEDGE_DEEPSEEK_INPUT_MISS_USD_PER_M',
             'KNOWLEDGE_DEEPSEEK_INPUT_HIT_USD_PER_M',
             'KNOWLEDGE_DEEPSEEK_OUTPUT_USD_PER_M')
    try:
        rates = [Decimal(os.environ[name]) for name in names]
        if any(not rate.is_finite() or rate < 0 for rate in rates):
            return None
    except (KeyError, InvalidOperation):
        return None
    cached = min(max(0, cached), prompt)
    return float((Decimal(prompt - cached) * rates[0] + Decimal(cached) * rates[1]
                  + Decimal(completion) * rates[2]) / Decimal(1000000))
