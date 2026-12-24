"""ASGI entry point and compatibility imports for the assembled application."""
from app.modules.application.composition import build_application as _build_application
from app.modules.application.instance import get_default_application

_composition = get_default_application()
globals().update(_composition.exports)
