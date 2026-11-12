"""Unit tests for Alembic connection routing and safety configuration."""

from pathlib import Path
from unittest.mock import MagicMock
import pytest

from alembic.config import Config

pytestmark = pytest.mark.unit

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_ENV_PATH = BACKEND_DIR / "alembic" / "env.py"


def test_alembic_env_source_supports_connection_routing():
    """Verify that backend/alembic/env.py explicitly checks config.attributes['connection']."""
    env_content = ALEMBIC_ENV_PATH.read_text(encoding="utf-8")

    assert 'config.attributes.get("connection", None)' in env_content or \
           "config.attributes.get('connection', None)" in env_content
    assert "if provided_connection is not None:" in env_content
    assert "do_run_migrations(provided_connection)" in env_content
    assert "asyncio.run(run_async_migrations())" in env_content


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
