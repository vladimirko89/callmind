"""Domain imports bypass the compatibility registry; bootstrap still registers all tables."""
import ast
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app import main as legacy, models
from app.core.database import Base


APP = Path(__file__).resolve().parents[1] / 'app'


def owned_models():
    """Find domain declarations independently of the compatibility import list."""
    result = {}
    for path in sorted((APP / 'modules').glob('*/models.py')):
        module = '.'.join(path.relative_to(APP.parent).with_suffix('').parts)
        for node in ast.parse(path.read_text(encoding='utf-8')).body:
            if not isinstance(node, ast.ClassDef):
                continue
            for statement in node.body:
                if isinstance(statement, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == '__tablename__'
                    for target in statement.targets
                ):
                    result[node.name] = (module, ast.literal_eval(statement.value))
    return result


def test_only_bootstrap_and_legacy_import_the_model_registry():
    allowed = {'modules/application/runtime.py', 'modules/application/legacy.py'}
    imports = []
    for path in APP.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            registry_import = (
                isinstance(node, ast.ImportFrom)
                and (node.module == 'app.models' or
                     (node.module == 'app' and any(name.name == 'models' for name in node.names)))
            ) or (
                isinstance(node, ast.Import)
                and any(name.name == 'app.models' for name in node.names)
            )
            if registry_import:
                imports.append(path.relative_to(APP).as_posix())
    assert set(imports) == allowed


def test_registry_and_main_reexport_the_exact_domain_models():
    expected_tables = set()
    for name, (module_name, table_name) in owned_models().items():
        owner = importlib.import_module(module_name)
        model = getattr(owner, name)
        assert getattr(models, name) is getattr(legacy, name) is model, name
        assert model.metadata is Base.metadata
        assert model.__table__ is Base.metadata.tables[table_name]
        expected_tables.add(table_name)
    assert set(Base.metadata.tables) == expected_tables
    # These pre-existing registries intentionally remain separate.
    from app.modules.notifications import telegram_models
    from app import deepseek_budget
    assert telegram_models.Base.metadata is not Base.metadata
    assert deepseek_budget.metadata is not Base.metadata


def run_isolated(code, tmp_path, *arguments):
    database_file = tmp_path / 'import-must-not-create.sqlite3'
    env = {**os.environ, 'DATABASE_URL': 'sqlite:///' + database_file.as_posix()}
    result = subprocess.run(
        [sys.executable, '-c', code, *arguments], cwd=APP.parent, env=env,
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not database_file.exists()


@pytest.mark.parametrize('reverse', [False, True], ids=['forward', 'reverse'])
def test_domain_imports_work_without_registry_main_or_database(tmp_path, reverse):
    modules = sorted({
        '.'.join(path.relative_to(APP.parent).with_suffix('').parts)
        for path in (APP / 'modules').rglob('*.py')
        if path.name != '__init__.py' and path.relative_to(APP / 'modules').parts[0] != 'application'
    }, reverse=reverse)
    code = '''
import asyncio
import importlib
import importlib.abc
import json
import sys
from unittest.mock import patch
from sqlalchemy.engine import Engine

blocked={'app.models','app.main','app.modules.application.legacy','app.modules.application.compatibility'}
class RejectRegistry(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname in blocked:raise AssertionError('unexpected registry import: '+fullname)
sys.meta_path.insert(0,RejectRegistry())
with patch.object(Engine,'connect',side_effect=AssertionError('unexpected database connection')), \\
     patch.object(asyncio,'create_task',side_effect=AssertionError('unexpected worker startup')):
    for module in json.loads(sys.argv[1]):importlib.import_module(module)
    assert not blocked.intersection(sys.modules)
'''
    run_isolated(code, tmp_path, json.dumps(modules))


def test_bootstrap_alone_registers_all_models_and_resolves_foreign_keys(tmp_path):
    code = '''
import importlib
import json
import sys
from unittest.mock import patch
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine

expected=json.loads(sys.argv[1])
with patch.object(Engine,'connect',side_effect=AssertionError('unexpected import database access')):
    from app.modules.application import runtime
    from app import models
    from app.core.database import Base
    assert runtime.Base is models.Base is Base
    assert 'app.main' not in sys.modules
    assert set(Base.metadata.tables)=={table for module,table in expected.values()}
    for name,(module,table) in expected.items():
        assert getattr(models,name) is getattr(importlib.import_module(module),name)
    for table in Base.metadata.tables.values():
        for foreign_key in table.foreign_keys:assert foreign_key.column.table.metadata is Base.metadata
# Actual DDL on an isolated database catches missing tables and FK targets.
engine=create_engine('sqlite://')
try:
    Base.metadata.create_all(engine)
    assert set(inspect(engine).get_table_names())==set(Base.metadata.tables)
finally:engine.dispose()
'''
    run_isolated(code, tmp_path, json.dumps(owned_models()))
