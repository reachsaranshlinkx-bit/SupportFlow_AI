"""Knowledge document upload service.

Coordinates file validation, durable upload-operation tracking with fenced
upload leases, private storage, and database persistence.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import timedelta
from typing import BinaryIO
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.db.session import async_session_factory
from app.models.knowledge import (
    SHA256_REGEX,
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_ingestion import (
    KnowledgeIngestionJob,
    KnowledgeIngestionJobStatus,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.schemas.knowledge import (
    KnowledgeDocumentUploadForm,
    KnowledgeDocumentUploadResponse,
    KnowledgeDocumentVersionResponse,
)
from app.services.document_validation import validate_upload
from app.services.knowledge_upload_metrics import (
    log_structured_event,
    record_counter_safe,
    record_duration_safe,
)
from app.services.storage import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import StorageIntegrityError, StorageOperationError

logger = logging.getLogger("supportflow.knowledge_upload")

STORAGE_NAMESPACE = "knowledge-documents"
UPLOAD_CHUNK_SIZE = 1024 * 1024

SLUG_UNIQUE_CONSTRAINT = "uq_knowledge_documents_workspace_id_lower_slug"


class KnowledgeBaseNotFoundError(Exception):
    """The requested active Knowledge Base does not belong to this workspace."""


class DuplicateDocumentSlugError(Exception):
    """Another active document already uses this slug in the workspace."""


class UploadLeaseLostError(Exception):
    """The upload request lost or expired its active operation lease."""


async def _read_upload_chunks(
    stream: BinaryIO,
) -> AsyncIterator[bytes]:
    """Read a seekable upload stream without blocking the event loop."""

    while True:
        chunk = await asyncio.to_thread(
            stream.read,
            UPLOAD_CHUNK_SIZE,
        )

        if not chunk:
            break

        yield chunk


def _get_constraint_name(exc: IntegrityError) -> str | None:
    """Extract the database constraint name across common PostgreSQL drivers."""

    original = getattr(exc, "orig", None)
    if original is None:
        return None

    diagnostic = getattr(original, "diag", None)
    driver_exc = getattr(original, "driver_exception", None) or getattr(
        original, "__cause__", None
    )
    if diagnostic is None and driver_exc is not None:
        diagnostic = getattr(driver_exc, "diag", None)

    return (
        getattr(original, "constraint_name", None)
        or (
            getattr(diagnostic, "constraint_name", None)
            if diagnostic is not None
            else None
        )
        or (
            getattr(driver_exc, "constraint_name", None)
            if driver_exc is not None
            else None
        )
    )


def _translate_duplicate_slug_error(exc: Exception) -> None:
    """Translate workspace-scoped active slug uniqueness failures."""

    if (
        isinstance(exc, IntegrityError)
        and _get_constraint_name(exc) == SLUG_UNIQUE_CONSTRAINT
    ):
        raise DuplicateDocumentSlugError(
            "An active document with this slug already exists."
        ) from exc


async def _safe_rollback(db: AsyncSession) -> None:
    """Roll back the request session without swallowing cancellation."""

    try:
        await db.rollback()
    except Exception:
        logger.exception("Database rollback failed during document upload.")


def _resolve_lease_timings(
    *,
    upload_lease_seconds: float | None,
    upload_heartbeat_interval_seconds: float | None,
) -> tuple[float, float]:
    lease_seconds = (
        float(settings.UPLOAD_LEASE_SECONDS)
        if upload_lease_seconds is None
        else float(upload_lease_seconds)
    )
    if lease_seconds <= 0:
        raise ValueError("upload_lease_seconds must be positive.")

    heartbeat_seconds = (
        float(settings.UPLOAD_HEARTBEAT_INTERVAL_SECONDS)
        if upload_heartbeat_interval_seconds is None
        else float(upload_heartbeat_interval_seconds)
    )
    if heartbeat_seconds <= 0:
        raise ValueError("upload_heartbeat_interval_seconds must be positive.")
    if heartbeat_seconds >= lease_seconds:
        raise ValueError(
            "upload_heartbeat_interval_seconds must be shorter than upload_lease_seconds."
        )

    return lease_seconds, heartbeat_seconds


async def _mark_cleanup_pending(
    *,
    operation_id: UUID,
    workspace_id: UUID,
    upload_lease_token: UUID,
    error: Exception,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> None:
    """Mark a failed upload as CLEANUP_PENDING when still fenced to this upload.

    Relinquishes upload lease ownership atomically and never overwrites a
    recovery worker's claim or COMPLETED/CLEANED state. Preserves the durable
    operation if the fresh-session database update fails.
    """

    error_code = type(error).__name__[:128]
    factory = session_factory or async_session_factory

    stmt = (
        update(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.id == operation_id,
            KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
            KnowledgeDocumentUploadOperation.status.in_(
                (
                    KnowledgeDocumentUploadOperationStatus.PREPARED,
                    KnowledgeDocumentUploadOperationStatus.STORED,
                )
            ),
            KnowledgeDocumentUploadOperation.upload_lease_token == upload_lease_token,
            KnowledgeDocumentUploadOperation.recovery_lease_token.is_(None),
        )
        .values(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            last_error_code=error_code,
            upload_lease_token=None,
            upload_lease_expires_at=None,
            updated_at=func.now(),
        )
        .returning(KnowledgeDocumentUploadOperation.id)
    )

    try:
        async with factory() as session:
            result = await session.execute(stmt)
            updated_id = result.scalar_one_or_none()
            if updated_id is None:
                await session.rollback()
                logger.info(
                    "Skipped marking cleanup_pending because upload no longer owns lease or already resolved.",
                    extra={"operation_id": str(operation_id)},
                )
                return
            await session.commit()
    except Exception:
        logger.exception(
            "Failed to mark upload operation cleanup_pending; "
            "preserving durable operation for recovery.",
            extra={
                "operation_id": str(operation_id),
                "error_code": error_code,
            },
        )


async def _verify_operation_completed(
    *,
    operation_id: UUID,
    workspace_id: UUID,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> bool:
    """Check via a fresh session whether an uncertain final commit reached COMPLETED."""

    factory = session_factory or async_session_factory
    try:
        async with factory() as session:
            result = await session.execute(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == operation_id,
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
                )
            )
            operation = result.scalar_one_or_none()

            if operation is None:
                return False

            return operation.status == KnowledgeDocumentUploadOperationStatus.COMPLETED
    except Exception:
        logger.exception(
            "Failed to verify upload operation after final commit error; "
            "preserving stored file and durable operation.",
            extra={"operation_id": str(operation_id)},
        )
        return False


def _verify_stored_object(
    *,
    stored: StoredObjectMetadata,
    expected_storage_key: str,
    expected_size_bytes: int,
) -> None:
    """Verify storage returned the preallocated key, exact size and valid SHA-256."""

    if stored.storage_key != expected_storage_key:
        raise StorageIntegrityError(
            "Stored object key does not match preallocated operation storage key."
        )

    if stored.size_bytes != expected_size_bytes:
        raise StorageIntegrityError(
            "Stored file size does not match validated upload size."
        )

    if not isinstance(stored.sha256, str) or not SHA256_REGEX.fullmatch(stored.sha256):
        raise StorageIntegrityError("Stored file checksum is missing or invalid.")


async def _renew_upload_lease_once(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    operation_id: UUID,
    workspace_id: UUID,
    upload_lease_token: UUID,
    lease_seconds: float,
) -> bool:
    """Extend upload_lease_expires_at atomically; return False if ownership was lost."""

    stmt = (
        update(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.id == operation_id,
            KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
            KnowledgeDocumentUploadOperation.status
            == KnowledgeDocumentUploadOperationStatus.PREPARED,
            KnowledgeDocumentUploadOperation.upload_lease_token == upload_lease_token,
            KnowledgeDocumentUploadOperation.upload_lease_expires_at > func.now(),
            KnowledgeDocumentUploadOperation.recovery_lease_token.is_(None),
        )
        .values(
            upload_lease_expires_at=func.now() + timedelta(seconds=lease_seconds),
            updated_at=func.now(),
        )
        .returning(KnowledgeDocumentUploadOperation.id)
    )

    async with session_factory() as session:
        result = await session.execute(stmt)
        if result.scalar_one_or_none() is None:
            await session.rollback()
            return False
        await session.commit()
        return True


async def _run_upload_lease_heartbeat(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    operation_id: UUID,
    workspace_id: UUID,
    upload_lease_token: UUID,
    lease_seconds: float,
    heartbeat_interval_seconds: float,
    stop_event: asyncio.Event,
    lease_lost_event: asyncio.Event,
) -> None:
    """Periodically renew the active upload lease while storage.put() runs."""

    while not stop_event.is_set():
        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=heartbeat_interval_seconds,
            )
            return
        except TimeoutError:
            pass

        try:
            renewed = await _renew_upload_lease_once(
                session_factory=session_factory,
                operation_id=operation_id,
                workspace_id=workspace_id,
                upload_lease_token=upload_lease_token,
                lease_seconds=lease_seconds,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "Upload lease heartbeat update failed transiently.",
                extra={"operation_id": str(operation_id)},
            )
            continue

        if not renewed:
            logger.warning(
                "Upload lease ownership lost during storage write.",
                extra={"operation_id": str(operation_id)},
            )
            lease_lost_event.set()
            return


async def _store_with_upload_heartbeat(
    *,
    storage: StorageBackend,
    upload_stream: BinaryIO,
    storage_key: str,
    max_file_bytes: int,
    session_factory: async_sessionmaker[AsyncSession],
    operation_id: UUID,
    workspace_id: UUID,
    upload_lease_token: UUID,
    lease_seconds: float,
    heartbeat_interval_seconds: float,
) -> StoredObjectMetadata:
    """Execute storage.put() while renewing the upload lease and guarding against loss."""

    stop_event = asyncio.Event()
    lease_lost_event = asyncio.Event()

    put_task = asyncio.create_task(
        storage.put(
            _read_upload_chunks(upload_stream),
            namespace=STORAGE_NAMESPACE,
            storage_key=storage_key,
            max_bytes=max_file_bytes,
        )
    )
    lease_lost_task = asyncio.create_task(lease_lost_event.wait())
    heartbeat_task = asyncio.create_task(
        _run_upload_lease_heartbeat(
            session_factory=session_factory,
            operation_id=operation_id,
            workspace_id=workspace_id,
            upload_lease_token=upload_lease_token,
            lease_seconds=lease_seconds,
            heartbeat_interval_seconds=heartbeat_interval_seconds,
            stop_event=stop_event,
            lease_lost_event=lease_lost_event,
        )
    )

    try:
        done, _ = await asyncio.wait(
            {put_task, lease_lost_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if lease_lost_task in done and put_task not in done:
            put_task.cancel()
            with suppress(asyncio.CancelledError):
                await put_task
            raise UploadLeaseLostError(
                "Upload lease ownership was lost while storing uploaded file."
            )

        stored = await put_task
        if lease_lost_event.is_set():
            raise UploadLeaseLostError(
                "Upload lease ownership was lost while storing uploaded file."
            )
        return stored
    finally:
        stop_event.set()
        for task in (lease_lost_task, heartbeat_task):
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if not put_task.done():
            put_task.cancel()
            with suppress(asyncio.CancelledError):
                await put_task


async def create_uploaded_knowledge_document(
    *,
    db: AsyncSession,
    storage: StorageBackend,
    workspace_id: UUID,
    knowledge_base_id: UUID,
    actor_user_id: UUID,
    upload_stream: BinaryIO,
    original_filename: str | None,
    form: KnowledgeDocumentUploadForm,
    max_file_bytes: int,
    upload_lease_seconds: float | None = None,
    upload_heartbeat_interval_seconds: float | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> KnowledgeDocumentUploadResponse:
    """Validate, track, store and persist a new Knowledge Base document."""

    resolved_lease_seconds, resolved_heartbeat_seconds = _resolve_lease_timings(
        upload_lease_seconds=upload_lease_seconds,
        upload_heartbeat_interval_seconds=upload_heartbeat_interval_seconds,
    )
    resolved_session_factory = session_factory or async_session_factory
    started_at = time.monotonic()

    # Step 1: Validate the upload before creating any operation or storing data.
    try:
        validated = await asyncio.to_thread(
            validate_upload,
            upload_stream,
            original_filename=original_filename,
            max_bytes=max_file_bytes,
        )
    except Exception as exc:
        record_counter_safe(
            "knowledge_document_upload_total",
            labels={"outcome": "failure", "error_class": type(exc).__name__},
        )
        raise

    # Step 2: Verify the Knowledge Base belongs to the authenticated workspace
    # and is active before creating an upload operation.
    statement = select(KnowledgeBase).where(
        KnowledgeBase.id == knowledge_base_id,
        KnowledgeBase.workspace_id == workspace_id,
        KnowledgeBase.deleted_at.is_(None),
    )

    result = await db.execute(statement)
    knowledge_base = result.scalar_one_or_none()

    if knowledge_base is None:
        record_counter_safe(
            "knowledge_document_upload_total",
            labels={"outcome": "failure", "error_class": "KnowledgeBaseNotFoundError"},
        )
        raise KnowledgeBaseNotFoundError("Knowledge Base not found.")

    # Step 3: Allocate operation identity, deterministic storage key, and explicit
    # upload lease, then commit PREPARED before writing any object to storage.
    operation_id = uuid4()
    upload_lease_token = uuid4()
    storage_key = f"{STORAGE_NAMESPACE}/{operation_id.hex}"
    lease_expires_at = func.now() + timedelta(seconds=resolved_lease_seconds)

    operation = KnowledgeDocumentUploadOperation(
        id=operation_id,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        actor_user_id=actor_user_id,
        document_id=None,
        version_id=None,
        storage_key=storage_key,
        original_filename=validated.sanitized_filename,
        mime_type=validated.mime_type,
        size_bytes=validated.size_bytes,
        source_file_sha256=None,
        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
        upload_lease_token=upload_lease_token,
        upload_lease_expires_at=lease_expires_at,
        recovery_lease_token=None,
        recovery_lease_expires_at=None,
    )
    db.add(operation)

    try:
        await db.flush()
        await db.refresh(operation, attribute_names=["upload_lease_expires_at"])
        await db.commit()
    except Exception as exc:
        await _safe_rollback(db)
        record_counter_safe(
            "knowledge_document_errors_total",
            labels={"component": "database", "error_class": type(exc).__name__},
        )
        record_counter_safe(
            "knowledge_document_upload_total",
            labels={"outcome": "failure", "error_class": type(exc).__name__},
        )
        raise

    log_structured_event(
        logger,
        logging.INFO,
        "Prepared upload operation with fenced upload lease.",
        event_name="upload_prepared",
        operation_id=str(operation_id),
        status_transition="none->prepared",
        attempt_count=0,
        redacted_storage_key=storage_key,
    )

    # Step 4: Store the validated file under the preallocated storage key while
    # keeping the upload lease alive, then verify key, byte size, and SHA-256.
    try:
        await asyncio.to_thread(upload_stream.seek, 0)

        stored = await _store_with_upload_heartbeat(
            storage=storage,
            upload_stream=upload_stream,
            storage_key=storage_key,
            max_file_bytes=max_file_bytes,
            session_factory=resolved_session_factory,
            operation_id=operation_id,
            workspace_id=workspace_id,
            upload_lease_token=upload_lease_token,
            lease_seconds=resolved_lease_seconds,
            heartbeat_interval_seconds=resolved_heartbeat_seconds,
        )

        _verify_stored_object(
            stored=stored,
            expected_storage_key=storage_key,
            expected_size_bytes=validated.size_bytes,
        )
    except Exception as exc:
        if isinstance(exc, UploadLeaseLostError):
            record_counter_safe(
                "knowledge_document_lease_loss_total",
                labels={"role": "upload"},
            )
        elif isinstance(exc, (StorageOperationError, StorageIntegrityError)):
            record_counter_safe(
                "knowledge_document_errors_total",
                labels={"component": "storage", "error_class": type(exc).__name__},
            )
        record_counter_safe(
            "knowledge_document_upload_total",
            labels={"outcome": "failure", "error_class": type(exc).__name__},
        )
        log_structured_event(
            logger,
            logging.WARNING,
            "Upload failed during storage write or verification.",
            event_name="upload_storage_failed",
            operation_id=str(operation_id),
            status_transition="prepared->cleanup_pending",
            error_classification=type(exc).__name__,
            execution_duration_ms=(time.monotonic() - started_at) * 1000,
            redacted_storage_key=storage_key,
        )
        await _mark_cleanup_pending(
            operation_id=operation_id,
            workspace_id=workspace_id,
            upload_lease_token=upload_lease_token,
            error=exc,
            session_factory=resolved_session_factory,
        )
        raise

    # Step 5: Verify upload lease ownership atomically and move PREPARED -> STORED.
    stored_stmt = (
        update(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.id == operation_id,
            KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
            KnowledgeDocumentUploadOperation.status
            == KnowledgeDocumentUploadOperationStatus.PREPARED,
            KnowledgeDocumentUploadOperation.upload_lease_token == upload_lease_token,
            KnowledgeDocumentUploadOperation.upload_lease_expires_at > func.now(),
            KnowledgeDocumentUploadOperation.recovery_lease_token.is_(None),
        )
        .values(
            status=KnowledgeDocumentUploadOperationStatus.STORED,
            source_file_sha256=stored.sha256,
            upload_lease_expires_at=func.now()
            + timedelta(seconds=resolved_lease_seconds),
            updated_at=func.now(),
        )
        .returning(KnowledgeDocumentUploadOperation.id)
    )

    try:
        stored_result = await db.execute(stored_stmt)
        if stored_result.scalar_one_or_none() is None:
            raise UploadLeaseLostError(
                "Upload lease expired or was reclaimed before STORED transition."
            )
        await db.commit()
    except Exception as exc:
        await _safe_rollback(db)
        if isinstance(exc, UploadLeaseLostError):
            record_counter_safe(
                "knowledge_document_lease_loss_total",
                labels={"role": "upload"},
            )
        else:
            record_counter_safe(
                "knowledge_document_errors_total",
                labels={"component": "database", "error_class": type(exc).__name__},
            )
        record_counter_safe(
            "knowledge_document_upload_total",
            labels={"outcome": "failure", "error_class": type(exc).__name__},
        )
        await _mark_cleanup_pending(
            operation_id=operation_id,
            workspace_id=workspace_id,
            upload_lease_token=upload_lease_token,
            error=exc,
            session_factory=resolved_session_factory,
        )
        raise

    # Step 6: Re-verify lease ownership with a row lock, create the document and
    # its first version, then atomically mark COMPLETED and clear upload leases.
    verify_stored_stmt = (
        select(KnowledgeDocumentUploadOperation.id)
        .where(
            KnowledgeDocumentUploadOperation.id == operation_id,
            KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
            KnowledgeDocumentUploadOperation.status
            == KnowledgeDocumentUploadOperationStatus.STORED,
            KnowledgeDocumentUploadOperation.upload_lease_token == upload_lease_token,
            KnowledgeDocumentUploadOperation.upload_lease_expires_at > func.now(),
            KnowledgeDocumentUploadOperation.recovery_lease_token.is_(None),
        )
        .with_for_update()
    )

    try:
        verify_result = await db.execute(verify_stored_stmt)
        if verify_result.scalar_one_or_none() is None:
            raise UploadLeaseLostError(
                "Upload lease expired or was reclaimed before document persistence."
            )

        document = KnowledgeDocument(
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            current_version_id=None,
            display_id=f"DOC-{uuid4().hex[:8].upper()}",
            title=form.title,
            slug=form.slug,
            category=form.category,
            status=KnowledgeDocumentStatus.DRAFT,
            summary=form.summary,
            tags=form.tags,
            created_by_user_id=actor_user_id,
        )

        db.add(document)
        await db.flush()

        version = KnowledgeDocumentVersion(
            workspace_id=workspace_id,
            document_id=document.id,
            version_number=1,
            version_label=form.version_label,
            source_type=KnowledgeSourceType.UPLOAD,
            storage_key=stored.storage_key,
            original_filename=validated.sanitized_filename,
            mime_type=validated.mime_type,
            size_bytes=stored.size_bytes,
            source_file_sha256=stored.sha256,
            processing_status=KnowledgeProcessingStatus.PENDING,
            change_summary=form.change_summary,
            author_user_id=actor_user_id,
        )

        db.add(version)
        await db.flush()

        document.current_version_id = version.id
        await db.flush()

        ingestion_job = KnowledgeIngestionJob(
            workspace_id=workspace_id,
            document_id=document.id,
            version_id=version.id,
            status=KnowledgeIngestionJobStatus.PENDING,
        )
        db.add(ingestion_job)
        await db.flush()

        complete_stmt = (
            update(KnowledgeDocumentUploadOperation)
            .where(
                KnowledgeDocumentUploadOperation.id == operation_id,
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
                KnowledgeDocumentUploadOperation.status
                == KnowledgeDocumentUploadOperationStatus.STORED,
                KnowledgeDocumentUploadOperation.upload_lease_token
                == upload_lease_token,
                KnowledgeDocumentUploadOperation.upload_lease_expires_at > func.now(),
                KnowledgeDocumentUploadOperation.recovery_lease_token.is_(None),
            )
            .values(
                document_id=document.id,
                version_id=version.id,
                status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
                completed_at=func.now(),
                upload_lease_token=None,
                upload_lease_expires_at=None,
                recovery_lease_token=None,
                recovery_lease_expires_at=None,
                updated_at=func.now(),
            )
            .returning(KnowledgeDocumentUploadOperation.id)
        )
        complete_result = await db.execute(complete_stmt)
        if complete_result.scalar_one_or_none() is None:
            raise UploadLeaseLostError(
                "Upload lease expired or was reclaimed before COMPLETED transition."
            )

        # Construct the public response without exposing private storage data.
        response = KnowledgeDocumentUploadResponse(
            document_id=document.id,
            knowledge_base_id=document.knowledge_base_id,
            workspace_id=document.workspace_id,
            display_id=document.display_id,
            title=document.title,
            slug=document.slug,
            category=document.category,
            status=document.status,
            tags=document.tags,
            summary=document.summary,
            created_at=document.created_at,
            version=KnowledgeDocumentVersionResponse.model_validate(version),
        )
    except Exception as exc:
        await _safe_rollback(db)
        if isinstance(exc, UploadLeaseLostError):
            record_counter_safe(
                "knowledge_document_lease_loss_total",
                labels={"role": "upload"},
            )
        else:
            record_counter_safe(
                "knowledge_document_errors_total",
                labels={"component": "database", "error_class": type(exc).__name__},
            )
        record_counter_safe(
            "knowledge_document_upload_total",
            labels={"outcome": "failure", "error_class": type(exc).__name__},
        )
        await _mark_cleanup_pending(
            operation_id=operation_id,
            workspace_id=workspace_id,
            upload_lease_token=upload_lease_token,
            error=exc,
            session_factory=resolved_session_factory,
        )
        _translate_duplicate_slug_error(exc)
        raise

    # Step 7: Commit the document, version, and COMPLETED operation atomically.
    # If this commit raises, never delete the stored file blindly; verify via a
    # fresh session whether COMPLETED actually committed.
    try:
        await db.commit()
    except Exception as exc:
        await _safe_rollback(db)

        if await _verify_operation_completed(
            operation_id=operation_id,
            workspace_id=workspace_id,
            session_factory=resolved_session_factory,
        ):
            elapsed = time.monotonic() - started_at
            record_counter_safe(
                "knowledge_document_upload_total",
                labels={"outcome": "success"},
            )
            record_duration_safe("knowledge_document_upload_duration_seconds", elapsed)
            log_structured_event(
                logger,
                logging.WARNING,
                "Final upload commit raised an exception, but COMPLETED operation was confirmed via fresh session.",
                event_name="upload_completed_verified",
                operation_id=str(operation_id),
                status_transition="stored->completed",
                error_classification=type(exc).__name__,
                execution_duration_ms=elapsed * 1000,
                redacted_storage_key=storage_key,
            )
            return response

        record_counter_safe(
            "knowledge_document_errors_total",
            labels={"component": "database", "error_class": type(exc).__name__},
        )
        record_counter_safe(
            "knowledge_document_upload_total",
            labels={"outcome": "failure", "error_class": type(exc).__name__},
        )
        _translate_duplicate_slug_error(exc)
        raise

    elapsed = time.monotonic() - started_at
    record_counter_safe(
        "knowledge_document_upload_total",
        labels={"outcome": "success"},
    )
    record_duration_safe("knowledge_document_upload_duration_seconds", elapsed)
    log_structured_event(
        logger,
        logging.INFO,
        "Knowledge document upload completed.",
        event_name="upload_completed",
        operation_id=str(operation_id),
        status_transition="stored->completed",
        worker_outcome="completed",
        execution_duration_ms=elapsed * 1000,
        redacted_storage_key=storage_key,
    )
    return response
