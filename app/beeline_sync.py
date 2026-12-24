"""Compatibility entry point; application composition supplies the importer on invocation."""
from app.modules.telephony.beeline_sync import utc, lock_state, floor, RECENT_HOURS, HISTORY_DAYS, PAGES_PER_TICK, STATE_KEYS

async def poll(s, *, history=False):
    from app.modules.application.instance import get_default_application
    beeline_integration = get_default_application().services.beeline_integration
    return await beeline_integration.sync.poll(s, history=history)
