"""Server entry point without the historical app.main export surface."""
from app.modules.application.instance import get_default_application

app = get_default_application().app
