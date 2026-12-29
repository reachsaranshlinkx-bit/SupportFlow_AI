"""Global pytest configuration, fixtures, and database safety enforcement.

Protects against accidental connections to the development database and enforces
strict isolation between offline unit tests, integration tests, and migration tests.
"""

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.db_utils import FORBIDDEN_DATABASES

_original_async_engine_connect = AsyncEngine.connect


@pytest.fixture(autouse=True)
def enforce_database_safety(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Enforce strict database connection safety across all test types.

    1. Offline unit tests are strictly prohibited from opening ANY database connection.
    2. Integration and migration tests are strictly prohibited from connecting to
       protected databases (supportflow_dev, postgres, etc.).
    """
    is_integration = request.node.get_closest_marker("integration") is not None
    is_migration = request.node.get_closest_marker("migration") is not None

    def guarded_connect(self: AsyncEngine, *args: Any, **kwargs: Any) -> Any:
        db_name = (self.url.database or "").strip().lower()

        # Rule 1: No test may ever connect to forbidden/development databases
        if db_name in FORBIDDEN_DATABASES or db_name == "supportflow_dev":
            raise RuntimeError(
                f"CRITICAL SAFETY VIOLATION: Attempted database connection to protected "
                f"database '{self.url.database}'. Tests must NEVER connect to supportflow_dev "
                "or system databases. Aborting immediately."
            )

        # Rule 2: Unit tests must never open any database connection
        if not is_integration and not is_migration:
            raise RuntimeError(
                "CRITICAL SAFETY VIOLATION: An offline unit test attempted to open a database connection! "
                "Unit tests must be completely offline and mocked. "
                "Connecting to the database during unit tests is strictly forbidden."
            )

        return _original_async_engine_connect(self, *args, **kwargs)

    monkeypatch.setattr(AsyncEngine, "connect", guarded_connect)
