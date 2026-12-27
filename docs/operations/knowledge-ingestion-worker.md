# Knowledge Ingestion Worker — Operations Guide

## 1. Overview

The `knowledge-ingestion-worker` service processes durable `knowledge_ingestion_jobs` from PostgreSQL:

1. Claims pending/retryable jobs with lease fencing (`lease_token` + `lease_expires_at`).
2. Reads uploaded documents from shared private storage (`/app/var/private-documents`).
3. Extracts text (PDF, DOCX, TXT, Markdown), normalizes, and chunks into token-bounded segments.
4. Generates embeddings via OpenAI (`OPENAI_EMBEDDING_MODEL`) outside database transactions.
5. Atomically persists `document_chunks`, updates `knowledge_document_versions` to `indexed`, and completes the job.

> **Cost Notice:** Live worker execution calls the OpenAI Embeddings API and **may incur OpenAI API usage charges**.

---

## 2. Local Prerequisites

- Docker & Docker Compose v2
- `postgres-vector` service running and healthy, migrated to current Alembic head
- `backend/.env.ingestion-worker` populated from [`.env.ingestion-worker.example`](../../backend/.env.ingestion-worker.example)
- Shared private document storage directory (`./backend/var/private-documents`) accessible to both the API and worker

---

## 3. Environment Configuration

Create `backend/.env.ingestion-worker` (gitignored) with:

- `DATABASE_URL`: PostgreSQL connection string (`postgresql+asyncpg://supportflow_app:...@postgres-vector:5432/...`)
- `DOCUMENT_STORAGE_ROOT=/app/var/private-documents`
- `OPENAI_API_KEY`: Required for live embedding generation (never commit real keys)

---

## 4. Validate Compose Configuration

```bash
docker compose --profile ingestion-worker config --quiet
```

---

## 5. Start and Stop the Worker

The worker uses the opt-in `ingestion-worker` profile so it never starts accidentally during ordinary `docker compose up`:

```bash
# Start explicitly
docker compose --profile ingestion-worker up -d knowledge-ingestion-worker

# Graceful stop (waits up to stop_grace_period: 5m)
docker compose --profile ingestion-worker stop knowledge-ingestion-worker
```

---

## 6. Health & Heartbeat Inspection

```bash
# Container health status
docker inspect --format='{{.State.Health.Status}}' supportflow-knowledge-ingestion-worker

# Run health-check module directly
docker compose --profile ingestion-worker exec knowledge-ingestion-worker \
  python -m app.workers.knowledge_ingestion_health_check
```

> **Operational Note:** The Docker health check primarily verifies worker process liveness through its heartbeat and consecutive cycle-exception state. A `healthy` status does not guarantee that PostgreSQL or OpenAI is currently reachable, that the ingestion queue is draining, or that individual jobs are succeeding. Because heartbeat reporting is independent of job processing, a stalled or long-running cycle may still have a fresh heartbeat. Operators should inspect structured logs and job statuses when investigating lack of progress, even if the container reports `healthy`.

---

## 7. Structured Log Inspection

```bash
docker compose --profile ingestion-worker logs -f --tail=100 knowledge-ingestion-worker
```

---

## 8. Failed Jobs, Dead-Letter Monitoring, and Expired Lease Recovery

- **Transient failures** transition jobs to `retry_wait` with bounded exponential backoff + jitter and preserve `indexed` on previously indexed versions (or reset non-indexed versions to `pending`).
- **Permanent failures** or exhausted `max_attempts` transition jobs to `dead_letter` (`dead_lettered_at` set) and set non-indexed versions to `failed`.
- **Expired leases** (`status = 'processing'` and `lease_expires_at <= now()`) are automatically reclaimed by `recover_expired_knowledge_ingestion_jobs()` without incrementing `attempt_count`.

---

## 9. Shared Document Storage Requirements

Both the FastAPI backend and `knowledge-ingestion-worker` must mount `./backend/var/private-documents` to `/app/var/private-documents` so uploaded files are readable by the worker.

---

## 10. Troubleshooting

- **Unhealthy container**: Check `DATABASE_URL`, `postgres-vector` health, and `knowledge_ingestion_health_check` output.
- **Jobs stuck in `retry_wait` / `dead_letter`**: Inspect `last_error_code` on `knowledge_ingestion_jobs` and structured worker logs; verify `OPENAI_API_KEY` and storage mount permissions.
