# Knowledge Upload Archive Worker Operations Guide

This document describes operational checks, filesystem permissions, logging, and recovery behavior for the standalone `knowledge-archive-worker` service.

## Runtime Identity and Host Bind-Mount Permissions

- The worker container (`backend/Dockerfile`) runs as a dedicated non-root user:
  - **UID:** `10001` (`supportflow`)
  - **GID:** `10001` (`supportflow`)
- `docker-compose.yml` bind-mounts `./backend/var/private-documents` to `/app/var/private-documents`.
- On **Linux hosts**, ensure the host directory is owned or writable by UID `10001` before starting the service:
  ```bash
  mkdir -p backend/var/private-documents
  sudo chown -R 10001:10001 backend/var/private-documents
  ```
- On **Windows Docker Desktop**, Docker Desktop manages Linux VM bind-mount permissions transparently.

## Inspecting Container Health

Check Docker's health status for `supportflow-archive-worker`:

```bash
docker ps --filter name=supportflow-archive-worker
docker inspect --format='{{json .State.Health}}' supportflow-archive-worker
```

## Inspecting Worker Heartbeat Freshness

The worker writes its atomic health snapshot to `/tmp/supportflow-archive-worker-health.json` every 10 seconds independently of long-running archive I/O.

Evaluate the snapshot directly inside the container:

```bash
docker exec supportflow-archive-worker python -m app.workers.health_check
```

Healthy output reports:
- `healthy: worker_heartbeat_current; heartbeat_age_seconds=...; consecutive_cycle_exceptions=0`

Unhealthy output exits with code `1` and reports the specific reason (`health_file_missing`, `worker_not_running`, `heartbeat_stale`, `heartbeat_timestamp_in_future`, or `repeated_cycle_failures`).

## Inspecting Recent Worker Logs

The worker emits single-line structured JSON logs to `stdout` with `json-file` rotation (`max-size: 10m`, `max-file: 5`):

```bash
docker compose logs --tail=100 -f knowledge-archive-worker
```

Each JSON log line includes `timestamp`, `level`, `logger`, `message`, and structured context fields such as:
- `archive_writer_outcome`, `archive_verifier_outcome`
- `archive_batch_id`, `archive_writer_batch_id`, `verification_batch_id`
- `writer_recovered_count`, `verifier_recovered_count`, `total_recovered_count`
- `writer_error_code`, `verifier_error_code` (when present)

## Unhealthy vs. Exited Containers and Restart Policy Limitations

- **Exited container:** The main Python process terminated. Docker Compose's `restart: unless-stopped` policy automatically restarts an exited container (unless manually stopped).
- **Unhealthy container:** The main Python process is still running, but `python -m app.workers.health_check` returned exit code `1` (for example, `consecutive_cycle_exceptions >= 5` during a persistent database outage or a stale heartbeat).
- **Important limitation:** `restart: unless-stopped` **does not** restart an `unhealthy` container while its process remains alive.

### What to Do When the Container Becomes Unhealthy

1. Inspect the health check reason:
   ```bash
   docker exec supportflow-archive-worker python -m app.workers.health_check
   ```
2. Inspect any `manual_review` archive batches (read-only) using the archive inspection CLI; see [Knowledge Archive Recovery Runbook](knowledge-archive-recovery.md):
   ```powershell
   uv run python -m app.cli.inspect_knowledge_upload_archives --limit 50
   ```
3. Inspect recent structured JSON logs for `ERROR` or `WARNING` entries (DB connectivity, storage permission errors, `manual_review` escalations, or `writer_recovered_count` / `verifier_recovered_count` spikes):
   ```bash
   docker compose logs --tail=200 knowledge-archive-worker
   ```
3. Verify PostgreSQL (`postgres-vector`) health and network reachability.
4. Once the underlying dependency issue is resolved, if the worker has not recovered on its next poll cycle, restart the worker container explicitly:
   ```bash
   docker compose restart knowledge-archive-worker
   ```
