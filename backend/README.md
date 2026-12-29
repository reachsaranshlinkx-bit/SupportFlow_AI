# SupportFlow AI - Backend

FastAPI backend for SupportFlow AI.

## Requirements
- Python 3.12+
- uv
- Docker & Docker Compose (for local database services)

## Environment Setup

1. Copy the example environment file to create your local `.env`:
   ```bash
   cp backend/.env.example backend/.env
   # On Windows PowerShell:
   # Copy-Item backend/.env.example backend/.env
   ```

2. Customize any local settings in `backend/.env` as needed. Note that `backend/.env` is ignored by Git and should never contain production secrets.

### Production Configuration Security
When running in production (`ENVIRONMENT=production` or `ENVIRONMENT=staging`), the backend strictly enforces database security:
- **No Insecure Defaults:** Default passwords (`postgres`, `local-development-only-change-this`, `change-this`, etc.) are rejected on startup.
- **No Development Databases:** Development/test databases (`supportflow_dev`, `supportflow_test`, `supportflow_migration_test`) are rejected.
- **Explicit Configuration:** Provide explicit production credentials (`POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_SERVER`, `POSTGRES_PORT`) or a normalized `DATABASE_URL`.

## Database Infrastructure Architecture

SupportFlow AI orchestrates two PostgreSQL container services in `docker-compose.yml`:

1. **`postgres-vector` (Host port 5435 - Active Working Database):**
   - Service: `postgres-vector`, container: `supportflow-postgres-pgvector`.
   - Built on `pgvector/pgvector:0.8.7-pg16-bookworm`.
   - On the verified development environment, hosts `supportflow_dev`, `supportflow_test`, and `supportflow_migration_test`.
   - Uses external volume `supportflow_pgvector_data`.
   - Enforces role separation: `supportflow_app` (FastAPI runtime DML only) and `supportflow_migrator` (Alembic migration DDL/DML).

2. **`postgres` (Host port 5433 - Preserved Legacy Database):**
   - Service: `postgres`, container: `supportflow-postgres`.
   - Preserved original PostgreSQL 16 Alpine container with internal volume `supportflow_postgres_data`.
   - Configured via `docker/postgres.env`.

> [!NOTE]
> For complete infrastructure architecture, role separation specifications, backup/restore procedures, and fresh-clone provisioning status, refer to the [Local Development Setup Guide](../docs/local-development-setup.md).

### Starting Services (Configured Workstation)
```bash
# Run from repository root:
docker compose up -d postgres-vector redis
```

### Running Tests & Development Server
```bash
# Run offline unit tests:
uv run pytest -v -m "not integration"

# Run PostgreSQL integration tests (connects strictly to supportflow_test on port 5435):
uv run pytest tests/integration -v

# Run full test suite (1,052 tests):
uv run pytest -q

# Apply migrations:
uv run alembic upgrade head

# Start development server:
uv run uvicorn app.main:app --reload
```
