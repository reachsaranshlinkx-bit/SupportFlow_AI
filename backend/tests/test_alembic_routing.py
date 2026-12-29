"""Unit tests for Alembic connection routing and safety configuration."""

import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from alembic.config import Config
from sqlalchemy import pool
from sqlalchemy.engine import make_url

from app.core.config import Settings

pytestmark = pytest.mark.unit

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_ENV_PATH = BACKEND_DIR / "alembic" / "env.py"


def _load_alembic_env_module():
    """Dynamically load backend/alembic/env.py with isolated Alembic mocks."""
    mock_context = MagicMock()
    mock_context.config = MagicMock(spec=Config)
    mock_context.config.config_file_name = None
    mock_context.config.attributes = {"connection": MagicMock()}
    mock_context.is_offline_mode.return_value = False

    spec = importlib.util.spec_from_file_location("supportflow_alembic_env", ALEMBIC_ENV_PATH)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)

    with (
        patch("alembic.context", new=mock_context),
        patch("sqlalchemy.ext.asyncio.create_async_engine"),
    ):
        spec.loader.exec_module(mod)

    return mod


def test_alembic_env_source_supports_connection_routing():
    """Verify that backend/alembic/env.py explicitly checks config.attributes['connection']."""
    env_content = ALEMBIC_ENV_PATH.read_text(encoding="utf-8")

    assert (
        'config.attributes.get("connection", None)' in env_content
        or "config.attributes.get('connection', None)" in env_content
    )
    assert "if provided_connection is not None:" in env_content
    assert "do_run_migrations(provided_connection)" in env_content
    assert "asyncio.run(run_async_migrations())" in env_content
    assert "settings.get_migration_database_url()" in env_content
    assert "database_url = settings.get_database_url()" not in env_content


def test_alembic_env_source_has_no_module_level_url_resolution():
    """Verify that backend/alembic/env.py has no module-level database URL resolution."""
    env_content = ALEMBIC_ENV_PATH.read_text(encoding="utf-8")

    # URL resolution must only happen inside functions, not at module level
    for line in env_content.splitlines():
        stripped = line.strip()
        if stripped.startswith(("database_url =", "migration_url =")):
            # Ensure it is indented (i.e. inside a function)
            assert line.startswith("    "), f"Found unindented URL resolution: {line}"


def test_alembic_env_routing_branch_behavior():
    """Verify the connection-routing branch logic in isolation."""

    def run_migrations_online_logic(config, do_run_migrations, run_async_migrations):
        provided_connection = config.attributes.get("connection", None)
        if provided_connection is not None:
            do_run_migrations(provided_connection)
        else:
            run_async_migrations()

    # Case 1: Provided connection present
    mock_conn = MagicMock()
    mock_cfg = MagicMock(spec=Config)
    mock_cfg.attributes = {"connection": mock_conn}
    mock_do_run = MagicMock()
    mock_async_run = MagicMock()

    run_migrations_online_logic(mock_cfg, mock_do_run, mock_async_run)
    mock_do_run.assert_called_once_with(mock_conn)
    mock_async_run.assert_not_called()

    # Case 2: Provided connection absent (standard CLI execution)
    mock_cfg_empty = MagicMock(spec=Config)
    mock_cfg_empty.attributes = {}
    mock_do_run.reset_mock()
    mock_async_run.reset_mock()

    run_migrations_online_logic(mock_cfg_empty, mock_do_run, mock_async_run)
    mock_do_run.assert_not_called()
    mock_async_run.assert_called_once()


def test_run_migrations_online_with_provided_connection_bypasses_engine():
    """Verify run_migrations_online uses provided connection directly without resolving migration URL."""
    mod = _load_alembic_env_module()
    mock_conn = MagicMock()

    with (
        patch.object(mod, "config") as mock_config,
        patch.object(Settings, "get_migration_database_url") as mock_get_url,
        patch.object(mod, "create_async_engine") as mock_engine,
        patch.object(mod, "do_run_migrations") as mock_do_run,
    ):
        mock_config.attributes = {"connection": mock_conn}
        mod.run_migrations_online()

        mock_do_run.assert_called_once_with(mock_conn)
        mock_get_url.assert_not_called()
        mock_engine.assert_not_called()


def test_run_migrations_online_without_provided_connection_delegates_to_async():
    """Verify run_migrations_online executes async migrations when no connection is provided."""
    mod = _load_alembic_env_module()

    with (
        patch.object(mod, "config") as mock_config,
        patch.object(
            mod,
            "run_async_migrations",
            new_callable=AsyncMock,
        ) as mock_async_run,
    ):
        mock_config.attributes = {}

        mod.run_migrations_online()

        mock_async_run.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_async_migrations_creates_engine_with_nullpool_and_migration_url():
    """Verify run_async_migrations calls get_migration_database_url and uses pool.NullPool."""
    mod = _load_alembic_env_module()

    fake_url = make_url("postgresql+asyncpg://migrator:pass@localhost:5432/supportflow_test")
    mock_conn = MagicMock()
    mock_conn.run_sync = AsyncMock()

    connection_context = MagicMock()
    connection_context.__aenter__ = AsyncMock(
        return_value=mock_conn
    )
    connection_context.__aexit__ = AsyncMock(
        return_value=None
    )

    mock_engine = MagicMock()
    mock_engine.connect.return_value = connection_context
    mock_engine.dispose = AsyncMock()

    with (
        patch.object(Settings, "get_migration_database_url", return_value=fake_url) as mock_get_url,
        patch.object(mod, "create_async_engine", return_value=mock_engine) as mock_create_engine,
        patch.object(mod, "do_run_migrations") as mock_do_run,
    ):
        mod.settings.DB_ECHO = False

        await mod.run_async_migrations()

        mock_get_url.assert_called_once()
        mock_create_engine.assert_called_once_with(
            fake_url,
            poolclass=pool.NullPool,
            echo=False,
        )
        mock_engine.connect.assert_called_once()
        mock_conn.run_sync.assert_awaited_once_with(mock_do_run)
        mock_engine.dispose.assert_awaited_once()


def test_run_migrations_offline_calls_get_migration_database_url():
    """Verify run_migrations_offline calls get_migration_database_url and passes URL to context."""
    mod = _load_alembic_env_module()

    fake_url = make_url("postgresql+asyncpg://migrator:pass@localhost:5432/supportflow_test")

    with (
        patch.object(Settings, "get_migration_database_url", return_value=fake_url) as mock_get_url,
        patch.object(mod, "context") as mock_context,
    ):
        mock_context.begin_transaction.return_value.__enter__.return_value = None
        mock_context.begin_transaction.return_value.__exit__.return_value = None

        mod.run_migrations_offline()

        mock_get_url.assert_called_once()
        mock_context.configure.assert_called_once()
        call_kwargs = mock_context.configure.call_args.kwargs
        assert call_kwargs["url"] == fake_url.render_as_string(hide_password=False)
        mock_context.run_migrations.assert_called_once()
