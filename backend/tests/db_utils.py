"""Test database configuration and safety validation utilities.

Ensures that integration and migration tests run only against explicitly configured,
strictly validated test databases and never fall back to development or system databases.
"""

import os
from pathlib import Path
from typing import Final

import dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

FORBIDDEN_DATABASES: Final[frozenset[str]] = frozenset(
    {
        "supportflow_dev",
        "supportflow",
        "postgres",
        "template0",
        "template1",
    }
)

BACKEND_DIR: Final[Path] = Path(__file__).resolve().parent.parent
DOTENV_PATH: Final[Path] = BACKEND_DIR / ".env"


def get_validated_test_database_url(env_var_name: str, *, expected_db: str) -> URL:
    """Read, parse, and strictly validate a test database URL.

    Requirements enforced:
    1. expected_db must be a non-empty database name.
    2. If env_var_name is present in os.environ, it always takes precedence over
       backend/.env (an explicitly empty os.environ value fails validation).
    3. URL driver must be strictly 'postgresql+asyncpg'.
    4. The parsed database name must exactly match expected_db (no normalization).
    5. Protected databases (supportflow_dev, postgres, template0, template1, etc.)
       are strictly rejected.
    6. URLs, credentials, usernames, hosts, and query parameters are never exposed
       in exception messages.
    """
    if not expected_db or not expected_db.strip():
        raise ValueError("Configuration Error: expected_db must be a non-empty string.")

    # 1. Process environment variable has top priority when explicitly present
    if env_var_name in os.environ:
        raw_val = os.environ[env_var_name]
        if not raw_val.strip():
            raise RuntimeError(
                f"Configuration Error: Environment variable '{env_var_name}' is "
                f"explicitly set to an empty value. Set it to a valid "
                f"'postgresql+asyncpg' URL targeting '{expected_db}'."
            )
    else:
        # 2. Fall back to backend/.env only when genuinely absent from os.environ
        dotenv_file = Path(DOTENV_PATH)
        raw_val = None
        if dotenv_file.is_file():
            env_file_vals = dotenv.dotenv_values(dotenv_file)
            raw_val = env_file_vals.get(env_var_name)

        if not raw_val or not raw_val.strip():
            raise RuntimeError(
                f"Configuration Error: Missing required environment variable '{env_var_name}'. "
                f"Set this variable in backend/.env pointing strictly to '{expected_db}' "
                "using driver 'postgresql+asyncpg'."
            )

    clean_val = raw_val.strip()

    # 3. Parse URL safely without leaking raw URL or parser exception details
    try:
        url = make_url(clean_val)
    except ArgumentError:
        raise RuntimeError(
            f"Configuration Error: Failed to parse '{env_var_name}' as a valid "
            f"'postgresql+asyncpg' database URL for '{expected_db}'."
        ) from None

    # 4. Require postgresql+asyncpg driver
    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError(
            f"Configuration Error: Invalid database URL driver in "
            f"'{env_var_name}'. Expected 'postgresql+asyncpg' "
            f"targeting '{expected_db}'."
        )

    # 5. Require non-empty database name
    if not url.database:
        raise RuntimeError(
            f"Configuration Error: No database specified in '{env_var_name}'. "
            f"Expected '{expected_db}'."
        )

    # 6. Reject forbidden/protected databases (case-insensitive check)
    if url.database.lower() in FORBIDDEN_DATABASES:
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION: '{env_var_name}' targets protected database "
            f"'{url.database}'. Integration tests are strictly forbidden from connecting "
            "to development or system databases."
        )

    # 7. Validate exact expected database name without strip() or lowercase normalization
    if url.database != expected_db:
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION: '{env_var_name}' targets '{url.database}'. "
            f"Expected exactly '{expected_db}'."
        )

    return url
