"""Test database configuration and safety validation utilities.

Ensures that integration and migration tests run only against explicitly configured,
strictly validated test databases and never fall back to development or system databases.
"""

import os
from pathlib import Path
from typing import Final

import dotenv
from sqlalchemy.engine import URL, make_url

FORBIDDEN_DATABASES: Final[frozenset[str]] = frozenset({
    "supportflow_dev",
    "supportflow",
    "postgres",
    "template1",
})

BACKEND_DIR: Final[Path] = Path(__file__).resolve().parent.parent
DOTENV_PATH: Final[Path] = BACKEND_DIR / ".env"


def get_validated_test_database_url(env_var_name: str, *, expected_db: str) -> URL:
    """Read, parse, and strictly validate a test database URL.

    Requirements enforced:
    1. The environment variable must be explicitly defined (either in os.environ
       or in backend/.env). Process environment variables always take precedence.
    2. URL driver must be strictly 'postgresql+asyncpg'.
    3. The database name must exactly match expected_db.
    4. Protected databases (supportflow_dev, postgres, etc.) are strictly rejected.
    5. Passwords and credentials are never exposed in exception messages.
    6. Never falls back to application settings or default URLs.
    """
    # 1. Process environment variable has top priority
    raw_val = os.environ.get(env_var_name)

    # 2. Fall back to backend/.env if not in process environment
    dotenv_file = Path(DOTENV_PATH)
    if not raw_val and dotenv_file.is_file():
        env_file_vals = dotenv.dotenv_values(dotenv_file)
        raw_val = env_file_vals.get(env_var_name)

    if not raw_val or not raw_val.strip():
        raise RuntimeError(
            f"Configuration Error: Missing required environment variable '{env_var_name}'. "
            f"Set this variable in backend/.env pointing strictly to '{expected_db}' "
            "(e.g., postgresql+asyncpg://postgres:***@localhost:5433/...). "
            "Never rely on development database fallbacks."
        )

    clean_val = raw_val.strip()

    # 3. Parse URL safely
    try:
        url = make_url(clean_val)
    except Exception as exc:
        raise RuntimeError(
            f"Configuration Error: Failed to parse '{env_var_name}' as a SQLAlchemy database URL: {exc}"
        ) from None

    safe_url_str = url.render_as_string(hide_password=True)

    # 4. Require postgresql+asyncpg driver
    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError(
            f"Configuration Error: Invalid driver '{url.drivername}' in '{env_var_name}' ({safe_url_str}). "
            "Expected 'postgresql+asyncpg'."
        )

    # 5. Require non-empty database name
    if not url.database:
        raise RuntimeError(
            f"Configuration Error: No database specified in '{env_var_name}' ({safe_url_str}). "
            f"Expected '{expected_db}'."
        )

    # 6. Reject forbidden/protected databases
    db_name = url.database.strip().lower()
    if db_name in FORBIDDEN_DATABASES:
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION: '{env_var_name}' targets protected database '{url.database}' "
            f"({safe_url_str}). Integration tests are strictly forbidden from connecting to "
            "development or system databases."
        )

    # 7. Validate exact expected database name
    if db_name != expected_db.lower():
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION: '{env_var_name}' targets '{url.database}' ({safe_url_str}). "
            f"Expected exactly '{expected_db}'."
        )

    return url
