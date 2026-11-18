"""Alembic environment configuration for SupportFlow.

Supports asynchronous PostgreSQL migrations using SQLAlchemy 2.x and asyncpg.
Reuses application settings and Base.metadata without exposing credentials.
"""

import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.core.config import settings
from app.db.base import Base
import app.models  # Registers Workspace, User, WorkspaceMembership into Base.metadata

# Alembic Config object
config = context.config

# Interpret the config file for Python logging
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Model metadata for autogenerate support
target_metadata = Base.metadata

# Retrieve database URL from application settings
database_url = settings.get_database_url()


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    Generates SQL scripts without connecting to an active database engine.
    """
    url_str = database_url.render_as_string(hide_password=False)
    context.configure(
        url=url_str,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations within a synchronous connection context."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in 'online' mode using an AsyncEngine with NullPool."""
    connectable = create_async_engine(
        database_url,
        poolclass=pool.NullPool,
        echo=settings.DB_ECHO,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    If an explicit synchronous connection is provided in config.attributes['connection']
    (e.g., during programmatic test execution), run migrations directly within that
    connection context. Otherwise, create an AsyncEngine using application settings.
    """
    provided_connection = config.attributes.get("connection", None)
    if provided_connection is not None:
        do_run_migrations(provided_connection)
    else:
        asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
