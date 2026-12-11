"""
Shared pytest fixtures.

Integration tests need a Postgres superuser URL in RAAS_TEST_DATABASE_URL, e.g.
    RAAS_TEST_DATABASE_URL=postgresql://postgres@localhost:55432/postgres
The `database` fixture provisions a throwaway database with the real bootstrap script
(deploy/sql/bootstrap.sql) and Alembic migrations, then points the app at it as raas_app.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
ADMIN_URL = os.environ.get("RAAS_TEST_DATABASE_URL")
TEST_DB = "raas_test"
PASSWORDS = {"migrator": "migrator-test-pw", "app": "app-test-pw", "ops": "ops-test-pw"}

# Settings are read once per process: configure the environment before any raas_* import.
os.environ.setdefault("RAAS_ENVIRONMENT", "test")
os.environ.setdefault("RAAS_AUTH_DEV_MODE", "true")
os.environ.setdefault("RAAS_DEV_AUTH_SECRET", "test-only-dev-auth-secret-0123456789abcdef")


def _role_url(role: str, password: str) -> str:
    from psycopg.conninfo import conninfo_to_dict

    assert ADMIN_URL
    info = conninfo_to_dict(ADMIN_URL)
    host, port = info.get("host", "localhost"), info.get("port", "5432")
    return f"postgresql+psycopg://raas_{role}:{password}@{host}:{port}/{TEST_DB}"


if ADMIN_URL:
    os.environ["RAAS_DATABASE_URL"] = _role_url("app", PASSWORDS["app"])
    os.environ["RAAS_MIGRATOR_DATABASE_URL"] = _role_url("migrator", PASSWORDS["migrator"])


def ops_url() -> str:
    return _role_url("ops", PASSWORDS["ops"])


def _unavailable(reason: str) -> None:
    # CI sets RAAS_REQUIRE_INTEGRATION=1 so a missing database fails the build instead of
    # silently skipping the isolation suite.
    if os.environ.get("RAAS_REQUIRE_INTEGRATION") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def database() -> None:
    if not ADMIN_URL:
        _unavailable("RAAS_TEST_DATABASE_URL is not set")
    psql = shutil.which("psql")
    if psql is None:
        _unavailable("psql is required to run the bootstrap script")
    assert psql is not None

    import psycopg
    from alembic import command
    from alembic.config import Config

    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    subprocess.run(  # noqa: S603 - fixed arguments, test-only
        [
            psql,
            ADMIN_URL,
            "-q",
            "-v",
            f"migrator_password={PASSWORDS['migrator']}",
            "-v",
            f"app_password={PASSWORDS['app']}",
            "-v",
            f"ops_password={PASSWORDS['ops']}",
            "-v",
            f"dbname={TEST_DB}",
            "-f",
            str(ROOT / "deploy/sql/bootstrap.sql"),
        ],
        check=True,
        capture_output=True,
    )
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        # Role passwords may pre-exist from an earlier run with other values: normalise them.
        for role, password in PASSWORDS.items():
            conn.execute(f"ALTER ROLE raas_{role} PASSWORD '{password}'")

    command.upgrade(Config(str(ROOT / "apps/api/alembic.ini")), "heads")


@pytest.fixture
async def db_engine(database: None) -> AsyncIterator[None]:
    from raas_core import db

    db.init_engine()
    yield
    await db.dispose_engine()


@pytest.fixture
def azurite_connection_string() -> str:
    """Azurite (or any Azure Storage) connection string for blob-store integration tests."""
    value = os.environ.get("RAAS_TEST_BLOB_CONNECTION_STRING")
    if not value:
        _unavailable("RAAS_TEST_BLOB_CONNECTION_STRING is not set")
    assert value is not None
    return value
