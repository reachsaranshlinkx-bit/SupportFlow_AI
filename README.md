# SupportFlow_AI

SupportFlow_AI is an enterprise-grade AI customer support platform featuring automated routing, agent co-pilot workflows, real-time collaboration, and retrieval-augmented generation (RAG).

## Documentation & Architecture Guides

- **[Local Development Setup Guide](docs/local-development-setup.md)**: Comprehensive guide for database topology (`postgres-vector` on 5435 vs legacy `postgres` on 5433), least-privilege role separation (`supportflow_app` vs `supportflow_migrator`), backup/restore, and fresh-clone provisioning status.
- **[Backend Documentation](backend/README.md)**: FastAPI backend setup, environment configurations, and API testing.
- **[Frontend Architecture](docs/frontend/phase-4-m5-frontend-architecture.md)**: Next.js frontend architecture and design patterns.

## Development Setup Overview

### 1. Clone the repository
```bash
git clone https://github.com/reachsaranshlinkx-bit/SupportFlow_AI.git
cd SupportFlow_AI
```

### 2. Configure environment files
```bash
# Environment file for the preserved original postgres service (port 5433)
cp docker/postgres.env.example docker/postgres.env

# Backend configuration for FastAPI, Alembic, and test suites (port 5435)
cp backend/.env.example backend/.env
```

### 3. Local Services & Database Provisioning
- **Existing Workstations (with validated `supportflow_pgvector_data` volume):**
  Start the active `postgres-vector` and `redis` services:
  ```bash
  docker compose up -d postgres-vector redis
  ```
- **Fresh Clones:**
  The active application and test databases run on the `postgres-vector` service (port 5435), which mounts the external volume `supportflow_pgvector_data`. On a fresh empty volume, `postgres-vector` runs the automated first-volume initialization script `docker/init-postgres-vector.sh` (using `docker/postgres-vector.env`) to provision the roles, databases, `pgvector` extension, and schema ownership, followed by Alembic migrations and `docker/provision-runtime-permissions.sql`. Refer to the [Fresh-Clone Provisioning Guide](docs/local-development-setup.md#11-fresh-clone-provisioning-postgres-vector) before starting services or applying migrations.

### 4. Running Backend & Tests (Configured Environment)
```bash
cd backend
uv sync

# Run offline unit test suite:
uv run pytest -v -m "not integration"

# Run full regression suite (1,052 tests against local test database):
uv run pytest -q

# Apply migrations and run dev server:
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```
