# SupportFlow AI — Knowledge Ingestion and RAG Design

**Milestone:** M1 — Production Knowledge Ingestion and RAG
**Status:** Architecture baseline
**Target branch:** feat/m1-knowledge-ingestion-pipeline

---

## 1. Objective

Build a production-ready knowledge ingestion and semantic retrieval
pipeline on top of the existing SupportFlow Knowledge Base.

The implementation must reuse existing document models, private
storage, upload operations, recovery infrastructure, PostgreSQL,
workspace authorization, and Docker infrastructure.

Do not rebuild existing upload or archive functionality.

## 2. Existing architecture

The existing system already provides:

- KnowledgeBase
- KnowledgeDocument
- KnowledgeDocumentVersion
- DocumentChunk
- Secure document validation
- Private local document storage
- Durable upload operations
- Upload leases and recovery
- Archive, restoration and purge workflows
- PostgreSQL with pgvector extension provisioned
- FastAPI workspace authorization

The missing functionality is document extraction, chunking,
embedding generation, durable ingestion processing and semantic retrieval.

## 3. Technology decisions

### Embedding provider

Initial provider: OpenAI.

Model: text-embedding-3-small
Dimensions: 1536
Tokenizer: cl100k_base

All document and query embeddings must use the same embedding
model and dimensions.

Provider credentials must come from environment configuration
or deployment secrets. Never commit credentials.

Unit tests must use a fake embedding provider. A live provider
connection must not be required for ordinary CI tests.

### Database

Use the existing PostgreSQL + pgvector infrastructure.

Use the pgvector SQLAlchemy integration.

Vector type: VECTOR(1536)
Similarity: cosine distance
Initial approximate index: HNSW using vector_cosine_ops.

The vector extension must be provisioned before the migration.
Do not make the application runtime role a database superuser
or grant it extension-management privileges.

### Chunking

Initial configuration:

- Maximum chunk size: 600 tokens.
- Overlap: 80 tokens.
- Tokenizer: cl100k_base.
- Preserve headings and section metadata.
- Reject empty extracted documents.
- Keep chunk ordering deterministic.

These settings must be configurable.

### Supported formats

Initial indexed formats:

- PDF
- TXT
- Markdown
- DOCX

Legacy DOC files must be rejected until a safe, supported
conversion mechanism is implemented.

## 4. Document processing lifecycle

Extend KnowledgeProcessingStatus with EMBEDDING.

Expected transitions:

PENDING
  -> EXTRACTING
  -> CHUNKING
  -> EMBEDDING
  -> INDEXED

Terminal processing failure:

  -> FAILED

INDEXED means that the complete version has successfully
persisted its chunks and embeddings.

Do not mark a document INDEXED merely because text extraction
or embedding generation started.

## 5. Durable ingestion job

Create a dedicated KnowledgeIngestionJob model.

Recommended fields:

- id
- workspace_id
- document_id
- version_id
- status
- attempt_count
- last_attempt_at
- next_attempt_at
- lease_token
- lease_expires_at
- last_error_code
- started_at
- completed_at
- created_at
- updated_at

Initial job states:

PENDING
PROCESSING
RETRY_WAIT
COMPLETED
DEAD_LETTER

Enforce one ingestion job per document version using a
workspace-scoped unique constraint.

The job must have composite foreign-key relationships to its
workspace, document and document version.

The job must be created in the same database transaction
that persists the document version and completes the upload
operation.

A document must never be committed as successfully uploaded
without a corresponding durable ingestion job.

## 6. Worker reliability

Use PostgreSQL for durable job scheduling.

The worker must:

- Claim jobs using SELECT FOR UPDATE SKIP LOCKED.
- Assign a unique lease token.
- Set a lease expiration.
- Renew leases during long-running processing.
- Fence final database writes using the active lease token.
- Recover expired leases.
- Retry transient provider and infrastructure failures.
- Apply exponential backoff with jitter.
- Move exhausted jobs to DEAD_LETTER.
- Support graceful SIGTERM and SIGINT shutdown.
- Produce structured logs and health information.

Never hold a database transaction open while making a remote
embedding API request.

Never allow an expired worker to overwrite results produced
by a newer worker.

## 7. Processing pipeline

For each claimed document version:

1. Validate the job and workspace/document/version relationship.
2. Read the source object using StorageBackend.open_read().
3. Extract text using the supported format extractor.
4. Normalize and validate extracted text.
5. Persist extracted text and its SHA-256 checksum.
6. Create deterministic token-aware chunks.
7. Generate embeddings in bounded batches.
8. Validate vector dimensions and finite numeric values.
9. Persist all chunks and embeddings transactionally.
10. Mark the document version INDEXED and the job COMPLETED.

If processing is retried, it must not create duplicate chunks.

Chunk persistence, final document indexing status and job
completion must be atomic.

Avoid logging document contents, API keys, signed credentials
or sensitive extracted information.

## 8. Embedding storage

Extend DocumentChunk with:

- embedding: VECTOR(1536), initially nullable for migration
  compatibility.
- embedding_model: bounded model identifier.

Newly indexed chunks must have a valid embedding and model
identifier.

Retrieval must ignore chunks with NULL embeddings.

The vector index must use cosine distance and must be created
only after confirming pgvector is available.

Store the model identity with each chunk so retrieval cannot
accidentally compare vectors produced by incompatible models.

## 9. Semantic retrieval

Implement a workspace-authorized retrieval service.

Every search must filter by:

- Authenticated workspace.
- Requested Knowledge Base.
- Published document status.
- Indexed document version.
- Compatible embedding model.
- Non-null chunk embedding.

The client must never be trusted to choose an arbitrary workspace
or bypass workspace authorization.

Return source information with each result:

- Document ID
- Document title
- Version ID
- Chunk ID
- Chunk index
- Heading
- Section number
- Similarity score

The retrieval API returns evidence and citations.
LLM answer generation is outside the initial M1 scope.

## 10. Frontend integration

Replace the Knowledge Base page's live dependency on synthetic
fixtures with the authenticated backend API.

Implement:

- Knowledge Base listing.
- Document upload.
- Document list and details.
- Processing status.
- Search.
- Source citations.

Retain demo fixtures in an explicit demo mode.

Reuse the existing authenticated API client and token/CSRF
handling. Do not create a second authentication implementation.

## 11. Security requirements

- Preserve workspace isolation.
- Preserve existing role-based authorization.
- Validate all uploaded documents.
- Enforce file size and extraction limits.
- Keep private storage paths out of API responses.
- Keep provider secrets out of logs and source control.
- Validate embedding dimensions.
- Reject NaN and infinite vector values.
- Fence stale worker leases.
- Avoid remote API calls inside open database transactions.
- Do not expose draft or unpublished content through retrieval.

## 12. Migration requirements

Create a new Alembic revision after inspecting the current
migration graph.

The migration must:

- Add the vector column.
- Add embedding model metadata.
- Update processing-status constraints.
- Create the ingestion job table.
- Create required foreign keys and indexes.
- Preserve existing document and chunk records.
- Provide a reversible downgrade where safe.

Do not assume the pgvector extension exists merely because
the Python package is installed.

Verify the extension in each target database before migration.

Never run destructive migration tests against development
or production databases.

## 13. Testing requirements

Unit tests:

- Extraction for every supported format.
- Malformed and empty documents.
- Token-aware chunking and overlap.
- Embedding provider response validation.
- Dimension mismatch.
- Job state transitions.
- Job claim and lease expiration.
- Idempotent chunk persistence.
- Retry and dead-letter handling.
- Retrieval filtering and ranking.

Integration tests:

- Upload creates exactly one ingestion job.
- Full extraction-to-indexing pipeline.
- PostgreSQL vector persistence.
- Semantic retrieval.
- Workspace isolation.
- Concurrent workers.
- Worker crash and lease recovery.
- Failed provider request and retry.
- Migration upgrade and downgrade.

Use isolated test databases and fake embedding providers
for deterministic CI.

## 14. Operational requirements

Deploy the ingestion worker as a separate Docker Compose service.

Reuse the existing private document storage configuration.
Ensure API and worker processes see the same persistent storage.

Provide:

- Worker health checks.
- Graceful shutdown.
- Structured logging.
- Retry and dead-letter visibility.
- Database migration instructions.
- Provider credential configuration.
- Recovery runbook.

Do not merge ingestion processing into the existing archive worker.

## 15. Explicit non-goals for M1

Do not implement:

- LLM-generated answers.
- Ticket AI investigation.
- Agent tool execution.
- Human action approvals.
- Hybrid lexical/vector ranking.
- Cross-encoder reranking.
- Multi-modal document processing.
- Legacy DOC conversion.
- Separate microservices or a second vector database.

These can be evaluated in later milestones.

## 16. M1 completion criteria

M1 is complete only when:

1. Uploads create durable ingestion jobs.
2. Supported documents are actually extracted.
3. Text is chunked deterministically.
4. Embeddings are generated and dimension-validated.
5. Vectors persist in PostgreSQL.
6. INDEXED is reached only after successful persistence.
7. Failed jobs recover safely.
8. Semantic retrieval returns relevant citations.
9. Workspace isolation is verified.
10. The authenticated frontend uses live Knowledge Base APIs.
11. Unit, integration, migration and security tests pass.
12. Worker deployment and recovery are documented.


---

## 12. Implementation Reconciliation (M1.1)

This section reconciles the original M1 design baseline with the actual implementation merged into `feature/phase-6-knowledge-base-rag`:

- **Originally planned M1 scope**: Durable `knowledge_ingestion_jobs` table, lease-fenced worker claiming/heartbeat/recovery, document extraction, normalization, SHA-256 hashing, token-aware chunking, pgvector schema, OpenAI embedding provider, and semantic retrieval.
- **Implemented and merged**: All planned M1 components plus version-pinned publishing (`published_version_id`, `revision`, `knowledge_document_publication_events` with append-only trigger and privilege hardening) and frontend Knowledge Base management/publishing UI.
- **Approved scope additions**: LLM chat provider (`gpt-6-luna`), claim-level citation RAG orchestration (`knowledge_rag.py`), `POST /api/v1/workspaces/{workspace_id}/knowledge-bases/{kb_id}/ask`, and live RAG Customer Support Chat UI.
- **Remaining operational follow-up**: Opt-in `knowledge-ingestion-worker` Docker Compose service (`ingestion-worker` profile) and operator runbook (`docs/operations/knowledge-ingestion-worker.md`).
