# Knowledge Document Upload Archive Batch Recovery Runbook

## 1. Purpose and Scope

This runbook describes how operators inspect and investigate `KnowledgeDocumentUploadArchiveBatch` records that have transitioned to `manual_review`.

## 2. Upload-Operation Recovery vs. Archive Inspection, Recovery, Restoration, and Purge

SupportFlow AI maintains distinct workflows:

1. **Upload-operation recovery (`app/cli/recover_knowledge_uploads.py`):**
   - Operates on `KnowledgeDocumentUploadOperation` rows.
   - Its `--inspect-manual-review` and `--requeue-operation-id` options **do not** inspect or requeue archive batches.
   - See [Knowledge Upload Recovery Runbook](knowledge-upload-recovery.md).
2. **Archive-batch recovery (`app/services/knowledge_document_upload_archive_recovery.py` & `app/workers/knowledge_upload_archive_worker.py`):**
   - Reconciles expired writer and verifier leases and transitions exhausted batches to `manual_review` with append-only audit events.
3. **Archive-batch inspection (`app/cli/inspect_knowledge_upload_archives.py`):**
   - **Strictly read-only** (`SELECT`-only column projection, no mutations, no storage access).
   - **Not** a requeue, deletion, or repair command.
4. **Archive restoration (`app/services/knowledge_document_upload_archive_restoration_service.py`, `app/services/knowledge_document_upload_archive_restore.py`, and `app/cli/restore_knowledge_upload_archives.py`):**
   - Implemented for restoring missing `KnowledgeDocumentUploadOperation` database records from a verified `purged` archive batch (with read-only dry-run by default and guarded `--execute` + `--confirm-batch-id` when `UPLOAD_ARCHIVE_RESTORATION_ENABLED=true`).
   - Does **not** restore physical PDF/DOCX files or recreate Knowledge Base documents/versions.
5. **Source-operation purge (service and operator CLI):**
   - Transactional source-operation purge and read-only candidate preview are implemented in `app/services/knowledge_document_upload_archive_purge.py`.
   - The operator-controlled CLI is `app/cli/purge_knowledge_upload_archives.py`, with preview as the default and guarded execution.
   - Purge remains disabled by default and preserves the verified archive and append-only audit history.

> [!NOTE]
> The operator-controlled purge CLI is implemented. An automatic purge scheduler, approved production retention duration/policy, and production authorization process are not yet implemented.

## 3. Listing Manual-Review Archive Batches

Run from the `backend/` directory:

```powershell
uv run python -m app.cli.inspect_knowledge_upload_archives --limit 50
```

- Default `--limit` is `50`; maximum allowed is `100`.
- Returns structured JSON with `count`, `batches`, and chronological `events` per batch.

## 4. Inspecting One Archive Batch by UUID

```powershell
uv run python -m app.cli.inspect_knowledge_upload_archives --batch-id <BATCH_UUID>
```

- Only batches currently in `manual_review` are returned.
- If the batch does not exist or is in another status (`prepared`, `archive_written`, `verified`, `purged`), `count` is `0` and `batches` is `[]`.

## 5. Interpreting Writer and Verifier Error Codes

The CLI derives `stage` (`"writer"`, `"verifier"`, or `null`) strictly from audit-event evidence:

| `last_error_code` | Stage | Meaning |
|---|---|---|
| `WriterLeaseExpiredMaxAttempts` | `writer` | Worker crashed or lost its lease on its final permitted write attempt (`attempt_count >= max_attempts`). |
| `VerifierLeaseExpiredMaxAttempts` | `verifier` | Worker crashed or lost its lease on its final permitted verification attempt (`verification_attempt_count >= max_attempts`). |
| `ArchiveObjectConflict` | `writer` | An object already existed at `archive_key` whose bytes/SHA-256 did not match the deterministic batch payload. |
| `ArchivePayloadTooLarge` / `StorageLimitExceededError` | `writer` / `verifier` | Archive payload exceeded `UPLOAD_ARCHIVE_MAX_BYTES`. |
| `ArchiveValidationError` / `InvalidStorageKeyError` | `writer` / `verifier` | Legacy or invalid `archive_key`, or inconsistent snapshot/item metadata. |
| `ObjectNotFoundError` | `writer` / `verifier` | Expected written archive object was missing when accessed in storage. |
| `ArchiveSizeMismatch` / `ArchiveChecksumMismatch` / `ManifestChecksumMismatch` / `RecordsChecksumMismatch` | `verifier` | Stored archive bytes failed independent size or SHA-256 verification. |
| `Malformed*Json` / `NonCanonical*Json` / `RecordSnapshotMismatch` | `verifier` | Stored JSONL manifest or record failed canonical structure or persisted snapshot equality checks. |

## 6. Returned Fields, Value Validation, and Redaction Policy

Top-level JSON keys: `status`, `limit`, `requested_batch_id`, `count`, `batches`.

Each batch summary returns only validated operational fields:
- Identifiers & state: `batch_id`, `status`, `stage` (`"writer"`, `"verifier"`, or `null`), `last_error_code`, `reason`, `recovery_reason`
- Counters & metadata: `attempt_count`, `verification_attempt_count`, `item_count`, `completed_item_count`, `cleaned_item_count`, `archive_size_bytes`, `records_sha256`, `manifest_sha256`, `archive_sha256`
- Timestamps: `next_attempt_at`, `verified_at`, `purged_at`, `created_at`, `updated_at`
- Chronological audit history (`events`, `created_at ASC`): `event_type`, `created_at`, `details`

Strict validation and redaction rules:
- **Database column minimization:** SQL queries project only the required inspection columns and do not load `archive_key`, `archive_lease_token`, `archive_lease_expires_at`, or `created_by_user_id`.
- **Redacted fields:** `archive_key`, storage paths, lease tokens, `archive_lease_expires_at`, document snapshots/contents, credentials, and arbitrary unfiltered `details` are never returned.
- **Strict value validation:** `status`, `event_type`, `reason`, `last_error_code`, `recovery_reason`, and `stage` are validated against known archive domain values (including persisted storage-exception error codes such as `StorageLimitExceededError`, `InvalidStorageKeyError`, and `ObjectNotFoundError`); batch-level and event-level non-negative integer counters reject booleans, negative numbers, and non-integers; `records_sha256`, `manifest_sha256`, and `archive_sha256` require valid 64-character hexadecimal SHA-256 strings; `retry_delay_seconds` is bounded by configured archive backoff settings; `next_attempt_at` accepts only parseable timestamps serialized as ISO-8601; nested dictionaries, lists, and unrecognized or invalid values are omitted or returned as `null`.

## 7. Safe Investigation Steps

1. Inspect the batch and its chronological audit events using `inspect_knowledge_upload_archives`.
2. Correlate `batch_id` and `last_error_code` with structured JSON logs from `knowledge-archive-worker` (see [Knowledge Archive Worker Operations](knowledge-archive-worker.md)).
3. For `WriterLeaseExpiredMaxAttempts` or `VerifierLeaseExpiredMaxAttempts`, check worker crash/restart history, database connectivity, and storage latency.
4. For `ArchiveObjectConflict` or integrity mismatches, verify storage filesystem integrity without overwriting or deleting existing archive files.

## 8. When to Escalate to a Human Operator

Escalate to an authorized backend/infrastructure operator whenever:
- Any batch enters `manual_review` with `ArchiveObjectConflict`, checksum/snapshot mismatch, or `ObjectNotFoundError`.
- Multiple batches fail with `WriterLeaseExpiredMaxAttempts` or `VerifierLeaseExpiredMaxAttempts`.
- Stage is `null` (insufficient audit evidence) and logs do not explain the failure.

## 9. Operator-Controlled Archive Restoration CLI

`app/cli/restore_knowledge_upload_archives.py` restores missing `KnowledgeDocumentUploadOperation` database records from one verified `purged` archive batch without modifying physical document files or recreating Knowledge Base documents/versions.

Run from the `backend/` directory:

- Read-only dry-run (default; safe when `UPLOAD_ARCHIVE_RESTORATION_ENABLED=false`):

```powershell
uv run python -m app.cli.restore_knowledge_upload_archives --batch-id <BATCH_UUID>
```

- Guarded execution (requires `UPLOAD_ARCHIVE_RESTORATION_ENABLED=true`, `--execute`, and exact `--confirm-batch-id` match; optional `--actor-user-id`):

```powershell
uv run python -m app.cli.restore_knowledge_upload_archives `
  --batch-id <BATCH_UUID> `
  --execute `
  --confirm-batch-id <BATCH_UUID> `
  --actor-user-id <OPERATOR_USER_UUID>
```

- Execution locks and revalidates the batch, archive items, physical archive bytes, reference integrity, and conflicts atomically, and appends one `restore_completed` audit event while keeping the batch in `purged` status.

## 10. Operator-Controlled Archive Source-Operation Purge CLI

The CLI is `app/cli/purge_knowledge_upload_archives.py`.

### Preview mode

Preview is the default. It lists eligible verified batches without modifying source records, archive records, physical archive objects, or audit events.

Run from the `backend/` directory:

```powershell
uv run python -m app.cli.purge_knowledge_upload_archives --retention-days 90
```

The explicit preview retention argument is required when no retention is configured. When retention is configured, the CLI uses that setting and rejects a command-line override.

### Guarded execution

Execution requires:

- `UPLOAD_ARCHIVE_PURGE_ENABLED=true`.
- A valid configured `UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS`.
- `--execute`.
- A valid `--batch-id`.
- An exact matching `--confirm-batch-id`.
- A valid existing `--actor-user-id`.

The actor UUID is recorded as audit attribution. It is not authentication or authorization.

### Preservation guarantees

The purge deletes only eligible source `KnowledgeDocumentUploadOperation` rows. It preserves physical archive objects, archive batches, archive items, append-only audit events, Knowledge Base documents, versions, and original document files.

The existing archive restoration workflow remains supported after successful purging.

### Operational restrictions

Keep production purge disabled until an approved retention policy, operator authorization process, and production operational procedure are established.

No automatic purge scheduler is implemented in this milestone. Never bypass the transactional purge service or manually delete source-operation rows.

## 11. Prohibited Actions

- **Do not** manually update `knowledge_document_upload_archive_batches.status` in SQL to bypass `manual_review` or lease fencing.
- **Do not** delete or overwrite archive objects in private storage.
- **Do not** delete `knowledge_document_upload_archive_items` or attempt to mutate append-only `knowledge_document_upload_archive_events`.
- **Do not** manually delete source
  `knowledge_document_upload_operations` rows
  using SQL or an unreviewed script. Source-operation
  purging must use the transactional purge service
  under an approved operational workflow.
- **Do not** delete uploaded Knowledge Base
  document files or physical archive objects
  as part of source-operation purging.