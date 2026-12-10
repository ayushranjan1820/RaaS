#!/usr/bin/env bash
# First-boot init for the local Postgres container: RaaS roles/database via the production
# bootstrap script, plus databases for LiteLLM and Keycloak. Local credentials only.
set -euo pipefail

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres \
  -v migrator_password="${RAAS_MIGRATOR_PASSWORD:-raas_migrator}" \
  -v app_password="${RAAS_APP_PASSWORD:-raas_app}" \
  -v ops_password="${RAAS_OPS_PASSWORD:-raas_ops}" \
  -v dbname=raas \
  -f /bootstrap/bootstrap.sql

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres <<-SQL
  CREATE ROLE litellm LOGIN PASSWORD 'litellm';
  CREATE DATABASE litellm OWNER litellm;
  CREATE ROLE keycloak LOGIN PASSWORD 'keycloak';
  CREATE DATABASE keycloak OWNER keycloak;
SQL
