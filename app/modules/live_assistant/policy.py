"""Installation-wide availability of the Live assistant."""
from app.modules.settings.service import feature_enabled, require_feature
from sqlalchemy import update
from .models import LiveSession


def live_enabled(session):
    return feature_enabled(session, 'live_enabled')


def require_live(session):
    require_feature(session, 'live_enabled', 'Помощник Live')


def stop_live_sessions(session):
    """Close active sessions when an administrator disables the feature."""
    session.execute(update(LiveSession).where(LiveSession.state.in_(('connected','onhold')))
                    .values(state='disconnected'))
