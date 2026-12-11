"""The migrated schema matches the SQLAlchemy models (no drift between the two)."""

from __future__ import annotations

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

# Alembic's comparison needs a synchronous engine on the migrator role (test-only).
from sqlalchemy import create_engine  # noqa: TID251

from raas_core.models import RLS_TABLES, Base
from raas_core.settings import get_settings

pytestmark = pytest.mark.integration


def _ignored(diff: tuple[object, ...]) -> bool:
    # Procrastinate's tables come from its own migrations, not our models.
    for part in diff:
        table = getattr(part, "table", part)
        name = getattr(table, "name", None)
        if isinstance(name, str) and name.startswith("procrastinate_"):
            return True
    return False


def test_models_match_migrations(database: None) -> None:
    url = get_settings().migrator_database_url
    engine = create_engine(url)
    with engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    flat = [d for d in diffs if not (isinstance(d, tuple) and _ignored(d))]
    assert flat == []


def test_every_tenant_table_has_forced_rls(database: None) -> None:
    engine = create_engine(get_settings().migrator_database_url)
    with engine.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace"
        ).all()
    engine.dispose()
    state = {name: (enabled, forced) for name, enabled, forced in rows}
    for table in RLS_TABLES:
        assert state[table] == (True, True), table
    assert set(RLS_TABLES) <= set(state)
