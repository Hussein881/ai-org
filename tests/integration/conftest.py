import os
import subprocess
import sys

import pytest
from argon2 import PasswordHasher
from sqlalchemy import create_engine, make_url, text

# The server URL from scripts/test-db.sh. Each test gets a fresh database copied from a template
# that is migrated ONCE per run (CREATE DATABASE ... TEMPLATE takes ~0.1 s; running alembic per test
# took ~1.3 s). Each xdist worker has its own database and template.
BASE = os.environ.get("AIORG_TEST_DATABASE_URL")
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "main")
DB_NAME, TEMPLATE = f"aiorg_test_{WORKER}", f"aiorg_tpl_{WORKER}"


def _url(name: str) -> str:
    return make_url(BASE).set(database=name).render_as_string(hide_password=False) if BASE else ""


URL = _url(DB_NAME) or None


def alembic(*args: str, url: str | None = None) -> None:
    env = {**os.environ, "AIORG_DATABASE_URL": url or URL or "", "AIORG_SESSION_SECRET": "x" * 40}
    subprocess.run([sys.executable, "-m", "alembic", *args], check=True, env=env)


@pytest.fixture(scope="session")
def _server():
    """Admin connection to the test server, and the migrated template (built once)."""
    if not BASE:
        pytest.skip("AIORG_TEST_DATABASE_URL not set")
    admin = create_engine(BASE, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        for name in (DB_NAME, TEMPLATE):
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{TEMPLATE}"'))
    alembic("upgrade", "head", url=_url(TEMPLATE))
    yield admin
    with admin.connect() as c:
        for name in (DB_NAME, TEMPLATE):
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def db_url(monkeypatch, _server):
    from app.db import session

    session.engine.cache_clear()
    with _server.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{DB_NAME}" TEMPLATE "{TEMPLATE}"'))
    eng = create_engine(URL)
    monkeypatch.setenv("AIORG_DATABASE_URL", URL)
    monkeypatch.setenv("AIORG_SESSION_SECRET", "s" * 40)
    monkeypatch.setenv("AIORG_COOKIE_SECURE", "false")
    monkeypatch.setenv("AIORG_ROLES_DIR", "roles")
    monkeypatch.setenv("AIORG_WORKER_ENABLED", "false")
    session.engine.cache_clear()
    yield URL
    session.engine.cache_clear()
    eng.dispose()


@pytest.fixture
def client(db_url):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    from app.api.main import app
    from app.db.models import User
    from app.db.session import engine

    with Session(engine()) as s:
        s.add(User(email="f@x.io", password_hash=PasswordHasher().hash("pw-correct")))
        s.commit()
    with TestClient(app) as c:
        yield c
