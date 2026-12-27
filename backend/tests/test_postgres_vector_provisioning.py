"""Unit tests for fresh-clone postgres-vector provisioning assets."""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DOCKER_DIR = REPO_ROOT / "docker"
ENV_EXAMPLE_PATH = DOCKER_DIR / "postgres-vector.env.example"
INIT_SCRIPT_PATH = DOCKER_DIR / "init-postgres-vector.sh"
COMPOSE_PATH = REPO_ROOT / "docker-compose.yml"
GITIGNORE_PATH = REPO_ROOT / ".gitignore"


def test_postgres_vector_env_example_has_required_placeholders():
    content = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")
    for key in (
        "POSTGRES_USER=sf_restore",
        "POSTGRES_PASSWORD=REPLACE_WITH_",
        "POSTGRES_DB=postgres",
        "SUPPORTFLOW_MIGRATOR_PASSWORD=REPLACE_WITH_",
        "SUPPORTFLOW_APP_PASSWORD=REPLACE_WITH_",
    ):
        assert key in content


def test_gitignore_ignores_postgres_vector_env():
    lines = {
        line.strip()
        for line in GITIGNORE_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert "/docker/postgres-vector.env" in lines


def test_docker_compose_preserves_external_volume_and_mounts_init_script():
    content = COMPOSE_PATH.read_text(encoding="utf-8")
    assert "postgres-vector:" in content
    assert "pgvector/pgvector:0.8.7-pg16-bookworm" in content
    assert "docker/postgres-vector.env" in content
    assert "127.0.0.1:${PGVECTOR_PORT:-5435}:5432" in content
    assert (
        "./docker/init-postgres-vector.sh:/docker-entrypoint-initdb.d/01-init-postgres-vector.sh:ro"
        in content
    )
    assert "external: true" in content
    assert "name: supportflow_pgvector_data" in content


def test_init_postgres_vector_script_enforces_least_privilege_and_safe_quoting():
    script = INIT_SCRIPT_PATH.read_text(encoding="utf-8")

    # Password validation
    assert "SUPPORTFLOW_MIGRATOR_PASSWORD" in script
    assert "SUPPORTFLOW_APP_PASSWORD" in script
    assert "exit 1" in script

    # Safe psql \getenv binding + format(%L), never CLI -v password args
    assert "\\getenv migrator_pw SUPPORTFLOW_MIGRATOR_PASSWORD" in script
    assert "\\getenv app_pw SUPPORTFLOW_APP_PASSWORD" in script
    assert "-v migrator_pw=" not in script
    assert "-v app_pw=" not in script
    assert "format(" in script

    # LF line endings enforced for shell scripts
    raw_bytes = INIT_SCRIPT_PATH.read_bytes()
    assert b"\r\n" not in raw_bytes
    gitattributes = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in gitattributes

    # Least-privilege role attributes
    for role in ("supportflow_migrator", "supportflow_app"):
        assert (
            f"CREATE ROLE {role} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
            in script
        )

    # Required databases and extension
    for db_name in (
        "supportflow_dev",
        "supportflow_test",
        "supportflow_migration_test",
    ):
        assert db_name in script
    assert "CREATE EXTENSION IF NOT EXISTS vector;" in script

    # Schema ownership & privilege separation
    assert "ALTER SCHEMA public OWNER TO supportflow_migrator;" in script
    assert "REVOKE CREATE ON SCHEMA public FROM supportflow_app;" in script
    assert "GRANT USAGE ON SCHEMA public TO supportflow_app;" in script
    assert (
        "ALTER DEFAULT PRIVILEGES FOR ROLE supportflow_migrator IN SCHEMA public"
        in script
    )

    # No forbidden extensions or credential printing
    assert "pgcrypto" not in script
    assert "uuid-ossp" not in script
    assert 'echo "$SUPPORTFLOW' not in script


def test_local_development_setup_docs_cover_migration_url_and_preflight():
    doc = (REPO_ROOT / "docs" / "local-development-setup.md").read_text(
        encoding="utf-8"
    )
    assert "MIGRATION_DATABASE_URL" in doc
    assert "ALEMBIC_DATABASE_URL" not in doc
    for db_name in (
        "supportflow_dev",
        "supportflow_test",
        "supportflow_migration_test",
    ):
        assert db_name in doc
    assert "Credential preflight" in doc
    assert "11. Fresh-Clone Provisioning" in doc
    assert "32" in doc
    assert "64-character hexadecimal" in doc
    assert "unique" in doc.lower()
    assert "$envLines = Get-Content docker\\postgres-vector.env" in doc
    assert "seen_passwords=" in doc
    assert "set -Eeuo pipefail" in doc
    assert "trap cleanup_env EXIT" in doc
    assert "tr -d '\\r'" in doc
    assert "docker compose cp docker\\provision-runtime-permissions.sql" in doc
    assert (
        "psql -X -U sf_restore -d $db -v ON_ERROR_STOP=1 -f /tmp/provision-runtime-permissions.sql"
        in doc
    )
    assert "$LASTEXITCODE -ne 0" in doc
    assert "currently a pending task" not in doc
    assert "pending task for Phase 6" not in doc
    assert "Automated fresh-clone provisioning is a pending Phase 6 task" not in doc
    assert "docker/init-postgres-vector.sh" in doc
    assert "POSTGRES_USER" in doc


def test_readme_reflects_completed_fresh_clone_provisioning():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "pending Phase 6 task" not in readme
    assert "docker/init-postgres-vector.sh" in readme
    assert "#11-fresh-clone-provisioning-postgres-vector" in readme
