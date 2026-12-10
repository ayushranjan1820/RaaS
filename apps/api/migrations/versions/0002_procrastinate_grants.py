"""Grant runtime roles access to the Procrastinate job tables.

Procrastinate's own migrations (branch "procrastinate", shipped in the package) create the
tables; this revision depends on its current head so grants are applied after them. Job rows
are not tenant data beyond the tenant_id inside `args`, and are covered by the purge job.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = "procrastinate_0043"


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE t text;
        BEGIN
            FOR t IN SELECT tablename FROM pg_tables
                     WHERE schemaname = 'public' AND tablename LIKE 'procrastinate\\_%'
            LOOP
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO raas_app, raas_ops', t);
            END LOOP;
        END $$;
        """
    )
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO raas_app, raas_ops")
    op.execute("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO raas_app, raas_ops")


def downgrade() -> None:
    """Grants are harmless to keep; Procrastinate's branch owns the tables."""
