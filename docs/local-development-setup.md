# Local Development Database Infrastructure & Setup Guide

This guide describes the verified database topology, Docker services, credential configuration, role-separation architecture, and current provisioning status for **SupportFlow_AI**.

---

## 1. Prerequisites

Before setting up the repository, ensure your development machine has the following tools installed and running:

- **Docker Desktop** (or Docker Engine v24+ with Docker Compose v2.20+)
  - Verify with: `docker compose version`
- **Python 3.12+**
  - Verify with: `python --version` (or `python3 --version`)
- **uv** (high-performance Python package installer and virtualenv manager)
  - Verify with: `uv --version`
- **Node.js 20+ and npm** (if developing or testing the frontend application)
  - Verify with: `node -v` and `npm -v`
- **Git**

---

## 2. Cloning the Repository

Clone the SupportFlow_AI repository to your local workstation:

```bash
git clone https://github.com/reachsaranshlinkx-bit/SupportFlow_AI.git
cd SupportFlow_AI
```

---

## 3. Database Topology & Service Architecture

SupportFlow_AI defines two PostgreSQL services and one Redis service in `docker-compose.yml`:

| Service Name | Container Name | Image | Host Port | Internal Port | Volume | Status & Role |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`postgres-vector`** | `supportflow-postgres-pgvector` | `pgvector/pgvector:0.8.7-pg16-bookworm` | `127.0.0.1:5435` | `5432` | `supportflow_pgvector_data` *(external)* | **Active Working Database Service**<br>Hosts application (`supportflow_dev`), integration test (`supportflow_test`), and migration test (`supportflow_migration_test`) databases with pgvector support. |
| **`postgres`** | `supportflow-postgres` | `postgres:16-alpine` | `127.0.0.1:5433` | `5432` | `supportflow_postgres_data` | **Preserved Legacy Database Service**<br>Retained for configuration compatibility and legacy database assets from earlier development phases. |
| **`redis`** | `supportflow-redis` | `redis:7-alpine` | `127.0.0.1:6379` | `6379` | In-memory / ephemeral | **Cache & Rate Limiting**<br>Session management, JWT token revocation tracking, and sliding-window rate limiting. |

### Topology Details

1. **Active Database Service (`postgres-vector`, Port 5435):**
   - Managed via Docker Compose as service `postgres-vector`.
   - Bound to host port **`5435`** (`127.0.0.1:5435:5432`).
   - Connects to the external Docker volume `supportflow_pgvector_data`.
   - On the verified developer workstation, this instance houses all three working databases:
     - `supportflow_dev`: Primary application development database.
     - `supportflow_test`: Isolated test database for pytest integration tests.
     - `supportflow_migration_test`: Dedicated test database for Alembic migration lifecycle tests.
   - Built with PostgreSQL 16 and the `pgvector` extension (`0.8.7`) for Phase 6 Knowledge Base Retrieval-Augmented Generation (RAG).
   - Healthcheck: `pg_isready -U sf_restore -d supportflow_dev` (uses administrative restore role `sf_restore`).

2. **Preserved Legacy Service (`postgres`, Port 5433):**
   - Managed via Docker Compose as service `postgres`.
   - Bound to host port **`5433`** (`127.0.0.1:${POSTGRES_PORT:-5433}:5432`).
   - Uses the internal Compose volume `supportflow_postgres_data`.
   - Loads container credentials from `docker/postgres.env`.
   - Preserves earlier operational data and includes `./docker/init-test-db.sql` for initial volume initialization.

---

## 4. Role Separation & Security Architecture

The active database instance enforces strict **least-privilege role separation** between runtime application operations and database migrations:

```
+-----------------------------------------------------------------------------------+
|                           PostgreSQL (postgres-vector:5435)                       |
|                                                                                   |
|  +---------------------------+        +----------------------------------------+  |
|  |     supportflow_app       |        |          supportflow_migrator          |  |
|  |  (FastAPI Application)    |        |           (Alembic Runner)             |  |
|  +---------------------------+        +----------------------------------------+  |
|  | * DML: SELECT, INSERT,    |        | * DDL: CREATE, ALTER, DROP             |  |
|  |   UPDATE, DELETE on data  |        | * Full schema & table ownership        |  |
|  | * USAGE, SELECT on seqs   |        | * alembic_version table management     |  |
|  | * Pre-created vector ops  |        | * Data migration DML                   |  |
|  |                           |        |                                        |  |
|  | [!] NO alembic_version    |        |                                        |  |
|  | [!] NO DDL / schema mods  |        |                                        |  |
|  +---------------------------+        +----------------------------------------+  |
+-----------------------------------------------------------------------------------+
```

### Role Specifications

1. **`supportflow_app` (Application Runtime Role):**
   - Used by the FastAPI web service and development CLI operations.
   - Configured via `DATABASE_URL` (or discrete `POSTGRES_*` settings).
   - **Permissions:** Strict Data Manipulation Language (DML) only (`SELECT`, `INSERT`, `UPDATE`, `DELETE`) on application data tables.
   - **Sequences:** `USAGE` and `SELECT` on primary key sequences.
   - **Critical Restrictions:**
     - Must **NOT** have `UPDATE`, `INSERT`, or `DELETE` permissions on the `alembic_version` table.
     - Must **NOT** have Data Definition Language (DDL) permissions (cannot `CREATE`, `ALTER`, or `DROP` tables, views, or schemas).
     - Must **NOT** have superuser or extension management privileges; consumes pre-installed `vector` types and operators without possessing extension-management rights.

2. **`supportflow_migrator` (Migration Role):**
   - Used exclusively by standalone Alembic migrations (`alembic upgrade head`) and test runners.
   - Configured via `MIGRATION_DATABASE_URL` in `backend/.env`.
   - **Permissions:** Full DDL rights (table creation, alteration, index management, constraints).
   - **Schema Management:** Schema ownership or explicit DDL permissions on `public`.
   - **Version Tracking:** Full management rights over `alembic_version` (creation, inspection, and update of schema revision hashes).
   - **Test Suites:** Used by `SUPPORTFLOW_TEST_DATABASE_URL` and `SUPPORTFLOW_MIGRATION_DATABASE_URL` to apply migrations dynamically before integration tests run.

3. **`sf_restore` / Administrative Account:**
   - Dedicated administrative/restore role used for container healthchecks (`pg_isready -U sf_restore -d supportflow_dev`) and database backup/restore operations.

> [!IMPORTANT]
> **Role Provisioning Status:**
> Fresh-clone role provisioning is automated on first volume initialization: the official PostgreSQL image initializes the `sf_restore` administrative account from `POSTGRES_USER` (configured in `docker/postgres-vector.env`), while `docker/init-postgres-vector.sh` creates `supportflow_app`, `supportflow_migrator`, the three databases, `vector`, and `public` schema ownership. After running Alembic migrations as `supportflow_migrator`, `docker/provision-runtime-permissions.sql` applies least-privilege runtime grants as `sf_restore`. Existing initialized volumes are never altered by `/docker-entrypoint-initdb.d/`. See **Section 11** for the full fresh-clone procedure.

---

## 5. Environment Files Configuration

SupportFlow_AI uses two environment files:
1. `docker/postgres.env`: Used by Compose to configure the preserved original `postgres` container (port 5433).
2. `backend/.env`: Used by FastAPI, Alembic, and pytest (targeting `postgres-vector` on port 5435).

> [!IMPORTANT]
> Both `docker/postgres.env` and `backend/.env` are Git-ignored. Never commit real credentials, passwords, or secret keys to version control.

### Step 5.1: Create `docker/postgres.env`

```bash
# Linux / macOS / Git Bash:
cp docker/postgres.env.example docker/postgres.env

# Windows PowerShell:
Copy-Item docker/postgres.env.example docker/postgres.env
```

`docker/postgres.env` defines the credentials for the preserved port 5433 service:

```dotenv
POSTGRES_USER=postgres
POSTGRES_PASSWORD=replace-with-a-unique-strong-local-password
POSTGRES_DB=supportflow_dev
```

### Step 5.2: Create and Configure `backend/.env`

```bash
# Linux / macOS / Git Bash:
cp backend/.env.example backend/.env

# Windows PowerShell:
Copy-Item backend/.env.example backend/.env
```

Configure `backend/.env` to connect to the active `postgres-vector` service on port **5435**:

```dotenv
# Operational Database Settings (Connected to postgres-vector on port 5435)
POSTGRES_SERVER=localhost
POSTGRES_PORT=5435
POSTGRES_USER=supportflow_app
POSTGRES_PASSWORD=replace-with-local-app-password
POSTGRES_DB=supportflow_dev
POSTGRES_SSL_MODE=disable

# Verified Role-Separated Database Connection URLs (Port 5435)
DATABASE_URL=postgresql+asyncpg://supportflow_app:replace-with-local-app-password@localhost:5435/supportflow_dev
MIGRATION_DATABASE_URL=postgresql+asyncpg://supportflow_migrator:replace-with-local-migrator-password@localhost:5435/supportflow_dev

# Test & Migration Database Configuration (Port 5435)
# Integration and migration tests run schema migrations and require the supportflow_migrator role:
SUPPORTFLOW_TEST_DATABASE_URL=postgresql+asyncpg://supportflow_migrator:replace-with-local-migrator-password@localhost:5435/supportflow_test
SUPPORTFLOW_MIGRATION_DATABASE_URL=postgresql+asyncpg://supportflow_migrator:replace-with-local-migrator-password@localhost:5435/supportflow_migration_test

# Redis Configuration (Port 6379)
REDIS_URL=redis://127.0.0.1:6379/0

# Security (JWT secret key of at least 32 characters)
JWT_SECRET_KEY=local-development-jwt-secret-key-change-this-in-production-min32chars
```

---

## 6. Fresh Clone Status vs. Existing Workstation

It is vital to distinguish between an existing configured development workstation and a brand-new clone of this repository:

### 6.1 Existing Developer Workstation
On an existing developer workstation where the external named volume `supportflow_pgvector_data` already exists:
- The volume contains pre-initialized `supportflow_dev`, `supportflow_test`, and `supportflow_migration_test` databases.
- The `vector` extension is enabled.
- The `supportflow_app`, `supportflow_migrator`, and `sf_restore` roles are already provisioned with verified permissions.
- Services start immediately with:
  ```bash
  docker compose up -d postgres-vector redis
  ```

### 6.2 Fresh Clone (Automated First-Volume Provisioning)
On a fresh clone on a new machine:
- The external volume `supportflow_pgvector_data` **does not exist**.
- Attempting to run `docker compose up` before creating the volume will fail because Compose expects `supportflow_pgvector_data` to exist externally:
  ```text
  volume "supportflow_pgvector_data" declared as external, but could not be found
  ```
- When you create `docker/postgres-vector.env`, run the credential preflight, create `supportflow_pgvector_data`, and start `postgres-vector`, the official PostgreSQL image initializes `sf_restore` from `POSTGRES_USER` and executes `docker/init-postgres-vector.sh` on the empty volume to create `supportflow_migrator`, `supportflow_app`, all three databases (`supportflow_dev`, `supportflow_test`, `supportflow_migration_test`), the `vector` extension, and `public` schema ownership.
- Existing initialized volumes are **never** modified or reset by `docker/init-postgres-vector.sh`. Never delete `supportflow_pgvector_data` (`docker compose down -v` or `docker volume rm`).
- Follow **Section 11 (Fresh-Clone Provisioning)** for the complete step-by-step procedure, including Alembic migrations and post-migration `docker/provision-runtime-permissions.sql` execution.

---

## 7. Starting Local Services (Existing Workstation)

On an existing workstation with the validated external volume, start the active database and Redis:

```bash
docker compose up -d postgres-vector redis
```

*(Optional: Start the legacy service `docker compose up -d postgres` if accessing legacy data on port 5433).*

### Verifying Service Health

```bash
docker compose ps
```

Expected status:
```text
NAME                            IMAGE                                   STATUS                    PORTS
supportflow-postgres-pgvector   pgvector/pgvector:0.8.7-pg16-bookworm   Up (healthy)              127.0.0.1:5435->5432/tcp
supportflow-redis               redis:7-alpine                          Up (healthy)              127.0.0.1:6379->6379/tcp
```

Verify connectivity using the configured health checks:

```bash
# postgres-vector health check (port 5435)
docker compose exec postgres-vector pg_isready -U sf_restore -d supportflow_dev

# Redis health check (port 6379)
docker compose exec redis redis-cli ping
```

---

## 8. Running Application & Test Suite

### Install Dependencies

```bash
cd backend
uv sync
```

### Apply Migrations (when databases and roles exist)

```bash
uv run alembic upgrade head
```

Alembic connects through `MIGRATION_DATABASE_URL` on port 5435 using `supportflow_migrator`.

### Start Development Server

```bash
uv run uvicorn app.main:app --reload --port 8000
```

FastAPI connects through `DATABASE_URL` on port 5435 using `supportflow_app`.

### Execute Test Suite

```bash
# Run unit and offline tests:
uv run pytest -v -m "not integration"

# Run PostgreSQL integration tests (connects strictly to supportflow_test on port 5435):
uv run pytest tests/integration -v

# Run full regression suite (1,052 tests):
uv run pytest -q
```

---

## 9. Backup and Restore Procedures

Backup and restore operations must target the **active** database container (`postgres-vector` / `supportflow-postgres-pgvector`, port 5435) using the administrative restore account `sf_restore`.

### 9.1 Backing up `supportflow_dev`

To create a timestamped, custom-format compressed backup:

```bash
# 1. Generate dump inside the active container
docker compose exec postgres-vector pg_dump -U sf_restore -d supportflow_dev -F c -b -v -f /tmp/supportflow_dev_backup.dump

# 2. Copy dump file to host
docker cp supportflow-postgres-pgvector:/tmp/supportflow_dev_backup.dump ./supportflow_dev_backup.dump

# 3. Clean up container temporary file
docker compose exec postgres-vector rm /tmp/supportflow_dev_backup.dump
```

*(To backup the preserved original PostgreSQL 16 container on port 5433, target service `postgres`, container `supportflow-postgres`, with `-U postgres` instead).*

### 9.2 Restoring `supportflow_dev`

> [!WARNING]
> **Caution on `pg_restore --clean`:**
> The `--clean` flag instructs `pg_restore` to **DROP** existing database objects (tables, types, sequences, indexes) before recreating them.
> - Only run this against a deliberately verified restoration target.
> - Always generate a verified backup of the current database before running a clean restore.

```bash
# 1. Copy backup file into the active container
docker cp ./supportflow_dev_backup.dump supportflow-postgres-pgvector:/tmp/supportflow_dev_backup.dump

# 2. Restore into target database
docker compose exec postgres-vector pg_restore -U sf_restore -d supportflow_dev --clean --if-exists -v /tmp/supportflow_dev_backup.dump

# 3. Clean up container temporary file
docker compose exec postgres-vector rm /tmp/supportflow_dev_backup.dump
```

---

## 10. Safe Database Credential Management & Troubleshooting

### Safe Credential Rotation (Never Delete Volumes)

> [!CAUTION]
> **Never run `docker compose down -v` or `docker volume rm` to resolve password mismatches or authentication errors.**
> Deleting database volumes causes permanent, irreversible data loss.

**Understanding PostgreSQL Password Behavior:**
PostgreSQL Docker containers only inspect `POSTGRES_PASSWORD` when initializing a brand-new, empty data directory. If a data volume already exists, modifying `POSTGRES_PASSWORD` in `docker/postgres.env` or `backend/.env` **has no effect** on the password stored inside PostgreSQL.

**Safe Coordinated Credential Rotation:**
1. **Backup First:** Create a verified backup using `pg_dump` as documented above.
2. **Rotate Password Inside PostgreSQL:** Connect as administrator and execute:
   ```sql
   ALTER USER supportflow_app WITH PASSWORD 'new-secure-app-password';
   ALTER USER supportflow_migrator WITH PASSWORD 'new-secure-migrator-password';
   ```
3. **Update Environment Files in Lockstep:** Update `backend/.env` with the new passwords and restart application processes.

### Common Troubleshooting Scenarios

#### Scenario 1: `volume "supportflow_pgvector_data" declared as external, but could not be found`
- **Cause:** Fresh clone without the pre-existing external volume.
- **Resolution:** Follow **Section 11 (Fresh-Clone Provisioning)** to create `docker/postgres-vector.env`, validate credentials, create `supportflow_pgvector_data`, and initialize `postgres-vector`.

#### Scenario 2: `open docker/postgres.env: no such file or directory`
- **Cause:** `docker/postgres.env` was not created before running Compose commands targeting the `postgres` service.
- **Resolution:** Copy `docker/postgres.env.example` to `docker/postgres.env`.

#### Scenario 3: `CRITICAL SAFETY VIOLATION: Integration engine connected to 'supportflow_dev'`
- **Cause:** `SUPPORTFLOW_TEST_DATABASE_URL` is pointing to `supportflow_dev` instead of `supportflow_test`.
- **Resolution:** Ensure `backend/.env` specifies `/supportflow_test` on port 5435. The test framework prevents execution against development or production databases.

#### Scenario 4: `MIGRATION_DATABASE_URL must be explicitly configured for database migrations`
- **Cause:** `alembic upgrade head` was executed without `MIGRATION_DATABASE_URL` in `backend/.env`.
- **Resolution:** Set `MIGRATION_DATABASE_URL=postgresql+asyncpg://supportflow_migrator:<password>@localhost:5435/supportflow_dev` in `backend/.env`.

#### Scenario 5: Port Conflict on 5435, 5433, or 6379
- **Cause:** Another service is listening on one of the required host ports.
- **Resolution:** Identify and stop the conflicting service:
  - Windows: `netstat -ano | findstr :5435`
  - Linux/macOS: `lsof -i :5435`


---

## 11. Fresh-Clone Provisioning (`postgres-vector`)

On a brand-new clone (where `supportflow_pgvector_data` does not yet exist or is empty), `postgres-vector` initializes roles, databases, `pgvector`, and schema ownership automatically on **first volume startup only** via `docker/init-postgres-vector.sh`. Existing volumes are never modified or reset by `/docker-entrypoint-initdb.d/`.

> [!CAUTION]
> **Never delete `supportflow_pgvector_data`** (`docker compose down -v`, `docker volume rm supportflow_pgvector_data`, or `docker volume prune`).

### Step 1 — Create Local Environment File & Run Credential Preflight

**Windows PowerShell:**
```powershell
Copy-Item docker\postgres-vector.env.example docker\postgres-vector.env
# Edit docker\postgres-vector.env and replace all REPLACE_WITH_* placeholders
```

**Linux / WSL:**
```bash
cp docker/postgres-vector.env.example docker/postgres-vector.env
# Edit docker/postgres-vector.env and replace all REPLACE_WITH_* placeholders
```

**Preflight validation (must pass before initializing a fresh volume; never prints password values):**

Use cryptographically random credentials (for example, 64-character hexadecimal passwords). All three passwords (`POSTGRES_PASSWORD`, `SUPPORTFLOW_MIGRATOR_PASSWORD`, and `SUPPORTFLOW_APP_PASSWORD`) must be non-empty, at least 32 characters long, free of `REPLACE_WITH_*` placeholders, and **unique** (no two roles may share the same password).

**Windows PowerShell:**
```powershell
$envLines = Get-Content docker\postgres-vector.env
$keys = @("POSTGRES_PASSWORD", "SUPPORTFLOW_MIGRATOR_PASSWORD", "SUPPORTFLOW_APP_PASSWORD")
$seen = @{}
foreach ($key in $keys) {
  $line = $envLines | Where-Object { $_ -match "^${key}=" } | Select-Object -First 1
  $val = if ($line) { ($line -split "=", 2)[1].Trim() } else { "" }
  if ([string]::IsNullOrEmpty($val) -or $val -like "REPLACE_WITH_*" -or $val.Length -lt 32) {
    Write-Error "ERROR: $key is missing, placeholder, or too short (<32 chars)."
    exit 1
  }
  if ($seen.ContainsKey($val)) {
    Write-Error "ERROR: All three passwords must be unique."
    exit 1
  }
  $seen[$val] = $true
}
Write-Host "Credential preflight passed."
```

**Linux / WSL:**
```bash
seen_passwords=""
for key in POSTGRES_PASSWORD SUPPORTFLOW_MIGRATOR_PASSWORD SUPPORTFLOW_APP_PASSWORD; do
  val=$(grep -E "^${key}=" docker/postgres-vector.env | head -n1 | cut -d= -f2- | tr -d '\r')
  if [ -z "$val" ] || [[ "$val" == REPLACE_WITH_* ]] || [ "${#val}" -lt 32 ]; then
    echo "ERROR: $key is missing, placeholder, or too short (<32 chars)." >&2
    exit 1
  fi
  if printf '%s\n' "$seen_passwords" | grep -Fqx "$val"; then
    echo "ERROR: All three passwords must be unique." >&2
    exit 1
  fi
  seen_passwords="${seen_passwords}${val}"$'\n'
done
echo "Credential preflight passed."
```

### Step 2 — Create External Volume (Fresh Clone Only) and Start `postgres-vector`

```bash
docker volume create supportflow_pgvector_data
docker compose up -d postgres-vector
```

### Step 3 — Run Alembic Migrations as `supportflow_migrator`

A single `alembic upgrade head` invocation migrates **only one** database. Run it separately for each of `supportflow_dev`, `supportflow_test`, and `supportflow_migration_test` using `MIGRATION_DATABASE_URL` with role `supportflow_migrator` on host port `5435`. Keep separate virtual environments for Windows and WSL (do not share `.venv` across OSes).

**Windows PowerShell (using a Windows-only virtual environment outside the repo):**
```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "SupportFlow_AI\.venv-win"
Push-Location backend
try {
  uv sync --locked
  if ($LASTEXITCODE -ne 0) { throw "uv sync failed." }

  $migratorLine = Get-Content ..\docker\postgres-vector.env | Where-Object { $_ -match "^SUPPORTFLOW_MIGRATOR_PASSWORD=" } | Select-Object -First 1
  $migratorPw = if ($migratorLine) { ($migratorLine -split "=", 2)[1].Trim() } else { "" }
  if ([string]::IsNullOrEmpty($migratorPw)) { throw "SUPPORTFLOW_MIGRATOR_PASSWORD is missing." }

  $winPython = Join-Path $env:UV_PROJECT_ENVIRONMENT "Scripts\python.exe"
  foreach ($db in @("supportflow_dev", "supportflow_test", "supportflow_migration_test")) {
    $env:MIGRATION_DATABASE_URL = "postgresql+asyncpg://supportflow_migrator:${migratorPw}@127.0.0.1:5435/$db"
    & $winPython -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic migration failed for $db." }
  }
} finally {
  Remove-Item Env:MIGRATION_DATABASE_URL -ErrorAction SilentlyContinue
  Remove-Variable migratorPw, migratorLine -ErrorAction SilentlyContinue
  Pop-Location
}
```

**Linux / WSL (using a Linux-only virtual environment outside the shared repo):**
```bash
set -Eeuo pipefail
export UV_PROJECT_ENVIRONMENT="$HOME/.local/share/supportflow-ai/venv-linux"
cleanup_env() {
  unset MIGRATION_DATABASE_URL SUPPORTFLOW_MIGRATOR_PASSWORD
}
trap cleanup_env EXIT

cd backend
uv sync --locked

linux_python="$UV_PROJECT_ENVIRONMENT/bin/python"
if [ ! -x "$linux_python" ]; then
  echo "ERROR: Linux Python executable not found at $linux_python." >&2
  exit 1
fi

SUPPORTFLOW_MIGRATOR_PASSWORD=$(grep -E '^SUPPORTFLOW_MIGRATOR_PASSWORD=' ../docker/postgres-vector.env | head -n1 | cut -d= -f2- | tr -d '\r')
if [ -z "$SUPPORTFLOW_MIGRATOR_PASSWORD" ]; then
  echo "ERROR: SUPPORTFLOW_MIGRATOR_PASSWORD is missing." >&2
  exit 1
fi

for db in supportflow_dev supportflow_test supportflow_migration_test; do
  MIGRATION_DATABASE_URL="postgresql+asyncpg://supportflow_migrator:${SUPPORTFLOW_MIGRATOR_PASSWORD}@127.0.0.1:5435/${db}" \
    "$linux_python" -m alembic upgrade head
done
```

### Step 4 — Provision Runtime Permissions as `sf_restore`

After migrations complete, execute `docker/provision-runtime-permissions.sql` as `sf_restore` in **each** of the three databases:

```bash
for db in supportflow_dev supportflow_test supportflow_migration_test; do
  docker compose exec -T postgres-vector psql -U sf_restore -d "$db" -v ON_ERROR_STOP=1 < docker/provision-runtime-permissions.sql
done
```

**Windows PowerShell:**
```powershell
docker compose cp docker\provision-runtime-permissions.sql postgres-vector:/tmp/provision-runtime-permissions.sql
if ($LASTEXITCODE -ne 0) { throw "Failed to copy runtime permissions SQL into postgres-vector." }
try {
  foreach ($db in @("supportflow_dev", "supportflow_test", "supportflow_migration_test")) {
    docker compose exec -T postgres-vector psql -X -U sf_restore -d $db -v ON_ERROR_STOP=1 -f /tmp/provision-runtime-permissions.sql
    if ($LASTEXITCODE -ne 0) { throw "Runtime permission provisioning failed for $db." }
  }
} finally {
  docker compose exec -T postgres-vector rm -f /tmp/provision-runtime-permissions.sql | Out-Null
}
```

### Step 5 — Verify Roles, Extensions, and Permissions

```bash
docker compose exec -T postgres-vector psql -U sf_restore -d supportflow_dev -c "\du" -c "\dx" -c "\dn+"
```

### Step 6 — Safe Disposable Fresh-Volume Test (`supportflow_pgvector_bootstrap_test`)

To test fresh-volume initialization without touching `supportflow_pgvector_data` or port `5435`, use a disposable volume and container on port `5439`:

```bash
docker volume create supportflow_pgvector_bootstrap_test
docker run -d --name supportflow-pgvector-bootstrap-test \
  --env-file docker/postgres-vector.env \
  -p 127.0.0.1:5439:5432 \
  -v supportflow_pgvector_bootstrap_test:/var/lib/postgresql/data \
  -v "$(pwd)/docker/init-postgres-vector.sh:/docker-entrypoint-initdb.d/01-init-postgres-vector.sh:ro" \
  pgvector/pgvector:0.8.7-pg16-bookworm
```

After verifying databases, roles, `vector`, `public` schema ownership, and post-migration `provision-runtime-permissions.sql`, clean up **only** the disposable test container and volume:

```bash
docker rm -f supportflow-pgvector-bootstrap-test
docker volume rm supportflow_pgvector_bootstrap_test
```


---

## Docker Compose Host Ports & Redis Persistence

- **Default pgvector host port**: `5435` (override via `PGVECTOR_PORT` in root `.env`).
- **Default Redis host port**: `6379` (override via `REDIS_PORT` in root `.env`).
- **Root `.env` vs `backend/.env`**: Root `.env` controls Docker Compose host-port interpolation (`PGVECTOR_PORT`, `REDIS_PORT`). If you override `PGVECTOR_PORT`, update every applicable PostgreSQL connection URL configured and used in your `backend/.env` (such as `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `SUPPORTFLOW_TEST_DATABASE_URL`, `SUPPORTFLOW_MIGRATION_DATABASE_URL`, and `SUPPORTFLOW_OPERATOR_BOOTSTRAP_TEST_DATABASE_URL`, if configured). Similarly, if you override `REDIS_PORT`, update `REDIS_URL` in `backend/.env` to match.
- **Redis persistence**: `redis` mounts the Compose-managed named volume `supportflow_redis_data` at `/data`, which retains Redis persistence files across container recreation when the volume is kept. However, a mounted volume alone does not guarantee that every latest write survives an unexpected failure—actual durability depends on Redis's configured snapshot/AOF policy. Redis is used for cache, rate limiting, and session-related transient state, not as the authoritative application database.
