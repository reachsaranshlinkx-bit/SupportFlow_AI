"""Integration tests for destructive Alembic migration lifecycle in supportflow_migration_test."""

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Final
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from tests.db_utils import get_validated_test_database_url

pytestmark = pytest.mark.migration

BACKEND_DIR: Final[Path] = Path(__file__).resolve().parent.parent.parent
ALEMBIC_INI_PATH: Final[Path] = BACKEND_DIR / "alembic.ini"
EXPECTED_HEAD_REVISION: Final[str] = "c3e8a1b4d9f2"
AUTH_REVISION: Final[str] = "b4f81c9d23e5"
UPLOAD_OPERATION_PREVIOUS_REVISION: Final[str] = "0bf299112fa2"
EXPECTED_DATABASE_NAME: Final[str] = "supportflow_migration_test"

EXPECTED_PLATFORM_OPERATOR_AUDIT_TRIGGERS: Final[frozenset[str]] = frozenset(
    {
        "trg_platform_operator_audit_events_no_update_delete",
        "trg_platform_operator_audit_events_no_truncate",
    }
)

EXPECTED_TABLES: Final[frozenset[str]] = frozenset(
    {
        "alembic_version",
        "workspaces",
        "users",
        "workspace_memberships",
        "knowledge_ingestion_jobs",
        "refresh_tokens",
        "customers",
        "orders",
        "order_items",
        "tickets",
        "platform_operator_identities",
        "platform_operator_grants",
        "platform_operator_audit_events",
        "knowledge_archive_purge_approvals",
        "ticket_messages",
        "knowledge_document_upload_operations",
        "knowledge_document_upload_archive_batches",
        "knowledge_document_upload_archive_items",
        "knowledge_document_upload_archive_events",
        "ticket_attachments",
        # Phase 6 Knowledge Base tables
        "knowledge_bases",
        "knowledge_documents",
        "knowledge_document_versions",
        "document_chunks",
    }
)

EXPECTED_INDEXES: Final[frozenset[str]] = frozenset(
    {
        # Phase 2 Core indexes
        "uq_users_lower_email",
        "uq_workspaces_lower_slug",
        "ix_workspace_memberships_user_id",
        "ix_workspace_memberships_workspace_id",
        "ix_workspace_memberships_workspace_id_status",
        "uq_workspace_memberships_single_active_owner",
        "uq_workspace_memberships_workspace_id_user_id",
        # Phase 3 Auth indexes
        "ix_workspace_memberships_invited_by_id",
        "ix_refresh_tokens_family_id",
        "ix_refresh_tokens_user_id",
        "ix_refresh_tokens_user_id_active",
        "uq_refresh_tokens_token_hash",
        # Phase 5 E-commerce & Ticket Domain indexes
        "ix_customers_workspace_id",
        "uq_customers_workspace_id_lower_email",
        "uq_customers_workspace_id_id",
        "ix_orders_workspace_id",
        "ix_orders_customer_id",
        "ix_orders_order_date",
        "uq_kdoc_upload_ops_storage_key",
        "ix_kdoc_upload_ops_status_retry",
        "ix_kdoc_upload_ops_recovery_claim",
        "ix_kdoc_upload_ops_workspace_created",
        "uq_kdoc_upload_archive_batches_archive_key",
        "ix_kdoc_upload_archive_batches_status_created",
        "ix_kdoc_upload_archive_batches_claim",
        "uq_kdoc_upload_archive_items_operation_id",
        "ix_kdoc_upload_archive_items_batch_id",
        "ix_kdoc_upload_archive_events_batch_created",
        "ix_kdoc_upload_archive_events_operation_id",
        "ix_orders_workspace_id_customer_id",
        "uq_orders_workspace_id_customer_id_id",
        "uq_orders_workspace_id_order_number",
        "ix_order_items_order_id",
        "ix_tickets_workspace_id",
        "ix_tickets_customer_id",
        "ix_tickets_order_id",
        "ix_tickets_workspace_id_assigned_agent_id",
        "ix_tickets_workspace_id_created_at",
        "ix_tickets_workspace_id_priority",
        "ix_tickets_workspace_id_status",
        "uq_tickets_workspace_id_display_id",
        "uq_tickets_workspace_id_id",
        "ix_ticket_messages_workspace_id",
        "ix_ticket_messages_ticket_id",
        "ix_ticket_messages_ticket_id_created_at",
        "ix_ticket_messages_author_customer_id",
        "ix_ticket_messages_author_user_id",
        "uq_ticket_messages_workspace_id_id",
        "ix_ticket_attachments_workspace_id",
        "ix_ticket_attachments_ticket_message_id",
        "uq_ticket_attachments_storage_key",
        # Phase 6 Knowledge Base indexes
        "ix_knowledge_bases_workspace_id",
        "uq_knowledge_bases_single_default",
        "uq_knowledge_bases_workspace_id_lower_slug",
        "ix_knowledge_documents_created_by_user_id",
        "ix_knowledge_documents_knowledge_base_id",
        "ix_knowledge_documents_workspace_id",
        "ix_knowledge_documents_workspace_id_category",
        "ix_platform_operator_identities_user_id",
        "ix_platform_operator_grants_expiry",
        "ix_platform_operator_audit_events_actor_created",
        "ix_platform_operator_audit_events_target_created",
        "ix_platform_operator_audit_events_event_created",
        "ix_knowledge_archive_purge_approvals_requester_created",
        "ix_knowledge_archive_purge_approvals_status_expiry",
        "uq_knowledge_archive_purge_approvals_active_batch_op",
        "ix_knowledge_documents_workspace_id_status",
        "uq_knowledge_documents_workspace_id_lower_slug",
        "ix_knowledge_document_versions_author_user_id",
        "ix_knowledge_document_versions_document_id",
        "ix_knowledge_document_versions_workspace_id",
        "ix_knowledge_document_versions_workspace_id_status",
        "ix_document_chunks_document_id",
        "ix_document_chunks_version_id",
        "ix_document_chunks_workspace_id",
        "ix_document_chunks_embedding_hnsw",
        "ix_kdoc_versions_storage_key",
        "ix_kingest_jobs_expired_lease",
        "ix_kingest_jobs_ready",
        "ix_kingest_jobs_workspace_status",
    }
)

EXPECTED_CONSTRAINTS: Final[frozenset[str]] = frozenset(
    {
        # Primary keys
        "pk_users",
        "pk_workspaces",
        "pk_workspace_memberships",
        "pk_refresh_tokens",
        "pk_customers",
        "pk_orders",
        "pk_order_items",
        "pk_tickets",
        "pk_ticket_messages",
        "pk_ticket_attachments",
        # Check constraints
        "ck_users_email_not_empty",
        "ck_users_full_name_not_empty",
        "ck_users_hashed_password_not_empty",
        "ck_workspaces_slug_format",
        "ck_workspaces_slug_length",
        "ck_workspaces_name_not_empty",
        "ck_workspace_memberships_role",
        "ck_workspace_memberships_status",
        "ck_refresh_tokens_token_hash_length",
        "ck_customers_currency_format",
        "ck_customers_tier_valid",
        "ck_customers_email_not_empty",
        "ck_customers_full_name_not_empty",
        "ck_customers_lifetime_orders_non_negative",
        "ck_customers_lifetime_spend_minor_non_negative",
        "ck_orders_carrier_valid",
        "ck_orders_currency_format",
        "ck_orders_status_valid",
        "ck_orders_delivered_date_after_order_date",
        "ck_orders_external_order_id_not_empty",
        "ck_orders_order_number_not_empty",
        "ck_orders_total_minor_non_negative",
        "ck_order_items_sku_not_empty",
        "ck_order_items_title_not_empty",
        "ck_order_items_quantity_positive",
        "ck_order_items_unit_price_minor_non_negative",
        "ck_tickets_category_valid",
        "ck_tickets_channel_valid",
        "ck_tickets_priority_valid",
        "ck_tickets_status_valid",
        "ck_tickets_display_id_not_empty",
        "ck_tickets_subject_not_empty",
        "ck_ticket_messages_author_identity_valid",
        "ck_ticket_messages_author_type_valid",
        "ck_ticket_messages_visibility_valid",
        "ck_ticket_messages_author_avatar_not_empty",
        "ck_ticket_messages_author_name_not_empty",
        "ck_ticket_messages_content_not_empty",
        "ck_ticket_attachments_mime_type_not_empty",
        "ck_ticket_attachments_name_not_empty",
        "ck_ticket_attachments_storage_key_not_empty",
        "ck_ticket_attachments_size_bytes_positive",
        # Foreign keys
        "fk_workspace_memberships_workspace_id_workspaces",
        "fk_workspace_memberships_user_id_users",
        "fk_workspace_memberships_invited_by_id_users",
        "fk_refresh_tokens_user_id_users",
        "fk_customers_workspace_id_workspaces",
        "fk_orders_workspace_id_customer_id_customers",
        "fk_orders_workspace_id_workspaces",
        "fk_order_items_order_id_orders",
        "fk_tickets_assigned_agent_id_users",
        "fk_tickets_workspace_id_customer_id_order_id_orders",
        "fk_tickets_workspace_id_customer_id_customers",
        "fk_tickets_workspace_id_workspaces",
        "fk_ticket_messages_author_user_id_users",
        "fk_ticket_messages_workspace_id_author_customer_id_customers",
        "fk_ticket_messages_workspace_id_ticket_id_tickets",
        "fk_ticket_messages_workspace_id_workspaces",
        "fk_ticket_attachments_message_id_ticket_messages",
        "fk_ticket_attachments_workspace_id_workspaces",
        # Unique constraints
        "uq_workspace_memberships_workspace_id_user_id",
        "uq_refresh_tokens_token_hash",
        "uq_customers_workspace_id_id",
        "uq_orders_workspace_id_customer_id_id",
        "uq_orders_workspace_id_order_number",
        "uq_tickets_workspace_id_display_id",
        "uq_tickets_workspace_id_id",
        "uq_ticket_messages_workspace_id_id",
        "uq_ticket_attachments_storage_key",
        # Phase 6 Knowledge Base primary keys
        "pk_knowledge_bases",
        "pk_knowledge_documents",
        "pk_knowledge_document_versions",
        "pk_document_chunks",
        # Phase 6 Knowledge Base check constraints
        "ck_knowledge_bases_slug_format",
        "ck_knowledge_bases_name_not_empty",
        "ck_knowledge_documents_slug_format",
        "ck_knowledge_documents_status_valid",
        "ck_knowledge_documents_category_not_empty",
        "ck_knowledge_documents_display_id_not_empty",
        "ck_knowledge_documents_title_not_empty",
        "ck_knowledge_document_versions_indexed_status_requires_text",
        "ck_knowledge_document_versions_upload_source_fields_required",
        "ck_knowledge_document_versions_text_source_fields_required",
        "ck_knowledge_document_versions_extracted_text_sha256_format",
        "ck_knowledge_document_versions_processing_status_valid",
        "ck_knowledge_document_versions_source_file_sha256_format",
        "ck_knowledge_document_versions_source_type_valid",
        "ck_knowledge_document_versions_chunk_count_non_negative",
        "ck_knowledge_document_versions_version_label_not_empty",
        "ck_knowledge_document_versions_token_count_non_negative",
        "ck_knowledge_document_versions_version_number_positive",
        "ck_document_chunks_char_length_matches_content",
        "ck_document_chunks_char_length_positive",
        "ck_document_chunks_chunk_index_non_negative",
        "ck_document_chunks_content_not_empty",
        "ck_document_chunks_embedding_metadata_paired",
        "ck_document_chunks_token_count_positive",
        # Phase 6 Knowledge Base foreign keys
        "fk_knowledge_bases_workspace_id_workspaces",
        "fk_knowledge_documents_created_by_user_id_users",
        "fk_kdocs_workspace_kb",
        "fk_knowledge_documents_workspace_id_workspaces",
        "fk_knowledge_documents_current_version",
        "fk_knowledge_document_versions_author_user_id_users",
        "fk_kdoc_versions_ws_doc",
        "fk_knowledge_document_versions_workspace_id_workspaces",
        "fk_dchunks_ws_doc_version",
        "fk_document_chunks_workspace_id_workspaces",
        # Phase 6 Knowledge Base unique constraints
        "uq_knowledge_bases_workspace_id_id",
        "uq_knowledge_documents_workspace_id_display_id",
        "uq_knowledge_documents_workspace_id_id",
        "uq_kdoc_versions_ws_doc_id",
        "uq_kdoc_versions_doc_version",
        "uq_knowledge_document_versions_workspace_id_id",
        "uq_document_chunks_workspace_id_id",
        "uq_document_chunks_version_index",
        # Phase 6 Upload Operations primary key, check, FK, and unique constraints
        "pk_knowledge_document_upload_operations",
        "ck_knowledge_document_upload_operations_status_valid",
        "ck_knowledge_document_upload_operations_size_bytes_positive",
        "ck_knowledge_document_upload_operations_attempt_count_n_4822",
        "ck_knowledge_document_upload_operations_source_file_sha_ca55",
        "ck_knowledge_document_upload_operations_stored_operatio_6407",
        "ck_knowledge_document_upload_operations_document_versio_9fc8",
        "ck_knowledge_document_upload_operations_completed_opera_e495",
        "ck_knowledge_document_upload_operations_completed_statu_6250",
        "ck_knowledge_document_upload_operations_cleaned_status__6e17",
        "ck_knowledge_document_upload_operations_manual_review_h_9780",
        "ck_knowledge_document_upload_operations_upload_lease_pair",
        "ck_knowledge_document_upload_operations_recovery_lease_pair",
        "ck_knowledge_document_upload_operations_exclusive_active_leases",
        "ck_knowledge_document_upload_operations_terminal_status_15a7",
        "fk_knowledge_document_upload_operations_workspace_id_workspaces",
        "fk_knowledge_document_upload_operations_actor_user_id_users",
        "fk_kdoc_upload_ops_workspace_kb",
        "fk_kdoc_upload_ops_workspace_document",
        "fk_kdoc_upload_ops_workspace_document_version",
        "uq_kdoc_upload_ops_storage_key",
        # Phase 6 Upload Archive primary keys, check, FK, and unique constraints
        "pk_knowledge_document_upload_archive_batches",
        "pk_knowledge_document_upload_archive_items",
        "pk_knowledge_document_upload_archive_events",
        "ck_knowledge_document_upload_archive_batches_archive_ke_4eb0",
        "ck_knowledge_document_upload_archive_batches_archive_sh_0068",
        "ck_knowledge_document_upload_archive_batches_archive_si_482f",
        "ck_knowledge_document_upload_archive_batches_attempt_co_03ba",
        "ck_knowledge_document_upload_archive_batches_format_ver_585c",
        "ck_knowledge_document_upload_archive_batches_item_count_043e",
        "ck_knowledge_document_upload_archive_batches_item_count_2b7e",
        "ck_knowledge_document_upload_archive_batches_manifest_s_4330",
        "ck_knowledge_document_upload_archive_batches_purged_bat_2790",
        "ck_knowledge_document_upload_archive_batches_records_sh_8843",
        "ck_knowledge_document_upload_archive_batches_status_cou_f1b5",
        "ck_knowledge_document_upload_archive_batches_status_valid",
        "ck_knowledge_document_upload_archive_batches_verified_a_634e",
        "ck_knowledge_document_upload_archive_batches_written_ar_a83e",
        "ck_knowledge_document_upload_archive_batches_archive_lease_pair",
        "ck_knowledge_document_upload_archive_batches_manual_rev_64e7",
        "ck_knowledge_document_upload_archive_batches_verificati_5bd0",
        "ck_knowledge_document_upload_archive_items_snapshot_mus_bffe",
        "ck_knowledge_document_upload_archive_items_snapshot_sha_b4df",
        "ck_knowledge_document_upload_archive_events_details_mus_cc6f",
        "ck_knowledge_document_upload_archive_events_event_type__e391",
        "ck_knowledge_document_upload_archive_events_event_type_valid",
        "fk_knowledge_document_upload_archive_batches_created_by_cbc9",
        "fk_knowledge_document_upload_archive_items_batch_id_kno_06e1",
        "fk_knowledge_document_upload_archive_events_actor_user_id_users",
        "fk_knowledge_document_upload_archive_events_batch_id_kn_05c0",
        "uq_kdoc_upload_archive_batches_archive_key",
        "uq_kdoc_upload_archive_items_operation_id",
        # Platform operator primary keys
        "pk_platform_operator_identities",
        "pk_platform_operator_grants",
        "pk_platform_operator_audit_events",
        "pk_knowledge_archive_purge_approvals",
        # Identity constraints
        "uq_platform_operator_identities_issuer_subject",
        "ck_platform_operator_identities_issuer_not_empty",
        "ck_platform_operator_identities_subject_not_empty",
        "fk_platform_operator_identities_user_id_users",
        # Grant constraints
        "uq_platform_operator_grants_user_permission",
        "ck_platform_operator_grants_permission_valid",
        "ck_platform_operator_grants_expiry_after_grant",
        "ck_platform_operator_grants_revocation_fields_consistent",
        "ck_platform_operator_grants_revocation_after_grant",
        "fk_platform_operator_grants_user_id_users",
        "fk_platform_operator_grants_granted_by_user_id_users",
        "fk_platform_operator_grants_revoked_by_user_id_users",
        # Audit constraints
        "ck_platform_operator_audit_events_event_type_valid",
        "ck_platform_operator_audit_events_details_must_be_object",
        "fk_platform_operator_audit_events_actor_user_id_users",
        "fk_platform_operator_audit_events_target_user_id_users",
        # Approval constraints
        "ck_knowledge_archive_purge_approvals_operation_valid",
        "ck_knowledge_archive_purge_approvals_status_valid",
        "ck_knowledge_archive_purge_approvals_request_reason_not_empty",
        "ck_knowledge_archive_purge_approvals_approval_fields_consistent",
        "ck_knowledge_archive_purge_approvals_rejection_fields_c_5c80",
        "ck_knowledge_archive_purge_approvals_revocation_fields__f71e",
        "ck_knowledge_archive_purge_approvals_consumption_fields_0152",
        "ck_knowledge_archive_purge_approvals_expiration_fields__50db",
        "ck_knowledge_archive_purge_approvals_approver_executor__8370",
        "ck_knowledge_archive_purge_approvals_status_fields_consistent",
        "fk_knowledge_archive_purge_approvals_batch_id_knowledge_58a6",
        "fk_knowledge_archive_purge_approvals_requested_by_user_id_users",
        "fk_knowledge_archive_purge_approvals_approved_by_user_id_users",
        "fk_knowledge_archive_purge_approvals_rejected_by_user_id_users",
        "fk_knowledge_archive_purge_approvals_revoked_by_user_id_users",
        "fk_knowledge_archive_purge_approvals_consumed_by_user_id_users",
        # M1 Knowledge Ingestion primary key
        "pk_knowledge_ingestion_jobs",
        # M1 Knowledge Ingestion check constraints
        "ck_knowledge_ingestion_jobs_completed_requires_timestamp",
        "ck_knowledge_ingestion_jobs_dead_letter_requires_timestamp",
        "ck_knowledge_ingestion_jobs_processing_requires_lease",
        "ck_knowledge_ingestion_jobs_processing_requires_started_at",
        "ck_knowledge_ingestion_jobs_retry_wait_requires_schedule",
        "ck_knowledge_ingestion_jobs_non_processing_clears_lease",
        "ck_knowledge_ingestion_jobs_status_valid",
        "ck_knowledge_ingestion_jobs_lease_fields_paired",
        "ck_knowledge_ingestion_jobs_attempt_count_non_negative",
        # M1 Knowledge Ingestion foreign keys
        "fk_kingest_jobs_workspace_document_version",
        "fk_kingest_jobs_workspace_document",
        "fk_knowledge_ingestion_jobs_workspace_id_workspaces",
        # M1 Knowledge Ingestion unique constraint
        "uq_kingest_jobs_workspace_version",
    }
)


async def assert_migration_database(conn) -> None:
    """Strictly assert connected database is supportflow_migration_test before executing any DDL."""
    db_res = await conn.execute(text("SELECT current_database();"))
    current_db = db_res.scalar()
    if current_db != EXPECTED_DATABASE_NAME:
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION: Migration command aborted! "
            f"Connected to '{current_db}' instead of '{EXPECTED_DATABASE_NAME}'."
        )


async def run_alembic_command(engine: AsyncEngine, action: str, target: str) -> None:
    """Execute an Alembic upgrade or downgrade command safely via sync connection routing."""
    async with engine.connect() as conn:
        await assert_migration_database(conn)

        def _do_action(sync_conn):
            # Strict safety verification on the synchronous connection before Alembic DDL execution
            current_db = sync_conn.execute(text("SELECT current_database();")).scalar()
            if current_db != EXPECTED_DATABASE_NAME:
                raise RuntimeError(
                    f"CRITICAL SAFETY VIOLATION: Migration command aborted! "
                    f"Synchronous connection bound to '{current_db}' instead of '{EXPECTED_DATABASE_NAME}'."
                )
            cfg = Config(str(ALEMBIC_INI_PATH))
            cfg.attributes["connection"] = sync_conn
            if action == "upgrade":
                command.upgrade(cfg, target)
            elif action == "downgrade":
                command.downgrade(cfg, target)
            else:
                raise ValueError(f"Unsupported migration action: {action}")

        await conn.run_sync(_do_action)
        await conn.commit()


async def get_current_revision(conn) -> str | None:
    """Query current Alembic revision from alembic_version table."""
    table_check = await conn.execute(
        text("SELECT to_regclass('public.alembic_version');")
    )
    if table_check.scalar() is None:
        return None
    res = await conn.execute(text("SELECT version_num FROM alembic_version;"))
    return res.scalar()


async def get_public_tables(conn) -> set[str]:
    """Retrieve all table names currently present in the public schema."""
    res = await conn.execute(
        text("""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public';
    """)
    )
    return {row[0] for row in res.fetchall()}


async def get_public_indexes(conn) -> set[str]:
    """Retrieve all index names currently present in the public schema."""
    res = await conn.execute(
        text("""
        SELECT indexname
        FROM pg_indexes
        WHERE schemaname = 'public';
    """)
    )
    return {row[0] for row in res.fetchall()}


async def get_public_constraints(conn) -> set[str]:
    """Retrieve all constraint names currently defined in the public schema."""
    res = await conn.execute(
        text("""
        SELECT conname
        FROM pg_constraint
        WHERE connamespace = 'public'::regnamespace;
    """)
    )
    return {row[0] for row in res.fetchall()}


async def get_platform_operator_constraints(conn) -> list[str]:
    """Return actual constraints on the four new platform authorization tables."""
    result = await conn.execute(
        text("""
            SELECT
                table_row.relname,
                constraint_row.conname
            FROM pg_constraint AS constraint_row
            JOIN pg_class AS table_row
                ON table_row.oid = constraint_row.conrelid
            JOIN pg_namespace AS schema_row
                ON schema_row.oid = table_row.relnamespace
            WHERE schema_row.nspname = 'public'
              AND table_row.relname IN (
                  'platform_operator_identities',
                  'platform_operator_grants',
                  'platform_operator_audit_events',
                  'knowledge_archive_purge_approvals'
              )
            ORDER BY table_row.relname, constraint_row.conname;
        """)
    )

    return [f"{row[0]}.{row[1]}" for row in result.fetchall()]


async def get_platform_operator_audit_triggers(conn) -> set[str]:
    """Return user-defined triggers attached to the platform audit table."""
    result = await conn.execute(
        text("""
            SELECT trigger_row.tgname
            FROM pg_trigger AS trigger_row
            JOIN pg_class AS table_row
                ON table_row.oid = trigger_row.tgrelid
            JOIN pg_namespace AS schema_row
                ON schema_row.oid = table_row.relnamespace
            WHERE schema_row.nspname = 'public'
              AND table_row.relname = 'platform_operator_audit_events'
              AND NOT trigger_row.tgisinternal;
        """)
    )
    return {row[0] for row in result.fetchall()}


async def platform_operator_audit_function_exists(conn) -> bool:
    """Check whether the append-only audit trigger function exists."""
    result = await conn.execute(
        text("""
            SELECT to_regprocedure(
                'public.supportflow_reject_platform_operator_audit_event_mutation()'
            ) IS NOT NULL;
        """)
    )
    return bool(result.scalar_one())


@pytest_asyncio.fixture(scope="function")
async def migration_engine() -> AsyncGenerator[AsyncEngine, None]:
    """Provide an AsyncEngine connected strictly to supportflow_migration_test with NullPool.

    Guarantees that on fixture teardown, supportflow_migration_test is restored to head
    revision so that the database remains in a consistent state even on test failures.
    """
    url = get_validated_test_database_url(
        "SUPPORTFLOW_MIGRATION_DATABASE_URL",
        expected_db=EXPECTED_DATABASE_NAME,
    )
    engine = create_async_engine(
        url,
        poolclass=NullPool,
        echo=False,
    )

    async with engine.connect() as conn:
        await assert_migration_database(conn)

    try:
        yield engine
    finally:
        # Always restore supportflow_migration_test to head.
        # Propagate recovery failures so pytest reports an unsafe DB state.
        try:
            await run_alembic_command(engine, "upgrade", "head")
        finally:
            await engine.dispose()


@pytest.mark.asyncio
async def test_migration_downgrade_to_base(migration_engine: AsyncEngine):
    """Test 1: Verify downgrading to base removes all application tables, indexes, and constraints."""
    # Ensure starting at head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        rev_before = await get_current_revision(conn)
        assert rev_before == EXPECTED_HEAD_REVISION

    # Execute downgrade to base
    await run_alembic_command(migration_engine, "downgrade", "base")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)

        # Revision must be at base (alembic_version empty or table dropped)
        rev_after = await get_current_revision(conn)
        assert rev_after is None

        # Verify application tables are completely removed
        tables = await get_public_tables(conn)
        assert "workspaces" not in tables
        assert "users" not in tables
        assert "workspace_memberships" not in tables
        assert "refresh_tokens" not in tables
        assert "customers" not in tables
        assert "orders" not in tables
        assert "order_items" not in tables
        assert "tickets" not in tables
        assert "ticket_messages" not in tables
        assert "ticket_attachments" not in tables

        # Verify custom indexes are removed
        indexes = await get_public_indexes(conn)
        for expected_idx in EXPECTED_INDEXES:
            assert expected_idx not in indexes

        # Verify constraints are removed
        constraints = await get_public_constraints(conn)
        for expected_con in EXPECTED_CONSTRAINTS:
            assert expected_con not in constraints

        # Verify Phase 6 Knowledge Base, upload, and archive tables are removed.
        phase6_tables = {
            "knowledge_bases",
            "knowledge_documents",
            "knowledge_document_versions",
            "document_chunks",
            "knowledge_ingestion_jobs",
            "platform_operator_identities",
            "platform_operator_grants",
            "platform_operator_audit_events",
            "knowledge_archive_purge_approvals",
            "knowledge_document_upload_operations",
            "knowledge_document_upload_archive_batches",
            "knowledge_document_upload_archive_items",
            "knowledge_document_upload_archive_events",
        }
        assert phase6_tables.isdisjoint(tables)

        audit_triggers = await get_platform_operator_audit_triggers(conn)

        assert not (EXPECTED_PLATFORM_OPERATOR_AUDIT_TRIGGERS & audit_triggers)
        assert not await platform_operator_audit_function_exists(conn)


@pytest.mark.asyncio
async def test_migration_upgrade_from_base_to_head(migration_engine: AsyncEngine):
    """Test 2: Verify upgrading from base to head creates all tables, indexes, constraints, and revision."""
    # Ensure starting at base
    await run_alembic_command(migration_engine, "downgrade", "base")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        assert await get_current_revision(conn) is None

    # Execute upgrade to head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)

        # Verify revision equals expected head
        rev = await get_current_revision(conn)
        assert rev == EXPECTED_HEAD_REVISION

        # Verify all tables exist
        tables = await get_public_tables(conn)
        assert EXPECTED_TABLES.issubset(tables)

        # Verify all indexes exist (including functional and partial indexes)
        indexes = await get_public_indexes(conn)
        assert EXPECTED_INDEXES.issubset(indexes)

        # Verify all constraints exist (PK, FK, unique, check constraints)
        constraints = await get_public_constraints(conn)
        missing_constraints = EXPECTED_CONSTRAINTS - constraints

        if missing_constraints:
            actual_platform_constraints = await get_platform_operator_constraints(conn)

            pytest.fail(
                "Missing expected constraints:\n"
                + "\n".join(sorted(missing_constraints))
                + "\n\nActual constraints on new authorization tables:\n"
                + "\n".join(actual_platform_constraints)
            )
        audit_triggers = await get_platform_operator_audit_triggers(conn)

        assert EXPECTED_PLATFORM_OPERATOR_AUDIT_TRIGGERS.issubset(audit_triggers)
        assert await platform_operator_audit_function_exists(conn)


@pytest.mark.asyncio
async def test_knowledge_base_migration_backfills_existing_workspaces(
    migration_engine: AsyncEngine,
) -> None:
    """Verify Phase 6 migration creates a default KB for pre-existing workspaces."""

    previous_revision = "cf7bc0af346c"
    workspace_id = None
    workspace_slug = f"phase6-backfill-{uuid4().hex[:12]}"

    # 1. Return to the revision immediately before Phase 6.
    await run_alembic_command(
        migration_engine,
        "downgrade",
        previous_revision,
    )

    try:
        # 2. Create a workspace using the pre-Phase-6 schema.
        async with migration_engine.begin() as conn:
            await assert_migration_database(conn)

            assert await get_current_revision(conn) == previous_revision

            result = await conn.execute(
                text(
                    """
                    INSERT INTO workspaces (name, slug)
                    VALUES (:name, :slug)
                    RETURNING id
                    """
                ),
                {
                    "name": "Phase 6 Backfill Test",
                    "slug": workspace_slug,
                },
            )

            workspace_id = result.scalar_one()

        # 3. Upgrade to the new Knowledge Base revision.
        await run_alembic_command(
            migration_engine,
            "upgrade",
            EXPECTED_HEAD_REVISION,
        )

        # 4. Verify the existing workspace received its default KB.
        async with migration_engine.connect() as conn:
            await assert_migration_database(conn)

            assert await get_current_revision(conn) == EXPECTED_HEAD_REVISION

            result = await conn.execute(
                text(
                    """
                    SELECT
                        name,
                        slug,
                        description,
                        is_default,
                        deleted_at
                    FROM knowledge_bases
                    WHERE workspace_id = :workspace_id
                      AND is_default = TRUE
                      AND deleted_at IS NULL
                    """
                ),
                {"workspace_id": workspace_id},
            )

            knowledge_base = result.mappings().one()

            assert knowledge_base["name"] == "Default Knowledge Base"
            assert knowledge_base["slug"] == "default"
            assert knowledge_base["description"] == "Primary workspace knowledge base."
            assert knowledge_base["is_default"] is True
            assert knowledge_base["deleted_at"] is None

            # 5. Verify exactly one active default exists.
            count_result = await conn.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM knowledge_bases
                    WHERE workspace_id = :workspace_id
                      AND is_default = TRUE
                      AND deleted_at IS NULL
                    """
                ),
                {"workspace_id": workspace_id},
            )

            assert count_result.scalar_one() == 1

    finally:
        # 6. Always restore the migration-test database to head.
        try:
            await run_alembic_command(
                migration_engine,
                "upgrade",
                EXPECTED_HEAD_REVISION,
            )
        finally:
            # Remove the test workspace and its cascaded Knowledge Base.
            if workspace_id is not None:
                async with migration_engine.begin() as conn:
                    await assert_migration_database(conn)

                    await conn.execute(
                        text("DELETE FROM workspaces WHERE id = :workspace_id"),
                        {"workspace_id": workspace_id},
                    )


@pytest.mark.asyncio
async def test_migration_idempotent_upgrade(migration_engine: AsyncEngine):
    """Test 3: Verify running upgrade head on an already up-to-date database is a safe no-op."""
    # Ensure database is already at head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        initial_rev = await get_current_revision(conn)
        initial_tables = await get_public_tables(conn)
        initial_indexes = await get_public_indexes(conn)
        initial_constraints = await get_public_constraints(conn)

    assert initial_rev == EXPECTED_HEAD_REVISION

    # Re-run upgrade head (idempotent run)
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        post_rev = await get_current_revision(conn)
        post_tables = await get_public_tables(conn)
        post_indexes = await get_public_indexes(conn)
        post_constraints = await get_public_constraints(conn)

    assert post_rev == initial_rev
    assert post_tables == initial_tables
    assert post_indexes == initial_indexes
    assert post_constraints == initial_constraints


@pytest.mark.asyncio
async def test_migration_full_lifecycle(migration_engine: AsyncEngine):
    """Test 4: Exercise the complete downgrade-to-base and upgrade-to-head lifecycle."""
    # Step 1: Ensure initial head state
    await run_alembic_command(migration_engine, "upgrade", "head")

    # Step 2: Full downgrade to base
    await run_alembic_command(migration_engine, "downgrade", "base")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        assert await get_current_revision(conn) is None
        tables_at_base = await get_public_tables(conn)
        assert "workspaces" not in tables_at_base
        assert "users" not in tables_at_base
        assert "workspace_memberships" not in tables_at_base
        assert "refresh_tokens" not in tables_at_base
        assert "customers" not in tables_at_base
        assert "orders" not in tables_at_base
        assert "order_items" not in tables_at_base
        assert "tickets" not in tables_at_base
        assert "ticket_messages" not in tables_at_base
        assert "ticket_attachments" not in tables_at_base
        assert EXPECTED_TABLES.difference({"alembic_version"}).isdisjoint(
            tables_at_base
        )

    # Step 3: Full upgrade back to head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        final_rev = await get_current_revision(conn)
        assert final_rev == EXPECTED_HEAD_REVISION

        final_tables = await get_public_tables(conn)
        assert EXPECTED_TABLES.issubset(final_tables)

        final_indexes = await get_public_indexes(conn)
        assert EXPECTED_INDEXES.issubset(final_indexes)

        final_constraints = await get_public_constraints(conn)
        missing_constraints = EXPECTED_CONSTRAINTS - final_constraints

        if missing_constraints:
            actual_platform_constraints = await get_platform_operator_constraints(conn)

            pytest.fail(
                "Missing expected constraints:\n"
                + "\n".join(sorted(missing_constraints))
                + "\n\nActual constraints on new authorization tables:\n"
                + "\n".join(actual_platform_constraints)
            )
        audit_triggers = await get_platform_operator_audit_triggers(conn)

        assert EXPECTED_PLATFORM_OPERATOR_AUDIT_TRIGGERS.issubset(audit_triggers)
        assert await platform_operator_audit_function_exists(conn)

        # Verify newly restored schema is fully writable and operational
        insert_res = await conn.execute(
            text("""
            INSERT INTO workspaces (name, slug)
            VALUES ('Lifecycle Corp', 'lifecycle-corp')
            RETURNING id;
        """)
        )
        ws_id = insert_res.scalar_one()
        assert ws_id is not None

        # Clean up inserted record
        await conn.execute(
            text("DELETE FROM workspaces WHERE id = :id;"), {"id": ws_id}
        )
        await conn.commit()


@pytest.mark.asyncio
async def test_migration_upgrade_with_existing_users_backfill(
    migration_engine: AsyncEngine,
):
    """Verify auth migration safely backfills pre-existing user records."""
    legacy_email = f"legacy-{uuid4().hex}@example.com"
    legacy_full_name = "Legacy Pre-Auth User"

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)

    # 1. Downgrade to the pre-auth schema.
    await run_alembic_command(migration_engine, "downgrade", "a6a859a6737c")

    try:
        async with migration_engine.begin() as conn:
            await assert_migration_database(conn)

            assert await get_current_revision(conn) == "a6a859a6737c"

            # Insert only the test's own legacy user.
            await conn.execute(
                text(
                    """
                    INSERT INTO users (email, full_name)
                    VALUES (:email, :full_name)
                    """
                ),
                {
                    "email": legacy_email,
                    "full_name": legacy_full_name,
                },
            )

        # 2. Upgrade to the auth revision.
        await run_alembic_command(migration_engine, "upgrade", AUTH_REVISION)

        # 3. Verify the existing user was safely backfilled.
        async with migration_engine.connect() as conn:
            await assert_migration_database(conn)

            assert await get_current_revision(conn) == AUTH_REVISION

            result = await conn.execute(
                text(
                    """
                    SELECT email, full_name, hashed_password,
                           is_verified, last_login_at
                    FROM users
                    WHERE email = :email
                    """
                ),
                {"email": legacy_email},
            )

            row = result.fetchone()

            assert row is not None
            assert row[0] == legacy_email
            assert row[1] == legacy_full_name
            assert (
                row[2]
                == "$argon2id$v=19$m=65536,t=3,p=1$unusable_password_hash_placeholder"
            )
            assert row[3] is False
            assert row[4] is None

        # 4. Downgrade and verify the original user record is preserved.
        await run_alembic_command(
            migration_engine,
            "downgrade",
            "a6a859a6737c",
        )

        async with migration_engine.connect() as conn:
            await assert_migration_database(conn)

            result = await conn.execute(
                text(
                    """
                    SELECT email, full_name
                    FROM users
                    WHERE email = :email
                    """
                ),
                {"email": legacy_email},
            )

            row = result.fetchone()

            assert row is not None
            assert row[0] == legacy_email
            assert row[1] == legacy_full_name

    finally:
        # Always attempt to restore the migration-test database to head.
        try:
            await run_alembic_command(
                migration_engine,
                "upgrade",
                EXPECTED_HEAD_REVISION,
            )
        finally:
            # Remove only the user created by this test.
            async with migration_engine.begin() as conn:
                await assert_migration_database(conn)

                await conn.execute(
                    text("DELETE FROM users WHERE email = :email"),
                    {"email": legacy_email},
                )


@pytest.mark.asyncio
async def test_migration_upgrade_downgrade_and_manual_review_guard_on_test_db(
    migration_engine: AsyncEngine,
) -> None:
    """Verify downgrade aborts on MANUAL_REVIEW and round-trips safely inside a rolled-back tx."""

    # Ensure the dedicated migration database starts at the current head.
    await run_alembic_command(
        migration_engine,
        "upgrade",
        EXPECTED_HEAD_REVISION,
    )

    async with migration_engine.connect() as conn:
        trans = await conn.begin()
        try:

            def _verify_migration_cycle(sync_conn) -> None:
                current_db = sync_conn.execute(
                    text("SELECT current_database();")
                ).scalar()
                assert current_db == EXPECTED_DATABASE_NAME

                cfg = Config(str(ALEMBIC_INI_PATH))
                cfg.attributes["connection"] = sync_conn

                head_rev = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version;")
                ).scalar_one()
                assert head_rev == EXPECTED_HEAD_REVISION

                # Seed a workspace, KB, and MANUAL_REVIEW operation inside the transaction.
                ws_id = uuid4()
                kb_id = uuid4()
                op_id = uuid4()
                suffix = uuid4().hex[:10]

                sync_conn.execute(
                    text(
                        "INSERT INTO workspaces (id, name, slug) "
                        "VALUES (:id, 'Mig Guard WS', :slug)"
                    ),
                    {"id": ws_id, "slug": f"mig-ws-{suffix}"},
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO knowledge_bases (id, workspace_id, name, slug) "
                        "VALUES (:id, :ws_id, 'Mig Guard KB', :slug)"
                    ),
                    {"id": kb_id, "ws_id": ws_id, "slug": f"mig-kb-{suffix}"},
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO knowledge_document_upload_operations "
                        "(id, workspace_id, knowledge_base_id, storage_key, "
                        "original_filename, mime_type, size_bytes, status) "
                        "VALUES (:id, :ws_id, :kb_id, :key, 'doc.pdf', "
                        "'application/pdf', 128, 'manual_review')"
                    ),
                    {
                        "id": op_id,
                        "ws_id": ws_id,
                        "kb_id": kb_id,
                        "key": f"knowledge-documents/{op_id.hex}",
                    },
                )

                # Downgrade must refuse to discard MANUAL_REVIEW rows.
                sp = sync_conn.begin_nested()
                with pytest.raises(RuntimeError, match="manual_review"):
                    command.downgrade(
                        cfg,
                        UPLOAD_OPERATION_PREVIOUS_REVISION,
                    )
                sp.rollback()

                # Verify the MANUAL_REVIEW row survived intact.
                status_val = sync_conn.execute(
                    text(
                        "SELECT status FROM knowledge_document_upload_operations "
                        "WHERE id = :id"
                    ),
                    {"id": op_id},
                ).scalar_one()
                assert status_val == "manual_review"

                # Remove the test row before the successful downgrade.
                sync_conn.execute(
                    text(
                        "DELETE FROM knowledge_document_upload_operations "
                        "WHERE id = :id"
                    ),
                    {"id": op_id},
                )

                command.downgrade(
                    cfg,
                    UPLOAD_OPERATION_PREVIOUS_REVISION,
                )

                downgraded_rev = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version;")
                ).scalar_one()
                assert downgraded_rev == UPLOAD_OPERATION_PREVIOUS_REVISION

                cols_after_down = {
                    row[0]
                    for row in sync_conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' "
                            "AND table_name = 'knowledge_document_upload_operations'"
                        )
                    ).fetchall()
                }
                assert "upload_lease_token" not in cols_after_down
                assert "recovery_lease_token" not in cols_after_down

                command.upgrade(cfg, EXPECTED_HEAD_REVISION)

                upgraded_rev = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version;")
                ).scalar_one()
                assert upgraded_rev == EXPECTED_HEAD_REVISION

                cols_after_up = {
                    row[0]
                    for row in sync_conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' "
                            "AND table_name = 'knowledge_document_upload_operations'"
                        )
                    ).fetchall()
                }
                assert {
                    "upload_lease_token",
                    "upload_lease_expires_at",
                    "recovery_lease_token",
                    "recovery_lease_expires_at",
                }.issubset(cols_after_up)

            await conn.run_sync(_verify_migration_cycle)
        finally:
            # Roll back test data and transactional schema changes.
            await trans.rollback()


@pytest.mark.asyncio
async def test_platform_operator_audit_events_are_append_only(
    migration_engine: AsyncEngine,
) -> None:
    """Verify PostgreSQL rejects UPDATE, DELETE, and TRUNCATE on audit events."""

    await run_alembic_command(
        migration_engine,
        "upgrade",
        EXPECTED_HEAD_REVISION,
    )

    actor_user_id = uuid4()
    audit_event_id = uuid4()
    test_email = f"audit-trigger-{uuid4().hex}@example.com"

    async with migration_engine.connect() as conn:
        transaction = await conn.begin()

        try:
            await assert_migration_database(conn)

            # Create a temporary actor user for the audit event.
            await conn.execute(
                text("""
                    INSERT INTO users (
                        id,
                        email,
                        full_name,
                        hashed_password,
                        is_active,
                        is_verified
                    )
                    VALUES (
                        :id,
                        :email,
                        :full_name,
                        :hashed_password,
                        TRUE,
                        TRUE
                    );
                """),
                {
                    "id": actor_user_id,
                    "email": test_email,
                    "full_name": "Audit Trigger Test User",
                    "hashed_password": (
                        "$argon2id$v=19$m=65536,t=3,p=1$"
                        "unusable_password_hash_placeholder"
                    ),
                },
            )

            # INSERT must be allowed.
            await conn.execute(
                text("""
                    INSERT INTO platform_operator_audit_events (
                        id,
                        actor_user_id,
                        event_type,
                        details
                    )
                    VALUES (
                        :id,
                        :actor_user_id,
                        'identity_linked',
                        CAST(:details AS jsonb)
                    );
                """),
                {
                    "id": audit_event_id,
                    "actor_user_id": actor_user_id,
                    "details": '{"purpose": "append-only-test"}',
                },
            )

            # Each failed operation is isolated inside a savepoint.
            async def assert_mutation_rejected(
                statement: str,
                params: dict[str, object] | None = None,
            ) -> None:
                with pytest.raises(DBAPIError) as exc_info:
                    async with conn.begin_nested():
                        await conn.execute(
                            text(statement),
                            params or {},
                        )

                assert "platform_operator_audit_events is append-only" in str(
                    exc_info.value.orig
                )

            # UPDATE must be rejected.
            await assert_mutation_rejected(
                """
                UPDATE platform_operator_audit_events
                SET details = '{"tampered": true}'::jsonb
                WHERE id = :event_id;
                """,
                {"event_id": audit_event_id},
            )

            # DELETE must be rejected.
            await assert_mutation_rejected(
                """
                DELETE FROM platform_operator_audit_events
                WHERE id = :event_id;
                """,
                {"event_id": audit_event_id},
            )

            # TRUNCATE must be rejected.
            await assert_mutation_rejected(
                "TRUNCATE TABLE platform_operator_audit_events;"
            )

            # Verify the original audit record remains unchanged.
            result = await conn.execute(
                text("""
                    SELECT actor_user_id, event_type, details
                    FROM platform_operator_audit_events
                    WHERE id = :event_id;
                """),
                {"event_id": audit_event_id},
            )

            event = result.mappings().one()

            assert event["actor_user_id"] == actor_user_id
            assert event["event_type"] == "identity_linked"
            assert event["details"] == {"purpose": "append-only-test"}

        finally:
            # Roll back both the temporary user and audit event.
            await transaction.rollback()


@pytest.mark.asyncio
async def test_knowledge_ingestion_downgrade_guard_and_round_trip(
    migration_engine: AsyncEngine,
) -> None:
    """Verify M1 downgrade blocks embedding records and round-trips safely."""

    await run_alembic_command(
        migration_engine,
        "upgrade",
        EXPECTED_HEAD_REVISION,
    )

    workspace_id = uuid4()
    knowledge_base_id = uuid4()
    document_id = uuid4()
    version_id = uuid4()
    suffix = uuid4().hex[:12]

    async with migration_engine.connect() as conn:
        transaction = await conn.begin()

        try:

            def _verify_m1_migration_cycle(sync_conn) -> None:
                current_db = sync_conn.execute(
                    text("SELECT current_database()")
                ).scalar_one()

                assert current_db == EXPECTED_DATABASE_NAME

                cfg = Config(str(ALEMBIC_INI_PATH))
                cfg.attributes["connection"] = sync_conn

                # Create the minimum valid records needed for the guard.
                sync_conn.execute(
                    text(
                        """
                        INSERT INTO workspaces (id, name, slug)
                        VALUES (:id, :name, :slug)
                        """
                    ),
                    {
                        "id": workspace_id,
                        "name": "M1 Migration Test",
                        "slug": f"m1-test-{suffix}",
                    },
                )

                sync_conn.execute(
                    text(
                        """
                        INSERT INTO knowledge_bases (
                            id, workspace_id, name, slug
                        )
                        VALUES (:id, :workspace_id, :name, :slug)
                        """
                    ),
                    {
                        "id": knowledge_base_id,
                        "workspace_id": workspace_id,
                        "name": "M1 Test KB",
                        "slug": f"m1-kb-{suffix}",
                    },
                )

                sync_conn.execute(
                    text(
                        """
                        INSERT INTO knowledge_documents (
                            id,
                            workspace_id,
                            knowledge_base_id,
                            display_id,
                            title,
                            slug,
                            category
                        )
                        VALUES (
                            :id,
                            :workspace_id,
                            :kb_id,
                            :display_id,
                            'M1 Test Document',
                            :slug,
                            'general'
                        )
                        """
                    ),
                    {
                        "id": document_id,
                        "workspace_id": workspace_id,
                        "kb_id": knowledge_base_id,
                        "display_id": f"M1-{suffix}",
                        "slug": f"m1-document-{suffix}",
                    },
                )

                sync_conn.execute(
                    text(
                        """
                        INSERT INTO knowledge_document_versions (
                            id,
                            workspace_id,
                            document_id,
                            version_number,
                            version_label,
                            source_type,
                            extracted_text,
                            extracted_text_sha256,
                            processing_status
                        )
                        VALUES (
                            :id,
                            :workspace_id,
                            :document_id,
                            1,
                            'v1',
                            'editor',
                            'M1 migration guard test content',
                            :sha256,
                            'embedding'
                        )
                        """
                    ),
                    {
                        "id": version_id,
                        "workspace_id": workspace_id,
                        "document_id": document_id,
                        "sha256": "a" * 64,
                    },
                )

                # Attempt downgrade. It must refuse before modifying the schema.
                savepoint = sync_conn.begin_nested()

                with pytest.raises(
                    RuntimeError,
                    match="processing_status='embedding'",
                ):
                    command.downgrade(
                        cfg,
                        "2716fb578ab5",
                    )

                savepoint.rollback()

                # Verify M1 migration is still applied.
                revision = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()

                assert revision == EXPECTED_HEAD_REVISION

                table_exists = sync_conn.execute(
                    text(
                        "SELECT to_regclass("
                        "'public.knowledge_ingestion_jobs'"
                        ") IS NOT NULL"
                    )
                ).scalar_one()

                assert table_exists is True

                # Resolve the embedding state.
                sync_conn.execute(
                    text(
                        """
                        UPDATE knowledge_document_versions
                        SET processing_status = 'pending'
                        WHERE id = :version_id
                        """
                    ),
                    {"version_id": version_id},
                )

                # Downgrade should now succeed.
                command.downgrade(
                    cfg,
                    "2716fb578ab5",
                )

                revision = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()

                assert revision == "2716fb578ab5"

                table_exists = sync_conn.execute(
                    text(
                        "SELECT to_regclass("
                        "'public.knowledge_ingestion_jobs'"
                        ") IS NOT NULL"
                    )
                ).scalar_one()

                assert table_exists is False

                constraint_definition = sync_conn.execute(
                    text(
                        """
                        SELECT pg_get_constraintdef(oid)
                        FROM pg_constraint
                        WHERE conrelid =
                            'public.knowledge_document_versions'::regclass
                          AND conname =
                            'ck_knowledge_document_versions_processing_status_valid'
                        """
                    )
                ).scalar_one()

                assert "embedding" not in constraint_definition

                # Re-apply M1.
                command.upgrade(
                    cfg,
                    EXPECTED_HEAD_REVISION,
                )

                revision = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()

                assert revision == EXPECTED_HEAD_REVISION

                table_exists = sync_conn.execute(
                    text(
                        "SELECT to_regclass("
                        "'public.knowledge_ingestion_jobs'"
                        ") IS NOT NULL"
                    )
                ).scalar_one()

                assert table_exists is True

                constraint_definition = sync_conn.execute(
                    text(
                        """
                        SELECT pg_get_constraintdef(oid)
                        FROM pg_constraint
                        WHERE conrelid =
                            'public.knowledge_document_versions'::regclass
                          AND conname =
                            'ck_knowledge_document_versions_processing_status_valid'
                        """
                    )
                ).scalar_one()

                assert "embedding" in constraint_definition

            await conn.run_sync(_verify_m1_migration_cycle)

        finally:
            # Restore all test data and schema changes.
            await transaction.rollback()


@pytest.mark.asyncio
async def test_m2_chunk_embeddings_migration_lifecycle_and_existing_rows(
    migration_engine: AsyncEngine,
) -> None:
    """Verify 8a3c1f4e9b2d upgrade preserves existing rows, adds vector schema, and downgrades/re-upgrades cleanly."""
    cfg = Config(str(ALEMBIC_INI_PATH))

    async with migration_engine.connect() as conn:
        transaction = await conn.begin()
        try:

            def _verify_m2_migration_cycle(sync_conn) -> None:
                cfg.attributes["connection"] = sync_conn
                command.upgrade(cfg, EXPECTED_HEAD_REVISION)

                # Downgrade to M1 head (59e679fd085f) to simulate pre-Batch-2 state.
                command.downgrade(cfg, "59e679fd085f")
                assert (
                    sync_conn.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar_one()
                    == "59e679fd085f"
                )

                # Seed an existing DocumentChunk row prior to Batch 2 upgrade.
                suffix = uuid4().hex[:12]
                ws_id = uuid4()
                kb_id = uuid4()
                doc_id = uuid4()
                ver_id = uuid4()
                chunk_id = uuid4()
                chunk_text = "Pre-existing chunk before vector migration"

                sync_conn.execute(
                    text(
                        "INSERT INTO workspaces (id, name, slug) "
                        "VALUES (:id, :name, :slug)"
                    ),
                    {"id": ws_id, "name": f"M2 WS {suffix}", "slug": f"m2-ws-{suffix}"},
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO knowledge_bases (id, workspace_id, name, slug) "
                        "VALUES (:id, :ws_id, :name, :slug)"
                    ),
                    {
                        "id": kb_id,
                        "ws_id": ws_id,
                        "name": f"M2 KB {suffix}",
                        "slug": f"m2-kb-{suffix}",
                    },
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO knowledge_documents "
                        "(id, workspace_id, knowledge_base_id, display_id, title, slug, category) "
                        "VALUES (:id, :ws_id, :kb_id, :display_id, 'M2 Doc', :slug, 'General')"
                    ),
                    {
                        "id": doc_id,
                        "ws_id": ws_id,
                        "kb_id": kb_id,
                        "display_id": f"M2-{suffix[:6].upper()}",
                        "slug": f"m2-doc-{suffix}",
                    },
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO knowledge_document_versions "
                        "(id, workspace_id, document_id, version_number, version_label, "
                        "source_type, extracted_text, extracted_text_sha256, processing_status) "
                        "VALUES (:id, :ws_id, :doc_id, 1, 'v1', 'editor', :txt, :sha, 'pending')"
                    ),
                    {
                        "id": ver_id,
                        "ws_id": ws_id,
                        "doc_id": doc_id,
                        "txt": chunk_text,
                        "sha": "b" * 64,
                    },
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO document_chunks "
                        "(id, workspace_id, document_id, version_id, chunk_index, "
                        "content, token_count, char_length) "
                        "VALUES (:id, :ws_id, :doc_id, :ver_id, 0, :content, 6, :clen)"
                    ),
                    {
                        "id": chunk_id,
                        "ws_id": ws_id,
                        "doc_id": doc_id,
                        "ver_id": ver_id,
                        "content": chunk_text,
                        "clen": len(chunk_text),
                    },
                )

                # Upgrade to Batch 2 head (8a3c1f4e9b2d).
                command.upgrade(cfg, EXPECTED_HEAD_REVISION)
                assert (
                    sync_conn.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar_one()
                    == EXPECTED_HEAD_REVISION
                )

                # Existing row survives with NULL embedding and NULL embedding_model.
                row = sync_conn.execute(
                    text(
                        "SELECT embedding, embedding_model "
                        "FROM document_chunks WHERE id = :id"
                    ),
                    {"id": chunk_id},
                ).one()
                assert row[0] is None
                assert row[1] is None

                # Verify HNSW index and pairing constraint exist.
                idx_def = sync_conn.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes "
                        "WHERE schemaname = 'public' AND tablename = 'document_chunks' "
                        "AND indexname = 'ix_document_chunks_embedding_hnsw'"
                    )
                ).scalar_one()
                assert "USING hnsw" in idx_def
                assert "vector_cosine_ops" in idx_def

                ck_exists = sync_conn.execute(
                    text(
                        "SELECT EXISTS ("
                        "SELECT 1 FROM pg_constraint "
                        "WHERE conrelid = 'public.document_chunks'::regclass "
                        "AND conname = 'ck_document_chunks_embedding_metadata_paired'"
                        ")"
                    )
                ).scalar_one()
                assert ck_exists is True

                # Downgrade removes only Batch 2 objects and preserves vector extension.
                command.downgrade(cfg, "59e679fd085f")
                cols = set(
                    sync_conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'document_chunks'"
                        )
                    )
                    .scalars()
                    .all()
                )
                assert "embedding" not in cols
                assert "embedding_model" not in cols
                assert (
                    sync_conn.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
                        )
                    ).scalar_one()
                    is True
                )

                # Re-upgrade succeeds.
                command.upgrade(cfg, EXPECTED_HEAD_REVISION)
                assert (
                    sync_conn.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar_one()
                    == EXPECTED_HEAD_REVISION
                )

            await conn.run_sync(_verify_m2_migration_cycle)
        finally:
            await transaction.rollback()
