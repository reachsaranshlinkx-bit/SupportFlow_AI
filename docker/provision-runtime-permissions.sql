
-- SupportFlow AI
-- Runtime permission provisioning for an EXISTING database.
--
-- Preconditions:
--   - supportflow_app already exists.
--   - supportflow_migrator already exists.
--   - public schema already exists.
--   - Execute as supportflow_migrator (object owner),
--     or sf_restore with permission to SET ROLE supportflow_migrator.
--
-- Important:
--   - alembic_version, platform_operator_audit_events, and
--     knowledge_document_publication_events receive separate permissions.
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
    -- Exclude protected tables from blanket application CRUD grants.
    -- alembic_version, platform_operator_audit_events, and
    -- knowledge_document_publication_events receive separate permissions.
    FOR target_table IN
        SELECT c.relname
        FROM pg_class AS c
        JOIN pg_namespace AS n
            ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
            AND c.relkind IN ('r', 'p')
            AND c.relname NOT IN (
                'alembic_version',
                'platform_operator_audit_events',
                'knowledge_document_publication_events'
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
-- Audit events are append-only.
-- Execute as the owning role so its existing grants are removed.
SET LOCAL ROLE supportflow_migrator;

REVOKE ALL PRIVILEGES
ON TABLE public.platform_operator_audit_events
FROM supportflow_app;

GRANT SELECT, INSERT
ON TABLE public.platform_operator_audit_events
TO supportflow_app;

DO $$
BEGIN
    IF to_regclass('public.knowledge_document_publication_events') IS NOT NULL THEN
        EXECUTE 'REVOKE ALL PRIVILEGES ON TABLE public.knowledge_document_publication_events FROM supportflow_app';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE public.knowledge_document_publication_events TO supportflow_app';
    END IF;
END
$$;

RESET ROLE;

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

-- Verify effective runtime permissions before committing.
-- Any violation raises an exception and rolls back the transaction.

DO $$
BEGIN
    -- Audit table must allow SELECT and INSERT.
    IF NOT has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'SELECT'
    ) THEN
        RAISE EXCEPTION
            'supportflow_app must have SELECT on platform_operator_audit_events';
    END IF;

    IF NOT has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'INSERT'
    ) THEN
        RAISE EXCEPTION
            'supportflow_app must have INSERT on platform_operator_audit_events';
    END IF;

    -- Audit table must deny UPDATE, DELETE and TRUNCATE.
    IF has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'UPDATE'
    ) OR has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'DELETE'
    ) OR has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'TRUNCATE'
    ) THEN
        RAISE EXCEPTION
            'supportflow_app has forbidden mutation privileges on platform_operator_audit_events';
    END IF;

    -- Reject column-level UPDATE on audit events.
    IF has_any_column_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'UPDATE'
    ) THEN
        RAISE EXCEPTION
            'supportflow_app has forbidden column-level UPDATE privileges on audit events';
    END IF;

    -- Publication audit events (when present) must be append-only.
    IF to_regclass('public.knowledge_document_publication_events') IS NOT NULL THEN
        IF NOT has_table_privilege(
            'supportflow_app',
            'public.knowledge_document_publication_events',
            'SELECT'
        ) THEN
            RAISE EXCEPTION
                'supportflow_app must have SELECT on knowledge_document_publication_events';
        END IF;

        IF NOT has_table_privilege(
            'supportflow_app',
            'public.knowledge_document_publication_events',
            'INSERT'
        ) THEN
            RAISE EXCEPTION
                'supportflow_app must have INSERT on knowledge_document_publication_events';
        END IF;

        IF has_table_privilege(
            'supportflow_app',
            'public.knowledge_document_publication_events',
            'UPDATE'
        ) OR has_table_privilege(
            'supportflow_app',
            'public.knowledge_document_publication_events',
            'DELETE'
        ) OR has_table_privilege(
            'supportflow_app',
            'public.knowledge_document_publication_events',
            'TRUNCATE'
        ) THEN
            RAISE EXCEPTION
                'supportflow_app has forbidden mutation privileges on knowledge_document_publication_events';
        END IF;

        IF has_any_column_privilege(
            'supportflow_app',
            'public.knowledge_document_publication_events',
            'UPDATE'
        ) THEN
            RAISE EXCEPTION
                'supportflow_app has forbidden column-level UPDATE privileges on knowledge_document_publication_events';
        END IF;
    END IF;

    -- Runtime must have no table privileges on Alembic history.
    IF has_table_privilege(
        'supportflow_app',
        'public.alembic_version',
        'SELECT'
    ) OR has_table_privilege(
        'supportflow_app',
        'public.alembic_version',
        'INSERT'
    ) OR has_table_privilege(
        'supportflow_app',
        'public.alembic_version',
        'UPDATE'
    ) OR has_table_privilege(
        'supportflow_app',
        'public.alembic_version',
        'DELETE'
    ) OR has_table_privilege(
        'supportflow_app',
        'public.alembic_version',
        'TRUNCATE'
    ) THEN
        RAISE EXCEPTION
            'supportflow_app must not have privileges on alembic_version';
    END IF;

    -- Runtime must not have column-level access to Alembic history.
    IF has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'SELECT'
    ) OR has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'INSERT'
    ) OR has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'UPDATE'
    ) OR has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'REFERENCES'
    ) THEN
        RAISE EXCEPTION
            'supportflow_app has forbidden column-level privileges on alembic_version';
    END IF;

    -- Runtime must not create schema objects.
    IF has_schema_privilege(
        'supportflow_app',
        'public',
        'CREATE'
    ) THEN
        RAISE EXCEPTION
            'supportflow_app must not have CREATE privileges on schema public';
    END IF;
END
$$;

COMMIT;
