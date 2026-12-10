"""Helpers used by migrations to apply the standard tenant RLS policy set."""

from __future__ import annotations

from alembic import op

TENANT_EXPR = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def enable_tenant_rls(table: str, column: str = "tenant_id") -> None:
    """ENABLE + FORCE RLS; tenant-only access for everyone, full access for raas_ops."""
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({column} = {TENANT_EXPR}) WITH CHECK ({column} = {TENANT_EXPR})"
    )
    op.execute(f"CREATE POLICY ops_access ON {table} TO raas_ops USING (true) WITH CHECK (true)")


def disable_tenant_rls(table: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS ops_access ON {table}")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
