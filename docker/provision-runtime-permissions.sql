
-- SupportFlow AI
-- Runtime permission provisioning for an EXISTING database.
--
-- Preconditions:
--   - supportflow_app already exists.
--   - supportflow_migrator already exists.
--   - public schema already exists.
--   - Execute as sf_restore (administrative role).
--
-- Important:
--   - alembic_version is deliberately excluded.
--   - This script does not create roles or databases.
--   - This script does not grant schema CREATE privileges.
--   - This is not the fresh-volume bootstrap script.

BEGIN;

DO $$
DECLARE
    target_table RECORD;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname = 'supportflow_app'
    ) THEN
        RAISE EXCEPTION 'Required role supportflow_app does not exist';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname = 'supportflow_migrator'
    ) THEN
        RAISE EXCEPTION 'Required role supportflow_migrator does not exist';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_namespace
        WHERE nspname = 'public'
    ) THEN
        RAISE EXCEPTION 'Required schema public does not exist';
    END IF;

    -- Runtime role must not have schema creation privileges.
    IF has_schema_privilege('supportflow_app', 'public', 'CREATE') THEN
        RAISE EXCEPTION
            'supportflow_app must not have CREATE privileges on schema public';
    END IF;

    IF to_regclass('public.alembic_version') IS NULL THEN
        RAISE EXCEPTION
            'alembic_version must exist before runtime permissions are provisioned';
    END IF;

    IF to_regclass('public.platform_operator_audit_events') IS NULL THEN
        RAISE EXCEPTION
            'platform_operator_audit_events must exist before runtime permissions are provisioned';
    END IF;

    -- Grant application CRUD access to existing application tables.
    -- Deliberately exclude Alembic's schema-version table.
    FOR target_table IN
        SELECT c.relname
        FROM pg_class AS c
        JOIN pg_namespace AS n
            ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind IN ('r', 'p')
          AND c.relname NOT IN (
            'alembic_version',
            'platform_operator_audit_events'
        )
        ORDER BY c.relname
    LOOP
        EXECUTE format(
            'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE %I.%I TO %I',
            'public',
            target_table.relname,
            'supportflow_app'
        );
    END LOOP;
END
$$;

-- Audit history is readable and appendable, but never mutable.
-- Remove any existing direct table privileges first.
REVOKE ALL PRIVILEGES
ON TABLE public.platform_operator_audit_events
FROM supportflow_app;

-- Runtime can read and append audit events only.
GRANT SELECT, INSERT
ON TABLE public.platform_operator_audit_events
TO supportflow_app;
-- Runtime needs schema access but must not create schema objects.
GRANT USAGE ON SCHEMA public TO supportflow_app;
-- Runtime application must never modify Alembic migration history.
REVOKE ALL PRIVILEGES
ON TABLE public.alembic_version
FROM supportflow_app;

-- Grant runtime access to existing sequences.
GRANT USAGE, SELECT
ON ALL SEQUENCES IN SCHEMA public
TO supportflow_app;

-- Default privileges for future tables created by the migration role.
ALTER DEFAULT PRIVILEGES
FOR ROLE supportflow_migrator
IN SCHEMA public
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES
TO supportflow_app;

-- Default privileges for future sequences.
ALTER DEFAULT PRIVILEGES
FOR ROLE supportflow_migrator
IN SCHEMA public
GRANT USAGE, SELECT ON SEQUENCES
TO supportflow_app;

-- Default privileges for future database types.
ALTER DEFAULT PRIVILEGES
FOR ROLE supportflow_migrator
IN SCHEMA public
GRANT USAGE ON TYPES
TO supportflow_app;

COMMIT;
