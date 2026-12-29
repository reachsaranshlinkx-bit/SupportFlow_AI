#!/usr/bin/env bash
# SupportFlow AI — First-volume PostgreSQL + pgvector initialization script.
# Executed automatically by the official postgres entrypoint ONLY when
# PGDATA is empty on first volume initialization.

set -euo pipefail

if [ -z "${SUPPORTFLOW_MIGRATOR_PASSWORD:-}" ]; then
    echo "ERROR: SUPPORTFLOW_MIGRATOR_PASSWORD must be set." >&2
    exit 1
fi

if [ -z "${SUPPORTFLOW_APP_PASSWORD:-}" ]; then
    echo "ERROR: SUPPORTFLOW_APP_PASSWORD must be set." >&2
    exit 1
fi

psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" <<'EOSQL'
\getenv migrator_pw SUPPORTFLOW_MIGRATOR_PASSWORD
\getenv app_pw SUPPORTFLOW_APP_PASSWORD

SELECT format(
    'CREATE ROLE supportflow_migrator WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
    :'migrator_pw'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'supportflow_migrator')
\gexec

SELECT format(
    'CREATE ROLE supportflow_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
    :'app_pw'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'supportflow_app')
\gexec

SELECT 'CREATE DATABASE supportflow_dev OWNER sf_restore'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'supportflow_dev')
\gexec

SELECT 'CREATE DATABASE supportflow_test OWNER sf_restore'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'supportflow_test')
\gexec

SELECT 'CREATE DATABASE supportflow_migration_test OWNER sf_restore'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'supportflow_migration_test')
\gexec
EOSQL

for target_db in supportflow_dev supportflow_test supportflow_migration_test; do
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$target_db" <<'EOSQL'
CREATE EXTENSION IF NOT EXISTS vector;

ALTER SCHEMA public OWNER TO supportflow_migrator;
GRANT ALL ON SCHEMA public TO supportflow_migrator;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM supportflow_app;
GRANT USAGE ON SCHEMA public TO supportflow_app;

ALTER DEFAULT PRIVILEGES FOR ROLE supportflow_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO supportflow_app;

ALTER DEFAULT PRIVILEGES FOR ROLE supportflow_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO supportflow_app;

ALTER DEFAULT PRIVILEGES FOR ROLE supportflow_migrator IN SCHEMA public
    GRANT USAGE ON TYPES TO supportflow_app;
EOSQL
done
