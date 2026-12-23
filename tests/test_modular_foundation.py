"""Import boundaries and shared dependency identity during the staged migration."""
import os
import subprocess
import sys

from app import main as legacy
from app import models
from app.core import database
from app.modules.identity import auth
from app.modules.settings import service as settings
from app.modules.exports.models import ExportJob


def test_legacy_and_module_imports_share_models_engine_and_dependencies():
    assert legacy.engine is database.engine
    assert legacy.SessionLocal is database.SessionLocal
    assert legacy.Base is models.Base is database.Base
    assert legacy.Call is models.Call
    assert legacy.ExportJob is models.ExportJob is ExportJob
    assert legacy.current_user is auth.current_user
    assert legacy.db is database.db
    assert legacy.getset is settings.getset
    assert legacy.setset is settings.setset


def test_modules_can_be_imported_without_app_or_database_connection(tmp_path):
    database_file = tmp_path / 'must-not-be-created.sqlite3'
    code = '''
import sys
from pathlib import Path
from unittest.mock import patch
from sqlalchemy.engine import Engine

with patch.object(Engine, 'connect', side_effect=AssertionError('unexpected DB access')):
    from app.core import config, database
    from app import models, bootstrap
    from app.modules.identity import auth, access, activity
    from app.modules.settings import service
    from app.modules.exports import api, worker
    assert 'app.main' not in sys.modules
    assert models.ExportJob.metadata is database.Base.metadata
assert not Path(sys.argv[1]).exists()
'''
    result = subprocess.run(
        [sys.executable, '-c', code, str(database_file)],
        cwd=legacy.BASE, env={**os.environ, 'DATABASE_URL': 'sqlite:///' + database_file.as_posix()},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_exports_are_registered_once_and_use_the_shared_auth_dependency():
    routes = [r for r in legacy.app.routes if r.path.startswith('/api/exports')]
    assert len(routes) == 5
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 5
    for route in routes:
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert auth.current_user in calls
        assert database.db in calls
