# SupportFlow AI - Backend

FastAPI backend for SupportFlow AI.

## Requirements
- Python 3.12+
- uv
- Docker & Docker Compose (for local PostgreSQL)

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

## Database Setup (Docker Compose)

SupportFlow uses PostgreSQL 16. Development and testing use separate databases:
- **`supportflow_dev`**: Primary local development database.
- **`supportflow_test`**: Isolated automated test database.

### 1. Start PostgreSQL
Run from the repository root:
```bash
docker compose --env-file backend/.env up -d postgres
```

### 2. Database Initialization
When initializing a fresh data volume, `./docker/init-test-db.sql` automatically runs via `/docker-entrypoint-initdb.d/` to create `supportflow_test` alongside `supportflow_dev`.

> **Note on Existing Volumes:** PostgreSQL entrypoint scripts only execute when the data directory is initially empty. If you are reusing a pre-existing volume that does not yet contain `supportflow_test`, create it manually:
> ```bash
> docker compose exec postgres psql -U postgres -c "CREATE DATABASE supportflow_test;"
> ```

### 3. Stop PostgreSQL
```bash
docker compose down
```

## Running Tests & Development Server

```bash
# Run tests
uv run pytest -v

# Start development server
uv run uvicorn app.main:app --reload
```
