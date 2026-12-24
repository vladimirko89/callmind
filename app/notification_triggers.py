"""Compatibility imports; implementation lives in modules.notifications.triggers."""
from app.modules.notifications.triggers import (
    TRIGGERS_LIMIT_DEFAULT,
    TRIGGERS_LIMIT_MAX,
    TRIGGERS_LIMIT_LOCK_ID,
    _validated_triggers_limit,
    triggers_limit,
    triggers_count,
    require_trigger_capacity,
    trigger_check_history_job,
)
