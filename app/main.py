"""ASGI entry point and compatibility imports for the assembled application."""
from app.modules.application.composition import build_application as _build_application

_composition = _build_application()
globals().update(_composition.exports)
