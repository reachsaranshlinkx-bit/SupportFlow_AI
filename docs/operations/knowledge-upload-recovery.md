SupportFlow AI — Knowledge Document Upload and Recovery Runbook
Project: SupportFlow AI
Phase: 6.3.3 — Reliable Knowledge Document Upload
Alembic revision: Always verify with `uv run alembic current -v` and `uv run alembic heads` from `backend/`.
Document status: Operational runbook for implemented upload, recovery, archive preparation and writing, independent verification, archive-lease recovery, archive restoration, transactional source-operation purge services, and the operator-controlled purge CLI. Automatic purge scheduling, approved production retention policy, production authorization, and external monitoring integrations remain pending.
> **Accuracy note:** This runbook reflects the implementation and verification reports available for the project. Before production use, verify CLI help, configuration defaults, metric names, and exit-code behavior against the checked-out source revision. Do not treat this document as authorization to run destructive recovery or archival commands.
---
1. Purpose and scope
This runbook describes how to operate and investigate the Knowledge Document upload and recovery subsystem. It covers document upload, durable upload-operation records, upload/recovery leases, recovery CLI modes, observability, backup/migration checks, and the planned retention architecture.
The subsystem is designed to protect document data and database state when uploads, storage operations, database commits, or recovery workers fail or are interrupted.
Implemented components
Archive eligibility selection, canonical snapshot serialization, checksum generation, `PREPARED` archive-batch persistence, durable archive-file writing, independent archive verification, expired archive-lease recovery, read-only `manual_review` batch inspection (`app.cli.inspect_knowledge_upload_archives`), archive restoration service and operator CLI (`app.cli.restore_knowledge_upload_archives`), and transactional source-operation purge service (`app.services.knowledge_document_upload_archive_purge`, disabled by default). The operator-controlled purge CLI (app.cli.purge_knowledge_upload_archives) is implemented with preview by default and guarded execution. Automatic scheduling and approved production retention/authorization policies remain pending.
Document validation and upload service.
Private storage backend abstraction and local storage implementation.
Knowledge Base, document, immutable document-version, and upload-operation models.
Durable upload-operation lifecycle.
Upload and recovery lease tokens, expiry, heartbeats, and fencing checks.
Recovery worker with bounded retries and cleanup handling.
Recovery CLI with dry-run by default, explicit execute mode, manual-review inspection, and single-operation requeue.
In-process upload/recovery metrics and structured logging helpers.
Not yet implemented
- Automatic scheduling of archival or purge execution.
- Approved production retention duration, policy, and authorization process.
- External persistent metrics collection, dashboards, and alert delivery.
- A continuously running recovery daemon.
External persistent metrics collection/dashboard/alert delivery.
A production scheduler or continuously running recovery daemon.
Approval and execution of a production retention policy.

## 2. Architecture and responsibilities

| Component | Responsibility |
|---|---|
| `app/services/document_validation.py` | Validates supported uploaded document formats and metadata. |
| `app/services/knowledge_document_upload.py` | Coordinates validation, workspace and Knowledge Base checks, private storage, upload-operation state, document/version persistence, and compensation/reconciliation. |
| `app/services/storage/` | Defines the storage abstraction, local implementation, factory, and storage exceptions. |
| `app/models/knowledge.py` | Defines Knowledge Base, document, document-version, and related domain models. |
| `app/models/knowledge_upload.py` | Defines the durable upload-operation ledger and operation statuses/constraints. |
| `app/models/knowledge_upload_archive.py` | Defines archive batch, archive item, and archive event models. |
| `app/services/knowledge_document_upload_archive.py` | Handles archive eligibility selection and preparation orchestration. |
| `app/services/knowledge_document_upload_archive_batch.py` | Creates and persists prepared archive batches and their items. |
| `app/services/knowledge_document_upload_archive_format.py` | Produces canonical archive snapshots and SHA256 checksums. |
| `app/services/knowledge_document_upload_archive_writer.py` | Writes prepared archive snapshots to the configured storage backend. |
| `app/services/knowledge_document_upload_archive_verifier.py` | Independently reads stored archive bytes and verifies integrity before marking batches `VERIFIED`. |
| `app/services/knowledge_document_upload_archive_recovery.py` | Reconciles expired archive writer/verifier leases and escalates exhausted batches to `manual_review`. |
| `app/services/knowledge_document_upload_archive_pipeline.py` | Orchestrates archive recovery, writing, and verification cycles. |
| `app/workers/knowledge_upload_archive_worker.py` | Standalone background worker loop for the archive pipeline. |
| `app/cli/inspect_knowledge_upload_archives.py` | Read-only operator CLI for inspecting `manual_review` archive batches. |
| `app/services/knowledge_document_upload_archive_restore.py` | Pure validation and conversion of archived upload-operation snapshots. |
| `app/services/knowledge_document_upload_archive_restoration_service.py` | Read-only preflight and transactional database restoration of `purged` archive batches. |
| `app/cli/restore_knowledge_upload_archives.py` | Operator-controlled CLI for dry-run and confirmed database restoration from `purged` archive batches. |
| `app/services/knowledge_document_upload_archive_purge.py` | Read-only purge candidate preview and transactional source-operation purge service (disabled by default). |
| `app/services/knowledge_document_upload_recovery.py` | Claims and processes eligible recovery operations with bounded retries, lease fencing, reference checks, and safe cleanup. |
| `app/services/knowledge_upload_metrics.py` | Provides the in-process metrics registry, bounded-label validation, redaction helpers, and structured event logging. |
| `app/cli/recover_knowledge_uploads.py` | Provides operator-facing preview, execute, manual-review inspection, and single-operation requeue modes. |

3. Upload lifecycle
The high-level upload lifecycle is:
Validate the uploaded file and request metadata.
Verify that the Knowledge Base is active and belongs to the authenticated workspace.
Create a durable upload-operation record in `PREPARED` state and establish upload ownership.
Store the file using the private storage backend.
Verify stored metadata, including size and checksum where supplied by the storage implementation.
Transition the operation to `STORED` using a conditional ownership check.
Create the Knowledge Document and its first immutable Knowledge Document Version.
Persist the document/version references and complete the upload operation.
Reconcile uncertain database outcomes without deleting a file that may already be referenced.
The public upload response must not expose private storage keys or internal storage paths.
Important safety rule
A database rollback cannot undo a completed storage write. Any compensation or cleanup must first establish that the stored object is not referenced by a persisted document version and that the acting worker still owns the relevant lease. Never delete a stored file merely because an application request raised an exception.
4. Upload-operation statuses
Status	Meaning	Automatic recovery policy
`PREPARED`	Upload operation was created; storage/persistence may not have completed.	May be considered after the configured grace period and lease/reference checks.
`STORED`	File was stored, but document/version completion needs reconciliation.	May be considered after the configured grace period and lease/reference checks.
`COMPLETED`	Document and version were successfully persisted.	Terminal; never delete the referenced object through upload recovery.
`CLEANUP_PENDING`	An object has been identified for safe cleanup.	Eligible for bounded cleanup attempts, subject to lease and reference checks.
`CLEANED`	Cleanup completed or the object was confirmed missing.	Terminal; eligible for future retention review only.
`MANUAL_REVIEW`	Automated recovery must stop because a human investigation is required, such as a reference conflict.	Excluded from ordinary automatic recovery.
The database constraints and migration history enforce valid statuses and lease-pair consistency. Do not manually update status fields to bypass service-level ownership checks.
5. Upload and recovery leases
The upload and recovery processes use separate lease pairs:
`upload_lease_token` and `upload_lease_expires_at`
`recovery_lease_token` and `recovery_lease_expires_at`
Upload lease
The upload lease identifies the process currently authorized to progress an upload operation. Long-running work renews the lease. State transitions must be conditional on the matching upload token and a lease that is still valid according to database time.
Recovery lease
The recovery lease identifies the worker currently authorized to inspect and clean an operation. Recovery claims are bounded and use PostgreSQL concurrency controls, including `FOR UPDATE SKIP LOCKED` where appropriate. A worker must prove that its recovery token remains current before changing state after storage I/O.
Fencing requirements
A stale worker must not update an operation after another worker has reclaimed it.
A missing or mismatched lease token is not ownership.
A zero-row conditional update means ownership was lost; it must not be treated as success.
Do not remove lease-expiry predicates to make tests pass.
Do not hold database row locks while waiting for storage I/O.
Database time is used for lease validity comparisons to reduce application/database clock-skew risk.
6. Recovery worker behavior
The recovery worker processes bounded batches. It considers operation status, grace periods, retry eligibility, upload/recovery lease state, document-version references, and storage-object existence.
Expected safe outcomes include:
Clean up an eligible unreferenced object.
Mark an operation cleaned when its object is already missing and the rules permit that outcome.
Preserve an object that is referenced by a document version and move the operation to `MANUAL_REVIEW` where required.
Schedule a bounded retry after transient storage failures.
Stop automatic retries after the configured maximum is reached.
Skip work when lease ownership has been lost.
Recovery is not a substitute for document deletion or Knowledge Base retention management. It must never delete original document/version rows or a file that is still referenced.
7. Recovery CLI
Run commands from the backend directory:
```powershell
Set-Location "E:\3-main Projects\SupportFlow_AI-git\backend"
```
Check the command interface before operating:
```powershell
uv run python -m app.cli.recover_knowledge_uploads --help
```
The reported CLI options include:
`--dry-run` — preview mode; this is the default.
`--execute` — explicitly authorize database updates and storage cleanup.
`--inspect-manual-review` — list operations currently in `MANUAL_REVIEW`.
`--inspect-limit` — bound the manual-review listing.
`--requeue-operation-id` — target one operation UUID for requeue; requires explicit execution.
`--reason` and `--operator` — provide requeue context.
`--batch-size` — bound the batch.
`--lease-seconds` and `--heartbeat-interval-seconds` — lease/heartbeat controls.
`--prepared-grace-seconds` and `--stored-grace-seconds` — eligibility grace periods.
`--max-attempts`, `--base-backoff-seconds`, and `--max-backoff-seconds` — retry controls.
Always verify the current `--help` output because options can change between revisions.
7.1 Read-only dry-run (default)
```powershell
uv run python -m app.cli.recover_knowledge_uploads --dry-run --batch-size 10
```
Dry-run is intended to preview eligible work. It must not persist lease claims, mutate operation status, increment attempt counts, change retry timestamps, or delete storage objects.
Review the JSON output before authorizing any execute-mode run. An empty result means there is no eligible work in the inspected batch; it is not a reason to run destructive execution merely to test the CLI.
7.2 Inspect manual-review operations
```powershell
uv run python -m app.cli.recover_knowledge_uploads --inspect-manual-review --inspect-limit 20
```
This is an inspection operation. Investigate each result and verify references before any requeue decision.
7.3 Explicit recovery execution
```powershell
uv run python -m app.cli.recover_knowledge_uploads --execute --batch-size 25
```
This mode can modify database state and delete eligible unreferenced storage objects. Use only in an approved environment after reviewing a dry-run, confirming backups, and obtaining operational authorization. Keep batches bounded.
7.4 Requeue one manual-review operation
The CLI supports a single-operation requeue using an operation UUID, explicit execution, an operator, and a reason. Example shape:
```powershell
uv run python -m app.cli.recover_knowledge_uploads `
    --requeue-operation-id <UUID> `
    --execute `
    --reason "Verified orphan after investigation" `
    --operator "authorized-operator"
```
A requeue must verify that the operation is in `MANUAL_REVIEW` and has no document/version storage reference. Requeue does not itself delete a file; subsequent cleanup is performed by the normal fenced recovery workflow. Retry history must not be silently reset. Where retry exhaustion applies, any higher maximum-attempt override must be explicit, bounded, and validated against the stored attempt count.
8. CLI exit-code guidance
The implementation report documented these exit-code meanings; verify against the current CLI source before automation:
Exit code	Reported meaning
`0`	Successful preview, inspection, execution without partial-failure conditions, or successful requeue.
`1`	Database/configuration/infrastructure failure, database errors, or requeue target not found.
`2`	Invalid or conflicting CLI arguments/configuration.
`3`	Partial recovery failure, retry scheduled, retry exhaustion, lease loss, or rejected requeue.
`130`	Interrupted execution.
Schedulers must capture both the exit code and JSON output. A non-zero exit code must not be silently treated as success.
9. Metrics and structured logging
Implementation limitation
Metrics are currently held in an in-process registry and included in CLI JSON snapshots. They are not, by themselves, a durable metrics backend or an external Prometheus/OpenTelemetry collector. Process restarts can reset in-memory counters. External collection, dashboards, and alert delivery remain deployment work.
Reported metric names
`knowledge_document_upload_total{outcome, error_class}`
`knowledge_document_upload_duration_seconds`
`knowledge_document_recovery_claims_total`
`knowledge_document_recovery_outcomes_total{outcome}`
`knowledge_document_recovery_manual_review_total{action}`
`knowledge_document_lease_loss_total{role}`
`knowledge_document_errors_total{component, error_class}`
`knowledge_document_recovery_duration_seconds`
`knowledge_document_upload_operations_backlog{status}`
`knowledge_document_upload_oldest_pending_age_seconds`
The registry restricts metric label keys to bounded categories such as action, component, error class, outcome, role, and status. Do not add filenames, storage keys, workspace IDs, user IDs, or operation IDs as metric labels.
Structured log fields
The implementation report describes fields such as:
`event_name`
`operation_id`
`status_transition`
`attempt_count`
`retry_reason`
`worker_outcome`
`error_classification`
`execution_duration_ms`
`redacted_storage_key`
Do not log credentials, database URLs, bearer tokens, document contents, or unredacted storage paths. Treat operation IDs as sensitive operational identifiers and restrict log access appropriately.
10. Monitoring recommendations
The following are recommended alert conditions, not proof that alert delivery is already configured:
Recovery backlog grows across consecutive scheduled runs.
Oldest pending operation age exceeds the approved threshold (the implementation report suggested 1,800 seconds as an initial candidate).
Any new `MANUAL_REVIEW` operation appears or the count increases.
Repeated database/storage failures occur.
Recovery CLI exits with `1` or `3` on consecutive runs.
Any operation reaches maximum retry exhaustion.
Set thresholds from observed workload and service objectives before production. An in-process gauge alone cannot notify an operator; external collection and notification integration are still required.
11. Backup and migration operations
The development database was reported as `supportflow_dev`, with PostgreSQL exposed locally on port `5435`. The migration account and runtime application account are separate. Never place passwords in command history, logs, documentation, or shared output.
Before applying a migration or destructive maintenance:
Confirm the target database and port.
Confirm the expected current and target Alembic revisions.
Create a database backup using an authorized backup account/tool.
Verify the backup archive can be listed and preferably restored into an isolated test database.
The database inspected by `alembic current` is determined by the migration database configuration. Always confirm the resolved database name before interpreting the output. A successful check against `supportflow_migration_test` does not verify the applied revision of `supportflow_dev`.
Apply migrations only to the intended environment.
Verify `alembic current` and required tables afterward.
Useful read-only commands from the backend directory:
```powershell
uv run alembic current -v
uv run alembic heads
```
Always inspect the repository script head (`uv run alembic heads`) and the applied revision (`uv run alembic current -v`) independently for each database environment.
12. Incident handling
Database unavailable or schema error
Stop execute-mode recovery.
Record the CLI exit code and sanitized error details.
Verify the database name, schema/search path, migration revision, and runtime role permissions.
Do not manually create or drop tables.
Restore service connectivity and schema consistency before retrying.
Storage unavailable
Preserve the operation ledger.
Do not remove document/version references.
Allow only configured bounded retries.
Investigate repeated storage failures and retry exhaustion.
Escalate unresolved operations rather than bypassing fencing.
Lease lost or worker reclaimed
Do not let the stale worker continue state changes.
Verify which lease token is current.
Inspect operation status and document-version references.
Let the current lease owner determine the final outcome.
Never weaken ownership predicates as a workaround.
MANUAL_REVIEW
Inspect the operation using the read-only CLI mode.
Verify whether a Knowledge Document Version references its storage key.
Verify object presence through the approved storage interface.
Record the investigation reason and operator.
Requeue only one verified, unreferenced operation using the explicit guarded CLI path.

## 13. Retention and archival — restoration, purge service, and operator CLI implemented; production policy and scheduling pending

Archive lifecycle currently supports:
- Eligibility selection of resolved terminal upload operations (`UPLOAD_ARCHIVE_SELECTION_ENABLED=false` by default).
- Canonical snapshot serialization and SHA256 checksum generation.
- Persistence of `PREPARED` archive batches and their associated items.
- Writing prepared archive snapshots to the configured storage backend and independent stored-byte verification (`VERIFIED`).
- Expired archive writer/verifier lease recovery, `manual_review` escalation, and read-only inspection via `python -m app.cli.inspect_knowledge_upload_archives` (see [Knowledge Archive Batch Recovery Runbook](knowledge-archive-recovery.md) and [Knowledge Archive Worker Operations](knowledge-archive-worker.md)).
- Pure snapshot validation and transactional database restoration of missing `KnowledgeDocumentUploadOperation` rows from verified `purged` archive batches via `app/services/knowledge_document_upload_archive_restoration_service.py` and the operator-controlled CLI `python -m app.cli.restore_knowledge_upload_archives` (dry-run by default; execution requires `UPLOAD_ARCHIVE_RESTORATION_ENABLED=true`, `--execute`, and matching `--confirm-batch-id`; does not restore physical document files).
- Operator-controlled CLI (`app/cli/purge_knowledge_upload_archives.py`) provides read-only preview by default. When retention is not configured, preview requires `--retention-days`. Configured retention cannot be overridden. Execution requires `UPLOAD_ARCHIVE_PURGE_ENABLED=true`, configured positive `UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS`, `--execute`, a valid batch UUID, exact matching confirmation, and an existing actor user UUID. The actor UUID is audit attribution, not authentication or authorization.
- Read-only purge preview (`preview_upload_archive_purge_candidates`) and transactional source-operation purge (`purge_verified_upload_archive_batch`) in `app/services/knowledge_document_upload_archive_purge.py`. Purge is disabled by default (`UploadArchivePurgeConfig(enabled=False, retention_days=None)`), requires explicit positive `retention_days`, re-verifies the physical archive and locked database rows, deletes only eligible `COMPLETED`/`CLEANED` source operations, and preserves the physical archive object, archive batch (`status='purged'`), archive items, and append-only audit events (`purge_completed`) so restoration remains possible.

The following production-operations capabilities are not yet implemented:
- Automatic scheduling for archival or purge execution.
- An approved production retention duration, policy, and authorization process.

A PREPARED archive batch in PostgreSQL must not be treated as proof that a durable external archive exists or has been verified.

The implemented archive selector restricts eligible source operations to these resolved terminal states:
- COMPLETED operations, measured from completed_at.
- CLEANED operations, measured from cleaned_at.

Additional eligibility conditions must include cleared upload and recovery leases, next_attempt_at IS NULL, and a verified terminal state.

The following must remain excluded from automatic archival and purge:
- PREPARED
- STORED
- CLEANUP_PENDING
- MANUAL_REVIEW

Implemented archival safety guarantees
- Export required operation metadata into a private durable archive.
- Use a deterministic and idempotent archive identifier.
- Generate a manifest containing archive ID, schema version, operation IDs, record count, and checksums.
- Verify archive contents and restore capability before any database purge.
- Write an independent append-only archival audit record that does not depend on rows being purged.
- Purge only the exact verified terminal rows included in the archive, using bounded transactions and concurrency controls.
- Keep original Knowledge Document and Version rows and original stored document files untouched.
- Make archive creation and purge retries idempotent because object storage and PostgreSQL do not share an atomic transaction.

The operator-controlled purge CLI is implemented, but production purge must remain disabled until an approved retention policy, operator authorization process, and production operational procedure exist. Automatic purge scheduling is not implemented in this milestone.

14. Scheduling and deployment
The recovery CLI is a bounded one-shot command per invocation; no continuous recovery daemon or scheduler is assumed to exist.
A future deployment may use Windows Task Scheduler for development, a systemd timer, or a cloud/container scheduler. Production scheduling must:
Prevent overlapping runs (for example, a scheduler-level concurrency policy plus database lease fencing).
Use bounded batch sizes.
Capture stdout/stderr and exit codes.
Forward structured logs and metrics to durable external observability infrastructure.
Alert on repeated failures and growing backlog.
Use an approved service identity with least-privilege access.
Avoid exposing secrets in process arguments or logs.
Be tested in staging before production activation.
Do not assume Kubernetes, Prometheus, OpenTelemetry, or any external scheduler is already configured.
15. Operator checklist
Before recovery execution
[ ] Confirm the environment and database target.
[ ] Confirm current Alembic revision.
[ ] Confirm backup availability and restore procedure.
[ ] Run dry-run and inspect the JSON summary.
[ ] Review affected operations and ensure referenced files are protected.
[ ] Confirm explicit authorization for execute mode.
[ ] Use a bounded batch size.
After recovery execution
[ ] Record exit code and JSON summary.
[ ] Review retry-scheduled and lease-lost counts.
[ ] Review MANUAL_REVIEW and maximum-retry outcomes.
[ ] Confirm storage and database health.
[ ] Preserve logs for investigation.
Prohibited shortcuts
Do not bypass lease checks.
Do not bulk-requeue manual-review rows.
Do not delete referenced storage objects.
Do not manually edit operation statuses to force progress.
Do not manually delete source-operation rows
or bypass the transactional purge service.
Do not enable production purging until the approved production retention policy, operator authorization process, and production operational procedure are established.
Do not treat a successful dry-run as authorization for production execution.
---
Maintenance: Update this runbook when the upload lifecycle, recovery logic, CLI interface, configuration, metrics, retention implementation, or deployment process changes. Keep all examples aligned with the checked-out source revision.