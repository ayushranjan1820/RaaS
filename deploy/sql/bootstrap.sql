-- One-time database bootstrap, run by a DBA (server admin) before the first migration.
--
--   psql "$ADMIN_URL" -v migrator_password=... -v app_password=... -v ops_password=... \
--        -v dbname=raas -f deploy/sql/bootstrap.sql
--
-- Roles (see docs/architecture/lld/data-model.md):
--   raas_migrator  owns the schema; used only by the Alembic migration Job
--   raas_app       api + workers; every tenant table is filtered by RLS
--   raas_ops       purge / watchdog / cross-tenant analytics; reaches all rows through explicit
--                  `ops_access` policies (no BYPASSRLS needed, so this works on managed Postgres)

\set ON_ERROR_STOP on

SELECT format('CREATE ROLE raas_migrator LOGIN PASSWORD %L', :'migrator_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'raas_migrator') \gexec
SELECT format('CREATE ROLE raas_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'raas_app') \gexec
SELECT format('CREATE ROLE raas_ops LOGIN PASSWORD %L', :'ops_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'raas_ops') \gexec

SELECT format('CREATE DATABASE %I OWNER raas_migrator', :'dbname')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'dbname') \gexec

\connect :dbname

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO raas_migrator;
GRANT USAGE ON SCHEMA public TO raas_app, raas_ops;

-- Tables and sequences the migrator creates later are usable by the runtime roles automatically.
-- Migrations narrow this where needed (e.g. audit_events is append-only).
ALTER DEFAULT PRIVILEGES FOR ROLE raas_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO raas_app, raas_ops;
ALTER DEFAULT PRIVILEGES FOR ROLE raas_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO raas_app, raas_ops;
ALTER DEFAULT PRIVILEGES FOR ROLE raas_migrator IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO raas_app, raas_ops;
